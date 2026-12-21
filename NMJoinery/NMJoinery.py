# NM Joinery - Fusion add-in (clean-room).
# One command, "NM Joint": select 2 or more boards; every pair that overlaps (box corner) or touches
# (end against face) gets a joint. Each joint is a Custom Feature in the timeline:
#   - double-click it to edit in the dialog
#   - its numbers live in Change Parameters (per joint) and follow the global nmj_bit / nmj_gap
#   - it recomputes by itself when a board changes size
import adsk.core, adsk.fusion, traceback, os, sys, json, glob, itertools, importlib, re

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import joint_core as jc
importlib.reload(jc)

FEAT_ID = 'NMWoodworks.JointT2'
CREATE_ID = 'nmjCreateJoint'
EDIT_ID = 'nmjEditJoint'
PANEL_ID = 'SolidModifyPanel'
TOOL_ORDER = ('cutA', 'joinB', 'cutB')
GLOBALS = (('nmj_bit', '6.35 mm', 'NM Joinery: default bit diameter (all joints that use nmj_bit)'),
           ('nmj_gap', '0.3 mm', 'NM Joinery: default clearance per side (all joints that use nmj_gap)'))
# id, label (Change Parameters), units, default expression
PARAMS = [
    ('gap', 'Clearance per side', 'mm', 'nmj_gap'),
    ('bit_d', 'Bit diameter', 'mm', 'nmj_bit'),
    ('relief', 'Corner relief 0 none / 1 dogbone / 2 rounded / 3 T-bone sideways / 4 T-bone deep', '', '1'),
    ('count', 'Fingers or tabs (0 = auto)', '', '0'),
    ('finger_w', 'Target finger width (0 = auto)', 'mm', '0 mm'),
    ('ratio', 'Auto finger width = this x board thickness', '', '2'),
    ('flip', 'Flip 0 / 1', '', '0'),
    ('depth', 'Depth (0 = through)', 'mm', '0 mm'),
    ('depth_frac', 'Blind depth as part of the board (0.75 = 3/4; 0 = use Depth)', '', '0'),
    ('tenon_t', 'Tenon thickness (0 = full board; M&T 0 = auto)', 'mm', '0 mm'),
    ('tab_len', 'Tab / tenon width (0 = auto)', 'mm', '0 mm'),
    ('end_off', 'End offset / shoulder (M&T 0 = auto)', 'mm', '0 mm'),
    ('style', 'Joint type 0 fingers-tabs / 1 mortise & tenon', '', '0'),
    ('end_gap', 'M&T glue room at tenon end (blind)', 'mm', '1 mm'),
    ('mt_space', 'M&T spacing 0 auto / 1 even / 2 fixed gap', '', '0'),
    ('mt_gap', 'M&T fixed gap between tenons', 'mm', '10 mm'),
]
DEFAULT_EXPR = {p[0]: p[3] for p in PARAMS}
RELIEF_NAMES = ['None (square)', 'Dogbones', 'Rounded (M&T and tabs)', 'T-bones sideways', 'T-bones deep']
STYLE_NAMES = ['Fingers / tabs (auto)', 'Mortise & tenon']
SPACE_NAMES = ['Auto (gap = half a tenon)', 'Even (gap = tenon)', 'Fixed gap']
SIZE_NAMES = ['x board thickness', 'Count per side', 'Fixed width']
# end-to-face depth: through, a part of the other board (follows its thickness), or a fixed depth (the Fixed field)
DEPTH_NAMES = ['Through (shows outside)', '3/4 deep (blind)', '2/3 deep (blind)', '1/2 deep (blind)', 'Fixed depth (mm)']
DEPTH_FRACS = [None, '3/4', '2/3', '1/2', None]
DEPTH_FIXED = len(DEPTH_NAMES) - 1
OPT_MAX = {'relief': len(RELIEF_NAMES) - 1, 'style': len(STYLE_NAMES) - 1, 'mt_space': len(SPACE_NAMES) - 1}
GAP_DEFAULT = jc.DEFAULTS['gap']        # cm (0.3 mm, = the nmj_gap default): fallback when nmj_gap can't be read
# dialog: short labels (Fusion cuts labels after ~8 characters), the explanation goes in the tooltip
LABELS = {
    'style': ('Joint', 'Fingers / tabs: picked from how the boards meet (overlapping corner = fingers, '
                       'end touching a face = tabs). Mortise & tenon: end-on-face joints only.'),
    'bit': ('Bit', 'The bit that cuts the joint: sets the dogbone / rounding size and the narrowest slot.'),
    'bit_custom': ('Bit dia', 'Custom bit diameter.'),
    'gap': ('Gap', 'Clearance per side of every finger, tab or tenon. Arrows step 0.05 mm. '
                   'Joint too tight after cutting: make it bigger; too loose: smaller.'),
    'gap_global': ('Global', 'Ticked: this joint uses the global nmj_gap (Modify > Change Parameters), shared by all '
                             'joints that are ticked. Change the Gap number to set this joint on its own.'),
    'relief': ('Corners', 'Inside corners a round bit leaves. Dogbones: the bit goes into the corner diagonally. '
                          'T-bones: the round only goes one way, so it hides better: sideways = along the joint into '
                          'the next finger, deep = further into the board. Rounded: rounded mortise ends and tenons '
                          '(finger joints then get dogbones).'),
    'count': ('Count', 'Number of fingers, tabs or tenons. 0 = auto.'),
    'finger_w': ('Width', 'Target finger / tab width; the edge is divided evenly, so they come out close to it.'),
    'ratio': ('x board', 'Finger / tab width = this x the board thickness (2 = twice the board). Wider fingers: '
                        '2.5 or 3. A short edge still gets at least 3 fingers (corner) or 1 tab, so they come out '
                        'narrower there (the info line says so).'),
    'size_by': ('Size by', 'How the fingers / tabs are sized. x board thickness: width = a multiple of the board '
                           '(2 = twice the board). Count per side: that many fingers or tabs on the edge. Fixed width: '
                           'close to that width. The matching board always follows (one joint cuts both boards); '
                           'a corner always gets an odd count, so an even count goes up by one.'),
    'pick': ('Tick', 'Tick a set of joints in one go: all, none, the corners, the tabs, or every joint of one board '
                     '(e.g. Bottom = the 4 bottom joints of a drawer). Then tick or untick single joints below.'),
    'flip': ('Flip', 'Swap which board gets the end fingers (corner), or put tabs at the ends (end-on-face).'),
    'depth_frac': ('Depth', 'How far tabs / tenons go into the other board. Through: all the way, they show on '
                            'the outside. 3/4, 2/3, 1/2 of the board: blind, the outside face stays clean (the slots '
                            'are pockets cut from the inside face; they follow the board if its thickness changes). '
                            'Fixed depth: the number below.'),
    'depth': ('Fixed', 'Blind depth in mm (Depth = Fixed depth). 0 = through (its full thickness).'),
    'tenon_t': ('Thick', 'Tenon thickness. 0 = auto: tabs use the full board, M&T uses 1/3 of the board '
                         '(at least the bit).'),
    'tab_len': ('Length', 'Length of each tab / tenon along the joint. 0 = auto.'),
    'end_off': ('Ends', 'Distance kept free at both ends of the joint (M&T shoulders). 0 = auto '
                        '(M&T: the tenon thickness, at least 6 mm).'),
    'mt_space': ('Spacing', 'Gaps between tenons. Auto = half a tenon, Even = as wide as a tenon, '
                            'Fixed = the Gap value (the group is centred).'),
    'mt_gap': ('Between', 'Fixed space between tenons.'),
    'end_gap': ('Glue', 'Blind M&T: the mortise is this much deeper than the tenon.'),
    'reset': ('Reset', 'Put every setting back to how it was when this dialog opened.'),
    'match': ('All ticked', 'Give every ticked joint all the settings of the joint the dialog shows (the first ticked '
                            'one). A field you change already goes to every ticked joint by itself.'),
    'thru': ('Through', 'Optional. Click in this box, then click the boards whose slots go all the way through '
                        '(e.g. the outer legs). Every joint where one of these boards gets the slots is through; all '
                        'other joints use Depth below (e.g. 3/4 deep). The boards do not need to be picked in Boards '
                        'too. Change it later per joint: double-click the joint, Tick > Every joint of ...'),
    'cpick': ('Tick', 'Every joint the picked boards make is listed below; untick the ones you do not want. '
                      'All / None, Only the joints of one board, or No joints of one board (the rest stay). '
                      'A line with ! is a joint that cannot be made (it says why), e.g. slots that would cut a board '
                      'apart.'),
    'whole': ('Pick all', 'Ticked: click one board and every board of the box is picked too (all visible boards '
                           'in that component that touch it, directly or through other boards). '
                           'An open drawer (bottom + 4 sides) gets its 8 joints in one go.'),
}

whole_box_on = [False]   # the Whole box tick is remembered while Fusion runs

# edit dialog: fields that can be automatic show the real size; they stay automatic until you change them
AUTO_KEYS = ('count', 'finger_w', 'depth', 'tenon_t', 'tab_len', 'end_off')
# whole box: settings one joint can have on its own (the rest - type, bit, gap, corners - are shared by the box)
JOINT_KEYS = ('count', 'finger_w', 'ratio', 'flip', 'depth', 'depth_frac', 'tenon_t', 'tab_len', 'end_off', 'mt_space', 'mt_gap',
              'end_gap')
SHARED_KEYS = ('style', 'bit_d', 'gap', 'relief')        # always for the whole box
BUTT_KEYS = ('depth_frac', 'depth', 'tenon_t', 'tab_len', 'end_off', 'mt_space', 'mt_gap', 'end_gap')   # end-to-face joints only
# whole box edit: the inputs that change the ticked joints (a change goes to every ticked joint)
JOINT_INPUTS = ('size_by', 'count', 'finger_w', 'ratio', 'flip') + BUTT_KEYS
DIFF_NAMES = {'depth_frac': 'depth', 'finger_w': 'width', 'ratio': 'x board', 'tenon_t': 'thickness', 'tab_len': 'length', 'end_off': 'ends',
              'mt_space': 'spacing', 'mt_gap': 'gap between', 'end_gap': 'glue room'}
BOX_ONLY = ('eff', 'orig_eff', 'shared', 'jmodes', 'ticked', 'pairs', 'pair_names', 'picks', 'first_info', 'odd_note',
            'last_count')
BOX_STATE = ('mode', 'auto', 'shown', 'orig', 'orig_auto', 'busy') + BOX_ONLY


def tip(inp):
    inp.tooltip = LABELS[inp.id][1]
    return inp

app = adsk.core.Application.get()
ui = app.userInterface
handlers = []
definition = None
edit_state = {}
HEAL_ID = 'NMJ_heal'
heal = {'pending': False, 'busy': False}


def design():
    return adsk.fusion.Design.cast(app.activeProduct)


def log(msg):
    """Text Commands panel + nmj_log.txt next to the add-in (never a blocking dialog)."""
    try:
        app.log('NMJoinery: ' + msg)
    except Exception:
        pass
    try:
        import datetime
        with open(os.path.join(HERE, 'nmj_log.txt'), 'a', encoding='utf-8') as f:
            f.write('%s  %s\n' % (datetime.datetime.now().isoformat(timespec='seconds'), msg))
    except Exception:
        pass


# ----------------------------------------------------------------------------------------------- bits
def library_bits():
    """Flat end mills from the 'NM Shop Library' tool library, grouped by diameter (cm)."""
    roots = [os.path.expanduser('~/Library/Application Support/Autodesk/Autodesk Fusion 360'),
             os.path.join(os.environ.get('APPDATA', ''), 'Autodesk', 'Autodesk Fusion 360')]
    files = []
    for r in roots:
        files += glob.glob(os.path.join(r, '*', 'W.login', 'M2', '*', 'CAMTools', 'NM Shop Library*.json'))
    by_d = {}
    for f in sorted(files, key=os.path.getmtime, reverse=True)[:1]:
        try:
            data = json.load(open(f, encoding='utf-8'))['data']
        except Exception:
            continue
        for t in data:
            if t.get('type') != 'flat end mill':
                continue
            dc = t['geometry']['DC']
            d_cm = dc * 2.54 if t.get('unit', 'inches') == 'inches' else dc / 10.0
            if d_cm > 2.6:          # skip spoilboard surfacers
                continue
            key = round(d_cm, 4)
            by_d.setdefault(key, []).append(t['post-process']['number'])
    return sorted((d, sorted(n)) for d, n in by_d.items())


def library_tools():
    """Flat end mills from the 'NM Shop Library' tool library, one row each: (diameter cm, number, description),
    smallest first. [] when there is no such library (another user's computer)."""
    roots = [os.path.expanduser('~/Library/Application Support/Autodesk/Autodesk Fusion 360'),
             os.path.join(os.environ.get('APPDATA', ''), 'Autodesk', 'Autodesk Fusion 360')]
    files = []
    for r in roots:
        files += glob.glob(os.path.join(r, '*', 'W.login', 'M2', '*', 'CAMTools', 'NM Shop Library*.json'))
    out = []
    for f in sorted(files, key=os.path.getmtime, reverse=True)[:1]:
        try:
            data = json.load(open(f, encoding='utf-8'))['data']
        except Exception:
            continue
        for t in data:
            try:
                if t.get('type') != 'flat end mill':
                    continue
                dc = t['geometry']['DC']
                d_cm = dc * 2.54 if t.get('unit', 'inches') == 'inches' else dc / 10.0
                if d_cm > 2.6:          # skip spoilboard surfacers
                    continue
                out.append((round(d_cm, 4), int(t['post-process']['number']), (t.get('description') or '').strip()))
            except Exception:
                continue
    return sorted(out)


def frac(d_cm):
    inch = d_cm / 2.54
    for den in (2, 4, 8, 16, 32):
        if abs(inch * den - round(inch * den)) < 1e-3:
            n = int(round(inch * den))
            from math import gcd
            g = gcd(n, den)
            return '%d/%d"' % (n // g, den // g) if den // g > 1 else '%d"' % (n // g)
    return '%.3f"' % inch


# ----------------------------------------------------------------------------------------------- joints
def ensure_globals(des):
    up = des.userParameters
    for name, val, comment in GLOBALS:
        if not up.itemByName(name):
            up.add(name, adsk.core.ValueInput.createByString(val), 'mm', comment)


def spec_from_exprs(exprs):
    um = design().unitsManager
    return {pid: um.evaluateExpression(exprs[pid], units) for pid, _, units, _ in PARAMS}


def fparam(cf, pid):
    # itemById raises (not None) for an id the feature does not have, e.g. a joint from an older version
    try:
        return cf.parameters.itemById(pid)
    except Exception:
        return None


def spec_from_feature(cf):
    # joints made by an older version lack the newer parameters: use the defaults for those
    out = {}
    for pid, _, units, dflt in PARAMS:
        p = fparam(cf, pid)
        out[pid] = p.value if p else design().unitsManager.evaluateExpression(dflt, units)
    return out


def exprs_from_feature(cf):
    out = {}
    for pid in DEFAULT_EXPR:
        p = fparam(cf, pid)
        out[pid] = p.expression if p else DEFAULT_EXPR[pid]
    return out


def joint_kind(info):
    if info['mode'] == 'corner':
        return 'Fingers'
    return 'M&T' if info.get('style') == jc.STYLE_MT else 'Tabs'


def context_for(a, b):
    """Component to build in + the bodies in that component's space."""
    ca, cb = a.assemblyContext, b.assemblyContext
    if (ca is None and cb is None):
        return a.parentComponent, a, b, None
    if ca and cb and ca.fullPathName == cb.fullPathName:
        return ca.component, a.nativeObject, b.nativeObject, ca
    return design().rootComponent, a, b, None


def dep_body(cf, key):
    """Dependency board, back in the feature's own component space."""
    e = adsk.fusion.BRepBody.cast(cf.dependencies.itemById(key).entity)
    return e.nativeObject if e.assemblyContext else e


def board(cf, ab):
    """Board A/B as it is just before this joint: dependency if there is one, else the stored entity token."""
    d = cf.dependencies.itemById('board' + ab)
    if d:
        return dep_body(cf, 'board' + ab)
    nv = cf.customNamedValues
    if not nv.isExistingValue('tok' + ab):
        return None
    ents = design().findEntityByToken(nv.value('tok' + ab))
    return adsk.fusion.BRepBody.cast(ents[0]) if ents else None


MAX_WATCH = 16          # hidden watch parameters per joint


def _profile_sketches(f):
    """The sketches a feature was made from. Fusion can refuse to say (an extrude made from a body face raises
    'InternalValidationError' on .profile): then none - the joint is still made, it just doesn't watch that sketch."""
    try:
        prof = getattr(f, 'profile', None)
        if prof is None:
            return []
        items = [prof.item(i) for i in range(prof.count)] if isinstance(prof, adsk.core.ObjectCollection) else [prof]
    except Exception:
        return []
    out = []
    for p in items:
        try:
            sk = getattr(adsk.fusion.Profile.cast(p), 'parentSketch', None) if adsk.fusion.Profile.cast(p) else None
        except Exception:
            sk = None
        if sk and sk not in out:
            out.append(sk)
    return out


def moved_from(des, native, same, before, comps):
    """The board was moved to another component (Fusion: CutPasteBody). The features that made it then list no
    bodies, and the original body can only be reached by rolling the timeline back, so take every feature before
    the move whose bodies have all gone (moved away): they made this board or one moved with it."""
    tl = des.timeline
    last = -1
    for i in range(tl.count):
        e = tl.item(i).entity
        if e and e.objectType.endswith('CutPasteBody') and before(e):
            try:
                bs = e.bodies
                if any(same(bs.item(j)) for j in range(bs.count)):
                    last = i
            except Exception:
                pass
    if last < 0:
        return []
    out = []
    for comp in comps:
        for i in range(comp.features.count):
            f = comp.features.item(i)
            try:
                if f.timelineObject.index >= last or not _profile_sketches(f) or f.bodies.count:
                    continue
            except Exception:
                continue
            out.append(f)
    return out


def upstream(body):
    """What a board is made from, for change tracking: (sketches, model parameters).
    Fusion only fires the compute event for changed sketches and for our own parameters, so
    the boards' sketches become dependencies and every parameter of the features that made or
    modified the board (and of their sketch planes) gets a hidden 'watch' parameter that refers to it.
    The board itself can't be a dependency: this joint cuts it, which Fusion sees as a loop.
    The features can live in another component than the board (e.g. drawn in the root, then the
    bodies moved into a component), so every component is searched."""
    native = body.nativeObject if body.assemblyContext else body
    des = design()
    marker = des.timeline.markerPosition
    tok = native.entityToken

    def before(x):
        try:
            return x.timelineObject.index < marker
        except Exception:
            return False

    def same(b):
        try:
            return b == native or b.entityToken == tok
        except Exception:
            return False
    comps = [native.parentComponent] + [c for c in des.allComponents if c != native.parentComponent]
    feats = []
    for comp in comps:
        for i in range(comp.features.count):
            f = comp.features.item(i)
            if not before(f):
                continue
            ot = f.objectType
            if ot.endswith(('CustomFeature', 'CombineFeature', 'BaseFeature')):
                continue
            try:
                bodies = f.bodies
            except Exception:
                continue
            if any(same(bodies.item(j)) for j in range(bodies.count)):
                feats.append(f)
    moved = [f for f in feats if f.objectType.endswith('CutPasteBody')]
    if moved:                                     # the board was moved here from another component
        feats = [f for f in feats if f not in moved] + moved_from(des, native, same, before, comps)
    sketches, owners = [], list(feats)
    for f in feats:
        for sk in _profile_sketches(f):
            if sk not in sketches:
                sketches.append(sk)
            try:        # a sketch on a body face raises here ('roll timeline back'): no plane to watch then
                pl = adsk.fusion.ConstructionPlane.cast(sk.referencePlane)
            except Exception:
                pl = None
            if pl and pl not in owners and before(pl):
                owners.append(pl)
    params = []
    for comp in comps:
        for i in range(comp.modelParameters.count):
            p = comp.modelParameters.item(i)
            try:
                if p.createdBy in owners and p not in params:
                    params.append(p)
            except Exception:
                pass
    return sketches, params


def make_joint(comp, a, b, exprs, fixed=False, occ=None):
    """One joint between two boards (native bodies of comp)."""
    cf, infos = make_group(comp, [a, b], [(0, 1)], exprs, fixed)
    return cf, infos[0]


MAX_WATCH_GROUP = 64    # a whole box watches more parameters (5 boards)


def same_body(x, y):
    try:
        return x == y or x.entityToken == y.entityToken
    except Exception:
        return False


def group_tools(boards, pidx, spec, fixed, pre=None):
    """Tool bodies for several joints at once, merged per board.
    Returns (infos, roles, ops): roles = [(ia, ib)] as built (A gets cut, B gets the tabs),
    ops = [(board index, 'join'|'cut', tool body)], per board the join first, then one cut with every slot
    and dogbone (a later cut also clears tab material that would sit in a slot).
    Why one feature: when a board gets a 3rd separate join (a drawer bottom with tabs on 4 sides), Fusion loses
    that combine's target body after a dimension change ('target body is lost'), even if nothing in the joint
    changed. With everything in one feature each board gets at most one join and one cut."""
    infos, roles, cut, join = [], [], {}, {}
    for j, (ia, ib) in enumerate(pidx):
        sp = spec[j] if isinstance(spec, list) else spec
        info, tools = (pre or {}).get((ia, ib)) or jc.build_tools(boards[ia], boards[ib], sp, fixed)
        if not same_body(info['A'], boards[ia]):
            ia, ib = ib, ia
        infos.append(info)
        roles.append((ia, ib))
        for i, key, store in ((ia, 'cutA', cut), (ib, 'cutB', cut), (ib, 'joinB', join)):
            if tools[key]:
                store.setdefault(i, []).append(tools[key])
    ops = []
    for i in range(len(boards)):
        if i in join:
            ops.append((i, 'join', jc.union(join[i])))
        if i in cut:
            ops.append((i, 'cut', jc.union(cut[i])))
    return infos, roles, ops


def ops_key(ops):
    return json.dumps([[i, op] for i, op, _ in ops])


def group_name(comp, boards, infos):
    if len(infos) == 1:
        return 'NM %s %s-%s' % (joint_kind(infos[0]), infos[0]['A'].name, infos[0]['B'].name)
    return 'NM Box %s (%d joints%s)' % (comp.name, len(infos), depth_summary(infos, short=True))


def depth_summary(infos, short=False):
    """', 14 through, 10 blind 9' (timeline name) / counts per kind for the create dialog totals."""
    th, bl, fg = 0, {}, 0
    for i in infos:
        if i['mode'] == 'corner':
            fg += 1
        elif i['depth_mm'] >= i['thick_mm'][0] - 0.01:
            th += 1
        else:
            d = mm(i['depth_mm'])
            bl[d] = bl.get(d, 0) + 1
    parts = (['%d through' % th] if th else []) + ['%d blind %s' % (n, d) + ('' if short else ' mm')
                                                   for d, n in sorted(bl.items())] + (['%d fingers' % fg] if fg else [])
    if short:
        return (': ' + ', '.join(parts)) if parts and (bl or (th and fg)) else ''
    return ', '.join(parts)


def joint_specs(exprs, over, n):
    return [spec_from_exprs(dict(exprs, **over.get(j, {}))) for j in range(n)]


UNITS = {p[0]: p[2] for p in PARAMS}


def same_expr(a, b, k):
    try:
        um = design().unitsManager
        return abs(um.evaluateExpression(a, UNITS[k]) - um.evaluateExpression(b, UNITS[k])) < 1e-7
    except Exception:
        return str(a).replace(' ', '') == str(b).replace(' ', '')


def clean_over(over, exprs):
    """Own values of each joint, only where they differ from the box setting."""
    out = {}
    for j, d in (over or {}).items():
        keep = {k: e for k, e in d.items() if not same_expr(e, exprs[k], k)}
        if keep:
            out[int(j)] = keep
    return out


def split_box(shared, eff):
    """Whole box edit, OK: per joint setting the value most joints have becomes the box value (a tie keeps the
    current one); joints with another value keep it as their own. Returns (box exprs, {joint: {key: expr}})."""
    out = dict(shared)
    for k in JOINT_KEYS:
        groups = []                                     # [expr, how many]
        for e in eff:
            g = next((g for g in groups if same_expr(g[0], e[k], k)), None)
            if g:
                g[1] += 1
            else:
                groups.append([e[k], 1])
        if groups:
            top = max(g[1] for g in groups)
            if not any(g[1] == top and same_expr(g[0], shared[k], k) for g in groups):
                out[k] = next(g[0] for g in groups if g[1] == top)
    return out, clean_over({j: dict(e) for j, e in enumerate(eff)}, out)


def size_spec(exprs):
    um = design().unitsManager
    out = {}
    for k in ('count', 'finger_w'):
        try:
            out[k] = um.evaluateExpression(exprs[k], UNITS[k])
        except Exception:
            out[k] = 0
    return out


def size_mode(spec):
    """0 = x board thickness, 1 = count, 2 = fixed width (what layout() uses first)."""
    return 1 if spec.get('count', 0) >= 1 else 2 if spec.get('finger_w', 0) > 0 else 0


def make_group(comp, boards, pidx, exprs, fixed=False, pre=None, over=None, made=None, start=None):
    """One NM Joint custom feature for one or more joints between these boards (native bodies of comp):
    a base feature with one tool body per board operation + one combine per operation.
    over = {joint index: {key: expression}}: joints of a box with their own count / sizes.
    made = the settings it was first made with (kept through edits; a drawer / cabinet rebuild compares
    against them to find what you changed per joint).
    start = {joint index: {key: expression}}: per joint settings the drawer / cabinet build itself gave (blind tabs
    into a face), so a rebuild does not take them for your own changes."""
    over = clean_over(over, exprs)
    infos, roles, ops = group_tools(boards, pidx, joint_specs(exprs, over, len(pidx)), fixed, pre)
    feats = comp.features
    cfi = feats.customFeatures.createInput(definition)
    for pid, label, units, _ in PARAMS:
        cfi.addCustomParameter(pid, label, adsk.core.ValueInput.createByString(exprs[pid]), units, True)
    plabel = {p[0]: (p[1], p[2]) for p in PARAMS}
    for j in sorted(over):
        for k in JOINT_KEYS:
            if k in over[j]:
                cfi.addCustomParameter('j%d_%s' % (j, k), '%s-%s: %s' % (boards[roles[j][0]].name, boards[roles[j][1]].name,
                                       plabel[k][0]), adsk.core.ValueInput.createByString(over[j][k]), plabel[k][1], True)
    nw, ns = 0, 0
    cap = MAX_WATCH if len(boards) <= 2 else MAX_WATCH_GROUP
    seen_sk, seen_p = set(), set()
    for bi, body in enumerate(boards):
        sketches, params = upstream(body)
        ctx = body.assemblyContext
        sketches = [sk for sk in sketches if sk.entityToken not in seen_sk]
        seen_sk.update(sk.entityToken for sk in sketches)
        params = [p for p in params if p.name not in seen_p]
        seen_p.update(p.name for p in params)
        for sk in sketches:
            try:
                if cfi.addDependency('sk%d_%d' % (bi, ns), sk.createForAssemblyContext(ctx) if ctx else sk):
                    ns += 1
            except Exception as e:
                log('sketch dependency %s skipped: %s' % (sk.name, e))
        for p in params:
            if nw >= cap:
                log('more than %d parameters to watch, %s not watched' % (cap, p.name))
                break
            try:
                cfi.addCustomParameter('w%d' % nw, 'watch %s' % p.name,
                                       adsk.core.ValueInput.createByString(p.name), p.unit, False)
                nw += 1
            except Exception as e:
                log('watch %s skipped: %s' % (p.name, e))
    bf = feats.baseFeatures.add()
    bf.startEdit()
    for _, _, tool in ops:
        comp.bRepBodies.add(tool, bf)
    bf.finishEdit()
    bf.name = 'NMJ tools'
    tbs = [bf.bodies.item(i) for i in range(bf.bodies.count)]
    last = bf
    for (i, op, _), tb in zip(ops, tbs):
        tb.name = 'NMJ %s %s' % (op, boards[i].name)
        coll = adsk.core.ObjectCollection.create()
        coll.add(tb)
        ci = feats.combineFeatures.createInput(boards[i], coll)
        ci.operation = (adsk.fusion.FeatureOperations.JoinFeatureOperation if op == 'join'
                        else adsk.fusion.FeatureOperations.CutFeatureOperation)
        ci.isKeepToolBodies = False
        last = feats.combineFeatures.add(ci)
    cfi.setStartAndEndFeatures(bf, last)
    cf = feats.customFeatures.add(cfi)
    nv = cf.customNamedValues
    nv.addOrSetValue('boards', json.dumps([b.entityToken for b in boards]))
    nv.addOrSetValue('pairs', json.dumps(roles))
    nv.addOrSetValue('ops', ops_key(ops))
    nv.addOrSetValue('over', json.dumps({str(j): sorted(d) for j, d in over.items()}))
    nv.addOrSetValue('made', json.dumps(made if made is not None else exprs))
    if start:
        nv.addOrSetValue('start', json.dumps({str(j): d for j, d in start.items()}))
    nv.addOrSetValue('mode', infos[0]['mode'] if len(infos) == 1 else 'box')
    nv.addOrSetValue('modes', json.dumps([i['mode'] for i in infos]))   # per joint corner / butt: NM Check's assembly order (21 Dec 2026)
    nv.addOrSetValue('tokA', boards[roles[0][0]].entityToken)       # first joint, for board()
    nv.addOrSetValue('tokB', boards[roles[0][1]].entityToken)
    log('joint %s: %d joints, %d sketch dependencies, %d watched parameters' % (cf.name, len(infos), ns, nw))
    try:
        cf.name = group_name(comp, boards, infos)
    except Exception:
        pass
    return cf, infos


def is_group(cf):
    return cf.customNamedValues.isExistingValue('ops')


def over_keys(cf):
    nv = cf.customNamedValues
    return {int(j): ks for j, ks in json.loads(nv.value('over')).items()} if nv.isExistingValue('over') else {}


def group_start(cf):
    """{joint index: {key: expression}}: what the drawer / cabinet build gave these joints to start with."""
    nv = cf.customNamedValues
    return {int(j): d for j, d in json.loads(nv.value('start')).items()} if nv.isExistingValue('start') else {}


def group_over(cf):
    """{joint index: {key: expression}} of the joints with their own settings."""
    out = {}
    for j, ks in over_keys(cf).items():
        d = {k: fparam(cf, 'j%d_%s' % (j, k)).expression for k in ks if fparam(cf, 'j%d_%s' % (j, k))}
        if d:
            out[j] = d
    return out


def group_specs(cf, n):
    shared = spec_from_feature(cf)
    out = []
    for j in range(n):
        s = dict(shared)
        for k in over_keys(cf).get(j, []):
            p = fparam(cf, 'j%d_%s' % (j, k))
            if p:
                s[k] = p.value
        out.append(s)
    return out


def group_boards(cf):
    out = []
    for t in json.loads(cf.customNamedValues.value('boards')):
        ents = design().findEntityByToken(t)
        out.append(adsk.fusion.BRepBody.cast(ents[0]) if ents else None)
    return out


def touching(a, b, tol=0.01):
    p, q = a.boundingBox, b.boundingBox
    return all(getattr(p.minPoint, c) <= getattr(q.maxPoint, c) + tol and
               getattr(q.minPoint, c) <= getattr(p.maxPoint, c) + tol for c in 'xyz')


def depth_words(info):
    """Tab joints: 'THROUGH (12 mm)' or 'blind 9 mm (3/4 of 12 mm)' - the depth said so you can't miss it."""
    d, t = info['depth_mm'], info['thick_mm'][0]
    if d >= t - 0.01:
        return 'THROUGH (%s mm)' % mm(t)
    part = next((n for n, f in (('3/4', 0.75), ('2/3', 2 / 3), ('1/2', 0.5)) if abs(d - f * t) < 0.01), None)
    return 'blind %s mm (%s)' % (mm(d), ('%s of %s mm' % (part, mm(t))) if part else 'of %s mm' % mm(t))


def describe(info):
    a, b = info['A'].name, info['B'].name
    if info['mode'] == 'corner':
        s = '%s / %s: %d fingers of %.1f mm (corner)' % (a, b, info['segments'], info['width_mm'])
    elif info.get('style') == jc.STYLE_MT:
        s = '%s <- %s: %d tenon%s %.1f x %.1f mm, %s, shoulders %.1f mm' % (
            a, b, info['tabs_or_fingers'], 's' if info['tabs_or_fingers'] > 1 else '', info['width_mm'],
            info['tenon_t_mm'], depth_words(info), info['shoulder_mm'])
        if not info['through']:
            s += ', mortise +%.1f mm' % info['end_gap_mm']
    else:
        s = '%s <- %s: %d tabs of %.1f mm, %s' % (a, b, info['tabs_or_fingers'], info['width_mm'], depth_words(info))
    if info['notes']:
        s += '  ! ' + '; '.join(info['notes'])
    return s


def body_key(b):
    native = b.nativeObject if b.assemblyContext else b
    return (native.entityToken, b.assemblyContext.fullPathName if b.assemblyContext else '')


def whole_box(bodies):
    """The selected boards plus every visible solid board of the same component (same occurrence) that touches
    them, directly or through other boards: one click picks the whole box."""
    found = {body_key(b): b for b in bodies}
    cands = []
    for seed in bodies:
        occ = seed.assemblyContext
        native = seed.nativeObject if occ else seed
        for i in range(native.parentComponent.bRepBodies.count):
            nb = native.parentComponent.bRepBodies.item(i)
            p = nb.createForAssemblyContext(occ) if occ else nb
            k = body_key(p)
            if k not in found and nb.isSolid and p.isVisible and all(k != body_key(c) for c in cands):
                cands.append(p)
    todo = list(bodies)
    while todo:
        x = todo.pop()
        for c in list(cands):
            if touching(x, c):
                cands.remove(c)
                found[body_key(c)] = c
                todo.append(c)
    return list(found.values())


def create_all(bodies, exprs, by_pair=None, skip=None, status=None, through=None):
    """Every touching / overlapping pair gets a joint; all joints between boards of one component go into one
    feature (see group_tools for why). by_pair = {frozenset of two board names: {key: expression}}: per joint
    settings to start with (e.g. blind tabs into a drawer face); a rebuild's own changes (carry) win.
    skip = pair_keys left out (unticked). through = [(native body, occurrence path)] of the Through boards: a joint where one of them
    gets the slots (end-to-face, it is A) is through. status = {pair_key: ('ok', info) | ('err', text)}."""
    ensure_globals(design())
    lines, made = [], 0
    n_pairs, n_skipped, n_refused = 0, 0, 0
    groups = {}                                 # (component, occurrence path) -> (comp, boards, pairs, pair keys)
    for a, b in itertools.combinations(bodies, 2):
        if not touching(a, b):
            continue
        n_pairs += 1
        if skip and pair_key(a, b) in skip:      # unticked in the create dialog's list
            n_skipped += 1
            continue
        comp, na, nb, occ = context_for(a, b)
        key = (comp.entityToken, occ.fullPathName if occ else '')
        g = groups.setdefault(key, (comp, [], [], {}, key[1]))
        idx = []
        for nbody in (na, nb):
            i = next((k for k, x in enumerate(g[1]) if same_body(x, nbody)), None)
            if i is None:
                g[1].append(nbody)
                i = len(g[1]) - 1
            idx.append(i)
        g[2].append(tuple(idx))
        g[3][tuple(idx)] = pair_key(a, b)
    spec = spec_from_exprs(exprs)
    for comp, boards, pidx, pkeys, occ_path in groups.values():
        good, built = [], {}
        for ia, ib in pidx:                     # drop pairs whose boxes touch but the boards don't
            try:
                built[(ia, ib)] = jc.build_tools(boards[ia], boards[ib], spec, False)
                good.append((ia, ib))
            except jc.JointError as e:
                if 'neither overlap nor touch' not in str(e):
                    n_refused += 1
                    lines.append('%s / %s: %s' % (boards[ia].name, boards[ib].name, e))
                    if status is not None:
                        status[pkeys[(ia, ib)]] = ('err', str(e))
        if not good:
            continue
        used = sorted({i for p in good for i in p})
        boards2 = [boards[i] for i in used]
        pidx2 = [(used.index(ia), used.index(ib)) for ia, ib in good]
        pre = {(used.index(ia), used.index(ib)): built[(ia, ib)] for ia, ib in good}
        over, keys, base = {}, {}, {}
        for j, (ia, ib) in enumerate(pidx2):    # a drawer / cabinet rebuild: put back what you changed per joint
            key = (comp.name, frozenset((boards2[ia].name, boards2[ib].name)))
            start = (by_pair or {}).get(key[1])
            if through:                         # Through board gets the slots -> through
                inf0 = built[good[j]][0]
                if inf0['mode'] == 'butt' and any(p_ == occ_path and same_body(inf0['A'], t_) for t_, p_ in through):
                    start = dict(start or {}, **THROUGH)
            if start:
                over[j], base[j] = dict(start), dict(start)
                pre.pop((ia, ib), None)
            if key in carry:
                um, mine = design().unitsManager, {}
                for k, v in carry[key].items():  # a setting that names a parameter that is gone: not put back
                    try:
                        um.evaluateExpression(v, 'mm')
                        mine[k] = v
                    except Exception:
                        carry_failed.append('%s: %s (%s = %s no longer exists)' % (key[0], ' / '.join(sorted(key[1])), k, v))
                if mine:
                    over[j], keys[j] = dict(start or {}, **mine), key
                    pre.pop((ia, ib), None)
        try:
            try:
                cf, infos = make_group(comp, boards2, pidx2, exprs, pre=pre, over=over, start=base)
            except jc.JointError as e:
                if not keys:
                    raise
                carry_failed.extend('%s: %s (%s)' % (k[0], ' / '.join(sorted(k[1])), e) for k in keys.values())
                cf, infos = make_group(comp, boards2, pidx2, exprs, over=base, start=base)
                keys = {}
            carry_used.update(keys.values())
            lines += [describe(info) for info in infos]
            if status is not None:
                for j, info in enumerate(infos):
                    status[pkeys[good[j]]] = ('ok', info)
            made += len(infos)
        except jc.JointError as e:
            lines.append(str(e))
            if status is not None:              # the whole group failed: every one of its joints says why
                for pr in good:
                    status[pkeys[pr]] = ('err', str(e))
    if not made:
        if n_refused:
            lines.insert(0, 'No joints made: none of them can be cut (the reasons are below).')
        elif n_pairs and n_skipped == n_pairs:
            lines.insert(0, 'No joints: every joint is unticked in the list.')
        else:
            lines.insert(0, 'No joints: the selected boards do not overlap or touch.')
    return made, lines


# drawer / cabinet rebuild (nm_edit): per joint settings you changed in the whole box edit, put back by create_all
carry = {}           # (component name, frozenset of the two board names) -> {key: expression}
carry_used = set()
carry_failed = []


def joint_memo(comp, out):
    """What you changed per joint (whole box edit) in the NM joints of this component, against the settings they
    were made with, keyed by component and board names (the rebuild makes new boards with the same names)."""
    feats = comp.features.customFeatures
    for i in range(feats.count):
        cf = feats.item(i)
        nv = cf.customNamedValues
        if not (is_group(cf) and nv.isExistingValue('pairs')):
            continue
        boards = group_boards(cf)
        shared = exprs_from_feature(cf)
        made = json.loads(nv.value('made')) if nv.isExistingValue('made') else shared
        over, start = group_over(cf), group_start(cf)
        for j, (ia, ib) in enumerate(json.loads(nv.value('pairs'))):
            if not (boards[ia] and boards[ib]):
                continue
            e = dict(shared, **over.get(j, {}))
            m = dict(made, **start.get(j, {}))     # the build's own start settings are not your changes
            d = {k: e[k] for k in JOINT_KEYS if not same_expr(e[k], m.get(k, DEFAULT_EXPR[k]), k)}
            if d:
                out[(comp.name, frozenset((boards[ia].name, boards[ib].name)))] = d


# ----------------------------------------------------------------------------------------------- dialog
def add_inputs(inputs, exprs, with_selection):
    L_ = lambda k: LABELS[k][0]
    if with_selection:
        sel = inputs.addSelectionInput('bodies', 'Boards', 'Select 2 or more boards (or 1 with Whole box ticked). Every overlapping or touching pair gets a joint.')
        sel.addSelectionFilter('SolidBodies')
        sel.setSelectionLimits(1 if whole_box_on[0] else 2, 0)
        tip(inputs.addBoolValueInput('whole', L_('whole'), True, '', whole_box_on[0]))
        th = tip(inputs.addSelectionInput('thru', L_('thru'), THRU_PROMPT))
        th.addSelectionFilter('SolidBodies')
        th.setSelectionLimits(0, 0)
        add_depth_inputs(inputs, exprs)          # Through and Depth are one decision: side by side
    L = lambda k: LABELS[k][0]
    st = tip(inputs.addDropDownCommandInput('style', L('style'), adsk.core.DropDownStyles.TextListDropDownStyle))
    mt = opt(exprs, 'style') == 1
    for i, n in enumerate(STYLE_NAMES):
        st.listItems.add(n, i == int(mt))
    bits = library_bits()
    dd = inputs.addDropDownCommandInput('bit', L('bit'), adsk.core.DropDownStyles.TextListDropDownStyle)
    dd.tooltip = LABELS['bit'][1]
    des = design()
    gb = des.userParameters.itemByName('nmj_bit')
    dd.listItems.add('Global nmj_bit (%s)' % (gb.expression if gb else '6.35 mm'), True)
    for d, nums in bits:
        dd.listItems.add('%s  %.2f mm   T%s' % (frac(d), d * 10, ' T'.join(str(n) for n in nums)), False)
    dd.listItems.add('Custom', False)
    edit_state['bits'] = bits
    cust = tip(inputs.addValueInput('bit_custom', L('bit_custom'), 'mm', adsk.core.ValueInput.createByString('6.35 mm')))
    cust.isVisible = False
    e = exprs['bit_d']
    if e.strip() != 'nmj_bit':
        try:
            v = des.unitsManager.evaluateExpression(e, 'mm')
        except Exception:
            v = None
        idx = next((i for i, (d, _) in enumerate(bits) if v is not None and abs(d - v) < 1e-4), None)
        if idx is not None and e.replace(' ', '').endswith('mm'):
            dd.listItems.item(idx + 1).isSelected = True
        else:
            dd.listItems.item(dd.listItems.count - 1).isSelected = True
            cust.expression = e
            cust.isVisible = True
    ge = exprs['gap']
    glob = ge.replace(' ', '') == 'nmj_gap'
    try:
        gv = des.unitsManager.evaluateExpression(ge, 'mm')
    except Exception:
        gv = GAP_DEFAULT
    # spinner limits/step/start are in the given unit (mm); .value reads back in cm like every other input
    gs = tip(inputs.addFloatSpinnerCommandInput('gap', L('gap'), 'mm', 0, 2, 0.05, round(gv * 10, 4)))
    if not glob:
        try:
            gs.expression = ge
        except Exception:
            pass
    tip(inputs.addBoolValueInput('gap_global', L('gap_global'), True, '', glob))
    rl = tip(inputs.addDropDownCommandInput('relief', L('relief'), adsk.core.DropDownStyles.TextListDropDownStyle))
    for i, n in enumerate(RELIEF_NAMES):
        rl.listItems.add(n, opt(exprs, 'relief') == i)
    sb = tip(inputs.addDropDownCommandInput('size_by', L('size_by'), adsk.core.DropDownStyles.TextListDropDownStyle))
    mode = size_mode(size_spec(exprs))
    for i, n in enumerate(SIZE_NAMES):
        sb.listItems.add(n, i == mode)
    tip(inputs.addIntegerSpinnerCommandInput('count', L('count'), 0, 99, 1, ival(exprs['count'], 0, 99)))
    edit_state['last_count'] = ival(exprs['count'], 0, 99)
    tip(inputs.addValueInput('finger_w', L('finger_w'), 'mm', adsk.core.ValueInput.createByString(exprs['finger_w'])))
    tip(inputs.addFloatSpinnerCommandInput('ratio', L('ratio'), '', 1, 6, 0.5, ratio_of(exprs)))
    tip(inputs.addBoolValueInput('flip', L('flip'), True, '', ival(exprs['flip'], rnd=True) != 0))
    grp = inputs.addGroupCommandInput('butt', 'Tab / tenon size (0 = automatic)' if with_selection
                                      else 'End-to-face joints (tab & slot, mortise & tenon)')
    gi = grp.children
    if with_selection:
        grp.isExpanded = False                   # automatic sizes are right most of the time
    else:
        add_depth_inputs(gi, exprs)
    for k in ('tenon_t', 'tab_len', 'end_off'):
        tip(gi.addValueInput(k, L(k), 'mm', adsk.core.ValueInput.createByString(exprs[k])))
    sp = tip(gi.addDropDownCommandInput('mt_space', L('mt_space'), adsk.core.DropDownStyles.TextListDropDownStyle))
    for i, n in enumerate(SPACE_NAMES):
        sp.listItems.add(n, opt(exprs, 'mt_space') == i)
    tip(gi.addValueInput('mt_gap', L('mt_gap'), 'mm', adsk.core.ValueInput.createByString(exprs['mt_gap'])))
    tip(gi.addValueInput('end_gap', L('end_gap'), 'mm', adsk.core.ValueInput.createByString(exprs['end_gap'])))
    if with_selection:                           # the joint list: just above the totals, hidden until 2 joints
        cp = tip(inputs.addDropDownCommandInput('cpick', L_('cpick'), adsk.core.DropDownStyles.TextListDropDownStyle))
        cp.listItems.add('Pick a set...', True)
        cp.isVisible = False
        jt = inputs.addTableCommandInput('cjoints', 'Joints', 2, '1:14')
        jt.isFullWidth = True
        jt.tablePresentationStyle = adsk.core.TablePresentationStyles.transparentBackgroundTablePresentationStyle
        jt.isVisible = False
    tb = inputs.addTextBoxCommandInput('info', '', '', 6, True)
    tb.isFullWidth = True
    if not with_selection:
        rb = tip(inputs.addBoolValueInput('reset', L('reset'), False, '', False))
        rb.text = 'Back to how it was'
    show_for_style(inputs, mt)


def add_depth_inputs(ci, exprs):
    """Depth dropdown + the Fixed (mm) field. A part of the board that is not 3/4, 2/3 or 1/2 (typed in Change
    Parameters, or a parameter name) gets its own entry, so the dialog never rounds it to the nearest."""
    names, fracs = list(DEPTH_NAMES), list(DEPTH_FRACS)
    e = str(exprs.get('depth_frac', '0')).strip()
    di = depth_index(exprs)
    if custom_frac(e):
        names.append('Part of the board: %s' % e)
        fracs.append(e)
        di = len(names) - 1
    edit_state['depth_fracs'] = fracs
    dp = tip(ci.addDropDownCommandInput('depth_frac', LABELS['depth_frac'][0], adsk.core.DropDownStyles.TextListDropDownStyle))
    for i, n in enumerate(names):
        dp.listItems.add(n, i == di)
    tip(ci.addValueInput('depth', LABELS['depth'][0], 'mm', adsk.core.ValueInput.createByString(exprs['depth'])))


def custom_frac(e):
    """A part-of-the-board expression that is not one of the standard choices (0 < value < 1)."""
    um = design().unitsManager
    try:
        f = um.evaluateExpression(str(e), '')
    except Exception:
        return False
    if not 0 < f < 1:
        return False
    return all(abs(f - um.evaluateExpression(x, '')) > 1e-6 for x in DEPTH_FRACS[1:4])


def depth_index(exprs):
    """Which Depth choice these expressions are: a part of the board (nearest of 3/4, 2/3, 1/2), a fixed depth
    (Depth > 0), else through."""
    um = design().unitsManager
    try:
        f = um.evaluateExpression(str(exprs.get('depth_frac', '0')), '')
    except Exception:
        f = 0.0
    if 0 < f < 1:
        vals = [um.evaluateExpression(e, '') for e in DEPTH_FRACS[1:4]]
        return 1 + min(range(3), key=lambda i: abs(vals[i] - f))
    try:
        d = um.evaluateExpression(str(exprs.get('depth', '0 mm')), 'mm')
    except Exception:
        d = 0.0
    return DEPTH_FIXED if d > 0 else 0


def show_depth(inputs):
    """The Fixed (mm) field only shows for Depth = Fixed depth."""
    inputs.itemById('depth').isVisible = inputs.itemById('depth_frac').selectedItem.index == DEPTH_FIXED


def ratio_of(exprs):
    e = str(exprs.get('ratio', '2'))
    try:
        r = float(e)
    except ValueError:
        try:
            r = design().unitsManager.evaluateExpression(e, '')
        except Exception:
            r = 2.0
    return r if r > 0 else 2.0


def ival(e, lo=0, hi=None, rnd=False):
    """Whole number behind a parameter expression ('1', '2.0', or a user parameter / formula such as 'myRelief'):
    float() first (fast), else Fusion's units manager; unreadable -> lo. Kept within lo..hi (a list index).
    rnd: round (the geometry rounds style / spacing); else cut off like the geometry does for relief / count."""
    try:
        v = float(e)
    except (TypeError, ValueError):
        try:
            v = design().unitsManager.evaluateExpression(str(e), '')
        except Exception:
            v = lo
    try:
        n = int(round(v)) if rnd else int(v)
    except (TypeError, ValueError, OverflowError):
        n = lo
    n = max(lo, n)
    return n if hi is None else min(hi, n)


def opt(exprs, k):
    """The dropdown index of a choice parameter, safe for any expression."""
    return ival(exprs[k], 0, OPT_MAX[k], rnd=(k != 'relief'))


def apply_exprs(inputs, exprs):
    """Reset button: put every input back to these expressions."""
    um = design().unitsManager
    inputs.itemById('style').listItems.item(opt(exprs, 'style')).isSelected = True
    dd, cust = inputs.itemById('bit'), inputs.itemById('bit_custom')
    e = exprs['bit_d']
    cust.isVisible = False
    if e.strip() == 'nmj_bit':
        dd.listItems.item(0).isSelected = True
    else:
        try:
            v = um.evaluateExpression(e, 'mm')
        except Exception:
            v = None
        bits = edit_state.get('bits', [])
        idx = next((i for i, (d, _) in enumerate(bits) if v is not None and abs(d - v) < 1e-4), None)
        if idx is not None and e.replace(' ', '').endswith('mm'):
            dd.listItems.item(idx + 1).isSelected = True
        else:
            dd.listItems.item(dd.listItems.count - 1).isSelected = True
            cust.expression = e
            cust.isVisible = True
    glob = exprs['gap'].replace(' ', '') == 'nmj_gap'
    inputs.itemById('gap_global').value = glob
    inputs.itemById('gap').value = um.evaluateExpression(exprs['gap'], 'mm')
    inputs.itemById('relief').listItems.item(opt(exprs, 'relief')).isSelected = True
    inputs.itemById('mt_space').listItems.item(opt(exprs, 'mt_space')).isSelected = True
    inputs.itemById('flip').value = ival(exprs['flip'], rnd=True) != 0
    inputs.itemById('count').value = ival(exprs['count'], 0, 99)
    edit_state['last_count'] = ival(exprs['count'], 0, 99)
    inputs.itemById('ratio').value = ratio_of(exprs)
    inputs.itemById('size_by').listItems.item(size_mode(size_spec(exprs))).isSelected = True
    dd_, fr_ = inputs.itemById('depth_frac'), edit_state.get('depth_fracs') or DEPTH_FRACS
    e_ = str(exprs.get('depth_frac', '0')).strip()
    k_ = next((i for i, f in enumerate(fr_) if i > DEPTH_FIXED and f and same_expr(f, e_, 'depth_frac')), None)
    dd_.listItems.item(k_ if k_ is not None else depth_index(exprs)).isSelected = True
    for k in ('finger_w', 'depth', 'tenon_t', 'tab_len', 'end_off', 'mt_gap', 'end_gap'):
        inputs.itemById(k).expression = exprs[k]
    show_for_style(inputs, opt(exprs, 'style') == 1)


def show_for_style(inputs, mt):
    # fingers / flip mean nothing for a mortise & tenon; spacing and glue room only for M&T
    inputs.itemById('flip').isVisible = not mt
    show_size(inputs, mt)
    for k in ('mt_space', 'end_gap'):
        inputs.itemById(k).isVisible = mt
    inputs.itemById('mt_gap').isVisible = mt and inputs.itemById('mt_space').selectedItem.index == 2
    show_depth(inputs)
    # editing a box-corner joint: the end-to-face settings do nothing, so hide them
    inputs.itemById('butt').isVisible = edit_state.get('mode') != 'corner'


def show_size(inputs, mt=None):
    """Size by: only the field it uses shows (a mortise & tenon only has its count)."""
    if mt is None:
        mt = inputs.itemById('style').selectedItem.index == 1
    sb = inputs.itemById('size_by').selectedItem.index
    inputs.itemById('size_by').isVisible = not mt
    inputs.itemById('count').isVisible = mt or sb == 1
    inputs.itemById('finger_w').isVisible = not mt and sb == 2
    inputs.itemById('ratio').isVisible = not mt and sb == 0


def read_inputs(inputs):
    dd = inputs.itemById('bit')
    i = dd.selectedItem.index
    bits = edit_state.get('bits', [])
    if i == 0:
        bit = 'nmj_bit'
    elif i <= len(bits):
        bit = '%g mm' % round(bits[i - 1][0] * 10, 4)
    else:
        bit = inputs.itemById('bit_custom').expression
    auto = edit_state.get('auto', {})
    v = lambda k: '0 mm' if auto.get(k) else inputs.itemById(k).expression
    gap = 'nmj_gap' if inputs.itemById('gap_global').value else v('gap')
    mt = inputs.itemById('style').selectedItem.index == 1
    sb = inputs.itemById('size_by').selectedItem.index
    if mt:                                      # tenons: count only (0 = auto)
        count, fw = ('0' if auto.get('count') else str(inputs.itemById('count').value)), v('finger_w')
    else:                                       # Size by decides; the other field goes back to 0
        count = str(inputs.itemById('count').value) if sb == 1 else '0'
        fw = inputs.itemById('finger_w').expression if sb == 2 else '0 mm'
    di = inputs.itemById('depth_frac').selectedItem.index
    fr_ = edit_state.get('depth_fracs') or DEPTH_FRACS
    frac = (fr_[di] if di < len(fr_) else None) or '0'
    depth = v('depth') if di == DEPTH_FIXED else '0 mm'     # through / a part of the board: no fixed depth
    return {'gap': gap, 'bit_d': bit, 'relief': str(inputs.itemById('relief').selectedItem.index),
            'count': count, 'finger_w': fw,
            'flip': '1' if inputs.itemById('flip').value else '0', 'depth': depth, 'depth_frac': frac,
            'tenon_t': v('tenon_t'), 'tab_len': v('tab_len'), 'end_off': v('end_off'),
            'style': str(inputs.itemById('style').selectedItem.index), 'end_gap': v('end_gap'),
            'mt_space': str(inputs.itemById('mt_space').selectedItem.index), 'mt_gap': v('mt_gap'),
            'ratio': '%g' % round(inputs.itemById('ratio').value, 3)}


def mm(v):
    return ('%.2f' % v).rstrip('0').rstrip('.')


def now_text(info, spec):
    """What the joint really is right now, with the auto values filled in (edit dialog, short lines)."""
    ta, tb = info['thick_mm']
    autos = []
    if info['mode'] == 'corner':
        lines = ['Now: %d fingers of %s mm (corner)' % (info['segments'], mm(info['width_mm']))]
        names = (('count', 'count'), ('finger_w', 'width'))
    elif info.get('style') == jc.STYLE_MT:
        n = info['tabs_or_fingers']
        lines = ['Now: %d tenon%s %s x %s mm' % (n, 's' if n > 1 else '', mm(info['width_mm']), mm(info['tenon_t_mm']))
                 + (', gaps %s mm' % mm(info['tenon_gap_mm']) if n > 1 else ''),
                 '%s %s mm%s, shoulders %s mm' % ('Through' if info['through'] else 'Blind', mm(info['depth_mm']),
                                                 '' if info['through'] else ' (+%s glue)' % mm(info['end_gap_mm']),
                                                 mm(info['shoulder_mm']))]
        names = (('count', 'count'), ('tab_len', 'length'), ('tenon_t', 'thickness'), ('end_off', 'shoulders'))
    else:
        lines = ['Now: %d tabs of %s mm, %s' % (info['tabs_or_fingers'], mm(info['width_mm']), depth_words(info))]
        names = (('count', 'count'), ('tab_len', 'length'))
    autos = [label for k, label in names if spec.get(k, 0) <= 0]
    if info.get('style') != jc.STYLE_MT and spec.get('finger_w', 0) <= 0 and spec.get('tab_len', 0) <= 0:
        autos = [a + (' (%g x board)' % spec.get('ratio', 2) if a in ('width', 'length') else '') for a in autos]
    if autos:
        lines.append('Auto: %s (type 0 for auto)' % ', '.join(autos))
    lines.append('Boards %s / %s mm thick, bit %s, gap %s mm/side' % (mm(ta), mm(tb), mm(spec['bit_d'] * 10), mm(spec['gap'] * 10)))
    if info['mode'] == 'corner' and int(spec.get('relief', 0)) == 2:
        lines.append('Fingers get dogbones for Rounded.')
    if info['notes']:
        lines.append('! ' + '; '.join(info['notes']))
    return '\n'.join(lines)


def edit_preview(inputs):
    """Edit dialog: show the real sizes for the values in the dialog (timeline is rolled back before the joint)."""
    cf = edit_state.get('cf')
    if not cf or 'marker' not in edit_state:
        return
    try:
        ensure_rolled(cf)
        if 'eff' in edit_state:
            box_preview(inputs)
            return
        spec = spec_from_exprs(read_inputs(inputs))
        A, B = board(cf, 'A'), board(cf, 'B')
        if not (A and B):
            raise jc.JointError('The boards of this joint can no longer be found.')
        info, _ = jc.build_tools(A, B, spec, True)
        edit_state['hl_data'] = (cf.parentComponent, [info], [0])
        edit_state['first_info'] = info
        txt = now_text(info, spec)
        if edit_state.get('odd_note'):
            txt = edit_state['odd_note'] + '\n' + txt
        inputs.itemById('info').text = txt
        fill_auto(inputs, info)
    except jc.JointError as e:
        inputs.itemById('info').text = '! %s' % e
    except Exception as e:
        inputs.itemById('info').text = 'Error: %s' % e
        log(traceback.format_exc())


def box_mode():
    """'corner' when every ticked joint is a box corner (the end-to-face fields then hide), else 'box'."""
    modes, t = edit_state.get('jmodes') or [], edit_state.get('ticked') or []
    return 'corner' if t and modes and all(j < len(modes) and modes[j] == 'corner' for j in t) else 'box'


def row_text(info, spec):
    """One line per joint in the whole box edit: what it is right now and how it is sized."""
    if info['mode'] == 'corner':
        s = '%d fingers x %s mm' % (info['segments'], mm(info['width_mm']))
    elif info.get('style') == jc.STYLE_MT:
        n = info['tabs_or_fingers']
        s = '%d tenon%s x %s mm' % (n, 's' if n > 1 else '', mm(info['width_mm']))
    else:
        s = '%d tabs x %s mm' % (info['tabs_or_fingers'], mm(info['width_mm']))
    if info.get('style') != jc.STYLE_MT:
        m = size_mode(spec)
        s += ('   %g x board' % spec.get('ratio', 2) if m == 0 and spec.get('tab_len', 0) <= 0 else
              '   fixed length' if m == 0 else '   fixed count' if m == 1 else '   fixed width')
    return '%s / %s:  %s%s' % (info['A'].name, info['B'].name, s, '   !' if info['notes'] else '')


def ticked_differ(specs, t):
    """Names of the settings that are not the same for every ticked joint."""
    modes = edit_state.get('jmodes') or []
    mt = specs[t[0]].get('style', 0) == 1
    out = []
    if not mt and len({size_mode(specs[j]) for j in t}) > 1:
        out.append('size by')
    use = {'count': 1, 'finger_w': 2, 'ratio': 0}       # only compare where that sizing is in use
    for k in JOINT_KEYS:
        js = [j for j in t if k not in BUTT_KEYS or (j < len(modes) and modes[j] != 'corner')]
        if k in use and not mt:
            js = [j for j in js if size_mode(specs[j]) == use[k]]
        if len(js) > 1 and max(specs[j][k] for j in js) - min(specs[j][k] for j in js) > 1e-6:
            out.append(DIFF_NAMES.get(k, k))
    return out


def box_preview(inputs):
    """Whole box edit: every joint's line, and the first ticked joint in detail."""
    cf = edit_state['cf']
    boards = group_boards(cf)
    if any(b is None for b in boards):
        raise jc.JointError('The boards of this joint can no longer be found.')
    ex = read_inputs(inputs)
    base = dict(edit_state['shared'], **{k: ex[k] for k in SHARED_KEYS})
    specs = [spec_from_exprs(dict(base, **e)) for e in edit_state['eff']]
    infos, _, _ = group_tools(boards, edit_state['pairs'], specs, True)
    edit_state['jmodes'] = [i['mode'] for i in infos]
    edit_state['hl_data'] = (cf.parentComponent, infos, list(edit_state['ticked']))   # drawn in EditPreview
    for j, i in enumerate(infos):
        row = jinp(inputs, 'jl%d' % j)
        txt = row_text(i, specs[j])
        if row and row.text != txt:                     # an unchanged write still fires inputChanged
            row.text = txt
    mode = box_mode()
    if mode != edit_state.get('mode'):
        edit_state['mode'] = mode
        inputs.itemById('butt').isVisible = mode != 'corner'
    t = edit_state['ticked']
    if not t:
        edit_state.pop('first_info', None)
        inputs.itemById('info').text = ('Tick the joints to change (Tick > Every joint of Bottom = the bottom joints). '
                                        'Type, bit, gap and corners are for the whole box.')
        return
    first = infos[t[0]]
    edit_state['first_info'] = first
    fill_auto(inputs, [infos[j] for j in t])
    lines = ['%d of %d joints ticked: a field you change goes to all of them, the other fields stay as each joint '
             'has them. Type, bit, gap and corners: whole box.' % (len(t), len(infos))]
    dk = ticked_differ(specs, t)
    if dk:
        lines.append('Ticked joints differ in %s; the fields show %s / %s.' % (', '.join(dk), first['A'].name,
                                                                                first['B'].name))
    if edit_state.get('odd_note'):
        lines.append(edit_state['odd_note'])
    lines.append(now_text(first, specs[t[0]]))
    for j in t[1:]:
        if infos[j]['notes']:
            lines.append('! %s / %s: %s' % (infos[j]['A'].name, infos[j]['B'].name, '; '.join(infos[j]['notes'])))
    inputs.itemById('info').text = '\n'.join(lines)


HL_SHOWN, HL_TICKED = (0, 140, 255), (255, 205, 0)      # blue = the joint the fields show, yellow = other ticks
HL_OPACITY = 0.35                                         # 65 % see-through


def clear_highlight(keep_data=False):
    if not keep_data:
        edit_state.pop('hl_data', None)
        edit_state.pop('hl_cache', None)
    g = edit_state.pop('hl', None)
    try:
        if g and g.isValid:
            g.deleteMe()
    except Exception:
        pass


HL_PAD = 0.01                                             # cm: 0.1 mm proud of the board faces, so they don't flicker


def highlight(comp, infos, ticked):
    """Edit dialog: the slots / fingers of the ticked joints (or the one joint) drawn on the model as custom
    graphics. Called from executePreview: Fusion wipes graphics made in inputChanged when it restarts its
    preview, which made them come and go. Never stops the dialog: a failure is only logged."""
    clear_highlight(keep_data=True)
    try:
        if ticked:
            g = comp.customGraphicsGroups.add()
            edit_state['hl'] = g
            # Fusion restarts the preview often (every redraw of the dialog): build the shapes (boxes + dogbones,
            # united) once per set of joints and reuse them, so a restart only re-adds them. Rebuilding them every
            # time made orbiting jitter.
            cache = edit_state.get('hl_cache')
            if not cache or cache[0] is not infos:
                cache = (infos, {})
                edit_state['hl_cache'] = cache
            shapes = cache[1]
            for n, j in enumerate(ticked):
                rgb = HL_SHOWN if n == 0 else HL_TICKED
                c = adsk.core.Color.create(rgb[0], rgb[1], rgb[2], 255)
                fx = adsk.fusion.CustomGraphicsBasicMaterialColorEffect.create(c, c, c, c, 0.0, HL_OPACITY)
                if j not in shapes:
                    shapes[j] = jc.finger_bodies(infos[j], HL_PAD) if j < len(infos) else []
                for box in shapes[j]:
                    try:
                        e = g.addBRepBody(box)          # the fingers / tabs, exact size
                    except Exception:                   # a cached body Fusion no longer takes: use a copy
                        e = g.addBRepBody(adsk.fusion.TemporaryBRepManager.get().copy(box))
                    e.color = fx
                    e.depthPriority = 1
                    try:
                        e.isSelectable = False
                    except Exception:
                        pass
        app.activeViewport.refresh()
    except Exception:
        log('highlight failed:\n' + traceback.format_exc())


def resolved(info):
    """The real value behind each automatic field (count as int, lengths in cm)."""
    mt = info.get('style') == jc.STYLE_MT
    out = {'count': info['segments'] if info['mode'] == 'corner' else info['tabs_or_fingers'],
           'finger_w': info['width_mm'] / 10, 'tab_len': info['width_mm'] / 10, 'depth': info['depth_mm'] / 10,
           'tenon_t': (info['tenon_t_mm'] if mt else info['thick_mm'][1]) / 10,
           'end_off': info['shoulder_mm'] / 10 if mt else 0.0}
    if mt and info.get('through'):
        out['depth'] = info['thick_mm'][0] / 10
    return out


CORNER_KEYS = ('count', 'finger_w')     # what a finger (corner) joint uses of AUTO_KEYS


def fill_auto(inputs, infos, over=None):
    """Automatic fields show the real size. Several joints (whole box): only where they all agree;
    returns the names of the automatic fields that differ per joint."""
    if not isinstance(infos, list):
        infos = [infos]
    auto, shown = edit_state.get('auto', {}), edit_state.setdefault('shown', {})
    differ = []
    edit_state['busy'] = True
    try:
        for k in AUTO_KEYS:
            if not auto.get(k):
                continue
            vals = [resolved(i)[k] for j, i in enumerate(infos)
                    if k not in (over or {}).get(j, {}) and (i['mode'] != 'corner' or k in CORNER_KEYS)]
            if not vals:
                continue
            if max(vals) - min(vals) > 1e-6:
                differ.append(LABELS[k][0].lower())
                continue
            inp = inputs.itemById(k)
            if k == 'count':
                if inp.value != vals[0]:
                    inp.value = int(vals[0])
            elif abs(inp.value - vals[0]) > 1e-6:
                inp.expression = '%s mm' % mm(vals[0] * 10)
            shown[k] = inp.value
    finally:
        edit_state['busy'] = False
    return differ


def auto_of(exprs):
    um = design().unitsManager
    return {k: um.evaluateExpression(exprs[k], 'mm' if k != 'count' else '') <= 0 for k in AUTO_KEYS}


def add_joint_list(inputs, boards, pairs):
    """Whole box edit: quick picks, then a tick per joint with its live size."""
    nm_ = lambda i: boards[i].name if boards[i] else '?'
    pk = tip(inputs.addDropDownCommandInput('pick', LABELS['pick'][0], adsk.core.DropDownStyles.TextListDropDownStyle))
    picks = [('Pick a set...', None), ('All joints', 'all'), ('None', 'none'), ('Corners (fingers)', 'corner'),
             ('End on face (tabs / tenons)', 'butt')]
    seen = []
    for ia, ib in pairs:
        for n in (nm_(ia), nm_(ib)):
            if n not in seen:
                seen.append(n)
    picks += [('Every joint of %s' % n, ('board', n)) for n in seen]
    for i, (text, _) in enumerate(picks):
        pk.listItems.add(text, i == 0)
    edit_state['picks'] = [v for _, v in picks]
    rows = min(max(len(pairs), 1), 12)
    try:
        tb = inputs.addTableCommandInput('joints', 'Joints', 2, '1:12')
        tb.isFullWidth = True
        tb.maximumVisibleRows = rows            # max first: a min above the current max is 'invalid value'
        tb.minimumVisibleRows = rows
        tb.tablePresentationStyle = adsk.core.TablePresentationStyles.transparentBackgroundTablePresentationStyle
        ci = tb.commandInputs
        for j, (ia, ib) in enumerate(pairs):
            cb = ci.addBoolValueInput('jt%d' % j, '', True, '', True)
            tx = ci.addTextBoxCommandInput('jl%d' % j, '', '%s / %s' % (nm_(ia), nm_(ib)), 1, True)
            tb.addCommandInput(cb, j, 0)
            tb.addCommandInput(tx, j, 1)
    except Exception:
        log('joint table failed, plain ticks instead:\n' + traceback.format_exc())
        old = inputs.itemById('joints')
        if old:
            old.deleteMe()
        for j, (ia, ib) in enumerate(pairs):
            inputs.addBoolValueInput('jt%d' % j, '%s / %s' % (nm_(ia), nm_(ib)), True, '', True)
    mb = tip(inputs.addBoolValueInput('match', LABELS['match'][0], False, '', False))
    mb.text = 'Make all like the one shown'


def jinp(inputs, iid):
    """A tick / line of the joint list (looked up in the table too, in case itemById does not search it)."""
    try:
        x = inputs.itemById(iid)
    except Exception:
        x = None
    if x is None:
        try:
            tb = adsk.core.TableCommandInput.cast(inputs.itemById('joints'))
            x = tb.commandInputs.itemById(iid) if tb else None
        except Exception:
            x = None
    return x


def tick_set(inputs, what):
    names, modes = edit_state['pair_names'], edit_state.get('jmodes') or []
    for j in range(len(names)):
        if what in ('all', 'none'):
            on = what == 'all'
        elif what in ('corner', 'butt'):
            on = j < len(modes) and (modes[j] == 'corner') == (what == 'corner')
        else:
            on = what[1] in names[j]
        jinp(inputs, 'jt%d' % j).value = on


def read_ticks(inputs):
    """The ticked joints, the one the fields show first: the ticked joint whose settings most of the others
    share (a tie: the first in the list). So with All ticked the fields show what most joints have."""
    t = [j for j in range(len(edit_state['eff'])) if jinp(inputs, 'jt%d' % j).value]
    eff = edit_state['eff']
    alike = lambda a, b: all(same_expr(eff[a][k], eff[b][k], k) for k in JOINT_KEYS)
    if len(t) > 2:
        best = max(t, key=lambda j: (sum(alike(j, o) for o in t), -t.index(j)))
        t.remove(best)
        t.insert(0, best)
    edit_state['ticked'] = t


def show_joint(inputs, take_shared=True):
    """Whole box edit: the fields show the first ticked joint (type, bit, gap and corners stay as they are)."""
    if take_shared:
        ex = read_inputs(inputs)
        edit_state['shared'].update({k: ex[k] for k in SHARED_KEYS})
    t = edit_state['ticked']
    ex = dict(edit_state['shared'])
    if t:
        ex.update(edit_state['eff'][t[0]])
    edit_state['mode'] = box_mode()
    edit_state['busy'] = True
    try:
        apply_exprs(inputs, ex)
        for k in JOINT_INPUTS + ('match',):
            inputs.itemById(k).isEnabled = bool(t)
    finally:
        edit_state['busy'] = False
    edit_state['auto'] = auto_of(ex)
    edit_state['shown'] = {}
    edit_preview(inputs)


def put(keys, ex, mt):
    """These settings (dialog values ex) go to every ticked joint; a corner gets an odd count."""
    modes = edit_state.get('jmodes') or []
    bumped = []
    for j in edit_state['ticked']:
        corner = j < len(modes) and modes[j] == 'corner'
        for q in keys:
            if corner and (q in BUTT_KEYS or (mt and q == 'count')):
                continue                        # nothing a box corner uses
            e = ex[q]
            if q == 'count' and corner and not mt:
                n = ival(e, 0, 99)
                if n > 0 and (n % 2 == 0 or n < 3):
                    e = str(max(3, n + 1))
                    bumped.append((n, int(e)))
            edit_state['eff'][j][q] = e
    if bumped:
        edit_state['odd_note'] = ('A corner needs an odd count (the same board at both ends): the corners get %d '
                                  'fingers.' % bumped[0][1])


def commit(inputs, k):
    """Whole box edit: a field you changed goes to every ticked joint (only that field; for the size: count,
    width and x board together, as Size by sets them)."""
    t = edit_state.get('ticked')
    if not t:
        return
    ex = read_inputs(inputs)
    mt = ex['style'] == '1'
    if k == 'match':
        put(JOINT_KEYS, ex, mt)
        return
    if k == 'size_by' and mt:
        return
    keys = ('count', 'finger_w', 'ratio') if k in ('size_by', 'count', 'finger_w', 'ratio') and not mt else (k,)
    if k in ('depth_frac', 'depth'):
        keys = ('depth_frac', 'depth')          # one choice: through / part of the board / fixed mm
    first = edit_state['eff'][t[0]]
    if all(same_expr(ex[q], first[q], q) for q in keys):
        return                                  # nothing new (or the dialog's own refill)
    put(keys, ex, mt)


def odd_count(inputs, inp):
    """A box corner (all ticked joints corners, or one corner joint): even counts step on to the next odd one."""
    v, last = inp.value, edit_state.get('last_count', 0)
    if (edit_state.get('mode') == 'corner' and inputs.itemById('style').selectedItem.index != 1 and v > 0
            and (v % 2 == 0 or v < 3)):
        n = max(3, v + 1 if v > last else v - 1)
        edit_state['busy'] = True
        try:
            inp.value = n
        finally:
            edit_state['busy'] = False
        edit_state['odd_note'] = 'A corner needs an odd count (the same board at both ends): %d became %d.' % (v, n)
        v = n
    edit_state['last_count'] = v


def size_changed(inputs):
    """Size by changed: show its field; count / width start at what the joint has now."""
    sb = inputs.itemById('size_by').selectedItem.index
    auto, shown = edit_state.get('auto'), edit_state.setdefault('shown', {})
    if auto is not None:
        auto['count'], auto['finger_w'] = sb != 1, sb != 2
        shown.pop('count', None)
        shown.pop('finger_w', None)
    fi = edit_state.get('first_info')
    if fi:
        r = resolved(fi)
        edit_state['busy'] = True
        try:
            if sb == 1 and inputs.itemById('count').value <= 0:
                inputs.itemById('count').value = int(r['count'])
                edit_state['last_count'] = int(r['count'])
            elif sb == 2 and inputs.itemById('finger_w').value <= 0:
                inputs.itemById('finger_w').expression = '%s mm' % mm(r['finger_w'] * 10)
        finally:
            edit_state['busy'] = False
    show_size(inputs)


def through_bodies(inputs):
    th = inputs.itemById('thru')
    if th is None:
        return []
    return [adsk.fusion.BRepBody.cast(th.selection(i).entity) for i in range(th.selectionCount)]


def selected_bodies(inputs):
    """Boards (Whole box: + the rest of the box) plus the Through boards, each once."""
    sel = inputs.itemById('bodies')
    bodies = [adsk.fusion.BRepBody.cast(sel.selection(i).entity) for i in range(sel.selectionCount)]
    wh = inputs.itemById('whole')
    if wh and wh.value and bodies:
        bodies = whole_box(bodies)
    keys = {body_key(b) for b in bodies}
    for b in through_bodies(inputs):
        if body_key(b) not in keys:
            bodies.append(b)
            keys.add(body_key(b))
    return bodies


THROUGH = {'depth_frac': '0', 'depth': '0 mm'}
THRU_PROMPT = 'Click the boards whose slots go all the way through.'


def through_pairs(bodies, thru):
    """by_pair for create_all: every pair with a Through board starts through, whatever Depth says."""
    names = {b.name for b in thru}
    return {frozenset((a.name, b.name)): dict(THROUGH) for a, b in itertools.combinations(bodies, 2)
            if a.name in names or b.name in names}


create_state = {'rows': [], 'off': set(), 'gen': 0, 'picks': []}   # create dialog: the joint tick list


def cinp(inputs, iid):
    """An input of the create dialog's tick list (inside the table)."""
    try:
        x = inputs.itemById(iid)
    except Exception:
        x = None
    if x is None:
        try:
            tb = adsk.core.TableCommandInput.cast(inputs.itemById('cjoints'))
            x = tb.commandInputs.itemById(iid) if tb else None
        except Exception:
            x = None
    return x


def set_rows(tb, n):
    """Visible rows of the tick list: 2..14 (Fusion refuses fewer than 2 as 'invalid value'). Growing: max first,
    shrinking: min first, so min never goes above max. Only looks: a refusal never stops the dialog."""
    n = min(max(n, 2), 14)
    try:
        if n >= tb.maximumVisibleRows:
            tb.maximumVisibleRows = n
            tb.minimumVisibleRows = n
        else:
            tb.minimumVisibleRows = n
            tb.maximumVisibleRows = n
    except Exception:
        log('tick list rows %d refused:\n%s' % (n, traceback.format_exc()))


def pair_key(a, b):
    return frozenset((body_key(a), body_key(b)))


def refresh_rows(inputs):
    """Create dialog: one row (tick + line) per real joint of the picked boards (boxes touching is not enough: the
    boards must touch or overlap; checked once per pair and remembered while the dialog is open). Joints with a
    Through board come first. A pair you unticked stays unticked, also when you pick more boards. The list only
    shows from 2 joints on."""
    tb = adsk.core.TableCommandInput.cast(inputs.itemById('cjoints'))
    if tb is None:
        return
    bodies = selected_bodies(inputs)
    thru = [body_key(b) for b in through_bodies(inputs)]
    contact = create_state.setdefault('contact', {})
    pairs = []
    for a, b in itertools.combinations(bodies, 2):
        if not touching(a, b):
            continue
        k = pair_key(a, b)
        if k not in contact:
            contact[k] = real_contact(a, b)
        if contact[k]:
            pairs.append((a, b))
    pairs.sort(key=lambda ab: (not (body_key(ab[0]) in thru or body_key(ab[1]) in thru),
                               sorted((ab[0].name, ab[1].name))))
    count = {}
    for b in bodies:
        count[b.name] = count.get(b.name, 0) + 1

    def lab(b):                                  # a name used in two components (3 drawers): say which one
        occ = b.assemblyContext
        return '%s [%s]' % (b.name, occ.name) if count.get(b.name, 0) > 1 and occ else b.name
    edit_state['busy'] = True
    try:
        tb.clear()
        create_state['gen'] += 1
        g = create_state['gen']
        rows = []
        ci = tb.commandInputs
        for j, (a, b) in enumerate(pairs):
            key = pair_key(a, b)
            cb = ci.addBoolValueInput('ct%d_%d' % (g, j), '', True, '', key not in create_state['off'])
            tx = ci.addTextBoxCommandInput('cl%d_%d' % (g, j), '', '%s / %s' % (lab(a), lab(b)), 1, True)
            tb.addCommandInput(cb, j, 0)
            tb.addCommandInput(tx, j, 1)
            rows.append({'key': key, 'names': frozenset((a.name, b.name)), 'tick': cb.id, 'text': tx.id,
                         'label': '%s / %s' % (lab(a), lab(b)), 'lab': {a.name: lab(a), b.name: lab(b)}})
        set_rows(tb, len(rows))
        create_state['rows'] = rows
        seen = []
        for r in rows:
            for nm_ in sorted(r['names']):
                if nm_ not in seen:
                    seen.append(nm_)
        picks = [('Pick a set...', None), ('All joints', 'all'), ('No joints', 'none')]
        picks += [('Every joint of %s' % n_, ('only', n_)) for n_ in seen]
        picks += [('No joints of %s' % n_, ('not', n_)) for n_ in seen]
        dd = inputs.itemById('cpick')
        dd.listItems.clear()
        for i, (t, _) in enumerate(picks):
            dd.listItems.add(t, i == 0)
        create_state['picks'] = [v for _, v in picks]
        show = len(rows) >= 2
        dd.isVisible = show
        tb.isVisible = show
    finally:
        edit_state['busy'] = False


def real_contact(a, b):
    """Do the two boards really touch or overlap (not only their boxes)? Any other trouble: keep the row, the
    preview line then says what is wrong."""
    try:
        comp, na, nb, occ = context_for(a, b)
        jc.analyse(na, nb)
        return True
    except jc.JointError as e:
        return 'neither overlap nor touch' not in str(e)
    except Exception:
        return True


def auto_depth(inputs):
    """First Through pick while Depth is still Through: the other joints go to 3/4 deep (blind) - that is what
    Through is for. Once per dialog, and the info box says so."""
    dd = inputs.itemById('depth_frac')
    if create_state.get('auto_depth_done') or not through_bodies(inputs) or dd is None or dd.selectedItem.index != 0:
        return
    create_state['auto_depth_done'] = True
    edit_state['busy'] = True
    try:
        dd.listItems.item(1).isSelected = True
        show_depth(inputs)
    finally:
        edit_state['busy'] = False
    create_state['auto_depth_note'] = 'Depth set to 3/4 deep (blind) for the other joints: change it if you want.'


def apply_pick(inputs, what):
    """Tick list: a set in one go."""
    edit_state['busy'] = True
    try:
        for r in create_state['rows']:
            cb = cinp(inputs, r['tick'])
            if what == 'all':
                on = True
            elif what == 'none':
                on = False
            elif what[0] == 'only':
                on = what[1] in r['names']
            else:
                on = (cb.value if cb else True) and what[1] not in r['names']
            if cb:
                cb.value = on
            (create_state['off'].discard if on else create_state['off'].add)(r['key'])
        dd = inputs.itemById('cpick')
        dd.listItems.item(0).isSelected = True
    finally:
        edit_state['busy'] = False


def row_line(r, st):
    """One row of the tick list: what happens first, then which boards."""
    if st is None:
        return '%s: no joint' % r['label']
    kind, x = st
    if kind == 'err':
        return '! NOT MADE   %s   %s' % (r['label'], short_reason(x))
    i = x
    a, b = r.get('lab', {}).get(i['A'].name, i['A'].name), r.get('lab', {}).get(i['B'].name, i['B'].name)
    if i['mode'] == 'corner':
        line = 'fingers   %s / %s   %d x %s' % (a, b, i['segments'], mm(i['width_mm']))
    else:
        t = i['thick_mm'][0]
        state = ('THROUGH %s' % mm(t)) if i['depth_mm'] >= t - 0.01 else ('blind %s/%s' % (mm(i['depth_mm']), mm(t)))
        if i.get('style') == jc.STYLE_MT:
            n = i['tabs_or_fingers']
            line = '%s   %s into %s   %d tenon%s %s x %s' % (state, b, a, n, 's' if n > 1 else '', mm(i['width_mm']),
                                                          mm(i['tenon_t_mm']))
        else:
            line = '%s   %s into %s   %d tabs x %s' % (state, b, a, i['tabs_or_fingers'], mm(i['width_mm']))
    return ('! ' + line) if i.get('notes') else line


def short_reason(x):
    """First sentence of a refusal, without the explanation in brackets at its end (board names may hold
    brackets themselves, e.g. 'Body6 (1)', so only a bracket group closing the sentence goes)."""
    t = str(x).replace('no joint: ', '').split('. ')[0].rstrip('.')
    return re.sub(r'\s*\([^()]*\)$', '', t)


MERGED_RATIO, MERGED_MIN_MM = 3.0, 30.0


def board_thick_mm(b):
    """Thickness across the board's biggest flat face, in mm (None if it can't be measured)."""
    try:
        n = jc.thin_normal(b)
        vals = [v.geometry.x * n.x + v.geometry.y * n.y + v.geometry.z * n.z for v in b.vertices]
        return (max(vals) - min(vals)) * 10 if vals else None
    except Exception:
        return None


def merged_warnings(bodies):
    """A 'board' far thicker than the thinnest picked one is likely several boards joined into one body (an
    Extrude or Combine set to Join): NM Joint then sees one board where there are several."""
    th = [(b, board_thick_mm(b)) for b in bodies]
    th = [(b, t) for b, t in th if t]
    if len(th) < 2:
        return []
    thin = min(t for _, t in th)
    return ['! %s is %s mm thick across its biggest face: it looks like several boards joined into one body (an '
            'Extrude or Combine set to Join?). NM Joint needs one body per board: make that a New Body, then pick '
            'again.' % (b.name, mm(t)) for b, t in th if t > max(MERGED_RATIO * thin, MERGED_MIN_MM)]


def create_from(inputs):
    """The create dialog's preview / OK: joints for the picked boards, the list rows, totals and warnings."""
    bodies, thru = selected_bodies(inputs), through_bodies(inputs)
    rows = create_state['rows'] if inputs.itemById('cjoints') else []
    skip = {r['key'] for r in rows if r['key'] in create_state['off']}
    status = {}
    tn = [((b.nativeObject if b.assemblyContext else b), (b.assemblyContext.fullPathName if b.assemblyContext else ''))
          for b in thru]
    made, lines = create_all(bodies, read_inputs(inputs), skip=skip, status=status, through=tn or None)
    create_state['infos'] = [x for k, x in status.values() if k == 'ok']
    for r in rows:
        t = ('%s: left out' % r['label']) if r['key'] in skip else row_line(r, status.get(r['key']))
        tx = cinp(inputs, r['text'])
        if tx and tx.text != t:
            tx.text = t
    if not rows:                                # no list (create_all called another way): its own lines
        return made, lines
    oks = create_state['infos']
    errs = [x for k, x in status.values() if k == 'err']
    out = []
    if made:
        out.append('%d joint%s: %s' % (made, '' if made == 1 else 's', depth_summary(oks)))
    else:
        out.append(lines[0] if lines else 'No joints.')
    extra = []
    if skip:
        extra.append('left out %d' % len(skip))
    if errs:
        extra.append('cannot be made %d' % len(errs))
    if extra:
        out[0] += '. ' + ', '.join(extra).capitalize() + '.'
    di = inputs.itemById('depth_frac').selectedItem.index
    if thru:
        out.append('Through: every joint where %s gets the slots.' % ', '.join(sorted({b.name for b in thru})))
        if di == 0:
            out.append('! Depth is Through, so every joint is through already. Set Depth to 3/4 deep (blind) for '
                       'the joints that must not show.')
    if di == DEPTH_FIXED and inputs.itemById('depth').value <= 0:
        out.append('! Fixed depth is 0 mm, which means through.')
    if create_state.get('auto_depth_note'):
        out.append(create_state['auto_depth_note'])
    out += merged_warnings(bodies)
    for i in oks:
        if i.get('notes'):
            out.append('! %s / %s: %s' % (i['A'].name, i['B'].name, '; '.join(i['notes'])))
    for r in rows:
        st = status.get(r['key'])
        if st and st[0] == 'err':
            out.append('! %s: %s' % (r['label'], st[1]))
    if made:
        out.append('Colours: yellow = through (shows outside), blue = blind, green = fingers.')
    names = [b.name for b in bodies]
    if names and sum(1 for n in names if re.match(r'^Body\d+$', n)) * 2 >= len(names):
        out.append('Tip: name the boards (Leg front, Shelf 1 ...) and this list reads easier.')
    return made, out


HL_THROUGH, HL_BLIND, HL_FINGER = (255, 205, 0), (0, 140, 255), (74, 222, 128)


def clear_create_hl():
    for g in create_state.pop('hl', []):
        try:
            if g and g.isValid:
                g.deleteMe()
        except Exception:
            pass


def create_highlight(infos):
    """Create dialog: the joints drawn see-through on the model, yellow = through, blue = blind, green = fingers.
    Shapes are kept per joint while they stay the same, so a preview restart only re-adds them. Never stops the
    dialog: a failure is only logged."""
    clear_create_hl()
    if not infos:
        return
    try:
        cache = create_state.setdefault('hl_cache', {})
        groups = {}
        for i in infos:
            comp = i['A'].parentComponent
            g = groups.get(comp.entityToken)
            if g is None:
                g = comp.customGraphicsGroups.add()
                groups[comp.entityToken] = g
                create_state.setdefault('hl', []).append(g)
            if i['mode'] == 'corner':
                rgb = HL_FINGER
            else:
                rgb = HL_THROUGH if i['depth_mm'] >= i['thick_mm'][0] - 0.01 else HL_BLIND
            c = adsk.core.Color.create(rgb[0], rgb[1], rgb[2], 255)
            fx = adsk.fusion.CustomGraphicsBasicMaterialColorEffect.create(c, c, c, c, 0.0, HL_OPACITY)
            ck = (i['A'].entityToken, i['B'].entityToken, describe(i))
            if ck not in cache:
                cache[ck] = jc.finger_bodies(i, HL_PAD)
            for box in cache[ck]:
                try:
                    e = g.addBRepBody(box)
                except Exception:
                    e = g.addBRepBody(adsk.fusion.TemporaryBRepManager.get().copy(box))
                e.color = fx
                e.depthPriority = 1
                try:
                    e.isSelectable = False
                except Exception:
                    pass
        app.activeViewport.refresh()
    except Exception:
        log('create highlight failed:\n' + traceback.format_exc())


def pick_whole_box(inputs):
    """Whole box ticked: add the rest of the box to the selection, so it shows highlighted."""
    sel, wh = inputs.itemById('bodies'), inputs.itemById('whole')
    sel.setSelectionLimits(1 if wh.value else 2, 0)
    if not (wh.value and sel.selectionCount):
        return
    have = [adsk.fusion.BRepBody.cast(sel.selection(i).entity) for i in range(sel.selectionCount)]
    keys = {body_key(b) for b in have} | {body_key(b) for b in through_bodies(inputs)}   # Through boards stay there
    edit_state['busy'] = True
    try:
        for b in whole_box(have):
            if body_key(b) not in keys:
                sel.addSelection(b)
    finally:
        edit_state['busy'] = False


class InputChanged(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        try:
            inputs = args.input.parentCommand.commandInputs   # args.inputs is only the group for grouped inputs
            if edit_state.get('busy'):
                return                                         # our own fill / reset
            k = args.input.id
            if k == 'info' or (k.startswith('jl') and k[2:].isdigit()) or k.startswith('cl'):
                return                                         # display-only text the add-in writes itself: a
                                                               # rebuild for each made opening the dialog lag ~4 s
            box = 'eff' in edit_state
            if k in ('bodies', 'whole') and inputs.itemById('whole'):
                if k == 'whole':
                    whole_box_on[0] = args.input.value
                pick_whole_box(inputs)
                refresh_rows(inputs)
                return
            if k == 'thru':
                auto_depth(inputs)
                refresh_rows(inputs)                           # Through boards join the list
                return
            if k.startswith('ct'):
                r = next((r for r in create_state['rows'] if r['tick'] == k), None)
                if r:
                    (create_state['off'].discard if args.input.value else create_state['off'].add)(r['key'])
                return
            if k == 'cpick':
                i = args.input.selectedItem.index if args.input.selectedItem else 0
                what = create_state['picks'][i] if i < len(create_state['picks']) else None
                if what is not None:
                    apply_pick(inputs, what)
                return
            if k == 'pick' and box:
                what = edit_state['picks'][args.input.selectedItem.index]
                if what is None:
                    return
                edit_state['busy'] = True
                try:
                    tick_set(inputs, what)
                    args.input.listItems.item(0).isSelected = True
                finally:
                    edit_state['busy'] = False
                read_ticks(inputs)
                edit_state.pop('odd_note', None)
                show_joint(inputs)
                return
            if k.startswith('jt') and box:
                read_ticks(inputs)
                edit_state.pop('odd_note', None)
                show_joint(inputs)
                return
            if k == 'reset' and box:
                edit_state['shared'] = dict(edit_state['orig'])
                edit_state['eff'] = [dict(e) for e in edit_state['orig_eff']]
                edit_state.pop('odd_note', None)
                show_joint(inputs, False)
                return
            if k == 'reset':
                edit_state['busy'] = True
                try:
                    apply_exprs(inputs, edit_state['orig'])
                finally:
                    edit_state['busy'] = False
                edit_state['auto'] = dict(edit_state['orig_auto'])
                edit_state['shown'] = {}
                edit_state.pop('odd_note', None)
                edit_preview(inputs)
                return
            edit_state.pop('odd_note', None)
            user = True
            if k in AUTO_KEYS and 'auto' in edit_state:
                shown = edit_state.setdefault('shown', {})
                v = args.input.value
                if k not in shown or abs(v - shown[k]) > 1e-6:  # the user changed it
                    edit_state['auto'][k] = v <= 0                 # 0 = back to automatic
                    shown.pop(k, None)
                else:
                    user = False
            if k == 'count' and user:
                odd_count(inputs, args.input)
            if k in ('gap', 'gap_global'):
                g = design().userParameters.itemByName('nmj_gap')
                gv = g.value if g else GAP_DEFAULT
                gi, gg = inputs.itemById('gap'), inputs.itemById('gap_global')
                if k == 'gap' and abs(gi.value - gv) > 1e-9:
                    gg.value = False                           # own number typed: this joint only
                elif k == 'gap_global' and gg.value and abs(gi.value - gv) > 1e-9:
                    gi.value = gv                              # back to the global value
            elif k == 'bit':
                inputs.itemById('bit_custom').isVisible = (args.input.selectedItem.index == args.input.listItems.count - 1)
            elif k in ('style', 'mt_space'):
                show_for_style(inputs, inputs.itemById('style').selectedItem.index == 1)
            elif k == 'size_by':
                size_changed(inputs)
            elif k == 'depth_frac':
                show_depth(inputs)
                if args.input.selectedItem.index == DEPTH_FIXED and 'auto' in edit_state:
                    edit_state['auto']['depth'] = inputs.itemById('depth').value <= 0   # the shown depth becomes yours
            if box and user and k in JOINT_INPUTS + ('match',):
                commit(inputs, k)
            edit_preview(inputs)
        except Exception:
            log(traceback.format_exc())


class CreatePreview(adsk.core.CommandEventHandler):
    def notify(self, args):
        inputs = args.command.commandInputs
        try:
            made, lines = create_from(inputs)
            inputs.itemById('info').text = '\n'.join(lines)
            args.isValidResult = made > 0
            create_highlight(create_state.get('infos'))
        except Exception as e:
            clear_create_hl()
            inputs.itemById('info').text = ('Could not build the preview, so nothing is cut. The details are in the '
                                            'log (nmj_log.txt): %s' % str(e)[:120])
            log(traceback.format_exc())


class CreateDestroy(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            clear_create_hl()
            create_state.pop('hl_cache', None)
        except Exception:
            log(traceback.format_exc())


class CreateExecute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            inputs = args.command.commandInputs
            made, lines = create_from(inputs)
            if not made:
                ui.messageBox('\n'.join(lines), 'NM Joint')
        except Exception:
            ui.messageBox('NM Joint failed:\n' + traceback.format_exc())


class CreateCreated(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            create_state.update({'rows': [], 'off': set(), 'picks': [], 'contact': {}, 'hl_cache': {}, 'infos': [],
                                 'auto_depth_done': False, 'auto_depth_note': ''})   # fresh per dialog
            for k in BOX_STATE + ('cf', 'marker', 'at_end', 'count', 'hl_data'):
                edit_state.pop(k, None)           # new joints: every setting, 0 = auto as typed; and nothing of an
                                                  # edit whose timeline restore failed (it would act as an edit)
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False      # starting another command = Cancel, not OK (an auto-OK mid-build crashed Fusion)
            cmd.setDialogInitialSize(430, 760)
            try:
                ensure_globals(design())
            except Exception:
                log('ensure_globals in dialog failed:\n' + traceback.format_exc())
            up = design().userParameters
            g = {name: (name if up.itemByName(name) else val) for name, val, _ in GLOBALS}
            add_inputs(cmd.commandInputs, {p[0]: g.get(p[3], p[3]) for p in PARAMS}, True)
            for ev, h in ((cmd.executePreview, CreatePreview()), (cmd.execute, CreateExecute()),
                          (cmd.inputChanged, InputChanged()), (cmd.destroy, CreateDestroy())):
                ev.add(h)
                handlers.append(h)
        except Exception:
            ui.messageBox('NM Joint failed:\n' + traceback.format_exc())


# --- edit (double-click in the timeline)
class EditPreview(adsk.core.CommandEventHandler):
    def notify(self, args):
        # Fusion undoes the roll-back when it restarts the preview: roll back again first, so the boards show
        # without this joint and the highlight is not drawn over the old slots.
        try:
            cf = edit_state.get('cf')
            if cf and 'marker' in edit_state:
                ensure_rolled(cf)
        except Exception:
            log('preview roll-back failed:\n' + traceback.format_exc())
        d = edit_state.get('hl_data')
        if d:
            highlight(*d)


class EditActivate(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            des = design()
            tl = des.timeline
            edit_state['marker'] = tl.markerPosition
            edit_state['at_end'] = tl.markerPosition == tl.count
            edit_state['count'] = tl.count
            edit_state['cf'].timelineObject.rollTo(True)
            edit_preview(args.command.commandInputs)
        except Exception:
            log(traceback.format_exc())


def ensure_rolled(cf):
    """The edit dialog measures the boards as they are before this joint. Fusion can move the timeline back to the
    end while the dialog is open (seen after the first input change): roll back again when that happened."""
    tl = design().timeline
    if tl.markerPosition != cf.timelineObject.index:
        cf.timelineObject.rollTo(True)


def restore_marker():
    des = design()
    tl = des.timeline
    if 'marker' not in edit_state:
        return
    if edit_state['at_end']:
        tl.moveToEnd()
    else:
        tl.markerPosition = max(0, min(tl.count, edit_state['marker'] + tl.count - edit_state['count']))
    edit_state.pop('marker', None)


def edit_group(cf, exprs, over=None):
    boards = group_boards(cf)
    if any(b is None for b in boards):
        raise jc.JointError('The boards of this joint can no longer be found.')
    pidx = [tuple(p) for p in json.loads(cf.customNamedValues.value('pairs'))]
    over = clean_over(group_over(cf) if over is None else over, exprs)
    infos, _, ops = group_tools(boards, pidx, joint_specs(exprs, over, len(pidx)), True)
    same_keys = {j: sorted(d) for j, d in over.items()} == over_keys(cf)
    if (all(fparam(cf, pid) for pid in DEFAULT_EXPR) and same_keys
            and ops_key(ops) == cf.customNamedValues.value('ops')):
        for j, d in over.items():
            for k, e in d.items():
                q = fparam(cf, 'j%d_%s' % (j, k))
                if q.expression != e:
                    q.expression = e
        if len(infos) == 1 and cf.name.startswith(('NM Tabs ', 'NM M&T ')):   # keep a name the user typed
            try:
                cf.name = group_name(cf.parentComponent, boards, infos)
            except Exception:
                pass
        for pid, _, _, _ in PARAMS:
            p = fparam(cf, pid)
            if p.expression != exprs[pid]:
                p.expression = exprs[pid]
    else:                                       # other tool bodies -> rebuild in place
        comp = cf.parentComponent
        nv = cf.customNamedValues
        made = json.loads(nv.value('made')) if nv.isExistingValue('made') else None
        start = group_start(cf)
        cf.deleteMe()
        make_group(comp, boards, pidx, exprs, fixed=True, over=over, made=made, start=start)


class EditExecute(adsk.core.CommandEventHandler):
    def notify(self, args):
        clear_highlight()
        try:
            cf = edit_state['cf']
            exprs = read_inputs(args.command.commandInputs)
            if 'marker' in edit_state:
                ensure_rolled(cf)
            if is_group(cf):
                if 'eff' in edit_state:
                    sh = dict(edit_state['shared'], **{k: exprs[k] for k in SHARED_KEYS})
                    shared, over = split_box(sh, edit_state['eff'])
                    edit_group(cf, shared, over)
                else:
                    edit_group(cf, exprs)
                return
            A, B = board(cf, 'A'), board(cf, 'B')
            if not (A and B):
                raise jc.JointError('The boards of this joint can no longer be found.')
            info, tools = jc.build_tools(A, B, spec_from_exprs(exprs), True)
            keys = [k for k in TOOL_ORDER if tools[k]]
            complete = all(fparam(cf, pid) for pid in DEFAULT_EXPR)
            if complete and keys == cf.customNamedValues.value('tools').split(','):
                if cf.name.startswith(('NM Tabs ', 'NM M&T ')):      # keep a name the user typed
                    try:
                        cf.name = 'NM %s %s-%s' % (joint_kind(info), A.name, B.name)
                    except Exception:
                        pass
                for pid, _, _, _ in PARAMS:
                    p = fparam(cf, pid)
                    if p.expression != exprs[pid]:
                        p.expression = exprs[pid]
            else:                                   # other tool bodies, or an older joint -> rebuild in place
                comp = cf.parentComponent
                cf.deleteMe()
                make_joint(comp, A, B, exprs, fixed=True)
        except jc.JointError as e:
            ui.messageBox(str(e), 'NM Joint')
        except Exception:
            ui.messageBox('NM Joint edit failed:\n' + traceback.format_exc())
        finally:
            restore_marker()


class EditDestroy(adsk.core.CommandEventHandler):
    def notify(self, args):
        clear_highlight()
        try:
            restore_marker()
        except Exception:
            log(traceback.format_exc())


class EditCreated(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            clear_highlight()                      # a leftover from a dialog that ended oddly
            cf = adsk.fusion.CustomFeature.cast(ui.activeSelections.item(0).entity)
            edit_state['cf'] = cf
            edit_state['mode'] = cf.customNamedValues.value('mode')
            exprs = exprs_from_feature(cf)
            um = design().unitsManager
            edit_state['orig'] = dict(exprs)
            edit_state['orig_auto'] = {k: um.evaluateExpression(exprs[k], 'mm' if k != 'count' else '') <= 0 for k in AUTO_KEYS}
            edit_state['auto'] = dict(edit_state['orig_auto'])
            edit_state['shown'] = {}
            for k in BOX_ONLY:
                edit_state.pop(k, None)
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False      # starting another command = Cancel, not OK (an auto-OK mid-build crashed Fusion)
            cmd.setDialogInitialSize(430, 760) if edit_state['mode'] == 'box' else cmd.setDialogInitialSize(380, 560)
            if edit_state['mode'] == 'box':
                boards = group_boards(cf)
                nm_ = lambda i: boards[i].name if boards[i] else '?'
                pairs = [tuple(p) for p in json.loads(cf.customNamedValues.value('pairs'))]
                over = group_over(cf)
                eff = [{k: over.get(j, {}).get(k, exprs[k]) for k in JOINT_KEYS} for j in range(len(pairs))]
                edit_state.update(eff=eff, orig_eff=[dict(e) for e in eff], shared=dict(exprs), pairs=pairs,
                                  ticked=list(range(len(pairs))), pair_names=[(nm_(a), nm_(b)) for a, b in pairs])
                add_joint_list(cmd.commandInputs, boards, pairs)
                if eff:                             # the fields show the first ticked joint
                    exprs = dict(exprs, **eff[0])
                    edit_state['auto'] = auto_of(exprs)
            add_inputs(cmd.commandInputs, exprs, False)
            if edit_state['mode'] == 'box':
                cmd.commandInputs.itemById('info').text = 'Whole box: %s.' % ', '.join(b.name for b in boards if b)
            else:
                cmd.commandInputs.itemById('info').text = 'Mode: %s joint between %s and %s.' % (
                    edit_state['mode'], (board(cf, 'A') or cf).name, (board(cf, 'B') or cf).name)
            for ev, h in ((cmd.activate, EditActivate()), (cmd.execute, EditExecute()),
                          (cmd.destroy, EditDestroy()), (cmd.inputChanged, InputChanged()),
                          (cmd.executePreview, EditPreview())):
                ev.add(h)
                handlers.append(h)
        except Exception:
            ui.messageBox('NM Joint edit failed:\n' + traceback.format_exc())


# --- recompute (board changed size, or a parameter changed)
def broken_joints(des):
    """NM joints with an inner combine that failed (the joint itself still says healthy)."""
    bad = []
    for comp in des.allComponents:
        for f in comp.features.customFeatures:
            try:
                if f.definition.id != FEAT_ID:
                    continue
                for g in f.features:
                    if g.healthState == adsk.fusion.FeatureHealthStates.ErrorFeatureHealthState:
                        bad.append('%s/%s' % (f.name, g.name))
            except Exception:
                pass
    return bad


class Heal(adsk.core.CustomEventHandler):
    """Several joins into one board (a drawer bottom gets tabs on 4 sides): after a dimension change Fusion
    sometimes loses a later join's target body ('target body is lost'); a full recompute puts it right.
    Runs once after the joint computes, outside the compute event (Fusion doesn't allow it in there)."""
    def notify(self, args):
        heal['pending'] = False
        if heal['busy']:
            return
        try:
            des = design()
            bad = broken_joints(des) if des else []
            if not bad:
                return
            heal['busy'] = True
            try:
                des.computeAll()
            finally:
                heal['busy'] = False
            left = broken_joints(des)
            log('heal: %s -> compute all -> %s' % (bad, left or 'all fine'))
        except Exception:
            heal['busy'] = False
            log('heal failed:\n' + traceback.format_exc())


def ask_heal():
    if not heal['busy'] and not heal['pending']:
        heal['pending'] = True
        try:
            app.fireCustomEvent(HEAL_ID)
        except Exception:
            heal['pending'] = False


# Fusion only shows its own predefined message IDs in the timeline (Feature_Compute_Error = 'Compute Failed',
# API_COMPUTE_WARNING = 'This feature computed with warnings.'); any other ID shows 'UNDEFINED ERROR!' and marked
# a healthy joint red (20 Dec 2026, horseDryerStand). Our own text goes to the log; joint notes only to the log
# (the NM Joint dialogs show them).
ERR_ID = 'Feature_Compute_Error'


def compute_error(st, cf, text):
    log('  %s: %s' % (cf.name, text))
    try:
        st.addError(ERR_ID, '')
    except Exception:
        log('  could not mark %s:\n%s' % (cf.name, traceback.format_exc()))


def compute_notes(cf, notes):
    for n in sorted(set(notes)):
        log('  note %s: %s' % (cf.name, n))


# the joint's tool bodies changed in number / kind: the old geometry stays until the joint is rebuilt -> an error
# (red in the timeline), not a warning that is easy to miss
REBUILD_MSG = 'Geometry NOT updated: double-click the joint and press OK to rebuild.'


def compute_group(cf, st):
    boards = group_boards(cf)
    missing = [i for i, b in enumerate(boards) if b is None]
    if missing:
        log('  boards not found yet (%s), keeping built geometry' % missing)
        return
    pidx = [tuple(p) for p in json.loads(cf.customNamedValues.value('pairs'))]
    infos, _, ops = group_tools(boards, pidx, group_specs(cf, len(pidx)), True)
    if ops_key(ops) != cf.customNamedValues.value('ops'):
        compute_error(st, cf, REBUILD_MSG)
        return
    bf = next(adsk.fusion.BaseFeature.cast(f) for f in cf.features if adsk.fusion.BaseFeature.cast(f))
    bf.startEdit()
    try:
        olds = [bf.bodies.item(i) for i in range(bf.bodies.count)]
        for (_, _, tool), old in zip(ops, olds):
            bf.updateBody(old, tool)
    finally:
        bf.finishEdit()
    log('  %d joints, %d tool bodies updated' % (len(infos), len(ops)))
    compute_notes(cf, [n for info in infos for n in info['notes']])


def size_hint():
    """After a size change the boards no longer meet like before: most often a number typed without its unit."""
    return ('The boards no longer meet the way they did. Check the size you just changed: a number without a unit '
            'is read in that parameter\'s own unit (often mm), so type "20 in" for inches. Set it right and the joints follow again.')


class Compute(adsk.fusion.CustomFeatureEventHandler):
    def notify(self, args):
        log('compute event')
        try:
            args = adsk.fusion.CustomFeatureEventArgs.cast(args)
            st = args.computeStatus.statusMessages
            cf = args.customFeature
            log('compute ' + cf.name)
            if is_group(cf):
                compute_group(cf, st)
                ask_heal()
                return
            A, B = board(cf, 'A'), board(cf, 'B')
            if not (A and B):
                log('  boards not stored yet (first compute during add), keeping built geometry')
                return
            log('  boards %s %s vol %.3f %.3f' % (A.name, B.name, A.volume, B.volume))
            info, tools = jc.build_tools(A, B, spec_from_feature(cf), True)
            keys = [k for k in TOOL_ORDER if tools[k]]
            if keys != cf.customNamedValues.value('tools').split(','):
                compute_error(st, cf, REBUILD_MSG)
                return
            bf = next(adsk.fusion.BaseFeature.cast(f) for f in cf.features if adsk.fusion.BaseFeature.cast(f))
            bf.startEdit()
            try:
                olds = [bf.bodies.item(i) for i in range(bf.bodies.count)]
                for k, old in zip(keys, olds):
                    bf.updateBody(old, tools[k])
            finally:
                bf.finishEdit()
            compute_notes(cf, info['notes'])
            ask_heal()
        except jc.JointError as e:
            log('  joint error: %s' % e)
            compute_error(st, cf, '%s %s' % (e, size_hint()))
        except Exception:
            log('compute failed:\n' + traceback.format_exc())
            compute_error(st, cf, traceback.format_exc().strip().splitlines()[-1])


# ----------------------------------------------------------------------------------------------- add-in
def run(context):
    global definition
    try:
        defs = ui.commandDefinitions
        for cid in (CREATE_ID, EDIT_ID):
            old = defs.itemById(cid)
            if old:
                old.deleteMe()
        c = defs.addButtonDefinition(CREATE_ID, 'NM Joint',
                                     'Finger joints, tab & slot and mortise & tenon between boards, with dogbones for '
                                     'your CNC bit. Select 2 or more boards; every touching or overlapping pair gets a '
                                     'joint. Double-click a joint in the timeline to edit it.',
                                     os.path.join(HERE, 'resources', 'create'))
        h = CreateCreated(); c.commandCreated.add(h); handlers.append(h)
        e = defs.addButtonDefinition(EDIT_ID, 'Edit NM Joint', '', os.path.join(HERE, 'resources', 'edit'))
        h = EditCreated(); e.commandCreated.add(h); handlers.append(h)

        # the edit command must exist before it can be tied to the feature type
        definition = adsk.fusion.CustomFeatureDefinition.create(FEAT_ID, 'NM Joint', os.path.join(HERE, 'resources', 'joint'))
        if definition is None:
            raise RuntimeError('CustomFeatureDefinition.create returned nothing')
        definition.editCommandId = EDIT_ID
        h = Compute()
        definition.customFeatureCompute.add(h)
        handlers.append(h)

        try:
            app.unregisterCustomEvent(HEAL_ID)
        except Exception:
            pass
        ev = app.registerCustomEvent(HEAL_ID)
        h = Heal(); ev.add(h); handlers.append(h)

        panel = ui.allToolbarPanels.itemById(PANEL_ID)
        if panel and not panel.controls.itemById(CREATE_ID):
            ctl = panel.controls.addCommand(c)
            ctl.isPromoted = True
        for hname in ('nm_engrave', 'nmj_update', 'nm_tabs', 'nm_gcheck', 'nm_jobsheet', 'nm_assembly', 'nm_names', 'nm_fitlog'):   # helper modules: reload first, or Stop/Run keeps the old one in memory
            try:
                importlib.reload(importlib.import_module(hname))
            except Exception:
                log('%s failed to reload:\n%s' % (hname, traceback.format_exc()))
        for mname in ('nm_flat', 'nm_drawer', 'nm_smallbox', 'nm_offcutbox', 'nm_cabinet', 'nm_edit', 'nm_cutlist', 'nm_trace', 'nm_sheet', 'nm_fittest', 'nm_clone', 'nm_shaper', 'nm_check', 'nm_gcodecheck'):  # own modules; a failure there must not stop NM Joint
            try:
                mod = importlib.reload(importlib.import_module(mname))
                mod.register(sys.modules[__name__])
            except Exception:
                log('%s failed to start:\n%s' % (mname, traceback.format_exc()))
        log('started')
        try:                                    # "a newer version is out" notice (GitHub releases)
            import nmj_update
            nmj_update.start('NMJoinery', HERE, log)
        except Exception:
            log('update check:\n' + traceback.format_exc())
    except Exception:
        log('failed to start:\n' + traceback.format_exc())


def stop(context):
    try:
        panel = ui.allToolbarPanels.itemById(PANEL_ID)
        if panel:
            ctl = panel.controls.itemById(CREATE_ID)
            if ctl:
                ctl.deleteMe()
        for cid in (CREATE_ID, EDIT_ID):
            d = ui.commandDefinitions.itemById(cid)
            if d:
                d.deleteMe()
        app.unregisterCustomEvent(HEAL_ID)
    except Exception:
        log(traceback.format_exc())
    try:
        import nmj_update
        nmj_update.stop_('NMJoinery')
    except Exception:
        log(traceback.format_exc())
    for mname in ('nm_gcodecheck', 'nm_check', 'nm_shaper', 'nm_clone', 'nm_fittest', 'nm_sheet', 'nm_trace', 'nm_cutlist', 'nm_edit', 'nm_cabinet', 'nm_offcutbox', 'nm_smallbox', 'nm_drawer', 'nm_flat'):
        try:
            importlib.import_module(mname).unregister(sys.modules[__name__])
        except Exception:
            log(traceback.format_exc())
