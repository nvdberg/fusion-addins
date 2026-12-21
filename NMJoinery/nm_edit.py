"""
Edit an NM Drawer / NM Cabinet after it was made.

Every drawer, bank of drawers or cabinet made from its dialog gets one extra item at the end of the timeline
("NM Drawer <name>" / "NM Cabinet <name>", a custom feature holding an empty base feature). It remembers the dialog
values, the user parameters and the components that were made. Double-click it and the same dialog opens, filled in:
- only sizes changed (and each one is a plain parameter) -> those parameters are set, nothing is rebuilt, so
  anything that refers to the boards (CAM, your own joints) stays;
- anything else (joints, layout, number of drawers, sections, ...) -> the old components and parameters are
  deleted and it is built again with the same parameter names, in the same place.
"""
import json, os, sys, importlib, traceback
import adsk.core, adsk.fusion

FEAT_ID = 'nmjMade'
EDIT_ID = 'nmjMadeEdit'
EDIT_NAME = 'Edit NM Box'      # the edit dialog's title: one definition for drawer, cabinet and small box (13 Dec)
HERE = os.path.dirname(os.path.abspath(__file__))
MODULES = {'drawer': 'nm_drawer', 'cabinet': 'nm_cabinet', 'smallbox': 'nm_smallbox'}
LABEL = {'drawer': 'NM Drawer', 'cabinet': 'NM Cabinet', 'smallbox': 'NM Small Box'}
TOL = 1e-3          # cm (0.01 mm): sizes closer than this are the same (inch values are rounded to 0.0001 in)
nm = None
definition = None


def mod(kind):
    name = MODULES[kind]
    return sys.modules.get(name) or importlib.import_module(name)


def builder(kind, o):
    M = mod(kind)
    if kind != 'drawer':                 # cabinet, small box
        return M.build
    return M.build_bank if M.is_bank(o) else M.build


GAP = 5.0           # cm: room between a new build and the models already there


def _box(b):
    """(min, max) corner tuples of a bounding box, or None when it is empty."""
    if not b:
        return None
    lo, hi = b.minPoint, b.maxPoint
    lo, hi = (lo.x, lo.y, lo.z), (hi.x, hi.y, hi.z)
    return (lo, hi) if all(a <= c for a, c in zip(lo, hi)) else None


def _union(bs):
    bs = [b for b in bs if b]
    if not bs:
        return None
    return (tuple(min(b[0][i] for b in bs) for i in range(3)), tuple(max(b[1][i] for b in bs) for i in range(3)))


def _meet(a, b, tol=1e-4):
    return all(a[0][i] < b[1][i] - tol and b[0][i] < a[1][i] - tol for i in range(3))


def clear_shift(old, new):
    """How far (cm, along +X) the new build has to move so it is not in or on top of the models already there:
    0 when it already clears them all, else just past the right side of everything there plus GAP."""
    new = _union(new)
    old = [b for b in old if b]
    if not new or not any(_meet(new, b) for b in old):
        return 0.0
    return max(b[1][0] for b in old) + GAP - new[0][0]


def clear_of_others(des, n0):
    """A new build (root occurrences n0 on) that lands in or on the visible models already in the design is moved
    along +X past them. Returns the shift in cm."""
    root = des.rootComponent
    old, new = [], []
    for i in range(root.occurrences.count):
        x = root.occurrences.item(i)
        if i >= n0:
            new.append(_box(x.boundingBox))
        elif x.isVisible:
            old.append(_box(x.boundingBox))
    for i in range(root.bRepBodies.count):
        b = root.bRepBodies.item(i)
        if b.isVisible:
            old.append(_box(b.boundingBox))
    dx = clear_shift(old, new)
    if dx <= 0:
        return 0.0
    for i in range(n0, root.occurrences.count):
        x = root.occurrences.item(i)
        tf = x.transform2
        v = tf.translation
        v.x = v.x + dx
        tf.translation = v
        x.transform2 = tf
    if des.designType == adsk.fusion.DesignTypes.ParametricDesignType:
        try:
            if des.snapshots.hasPendingSnapshot:
                des.snapshots.add()             # capture the position, or the next recompute moves it back
        except Exception:
            nm.log('made: position not captured:\n' + traceback.format_exc())
    return dx


def made(kind, o, clear=True):
    """Builds from the dialog values o and adds the edit item. Returns what the build returned. clear: a new build
    that lands in or on the models already there is moved along +X past them (not on Edit: that keeps its place)."""
    des = nm.design()
    root, up = des.rootComponent, des.userParameters
    pre = mod('drawer').unique_prefix(des, o['name'])     # the prefix the build is about to take
    p0 = {up.item(i).name for i in range(up.count)}
    n0 = root.occurrences.count
    res = builder(kind, o)(o)
    occs = [root.occurrences.item(i) for i in range(n0, root.occurrences.count)]
    params = [up.item(i).name for i in range(up.count) if up.item(i).name not in p0]
    try:
        main = (next((x for x in occs if x.component.name == o['name']), None)
                or next((x for x in occs if not __import__('nm_engrave').is_flat_comp(x.component)), occs[0]))
        feats = main.component.features
        cfi = feats.customFeatures.createInput(definition)
        bf = feats.baseFeatures.add()
        bf.startEdit()
        bf.finishEdit()
        bf.name = 'Settings'
        cfi.setStartAndEndFeatures(bf, bf)
        cf = feats.customFeatures.add(cfi)
        cf.name = '%s %s' % (LABEL[kind], o['name'])
        cv = cf.customNamedValues
        cv.addOrSetValue('kind', kind)
        cv.addOrSetValue('opts', json.dumps(o))
        cv.addOrSetValue('pre', pre)
        cv.addOrSetValue('params', json.dumps(params))
        cv.addOrSetValue('occs', json.dumps([x.name for x in occs]))
        cv.addOrSetValue('tokens', json.dumps([x.entityToken for x in occs]))   # still found after a rename
    except Exception:
        nm.log('edit item not made:\n' + traceback.format_exc())
    if clear:
        try:
            dx = clear_of_others(des, n0)
            if dx:
                nm.log('%s %s: moved %.1f mm along X, clear of the models already there' % (LABEL[kind], o['name'], dx * 10))
        except Exception:
            nm.log('made: not moved clear:\n' + traceback.format_exc())
    return res


def record(cf):
    cv = cf.customNamedValues
    try:
        tokens = json.loads(cv.value('tokens') or '[]')         # items made before 0.8.0 have no tokens
    except Exception:
        tokens = []
    return {'kind': cv.value('kind'), 'opts': json.loads(cv.value('opts')), 'pre': cv.value('pre'),
            'params': json.loads(cv.value('params')), 'occs': json.loads(cv.value('occs')), 'tokens': tokens}


def direct(up, name):
    """The user parameter when it holds a plain value (no other parameter in it), else None."""
    p = up.itemByName(name)
    return p if p and p.dependencyParameters.count == 0 else None


def current(rec):
    """The stored dialog values, with the sizes read back from the parameters (Change Parameters may have changed
    them since)."""
    up = nm.design().userParameters
    o, pre = dict(rec['opts']), rec['pre']
    M = mod(rec['kind'])
    inches = int(o.get('units', 0)) == 1

    def now(name):
        """A plain parameter: its expression. One that follows others (bt = {t}): its present value, so a later
        rebuild uses what the boards are now (and links bt to t again when they are equal)."""
        p = up.itemByName(name)
        if not p:
            return None
        if p.dependencyParameters.count == 0:
            return p.expression
        return mod('drawer').fmt(p.value * 10, inches)
    for k in M.VALUE_KEYS:
        e = now(pre + k)
        if e is not None and k in o:
            o[k] = e
    if 'jg' not in o:
        o['jg'] = 'nmj_gap'        # made before the Glue gap field (2 Dec 2026): it followed nmj_gap, show it as built
    if 'ticks' not in o:
        o['ticks'] = False         # made before the slide line ticks (2 Dec 2026): it has none, keep it so
    if True:                       # drawer and cabinet
        if 'bit' not in o:         # made before the Router bit field (2 Dec 2026): it was drawn for nmj_bit
            o['bit'], o['bitname'], o['bitnom'] = 'nmj_bit', '', ''
        p = up.itemByName(pre + 'bit')
        if p and p.expression.strip() != o['bit'].strip():
            um = nm.design().unitsManager
            try:
                moved = abs(um.evaluateExpression(p.expression, 'mm') - um.evaluateExpression(o['bit'], 'mm')) > 1e-6
            except Exception:
                moved = True
            if moved:              # Change Parameters gave it another size: that is no longer the tool picked
                o['bit'], o['bitname'], o['bitnom'] = p.expression, '', ''
    if hasattr(M, 'back'):         # small box: one dialog field for several parameters
        o = M.back(o, lambda k: now(pre + k))
    if rec['kind'] == 'drawer' and o.get('multi') and hasattr(M, 'grid_back'):
        o = M.grid_back(o, lambda k: now(pre + k))     # Multiple: each drawer's W / H parameter
    if rec['kind'] == 'cabinet':
        o['sections'] = [dict(s) for s in o['sections']]
        for i in range(int(o['ns']) - 1):
            e = now(pre + 's%d' % (i + 1))
            if e is not None:
                o['sections'][i]['sh'] = e
    return o


# drawer: they move the slide line groove's ends (with slides the box length is {sl} / {bl} (+ {et}), never 'd')
LINE_KEYS = ('sl', 'bl', 't', 'bit', 'sback', 'et')
CAB_LINE_KEYS = ('ft', 'bit')       # cabinet: its drawers' faces / bit (d, t, back: the inside depth, rebuilt anyway)


def line_moves(kind, M, new, diff):
    """True when a change moves the ends of a drawer's slide line groove while it has its "<board> slide line" wire
    (names outside). That wire has a fixed length, so a size-only change would leave it too long or too short
    (past the groove, over the fingers, off the board): the drawer is built again instead."""
    D = mod('drawer')
    if kind == 'drawer':
        o = dict(D.DEFAULTS, **new)
        return bool(set(diff) & set(LINE_KEYS)) and D.outside_names(o) and D.has_slides(o) and bool(o['marks'])
    if not (set(diff) & set(CAB_LINE_KEYS)) or not (new.get('engrave') and new.get('eout')):
        return False
    try:
        for k, sc in enumerate(M.sections(new)):
            if sc['kind'] == 0:
                d = M.drawer_opts(new, k)
                if D.outside_names(d) and D.has_slides(d) and d['marks']:
                    return True
        return False
    except Exception:
        nm.log('edit: slide line check:\n' + traceback.format_exc())
        return True                             # not sure: build again


def size_changes(rec, old, new):
    """[(parameter, new expression)] when only sizes changed and each is a plain parameter; None = rebuild."""
    des = nm.design()
    up, um = des.userParameters, des.unitsManager
    pre, kind = rec['pre'], rec['kind']
    M = mod(kind)
    mm = lambda e: um.evaluateExpression(e, 'mm')

    def same(a, b):                             # '450 mm' and '17.7165 in' are the same size
        if a == b:
            return True
        try:
            return isinstance(a, str) and isinstance(b, str) and abs(mm(a) - mm(b)) < TOL
        except Exception:
            return False
    if hasattr(M, 'size_changes'):              # small box: its own field -> parameter map
        return M.size_changes(rec, old, new, direct, same)
    dflt = M.DEFAULTS                           # an item made before a setting existed had its default
    diff = [k for k in set(old) | set(new) if not k.startswith('_') and k != 'units'
            and not same(old.get(k, dflt.get(k)), new.get(k, dflt.get(k)))]
    if line_moves(kind, M, new, diff):
        return None                             # the slide line wire would no longer match its groove
    out = []
    if kind == 'drawer':
        same_t = lambda o: abs(mm(o['bt']) - mm(o['t'])) < TOL
        if same_t(old) != same_t(new):
            return None
        if new.get('pull') == 3 and (mm(old.get('ue', '0 mm')) > TOL) != (mm(new.get('ue', '0 mm')) > TOL):
            return None                         # notch pull: the top edge rounds come or go (sketches added / left out)
        skip = ({'w', 'd', 'h'} if new['size'] in (1, 2) else set()) | ({'bt'} if same_t(new) else set())
        skip |= {'bit', 'bitname', 'bitnom'}              # the bit: its own parameter (its tool name: the comment, in apply)
        b0, b1 = (old.get('bit') or 'nmj_bit').strip(), (new.get('bit') or 'nmj_bit').strip()
        if b0 != b1:                            # also nmj_bit -> 6.35 mm: same size, but no longer follows nmj_bit
            p = up.itemByName(pre + 'bit')
            if not p:
                return None                     # made before the Router bit field: build again
            out.append((p, b1))
        if 'grid' in diff:                      # Multiple: only cell sizes changed -> their parameters
            if not (new.get('multi') and old.get('multi') and hasattr(M, 'grid_cells')):
                return None
            g0, g1 = M.grid_cells(dict(dflt, **old)), M.grid_cells(dict(dflt, **new))
            if len(g0) != len(g1) or len(g0[0]) != len(g1[0]):
                return None
            for r, (l0, l1) in enumerate(zip(g0, g1), 1):
                for c, (a, b) in enumerate(zip(l0, l1), 1):
                    if a[0] != b[0] or (a[3:4] or [''])[0] != (b[3:4] or [''])[0]:
                        return None             # a drawer ticked / unticked or renamed: build again
                    for i, k in ((1, 'w'), (2, 'h')):
                        if not same(a[i], b[i]):
                            p = direct(up, '%s%s%d_%d' % (pre, k, r, c))
                            if not p:
                                return None
                            out.append((p, b[i]))
            skip = skip | {'grid'}
    else:
        skip = {'sections', 'bit', 'bitname', 'bitnom'}
        b0, b1 = (old.get('bit') or 'nmj_bit').strip(), (new.get('bit') or 'nmj_bit').strip()
        if b0 != b1:
            p = up.itemByName(pre + 'bit')
            if not p:
                return None                     # made before the Router bit field: build again
            out.append((p, b1))
        g0, g1 = M.geom(old), M.geom(new)
        secs = M.sections(new)
        if len(M.sections(old)) != len(secs):
            return None
        for i, (a, b) in enumerate(zip(M.sections(old), secs)):
            sd = [k for k in set(a) | set(b) if not same(a.get(k), b.get(k))]
            if any(k != 'sh' for k in sd):
                return None
            if sd and i < len(secs) - 1:
                p = direct(up, pre + 's%d' % (i + 1))
                if not p:
                    return None
                out.append((p, b['sh']))
            if b['kind'] == 1 and M.door_count(a, g0) != M.door_count(b, g1):
                return None                     # Auto doors: one became two or the other way round
        slides = [s for s in secs if s['kind'] == 0 and not mod('drawer').SLIDES[s['slide']].get('none')]
        if slides and abs(g0['id'] - g1['id']) > 0.01:
            return None                         # the slide length was picked from the inside depth (d, bk, bin, t)
    for k in diff:
        if k in skip:
            continue
        if k not in M.VALUE_KEYS:
            return None
        p = direct(up, pre + k)
        if not p:
            return None
        out.append((p, new[k]))
    return out


def _cname(occ):
    try:
        return occ.component.name
    except Exception:
        return None


def places(rec, found):
    """Where the old components were: ({component name: transform}, the transform for a new one). By name, not by
    position: a drawer ticked / unticked or Lay flat on / off changes the list, and by position the drawers after it
    got another one's place (or none: at the origin). Each old one is known by its name now and by the name it was
    built with (rec['occs'] = 'Name:1', so a renamed component still finds its place). A new component (no old one of
    that name, e.g. a flat copy just ticked) takes the first old one's place: the place they all share when they were
    moved together."""
    place, tfs = {}, []
    for i, occ in enumerate(found):
        if not occ:
            continue
        try:
            tf = occ.transform2
        except Exception:
            continue
        tfs.append(tf)
        names = [_cname(occ)]
        if i < len(rec['occs']):
            names.append(str(rec['occs'][i]).rsplit(':', 1)[0])
        for n in names:
            if n and n not in place:
                place[n] = tf
    return place, (tfs[0] if tfs else None)


def rebuild(rec, new):
    des = nm.design()
    root, up = des.rootComponent, des.userParameters
    tokens = rec.get('tokens') or []
    found = []
    for i, n in enumerate(rec['occs']):
        occ = None
        if i < len(tokens):
            try:
                hits = des.findEntityByToken(tokens[i])
                occ = adsk.fusion.Occurrence.cast(hits[0]) if hits else None
            except Exception:
                occ = None
        if not occ or not occ.isValid:
            occ = root.occurrences.itemByName(n)
        found.append(occ)
    place, spare = places(rec, found)
    memo = {}                                   # per joint settings you changed (NM Box edit): put back after
    for occ in found:
        if not occ:
            continue
        try:
            comps = [occ.component] + [occ.component.allOccurrences.item(i).component
                                       for i in range(occ.component.allOccurrences.count)]
            for c in comps:
                nm.joint_memo(c, memo)
        except Exception:
            nm.log('edit: joint settings not read:\n' + traceback.format_exc())
    for occ in found:
        if occ:
            occ.deleteMe()
    left = [n for n in rec['params']]
    for _ in range(len(left) + 1):              # parameters that others use go last
        keep = []
        for n in left:
            p = up.itemByName(n)
            try:
                if p and not p.deleteMe():
                    keep.append(n)
            except Exception:
                keep.append(n)
        if len(keep) == len(left):
            break
        left = keep
    if left:
        nm.log('edit: parameters still in use elsewhere, kept: %s' % ', '.join(left))
    n0 = root.occurrences.count
    nm.carry.clear()
    nm.carry.update(memo)
    nm.carry_used.clear()
    del nm.carry_failed[:]
    try:
        made(rec['kind'], new, clear=False)     # Edit: back in its own place (below), not moved clear
    finally:
        lost = ['%s: %s' % (k[0], ' / '.join(sorted(k[1]))) for k in memo if k not in nm.carry_used]
        lost = [x for x in lost if not any(f.startswith(x + ' (') for f in nm.carry_failed)] + list(nm.carry_failed)
        nm.carry.clear()
        nm.carry_used.clear()
        del nm.carry_failed[:]
    if memo:
        nm.log('edit: own joint settings put back on %d of %d joints' % (len(memo) - len(lost), len(memo)))
    moved = False
    for i in range(n0, root.occurrences.count):
        x = root.occurrences.item(i)
        tf = place.get(_cname(x), spare)        # by name: ticks / Lay flat can add or drop occurrences
        if tf and not tf.isEqualTo(adsk.core.Matrix3D.create()):
            x.transform2 = tf
            moved = True
    if moved and des.designType == adsk.fusion.DesignTypes.ParametricDesignType:
        try:
            if des.snapshots.hasPendingSnapshot:
                des.snapshots.add()             # capture the position, or the next recompute moves it back
        except Exception:
            nm.log('edit: position not captured:\n' + traceback.format_exc())
    return lost


def bit_comments(rec, new):
    """The bit parameters' comments name the tool picked (the drawer's, a grid's and each of its drawers')."""
    try:
        up = nm.design().userParameters
        txt = mod('drawer').bit_comment(new)
        for n in [rec['pre'] + 'bit'] + [n for n in rec['params'] if n.endswith('_bit')]:
            p = up.itemByName(n)
            if p and ': ' in p.comment:
                p.comment = p.comment.split(': ', 1)[0] + ': ' + txt
    except Exception:
        nm.log('edit: bit comment not updated:\n' + traceback.format_exc())


def gap_comment(rec, new):
    """<name>_jg's comment: per side and the real total, from the value now (16 Dec: 'glue gap per side (0.125 mm =
    0.25 mm total play; ...)'), after a size-only edit changed it."""
    try:
        p = nm.design().userParameters.itemByName(rec['pre'] + 'jg')
        if p and ': ' in p.comment:
            p.comment = p.comment.split(': ', 1)[0] + ': ' + mod('drawer').jg_comment(p.expression)
    except Exception:
        nm.log('edit: glue gap comment not updated:\n' + traceback.format_exc())


def apply(cf, new):
    """Applies the edited dialog values. Returns 'sizes' or 'rebuilt'."""
    rec = record(cf)
    old = mod(rec['kind']).upgrade(current(rec))  # same footing as the dialog (older items: slide ids, front, ...)
    ch = size_changes(rec, old, new)
    if ch is not None:
        if ch:
            try:                                # one recompute for all of them
                nm.design().modifyParameters([p for p, _ in ch], [adsk.core.ValueInput.createByString(e) for _, e in ch])
            except Exception:
                for p, e in ch:
                    p.expression = e
        if rec['kind'] in ('drawer', 'smallbox'):
            bit_comments(rec, new)
            gap_comment(rec, new)
        cf.customNamedValues.addOrSetValue('opts', json.dumps(new))
        return 'sizes'
    lost = rebuild(rec, new)
    if lost:
        nm.log('edit: own joint settings not put back: %s' % '; '.join(lost))
        nm.ui.messageBox('Rebuilt. These joints had their own settings (NM Box edit) that could not be put back, '
                         'because those boards no longer meet or the settings no longer fit:\n\n%s\n\n'
                         'They use the drawer / cabinet settings now; double-click the NM Box item to change them '
                         'again.' % '\n'.join(lost), 'NM Edit')
    return 'rebuilt'


class EditExecute(adsk.core.CommandEventHandler):
    def __init__(self, cf, kind):
        super().__init__()
        self.cf, self.kind = cf, kind

    def notify(self, args):
        try:
            M = mod(self.kind)
            o = M.read(args.command.commandInputs)
            bad = M.check(o)
            if bad:
                nm.ui.messageBox('\n'.join(bad), LABEL[self.kind])
                return
            r = apply(self.cf, o)
            nm.log('edit %s %s: %s' % (self.kind, o['name'], r))
        except Exception:
            nm.log('edit failed:\n' + traceback.format_exc())
            nm.ui.messageBox('%s edit failed:\n%s' % (LABEL.get(self.kind, 'NM'), traceback.format_exc()))


class EditCreated(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cf = adsk.fusion.CustomFeature.cast(nm.ui.activeSelections.item(0).entity)
            rec = record(cf)
            kind = rec['kind']
            M = mod(kind)
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False      # starting another command = Cancel, not OK (an auto-OK mid-build crashed Fusion)
            if hasattr(M, 'DIALOG_SIZE'):            # small box: wider, so the labels fit
                cmd.setDialogInitialSize(*M.DIALOG_SIZE)
                cmd.setDialogMinimumSize(*M.DIALOG_MIN)
            else:
                cmd.setDialogInitialSize(380, 680)
            # the title per kind: CommandDefinition.name is read / write (API docs); whether a dialog already being
            # created picks it up is not documented, so it goes back to the generic name when the dialog closes
            # (Destroy): if Fusion only reads it at the next open, the title stays the generic one, never wrong.
            try:
                cmd.parentCommandDefinition.name = 'Edit ' + LABEL.get(kind, 'NM Box')
            except Exception:
                pass
            h = EditDestroy()
            cmd.destroy.add(h)
            nm.handlers.append(h)
            if hasattr(M, 'note'):
                M.note = ''
            M.add_inputs(cmd.commandInputs, M.upgrade(current(rec)))
            for ev, h in ((cmd.execute, EditExecute(cf, kind)), (cmd.inputChanged, M.Changed()),
                          (cmd.validateInputs, M.Validate())):
                ev.add(h)
                nm.handlers.append(h)
        except Exception:
            nm.ui.messageBox('Edit failed:\n' + traceback.format_exc())


class EditDestroy(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            args.command.parentCommandDefinition.name = EDIT_NAME
        except Exception:
            pass


class Compute(adsk.fusion.CustomFeatureEventHandler):
    def notify(self, args):
        pass                                    # nothing to compute: the item only holds the settings


def register(mod_):
    global nm, definition
    nm = mod_
    defs = nm.ui.commandDefinitions
    old = defs.itemById(EDIT_ID)
    if old:
        old.deleteMe()
    e = defs.addButtonDefinition(EDIT_ID, EDIT_NAME, '', os.path.join(HERE, 'resources', 'edit'))
    h = EditCreated()
    e.commandCreated.add(h)
    nm.handlers.append(h)
    definition = adsk.fusion.CustomFeatureDefinition.create(FEAT_ID, 'NM Drawer / Cabinet',
                                                            os.path.join(HERE, 'resources', 'create'))
    definition.editCommandId = EDIT_ID
    h = Compute()
    definition.customFeatureCompute.add(h)
    nm.handlers.append(h)


def unregister(mod_):
    d = mod_.ui.commandDefinitions.itemById(EDIT_ID)
    if d:
        d.deleteMe()
