# NM Joinery - "Box from Offcut" (clean-room, 16 Dec 2026): type the size of a piece of sheet stock (width x length,
# thickness) and it works out the BIGGEST small box that can be cut from it, in golden-ratio or square proportions,
# says clearly when the piece is too small for a reasonable box, and with OK builds that box with the NM Small Box
# engine (nm_edit.made('smallbox', ...): exactly as if the sizes were typed in NM Small Box, so Edit, Change
# Parameters, NM Lay Flat and NM Sheet Setup work on it as on any Small Box).
#
# Shapes (D = the long side, W = the short side, H = outside height):
#   Golden box   D : W : H = phi^2 : phi : 1
#   Golden tray  D : W : H = phi^3 : phi^2 : 1  (the same golden footprint, one golden step lower)
#   Square       W = D, H = W / phi
# Every board size comes from the engine's own formulas (nm_drawer.build / lid_boards, NM Small Box to_drawer): walls
# the full outside length (fingers interlock), the end walls under a sliding lid built lower ({lh}), a bottom between
# the walls with finger tabs = the full outside W x D, the sliding lid {w} long x {d} - 2{t} + 2{lgd} - 2{lsp} wide.
# The fit is what NM Lay Flat ("Nested on sheets", start on your pieces, Only my pieces) will do on the piece: its own
# packer (nm_flat.pack, then the harder search nm_flat.harder), its spacing / edge margin / turning as last used in its
# dialog (nm_flat_last.json), and its finger rule (nm_flat.finger_gap: 20 mm round a board with finger joints with a
# 1/4" bit, 2 x the bit + 6 mm with a bigger one; a finger board keeps max(that, the Spacing setting)). NM Sheet Setup's own
# minimum (bit + 1.5 mm between boards, nm_sheet.too_close) is kept as well.
# Sizes: the biggest scale that fits, tidy (1 mm, or 1/16 in with Units = inch): the long side steps a tidy unit at a
# time, W and H follow the ratio rounded DOWN; "biggest" = that step fits and the next one does not.
# Too small (RULES, tune them in nm_offcutbox_rules.json next to this file): inside width, inside height, fingers per
# corner, wood share of the outside volume, and NM Small Box's own check must pass.
# Later (not built): two boxes per piece. fit() already takes any list of boards, so two boxes = both board lists.
import adsk.core, adsk.fusion, os, sys, json, math, re, traceback

CMD_ID = 'nmjOffcutBox'
PANEL_ID = 'SolidCreatePanel'
AFTER = 'nmjSmallBox'                       # the button sits right after NM Small Box
VI = adsk.core.ValueInput.createByString
HERE = os.path.dirname(os.path.abspath(__file__))
LAST = os.path.join(HERE, 'nm_offcutbox_last.json')        # the dialog's last values (not shipped)
RULES_FILE = os.path.join(HERE, 'nm_offcutbox_rules.json')  # optional: your own "too small" limits (any of RULES)
MSG_EVENT = 'nmjOffcutBoxMsg'
QUIET = 1.0         # seconds without a key before the results follow

PHI = (1 + 5 ** 0.5) / 2
# (key, name, (W / D, H / D)): the short side and the height as a share of the long side
SHAPES = [('golden', 'Golden box', (1 / PHI, 1 / PHI ** 2)),
          ('tray', 'Golden tray', (1 / PHI, 1 / PHI ** 3)),
          ('square', 'Square', (1.0, 1 / PHI))]
SHAPE_NAMES = ['Golden box (D : W : H = 2.618 : 1.618 : 1)', 'Golden tray (4.236 : 2.618 : 1)',
               'Square (W = D, H = W / 1.618)', 'Best (most inside volume)']
BEST = 3
LIDS = ['No lid (open box)', 'Sliding lid']
PULLS = ['Finger pull slot', 'Scooped pull', 'No finger pull']
GE = 1.0            # mm: nm_drawer.build's {ge} (a butt lid's stop end / a grooved bottom stops this short)
TIDY = {0: 1.0, 1: 25.4 / 16}               # tidy size step: 1 mm, or 1/16 in
OFF_STEP = {0: 5.0, 1: 25.4 / 4}            # suggested offcut sizes: 5 mm, or 1/4 in

# "Too small" (user 16 Dec 2026). A box is flagged when any of these fails; NM Small Box's own check must pass too.
RULES = {
    'min_inside_w': 38.0,       # mm: inside width (the short side between the walls)
    'min_inside_h': 25.0,       # mm: inside height (bottom to the top of the walls, or to the underside of the lid)
    'min_fingers': 3,           # fingers per corner, as NM Box lays them out (the lowest corner)
    'max_wood': 0.72,           # wood share of the outside volume (1 - inside / outside); 0.70 until the user's 16 Dec
                                # decision (the 18 x 8 in golden box + lid came out at 71 %)
    'thin_stock': '6 mm',       # the thinner stock tried when a box is too small
}
# Lay Flat as it nests on your piece, when its own settings cannot be read (nm_flat.DEFAULTS: gap 20 mm, edge margin on
# your pieces 10 mm, no turning)
LF_FALLBACK = {'gap': 20.0, 'pmargin': 10.0, 'rotate': False}
SHEET_MIN = 1.5     # mm: NM Sheet Setup's too_close margin: boards at least the bit + this apart

DEFAULTS = {
    'name': 'Offcut box', 'units': 1, 'ow': '8 in', 'ol': '18 in', 't': '12 mm',
    'shape': BEST, 'joints': 0,
    'bottom': 1,        # NM Small Box BOTTOMS: 1 = between the 4 walls, finger tabs (user default 16 Dec)
    'relief': 1,        # NMJoinery RELIEF_NAMES: 1 = Dogbones (user default 16 Dec)
    'lid': 0, 'pull': 0,
    'bit': '', 'bitname': '', 'bitnom': '',     # '' = the first run: T2 from the library if it is there, else nmj_bit
}
TIPS = {
    'name': 'Name of the box; its parameters start with it (e.g. offcutbox_w).',
    'units': 'Units for the offcut and the box sizes. Box sizes are tidy: whole mm, or 1/16 in.',
    'ow': 'Width of your piece (the short way). Type any unit: 8 in, 203 mm.',
    'ol': 'Length of your piece (the long way). Type any unit.',
    't': 'Thickness of your piece = the boards of the box. Measure it: 1/2" Baltic birch is 12 mm.',
    'shape': 'Golden box: long side : width : height = 2.618 : 1.618 : 1. Golden tray: the same footprint, one golden '
             'step lower (height = width / 2.618). Square: width = length, height = width / 1.618. Best: the one with '
             'the most room inside that passes.',
    'joints': 'Finger joints cut by the CNC (default), or butt joints (glue, screws, dowels).',
    'bottom': 'Between the 4 walls (default): the bottom is finger-jointed into all four walls, a full W x D board. In '
              'a groove: it slides into a groove in the walls.',
    'relief': 'Inside corners of the finger notches: Dogbones (default) let the square fingers seat fully.',
    'lid': 'No lid, or a sliding lid in grooves near the top of the walls (NM Small Box sliding lid: through, along the '
           'long side, 6 mm deep grooves on 12 mm stock, 1/4" wood above them, slide gap 0.6 mm total, side play 0.3 mm '
           'per side).',
    'pull': 'The sliding lid\'s finger pull: the flat slot (NM Small Box default), the scooped thumb dish, or none.',
    'bitpick': 'The bit that cuts the box: it sizes the dogbones and grooves. Pick it from your tool library (its '
               'number and description stay with the box), or follow the document bit nmj_bit.',
    'bit_custom': 'Bit diameter: the library size, or what your caliper reads.',
}
FIX = [(r'^Offcut|piece', 'ow'), (r'^Board thickness|stock', 't'), (r'^Router bit', 'bit_custom')]

nm = None           # the NMJoinery module (register)
SB_MOD = D_MOD = F_MOD = EDIT_MOD = None     # tests: the modules to use (else the registered ones)
_cache = {}         # fit results: (boards, piece, spacing) -> (fits, layout)
_rcache = {}        # whole result tables: settings -> table
_scache = {}        # suggestions: (settings, shape, lid) -> lines
memo = {}
typing = [False]
pending = {}
dlg = [None]


def SB():
    return SB_MOD or sys.modules['nm_smallbox']


def DR():
    return D_MOD or sys.modules['nm_drawer']


def FL():
    return F_MOD or sys.modules['nm_flat']


def _mm(e):
    return nm.design().unitsManager.evaluateExpression(str(e), 'mm') * 10


def rules():
    """RULES with your own limits from nm_offcutbox_rules.json (any of its keys) on top."""
    r = dict(RULES)
    try:
        with open(RULES_FILE) as f:
            mine = json.load(f)
        r.update({k: type(RULES[k])(v) for k, v in mine.items() if k in RULES})
    except Exception:
        pass
    return r


def layflat(over=None):
    """How NM Lay Flat nests on your piece: {'gap', 'pmargin' (mm), 'rotate', 'finger_gap' (mm)} from its last dialog
    values (nm_flat_last.json; the edge margin on your pieces, else the sheet margin; the finger gap for its bit
    choice, nm_flat.finger_gap), over = test / caller values on top."""
    out = dict(LF_FALLBACK)
    try:
        o = FL().load_last()
        out['gap'] = _mm(o['gap'])
        out['pmargin'] = _mm(o.get('pmargin') or o['margin'])
        out['rotate'] = bool(o['rotate'])
        out['finger_gap'] = FL().finger_gap(FL().bit_of(o)) * 10
    except Exception:
        pass
    out.update(over or {})
    return out


# ---------------------------------------------------------------------------------------------- sizes in words
def tidy_step(s):
    return TIDY[int(s.get('units', 0))]


def tidy_down(x, step):
    return math.floor(x / step + 1e-6) * step


def size_text(x, inches):
    """A tidy size as dialog text: '152 mm' or '6.0625 in' (exact sixteenths)."""
    return DR().fmt(x, inches)


def dual(xs, inches=False):
    return SB().dual(xs, inches)


def fmt_vol(mm3, inches):
    """Inside volume: litres (cubic inches)."""
    L = mm3 / 1e6
    ci = mm3 / 25.4 ** 3
    a, b = '%.2f L' % L, '%.0f cu in' % ci
    return '%s (%s)' % ((b, a) if inches else (a, b))


# ---------------------------------------------------------------------------------------------- the box
def base_opts(s, t=None):
    """NM Small Box options for the dialog settings s (everything but the three outside sizes), on NM Small Box's own
    defaults: boards / bottom / lid groove = the stock, groove depth = half of it (the user's 1/3 to 1/2 rule; 6 mm
    on 12 mm), finger width 12 mm or the stock if thicker, the sliding lid with its defaults."""
    S = SB()
    t = t or s['t']
    tm = _mm(t)
    o = dict(S.DEFAULTS)
    o.update(name=s.get('name') or DEFAULTS['name'], units=int(s.get('units', 0)), t=t, bt=t, lw=t, vt=t,
             gd=DR().fmt(round(tm / 2, 1), False), fw=t if tm >= _mm(S.DEFAULTS['fw']) - 1e-6 else S.DEFAULTS['fw'],
             joints=int(s.get('joints', 0)), bottom=int(s.get('bottom', 1)), relief=int(s.get('relief', 1)),
             bit=s.get('bit') or 'nmj_bit', bitname=s.get('bitname', ''), bitnom=s.get('bitnom', ''),
             divs=False, engrave=False, flat=False, lidname=False)
    lid = int(s.get('lid', 0)) == 1
    pull = int(s.get('pull', 0))
    o.update(lid=lid, lidtype=2, lslide=0, ldir=0, lpull=lid and pull in (0, 1), lscoop=lid and pull == 1)
    return o


def box_opts(s, W, D, H, t=None):
    """The NM Small Box options for a box W (short) x D (long) x H, mm: the long side along X (its Width), so a
    sliding lid runs along the long side."""
    inches = int(s.get('units', 0)) == 1
    o = base_opts(s, t)
    o.update(w=size_text(D, inches), d=size_text(W, inches), h=size_text(H, inches))
    return o


def engine(o):
    """The sizes nm_drawer.build gives the box o (NM Small Box options), mm: its parameters' formulas."""
    S, Dr = SB(), DR()
    v = {k: _mm(o[k]) for k in ('w', 'd', 'h', 't', 'bt', 'gd', 'gh', 'lw', 'la', 'lgt', 'lsp')}
    do = S.to_drawer(o)
    e = dict(v, bit=Dr.bit_mm(o), low=Dr.lid_low(do), slide=Dr.lid_kind(do) == 'slide',
             lx=Dr.lid_x(do), butt=Dr.lid_butt(do), lgd=v['gd'], lt=v['t'])
    if e['slide']:                  # build: lg = lgt / 2, lgw = max(lw + 2 lg; bit), lz, lzb, lh
        lg = v['lgt'] / 2
        lgw = max(v['lw'] + 2 * lg, e['bit'])
        lz = v['h'] - v['la'] - lgw
        lzb = lz + lg + v['lw'] - v['t']
        e.update(lg=lg, lgw=lgw, lz=lz, lzb=lzb, lh=lzb - lg)
    e['zb'] = v['bt'] if int(o['bottom']) == 1 else v['gh'] + v['bt']     # top of the bottom board
    e['top'] = e['lzb'] if e['slide'] else v['h']                           # top of the room inside
    return e


def boards(o):
    """[(name, long side, short side, finger)] mm: each board's flat outline box as NM Lay Flat sees it (fingers
    included). finger = its outline is no plain rectangle (nm_flat.has_fingers): fingers, or chamfered / rounded
    corners (a grooved bottom, a butt lid); Lay Flat keeps FINGER_GAP round those."""
    e = engine(o)
    w, d, h, t = e['w'], e['d'], e['h'], e['t']
    fingers = int(o['joints']) == 0
    layout1 = e['slide'] and e['lx']            # build: a lid along X -> the sides sit between the front and back
    if fingers:
        L = {'Front': w, 'Back': w, 'Left': d, 'Right': d}
    elif layout1:
        L = {'Front': w, 'Back': w, 'Left': d - 2 * t, 'Right': d - 2 * t}
    else:
        L = {'Front': w - 2 * t, 'Back': w - 2 * t, 'Left': d, 'Right': d}
    out = []
    for n in ('Front', 'Back', 'Left', 'Right'):
        hh = e['lh'] if n in e['low'] else h
        out.append((n, L[n], hh, fingers))
    if int(o['bottom']) == 1:                   # between the walls: finger tabs through them = the outside size
        out.append(('Bottom', w, d, True) if fingers else ('Bottom', w - 2 * t, d - 2 * t, False))
    else:                                       # in a groove: {t} - {gd} + {ge} in from each side, corners chamfered
        g = 2 * t - 2 * e['gd'] + 2 * GE
        out.append(('Bottom', w - g, d - g, True))
    if e['slide']:
        across = (d if e['lx'] else w) - 2 * t + 2 * e['lgd'] - 2 * e['lsp']
        along = (w if e['lx'] else d) - ((t - e['lgd'] + GE) if e['butt'] else 0)
        out.append(('Lid', along, across, e['butt']))
    return [(n, max(a, b), min(a, b), f) for n, a, b, f in out]


def inside(o):
    """(inside width, inside length, inside height) mm."""
    e = engine(o)
    return e['d'] - 2 * e['t'], e['w'] - 2 * e['t'], e['top'] - e['zb']


# ---------------------------------------------------------------------------------------------- the fit (Lay Flat)
def fit(bds, L, W, lf, bit=6.35, keep=True):
    """Do the boards bds [(name, long, short, finger)] fit on a piece L x W mm the way NM Lay Flat nests them on your
    piece (Only my pieces)? Its own code: pack() first, the harder search when boards are left over. Returns
    (fits, layout [(name, x, y, dx, dy)] mm from the piece's corner, x along its length)."""
    F = FL()
    L, W = max(L, W), min(L, W)
    g_mm = max(lf['gap'], bit + SHEET_MIN)      # never under NM Sheet Setup's own minimum
    fg = F.FINGER_GAP if lf.get('finger_gap') is None else lf['finger_gap'] / 10    # cm, as Lay Flat for its bit
    key = (tuple((round(a, 3), round(b, 3), f) for _, a, b, f in bds), round(L, 3), round(W, 3), round(g_mm, 3),
           round(lf['pmargin'], 3), bool(lf['rotate']), round(fg, 4))
    if key in _cache:
        ok, lay = _cache[key]
        return ok, [(bds[i][0],) + p for i, p in enumerate(lay)] if ok else None
    gap, pm, turn = g_mm / 10, lf['pmargin'] / 10, bool(lf['rotate'])
    sizes = {i: (a / 10, b / 10) for i, (_, a, b, _) in enumerate(bds)}
    res = (False, None)
    if L / 10 > 2 * pm + 1e-9 and W / 10 > 2 * pm + 1e-9:
        U, V = L / 10 - 2 * pm, W / 10 - 2 * pm
        need = sum((a + gap) * (b + gap) for a, b in sizes.values())
        if need <= (U + gap) * (V + gap) + 1e-9:     # area bound: never a fit above it
            res = _layflat(F, bds, sizes, L / 10, W / 10, gap, pm, turn, fg)
    if keep:
        if len(_cache) > 20000:
            _cache.clear()
        _cache[key] = res
    ok, lay = res
    return ok, [(bds[i][0],) + p for i, p in enumerate(lay)] if ok else None


def _layflat(F, bds, sizes, L, W, gap, pm, turn, fg):
    """nm_flat.arrange for one piece of your own and one thickness, on rectangles (cm). fg = nm_flat.FINGER_GAP
    (room round a finger board; nm_flat.harder reads its own FINGER_GAP only through dd / D, passed here). Returns
    (fits, layout per board (x, y, dx, dy) mm)."""
    dd = {i: fg - gap for i, b in enumerate(bds) if b[3]} if gap < fg - F.EPS else {}
    parts = [(i, a + gap + 2 * dd[i], b + gap + 2 * dd[i]) if i in dd else (i, a + gap, b + gap)
             for i, (a, b) in sorted(sizes.items())]
    D = fg - gap if dd else 0.0
    ins = {i: D for i in sizes if i not in dd} if D else None
    st = {'name': 'offcut', 'L': L, 'W': W, 'blocks': [], 't': 0.0, 'z0': 0.0, 'ang': 0.0, 'ox': 0.0, 'oy': 0.0,
          'free': L * W}
    fb = F.piece_bin(st, False, False, pm, gap, D)
    if dd:                          # arrange: never too big only because of the finger room: plain spacing
        fits = lambda pw, ph: (pw <= fb.L + F.EPS and ph <= fb.W + F.EPS) or (
            turn and ph <= fb.L + F.EPS and pw <= fb.W + F.EPS)
        for k, (i, a, b) in enumerate(parts):
            if i in dd and not fits(a, b) and fits(sizes[i][0] + gap, sizes[i][1] + gap):
                parts[k] = (i, sizes[i][0] + gap, sizes[i][1] + gap)
                del dd[i]
    bins, left = F.pack(parts, [], None, turn, None, [fb], ins)
    if left:                        # arrange: the harder search on your piece (Only my pieces: 60 % of the steps)
        sub = F._Budget(int(F.FIT_STEPS * 0.6))
        bins, left, _ = F.harder([fb], bins, left, sizes, dd, D, gap, turn, sub, True, None)
    if left:
        return False, None
    mine = [b for b in bins if b.key == 'mine']
    if not mine:
        return False, None
    mp = pm - D                     # arrange: where the packer's frame starts on your piece
    lay = {}
    for pid, px, py, r in mine[0].placed:
        if pid in dd:
            px, py = px + dd[pid], py + dd[pid]
        a, b = sizes[pid]
        du, dv = (b, a) if r else (a, b)
        lay[pid] = ((mp + px) * 10, (mp + py) * 10, du * 10, dv * 10)
    if len(lay) != len(bds):
        return False, None
    return True, [lay[i] for i in range(len(bds))]


# ---------------------------------------------------------------------------------------------- the search
def family(shape, k, step):
    """The box of shape index shape whose long side is k tidy steps: (W, D, H) mm, W and H rounded down."""
    rw, rh = SHAPES[shape][2]
    D = k * step
    return tidy_down(D * rw, step), D, tidy_down(D * rh, step)


def piece(s):
    a, b = _mm(s['ow']), _mm(s['ol'])
    return max(a, b), min(a, b)


def _fits_k(s, shape, k, lf, t=None, piece_LW=None):
    W, D, H = family(shape, k, tidy_step(s))
    if W <= 0 or H <= 0:
        return False, None, None
    o = box_opts(s, W, D, H, t)
    L, Wp = piece_LW or piece(s)
    ok, lay = fit(boards(o), L, Wp, lf, DR().bit_mm(o))
    return ok, lay, o


def biggest_k(s, shape, lf, t=None, piece_LW=None):
    """The largest k (long side in tidy steps) whose box fits; 0 = none. Bisection (bigger boxes fit worse), then
    a few steps up to be sure (a greedy packer is not strictly monotone)."""
    L, Wp = piece_LW or piece(s)
    step = tidy_step(s)
    hi = int(L / step) + 1
    lo = 0
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if _fits_k(s, shape, mid, lf, t, piece_LW)[0]:
            lo = mid
        else:
            hi = mid
    k = lo
    for j in range(k + 1, k + 4):
        if _fits_k(s, shape, j, lf, t, piece_LW)[0]:
            k = j
    return k


def problems(o, r=None):
    """Why the box o is too small, in words (empty = a reasonable box): the RULES, then NM Small Box's own check."""
    r = r or rules()
    S = SB()
    iw, il, ih = inside(o)
    w, d, h = (_mm(o[k]) for k in ('w', 'd', 'h'))
    inches = int(o.get('units', 0)) == 1
    out = []
    if iw < r['min_inside_w'] - 1e-6:
        out.append('inside width %s, less than %s' % (dual(iw, inches), dual(r['min_inside_w'], inches)))
    if ih < r['min_inside_h'] - 1e-6:
        out.append('inside height %s%s, less than %s' % (dual(max(ih, 0), inches),
                                                         ' (under the lid)' if o['lid'] else '',
                                                         dual(r['min_inside_h'], inches)))
    fp = [p for p in S.finger_plan(o) if p[0] == 'corner']
    if fp and min(p[2] for p in fp) < r['min_fingers']:
        out.append('%d fingers per corner, less than %d' % (min(p[2] for p in fp), r['min_fingers']))
    wood = 1 - max(iw, 0) * max(il, 0) * max(ih, 0) / (w * d * h)
    if wood > r['max_wood'] + 1e-9:
        out.append('wood is %d %% of the box, more than %d %%' % (round(100 * wood), round(100 * r['max_wood'])))
    bad = sb_check(o)
    if bad and not out:             # the rules above say it in fewer words when they fail too
        out.append('NM Small Box: ' + bad[0])
    return out


def sb_check(o):
    """NM Small Box's own check of the box (what its dialog would say; empty = OK on)."""
    try:
        return SB().check(o)
    except Exception:
        return ['NM Small Box could not check it:\n' + traceback.format_exc()]


def result(s, shape, lid, lf=None, t=None, piece_LW=None):
    """The biggest box of shape (index) with lid (0 / 1) on the offcut s: a dict with the sizes (mm), its NM Small
    Box options 'o', 'ok', 'why' (too-small reasons), the boards and their layout on the piece."""
    lf = lf or layflat()
    s2 = dict(s, lid=lid)
    k = biggest_k(s2, shape, lf, t, piece_LW)
    out = {'shape': shape, 'lid': lid, 'k': k, 't': _mm(t or s['t']), 'piece': piece_LW or piece(s)}
    if not k:
        L, W = out['piece']
        out.update(ok=False, W=None, why=['nothing fits: even the smallest box does not fit on %s with %s edge '
                                          'margin and %s spacing' % (dual([W, L], int(s.get('units', 0)) == 1),
                                                                    dual(lf['pmargin']), dual(lf['gap']))])
        return out
    ok, lay, o = _fits_k(s2, shape, k, lf, t, piece_LW)
    W, D, H = family(shape, k, tidy_step(s2))
    iw, il, ih = inside(o)
    why = problems(o)
    fp = [p for p in SB().finger_plan(o) if p[0] == 'corner']
    out.update(W=W, D=D, H=H, o=o, iw=iw, il=il, ih=ih, vol=max(iw, 0) * max(il, 0) * max(ih, 0),
               wood=1 - max(iw, 0) * max(il, 0) * max(ih, 0) / (W * D * H),
               fingers=min(p[2] for p in fp) if fp else 0, boards=boards(o), layout=lay, ok=not why, why=why)
    return out


def _skey(s, lf):
    return json.dumps([s.get(k) for k in ('ow', 'ol', 't', 'units', 'joints', 'bottom', 'relief', 'pull', 'bit')] +
                      [lf['gap'], lf['pmargin'], lf['rotate'], lf.get('finger_gap')], sort_keys=True)


def table(s, lf=None):
    """All six results (3 shapes x no lid / sliding lid) and the chosen one: {'rows': {(shape, lid): result},
    'pick': the result for the dialog's shape and lid (Best = the most inside volume that passes), 'lf'}."""
    lf = lf or layflat()
    key = _skey(s, lf)
    if key in _rcache:
        rows = _rcache[key]
    else:
        rows = {(i, lid): result(s, i, lid, lf) for i in range(len(SHAPES)) for lid in (0, 1)}
        if len(_rcache) > 50:
            _rcache.clear()
        _rcache[key] = rows
    lid = int(s.get('lid', 0))
    sh = int(s.get('shape', BEST))
    if sh == BEST:
        cand = [rows[(i, lid)] for i in range(len(SHAPES))]
        good = [r for r in cand if r['ok']]
        pick = max(good or [r for r in cand if r.get('W')] or cand, key=lambda r: r.get('vol', 0))
    else:
        pick = rows[(sh, lid)]
    return {'rows': rows, 'pick': pick, 'lf': lf}


# ---------------------------------------------------------------------------------------------- too small: what works
def smallest_ok_k(s, shape, lid, t=None):
    """The smallest long side (tidy steps) of the shape that passes the rules (no fit asked); None = none up to 2 m."""
    s2 = dict(s, lid=lid)
    step = tidy_step(s2)
    passes = lambda k: not problems(box_opts(s2, *family(shape, k, step), t=t))
    hi = max(1, int(100 / step))
    while not passes(hi):
        hi *= 2
        if hi * step > 2000:
            return None
    lo = 0
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if family(shape, mid, step)[0] > 0 and family(shape, mid, step)[2] > 0 and passes(mid):
            hi = mid
        else:
            lo = mid
    return hi


def smallest_offcut(s, shape, lid, lf=None):
    """The smallest offcut (tidy: 5 mm or 1/4 in) that the chosen shape passes on: (W, L) mm, or None. The smallest
    passing box must fit: tried keeping the length (wider), keeping the width (longer), and both in proportion; the
    smallest area wins."""
    lf = lf or layflat()
    k = smallest_ok_k(s, shape, lid)
    if k is None:
        return None
    s2 = dict(s, lid=lid)
    o = box_opts(s2, *family(shape, k, tidy_step(s2)))
    bds, bit = boards(o), DR().bit_mm(o)
    L0, W0 = piece(s)
    st = OFF_STEP[int(s.get('units', 0))]
    up = lambda x: math.ceil(x / st - 1e-6) * st
    ok = lambda W, L: fit(bds, L, W, lf, bit)[0]

    def least(f, n_max=400):
        """The smallest n (in steps) with f(n) True, assuming bigger always fits; None = not up to n_max."""
        if not f(n_max):
            return None
        lo, hi = 0, n_max
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if f(mid):
                hi = mid
            else:
                lo = mid
        return hi
    cands = []
    n = least(lambda n: ok(up(W0) + n * st, up(L0)))                    # keep the length, wider
    if n is not None:
        cands.append((up(W0) + n * st, up(L0)))
    n = least(lambda n: ok(up(W0), up(L0) + n * st))                    # keep the width, longer
    if n is not None:
        cands.append((up(W0), up(L0) + n * st))
    n = least(lambda n: ok(up(W0 * (1 + n / 100.0)), up(L0 * (1 + n / 100.0))))   # both, 1 % at a time
    if n is not None:
        cands.append((up(W0 * (1 + n / 100.0)), up(L0 * (1 + n / 100.0))))
    cands = [(min(a, b), max(a, b)) for a, b in cands]
    return min(cands, key=lambda c: (c[0] * c[1], c)) if cands else None


def suggestions(s, res, lf=None):
    """What works when the chosen box is too small, in words: drop the lid / thinner stock / a bigger offcut."""
    lf = lf or layflat()
    inches = int(s.get('units', 0)) == 1
    out = []
    shape, lid = res['shape'], res['lid']
    name = SHAPES[shape][1].lower()
    if lid:
        r0 = result(s, shape, 0, lf)
        out.append('Without the lid: %s' % row_text(r0, inches, short=True))
    thin = rules()['thin_stock']
    if abs(_mm(thin) - res['t']) > 0.05:
        r6 = result(s, shape, lid, lf, t=thin)
        out.append('On %s stock: %s' % (dual(_mm(thin)), row_text(r6, inches, short=True)))
    oc = smallest_offcut(s, shape, lid, lf)
    if oc:
        out.append('A %s%s passes from an offcut of %s' % (name, ' with a sliding lid' if lid else '',
                                                           dual(list(oc), inches)))
    else:
        out.append('No offcut up to 2 m makes a %s pass these rules' % name)
    return out


# ---------------------------------------------------------------------------------------------- words
def row_text(r, inches, short=False):
    if not r.get('W'):
        return 'too small: ' + r['why'][0]
    txt = '%s, inside %s, %d %% wood, %d fingers per corner' % (
        dual([r['W'], r['D'], r['H']], inches), fmt_vol(r['vol'], inches), round(100 * r['wood']), r['fingers'])
    if short:
        txt = '%s, inside %s' % (dual([r['W'], r['D'], r['H']], inches), fmt_vol(r['vol'], inches))
    if r['ok']:
        return txt + ', OK'
    return txt + ', too small: ' + '; '.join(r['why'])


def table_html(tb, s):
    inches = int(s.get('units', 0)) == 1
    lines = []
    pick = tb['pick']
    for i in range(len(SHAPES)):
        for lid in (0, 1):
            r = tb['rows'][(i, lid)]
            name = '%s, %s' % (SHAPES[i][1], 'sliding lid' if lid else 'open')
            colour = '#7bd88f' if r['ok'] else '#ff6b6b'
            mark = '&#9654; ' if r is pick else ''
            lines.append('%s<b>%s</b>: <span style="color:%s">%s</span>' % (mark, name, colour, row_text(r, inches)))
    lf = tb['lf']
    fgm = lf_finger(lf)
    used = max(lf['gap'], fgm)
    lines.append('W x D x H outside (W = the short side). Fit as NM Lay Flat nests on your piece: %s between the boards '
                 '(Spacing %s, finger boards at least %s), %s edge margin, turning %s.' % (
                     dual(used), dual(lf['gap']), dual(fgm), dual(lf['pmargin']), 'on' if lf['rotate'] else 'off'))
    if lf['gap'] > fgm + 0.05:
        lines.append('<span style="color:#e6c14a">Lay Flat Spacing is %s (the sizes above use it): set it to %s in NM '
                     'Lay Flat and these boxes can be bigger; finger boards need only %s.</span>'
                     % (dual(lf['gap']), dual(fgm), dual(fgm)))
    return '<br>'.join(lines)


def lf_finger(lf):
    """mm round a finger board, as Lay Flat for its bit (nm_flat.finger_gap)."""
    return lf['finger_gap'] if lf.get('finger_gap') is not None else FL().FINGER_GAP * 10


def build_line(r, s):
    inches = int(s.get('units', 0)) == 1
    lid = ' + sliding lid %s' % dual([b[1] for b in r['boards'] if b[0] == 'Lid'] +
                                     [b[2] for b in r['boards'] if b[0] == 'Lid'], inches) if r['lid'] else ''
    return 'OK builds: %s %s%s (NM Small Box, Edit works on it). Then NM Sheet Stock %s, NM Lay Flat nested on it ' \
           '(Only my pieces), NM Sheet Setup.' % (SHAPES[r['shape']][1], dual([r['W'], r['D'], r['H']], inches), lid,
                                                  dual([r['piece'][1], r['piece'][0]], inches))


# ---------------------------------------------------------------------------------------------- settings
def load_last():
    try:
        with open(LAST) as f:
            raw = json.load(f)
        d = dict(DEFAULTS)
        d.update({k: v for k, v in raw.items() if k in DEFAULTS})
        return d
    except Exception:
        d = dict(DEFAULTS)
        try:                                    # first run: NM Small Box's Units choice
            d['units'] = int(SB().load_last()['units'])
        except Exception:
            pass
        return d


def save_last(s):
    try:
        with open(LAST, 'w') as f:
            json.dump({k: s[k] for k in DEFAULTS if k in s}, f, indent=1)
    except Exception:
        pass


# ---------------------------------------------------------------------------------------------- dialog
def _tip(inp):
    inp.tooltip = TIPS.get(inp.id, '')
    return inp


def _dd(c, iid, label, names, sel):
    dd = _tip(c.addDropDownCommandInput(iid, label, adsk.core.DropDownStyles.TextListDropDownStyle))
    for i, n in enumerate(names):
        dd.listItems.add(n, i == int(sel))
    return dd


def _ins(inputs):
    return SB()._ins(inputs)


DIALOG_SIZE, DIALOG_MIN = (460, 720), (420, 480)
SIZES = ('ow', 'ol')            # follow the Units choice


def add_inputs(inputs, s):
    D = DR()
    memo.clear()
    c = inputs.addGroupCommandInput('g_piece', 'Offcut').children
    _tip(c.addStringValueInput('name', 'Name', s['name']))
    _tip(D._dropdown(c, 'units', 'Units', D.UNITS, int(s['units'])))
    for k, label in (('ow', 'Width'), ('ol', 'Length'), ('t', 'Thickness')):
        _tip(c.addValueInput(k, label, 'mm', VI(s[k])))
    c = inputs.addGroupCommandInput('g_box', 'Box').children
    _dd(c, 'shape', 'Shape', SHAPE_NAMES, s['shape'])
    _dd(c, 'joints', 'Joints', SB().JOINTS, s['joints'])
    _dd(c, 'bottom', 'Bottom', SB().BOTTOMS, s['bottom'])
    _dd(c, 'relief', 'Corners', nm.RELIEF_NAMES, s['relief'])
    _dd(c, 'lid', 'Lid', LIDS, s['lid'])
    _dd(c, 'pull', 'Finger pull', PULLS, s['pull'])
    o = {'bit': s.get('bit') or 'nmj_bit', 'bitname': s.get('bitname', ''), 'bitnom': s.get('bitnom', '')}
    D.add_bit(c, o)
    if not s.get('bit'):                        # first run: T2 (the user's compression bit) if the library has it
        k = next((i for i, (_, n, _) in enumerate(D._tools) if n == 2), None)
        if k is not None:
            c.itemById('bitpick').listItems.item(k + 1).isSelected = True
            c.itemById('bit_custom').expression = D.fmt(D._tools[k][0] * 10, False)
    for k in ('bitpick', 'bit_custom'):
        _tip(c.itemById(k))
    e = inputs.addTextBoxCommandInput('err', '', '', 2, True)
    e.isFullWidth = True
    e.isVisible = False
    m = inputs.addTextBoxCommandInput('res', '', '', 12, True)
    m.isFullWidth = True
    inputs = _ins(inputs)
    dlg[0] = inputs
    typing[0] = False
    pending.pop('msg', None)
    D.to_units(inputs, SIZES, memo)
    try:
        inputs.itemById('t').unitType = 'mm'
    except Exception:
        pass
    show(inputs)


def show(inputs):
    it = _ins(inputs).itemById
    lid = it('lid').selectedItem.index == 1
    SB()._vis(it('pull'), lid)
    SB()._vis(it('relief'), it('joints').selectedItem.index == 0)
    bp = it('bitpick')
    SB()._vis(it('bit_custom'), bool(bp.selectedItem) and bp.selectedItem.index > 0)


def read(inputs):
    D = DR()
    inputs = _ins(inputs)
    it = inputs.itemById
    s = {'name': it('name').value.strip() or DEFAULTS['name'], 'units': 1 if D.inch(inputs) else 0}
    for k in SIZES:
        s[k] = D.dexpr(inputs, k)
    s['t'] = SB().sexpr(inputs, 't')
    for k in ('shape', 'joints', 'bottom', 'relief', 'lid', 'pull'):
        s[k] = it(k).selectedItem.index
    s['bit'], s['bitname'], s['bitnom'] = D.bit_choice(it)
    return s


def input_problem(s):
    """A size that cannot be right, in words (None = fine)."""
    L, W = piece(s)
    t = _mm(s['t'])
    if W <= 0 or L <= 0:
        return 'Offcut width and length must be more than 0.'
    if not 3 <= t <= 40:
        return 'Board thickness: %s is outside 3 to 40 mm.' % dual(t)
    return None


def show_msgs(inputs, s, tb, bad):
    inputs = _ins(inputs)
    err, res = inputs.itemById('err'), inputs.itemById('res')
    if res is None:
        return
    html = ''
    if bad:
        html = '<span style="color:#ff6b6b"><b>OK is off:</b> %s' % bad
        for pat, k in FIX:
            if re.search(pat, bad):
                inp = inputs.itemById(k)
                html += '<br><b>Fix:</b> %s' % getattr(inp, 'name', k)
                break
        html += '</span>'
    SB()._text(err, html)
    SB()._vis(err, bool(bad))
    lines = []
    if tb is not None:
        lines.append(table_html(tb, s))
        r = tb['pick']
        if r['ok']:
            lines.append('<span style="color:#7bd88f">%s</span>' % build_line(r, s))
        else:
            try:
                k = (_skey(s, tb['lf']), r['shape'], r['lid'])
                if k not in _scache:
                    if len(_scache) > 50:
                        _scache.clear()
                    _scache[k] = suggestions(s, r, tb['lf'])
                lines += ['<span style="color:#e6c14a">Try: %s</span>' % x for x in _scache[k]]
            except Exception:
                nm.log('box from offcut: suggestions failed:\n' + traceback.format_exc())
    SB()._text(res, '<br>'.join(lines))


def evaluate(inputs):
    """(settings, table, problem text): the problem keeps OK off."""
    s = read(inputs)
    bad = input_problem(s)
    if bad:
        return s, None, bad
    tb = table(s)
    r = tb['pick']
    if not r['ok']:
        bad = 'The %s%s is too small: %s.' % (SHAPES[r['shape']][1].lower(), ' with a sliding lid' if r['lid'] else '',
                                              r['why'][0])
    return s, tb, bad


def _find_full(args):
    for get in (lambda: args.firingEvent.sender.commandInputs, lambda: args.inputs.command.commandInputs,
                lambda: dlg[0], lambda: args.inputs):
        try:
            ins = get()
            if ins is not None and _ins(ins).itemById('res') is not None:
                return ins
        except Exception:
            pass
    return getattr(args, 'inputs', None)


def later(inputs):
    import threading
    pending['msg'] = inputs
    t = pending.get('timer')
    if t:
        t.cancel()

    def fire():
        try:
            nm.app.fireCustomEvent(MSG_EVENT, '')
        except Exception:
            pending['fail'] = traceback.format_exc()
    t = threading.Timer(QUIET, fire)
    t.daemon = True
    pending['timer'] = t
    t.start()


class MsgLater(adsk.core.CustomEventHandler):
    def notify(self, args):
        try:
            ins = pending.pop('msg', None)
            if ins is not None:
                s, tb, bad = evaluate(ins)
                show_msgs(ins, s, tb, bad)
        except Exception:
            nm.log('box from offcut: results failed:\n' + traceback.format_exc())


class Changed(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        try:
            D = DR()
            inputs = _ins(_find_full(args))
            iid = args.input.id
            typing[0] = args.input.objectType in (adsk.core.ValueCommandInput.classType(),
                                                  adsk.core.StringValueCommandInput.classType())
            if iid == 'units':
                D.to_units(inputs, SIZES, memo)
            elif iid == 'bitpick':
                k = args.input.selectedItem.index if args.input.selectedItem else 0
                if 1 <= k <= len(D._tools):
                    inputs.itemById('bit_custom').expression = D.fmt(D._tools[k - 1][0] * 10, False)
            show(inputs)
        except Exception:
            nm.log('box from offcut dialog:\n' + traceback.format_exc())


class Validate(adsk.core.ValidateInputsEventHandler):
    def notify(self, args):
        inputs = _ins(_find_full(args))
        try:
            s, tb, bad = evaluate(inputs)
        except Exception:
            s, tb, bad = None, None, 'a value is not a valid size (use e.g. 8 in or 203 mm).'
        args.areInputsValid = not bad
        try:
            if typing[0] and pending.get('ok'):
                later(inputs)
            else:
                pending.pop('msg', None)
                show_msgs(inputs, s, tb, bad)
        except Exception:
            nm.log('box from offcut: messages:\n' + traceback.format_exc())


class Execute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            s, tb, bad = evaluate(args.command.commandInputs)
            if bad:
                nm.ui.messageBox(bad, 'Box from Offcut')
                return
            save_last(s)
            r = tb['pick']
            ed = EDIT_MOD or sys.modules['nm_edit']
            ed.made('smallbox', r['o'])             # NM Small Box builds it + its Edit item
            nm.log('box from offcut: %s %s on %s' % (SHAPES[r['shape']][1], row_text(r, False), dual(list(r['piece']))))
        except Exception:
            nm.log('box from offcut failed:\n' + traceback.format_exc())
            nm.ui.messageBox('Box from Offcut failed:\n' + traceback.format_exc())


class Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False
            cmd.setDialogInitialSize(*DIALOG_SIZE)
            cmd.setDialogMinimumSize(*DIALOG_MIN)
            add_inputs(cmd.commandInputs, load_last())
            for ev, h in ((cmd.execute, Execute()), (cmd.inputChanged, Changed()), (cmd.validateInputs, Validate())):
                ev.add(h)
                nm.handlers.append(h)
        except Exception:
            nm.ui.messageBox('Box from Offcut failed:\n' + traceback.format_exc())


def register(mod):
    global nm
    nm = mod
    defs = nm.ui.commandDefinitions
    old = defs.itemById(CMD_ID)
    if old:
        old.deleteMe()
    c = defs.addButtonDefinition(CMD_ID, 'Box from Offcut',
                                 'Type the size of a piece of sheet stock: it works out the biggest small box (golden '
                                 'box, golden tray or square, open or with a sliding lid) that NM Lay Flat can nest on '
                                 'it, says when the piece is too small, and OK builds it with NM Small Box.',
                                 os.path.join(HERE, 'resources', 'create'))
    h = Created()
    c.commandCreated.add(h)
    nm.handlers.append(h)
    panel = nm.ui.allToolbarPanels.itemById(PANEL_ID)
    if panel and not panel.controls.itemById(CMD_ID):
        try:
            panel.controls.addCommand(c, AFTER, False)      # right after NM Small Box
        except Exception:
            panel.controls.addCommand(c)
    try:
        try:
            nm.app.unregisterCustomEvent(MSG_EVENT)
        except Exception:
            pass
        ev = nm.app.registerCustomEvent(MSG_EVENT)
        h = MsgLater()
        ev.add(h)
        nm.handlers.append(h)
        pending['ok'] = True
    except Exception:
        nm.log('box from offcut message event:\n' + traceback.format_exc())


def unregister(mod):
    ui = mod.ui
    panel = ui.allToolbarPanels.itemById(PANEL_ID)
    if panel and panel.controls.itemById(CMD_ID):
        panel.controls.itemById(CMD_ID).deleteMe()
    d = ui.commandDefinitions.itemById(CMD_ID)
    if d:
        d.deleteMe()
    try:
        t = pending.pop('timer', None)
        if t:
            t.cancel()
        pending.pop('ok', None)
        mod.app.unregisterCustomEvent(MSG_EVENT)
    except Exception:
        pass
