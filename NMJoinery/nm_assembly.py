"""
NM Joinery - assembly order (21 Dec 2026). A SUGGESTION of the order to glue a design up, made from its NM joints.

Read only: nothing in the design is changed. Used by NM Check (its "Assembly order" section) and meant for the
job sheet (plan() -> plain data, html_fragment() -> an HTML snippet).

How it reads the design:
- boards(): every visible solid body (root + visible occurrences); Lay Flat copies (nm_engrave.in_flat), Sheet stock,
  hidden bodies and engraved names (wire bodies) are left out. Each gets a key "<occurrence path>|<body name>"
  (board_key), its thickness and thin direction (oriented minimum box when Fusion has it, else across its biggest
  flat face, else the axis box; .method says which).
- joints(): the NM Joint / NM Box custom features ('NMWoodworks.JointT2'). A group stores the boards' entity tokens
  ('boards'), the pairs as built ('pairs': [A, B] = A gets the slots / notches, B the tabs / fingers), the board
  operations ('ops') and, from 21 Dec 2026 on, each joint's kind ('modes': corner = fingers, butt = tabs / M&T).
  Older groups have no 'modes': a pair is taken as fingers when board B gets no join (no tabs) at all, else as tabs
  (marked guessed). Through or blind comes from the joint's depth parameters (j<i>_depth_frac / depth, else the
  shared ones) and board A's thickness. Single joints made before boxes: dependencies boardA / boardB, 'mode'.
- drawers: components listed by an NM Drawer / NM Small Box edit item ('nmjMade', kind drawer / smallbox).

The plan: drawers first, each glued up as one unit; then the carcass: boards captured between two parallel boards
(tabs into both sides) go into the first side before the second one closes; the rest is added along the joints.
"""
import html, json, math, re
import adsk.core, adsk.fusion

FEAT_ID = 'NMWoodworks.JointT2'     # NM Joint / NM Box (NMJoinery.FEAT_ID)
FLAT_ID = 'NMWoodworks.Flat'        # NM Lay Flat (nm_flat.FLAT_ID)
MADE_ID = 'nmjMade'                 # NM Drawer / Cabinet / Small Box edit item (nm_edit.FEAT_ID)
UNIT_KINDS = ('drawer', 'smallbox')  # glued up as one unit before the carcass
STOCK_COMP = 'Sheet stock'          # nm_flat.STOCK_COMP: never boards
PARALLEL = 0.99                     # |cos| above this: two boards are parallel
BETWEEN = 0.05                      # cm: a board's middle must lie this far inside the two sides to be "between"
NOTE = ('Suggestion only, worked out from the NM joints: check it against the real parts before you glue. '
        'Do a dry fit first.')


# ------------------------------------------------------------------------------------------------ small maths
def _t(p):
    return (p.x, p.y, p.z)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _unit(v):
    n = math.sqrt(_dot(v, v)) or 1.0
    return (v[0] / n, v[1] / n, v[2] / n)


def _try(f, default=None):
    try:
        return f()
    except Exception:
        return default


def design():
    return adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)


# ------------------------------------------------------------------------------------------------ boards
def board_key(body):
    """The key a board has in plan() and NM Check: '<occurrence path>|<body name>' ('' path = root). The job sheet
    can make the same key from a Lay Flat source body (a root-context proxy) to pass part numbers to html_fragment."""
    ctx = _try(lambda: body.assemblyContext)
    return '%s|%s' % (ctx.fullPathName if ctx else '', body.name)


class Board:
    """One visible solid body: name, comp (its component's name), path / occ_name (its occurrence; '' = root),
    body (world: proxy or root body), native, key, box ((x0, y0, z0), (x1, y1, z1)) cm, dims (sorted, mm),
    thick_mm, normal (thin direction), centre, method (how the thickness was measured), unit (drawer name or None)."""
    def __init__(self, body, occ):
        self.body = body
        self.occ = occ
        self.native = (_try(lambda: body.nativeObject) or body) if occ else body
        self.name = body.name
        self.comp = occ.component.name if occ else _try(lambda: body.parentComponent.name, '')
        self.path = occ.fullPathName if occ else ''
        self.occ_name = occ.name if occ else ''
        self.key = '%s|%s' % (self.path, self.name)
        bb = body.boundingBox
        self.box = (_t(bb.minPoint), _t(bb.maxPoint))
        self.centre = tuple((self.box[0][k] + self.box[1][k]) / 2 for k in range(3))
        self.unit = None
        self.dims, self.normal, self.method = measure(body)
        self.thick_mm = self.dims[0]

    def label(self, dup=False):
        return '%s (%s)' % (self.name, self.comp) if dup else self.name


def _big_face(body):
    best = None
    for f in body.faces:
        if isinstance(f.geometry, adsk.core.Plane) and (best is None or f.area > best.area + 1e-9):
            best = f
    return best


def measure(body):
    """(sorted sizes in mm, thin direction, method): Fusion's oriented minimum box when it has one ('smallest box'),
    else the extent across the biggest flat face ('across its biggest face'), else the axis box ('axis box')."""
    try:
        ob = body.orientedMinimumBoundingBox
        if ob is not None:
            pairs = sorted(((ob.length, ob.lengthDirection), (ob.width, ob.widthDirection), (ob.height, ob.heightDirection)),
                           key=lambda p: p[0])
            return [p[0] * 10 for p in pairs], _unit(_t(pairs[0][1])), 'smallest box'
    except Exception:
        pass
    try:
        f = _big_face(body)
        if f is not None:
            n = outward_world(f)
            d = [_dot(_t(v.geometry), n) for v in body.vertices]
            bb = body.boundingBox
            ext = sorted(getattr(bb.maxPoint, c) - getattr(bb.minPoint, c) for c in 'xyz')
            t = max(d) - min(d)
            return sorted([t * 10] + [e * 10 for e in ext[1:]]), n, 'across its biggest face'
    except Exception:
        pass
    bb = body.boundingBox
    ext = [(getattr(bb.maxPoint, c) - getattr(bb.minPoint, c), k) for k, c in enumerate('xyz')]
    ext.sort()
    n = [0.0, 0.0, 0.0]
    n[ext[0][1]] = 1.0
    return [e[0] * 10 for e in ext], tuple(n), 'axis box'


def face_normal(face):
    """Outward normal (a Plane's own normal can point inward when the face is reversed)."""
    try:
        ok, n = face.evaluator.getNormalAtPoint(face.pointOnFace)
        if ok:
            return n
    except Exception:
        pass
    return face.geometry.normal


def outward_world(face):
    """Outward normal of a flat face as a tuple, in the model's space also for a face seen through a (turned)
    occurrence: the direction from the proxy's own plane, the side from the native face's evaluator (whether an
    evaluator on a proxy answers in model space is not documented, 21 Dec 2026)."""
    g = _unit(_t(face.geometry.normal))
    nf = _try(lambda: face.nativeObject) or face
    try:
        ok, n = nf.evaluator.getNormalAtPoint(nf.pointOnFace)
        if ok:
            return g if _dot(_t(n), _t(nf.geometry.normal)) >= 0 else (-g[0], -g[1], -g[2])
    except Exception:
        pass
    try:
        return (-g[0], -g[1], -g[2]) if nf.isParamReversed else g
    except Exception:
        return g


def in_flat(occ):
    import nm_engrave as ne
    return ne.in_flat(occ)


def _skip_occ(occ):
    return in_flat(occ) or any(p.startswith(STOCK_COMP) for p in occ.fullPathName.split('+'))


def in_scope(path, scope):
    """scope: an occurrence path ('' / None = the whole design)."""
    return not scope or path == scope or path.startswith(scope + '+')


def scope_path(design_or_comp):
    """plan() takes the design or one occurrence (a component picked in the browser) or a component (its first
    occurrence)."""
    if design_or_comp is None:
        return None
    p = _try(lambda: design_or_comp.fullPathName)
    if p:
        return p
    if _try(lambda: design_or_comp.objectType, '') == adsk.fusion.Component.classType():
        occs = _try(lambda: design().rootComponent.allOccurrencesByComponent(design_or_comp))
        if occs and occs.count:
            return occs.item(0).fullPathName
    return None


def boards(des, scope=None):
    """[Board] of the visible solid bodies (see the module doc). scope: occurrence path or None."""
    out = []
    root = des.rootComponent
    if not scope:
        for b in root.bRepBodies:
            if b.isSolid and b.isVisible:
                out.append(Board(b, None))
    for occ in root.allOccurrences:
        if not _try(lambda: occ.isVisible, True) or _skip_occ(occ) or not in_scope(occ.fullPathName, scope):
            continue
        for b in occ.component.bRepBodies:
            p = b.createForAssemblyContext(occ)
            if p.isSolid and p.isVisible:
                out.append(Board(p, occ))
    mark_units(des, out)
    return out


def drawer_occ_names(des):
    """{occurrence name: label}: the drawers / small boxes NM Drawer / NM Small Box made (their edit items)."""
    out = {}
    for comp in des.allComponents:
        for cf in comp.features.customFeatures:
            try:
                if cf.definition.id != MADE_ID:
                    continue
                cv = cf.customNamedValues
                kind = cv.value('kind') if cv.isExistingValue('kind') else ''
                if kind not in UNIT_KINDS:
                    continue
                names = json.loads(cv.value('occs')) if cv.isExistingValue('occs') else []
                for n in names:
                    out[n] = 'small box' if kind == 'smallbox' else 'drawer'
                out.setdefault('@' + comp.name, 'small box' if kind == 'smallbox' else 'drawer')
            except Exception:
                pass
    return out


def mark_units(des, recs):
    """Board.unit = the drawer it belongs to (its occurrence name, without Fusion's ':1'), or None."""
    d = drawer_occ_names(des)
    for r in recs:
        if not r.path:
            continue
        parts = r.path.split('+')
        for i, p in enumerate(parts):
            comp = _try(lambda: r.occ.component.name) if i == len(parts) - 1 else None
            if p in d or (comp and '@' + comp in d and i == len(parts) - 1):
                r.unit = re.sub(r':\d+$', '', p)
                r.unit_kind = d.get(p) or d.get('@' + comp)
                break


# ------------------------------------------------------------------------------------------------ joints
def _pval(cf, pid):
    try:
        p = cf.parameters.itemById(pid)
        return p.value if p is not None else None
    except Exception:
        return None


def _entity(des, tok):
    try:
        ents = des.findEntityByToken(tok)
        return ents[0] if ents else None
    except Exception:
        return None


class Index:
    """Finds the Board records of a joint's body: exact (a proxy: its path + name), else every occurrence of the
    joint's component holding that native body (by identity, then by component + body name)."""
    def __init__(self, recs):
        self.by_key = {r.key: r for r in recs}
        self.by_native = {}
        for r in recs:
            self.by_native.setdefault((r.comp if r.path else _try(lambda: r.body.parentComponent.name, ''), r.name),
                                      []).append(r)
        self.recs = recs

    def find(self, ent, comp_name):
        """[Board]: the boards this joint body stands for (several when its component is used more than once)."""
        if ent is None:
            return []
        ctx = _try(lambda: ent.assemblyContext)
        if ctx:
            r = self.by_key.get('%s|%s' % (ctx.fullPathName, ent.name))
            return [r] if r else []
        same = [r for r in self.recs if _try(lambda: r.native == ent, False)]
        if same:
            return same
        return list(self.by_native.get((comp_name, ent.name), []))


def _through(cf, j, mode, a_thick_mm):
    """True / False (blind) for a tab / M&T joint, None for fingers."""
    if mode == 'corner':
        return None
    frac = _pval(cf, 'j%d_depth_frac' % j)
    frac = _pval(cf, 'depth_frac') if frac is None else frac
    depth = _pval(cf, 'j%d_depth' % j)
    depth = _pval(cf, 'depth') if depth is None else depth
    if frac and 0 < frac < 1:
        return False
    if depth and depth > 0 and a_thick_mm and depth * 10 < a_thick_mm - 0.01:
        return False
    return True


def joints(des, recs, index=None):
    """[{'a', 'b' (Board, A gets the slots / notches, B the tabs / fingers), 'mode' ('corner' | 'butt'), 'kind'
    ('fingers' | 'tabs' | 'M&T'), 'through' (True / False / None), 'feature' (timeline name), 'guessed' (mode read
    from the shape of the joint, an older NM Box), 'path'}] for the boards in recs; joints between boards not in
    recs (out of scope, hidden) are left out."""
    index = index or Index(recs)
    out = []
    for comp in des.allComponents:
        for cf in comp.features.customFeatures:
            try:
                if cf.definition.id != FEAT_ID:
                    continue
            except Exception:
                continue
            try:
                out += _feature_joints(des, comp, cf, index)
            except Exception:
                pass
    return out


def _feature_joints(des, comp, cf, index):
    nv = cf.customNamedValues
    has = nv.isExistingValue
    style = _pval(cf, 'style')
    mt = style is not None and int(round(style)) == 1
    if has('ops') and has('boards') and has('pairs'):
        ents = [_entity(des, t) for t in json.loads(nv.value('boards'))]
        pairs = [tuple(p) for p in json.loads(nv.value('pairs'))]
        modes = json.loads(nv.value('modes')) if has('modes') else None
        ops = json.loads(nv.value('ops'))
        joins = {i for i, op in ops if op == 'join'}
        rows = []
        for j, (ia, ib) in enumerate(pairs):
            if modes and j < len(modes):
                mode, guessed = modes[j], False
            elif len(pairs) == 1 and has('mode') and nv.value('mode') in ('corner', 'butt'):
                mode, guessed = nv.value('mode'), False
            else:
                mode, guessed = ('butt' if ib in joins else 'corner'), True
            rows.append((j, ents[ia] if ia < len(ents) else None, ents[ib] if ib < len(ents) else None, mode, guessed))
    else:                                       # a single joint made before boxes
        ea = _try(lambda: cf.dependencies.itemById('boardA').entity)
        eb = _try(lambda: cf.dependencies.itemById('boardB').entity)
        if ea is None and has('tokA'):
            ea = _entity(des, nv.value('tokA'))
        if eb is None and has('tokB'):
            eb = _entity(des, nv.value('tokB'))
        mode = nv.value('mode') if has('mode') else 'butt'
        rows = [(0, ea, eb, mode, False)]
    out = []
    for j, ea, eb, mode, guessed in rows:
        ras, rbs = index.find(ea, comp.name), index.find(eb, comp.name)
        for ra in ras:
            for rb in rbs:
                if ra.path != rb.path and not (ea is not None and _try(lambda: ea.assemblyContext)):
                    continue                    # one occurrence of a component used twice: pair inside it only
                if ra is rb:
                    continue
                th = _through(cf, j, mode, ra.thick_mm)
                kind = 'fingers' if mode == 'corner' else ('M&T' if mt else 'tabs')
                out.append({'a': ra, 'b': rb, 'mode': mode, 'kind': kind, 'through': th, 'feature': cf.name,
                            'guessed': guessed, 'path': ra.path})
    return out


def pair_set(js):
    """{frozenset of two board keys}: the board pairs that have an NM joint."""
    return {frozenset((j['a'].key, j['b'].key)) for j in js}


# ------------------------------------------------------------------------------------------------ the plan
def how(j):
    """'blind tabs' / 'through tabs' / 'fingers' / 'blind M&T' ..."""
    if j['kind'] == 'fingers':
        return 'fingers'
    return '%s %s' % ('through' if j['through'] else 'blind', j['kind'])


def _parallel(a, b):
    return abs(_dot(a.normal, b.normal)) > PARALLEL


def _between(x, p, q):
    n = p.normal
    cp, cq, cx = _dot(p.centre, n), _dot(q.centre, n), _dot(x.centre, n)
    lo, hi = min(cp, cq), max(cp, cq)
    return lo + BETWEEN < cx < hi - BETWEEN


def captured(recs, js):
    """{frozenset((P key, Q key)): [X keys]}: X goes into both P and Q (X is the tab board, or fingers), P and Q are
    parallel and X lies between them: X must be in P before Q closes (it cannot go in afterwards)."""
    by = {r.key: r for r in recs}
    into = {}                                   # X key -> {partner key}
    for j in js:
        if j['mode'] == 'corner':
            into.setdefault(j['a'].key, set()).add(j['b'].key)
            into.setdefault(j['b'].key, set()).add(j['a'].key)
        else:
            into.setdefault(j['b'].key, set()).add(j['a'].key)
    out = {}
    for xk, parts in into.items():
        x = by[xk]
        ps = sorted(parts)
        for i in range(len(ps)):
            for k in range(i + 1, len(ps)):
                p, q = by[ps[i]], by[ps[k]]
                if _parallel(p, q) and not _parallel(x, p) and _between(x, p, q):
                    out.setdefault(frozenset((p.key, q.key)), []).append(xk)
    return out


def _natural(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', s)]


def plan(design_or_comp=None, recs=None, js=None):
    """The suggested assembly order as plain data (no Fusion objects):
    {'note', 'boards': {key: {'name', 'comp', 'label', 'unit'}}, 'joints': [{'a', 'b' (keys), 'kind', 'through',
     'how', 'guessed', 'feature'}], 'per_board': {key: {'goes_into': [[key, how]], 'receives': [[key, how]],
     'fingers': [key]}}, 'captured': [{'board', 'between': [P, Q]}], 'units': [{'name', 'kind', 'boards'}],
     'steps': [{'n', 'unit', 'verb', 'what': [keys], 'into': key | None, 'how', 'text'}], 'loose': [keys],
     'guessed': bool}
    design_or_comp: the design (None = the active one), an occurrence or a component (only its boards)."""
    des = None
    scope = None
    if recs is None:
        obj = design_or_comp
        if obj is None or _try(lambda: obj.rootComponent) is not None:      # a design
            des = obj or design()
        else:
            des = design()
            scope = scope_path(obj)
        recs = boards(des, scope)
    if js is None:
        js = joints(des or design(), recs)
    by = {r.key: r for r in recs}
    names = {}
    for r in recs:
        names.setdefault(r.name, set()).add(r.comp)
    dup = {n for n, cs in names.items() if len(cs) > 1}
    P = {'note': NOTE, 'boards': {}, 'joints': [], 'per_board': {}, 'captured': [], 'units': [], 'steps': [],
         'loose': [], 'guessed': any(j['guessed'] for j in js)}
    for r in recs:
        P['boards'][r.key] = {'name': r.name, 'comp': r.comp, 'label': r.label(r.name in dup), 'unit': r.unit}
        P['per_board'][r.key] = {'goes_into': [], 'receives': [], 'fingers': []}
    for j in js:
        a, b = j['a'].key, j['b'].key
        P['joints'].append({'a': a, 'b': b, 'kind': j['kind'], 'through': j['through'], 'how': how(j),
                            'guessed': j['guessed'], 'feature': j['feature']})
        if j['mode'] == 'corner':
            P['per_board'][a]['fingers'].append(b)
            P['per_board'][b]['fingers'].append(a)
        else:
            P['per_board'][b]['goes_into'].append([a, how(j)])
            P['per_board'][a]['receives'].append([b, how(j)])
    # ---- units: drawers first, each glued as one; then the carcass
    units = {}
    for r in recs:
        if r.unit:
            units.setdefault(r.unit, []).append(r.key)
    steps = []

    def step(unit, verb, what, into=None, how_=''):
        s = {'n': len(steps) + 1, 'unit': unit, 'verb': verb, 'what': list(what), 'into': into, 'how': how_}
        s['text'] = step_text(s, P)
        steps.append(s)
    for u in sorted(units, key=_natural):
        ks = sorted(units[u], key=lambda k: _natural(by[k].name))
        kind = getattr(by[ks[0]], 'unit_kind', 'drawer') or 'drawer'
        P['units'].append({'name': u, 'kind': kind, 'boards': ks})
        inner = [j for j in js if j['a'].key in units[u] and j['b'].key in units[u]]
        step(u, 'unit', ks, None, ', '.join(sorted({how(j) for j in inner})) or 'no NM joints')
    carc = [r for r in recs if not r.unit]
    cj = [j for j in js if not j['a'].unit and not j['b'].unit]
    if carc:
        P['units'].append({'name': 'carcass', 'kind': 'carcass', 'boards': [r.key for r in carc]})
    cap = captured(carc, cj)
    for pq, xs in sorted(cap.items(), key=lambda kv: sorted(kv[0])):
        p, q = sorted(pq, key=lambda k: _natural(by[k].name))
        for x in sorted(xs, key=lambda k: _natural(by[k].name)):
            P['captured'].append({'board': x, 'between': [p, q]})
    _carcass_steps(carc, cj, cap, by, step)
    jk = {j['a'].key for j in js} | {j['b'].key for j in js}
    P['loose'] = sorted((r.key for r in carc if r.key not in jk), key=lambda k: _natural(by[k].name))
    for k in P['loose']:
        step('carcass', 'loose', [k])
    if units and carc:
        step('carcass', 'fit', sorted(units, key=_natural))
    P['steps'] = steps
    return P


def _jhow(js, xs, p):
    """How the boards xs go into p, in words ('blind tabs'; mixed: 'blind tabs, fingers')."""
    hs = set()
    for j in js:
        if j['a'].key == p and j['b'].key in xs or j['b'].key == p and j['a'].key in xs:
            hs.add(how(j))
    return ', '.join(sorted(hs))


def _carcass_steps(carc, js, cap, by, step):
    """Captured groups first (inner pairs before the pairs that hold them), then every other board along its joints."""
    done = set()
    held = {x for xs in cap.values() for x in xs}
    nat = lambda k: _natural(by[k].name)
    # inner first: a pair whose sides are themselves captured by another pair; then the pair holding the most boards
    order = sorted(cap.items(), key=lambda kv: (not all(k in held for k in kv[0]), -len(kv[1]), sorted(map(nat, kv[0]))))
    for pq, xs in order:
        p, q = sorted(pq, key=nat)
        if p in done and q in done:
            continue
        if q in done and p not in done:
            p, q = q, p
        xs = sorted(xs, key=nat)
        if p not in done:
            new = [x for x in xs if x not in done]
            if new == xs:
                step('carcass', 'into', xs, p, _jhow(js, set(xs), p))
            else:
                step('carcass', 'group_into', sorted(done & set(xs) | set(new), key=nat), p, _jhow(js, set(xs), p))
            done.update([p] + xs)
        else:
            step('carcass', 'into', [x for x in xs if x not in done] or xs, p, _jhow(js, set(xs), p))
            done.update(xs)
        step('carcass', 'close', xs, q, _jhow(js, set(xs), q))
        done.add(q)
    # the rest along the joints (breadth first from what is glued); a separate cluster starts at its busiest board
    nodes = [r.key for r in carc]
    adj = {}
    for j in js:
        adj.setdefault(j['a'].key, []).append(j)
        adj.setdefault(j['b'].key, []).append(j)
    while True:
        todo = [k for k in nodes if k not in done and k in adj]
        if not todo:
            break
        front = None
        for k in sorted(todo, key=nat):
            if any((j['a'].key if j['b'].key == k else j['b'].key) in done for j in adj[k]):
                front = k
                break
        if front is None:                       # nothing glued touches these yet: start with the busiest board
            front = sorted(todo, key=lambda k: (-len(adj[k]), nat(k)))[0]
            step('carcass', 'start', [front])
            done.add(front)
            continue
        js_ = [j for j in adj[front] if (j['a'].key if j['b'].key == front else j['b'].key) in done]
        into = [j for j in js_ if j['b'].key == front and j['mode'] != 'corner']
        onto = [j for j in js_ if j['a'].key == front and j['mode'] != 'corner']
        fing = [j for j in js_ if j['mode'] == 'corner']
        if into:
            step('carcass', 'add_into', [front], into[0]['a'].key, how(into[0]))
        elif onto:
            step('carcass', 'add_onto', [front], onto[0]['b'].key, how(onto[0]))
        else:
            other = fing[0]['a'].key if fing[0]['b'].key == front else fing[0]['b'].key
            step('carcass', 'add_fingers', [front], other, 'fingers')
        done.add(front)


def _lab(P, k, numbers=None, others=None):
    """'#7 Shelf' (numbers: {key or name: part number}); a board without a number that others names
    ({key: 'other sheet'}, 21 Dec 2026 job sheet: boards cut from another sheet or job) -> 'Shelf (other sheet)'."""
    b = P['boards'].get(k, {'label': k.split('|')[-1]})
    n = None
    if numbers:
        n = numbers.get(k)
        if n is None:
            n = numbers.get(b.get('name'))
    if n is not None:
        return '#%s %s' % (n, b['label'])
    tag = others.get(k) if others else None
    return '%s (%s)' % (b['label'], tag) if tag else b['label']


def _list(P, ks, numbers=None, others=None):
    labs = [_lab(P, k, numbers, others) for k in ks]
    return labs[0] if len(labs) == 1 else ', '.join(labs[:-1]) + ' and ' + labs[-1]


def step_text(s, P, numbers=None, others=None):
    """The step in plain words; numbers = {board key (or board name): part number} puts "#7" in front of names;
    others = {board key: 'other sheet'} marks boards without a number (job sheet, 21 Dec 2026)."""
    v, w, h = s['verb'], s['what'], s['how']
    hh = ' (%s)' % h if h else ''
    into = _lab(P, s['into'], numbers, others) if s.get('into') else ''
    if v == 'unit':
        kind = next((u['kind'] for u in P['units'] if u['name'] == s['unit']), 'drawer')
        # 21 Dec 2026 (horseDryerStand): one component placed twice (middle:1, middle:2) listed every board twice;
        # name the boards of one copy and say how many there are.
        occs = []
        for k in w:
            o = k.rsplit('|', 1)[0]
            if o not in occs:
                occs.append(o)
        if len(occs) > 1:
            one = [k for k in w if k.rsplit('|', 1)[0] == occs[0]]
            return 'Glue up the %d %ss "%s", each as one unit, all its joints at once: %s%s.' % (
                len(occs), kind, s['unit'], _list(P, one, numbers, others), hh)
        return 'Glue up %s "%s" as one unit, all its joints at once: %s%s.' % (kind, s['unit'], _list(P, w, numbers, others), hh)
    if v == 'into':
        return 'Glue %s into %s%s.' % (_list(P, w, numbers, others), into, hh)
    if v == 'group_into':
        return 'Glue the part glued so far (%s) into %s%s.' % (_list(P, w, numbers, others), into, hh)
    if v == 'close':
        return ('Close with %s: it goes onto %s all at once (%s), before the glue sets. %s cannot go in after %s is '
                'on.' % (into, _list(P, w, numbers, others), h or 'joints', 'They' if len(w) > 1 else 'It', into))
    if v == 'add_into':
        return 'Add %s: it goes into %s%s.' % (_list(P, w, numbers, others), into, hh)
    if v == 'add_onto':
        return 'Add %s: it goes onto %s (the tabs of %s go into it%s).' % (_list(P, w, numbers, others), into, into,
                                                                         ', ' + h if h else '')
    if v == 'add_fingers':
        return 'Add %s: fingers with %s.' % (_list(P, w, numbers, others), into)
    if v == 'start':
        return 'Start a separate group with %s (nothing glued so far joins it).' % _list(P, w, numbers, others)
    if v == 'loose':
        return '%s has no NM joint: fix it with glue, screws or dowels where it sits.' % _list(P, w, numbers, others)
    if v == 'fit':
        return 'When the glue is dry: fit the %s %s.' % ('drawers' if len(w) > 1 else 'drawer',
                                                       ', '.join('"%s"' % x for x in w))
    return v


def text_lines(P, numbers=None):
    """The plan as plain lines (NM Check's results box / the log)."""
    out = ['%d. %s' % (s['n'], step_text(s, P, numbers)) for s in P['steps']]
    if P.get('guessed'):
        out.append('Some joints come from an NM Box made before 21 Dec 2026: fingers or tabs is read from the shape.')
    return out


def html_fragment(P, numbers=None, others=None):
    """The plan as an HTML snippet for the job sheet (class names only, no colours of its own: the page's style
    applies). numbers: {board key (board_key) or board name: part number} -> "#7 Shelf 3"; others: {board key: text}
    for boards without a number -> "Shelf 3 (other sheet)"."""
    e = html.escape
    h = ['<div class="nm-assembly">', '<p class="nm-asm-note"><b>%s</b></p>' % e(P['note'])]
    if not P['steps']:
        h.append('<p>No boards with NM joints found.</p></div>')
        return ''.join(h)
    h.append('<ol class="nm-asm-steps">')
    for s in P['steps']:
        h.append('<li class="nm-asm-%s">%s</li>' % (e(s['verb']), e(step_text(s, P, numbers, others))))
    h.append('</ol>')
    if P['captured']:
        h.append('<p class="nm-asm-captured"><b>Captured</b> (must go in before the second side closes): %s</p>' % e(
            '; '.join('%s between %s and %s' % (_lab(P, c['board'], numbers, others), _lab(P, c['between'][0], numbers, others),
                                                _lab(P, c['between'][1], numbers, others)) for c in P['captured'])))
    if P.get('guessed'):
        h.append('<p class="nm-asm-guess">Some joints come from an NM Box made before 21 Dec 2026: fingers or tabs is '
                 'read from the shape.</p>')
    h.append('</div>')
    return ''.join(h)
