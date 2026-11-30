"""Fusion side of NM Mesh to Solid (no numpy here: Fusion's Python has none).
Writes the mesh to mesh.bin, runs the engine (engine/mts_engine.py) in its own Python (mts_setup.py), draws the result.

Test from a script:  import mts_core; mts_core.section_to_sketch(mesh_body, plane, tol_mm=0.01)
"""
import os, json, array, subprocess, tempfile, time
import adsk.core, adsk.fusion

import mts_setup

ENGINE_DIR = mts_setup.engine_dir()          # engine/ inside the add-in, or the working folder MeshToSolid/
ENGINE = os.path.join(ENGINE_DIR, 'mts_engine.py')
WORK = os.path.join(tempfile.gettempdir(), 'nm_mesh_to_solid')
CM = 0.1


def _mesh_bin(body):
    """mesh.bin in world cm; cached per body + triangle count."""
    os.makedirs(WORK, exist_ok=True)
    tm = body.mesh
    n_tri = tm.triangleCount
    key = '%s_%d' % (abs(hash(body.entityToken)) % 10 ** 10, n_tri)
    path = os.path.join(WORK, 'mesh_%s.bin' % key)
    if os.path.exists(path):
        return path
    xyz = array.array('d', tm.nodeCoordinatesAsDouble)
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
FACETS = os.path.join(ENGINE_DIR, 'mts_facets.py')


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


def _eng(script, args, env):
    return subprocess.run([mts_setup.python(), '-E', '-s', os.path.join(ENGINE_DIR, script)] + args, cwd=ENGINE_DIR,
                          capture_output=True, text=True, timeout=900, env=env, creationflags=mts_setup.NO_WINDOW)


def _edges_on(body, segs, tol=0.008):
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
    out, ln = [], 0.0
    for e in body.edges:
        try:
            ev = e.evaluator
            ok, t0, t1 = ev.getParameterExtents()
            pts = [e.startVertex.geometry, e.endVertex.geometry]
            for k in (0.1, 0.3, 0.5, 0.7, 0.9):
                ok, q = ev.getPointAtParameter(t0 + (t1 - t0) * k)
                if ok:
                    pts.append(q)
        except Exception:
            continue
        if len(pts) >= 5 and all(dist((q.x, q.y, q.z)) <= tol for q in pts):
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
                es, ln = _edges_on(body, f['segs'])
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


def facets_to_solid(mesh_body, comp=None, ang=0.5, flat=0.005, name=None, cyl=True, fuse=0.0, cone=True, joints=True,
                    vol_tol=0.005, max_faces=6000, edge=True, eskip=()):
    """Mesh body -> solid bodies (one per shell) in a base feature of `comp`. Returns (bodies, report).

    Pipeline: mts_facets (flat faces, optional fuse of near-flat faces) -> mts_cyl (true cylinders / arcs) ->
    mts_cone (chamfers / countersinks).  Safety net per shell: if the round version does not build, is not solid or its
    volume is more than vol_tol off the mesh, the exact flat-faced version of that shell is used instead (and reported)."""
    t0 = time.time()
    comp = comp or mesh_body.parentComponent
    tag = '%d' % (time.time() * 1000); pre_blend = None
    out = os.path.join(WORK, 'facets_%s.json' % tag)
    env = mts_setup.clean_env()
    mb = _mesh_bin(mesh_body)
    r = _eng('mts_facets.py', [mb, '-o', out, '--ang', str(ang), '--flat', str(flat), '--fuse', str(fuse)], env)
    if r.returncode != 0:
        raise RuntimeError('facets engine failed:\n' + (r.stderr or r.stdout)[-2000:])
    flat_json = out
    nf = sum(len(b_['F']) for b_ in json.load(open(out))['bodies'])
    if nf > max_faces:                                        # organic / sculpted mesh: a build this size hangs Fusion
        return smooth_to_solid(mesh_body, comp, name, mb, env, tag, t0, nf, vol_tol)
    cyl_rep = []; efeats = {}
    if cyl and edge:                                          # edge fillets / chamfers -> sharp edges + real features (mts_edge.py)
        oe = os.path.join(WORK, 'edge_%s.json' % tag)
        r = _eng('mts_edge.py', [out, '-o', oe] + (['--skip', ';'.join(eskip)] if eskip else []), env)
        if r.returncode == 0:
            try:
                for f in json.load(open(oe)).get('edge_features', []):
                    efeats.setdefault(f['body'], []).append(f)
            except Exception:
                efeats = {}
            if efeats:
                out = oe; cyl_rep = r.stdout.strip().splitlines()
    if cyl:                                                   # faceted cylinders -> true cylinders + arcs
        out2 = os.path.join(WORK, 'cyl_%s.json' % tag)
        r = _eng('mts_cyl.py', [out, '-o', out2], env)
        if r.returncode == 0:
            out = out2; cyl_rep += r.stdout.strip().splitlines()
            if cone:                                          # chamfers / countersinks -> true cones
                out3 = os.path.join(WORK, 'cone_%s.json' % tag)
                r = _eng('mts_cone.py', [out, '-o', out3], env)
                if r.returncode == 0:
                    out = out3; cyl_rep += r.stdout.strip().splitlines()
                else:
                    cyl_rep.append('cone pass failed, cylinders only: ' + (r.stderr or r.stdout)[-300:])
                out4 = os.path.join(WORK, 'taper_%s.json' % tag)   # faceted tapers -> true cones (mts_taper.py)
                r = _eng('mts_taper.py', [out, '-o', out4], env)
                if r.returncode == 0:
                    out = out4; cyl_rep += r.stdout.strip().splitlines()
                else:
                    cyl_rep.append('taper pass failed, tapers stay faceted: ' + (r.stderr or r.stdout)[-300:])
                out5 = os.path.join(WORK, 'torus_%s.json' % tag)   # faceted fillets / ball ends -> torus / sphere (mts_torus.py)
                r = _eng('mts_torus.py', [out, '-o', out5], env)
                if r.returncode == 0:
                    out = out5; cyl_rep += r.stdout.strip().splitlines()
                else:
                    cyl_rep.append('torus pass failed, fillets stay faceted: ' + (r.stderr or r.stdout)[-300:])
                out6 = os.path.join(WORK, 'blend_%s.json' % tag)   # leftover facet areas -> fitted free-form faces (mts_blend.py)
                r = _eng('mts_blend.py', [out, '-o', out6], env)
                if r.returncode == 0:
                    pre_blend = out; out = out6; cyl_rep += r.stdout.strip().splitlines()
                else:
                    cyl_rep.append('blend pass failed, blends stay faceted: ' + (r.stderr or r.stdout)[-300:])
        else:
            cyl_rep += ['cylinder pass failed, planar only: ' + (r.stderr or r.stdout)[-300:]]
    jrep = []
    if joints and len(json.load(open(flat_json))['bodies']) > 1:   # where / how the parts articulate (needs 2+ shells)
        r = _eng('mts_joints.py', [mb, '-o', os.path.join(WORK, 'joints.json')], env)
        if r.returncode == 0:
            jrep = ['joint: ' + l.split(' eig ')[0].strip() for l in r.stdout.strip().splitlines() if l.strip()]
    res = json.load(open(out))
    alt = json.load(open(pre_blend)) if pre_blend else None    # the same bodies before the free-form faces (first fallback)
    base = res if out == flat_json else json.load(open(flat_json))
    mvol = {i: x.get('mesh_vol') for i, x in enumerate(base.get('report', []))}
    des = adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)
    bf = comp.features.baseFeatures.add() if des.designType == adsk.fusion.DesignTypes.ParametricDesignType else None
    if bf:
        bf.startEdit()
    made, rep = [], []
    stats = {'shells': len(res['bodies']), 'solid': 0, 'fallback': 0, 'failed': 0, 'cyl': 0, 'cone': 0, 'faces': 0,
             'worst_vol_pct': 0.0}

    svol = {i: fs[0].get('sharp_vol') for i, fs in efeats.items()}   # sharp-edged bodies: volume before the real fillets
    recs = []

    def good(tb, i, flat_=False):
        mv = mvol.get(i) if flat_ or not svol.get(i) else svol[i]
        return tb is not None and tb.isSolid and (not mv or abs(tb.volume * 1000 - mv) <= vol_tol * abs(mv))
    try:
        for i, b in enumerate(res['bodies']):
            nm = '%s %d' % (name or mesh_body.name, i) if len(res['bodies']) > 1 else (name or mesh_body.name) + ' solid'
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
            nb = comp.bRepBodies.add(tb, bf) if bf else comp.bRepBodies.add(tb)
            nb.name = nm
            made.append(nb)
            nc = sum(1 for f in b['F'] if 'cyl' in f); nk = sum(1 for f in b['F'] if 'cone' in f)
            nt = sum(1 for f in b['F'] if 'torus' in f or 'sphere' in f)
            stats['cyl'] += nc; stats['cone'] += nk; stats['faces'] += nb.faces.count; stats['solid'] += bool(nb.isSolid)
            stats['torus'] = stats.get('torus', 0) + nt
            stats['blend'] = stats.get('blend', 0) + sum(1 for f in b['F'] if 'nurbs' in f)
            try:
                fg = facet_groups(b)
            except Exception:
                fg = (0, 0)
            stats['facet_groups'] = stats.get('facet_groups', 0) + fg[0]; stats['facet_faces'] = stats.get('facet_faces', 0) + fg[1]
            recs.append([len(made) - 1, i, nc, nk, nt, note])
    finally:
        if bf:
            bf.finishEdit()
            bf.name = 'Mesh to Solid: ' + (name or mesh_body.name)
    ffeat = []
    try:                                                      # real fillets / chamfers back on the sharp edges
        for rc in recs:
            fs = efeats.get(rc[1])
            if not fs:
                continue
            f0 = made[rc[0]].faces.count
            made[rc[0]], fm, lines = apply_edge_features(comp, made[rc[0]], fs)
            ffeat += fm
            nb = made[rc[0]]; mv = mvol.get(rc[1])
            if not nb.isSolid or (mv and abs(nb.volume * 1000 - mv) > vol_tol * abs(mv)):
                raise RuntimeError('volume %.1f mm3 after the fillets, mesh %.1f' % (nb.volume * 1000, mv or 0))
            stats['faces'] += nb.faces.count - f0
            stats['fillets'] = stats.get('fillets', 0) + sum(1 for f in fs if f['kind'] == 'fillet')
            stats['chamfers'] = stats.get('chamfers', 0) + sum(1 for f in fs if f['kind'] == 'chamfer')
            rc[5] = (rc[5] + ' | ' if rc[5] else '') + '; '.join(lines)
    except Exception as ex:                                   # never worse: undo and build the old way (fillets as faces)
        why = str(ex)[:200]
        for ft in reversed(ffeat):
            try:
                ft.deleteMe()
            except Exception:
                pass
        try:
            if bf:
                bf.deleteMe()
            else:
                for nb in made:
                    nb.deleteMe()
        except Exception:
            pass
        ids = [x for x in getattr(ex, 'ids', []) if x and x not in eskip]
        if ids and len(eskip) < 12:                            # leave just that one alone and try again
            made, rep = facets_to_solid(mesh_body, comp, ang, flat, name, cyl, fuse, cone, joints, vol_tol, max_faces,
                                        edge=True, eskip=tuple(eskip) + tuple(ids))
            rep.insert(0, '%d fillet(s) / chamfer(s) kept as fitted faces (%s)' % (len(ids), why))
        else:
            made, rep = facets_to_solid(mesh_body, comp, ang, flat, name, cyl, fuse, cone, joints, vol_tol, max_faces, edge=False)
            rep.insert(0, 'true fillets / chamfers not used (%s): fillets kept as fitted faces' % why)
        return made, rep
    for k, i, nc, nk, nt, note in recs:
        nb = made[k]
        mv = mvol.get(i); pct = 100 * (nb.volume * 1000 / mv - 1) if mv else 0.0
        if abs(pct) > abs(stats['worst_vol_pct']):
            stats['worst_vol_pct'] = pct
        rep.append('%s: %d faces (%d cylinder, %d cone, %d torus/sphere), %s, %.1f mm3 (%+.3f%% vs mesh)%s' % (
            nb.name, nb.faces.count, nc, nk, nt, 'solid' if nb.isSolid else 'NOT solid', nb.volume * 1000, pct,
            ' | ' + note if note else ''))
    try:                                                      # groups one step gave up on and a later step converted
        stale = set(json.load(open(out)).get('stale_lines', []))
        cyl_rep = [l for l in cyl_rep if l not in stale]
    except Exception:
        pass
    stats['kept_faceted'] = stats.get('facet_groups', 0)       # what is really left in the solids, not what steps logged
    stats['joints'] = len(jrep); stats['seconds'] = round(time.time() - t0, 1)
    rep += cyl_rep + jrep
    rep.append('%.1f s' % (time.time() - t0))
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


def smooth_to_solid(mesh_body, comp, name, mb, env, tag, t0, nf=0, vol_tol=0.005, patches=4000):
    """Sculpted mesh -> one solid of smooth curved patches (mts_smooth.py + brep_from_patches).
    Nothing is added to the design unless the result is a solid within vol_tol of the mesh volume."""
    out = os.path.join(WORK, 'smooth_%s.json' % tag)
    bb = mesh_body.boundingBox
    diag = 10 * bb.minPoint.distanceTo(bb.maxPoint)                       # mm
    r = _eng('mts_smooth.py', [mb, '-o', out, '--tris', str(patches // 2), '--rebuild', '%.3f' % max(diag / 350.0, 0.05)], env)
    if r.returncode != 0:
        raise RuntimeError('"%s" is a sculpted mesh and the smooth-surface engine could not handle it. Nothing was '
                           'changed.\n%s' % (mesh_body.name, (r.stderr or r.stdout)[-600:]))
    o = json.load(open(out)); q = o['report']
    if q.get('folded_patches'):
        raise RuntimeError('"%s": %d smooth patches fold over, so no solid was made. Nothing was changed.'
                           % (mesh_body.name, q['folded_patches']))
    tb = brep_from_patches(o)
    mv = q.get('mesh_vol_mm3'); pct = 100 * (tb.volume * 1000 / mv - 1) if mv else 0.0
    if not tb.isSolid or abs(pct) > 100 * vol_tol:
        raise RuntimeError('"%s": the smooth surface did not close into a correct solid (solid: %s, volume %+.2f %% vs '
                           'mesh). Nothing was changed.' % (mesh_body.name, tb.isSolid, pct))
    des = adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)
    bf = comp.features.baseFeatures.add() if des.designType == adsk.fusion.DesignTypes.ParametricDesignType else None
    if bf:
        bf.startEdit()
    try:
        nb = comp.bRepBodies.add(tb, bf) if bf else comp.bRepBodies.add(tb)
        nb.name = (name or mesh_body.name) + ' solid'
    finally:
        if bf:
            bf.finishEdit()
            bf.name = 'Mesh to Solid (smooth): ' + (name or mesh_body.name)
    rep = ['%s: sculpted mesh (%d flat faces would be needed) -> %d smooth curved patches, solid, %.1f mm3 (%+.3f%% vs mesh)'
           % (nb.name, nf, nb.faces.count, nb.volume * 1000, pct),
           'distance to the mesh: mean %.3f mm, 99 %% under %.3f mm, worst %.3f mm; seam kink 99 %% under %.1f deg, worst %.1f deg'
           % (q['dev_mean_mm'], q['dev_p99_mm'], q['dev_max_mm'], q['kink_p99_deg'], q['kink_max_deg']),
           '%.1f s' % (time.time() - t0)]
    facets_to_solid.last = {'shells': 1, 'solid': 1, 'fallback': 0, 'failed': 0, 'cyl': 0, 'cone': 0, 'faces': nb.faces.count,
                            'worst_vol_pct': pct, 'kept_faceted': 0, 'joints': 0, 'seconds': round(time.time() - t0, 1),
                            'smooth_patches': nb.faces.count, 'smooth_worst_mm': q['dev_max_mm']}
    return [nb], rep
