"""Fusion side of NM Mesh to Solid (no numpy here: Fusion's Python has none).
Writes the mesh to mesh.bin, runs the engine (engine/mts_engine.py) in its own Python (mts_setup.py), draws the result.

Test from a script:  import mts_core; mts_core.section_to_sketch(mesh_body, plane, tol_mm=0.01)
"""
import os, sys, json, array, subprocess, tempfile, time, zlib, ctypes
import adsk.core, adsk.fusion

import mts_setup

ENGINE_DIR = mts_setup.engine_dir()          # engine/ inside the add-in, or the working folder MeshToSolid/
ENGINE = os.path.join(ENGINE_DIR, 'mts_engine.py')
WORK = os.path.join(tempfile.gettempdir(), 'nm_mesh_to_solid')
CM = 0.1


def _mesh_bin(body):
    """mesh.bin in world cm; cached on the mesh points themselves."""
    os.makedirs(WORK, exist_ok=True)
    tm = body.mesh
    xyz = array.array('d', tm.nodeCoordinatesAsDouble)
    crc = zlib.crc32(xyz.tobytes())
    if body.assemblyContext is not None:
        crc = zlib.crc32(array.array('d', body.assemblyContext.transform2.asArray()).tobytes(), crc)
    path = os.path.join(WORK, 'mesh_%08x_%d_%d.bin' % (crc, len(xyz) // 3, tm.triangleCount))
    if os.path.exists(path):
        return path
    occ = body.assemblyContext
    if occ is not None:                                    # into world space
        m = occ.transform2
        p = adsk.core.Point3D.create()
        for i in range(0, len(xyz), 3):
            p.x, p.y, p.z = xyz[i], xyz[i + 1], xyz[i + 2]
            p.transformBy(m)
            xyz[i], xyz[i + 1], xyz[i + 2] = p.x, p.y, p.z
    idx = array.array('i', tm.triangleNodeIndices)          # PolygonMesh: triangles, quads, polygons
    q = list(tm.quadNodeIndices) if tm.quadCount else []
    for i in range(0, len(q), 4):
        idx.extend([q[i], q[i + 1], q[i + 2], q[i], q[i + 2], q[i + 3]])
    with open(path, 'wb') as f:
        array.array('i', [len(xyz) // 3, len(idx) // 3]).tofile(f)
        xyz.tofile(f)
        idx.tofile(f)
    return path


def _same_mesh(body, path):
    """The design may have changed while the engine worked: still the mesh this solid belongs to?"""
    if not body.isValid:
        raise RuntimeError('The mesh body is no longer there, so no solid was made. Nothing was changed.')
    if _mesh_bin(body) != path:
        raise RuntimeError('The mesh was moved or changed while the engine worked, so no solid was made. Run Mesh to Solid again.')


def _run(args, timeout=300):
    # Fusion's own Python settings must not leak into the venv (it would load Fusion's stdlib modules)
    env = mts_setup.clean_env()
    r = subprocess.run([mts_setup.python(), '-E', '-s', ENGINE] + args, cwd=ENGINE_DIR, capture_output=True, text=True,
                       timeout=timeout, env=env, creationflags=mts_setup.NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError('engine failed:\n' + (r.stderr or r.stdout)[-2000:])


def _frame(sk):
    o, x, y, z = sk.transform.getAsCoordinateSystem()
    return {'origin': [o.x, o.y, o.z], 'x': [x.x, x.y, x.z], 'y': [y.x, y.y, y.z], 'z': [z.x, z.y, z.z]}


def _sp(xy):
    return adsk.core.Point3D.create(xy[0] * CM, xy[1] * CM, 0)


def _draw_loop(sk, loop, log):
    curves = sk.sketchCurves
    dims = sk.sketchDimensions
    cons = sk.geometricConstraints
    ents = loop['entities']
    if len(ents) == 1 and ents[0]['type'] == 'circle':
        e = ents[0]
        c = curves.sketchCircles.addByCenterRadius(_sp(e['c']), e['r'] * CM)
        try:
            dims.addDiameterDimension(c, _sp([e['c'][0] + e['r'], e['c'][1] + e['r']]))
        except Exception:
            pass
        return 1
    first = sk.sketchPoints.add(_sp(ents[0]['p0']))
    cur, n, made = first, len(ents), 0
    for i, e in enumerate(ents):
        last = i == n - 1
        end = first if last else _sp(e['p1'])
        t = e['type']
        c = None
        if t == 'line':
            c = curves.sketchLines.addByTwoPoints(cur, end)
        elif t == 'arc':
            c = curves.sketchArcs.addByThreePoints(cur, _sp(e['mid']), end)
        elif t == 'conic':
            c = curves.sketchConicCurves.add(cur, end, _sp(e['apex']), float(e['rho']))
        elif t == 'spline':
            pts = [cur] + [_sp(q) for q in e['control_points'][1:-1]] + [end]
            c = curves.sketchControlPointSplines.add(pts, adsk.fusion.SplineDegrees.SplineDegreeThree)
        if c is None:
            raise RuntimeError('could not draw %s %d' % (t, i))
        made += 1
        if t == 'arc' and e['r'] < 1000:
            try:
                dims.addRadialDimension(c, _sp(e['mid']))
            except Exception as ex:
                log.append('radius dimension skipped: %s' % ex)
        if t == 'line':
            p0, p1 = e['p0'], e['p1']
            try:
                if abs(p0[0] - p1[0]) < 1e-6:
                    cons.addVertical(c)
                elif abs(p0[1] - p1[1]) < 1e-6:
                    cons.addHorizontal(c)
            except Exception:
                pass
        if last:
            break
        tgt = _sp(e['p1'])
        cur = min((c.startSketchPoint, c.endSketchPoint), key=lambda q: q.geometry.distanceTo(tgt))
    return made


def _auto_dims(sk, cap=40):
    """Driving dimensions for the features that matter, in this order: overall width / height; hole positions
    from the part's own left / bottom edge and hole-to-hole spacing in a row or column; slot widths and wall
    thicknesses (distance between facing parallel straight edges); then only the long edges.  Fusion refuses a
    dimension that would over-define the sketch; those are simply left out.  Counts per kind in _auto_dims.last."""
    D = sk.sketchDimensions; O = adsk.fusion.DimensionOrientations; P = adsk.core.Point3D.create
    H, V, A = O.HorizontalDimensionOrientation, O.VerticalDimensionOrientation, O.AlignedDimensionOrientation
    cnt = _auto_dims.last = {'overall': 0, 'hole': 0, 'spacing': 0, 'gap': 0, 'edge': 0}
    alll = list(sk.sketchCurves.sketchLines); circles = list(sk.sketchCurves.sketchCircles)
    ends = [q for c in alll + list(sk.sketchCurves.sketchArcs) for q in (c.startSketchPoint, c.endSketchPoint)]
    xs = [q.geometry.x for q in ends] + [c.centerSketchPoint.geometry.x + s * c.radius for c in circles for s in (-1, 1)]
    ys = [q.geometry.y for q in ends] + [c.centerSketchPoint.geometry.y + s * c.radius for c in circles for s in (-1, 1)]
    if not xs:
        return 0
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys); cx = (x0 + x1) / 2; cy = (y0 + y1) / 2
    size = max(x1 - x0, y1 - y0); gap = 0.04 * size + 0.1

    def add(kind, f):
        if sum(cnt.values()) >= cap:
            return False
        try:
            f(); cnt[kind] += 1; return True
        except Exception:
            return False

    kx = lambda q: q.geometry.x; ky = lambda q: q.geometry.y
    left = min(ends, key=kx) if ends else None; low = min(ends, key=ky) if ends else None
    if len(ends) > 1:                                    # overall width and height, outside the part
        for key, ori, tp in ((kx, H, P(cx, y0 - 3 * gap, 0)), (ky, V, P(x0 - 3 * gap, cy, 0))):
            lo = min(ends, key=key); hi = max(ends, key=key)
            if key(hi) - key(lo) > 1e-4:
                add('overall', lambda: D.addDistanceDimension(lo, hi, ori, tp))
    # holes: spacing to the previous hole in the same row / column, else position from the part's own edge
    for ax, ori, ref in ((0, H, left), (1, V, low)):
        done = []
        for c in sorted(circles, key=lambda c: (c.centerSketchPoint.geometry.x, c.centerSketchPoint.geometry.y)[ax]):
            g = c.centerSketchPoint.geometry; v = (g.x, g.y)[ax]; w = (g.y, g.x)[ax]
            if any(abs(v - (d.centerSketchPoint.geometry.x, d.centerSketchPoint.geometry.y)[ax]) < 1e-5 for d in done):
                done.append(c); continue                 # same column / row as a hole already placed
            prev = [d for d in done if abs(w - (d.centerSketchPoint.geometry.y, d.centerSketchPoint.geometry.x)[ax]) < 1e-5]
            if prev:
                d = prev[-1]; h = d.centerSketchPoint.geometry
                tp = P((g.x + h.x) / 2, g.y + c.radius + gap, 0) if ax == 0 else P(g.x + c.radius + gap, (g.y + h.y) / 2, 0)
                add('spacing', lambda: D.addDistanceDimension(d.centerSketchPoint, c.centerSketchPoint, ori, tp))
            else:
                src = ref if ref is not None else sk.originPoint; s = src.geometry
                if abs(v - (s.x, s.y)[ax]) > 1e-4:
                    tp = P((g.x + s.x) / 2, g.y - c.radius - gap, 0) if ax == 0 else P(g.x - c.radius - gap, (g.y + s.y) / 2, 0)
                    add('hole', lambda: D.addDistanceDimension(src, c.centerSketchPoint, ori, tp))
            done.append(c)
    # slots and walls: nearest facing parallel straight edge, each distinct pair of positions once
    for ax in (0, 1):                                    # 0: vertical edges (gap along x), 1: horizontal edges
        L = []
        for l in alll:
            a = l.startSketchPoint.geometry; b = l.endSketchPoint.geometry
            pa, pb = ((a.x, b.x), (a.y, b.y))[ax]; qa, qb = ((a.y, b.y), (a.x, b.x))[ax]
            if abs(pa - pb) < 1e-6 and abs(qa - qb) > 0.02 * size:
                L.append((pa, min(qa, qb), max(qa, qb), l))
        L.sort(key=lambda r: r[0]); pairs = {}
        for i, (p, a0, a1, l) in enumerate(L):
            for q, b0, b1, m in L[i + 1:]:
                ov = min(a1, b1) - max(a0, b0)
                if q - p > 1e-4 and ov > 0.3 * min(a1 - a0, b1 - b0):
                    k = (round(p, 4), round(q, 4))
                    if q - p < 0.98 * ((x1 - x0, y1 - y0)[ax]) and (k not in pairs or ov > pairs[k][0]):
                        pairs[k] = (ov, l, m, (p + q) / 2, (max(a0, b0) + min(a1, b1)) / 2)
                    break
        for ov, l, m, mid, along in sorted(pairs.values(), key=lambda r: -r[0])[:10]:
            tp = P(mid, along, 0) if ax == 0 else P(along, mid, 0)
            add('gap', lambda: D.addOffsetDimension(l, m, tp))
    # long edges only (the short ones follow from the rest or are easy to add by hand)
    for l in sorted([l for l in alll if l.length > 0.12 * size], key=lambda l: -l.length):
        a = l.startSketchPoint.geometry; b = l.endSketchPoint.geometry; mx = (a.x + b.x) / 2; my = (a.y + b.y) / 2
        if abs(a.y - b.y) < 1e-6:
            ori = H; tp = P(mx, my + (gap if my >= cy else -gap), 0)
        elif abs(a.x - b.x) < 1e-6:
            ori = V; tp = P(mx + (gap if mx >= cx else -gap), my, 0)
        else:
            ux = -(b.y - a.y) / l.length; uy = (b.x - a.x) / l.length
            s = gap if (mx - cx) * ux + (my - cy) * uy >= 0 else -gap
            ori = A; tp = P(mx + s * ux, my + s * uy, 0)
        add('edge', lambda: D.addDistanceDimension(l.startSketchPoint, l.endSketchPoint, ori, tp))
    return sum(cnt.values())


def section_to_sketch(body, plane, tol_mm=0.01, system=None, min_area_mm2=0.5, name=None, dims=False):
    """Sketch on `plane` (construction plane or planar face) with the mesh's section as true curves.
    Returns (sketch, report lines)."""
    t0 = time.time()
    des = adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)
    comp = plane.body.parentComponent if isinstance(plane, adsk.fusion.BRepFace) else plane.component
    sk = comp.sketches.add(plane)
    sk.name = name or ('Mesh section ' + body.name)
    binp = _mesh_bin(body)
    fr = os.path.join(WORK, 'frame.json')
    out = os.path.join(WORK, 'section.json')
    json.dump(_frame(sk), open(fr, 'w'))
    args = ['section', binp, '--frame', fr, '--tol', str(tol_mm), '-o', out]
    if system:
        args += ['--system', system]
    _run(args)
    res = json.load(open(out))
    log = []
    if not res.get('ok'):
        sk.deleteMe()
        raise ValueError(res.get('msg', 'no section'))
    sk.isComputeDeferred = True
    n_loops = n_ents = 0
    try:
        for L in res['loops']:
            if L['area'] < min_area_mm2:
                continue
            try:
                n_ents += _draw_loop(sk, L, log)
                n_loops += 1
            except Exception as ex:
                log.append('loop (area %.1f) failed: %s' % (L['area'], ex))
    finally:
        sk.isComputeDeferred = False
    kinds = {}
    for L in res['loops']:
        for e in L['entities']:
            kinds[e['type']] = kinds.get(e['type'], 0) + 1
    rep = ['%d loops, %d curves (%s), design units %s' % (n_loops, n_ents,
           ', '.join('%d %s' % (v, k) for k, v in sorted(kinds.items())), res['system'])]
    if abs(res['at']) > 1e-6:
        rep.append('section taken %.3f mm off the plane (the plane ran through a row of mesh points)' % res['at'])
    sizes = sorted({s['label'] for s in res['snaps'] if s['what'] in ('radius', 'diameter')})
    if sizes:
        rep.append('sizes: ' + ', '.join(('R' if any(s['what'] == 'radius' and s['label'] == l for s in res['snaps']) else 'D') + l
                                          for l in sizes[:20]))
    if dims:
        try:
            nd = _auto_dims(sk); c = _auto_dims.last
            rep.append('auto-dimensions added: %d (overall %d, hole positions %d, hole spacing %d, slots / walls %d, long edges %d)'
                       % (nd, c['overall'], c['hole'], c['spacing'], c['gap'], c['edge']))
        except Exception as ex:
            rep.append('auto-dimensions skipped: %s' % ex)
    rep += log[:10]
    rep.append('profiles: %d, %.1f s' % (sk.profiles.count, time.time() - t0))
    return sk, rep


# ---------------------------------------------------------------- Facets to Solid (planar B-rep)

def _pt(p):
    return adsk.core.Point3D.create(p[0] * CM, p[1] * CM, p[2] * CM)


def brep_from_facets(b, heal=True):
    """One body dict from mts_facets.py -> temporary BRepBody (or raises)."""
    bd = adsk.fusion.BRepBodyDefinition.create()
    bd.doFullHealing = heal
    sh = bd.lumpDefinitions.add().shellDefinitions.add()
    V = [bd.createVertexDefinition(_pt(p)) for p in b['V']]
    C = b.get('C', {})
    E = []
    for k, (i, j) in enumerate(b['E']):
        m = C.get(str(k))
        if isinstance(m, dict) and 'spl' in m:                 # cone x plane / cylinder: cubic B-spline (mts_taper.py)
            s = m['spl']
            cv = adsk.core.NurbsCurve3D.createNonRational([_pt(p) for p in s['cp']], s['deg'], s['kn'], False)
        elif isinstance(m, dict):                              # plane x cylinder: elliptical arc
            c, n, M, R, r, t0, t1 = m['ell']
            cv = adsk.core.EllipticalArc3D.create(_pt(c), adsk.core.Vector3D.create(*n), adsk.core.Vector3D.create(*M),
                                                  R * CM, r * CM, t0, t1)
        elif m:
            cv = adsk.core.Arc3D.createByThreePoints(_pt(b['V'][i]), _pt(m), _pt(b['V'][j]))
        else:
            cv = adsk.core.Line3D.create(_pt(b['V'][i]), _pt(b['V'][j]))
        E.append(bd.createEdgeDefinitionByCurve(V[i], V[j], cv))
    for f in b['F']:
        cy = f.get('cyl')
        if cy:
            srf = adsk.core.Cylinder.create(_pt(cy['o']), adsk.core.Vector3D.create(*cy['a']), cy['r'] * CM)
            fd = sh.faceDefinitions.add(srf, bool(f.get('rev')))
        elif f.get('cone'):                                    # chamfer / countersink (mts_cone.py)
            k = f['cone']; ca, ha = list(k['a']), k['half']
            if ha < 0:                                         # Fusion: radius grows along the axis
                ca, ha = [-x for x in ca], -ha
            srf = adsk.core.Cone.create(_pt(k['o']), adsk.core.Vector3D.create(*ca), k['r'] * CM, ha)
            fd = sh.faceDefinitions.add(srf, bool(f.get('rev')))
        elif f.get('torus'):                                   # fillet round an axis (mts_torus.py)
            k = f['torus']
            srf = adsk.core.Torus.create(_pt(k['o']), adsk.core.Vector3D.create(*k['a']), k['R'] * CM, k['r'] * CM)
            fd = sh.faceDefinitions.add(srf, bool(f.get('rev')))
        elif f.get('sphere'):                                  # ball end / ball corner (mts_torus.py)
            k = f['sphere']
            srf = adsk.core.Sphere.create(_pt(k['o']), k['r'] * CM)
            fd = sh.faceDefinitions.add(srf, bool(f.get('rev')))
        elif f.get('nurbs'):                                   # free-form blend: fitted bicubic face (mts_blend.py)
            k = f['nurbs']; op = adsk.core.NurbsSurfaceProperties.OpenNurbsSurface
            srf = adsk.core.NurbsSurface.create(3, 3, k['nu'], k['nv'], [_pt(p) for p in k['cp']], k['ku'], k['kv'], [], op, op)
            fd = sh.faceDefinitions.add(srf, False)
        else:
            fd = sh.faceDefinitions.add(adsk.core.Plane.create(_pt(f['o']), adsk.core.Vector3D.create(*f['n'])), False)
        for L in f['loops']:
            cd = fd.loopDefinitions.add().bRepCoEdgeDefinitions
            for e, opp in L:
                cd.add(E[e], bool(opp))
    body = bd.createBody()
    if body is None:
        raise RuntimeError('BRepBodyDefinition failed: %s' % (list(bd.outcomeInfo) if bd.outcomeInfo else '?'))
    return body


def facet_groups(b, soft=0.94):
    """Leftover facets in a finished body: groups of 3 or more flat faces that meet at under ~20 degrees.
    Returns (number of groups, number of flat faces in them).  Counts what is really there, whatever the steps logged."""
    F = b['F']; ef = {}
    flat = [not any(k in f for k in ('cyl', 'cone', 'torus', 'sphere', 'nurbs')) for f in F]
    for i, f in enumerate(F):
        for L in f['loops']:
            for e, _ in L:
                ef.setdefault(e, []).append(i)
    par = {}

    def root(x):
        while par.setdefault(x, x) != x:
            par[x] = par[par[x]]; x = par[x]
        return x
    for v in ef.values():
        if len(v) == 2 and flat[v[0]] and flat[v[1]]:
            d = sum(p * q for p, q in zip(F[v[0]]['n'], F[v[1]]['n']))
            if soft < d < 0.99999:
                par[root(v[0])] = root(v[1])
    n = {}
    for x in list(par):
        r = root(x); n[r] = n.get(r, 0) + 1
    big = [c for c in n.values() if c >= 3]
    return len(big), sum(big)


class Cancelled(RuntimeError):
    pass


class Awake:
    """While a conversion runs: macOS must not slow Fusion down (App Nap / screen locked: 10 to 30 times slower)."""
    def __enter__(self):
        self.tok = None
        if sys.platform != 'darwin':
            return self
        try:
            o = ctypes.CDLL('/usr/lib/libobjc.A.dylib'); P = ctypes.c_void_p
            o.objc_getClass.restype = P; o.objc_getClass.argtypes = [ctypes.c_char_p]
            o.sel_registerName.restype = P; o.sel_registerName.argtypes = [ctypes.c_char_p]
            adr = ctypes.cast(o.objc_msgSend, P).value; sel = o.sel_registerName
            call = ctypes.CFUNCTYPE(P, P, P)(adr)
            text = ctypes.CFUNCTYPE(P, P, P, ctypes.c_char_p)(adr)(o.objc_getClass(b'NSString'), sel(b'stringWithUTF8String:'), b'Mesh to Solid')
            pi = call(o.objc_getClass(b'NSProcessInfo'), sel(b'processInfo'))
            tok = ctypes.CFUNCTYPE(P, P, P, ctypes.c_uint64, P)(adr)(pi, sel(b'beginActivityWithOptions:reason:'),
                                                                   0x00FFFFFF | 0xFF00000000, text)
            call(tok, sel(b'retain'))
            end = ctypes.CFUNCTYPE(None, P, P, P)(adr)
            self.stop = lambda: (end(pi, sel(b'endActivity:'), tok), call(tok, sel(b'release')))
            self.tok = tok
        except Exception:
            pass
        return self

    def __exit__(self, *a):
        if self.tok:
            self.tok = None
            try:
                self.stop()
            except Exception:
                pass


class Progress:
    """Progress window with Cancel (a plain no-op when show is False)."""
    def __init__(self, title, show=True):
        self.pd = None
        if show:
            try:
                self.pd = adsk.core.Application.get().userInterface.createProgressDialog()
                self.pd.isCancelButtonShown = True
                self.pd.show(title, 'Reading the mesh ...', 0, 100, 0)
            except Exception:
                self.pd = None
        self.tick()

    def say(self, msg, pct):
        if self.pd:
            try:
                self.pd.message = msg; self.pd.progressValue = int(max(0, min(100, pct)))
            except Exception:
                pass
        self.tick()

    def tick(self):
        if self.pd:
            adsk.doEvents()
            if self.pd.wasCancelled:
                raise Cancelled('Cancelled. Nothing was changed.')

    def hide(self):
        if self.pd:
            try:
                self.pd.hide()
            except Exception:
                pass
            self.pd = None


class Engine:
    """An engine script running in the background, outside Fusion. poll(): None while it runs, (exit code, text) when done."""
    def __init__(self, script, args, env, on_line=None, timeout=900):
        self.log = os.path.join(WORK, 'run_%d.log' % (time.time() * 1000)); self.t0 = time.time(); self.done = 0
        self.on_line, self.timeout, self.out = on_line, timeout, None
        with open(self.log, 'wb') as fo:
            self.p = subprocess.Popen([mts_setup.python(), '-E', '-s', os.path.join(ENGINE_DIR, script)] + args, cwd=ENGINE_DIR,
                                      stdin=subprocess.DEVNULL, stdout=fo, stderr=subprocess.STDOUT, env=env,
                                      creationflags=mts_setup.NO_WINDOW)

    def text(self):
        return open(self.log, encoding='utf-8', errors='replace').read()

    def poll(self):
        if self.out is None:
            rc = self.p.poll()
            if self.on_line:
                txt = self.text(); k = txt.rfind('\n') + 1
                for l in txt[self.done:k].splitlines():
                    self.on_line(l)
                self.done = max(self.done, k)
            if rc is not None:
                self.out = (rc, self.text())
            elif time.time() - self.t0 > self.timeout:
                self.kill()
                raise RuntimeError('The engine took longer than %d minutes and was stopped. Nothing was changed.' % (self.timeout // 60))
        return self.out

    def kill(self):
        if self.p.poll() is None:
            self.p.kill(); self.p.wait()


class Slices:
    """Work that has to be done inside Fusion, cut into short pieces so the user can go on meanwhile. Same use as Engine:
    poll() works for a moment; None while there is more to do, (0, result) at the end. gen yields often."""
    def __init__(self, gen, span=0.1):
        self.gen, self.span, self.out = gen, span, None

    def poll(self):
        t = time.time()
        while self.out is None and time.time() - t < self.span:
            try:
                next(self.gen)
            except StopIteration as e:
                self.out = (0, e.value)
        return self.out

    def kill(self):
        self.gen.close()


def drive(gen, prog):
    """Run a conversion to its end, waiting for the engine here (scripts; the dialog uses mts_job, which lets Fusion go)."""
    res = err = None
    while True:
        try:
            eng = gen.throw(err) if err is not None else gen.send(res)
        except StopIteration as e:
            return e.value
        res = err = None
        if eng is None:                                       # about to change the design: go on
            continue
        try:
            while res is None:
                res = eng.poll()
                if res is None:
                    prog.tick(); time.sleep(0.04)
        except Exception as ex:
            err = ex
        finally:
            eng.kill()


STEPS = {'facets': ('edges that were fillets or chamfers', 18), 'edge': ('true round shapes', 26), 'prim': ('round holes, pins and arcs', 34),
         'cyl': ('chamfers and countersinks', 42), 'cone': ('tapers', 46), 'taper': ('fillets and ball ends', 52),
         'torus': ('free-form areas', 60), 'blend': ('moving joints', 74)}


def _engine_all(mb, tag, env, prog, ang, flat, fuse, cyl, cone, edge, joints, max_faces, eskip, facets):
    """All engine steps in one background process (mts_all.py). Yields the running Engine, returns its result dict."""
    args = [mb, '--dir', WORK, '--tag', tag, '--ang', str(ang), '--flat', str(flat), '--fuse', str(fuse), '--max-faces', str(max_faces)]
    args += ([] if cyl else ['--no-cyl']) + ([] if cone else ['--no-cone']) + ([] if edge else ['--no-edge'])
    args += ([] if joints else ['--no-joints']) + (['--skip=' + ';'.join(eskip)] if eskip else []) + (['--facets', facets] if facets else [])

    def line(l):
        w = l.split()
        if len(w) >= 2 and w[0] == 'step' and w[1] in STEPS:
            prog.say('Looking for %s ...' % STEPS[w[1]][0], STEPS[w[1]][1])
    prog.say('Looking for flat faces ...', 4)
    rc, txt = yield Engine('mts_all.py', args, env, line)
    if rc == 3:
        raise RuntimeError('This mesh needs more memory than the computer can spare. Nothing was changed. Make it lighter first: '
                           'Mesh > Modify > Reduce.')
    if rc != 0:
        raise RuntimeError('The engine stopped with an error. Nothing was changed.\n' + txt[-1500:])
    return json.load(open(os.path.join(WORK, 'all_%s.json' % tag), encoding='utf-8'))


def _tess(body, tol):
    c = body.meshManager.createMeshCalculator(); c.surfaceTolerance = tol
    m = c.calculate(); X = m.nodeCoordinatesAsDouble; I = m.nodeIndices
    v = a = 0.0
    for k in range(0, len(I), 3):
        i, j, l = 3 * I[k], 3 * I[k + 1], 3 * I[k + 2]
        ax, ay, az = X[i], X[i + 1], X[i + 2]; bx, by, bz = X[j], X[j + 1], X[j + 2]; cx, cy, cz = X[l], X[l + 1], X[l + 2]
        nx = (by - ay) * (cz - az) - (bz - az) * (cy - ay); ny = (bz - az) * (cx - ax) - (bx - ax) * (cz - az)
        nz = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
        v += ax * nx + ay * ny + az * nz; a += (nx * nx + ny * ny + nz * nz) ** 0.5
    return 1000 * v / 6, 100 * a / 2


def solid_volume(body):
    """(volume mm3, Fusion's own number mm3), the first from the triangles Fusion draws the body with.  Fusion's own number
    can be off when a body has very thin faces, and it does not notice a face that is drawn wrong; the triangles do."""
    own = body.volume * 1000
    try:
        v, a = _tess(body, 0.0005)                            # 0.005 mm
        t = 0.0003 * abs(v) / max(a, 1e-9)                    # small parts: finer, so the chord error stays under 0.2 %
        if 0.7 * 0.0005 * 10 * a > 0.002 * abs(v):
            v, a = _tess(body, max(0.00005, min(0.0005, t)))
    except Exception:
        return own, own
    return (own if abs(own - v) <= 0.0005 * abs(v) else v), own


def _edges_on(body, segs, tol=0.008, comp=None):
    """B-rep edges of `body` that lie on the line pieces `segs` (mm). Returns (edges, their length in mm)."""
    S = [((a[0] / 10, a[1] / 10, a[2] / 10), (b[0] / 10, b[1] / 10, b[2] / 10)) for a, b in segs]

    def dist(p):
        best = 1e9
        for a, b in S:
            d = (b[0] - a[0], b[1] - a[1], b[2] - a[2]); w = (p[0] - a[0], p[1] - a[1], p[2] - a[2])
            l2 = d[0] * d[0] + d[1] * d[1] + d[2] * d[2]
            u = 0.0 if l2 < 1e-18 else max(0.0, min(1.0, (w[0] * d[0] + w[1] * d[1] + w[2] * d[2]) / l2))
            q = (w[0] - u * d[0], w[1] - u * d[1], w[2] - u * d[2])
            best = min(best, q[0] * q[0] + q[1] * q[1] + q[2] * q[2])
            if best < 1e-10:
                break
        return best ** 0.5

    def on(e):
        try:
            pts = [e.startVertex.geometry, e.endVertex.geometry]
            if any(dist((q.x, q.y, q.z)) > tol for q in pts):
                return False
            ev = e.evaluator
            ok, t0, t1 = ev.getParameterExtents()
            for k in (0.1, 0.3, 0.5, 0.7, 0.9):
                ok, q = ev.getPointAtParameter(t0 + (t1 - t0) * k)
                if ok:
                    pts.append(q)
        except Exception:
            return False
        return len(pts) >= 5 and all(dist((q.x, q.y, q.z)) <= tol for q in pts[2:])
    out, ln = [], 0.0
    want = 10 * sum(sum((a[k] - b[k]) ** 2 for k in range(3)) ** 0.5 for a, b in S)
    if comp is not None:                                      # quick: ask Fusion which edge runs through a point
        try:
            seen = set(); K = adsk.fusion.BRepEntityTypes.BRepEdgeEntityType
            for n in (1, 2, 4, 8):
                for a, b in S:
                    for k in range(n):
                        u = (k + 0.5) / n
                        c = comp.findBRepUsingPoint(adsk.core.Point3D.create(*[a[m] + u * (b[m] - a[m]) for m in range(3)]), K, tol, False)
                        for e in c:
                            if e.body == body and e.tempId not in seen:
                                seen.add(e.tempId)
                                if on(e):
                                    out.append(e); ln += e.length * 10
                if abs(ln - want) <= 0.03 * want + 0.05:
                    return out, ln
        except Exception:
            pass
        out, ln = [], 0.0
    for e in body.edges:
        if on(e):
            out.append(e); ln += e.length * 10
    return out, ln


class EdgeFail(RuntimeError):
    """A true fillet / chamfer could not be made; .ids = the features (mts_edge.py ids) to leave alone next time."""
    def __init__(self, msg, ids=()):
        RuntimeError.__init__(self, msg); self.ids = list(ids)


def _off_faces(faces, pts, tol):
    """Share of the mesh points `pts` (mm) further than tol (mm) from every one of `faces`."""
    bad = 0
    for p in pts:
        q = adsk.core.Point3D.create(p[0] / 10, p[1] / 10, p[2] / 10); best = 1e9
        for f in faces:
            try:
                ev = f.evaluator
                ok, uv = ev.getParameterAtPoint(q)
                ok2, s = ev.getPointAtParameter(uv) if ok else (False, None)
                if ok2:
                    best = min(best, q.distanceTo(s) * 10)
            except Exception:
                pass
            if best <= tol:
                break
        bad += best > tol
    return bad / float(max(1, len(pts)))


def apply_edge_features(comp, body, feats):
    """True Fusion fillets / chamfers on the sharp edges mts_edge.py made (applied in reverse order of removal).
    Returns (body, features made, report lines); raises when an edge is not found or Fusion refuses."""
    todo = list(reversed(feats)); made = []; lines = []; failed = []; why = ''; solo = False
    while todo:
        k0 = (todo[0]['kind'], todo[0]['size']); run = []
        while todo and (todo[0]['kind'], todo[0]['size']) == k0:
            run.append(todo.pop(0))
        while run:
            coll = adsk.core.ObjectCollection.create(); rest = []; tot = 0.0
            for f in run:
                if solo and coll.count:
                    rest.append((f, 0.0, 0.0)); continue
                es, ln = _edges_on(body, f['segs'], comp=comp)
                want = sum(sum((a[k] - b[k]) ** 2 for k in range(3)) ** 0.5 for a, b in f['segs'])
                if es and abs(ln - want) <= 0.03 * want + 0.05:
                    for e in es:
                        coll.add(e)
                    tot += ln
                else:
                    rest.append((f, ln, want))
            if coll.count == 0:
                why = why or '%s %.2f mm: edge not found on the solid (%.1f of %.1f mm)' % (k0[0], k0[1], rest[0][1], rest[0][2])
                failed += [x[0].get('id') for x in rest]; break
            used = [f for f in run if all(f is not x[0] for x in rest)]
            val = adsk.core.ValueInput.createByReal(k0[1] / 10.0); note = ''
            try:
              if k0[0] == 'fillet':
                  fi = comp.features.filletFeatures.createInput()
                  try:
                      fi.edgeSetInputs.addConstantRadiusEdgeSet(coll, val, False)
                  except AttributeError:
                      fi.addConstantRadiusEdgeSet(coll, val, False)
                  ft = comp.features.filletFeatures.add(fi)
              else:
                  ci = comp.features.chamferFeatures.createInput2()
                  ci.chamferEdgeSets.addEqualDistanceChamferEdgeSet(coll, val, False)
                  ft = comp.features.chamferFeatures.add(ci)
            except Exception as ex:
                if len(used) > 1:                             # one of the group is refused: one at a time
                    solo = True; continue
                ft = None
                if k0[0] == 'fillet':
                    # a corner tighter than the radius sits in the run: fillet the long edges only and let the
                    # fillet roll over the short corner pieces by itself
                    es = [coll.item(i) for i in range(coll.count)]
                    big = [e for e in es if e.length * 10 > 2 * k0[1]]
                    if big and len(big) < len(es):
                        c2 = adsk.core.ObjectCollection.create()
                        for e in big:
                            c2.add(e)
                        try:
                            fi = comp.features.filletFeatures.createInput()
                            fi.edgeSetInputs.addConstantRadiusEdgeSet(c2, val, False)
                            ft = comp.features.filletFeatures.add(fi)
                            left = _edges_on(ft.bodies.item(0), used[0]['segs'])[1]
                            if left > 0.05:
                                ft.deleteMe(); ft = None
                            else:
                                note = ' (long edges picked, %d short corner piece(s) rolled over)' % (len(es) - len(big))
                        except Exception:
                            ft = None
            if ft is None:
                why = why or '%s %.2f mm: Fusion refused it' % (k0[0], k0[1])
                failed.append(used[0].get('id')); run = [f for f, _, _ in rest]; continue
            made.append(ft)
            try:
                ft.name = 'Mesh to Solid: %s %.4g mm' % (k0[0], k0[1])
                body = ft.bodies.item(0)
            except Exception:
                pass
            try:
                ff = [f for f in ft.faces]
            except Exception:
                ff = []
            if ff:                                            # the new faces must lie on the mesh's own fillet / chamfer
                tol = max(0.03, 0.06 * k0[1])
                off = [(f, _off_faces(ff, f.get('pts', []), tol)) for f in used]
                badf = [(f, s) for f, s in off if s > 0.03]
                if badf:
                    why = why or '%s %.2f mm: %.0f%% of the mesh points are off the new faces' % (k0[0], k0[1], 100 * badf[0][1])
                    failed += [f.get('id') for f, _ in badf]
            lines.append('true %s %.4g mm on %d edge(s), %.1f mm long%s' % (k0[0], k0[1], coll.count, tot, note))
            run = [f for f, _, _ in rest]
    if failed:
        raise EdgeFail(why, failed)
    return body, made, lines


def steps(mesh_body, comp=None, ang=0.5, flat=0.005, name=None, cyl=True, fuse=0.0, cone=True, joints=True,
          vol_tol=0.005, max_faces=6000, edge=True, eskip=(), prog=None):
    """The conversion as a generator: yields an Engine each time it waits for one, wants (exit code, text) back;
    yields None just before it changes the design."""
    return _facets_to_solid(mesh_body, comp, ang, flat, name, cyl, fuse, cone, joints, vol_tol, max_faces, edge, eskip,
                            prog or Progress('', False))


def solid_steps(meshes, smooth=True, round_=True, hide=True, prog=None):
    """One click: every picked mesh body -> solid bodies, as a generator (see steps). Returns (bodies, summary, report)."""
    prog = prog or Progress('', False)
    bodies, rep, tot = [], [], {}
    for m in meshes:
        made, r = yield from steps(m, fuse=0.05 if smooth else 0.0, cyl=round_, cone=round_, prog=prog)
        last = facets_to_solid.last
        bodies += made; rep += ['== %s ==' % m.name] + r
        for k, v in last.items():
            tot[k] = max(tot.get(k, 0), v, key=abs) if k in ('worst_vol_pct', 'smooth_worst_mm') else tot.get(k, 0) + v
        if hide and made and last['failed'] == 0:
            try:
                m.isLightBulbOn = False
            except Exception:
                pass
    path = os.path.join(WORK, 'last_report.txt')
    with open(path, 'w', encoding='utf-8') as fo:
        fo.write('\n'.join(rep))
    s = ['%d of %d shell(s) are solid bodies.' % (tot.get('solid', 0), tot.get('shells', 0)),
         '%d faces: %d true cylinder faces, %d cone faces, %d fillet / ball faces.' % (tot.get('faces', 0), tot.get('cyl', 0), tot.get('cone', 0), tot.get('torus', 0)),
         'Largest volume difference to the mesh: %+.3f %%.' % tot.get('worst_vol_pct', 0)]
    if tot.get('smooth_patches'):
        s.append('Sculpted mesh: %d smooth curved patches, at most %.2f mm from the mesh.' % (tot['smooth_patches'], tot['smooth_worst_mm']))
    if tot.get('pockets'):
        s.append('%d closed pocket(s) inside the part cut out.' % tot['pockets'])
    if tot.get('fillets') or tot.get('chamfers'):
        s.append('%d true fillet(s) and %d true chamfer(s) made as real Fusion features.' % (tot.get('fillets', 0), tot.get('chamfers', 0)))
    if tot.get('blend'):
        s.append('%d free-form blend area(s) made into smooth fitted faces.' % tot['blend'])
    if tot.get('kept_faceted'):
        s.append('%d curved area(s) still faceted (%d small flat faces): no smooth face fits them closely enough.' % (tot['kept_faceted'], tot.get('facet_faces', 0)))
    if tot.get('fallback'):
        s.append('%d shell(s): round faces did not hold, exact flat faces used.' % tot['fallback'])
    if tot.get('failed'):
        s.append('%d shell(s) FAILED, the mesh is left visible.' % tot['failed'])
    if tot.get('joints'):
        s.append('%d moving joint(s) found (see report).' % tot['joints'])
    s.append('%.0f s. Full report: %s' % (tot.get('seconds', 0), path))
    return bodies, '\n'.join(s), rep


def facets_to_solid(mesh_body, comp=None, ang=0.5, flat=0.005, name=None, cyl=True, fuse=0.0, cone=True, joints=True,
                    vol_tol=0.005, max_faces=6000, edge=True, eskip=(), progress=True):
    """Mesh body -> solid bodies (one per shell) in a base feature of `comp`. Returns (bodies, report); counts in
    facets_to_solid.last.

    The engine (mts_all.py: flat faces, cylinders, cones, tapers, fillet faces, free-form faces) runs in one background
    process; Fusion only builds the finished solid.  Safety net per shell: if the round version does not build, is not
    solid or its volume is more than vol_tol off the mesh, an earlier step of that shell is used instead (and reported)."""
    prog = Progress('Mesh to Solid: ' + (name or mesh_body.name), progress)
    try:
        with Awake():
            _tidy_work()
            return drive(steps(mesh_body, comp, ang, flat, name, cyl, fuse, cone, joints, vol_tol, max_faces, edge, eskip, prog), prog)
    finally:
        prog.hide()


def _cut_pockets(tb, H):
    """Closed pockets H = [(body number, temporary solid, ...)] cut out of the temporary solid tb: (solid, its volume) or (None, why)."""
    try:
        tm = adsk.fusion.TemporaryBRepManager.get(); t2 = tm.copy(tb); want = solid_volume(tb)[0]
        for h in H:
            want -= solid_volume(h[1])[0]
            if not tm.booleanOperation(t2, h[1], adsk.fusion.BooleanTypes.DifferenceBooleanType):
                return None, 'Fusion refused pocket %d' % h[0]
        v = solid_volume(t2)[0]
        if not t2.isSolid or t2.lumps.count != 1 or abs(v - want) > 0.001 * abs(want):
            return None, 'volume %.1f mm3 instead of %.1f' % (v, want)
        return t2, v
    except Exception as ex:
        return None, str(ex)[:120]


def _tidy_work(days=7):
    """Old working files of this add-in in the temp folder (each conversion leaves some MB)."""
    try:
        for f in os.listdir(WORK):
            if f.split('_')[0] in ('mesh', 'facets', 'edge', 'cyl', 'cone', 'taper', 'torus', 'blend', 'all', 'smooth', 'run') \
                    and f.rsplit('.', 1)[-1] in ('bin', 'json', 'log', 'part', 'sat'):
                p = os.path.join(WORK, f)
                if time.time() - os.path.getmtime(p) > days * 86400:
                    os.remove(p)
    except Exception:
        pass


def _facets_to_solid(mesh_body, comp, ang, flat, name, cyl, fuse, cone, joints, vol_tol, max_faces, edge, eskip, prog,
                     facets='', t0=None):
    t0 = t0 or time.time()
    try:
        mesh_body = mesh_body.nativeObject or mesh_body       # in a moved component: work in the component's own space
    except Exception:
        pass
    comp = comp or mesh_body.parentComponent
    tag = '%d' % (time.time() * 1000); pre_blend = None
    env = mts_setup.clean_env()
    mb = _mesh_bin(mesh_body)
    A = yield from _engine_all(mb, tag, env, prog, ang, flat, fuse, cyl, cone, edge, joints, max_faces, eskip, facets)
    nf = A['nf']; t_eng = time.time() - t0
    out = flat_json = A['steps'][0]['file']
    J0 = json.load(open(flat_json, encoding='utf-8'))
    skipped = [x for x in J0.get('report', []) if 'skip' in x]
    if not J0['bodies']:
        raise RuntimeError('"%s" is not a closed mesh (%s), so it cannot become a solid yet. Repair it first: Mesh > Prepare > '
                           'Repair. Nothing was changed.' % (mesh_body.name, '; '.join(sorted({x['skip'] for x in skipped})) or 'empty'))
    if A['sculpted']:                                         # organic / sculpted mesh: a build this size hangs Fusion
        return (yield from smooth_to_solid(mesh_body, comp, name, mb, env, tag, t0, nf, vol_tol, prog=prog))
    cyl_rep = []; efeats = {}; chain = []                     # chain: each step's result, for the step-back safety net
    for st in A['steps'][1:]:
        if st['step'] == 'joints':
            continue
        if st['step'] == 'edge':                              # edge fillets / chamfers -> sharp edges + real features
            if st['ok'] and st['file']:
                out = st['file']; chain.append(out); cyl_rep += st['lines']
                for f in json.load(open(out, encoding='utf-8')).get('edge_features', []):
                    efeats.setdefault(f['body'], []).append(f)
            continue
        cyl_rep += st['lines']
        if st['ok'] and st['file']:
            if st['step'] == 'blend':
                pre_blend = out; out = st['file']
            else:
                out = st['file']; chain.append(out)
    jrep = ['joint: ' + l.split(' eig ')[0].strip() for l in A.get('joints', []) if l.strip()]
    res = json.load(open(out, encoding='utf-8'))
    nf2 = sum(len(b_['F']) for b_ in res['bodies'])
    if nf > max_faces and nf2 > max_faces:                    # the round faces did not bring it down: sculpted after all
        return (yield from smooth_to_solid(mesh_body, comp, name, mb, env, tag, t0, nf2, vol_tol, prog=prog))
    t_eng = time.time() - t0
    yield None
    _same_mesh(mesh_body, mb)
    t_wait = time.time() - t0 - t_eng                         # (the user was busy with something else)
    prog.say('Building the solid in Fusion ...', 78)
    alt = json.load(open(pre_blend, encoding='utf-8')) if pre_blend else None    # the same bodies before the free-form faces (first fallback)
    base = res if out == flat_json else J0
    shr = [x for x in J0.get('report', []) if 'skip' not in x]
    mvol = {i: x.get('mesh_vol') for i, x in enumerate(shr)}
    pocket = {i: x['pocket_in'] for i, x in enumerate(shr) if x.get('pocket_in') is not None and len(shr) == len(res['bodies'])}
    holes = {}                                                # body -> the closed pockets inside it (built first, cut out of it)
    des = adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)
    bf = comp.features.baseFeatures.add() if des.designType == adsk.fusion.DesignTypes.ParametricDesignType else None
    if bf:
        bf.startEdit()
    made, rep = [], []
    stats = {'shells': len(res['bodies']) - len(pocket), 'solid': 0, 'fallback': 0, 'failed': 0, 'cyl': 0, 'cone': 0, 'faces': 0,
             'worst_vol_pct': 0.0}

    svol = {i: fs[0].get('sharp_vol') for i, fs in efeats.items()}   # sharp-edged bodies: volume before the real fillets
    recs = []; cancelled = False; broke = None

    def good(tb, i, flat_=False):
        mv = mvol.get(i) if flat_ or not svol.get(i) else svol[i]
        return tb is not None and tb.isSolid and (not mv or abs(solid_volume(tb)[0] - mv) <= vol_tol * abs(mv))
    try:
        order = sorted(range(len(res['bodies'])), key=lambda i: (i not in pocket, i))
        for k_, i in enumerate(order):
            b = res['bodies'][i]
            prog.say('Building solid %d of %d in Fusion (%d faces) ...' % (k_ + 1, len(order), len(b['F'])), 78 + 14.0 * k_ / len(order))
            nm = '%s %d' % (name or mesh_body.name, i) if stats['shells'] > 1 else (name or mesh_body.name) + ' solid'
            tb, note = None, ''
            try:
                tb = brep_from_facets(b)
            except Exception as ex:
                note = str(ex)[:120]
            if not good(tb, i) and alt and any('nurbs' in f for f in b['F']):
                try:                                          # free-form faces did not hold: the body without them
                    t2 = brep_from_facets(alt['bodies'][i])
                    if good(t2, i):
                        tb, b = t2, alt['bodies'][i]; note = 'free-form faces did not hold, blends kept faceted'
                        stats['blend_failed'] = stats.get('blend_failed', 0) + 1
                except Exception:
                    pass
            if not good(tb, i):                               # step back one engine step at a time (a build is seconds)
                for sp in reversed(chain):
                    if sp in (out, pre_blend):                # already tried above
                        continue
                    try:
                        b2 = json.load(open(sp, encoding='utf-8'))['bodies'][i]
                        t2 = brep_from_facets(b2)
                        if good(t2, i):
                            tb, b = t2, b2; stats['stepback'] = stats.get('stepback', 0) + 1
                            note = 'the last round faces did not hold here, kept the round faces up to "%s"' % os.path.basename(sp).split('_')[0]
                            break
                    except Exception:
                        pass
            if not good(tb, i) and b is not base['bodies'][i]:
                try:                                          # safety net: the exact flat-faced shell
                    t2 = brep_from_facets(base['bodies'][i])
                    if good(t2, i, True) or tb is None or (t2.isSolid and not tb.isSolid):
                        tb = t2; b = base['bodies'][i]; stats['fallback'] += 1; svol.pop(i, None); efeats.pop(i, None)
                        note = 'round faces did not hold here, flat faces used ' + note
                except Exception as ex:
                    note += ' / flat version failed too: ' + str(ex)[:120]
            if tb is None:
                stats['failed'] += 1; rep.append('%s FAILED: %s' % (nm, note)); continue
            nc = sum(1 for f in b['F'] if 'cyl' in f); nk = sum(1 for f in b['F'] if 'cone' in f)
            nt = sum(1 for f in b['F'] if 'torus' in f or 'sphere' in f)
            stats['cyl'] += nc; stats['cone'] += nk; stats['torus'] = stats.get('torus', 0) + nt
            stats['blend'] = stats.get('blend', 0) + sum(1 for f in b['F'] if 'nurbs' in f)
            try:
                fg = facet_groups(b)
            except Exception:
                fg = (0, 0)
            stats['facet_groups'] = stats.get('facet_groups', 0) + fg[0]; stats['facet_faces'] = stats.get('facet_faces', 0) + fg[1]
            if i in pocket and not tb.isSolid:
                stats['shells'] += 1
            elif i in pocket:                                 # kept until its body is there, then cut out of it
                holes.setdefault(pocket[i], []).append((i, tb, nm, nc, nk, nt, note)); continue
            mine = [(i, tb, nm, nc, nk, nt, note)]
            if holes.get(i):
                prog.say('Cutting out %d closed pocket(s) inside the part ...' % len(holes[i]), 92)
                t2, n2 = _cut_pockets(tb, holes[i])
                if t2 is not None:
                    ids = [h[0] for h in holes[i]]
                    note = ' | '.join([x for x in [note] + ['pocket %d: %s' % (h[0], h[6]) for h in holes.pop(i) if h[6]] if x])
                    mvol[i] = mvol[i] - sum(mvol[h] for h in ids); stats['pockets'] = stats.get('pockets', 0) + len(ids)
                    if svol.get(i) or any(svol.get(h) for h in ids):
                        svol[i] = n2
                    fs_ = [f for h in ids for f in efeats.pop(h, [])]
                    if fs_:
                        efeats[i] = efeats.get(i, []) + fs_   # (an edge of a pocket is an edge of the body round it)
                    mine = [(i, t2, nm, nc, nk, nt, (note + ' | ' if note else '') + '%d closed pocket(s) inside cut out' % len(ids))]
                else:
                    mine += holes.pop(i); stats['shells'] += len(mine) - 1
                    rep.append('%s: the closed pockets inside could not be cut out (%s), they are separate bodies' % (nm, n2))
            for j, tb, nm, nc, nk, nt, note in mine:
                nb = comp.bRepBodies.add(tb, bf) if bf else comp.bRepBodies.add(tb)
                nb.name = nm
                made.append(nb)
                stats['faces'] += nb.faces.count; stats['solid'] += bool(nb.isSolid)
                recs.append([len(made) - 1, j, nc, nk, nt, note])
    except Cancelled:
        cancelled = True
    except Exception as ex:                                   # unexpected: nothing half-made stays behind
        broke = ex
    finally:
        if bf:
            bf.finishEdit()
            bf.name = 'Mesh to Solid: ' + (name or mesh_body.name)
    ffeat = []

    def undo():
        for x in list(reversed(ffeat)) + ([bf] if bf else list(made)):
            try:
                x.deleteMe()
            except Exception:
                pass
    if broke is not None:
        undo()
        raise broke
    if cancelled:
        undo()
        raise Cancelled('Cancelled. Nothing was changed.')
    t_build = time.time() - t0 - t_eng - t_wait
    try:                                                      # real fillets / chamfers back on the sharp edges
        for rc in recs:
            fs = efeats.get(rc[1])
            if not fs:
                continue
            f0 = made[rc[0]].faces.count
            prog.say('Adding the real fillets and chamfers ...', 94)
            made[rc[0]], fm, lines = apply_edge_features(comp, made[rc[0]], fs)
            ffeat += fm
            nb = made[rc[0]]; mv = mvol.get(rc[1])
            if not nb.isSolid or (mv and abs(solid_volume(nb)[0] - mv) > vol_tol * abs(mv)):
                raise RuntimeError('volume %.1f mm3 after the fillets, mesh %.1f' % (solid_volume(nb)[0], mv or 0))
            stats['faces'] += nb.faces.count - f0
            stats['fillets'] = stats.get('fillets', 0) + sum(1 for f in fs if f['kind'] == 'fillet')
            stats['chamfers'] = stats.get('chamfers', 0) + sum(1 for f in fs if f['kind'] == 'chamfer')
            rc[5] = (rc[5] + ' | ' if rc[5] else '') + '; '.join(lines)
    except Cancelled:
        undo()
        raise
    except Exception as ex:                                   # never worse: undo and build the old way (fillets as faces)
        why = str(ex)[:200]
        undo()
        ids = [x for x in getattr(ex, 'ids', []) if x and x not in eskip]
        again = bool(ids) and len(eskip) < 12                  # leave just that one alone and try again
        made, rep = yield from _facets_to_solid(mesh_body, comp, ang, flat, name, cyl, fuse, cone, joints, vol_tol, max_faces, again,
                                     tuple(eskip) + tuple(ids) if again else (), prog, flat_json, t0)
        rep.insert(0, '%d fillet(s) / chamfer(s) kept as fitted faces (%s)' % (len(ids), why) if again else
                   'true fillets / chamfers not used (%s): fillets kept as fitted faces' % why)
        return made, rep
    for k, i, nc, nk, nt, note in recs:
        nb = made[k]
        vol, own = solid_volume(nb)
        mv = mvol.get(i); pct = 100 * (vol / mv - 1) if mv else 0.0
        if abs(own - vol) > 0.002 * abs(vol):
            note = (note + ' | ' if note else '') + "Fusion's own volume number is %.1f mm3 (it misreads a few very thin faces)" % own
        if abs(pct) > abs(stats['worst_vol_pct']):
            stats['worst_vol_pct'] = pct
        rep.append('%s: %d faces (%d cylinder, %d cone, %d torus/sphere), %s, %.1f mm3 (%+.3f%% vs mesh)%s' % (
            nb.name, nb.faces.count, nc, nk, nt, 'solid' if nb.isSolid else 'NOT solid', vol, pct,
            ' | ' + note if note else ''))
    try:                                                      # groups one step gave up on and a later step converted
        stale = set(json.load(open(out, encoding='utf-8')).get('stale_lines', []))
        cyl_rep = [l for l in cyl_rep if l not in stale]
    except Exception:
        pass
    stats['kept_faceted'] = stats.get('facet_groups', 0)       # what is really left in the solids, not what steps logged
    stats['joints'] = len(jrep); stats['seconds'] = round(time.time() - t0 - t_wait, 1)
    for x in skipped:
        rep.append('a part of the mesh was left out (%s, %d triangles)' % (x['skip'], x.get('tris', 0)))
        stats['failed'] += x.get('tris', 0) >= 20 or x['skip'] == 'not watertight'
    rep += cyl_rep + jrep
    rep.append('%.1f s (engine %.1f s in the background, building in Fusion %.1f s)' % (time.time() - t0 - t_wait, t_eng, t_build))
    facets_to_solid.last = stats
    return made, rep


SMOOTH = os.path.join(ENGINE_DIR, 'mts_smooth.py')


def brep_from_patches(o, heal=False, v_outer=False):
    """Net of bicubic Bezier patches (mts_smooth.py) -> temporary BRep body. Neighbouring faces share one cubic edge
    curve, so the net closes into a solid. o = {V, quads, patches[f][iu][jv] = xyz mm}."""
    bd = adsk.fusion.BRepBodyDefinition.create()
    bd.doFullHealing = heal
    sh = bd.lumpDefinitions.add().shellDefinitions.add()
    V = [bd.createVertexDefinition(_pt(p)) for p in o['V']]
    kn = [0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0]
    op = adsk.core.NurbsSurfaceProperties.OpenNurbsSurface
    E = {}

    def edge(a, b, cps):
        k = (min(a, b), max(a, b))
        if k not in E:
            pts = cps if a < b else cps[::-1]
            E[k] = bd.createEdgeDefinitionByCurve(V[k[0]], V[k[1]], adsk.core.NurbsCurve3D.createNonRational(
                [_pt(p) for p in pts], 3, kn, False))
        return E[k], a > b
    for q, p in zip(o['quads'], o['patches']):
        cp = [_pt(p[i][j]) for j in range(4) for i in range(4)] if v_outer else [_pt(p[i][j]) for i in range(4) for j in range(4)]
        fd = sh.faceDefinitions.add(adsk.core.NurbsSurface.create(3, 3, 4, 4, cp, kn, kn, [], op, op), False)
        cd = fd.loopDefinitions.add().bRepCoEdgeDefinitions
        sides = ([p[i][0] for i in range(4)], [p[3][j] for j in range(4)],
                 [p[i][3] for i in (3, 2, 1, 0)], [p[0][j] for j in (3, 2, 1, 0)])
        for k in range(4):
            cd.add(*edge(q[k], q[(k + 1) % 4], sides[k]))
    body = bd.createBody()
    if body is None:
        raise RuntimeError('BRepBodyDefinition failed: %s' % (list(bd.outcomeInfo) if bd.outcomeInfo else '?'))
    return body


def curved_defs(o, prog=None):
    """Net of curved triangle patches and flat faces (mts_curved.py) -> one BRepBodyDefinition per outer shell (a hollow
    belongs to the shell around it). A generator: the work can be done in slices."""
    P = adsk.core.Point3D.create; kn = [0.0] * 4 + [1.0] * 4; op = adsk.core.NurbsSurfaceProperties.OpenNurbsSurface
    curve = adsk.core.NurbsCurve3D.createNonRational; surf = adsk.core.NurbsSurface.create
    V, E, Q = o['V'], o['E'], o['Q']
    outer = sorted(set(o['home'])); defs = {}; shells = {}; vd = {}; ed = {}; vp = {}; qp = {}
    for h in outer:
        bd = defs[h] = adsk.fusion.BRepBodyDefinition.create(); bd.doFullHealing = False
        lump = bd.lumpDefinitions.add()
        for k in [h] + [k for k, x in enumerate(o['home']) if x == h and k != h]:
            shells[k] = (bd, lump.shellDefinitions.add())

    def vpt(v):
        if v not in vp:
            x, y, z = V[v]; vp[v] = P(x / 10, y / 10, z / 10)
        return vp[v]

    def ept(e):                                               # its four control points, from E[e][0] to E[e][1]
        if e not in qp:
            (a, b, c), (d, f, g) = Q[e][1:3]
            qp[e] = (vpt(E[e][0]), P(a / 10, b / 10, c / 10), P(d / 10, f / 10, g / 10), vpt(E[e][1]))
        return qp[e]

    def edge(bd, e):
        if e not in ed:
            a, b = E[e]
            for v in (a, b):
                if v not in vd:
                    vd[v] = bd.createVertexDefinition(vpt(v))
            p = ept(e); A, b1, b2, B = Q[e]; d = [B[k] - A[k] for k in range(3)]; L = sum(x * x for x in d) or 1e-30; off = 0.0
            for q in (b1, b2):
                w = [q[k] - A[k] for k in range(3)]; t = sum(x * y for x, y in zip(w, d)) / L
                off = max(off, sum((x - t * y) ** 2 for x, y in zip(w, d))) if 0 < t < 1 else 1.0
            c = adsk.core.Line3D.create(p[0], p[3]) if off < 1e-10 else curve(list(p), 3, kn, False)
            ed[e] = bd.createEdgeDefinitionByCurve(vd[a], vd[b], c)
        return ed[e]
    n = 0; tot = len(o['mid']) + len(o['planes'])
    for f in o['planes']:
        bd, sh = shells[f['shell']]; x, y, z = f['p']; N = f['n']
        fd = sh.faceDefinitions.add(adsk.core.Plane.create(P(x / 10, y / 10, z / 10), adsk.core.Vector3D.create(*N)), False)
        for L in f['loops']:
            cd = fd.loopDefinitions.add().bRepCoEdgeDefinitions
            for e, r in L:
                cd.add(edge(bd, e), bool(r))
            yield
    for m, sd, k in zip(o['mid'], o['sides'], o['shell']):
        bd, sh = shells[k]; a, b, c = [ept(e)[::-1] if r else ept(e) for e, r in sd]; w = [P(x / 10, y / 10, z / 10) for x, y, z in m]
        A = a[0]
        fd = sh.faceDefinitions.add(surf(3, 3, 4, 4, [A, A, A, A, a[1], w[0], w[1], c[2], a[2], w[2], w[3], c[1], *b], kn, kn, [], op, op), False)
        cd = fd.loopDefinitions.add().bRepCoEdgeDefinitions
        for e, r in sd:
            cd.add(edge(bd, e), bool(r))
        n += 1
        if n % 10 == 0:
            if prog and n % 500 == 0:
                prog.say('Preparing the solid: %d of %d faces ...' % (n, tot), 62 + 18 * n // tot)
            yield
    return [defs[h] for h in outer]


def make_bodies(defs, prog=None):
    r = []
    for k, bd in enumerate(defs):
        if prog:
            prog.say('Building the solid in Fusion ...', 82 + 8 * k // len(defs))
        b = bd.createBody()
        if b is None:
            raise RuntimeError('Fusion refused the faces (%s)' % (list(bd.outcomeInfo) if bd.outcomeInfo else '?'))
        r.append(b)
    return r


def load_bodies(path):
    """Solid bodies from a .sat file the engine wrote (about ten times faster than building the faces one by one)."""
    r = adsk.fusion.TemporaryBRepManager.get().createFromFile(path)
    if r is None or r.count == 0:
        raise RuntimeError('Fusion could not read the solid file')
    return list(r)


def _volume_of_many(body, near=None):
    """Volume (mm3) of a body with thousands of curved faces: Fusion's own number when it is within 1 % of near, else compared
    with the triangles Fusion draws it with (slower)."""
    own = body.volume
    if near and abs(own * 1000 / near - 1) < 0.01:
        return own * 1000
    try:
        v = _tess(body, 0.001 * max(abs(own) / max(body.area, 1e-9), 1e-3))[0]
        return own * 1000 if abs(v / 1000 - own) <= 0.005 * abs(own) else v
    except Exception:
        return own * 1000


def _curved(mb, out, env, prog, tag):
    """mts_curved.py on the mesh: its report and the solid file, or None (with the reason in _curved.why) when the older way has to do it."""
    _curved.why = ''

    def line(l):
        w = l.split(None, 2)
        if len(w) == 3 and w[0] == 'say' and w[1].isdigit():
            prog.say('Sculpted shape: %s ...' % w[2], 28 + int(w[1]) * 34 // 100)
    prog.say('Sculpted shape: reading it ...', 28)
    sat = out[:-5] + '.sat'
    for p in (out, sat):
        if os.path.exists(p):
            os.remove(p)
    rc, txt = yield Engine('mts_curved.py', [mb, '-o', out, '--sat', sat], env, line)
    if rc == 3:
        raise RuntimeError('This mesh needs more memory than the computer can spare. Nothing was changed. Make it lighter first: '
                           'Mesh > Modify > Reduce.')
    if rc != 0:
        _curved.why = (txt.strip().splitlines() or ['?'])[-1][:200]
        return None
    return json.loads(txt.strip().splitlines()[-1]), sat


def smooth_to_solid(mesh_body, comp, name, mb, env, tag, t0, nf=0, vol_tol=0.005, patches=4000, prog=None):
    """Sculpted mesh -> solid with smooth curved faces, sharp lines kept (mts_curved.py, read as a file or built face by face with
    curved_defs), or when that does not work the older way (mts_smooth.py + brep_from_patches). Nothing is added to the design unless the result is a solid
    within vol_tol of the mesh volume."""
    out = os.path.join(WORK, 'smooth_%s.json' % tag)
    bb = mesh_body.boundingBox
    diag = 10 * bb.minPoint.distanceTo(bb.maxPoint)                       # mm
    prog = prog or Progress('', False)
    o = yield from _curved(mb, out, env, prog, tag)
    note = []; tbs = []; t_eng = time.time() - t0; t_wait = t_build = 0.0

    def check(bs, q):
        mv = q.get('mesh_vol_mm3'); v = sum(_volume_of_many(b, mv if len(bs) == 1 else None) for b in bs); pct = 100 * (v / mv - 1) if mv else 0.0
        return all(b.isSolid for b in bs) and abs(pct) <= 100 * vol_tol, pct
    if o:
        q, sat = o; o = None
        for way in ('file', 'faces'):                         # the file first; face by face when Fusion does not like it
            t_prep = 0.0
            try:
                t1 = time.time()
                if way == 'faces':
                    with open(out, encoding='utf-8') as fh:
                        o = json.load(fh)
                    rc, defs = yield Slices(curved_defs(o, prog))
                    t_prep = time.time() - t1; t1 = time.time()
                prog.say('Building the solid in Fusion ...', 82)
                yield None
                _same_mesh(mesh_body, mb)
                t_wait += time.time() - t1; t1 = time.time()
                tbs = load_bodies(sat) if way == 'file' else make_bodies(defs, prog)
                defs = o = None
                prog.say('Checking the solid ...', 90)
                ok, pct = check(tbs, q); t_build = time.time() - t1
                if not ok:
                    note.append('the fine surface did not close into a correct solid (%s; solid: %s, volume %+.2f %%)' % (way, [b.isSolid for b in tbs][:5], pct)); tbs = []
                    continue
                note.append('engine %.1f s in the background, %sbuilding in Fusion %.1f s%s' % (
                    t_eng, '%.1f s preparing while you could go on, ' % t_prep if t_prep else '', t_build, '' if way == 'file' else ' (face by face)'))
                if q.get('folded_patches'):
                    note.append('%d tiny face(s) fold over: a cut right there may fail' % q['folded_patches'])
                try:
                    os.remove(sat)
                except Exception:
                    pass
                break
            except Cancelled:
                raise
            except RuntimeError as ex:
                if 'Nothing was changed' in str(ex) or 'no solid was made' in str(ex):
                    raise
                note.append(str(ex)[:200]); tbs = []
    else:
        note.append('the fine surface engine stopped: ' + _curved.why)
    if not tbs:                                               # the older way: fewer, larger patches
        prog.say('Sculpted shape: fitting smooth curved patches ...', 40)
        rc, txt = yield Engine('mts_smooth.py', [mb, '-o', out, '--tris', str(patches // 2), '--rebuild', '%.3f' % max(diag / 350.0, 0.05)], env)
        if rc != 0:
            raise RuntimeError('"%s" is a sculpted mesh and the smooth-surface engine could not handle it. Nothing was '
                               'changed.\n%s\n%s' % (mesh_body.name, '; '.join(note), txt[-600:]))
        o = json.load(open(out, encoding='utf-8')); q = o['report']
        if q.get('folded_patches'):
            raise RuntimeError('"%s": %d smooth patches fold over, so no solid was made. Nothing was changed. (%s)'
                               % (mesh_body.name, q['folded_patches'], '; '.join(note)))
        t1 = time.time()
        yield None
        _same_mesh(mesh_body, mb)
        t_wait += time.time() - t1
        prog.say('Building the solid in Fusion ...', 80)
        tbs = [brep_from_patches(o)]; ok, pct = check(tbs, q)
        if not ok:
            raise RuntimeError('"%s": the smooth surface did not close into a correct solid (solid: %s, volume %+.2f %% vs '
                               'mesh). Nothing was changed.' % (mesh_body.name, tbs[0].isSolid, pct))
    prog.say('Adding the solid to the design ...', 94)
    des = adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)
    bf = comp.features.baseFeatures.add() if des.designType == adsk.fusion.DesignTypes.ParametricDesignType else None
    made = []
    if bf:
        bf.startEdit()
    try:
        for k, tb in enumerate(tbs):
            nb = comp.bRepBodies.add(tb, bf) if bf else comp.bRepBodies.add(tb)
            nb.name = (name or mesh_body.name) + ' solid' + (' %d' % (k + 1) if len(tbs) > 1 else '')
            made.append(nb)
    finally:
        if bf:
            bf.finishEdit()
            bf.name = 'Mesh to Solid (smooth): ' + (name or mesh_body.name)
    faces = sum(b.faces.count for b in made)
    rep = ['%s: sculpted mesh%s -> %d smooth curved faces%s, %d solid bod%s, %.1f mm3 (%+.3f%% vs mesh)'
           % (made[0].name, ' (%d flat pieces)' % nf if nf else '', faces, ', %d of them flat' % q['flat_faces'] if q.get('flat_faces') else '',
              len(made), 'y' if len(made) == 1 else 'ies', sum(b.volume for b in made) * 1000, pct),
           'distance to the mesh: mean %.3f mm, 99 %% under %.3f mm, worst %.3f mm; seam kink 99 %% under %.1f deg, worst %.1f deg'
           % (q['dev_mean_mm'], q['dev_p99_mm'], q['dev_max_mm'], q['kink_p99_deg'], q['kink_max_deg'])] + note + [
           '%.1f s' % (time.time() - t0 - t_wait)]
    facets_to_solid.last = {'shells': len(made), 'solid': len(made), 'fallback': 0, 'failed': 0, 'cyl': 0, 'cone': 0, 'faces': faces,
                            'worst_vol_pct': pct, 'kept_faceted': 0, 'joints': 0, 'seconds': round(time.time() - t0 - t_wait, 1),
                            'smooth_patches': faces, 'smooth_worst_mm': q['dev_max_mm']}
    return made, rep
