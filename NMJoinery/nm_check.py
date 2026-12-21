"""
NM Check (21 Dec 2026): a whole-design check before CAM. READ ONLY: it never changes the design.

Why: on the horseDryerStand job a board joined into another (one body, 3x thicker) broke its joints, the same board
names in two drawer components were confusing, and boards that touched without a joint went unnoticed.

What it looks at (results grouped; red = problem, yellow = warning, green = OK):
- Boards: every visible solid body must be one of your sheet thicknesses (smallest size of Fusion's oriented minimum
  box, else across its biggest flat face, else the axis box; the result says which). Thicker than every sheet: "not a
  board (maybe two boards joined into one?)".
- Touching / overlapping: two boards whose flat faces lie against each other (opposite normals, within the touch
  tolerance, the faces really overlap) with no NM joint between them -> warning (glue / screw, or add an NM Joint).
  Boards that overlap (a real intersection volume, TemporaryBRepManager) -> problem. A box prefilter keeps it fast.
- Names: the same board name in different components -> warning.
- Timeline: errors and lost references -> problem, other warnings -> warning, marker rolled back -> problem.
- Lay Flat: visible boards in no Lay Flat -> warning; a Lay Flat that does not watch all its parameters -> problem.
- Assembly order: nm_assembly.plan() (a suggestion).
The engine is check(des, o, scope) -> plain data; the dialog only shows it.
"""
import json, math, os, re, time, traceback
import adsk.core, adsk.fusion

import nm_assembly as asm

CMD_ID = 'nmjCheck'
PANEL_ID = 'SolidCreatePanel'                   # next to NM Lay Flat
AFTER_ID = 'nmjLayFlat'
HERE = os.path.dirname(os.path.abspath(__file__))
LAST_FILE = os.path.join(HERE, 'nm_check_last.json')    # the dialog's last settings (not shared)
SCOPES = ['Whole design', 'One component']
DEFAULTS = {'scope': 0, 'thicks': '12 mm, 18 mm, 6 mm', 'ttol': '0.1 mm', 'ctol': '0.05 mm'}
COLOURS = {'problem': '#c62828', 'warning': '#b26a00', 'ok': '#2e7d32', 'info': '#555555'}
GROUPS = ['Boards', 'Touching / overlapping', 'Names', 'Timeline', 'Lay Flat', 'Assembly order']
OVERLAP_CM3 = 0.001                             # 1 mm3: less than this is no overlap (rounding of touching faces)
MIN_PATCH = 0.05                                # cm: faces that share less than 0.5 mm across only meet at an edge
ANTI = -0.9999                                  # cos: faces this close to opposite are "against each other"
GRID = 7                                        # sample points per side of the shared rectangle
MAX_BOOL = 400                                  # more box-overlapping pairs than this: jointed pairs not intersected
nm = None
LAST = {}                                       # the last check() result (the dialog, tests)
TIPS = {
    'scope': 'Whole design: every visible board. One component: only the boards in the component you pick (and its '
             'sub-components). The timeline is always checked as a whole.',
    'comp': 'The component to check (a drawer, a cabinet).',
    'thicks': 'The sheet thicknesses you use, separated by commas: 12 mm, 18 mm, 6 mm (1/2 in works too). A body that '
              'is none of them is reported: thicker than every sheet often means two boards were joined into one body.',
    'ttol': 'How far a board may be from a listed thickness and still count as that sheet (real plywood varies).',
    'ctol': 'Two flat faces closer than this count as touching (boards that sit against each other).',
    'again': 'Run the check again with these settings (after you changed the design or a setting).',
}


def _log(t):
    try:
        nm.log(t)
    except Exception:
        pass


# ------------------------------------------------------------------------------------------------ settings
UNIT_MM = {'mm': 1.0, 'cm': 10.0, 'in': 25.4, 'inch': 25.4, '"': 25.4, 'm': 1000.0}


def parse_len(text, default_unit='mm'):
    """'12 mm' / '12' / '0.5 in' / '1/2 in' / '1 1/2"' -> mm, None when it cannot be read."""
    t = (text or '').strip().lower().replace('inches', 'in').replace('inch', 'in')
    m = re.match(r'^(\d+(?:\.\d+)?|\.\d+)\s*(mm|cm|in|"|m)?$', t)
    if m:
        return float(m.group(1)) * UNIT_MM[m.group(2) or default_unit]
    m = re.match(r'^(?:(\d+)\s+)?(\d+)\s*/\s*(\d+)\s*(mm|cm|in|"|m)?$', t)      # 1/2 in, 1 1/2"
    if m and int(m.group(3)):
        return (int(m.group(1) or 0) + int(m.group(2)) / int(m.group(3))) * UNIT_MM[m.group(4) or default_unit]
    return None


def parse_thicks(text):
    """'12 mm, 18 mm, 6 mm' -> ([12.0, 18.0, 6.0], [parts that could not be read])."""
    vals, bad = [], []
    for part in re.split(r'[,;]', text or ''):
        if not part.strip():
            continue
        v = parse_len(part)
        if v is None or v <= 0:
            bad.append(part.strip())
        elif all(abs(v - x) > 1e-6 for x in vals):
            vals.append(v)
    return vals, bad


def coerce(o):
    out = dict(DEFAULTS)
    for k, v in (o or {}).items():
        d = DEFAULTS.get(k)
        if d is None:
            continue
        if isinstance(d, int) and isinstance(v, int) and not isinstance(v, bool) and 0 <= v < len(SCOPES):
            out[k] = v
        elif isinstance(d, str) and isinstance(v, str) and v.strip():
            out[k] = v
    return out


def load_last():
    try:
        with open(LAST_FILE) as f:
            o = json.load(f)
        return coerce(o if isinstance(o, dict) else {})
    except Exception:
        return dict(DEFAULTS)


def save_last(o):
    try:
        with open(LAST_FILE, 'w') as f:
            json.dump(coerce(o), f)
    except Exception:
        pass


def options(o):
    """Settings in working units: {'thicks': [mm], 'ttol': mm, 'ctol': cm, 'bad': [messages]}. Unreadable values
    fall back to the defaults, and say so (a check never stops without saying why)."""
    bad = []
    th, wrong = parse_thicks(o.get('thicks', DEFAULTS['thicks']))
    if wrong:
        bad.append('Sheet thicknesses: could not read %s; used the others.' % ', '.join('"%s"' % w for w in wrong))
    if not th:
        th = parse_thicks(DEFAULTS['thicks'])[0]
        bad.append('Sheet thicknesses: none could be read; used %s.' % DEFAULTS['thicks'])
    tt = parse_len(o.get('ttol', DEFAULTS['ttol']))
    if tt is None or tt < 0:
        bad.append('Thickness tolerance "%s" could not be read; used %s.' % (o.get('ttol'), DEFAULTS['ttol']))
        tt = parse_len(DEFAULTS['ttol'])
    ct = parse_len(o.get('ctol', DEFAULTS['ctol']))
    if ct is None or ct < 0:
        bad.append('Touch tolerance "%s" could not be read; used %s.' % (o.get('ctol'), DEFAULTS['ctol']))
        ct = parse_len(DEFAULTS['ctol'])
    return {'thicks': th, 'ttol': tt, 'ctol': ct / 10.0, 'bad': bad}


# ------------------------------------------------------------------------------------------------ geometry
def _mm(v):
    return ('%.1f' % v).rstrip('0').rstrip('.')


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(v):
    n = math.sqrt(_dot(v, v)) or 1.0
    return (v[0] / n, v[1] / n, v[2] / n)


def boxes_meet(a, b, tol):
    """Axis boxes ((x0, y0, z0), (x1, y1, z1)) touch or overlap within tol."""
    return all(a[0][k] <= b[1][k] + tol and b[0][k] <= a[1][k] + tol for k in range(3))


def boxes_overlap(a, b, tol):
    """Axis boxes overlap by more than tol in every direction (their bodies may intersect)."""
    return all(min(a[1][k], b[1][k]) - max(a[0][k], b[0][k]) > tol for k in range(3))


def _edge_points(e):
    if isinstance(e.geometry, adsk.core.Line3D):
        return [asm._t(e.startVertex.geometry), asm._t(e.endVertex.geometry)]
    try:
        ev = e.evaluator
        ok, p0, p1 = ev.getParameterExtents()
        ok2, pts = ev.getStrokes(p0, p1, 0.005) if ok else (False, [])
        if ok2 and len(pts) >= 2:
            return [asm._t(p) for p in pts]
    except Exception:
        pass
    return [asm._t(e.startVertex.geometry), asm._t(e.endVertex.geometry)]


def faces_of(body):
    """The flat faces of a board: [(outward normal, offset n.p, segments [(p, q)] of all its loops, box)]."""
    out = []
    for f in body.faces:
        try:
            if not isinstance(f.geometry, adsk.core.Plane):
                continue
            n = asm.outward_world(f)
            segs = []
            for lp in f.loops:
                for e in lp.edges:
                    pts = _edge_points(e)
                    segs += list(zip(pts, pts[1:]))
            if not segs:
                continue
            bb = f.boundingBox
            out.append((n, _dot(n, segs[0][0]), segs, (asm._t(bb.minPoint), asm._t(bb.maxPoint))))
        except Exception:
            continue
    return out


def _frame(n):
    a = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _unit(_cross(n, a))
    return u, _cross(n, u)


def inside2d(segs, x, y):
    """Even-odd: (x, y) inside the region bounded by these 2D segments (outer loop and holes together)."""
    c = False
    for (x1, y1), (x2, y2) in segs:
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            c = not c
    return c


def patch_overlap(n, sa, sb, grid=GRID, min_patch=MIN_PATCH):
    """Do two coplanar faces (segments sa, sb, plane normal n) share an area (not just an edge)? Their 2D boxes must
    overlap by at least min_patch both ways, and a sample point of that shared box must lie inside both faces."""
    u, v = _frame(n)
    pa = [((_dot(p, u), _dot(p, v)), (_dot(q, u), _dot(q, v))) for p, q in sa]
    pb = [((_dot(p, u), _dot(p, v)), (_dot(q, u), _dot(q, v))) for p, q in sb]

    def box(ss):
        xs = [c for s in ss for c in (s[0][0], s[1][0])]
        ys = [c for s in ss for c in (s[0][1], s[1][1])]
        return min(xs), min(ys), max(xs), max(ys)
    ax0, ay0, ax1, ay1 = box(pa)
    bx0, by0, bx1, by1 = box(pb)
    x0, y0, x1, y1 = max(ax0, bx0), max(ay0, by0), min(ax1, bx1), min(ay1, by1)
    if x1 - x0 < min_patch or y1 - y0 < min_patch:
        return False
    ix, iy = min(0.01, (x1 - x0) / 10), min(0.01, (y1 - y0) / 10)      # stay clear of the boundaries themselves
    for i in range(grid):
        x = x0 + ix + (x1 - x0 - 2 * ix) * (i + 0.5) / grid
        for j in range(grid):
            y = y0 + iy + (y1 - y0 - 2 * iy) * (j + 0.5) / grid
            if inside2d(pa, x, y) and inside2d(pb, x, y):
                return True
    return False


def faces_touch(fa, fb, tol):
    """Two boards' flat faces lie against each other: opposite normals, same plane within tol, overlapping."""
    for na, da, sa, ba in fa:
        for nb, db, sb, bb in fb:
            if _dot(na, nb) > ANTI or abs(da + db) > tol or not boxes_meet(ba, bb, tol):
                continue
            if patch_overlap(na, sa, sb):
                return True
    return False


def overlap_volume(a, b):
    """cm3 the two bodies share (TemporaryBRepManager copies, the design is not touched); 0 when they do not."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    ta, tb = tbm.copy(a), tbm.copy(b)
    ok = tbm.booleanOperation(ta, tb, adsk.fusion.BooleanTypes.IntersectionBooleanType)
    return ta.volume if ok and ta is not None else 0.0


# ------------------------------------------------------------------------------------------------ the checks
def _r(level, group, text):
    return {'level': level, 'group': group, 'text': text}


def _names(xs, n=8):
    xs = list(xs)
    return ', '.join(xs[:n]) + (' and %d more' % (len(xs) - n) if len(xs) > n else '')


def check_boards(recs, op):
    """Thickness: one of the sheets (within the tolerance), else a problem (thicker than every sheet: two boards
    joined?) or a warning (an unknown thickness)."""
    out, good = [], 0
    th, tol = op['thicks'], op['ttol']
    lst = ', '.join(_mm(t) for t in th) + ' mm'
    methods = {}
    for r in recs:
        methods.setdefault(r.method, []).append(r.name)
        if any(abs(r.thick_mm - t) <= tol + 1e-9 for t in th):
            good += 1
            r.is_board = True
            continue
        r.is_board = False
        how = 'measured with %s' % ("Fusion's smallest box" if r.method == 'smallest box' else r.method)
        if r.thick_mm > max(th) + tol:
            out.append(_r('problem', 'Boards', '%s (%s) is %s mm thick (%s): not a board (maybe two boards joined into '
                                                'one?). One body per board: make the joined one a New Body, or split '
                                                'it. Or add %s mm to the sheet list if it is right.'
                          % (r.name, r.comp, _mm(r.thick_mm), how, _mm(r.thick_mm))))
        else:
            out.append(_r('warning', 'Boards', '%s (%s) is %s mm thick (%s): not one of your sheets (%s). Add it to the '
                                                'list if that is right, or hide it if it is not a part.'
                          % (r.name, r.comp, _mm(r.thick_mm), how, lst)))
    if good and not out:
        out.append(_r('ok', 'Boards', 'All %d bodies are boards of your sheet thicknesses (%s).' % (good, lst)))
    elif good:
        out.append(_r('ok', 'Boards', '%d bodies are boards of your sheet thicknesses (%s).' % (good, lst)))
    if not recs:
        out.append(_r('info', 'Boards', 'No visible solid bodies found.'))
    if len(methods) > 1 or (methods and 'smallest box' not in methods):
        out.append(_r('info', 'Boards', 'Thickness measured: ' + '; '.join(
            '%s for %d' % ("Fusion's smallest box" if m == 'smallest box' else m, len(v)) for m, v in sorted(methods.items()))))
    return out


def check_contacts(recs, joined, op):
    """Pairs of boards (box prefilter) whose faces lie against each other with no NM joint (warning), and pairs that
    overlap (problem)."""
    out = []
    tol = op['ctol']
    t0 = time.time()
    faces = {}
    near = []
    for i in range(len(recs)):
        for k in range(i + 1, len(recs)):
            if boxes_meet(recs[i].box, recs[k].box, tol):
                near.append((recs[i], recs[k]))
    bool_pairs = {(a.key, b.key) for a, b in near if boxes_overlap(a.box, b.box, max(tol, 0.001))}
    skip_jointed = len(bool_pairs) > MAX_BOOL
    over, touch = [], []
    for a, b in near:
        jt = frozenset((a.key, b.key)) in joined
        if (a.key, b.key) in bool_pairs and not (skip_jointed and jt):
            try:
                v = overlap_volume(a.body, b.body)
            except Exception as e:
                v = 0.0
                _log('check: overlap %s / %s not measured: %s' % (a.name, b.name, e))
            if v > OVERLAP_CM3:
                over.append((a, b, v))
                continue
        if jt:
            continue
        for r in (a, b):
            if r.key not in faces:
                faces[r.key] = faces_of(r.body)
        if faces_touch(faces[a.key], faces[b.key], tol):
            touch.append((a, b))
    lab = lambda r: r.label(r.dup)
    for a, b, v in over:
        out.append(_r('problem', 'Touching / overlapping', '%s and %s overlap (%s mm3 shared): one cuts into the other. '
                                                           'A joint that failed, or a board in the wrong place?'
                      % (lab(a), lab(b), _mm(v * 1000))))
    for a, b in touch:
        out.append(_r('warning', 'Touching / overlapping', '%s and %s touch but have no joint: glue/screw, or add an '
                                                           'NM Joint.' % (lab(a), lab(b))))
    if not over and not touch:
        out.append(_r('ok', 'Touching / overlapping', 'No overlapping boards, and every pair of boards that touch has '
                                                      'an NM joint (%d pairs looked at).' % len(near)))
    if skip_jointed:
        out.append(_r('info', 'Touching / overlapping', '%d pairs overlap in their boxes: boards joined by an NM joint '
                                                        'were not measured for overlap (speed).' % len(bool_pairs)))
    _log('check: contacts %d boards, %d near pairs, %d intersected, %.1f s' % (len(recs), len(near), len(bool_pairs),
                                                                              time.time() - t0))
    return out


def check_names(recs):
    by = {}
    for r in recs:
        by.setdefault(r.name, {}).setdefault(r.comp, 0)
        by[r.name][r.comp] += 1
    out = []
    for n in sorted(by, key=asm._natural):
        comps = sorted(by[n], key=asm._natural)
        if len(comps) > 1:
            out.append(_r('warning', 'Names', '"%s" is a board in %d components (%s): rename them, or know that the job '
                                              'sheet and new Lay Flat copies add the component ("%s [%s]").'
                          % (n, len(comps), _names(comps), n, comps[0])))
    if not out:
        out.append(_r('ok', 'Names', 'No board name is used in two components.'))
    return out


def check_timeline(des):
    """Errors and lost references (problem), other warnings, the marker rolled back (problem)."""
    try:
        tl = des.timeline
    except Exception:
        tl = None
    if tl is None:
        return [_r('info', 'Timeline', 'No timeline (direct modelling): nothing to check.')]
    H = adsk.fusion.FeatureHealthStates
    seen, errs, warns = set(), [], []

    def look(t):
        try:
            key = (t.index, t.name)
        except Exception:
            key = id(t)
        if key in seen:
            return
        seen.add(key)
        try:
            if t.isGroup:
                g = adsk.fusion.TimelineGroup.cast(t) or t
                for j in range(g.count):
                    look(g.item(j))
                return
        except Exception:
            pass
        try:
            if t.isSuppressed:
                return
        except Exception:
            pass
        h = t.healthState
        if h == H.ErrorFeatureHealthState:
            errs.append(t)
        elif h == H.WarningFeatureHealthState:
            warns.append(t)
    for i in range(tl.count):
        look(tl.item(i))

    def msg(t):
        try:
            m = (t.errorOrWarningMessage or '').strip()
        except Exception:
            m = ''
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', m)).strip()

    lost = [t for t in warns if re.search(r'referen|missing|\blost\b', msg(t), re.I)]
    warns = [t for t in warns if t not in lost]
    label = lambda t: '%s%s' % (t.name, ' [%s]' % msg(t)[:80] if msg(t) else '')
    out = []
    for t in errs + lost:
        out.append(_r('problem', 'Timeline', '%s: %s. A board may not be what you see: fix it (or delete it).'
                      % (label(t), 'error' if t in errs else 'lost reference')))
    for t in warns:
        out.append(_r('warning', 'Timeline', '%s computed with warnings: check it.' % label(t)))
    try:
        if tl.markerPosition < tl.count:
            out.append(_r('problem', 'Timeline', 'The marker is rolled back (at item %d of %d): the boards are as they '
                                                 'were there, not as designed. Drag it to the end.'
                          % (tl.markerPosition, tl.count)))
    except Exception:
        pass
    if not out:
        out.append(_r('ok', 'Timeline', 'All %d timeline items are healthy and the marker is at the end.' % tl.count))
    return out


def flat_features(des):
    out = []
    for comp in des.allComponents:
        for cf in comp.features.customFeatures:
            try:
                if cf.definition.id == asm.FLAT_ID:
                    out.append(cf)
            except Exception:
                pass
    return out


def check_flats(des, recs):
    import nm_flat
    out = []
    flats = flat_features(des)
    covered_keys, covered = set(), []
    for cf in flats:
        try:
            srcs = nm_flat.sources(cf)
        except Exception:
            srcs = []
        for s in srcs:
            if s is None:
                continue
            covered.append(s)
            try:
                covered_keys.add(asm.board_key(s))
            except Exception:
                pass
        n = None
        try:
            n = nm_flat.unwatched(cf)
        except Exception:
            pass
        if n:
            out.append(_r('problem', 'Lay Flat', '%s does not watch %d parameter%s (more than %d): a change to %s does not '
                                                 'update its copies. Re-run Lay Flat on fewer boards (split it).'
                          % (cf.name, n, '' if n == 1 else 's', getattr(nm_flat, 'MAX_WATCH', 64),
                             'it' if n == 1 else 'them')))
        elif n is None:
            nw = 0
            while asm._pval(cf, 'w%d' % nw) is not None:
                nw += 1
            if nw >= getattr(nm_flat, 'MAX_WATCH', 64):
                out.append(_r('warning', 'Lay Flat', '%s (made before 22 Dec 2026) watches the most parameters it can '
                                                     '(%d): it may not follow every board size. Re-run it once.'
                              % (cf.name, nw)))
    boards = [r for r in recs if getattr(r, 'is_board', True)]

    def is_covered(r):
        if r.key in covered_keys:
            return True
        return any(asm._try(lambda: s == r.body or s == r.native, False) for s in covered)
    left = [r for r in boards if not is_covered(r)]
    if not flats:
        out.append(_r('info', 'Lay Flat', 'No NM Lay Flat yet (fine while you design).'))
    elif left:
        out.append(_r('warning', 'Lay Flat', '%d visible board%s %s in no Lay Flat, so %s not cut: %s.'
                      % (len(left), '' if len(left) == 1 else 's', 'is' if len(left) == 1 else 'are',
                         'it is' if len(left) == 1 else 'they are', _names(r.label(r.dup) for r in left))))
    if flats and not [x for x in out if x['level'] in ('problem', 'warning')]:
        out.append(_r('ok', 'Lay Flat', 'Every board is in a Lay Flat (%d), and %s every parameter.'
                      % (len(flats), 'it watches' if len(flats) == 1 else 'they watch')))
    return out


def check(des, o=None, scope=None):
    """The whole check, read only. o: dialog settings (DEFAULTS); scope: an occurrence path (None = whole design).
    Returns {'results': [{'level', 'group', 'text'}], 'counts': {level: n}, 'plan': nm_assembly.plan() data,
    'boards': n, 'seconds', 'scope'}."""
    global LAST
    t0 = time.time()
    op = options(o or DEFAULTS)
    res = [_r('warning', 'Boards', b) for b in op['bad']]
    recs = asm.boards(des, scope)
    names = {}
    for r in recs:
        names.setdefault(r.name, set()).add(r.comp)
    for r in recs:
        r.dup = len(names[r.name]) > 1
    js = asm.joints(des, recs)
    res += check_boards(recs, op)
    res += check_contacts(recs, asm.pair_set(js), op)
    res += check_names(recs)
    res += check_timeline(des)
    res += check_flats(des, recs)
    P = None
    try:
        P = asm.plan(recs=recs, js=js)
        lines = asm.text_lines(P)
        if lines:
            res.append(_r('info', 'Assembly order', 'Suggestion only (from the NM joints; dry fit first):'))
            res += [_r('info', 'Assembly order', ln) for ln in lines]
        else:
            res.append(_r('info', 'Assembly order', 'No boards: no assembly order.'))
    except Exception:
        res.append(_r('warning', 'Assembly order', 'Could not work out an assembly order: %s'
                      % traceback.format_exc().strip().splitlines()[-1]))
        _log('check: assembly order failed:\n' + traceback.format_exc())
    counts = {}
    for r in res:
        counts[r['level']] = counts.get(r['level'], 0) + 1
    LAST = {'results': res, 'counts': counts, 'plan': P, 'boards': len(recs), 'seconds': round(time.time() - t0, 2),
            'scope': scope or ''}
    return LAST


def to_html(out):
    """The results for the dialog's box: grouped, red problems / yellow warnings / green OK."""
    e = lambda s: s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    c = out['counts']
    head = '<b>%d problem%s, %d warning%s</b> (%d bodies, %.1f s)' % (
        c.get('problem', 0), '' if c.get('problem', 0) == 1 else 's', c.get('warning', 0),
        '' if c.get('warning', 0) == 1 else 's', out['boards'], out['seconds'])
    h = [head]
    for g in GROUPS:
        rows = [r for r in out['results'] if r['group'] == g]
        if not rows:
            continue
        h.append('<br><b>%s</b>' % g)
        for r in rows:
            mark = {'problem': '! ', 'warning': '? ', 'ok': ''}.get(r['level'], '')
            h.append('<br><font color="%s">%s%s</font>' % (COLOURS[r['level']], mark, e(r['text'])))
    return ''.join(h)


def log_results(out):
    c = out['counts']
    _log('NM Check%s: %d problems, %d warnings, %d bodies, %.1f s' % (
        ' (%s)' % out['scope'] if out['scope'] else '', c.get('problem', 0), c.get('warning', 0), out['boards'],
        out['seconds']))
    for r in out['results']:
        _log('  [%s] %s: %s' % (r['level'], r['group'], r['text']))


# ------------------------------------------------------------------------------------------------ dialog
def read(inputs):
    it = inputs.itemById
    return {'scope': it('scope').selectedItem.index, 'thicks': it('thicks').value,
            'ttol': it('ttol').expression, 'ctol': it('ctol').expression}


def run_dialog(inputs):
    o = read(inputs)
    save_last(o)
    box = inputs.itemById('result')
    scope = None
    if o['scope'] == 1:
        s = inputs.itemById('comp')
        if not s.selectionCount:
            box.formattedText = 'Pick a component, then press Check again.'
            return
        scope = s.selection(0).entity.fullPathName
    des = adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)
    out = check(des, o, scope)
    box.formattedText = to_html(out)
    log_results(out)


def show(inputs):
    s = inputs.itemById('comp')
    s.isVisible = inputs.itemById('scope').selectedItem.index == 1


class Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False      # starting another command = Cancel, not OK
            cmd.setDialogInitialSize(520, 680)
            cmd.okButtonText = 'Close'
            o = load_last()
            inputs = cmd.commandInputs
            d = inputs.addDropDownCommandInput('scope', 'Check', adsk.core.DropDownStyles.TextListDropDownStyle)
            for i, x in enumerate(SCOPES):
                d.listItems.add(x, i == o['scope'])
            s = inputs.addSelectionInput('comp', 'Component', 'Pick the component to check')
            s.addSelectionFilter('Occurrences')
            s.setSelectionLimits(0, 1)
            inputs.addStringValueInput('thicks', 'Sheets', o['thicks'])
            inputs.addValueInput('ttol', 'Thick. tol', 'mm', adsk.core.ValueInput.createByString(o['ttol']))
            inputs.addValueInput('ctol', 'Touch tol', 'mm', adsk.core.ValueInput.createByString(o['ctol']))
            inputs.addBoolValueInput('again', 'Check again', False, '', False)
            box = inputs.addTextBoxCommandInput('result', '', '', 22, True)
            box.isFullWidth = True
            for k, t in TIPS.items():
                it = inputs.itemById(k)
                if it:
                    it.tooltip = t
            show(inputs)
            for ev, h in ((cmd.execute, Execute()), (cmd.inputChanged, Changed())):
                ev.add(h)
                nm.handlers.append(h)
            run_dialog(inputs)
        except Exception:
            _log('check dialog failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Check failed:\n' + traceback.format_exc())


class Changed(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        try:
            iid = args.input.id
            inputs = args.input.parentCommand.commandInputs
            if iid == 'scope':
                show(inputs)
            if iid in ('again', 'comp') or (iid == 'scope' and inputs.itemById('scope').selectedItem.index == 0):
                run_dialog(inputs)
            elif iid in ('thicks', 'ttol', 'ctol'):
                box = inputs.itemById('result')
                if not box.formattedText.startswith('<b>Settings changed'):
                    box.formattedText = '<b>Settings changed: press Check again.</b><br>' + box.formattedText
        except Exception:
            _log('check dialog:\n' + traceback.format_exc())


class Execute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            save_last(read(args.command.commandInputs))     # read only: Close changes nothing in the design
        except Exception:
            _log('check close:\n' + traceback.format_exc())


def register(mod):
    global nm
    nm = mod
    unregister(mod)
    defs = nm.ui.commandDefinitions
    c = defs.addButtonDefinition(CMD_ID, 'NM Check',
                                 'Checks the whole design before CAM (changes nothing): bodies that are not one of '
                                 'your sheet thicknesses (two boards joined?), boards that touch without a joint or '
                                 'overlap, the same board name in two components, timeline errors, boards in no Lay '
                                 'Flat, and a suggested assembly order.',
                                 os.path.join(HERE, 'resources', 'create'))
    h = Created()
    c.commandCreated.add(h)
    nm.handlers.append(h)
    panel = nm.ui.allToolbarPanels.itemById(PANEL_ID)
    if panel:
        if panel.controls.itemById(AFTER_ID):
            panel.controls.addCommand(c, AFTER_ID, False)
        else:
            panel.controls.addCommand(c)


def unregister(mod):
    ui = mod.ui
    panel = ui.allToolbarPanels.itemById(PANEL_ID)
    if panel and panel.controls.itemById(CMD_ID):
        panel.controls.itemById(CMD_ID).deleteMe()
    d = ui.commandDefinitions.itemById(CMD_ID)
    if d:
        d.deleteMe()
