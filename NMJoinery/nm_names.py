"""
NM Joinery - "Name every board" for NM Lay Flat (21 Dec 2026).

Until now only NM Drawer engraved part names. Boards from NM Joint designs (the horseDryerStand: shelves, uprights,
legs) had none, and two drawers' flat copies became "Front (1)", "Front (2)" without saying which drawer.

add_names(bodies, h_expr): for every picked board that has no engraved name yet, a name wire ("<board> name", the
same single-stroke letters as NM Drawer, nm_engrave) is added in the board's own component, lying on the face that
Lay Flat turns up (the same choice lay() makes: the inside), fully inside that face, MARGIN (3 mm) clear of every
edge, slot, notch and hole (NM Sheet's names check after posting wants 0.5 mm plus the V-bit's width). Text: the
board name, or "<component> <board>" when that name is used in more than one component. Boards with no room are
skipped and named in the message.
Why the wires go on the boards and not on the flat copies: Lay Flat copies a board's name wire with the board
(nm_flat.pair_names), every recompute, so the name keeps following the board on the sheet. A wire put on a flat copy
would stay behind when a recompute moves the copy.
Limit: the name sits at fixed numbers on the board (NM Drawer's follow parameters). Make a board much smaller later
and NM Sheet's names check (after posting) says when a name no longer fits.

copy_names(bodies, pairs): new Lay Flat copies of boards whose name repeats get "<board> [<component>]" instead of
Fusion's "Front (1)" (nm_flat.name_copies). Only new Lay Flats: an existing one keeps its names (recompute =
wires_only), so nothing that already refers to them changes.
"""
import math
import adsk.core, adsk.fusion

import nm_engrave as ne

MARGIN = ne.MARGIN                  # mm clear of every edge and cut-out (as NM Drawer's names)
FEATURE = 'Part names (Lay Flat)'   # the base feature holding the new names, one per component
OVERSHOOT = 1.0 / 12                # '(' and ')' reach h/12 above and below the cap height


def _t(p):
    return (p.x, p.y, p.z)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(v):
    n = math.sqrt(_dot(v, v)) or 1.0
    return (v[0] / n, v[1] / n, v[2] / n)


# ------------------------------------------------------------------------------------------------ 2D placement
def _inside(segs, x, y):
    c = False
    for (x1, y1), (x2, y2) in segs:
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            c = not c
    return c


def _pt_seg(px, py, s):
    (x1, y1), (x2, y2) = s
    dx, dy = x2 - x1, y2 - y1
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / L))
    return math.hypot(px - x1 - t * dx, py - y1 - t * dy)


def _cross2(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _segs_cross(p, q, a, b):
    d1, d2, d3, d4 = _cross2(a, b, p), _cross2(a, b, q), _cross2(p, q, a), _cross2(p, q, b)
    return (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0)


def seg_rect_dist(s, r):
    """Distance from a 2D segment to the rectangle r = (x0, y0, x1, y1); 0 when it enters it."""
    (x1, y1), (x2, y2) = s
    x0, y0, X1, Y1 = r
    if (x0 <= x1 <= X1 and y0 <= y1 <= Y1) or (x0 <= x2 <= X1 and y0 <= y2 <= Y1):
        return 0.0
    cs = [(x0, y0), (X1, y0), (X1, Y1), (x0, Y1)]
    for k in range(4):
        if _segs_cross(s[0], s[1], cs[k], cs[(k + 1) % 4]):
            return 0.0
    d = min(_pt_seg(cx, cy, s) for cx, cy in cs)
    for px, py in s:
        dx = max(x0 - px, 0.0, px - X1)
        dy = max(y0 - py, 0.0, py - Y1)
        d = min(d, math.hypot(dx, dy))
    return d


def fit(segs, labels, h, margin=MARGIN, width=ne.width_mm, steps=40):
    """Where a name fits on a face: segs = the face's loops as 2D segments (mm), labels = texts, longest first.
    Returns (text, centre x, baseline y, (x0, y0, x1, y1) the letters' box) or None. The box is fully inside the
    face and at least `margin` from every edge and hole; spots nearest the face's middle first."""
    if not segs:
        return None
    xs = [c for s in segs for c in (s[0][0], s[1][0])]
    ys = [c for s in segs for c in (s[0][1], s[1][1])]
    bx0, by0, bx1, by1 = min(xs), min(ys), max(xs), max(ys)
    mx, my = (bx0 + bx1) / 2, (by0 + by1) / 2
    lo, hi = -h * OVERSHOOT, h * (1 + OVERSHOOT)        # the letters' extent above the baseline
    for text in labels:
        w = width(text, h)
        if w <= 0:
            continue
        ax0, ax1 = bx0 + margin + w / 2, bx1 - margin - w / 2       # centre x range
        ay0, ay1 = by0 + margin - lo, by1 - margin - hi             # baseline range
        if ax1 < ax0 or ay1 < ay0:
            continue
        st = max(0.5, min(bx1 - bx0, by1 - by0) / steps)
        nx, ny = int((ax1 - ax0) / st) + 1, int((ay1 - ay0) / st) + 1
        cands = [(ax0 + i * st if nx > 1 else (ax0 + ax1) / 2, ay0 + j * st if ny > 1 else (ay0 + ay1) / 2)
                 for i in range(nx) for j in range(ny)]
        cands += [(min(max(mx, ax0), ax1), min(max(my - (lo + hi) / 2, ay0), ay1))]
        cands.sort(key=lambda c: (c[0] - mx) ** 2 + (c[1] + (lo + hi) / 2 - my) ** 2)
        for cx, base in cands:
            r = (cx - w / 2, base + lo, cx + w / 2, base + hi)
            if not all(_inside(segs, x, y) for x, y in ((r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3]),
                                                       ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2))):
                continue
            if all(seg_rect_dist(s, r) >= margin - 1e-9 for s in segs):
                return text, cx, base, r
    return None


# ------------------------------------------------------------------------------------------------ texts
def comp_label(b):
    ctx = b.assemblyContext if b.assemblyContext else None
    return ctx.component.name if ctx else b.parentComponent.name


def repeated(bodies, solid_idx):
    """Board names used by boards of more than one component."""
    comps = {}
    for i in solid_idx:
        comps.setdefault(bodies[i].name, set()).add(comp_label(bodies[i]))
    return {n for n, cs in comps.items() if len(cs) > 1}


def labels_for(name, comp, dup):
    """Texts to try, longest first: '<component> <board>' (name used in two components) or the board name."""
    out = []
    tries = [ne.clean('%s %s' % (comp, name)), ne.clean('%s %s' % (ne.initials(comp), name))] if dup else []
    tries.append(ne.clean(name))
    for t in tries:
        if t and t not in out:
            out.append(t)
    return out


def copy_names(bodies, pairs):
    """{index: '<board> [<component>]'} for the boards (not the name wires) whose name more than one board in this
    Lay Flat has; the occurrence ("Little box:2") when the component name repeats too (linked copies)."""
    idx = [i for i, b in enumerate(bodies) if i not in pairs and b.isSolid]
    by = {}
    for i in idx:
        by.setdefault(bodies[i].name, []).append(i)
    out = {}
    for n, ii in by.items():
        if len(ii) < 2:
            continue
        labs = [comp_label(bodies[i]) for i in ii]
        for i, lab in zip(ii, labs):
            if labs.count(lab) > 1 and bodies[i].assemblyContext:
                lab = bodies[i].assemblyContext.name
            out[i] = '%s [%s]' % (n, lab)
        if len(set(out[i] for i in ii)) < len(ii):        # still the same: leave them to Fusion's numbering
            for i in ii:
                out.pop(i, None)
    return out


# ------------------------------------------------------------------------------------------------ faces
def up_normals(bodies):
    """{index: (big face, up normal Vector3D)} for the solid boards without a name wire: the face nm_flat.lay() turns
    up, worked out the same way (the inside: toward the middle of its component's boards, else of all)."""
    import nm_flat as F
    names = F.pair_names(bodies)
    per = {}
    for b in bodies:
        k = b.assemblyContext.fullPathName if b.assemblyContext else ''
        for key in ('*', k):
            if key not in per:
                per[key] = [b.boundingBox.copy(), 0]
            else:
                per[key][0].combine(b.boundingBox)
            if b.isSolid:
                per[key][1] += 1
    union = per['*'][0]
    out = {}
    for i, b in enumerate(bodies):
        if i in names or not b.isSolid:
            continue
        face = F._big_face(b)
        if face is None:
            continue
        k = b.assemblyContext.fullPathName if b.assemblyContext else ''
        n = face.geometry.normal.copy()
        n.normalize()
        to = F._vec(F._centre(b.boundingBox), F._centre(union)).dotProduct(n)
        if per[k][1] > 1:
            own = F._vec(F._centre(b.boundingBox), F._centre(per[k][0])).dotProduct(n)
            if abs(own) > 0.05:
                to = own
        mine = [j for j, bi in sorted(names.items()) if bi == i]
        side = F._vec(F._centre(b.boundingBox), F._centre(bodies[mine[0]].boundingBox)).dotProduct(n) if mine else None
        if F.up_flip(to, F._face_up(b), side):
            n.scaleBy(-1)
        out[i] = (face, n)
    return out


def _edge_pts(e):
    if isinstance(e.geometry, adsk.core.Line3D):
        return [_t(e.startVertex.geometry), _t(e.endVertex.geometry)]
    try:
        ev = e.evaluator
        ok, p0, p1 = ev.getParameterExtents()
        ok2, pts = ev.getStrokes(p0, p1, 0.005) if ok else (False, [])
        if ok2 and len(pts) >= 2:
            return [_t(p) for p in pts]
    except Exception:
        pass
    return [_t(e.startVertex.geometry), _t(e.endVertex.geometry)]


def _outward(f):
    try:
        ok, n = f.evaluator.getNormalAtPoint(f.pointOnFace)
        if ok:
            return _unit(_t(n))
    except Exception:
        pass
    return _unit(_t(f.geometry.normal))


def top_face(native, up):
    """The board's flat face whose outside looks along `up` (a tuple, component space), the one furthest along it
    (the biggest of those): where the name goes."""
    best = None
    for f in native.faces:
        try:
            if not isinstance(f.geometry, adsk.core.Plane):
                continue
            n = _outward(f)
            if _dot(n, up) < 0.9999:
                continue
            p = _t(f.pointOnFace)
            key = (round(_dot(p, up), 4), f.area)
            if best is None or key > best[0]:
                best = (key, f, n)
        except Exception:
            continue
    return (best[1], best[2]) if best else (None, None)


def face_frame(face, n):
    """(origin, r, u) on the face, component space: r along its longest straight edge (the board's length, read
    along it), u = n x r (letters upright when you look at the face from outside)."""
    best = None
    for lp in face.loops:
        for e in lp.edges:
            if isinstance(e.geometry, adsk.core.Line3D):
                a, b = _t(e.startVertex.geometry), _t(e.endVertex.geometry)
                d = _sub(b, a)
                L = math.sqrt(_dot(d, d))
                if best is None or L > best[0] + 1e-9:
                    best = (L, a, d)
    if best is None:
        a = _t(face.pointOnFace)
        r = _unit(_cross(n, (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)))
    else:
        a, r = best[1], _unit(best[2])
        r = _unit(_sub(r, tuple(_dot(r, n) * c for c in n)))     # exactly in the face plane
    if r[0] < -1e-6 or (abs(r[0]) <= 1e-6 and r[1] < 0):         # read left to right in the model where possible
        r = (-r[0], -r[1], -r[2])
    return a, r, _cross(n, r)


def face_segments(face, o, r, u):
    """The face's loops as 2D segments in mm, in the frame (o, r, u)."""
    segs = []
    for lp in face.loops:
        for e in lp.edges:
            pts = [(_dot(_sub(p, o), r) * 10, _dot(_sub(p, o), u) * 10) for p in _edge_pts(e)]
            segs += list(zip(pts, pts[1:]))
    return segs


# ------------------------------------------------------------------------------------------------ the names
def plan_names(bodies, h_mm):
    """What add_names would do, without changing anything: (todo, skipped, had).
    todo [{'i', 'native', 'comp', 'name', 'text', 'origin', 'r', 'u', 'cx', 'base' (mm), 'box'}],
    skipped [(board label, why)], had [board labels that already have a name]."""
    import nm_flat as F
    pairs = F.pair_names(bodies)
    named = set(pairs.values())
    solid = [i for i, b in enumerate(bodies) if b.isSolid]
    dup = repeated(bodies, solid)
    ups = up_normals(bodies)
    todo, skipped, had, seen = [], [], [], []
    for i in solid:
        b = bodies[i]
        comp = comp_label(b)
        lab = '%s (%s)' % (b.name, comp) if b.name in dup else b.name
        native = b.nativeObject if b.assemblyContext else b
        if i in named or _has_wire(native):
            had.append(lab)
            continue
        if any(native == s for s in seen):
            continue                            # the same board in a second occurrence (linked copy): named once
        seen.append(native)
        if i not in ups:
            skipped.append((lab, 'no flat face'))
            continue
        face, n = ups[i]
        nf = face.nativeObject if b.assemblyContext else face
        # n is in model space; whether it is the big face's own outside says which side is up in component space
        import nm_assembly
        up = _outward(nf) if _dot(nm_assembly.outward_world(face), _unit(_t(n))) > 0 else tuple(-c for c in _outward(nf))
        tf, tn = top_face(native, up)
        if tf is None:
            skipped.append((lab, 'no flat face on its up side'))
            continue
        o, r, u = face_frame(tf, tn)
        got = fit(face_segments(tf, o, r, u), labels_for(b.name, comp, b.name in dup), h_mm)
        if not got:
            skipped.append((lab, 'no room for %s mm letters' % ('%.2f' % h_mm).rstrip('0').rstrip('.')))
            continue
        text, cx, base, box = got
        todo.append({'i': i, 'native': native, 'comp': native.parentComponent, 'name': b.name, 'text': text,
                     'origin': o, 'r': r, 'u': u, 'cx': cx, 'base': base, 'box': box, 'label': lab})
    return todo, skipped, had


def _has_wire(native):
    try:
        return any(native.parentComponent.bRepBodies.itemByName(n) for n in ne.wire_names(native.name, ne.SUFFIX))
    except Exception:
        return False


def _wire_at(t, h_mm):
    """The name's wire body (TemporaryBRep) at its place on the face, component space."""
    V = adsk.core.Vector3D.create
    w = ne._wire(t['text'], h_mm / 10.0, V(*t['r']), V(*t['u']))
    if w is None:
        return None
    o, r, u = t['origin'], t['r'], t['u']
    at = tuple(o[k] + r[k] * t['cx'] / 10.0 + u[k] * t['base'] / 10.0 for k in range(3))
    m = adsk.core.Matrix3D.create()
    m.translation = V(*at)
    adsk.fusion.TemporaryBRepManager.get().transform(w, m)
    return w


def add_names(bodies, h_mm, log=None):
    """Adds the name wires (one base feature per component) and returns (bodies + the new wires, as the boards are
    picked: root-context proxies, lines for the message). Changes the design: call it from a command's execute."""
    todo, skipped, had = plan_names(bodies, h_mm)
    by_comp = []
    for t in todo:
        g = next((g for g in by_comp if g[0] == t['comp']), None)
        if g is None:
            g = (t['comp'], [])
            by_comp.append(g)
        g[1].append(t)
    made = {}                                   # native board -> native wire
    failed = []
    for comp, ts in by_comp:
        items = []
        for t in ts:
            w = _wire_at(t, h_mm)
            if w is None:
                failed.append((t['label'], 'no letters to draw'))
            else:
                items.append((t, w))
        if not items:
            continue
        try:
            des = comp.parentDesign
            direct = des is not None and des.designType == adsk.fusion.DesignTypes.DirectDesignType
        except Exception:
            direct = False
        try:
            if direct:
                bodies_new = [comp.bRepBodies.add(w) for _, w in items]
            else:
                bf = comp.features.baseFeatures.add()
                bf.startEdit()
                try:
                    for _, w in items:
                        comp.bRepBodies.add(w, bf)
                finally:
                    bf.finishEdit()
                bf.name = FEATURE
                bodies_new = [bf.bodies.item(k) for k in range(len(items))]
            for (t, _), nb in zip(items, bodies_new):
                nb.name = t['name'] + ne.SUFFIX
                made[id(t['native'])] = (t['native'], nb)
        except Exception as e:
            failed += [(t['label'], 'could not add it here (%s)' % e) for t, _ in items]
            if log:
                log('names: %s: %s' % (comp.name, e))
    out = list(bodies)
    for b in bodies:                            # every occurrence of a named board gets its wire in the flat
        if not b.isSolid:
            continue
        native = b.nativeObject if b.assemblyContext else b
        hit = next((v for v in made.values() if v[0] == native), None)
        if hit:
            w = hit[1]
            out.append(w.createForAssemblyContext(b.assemblyContext) if b.assemblyContext else w)
    lines = []
    if todo:
        n = len(todo) - len(failed)
        lines.append('Names: %d board%s got an engraved name.' % (n, '' if n == 1 else 's'))
    for lab, why in skipped + failed:
        lines.append('No name on %s: %s.' % (lab, why))
    if had and log:
        log('names: already named: %s' % ', '.join(had))
    if log:
        for ln in lines:
            log(ln)
        for t in todo:
            log('names: %s -> "%s" at %.1f, %.1f mm (box %.1f..%.1f x %.1f..%.1f)' % (
                t['label'], t['text'], t['cx'], t['base'], t['box'][0], t['box'][2], t['box'][1], t['box'][3]))
    return out, lines
