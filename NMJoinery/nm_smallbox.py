# NM Joinery - "NM Small Box": a short dialog for a quick small box (clean-room, 13 Dec 2026).
# It is NM Drawer underneath: the dialog values plus NM Drawer's defaults for everything else go to nm_drawer.build,
# so the joints, glue gap, grooves, user parameters (Change Parameters resizes it), Engrave names, Lay Flat and
# NM Sheet Setup work exactly as for a drawer. Lids (finger joint / straight / sliding) are in the engine
# (nm_drawer.lid_boards). NM Drawer's own defaults, last settings and presets are not touched: the Small Box keeps
# its own last settings in nm_smallbox_last.json. Edit: the timeline item "NM Small Box <name>" (nm_edit, kind
# 'smallbox') opens this dialog again.
import adsk.core, adsk.fusion, os, sys, json, re, math, traceback

CMD_ID = 'nmjSmallBox'
PANEL_ID = 'SolidCreatePanel'
VI = adsk.core.ValueInput.createByString
HERE = os.path.dirname(os.path.abspath(__file__))
LAST = os.path.join(HERE, 'nm_smallbox_last.json')
MSG_EVENT = 'nmjSmallBoxMsg'
QUIET = 1.5         # seconds without a key before the message lines follow (each new text moves the typing cursor)

JOINTS = ['Finger joints (CNC)', 'Butt (glue, screws, dowels)']
BOTTOMS = ['In a groove', 'Between the 4 walls (finger tabs)']
LIDTYPES = ['Finger joint (closed box)', 'Straight (lifts off)', 'Sliding']
SLIDES = ['Through (pulls out at either end)', 'Butt (stops at the far wall)']
LDIRS = ['Along the long side', 'Along the short side']
MIN_FINGER = 1.5    # mm: a finger / its notch at least the bit + this (room for the bit + the dogbones)

# 12 mm = 1/2" Baltic birch (the user's small pieces, e.g. 16.5 x 16.5 in and 16 x 4 in). Groove / dado depth 6 mm =
# half the board (user rule: 1/3 to 1/2). Sliding lid: groove = the lid thickness, 1/4" wall above it.
DEFAULTS = {
    'name': 'Small box', 'units': 0, 'w': '152 mm', 'd': '102 mm', 'h': '76 mm', 't': '12 mm', 'joints': 0,
    'fw': '12 mm',          # finger width ~ the board (NM Drawer: 2 x the board): 7 fingers on a 76 mm corner
    'jg': '0.3 mm',         # glue gap PER SIDE (<name>_jg), as NM Drawer / Cabinet: 0.3 mm = 0.6 mm total play (fit
                            # test 1 Dec). 15 Dec the field was a TOTAL ('jgt', jg = half): the user typed 0.25 meaning
                            # per side, got 0.125 and very tight fingers; per side again since 16 Dec (upgrade converts)
    'bit': 'nmj_bit', 'bitname': '', 'bitnom': '',
    'bottom': 0, 'bt': '12 mm', 'gd': '6 mm',
    'divs': False, 'div_lr': 1, 'div_fb': 0, 'vt': '12 mm',
    'lid': False, 'lidtype': 0, 'lw': '12 mm', 'la': '6.35 mm', 'lslide': 0, 'ldir': 0,
    'lgt': '0.6 mm',        # slide gap, TOTAL play in the groove (half above, half below the lid edge)
    'lsp': '0.3 mm',        # sliding lid side play PER SIDE, lid edge to groove bottom (16 Dec; was {ge} = 1 mm: too loose)
    'lpull': True, 'lpw': '20 mm',  # sliding lid: finger pull slot in its top at the pull end, this wide
    'lscoop': False,        # finger pull as a smooth scooped dish instead of the flat slot (16 Dec; off = as before)
    'lsl': '38 mm',         # scooped pull: its length along the slide
    'lround': True,         # butt sliding lid: stop corners rounded (14 Dec; was a chamfer), clearing the same
    'engrave': False, 'flat': False,
    'lidname': False,       # Engrave names: the lid too (user 14 Dec: optional, off; a lid with a finger pull: never)
    # not in the dialog (NM Drawer's values; the parameters are there to change later)
    'gh': '10 mm', 'vdrop': '10 mm', 'relief': 1, 'fr': 2.0,
}
BOX = ('w', 'd', 'h')       # the outside sizes: they follow the Units choice
SHOWN = BOX + ('t', 'fw', 'jg', 'bt', 'gd', 'vt', 'lw', 'la', 'lgt', 'lsp', 'lpw', 'lsl')   # size inputs; the rest stay as typed (mm)
HIDDEN = ('gh', 'vdrop', 'relief', 'fr')                         # kept from the loaded values
VALUE_KEYS = SHOWN + ('gh', 'vdrop')     # nm_edit.current: read back from <pre>key
FLAGS = {'divs': 'g_divs', 'lid': 'g_lid'}      # these two ticks are the check boxes in their group titles (15 Dec)
TIPS = {
    'name': 'Name of the box; its parameters start with it (e.g. smallbox_w).',
    'units': 'Units for the box outside sizes (Width, Depth, Height) and the line below. Thickness, finger width, '
             'grooves and the slide gap stay as you typed them (mm unless you type in). You can always type either '
             'unit, e.g. 12 mm or 1/2 in.',
    'w': 'Outside width, left to right (X).',
    'd': 'Outside depth, front to back (Y).',
    'h': 'Outside height of the walls (Z). A finger-joint lid is inside this height; a straight lid sits on top '
         'and adds its thickness.',
    't': 'Board thickness (walls, lid). 12 mm = 1/2" Baltic birch: measure your piece.',
    'joints': 'Finger joints cut by the CNC, or butt joints (glue, screws, dowels).',
    'fw': 'About how wide each finger is. Every corner gets an odd number of equal fingers close to this (the line '
          'below shows how many). Smaller = more fingers; at least the bit + 1.5 mm. Default 12 mm = the board.',
    'jg': 'Glue gap PER SIDE: each finger and groove is this much looser on each side; total play = 2 x this. '
          '0.3 mm = 0.6 mm total (0.25 was still a little tight). 0 to 1 mm. Parameter <name>_jg.',
    'bitpick': 'The bit that cuts the box: it sizes the dogbones, grooves and dados. Pick it from your tool library '
               '(its number and description stay with the box), or follow the document bit nmj_bit.',
    'bit_custom': 'Bit diameter: the library size, or what your caliper reads (within 0.5 mm of the picked bit).',
    'bottom': 'In a groove: the bottom slides into a groove in the four walls. Between the 4 walls: finger tabs '
              'into all four walls.',
    'bt': 'Bottom thickness. The same as the boards = linked to them.',
    'gd': 'How deep the grooves and dados go into the walls (bottom groove, divider dados, lid grooves): 1/3 to 1/2 '
          'of the board.',
    'g_divs': 'Tick for dividers, in dados in the walls. Both directions: half-laps where they cross.',
    'div_lr': 'Across: dividers running left to right (front and back compartments).',
    'div_fb': 'Along: dividers running front to back (left and right compartments).',
    'vt': 'Divider thickness.',
    'g_lid': 'Tick for a lid.',
    'lidtype': 'Finger joint: a top board finger-jointed into the four walls (a closed box). Straight: a plain board '
               'on top that lifts off. Sliding: slides in grooves near the top of the walls.',
    'lw': 'Lid groove: width of the grooves the lid runs in = the lid edge in them. Default: the lid thickness. '
          'Narrower: the lid edges get a rabbet on the underside (then no finger pull: it would face the '
          'spoilboard).',
    'la': 'Above groove: wall left above the lid grooves (1/4" = 6.35 mm).',
    'lgt': 'Slide gap: the TOTAL play of the lid edge in its groove, half above and half below it (the groove is the '
           'lid edge + this). 0.6 mm = 0.3 mm above + 0.3 mm below. 0 to 4 mm. Raise it if the plywood is thicker '
           'than the setting or the finish adds. Parameter <name>_lgt: change it after a test cut.',
    'lsp': 'Side play PER SIDE: the play between each lid edge and its groove bottom; total side-to-side play = 2 x '
           'this. 0.3 mm = 0.6 mm total. 0 to 2 mm. The grooves are cut from the spoilboard up, so a board thicker '
           'than typed makes the grooves deeper and the play bigger: type the measured board thickness. Parameter '
           '<name>_lsp.',
    'lpull': 'Finger pull: a slot in the top of the lid at the end it slides out, about 50 mm long with round ends, '
             '1/3 of the lid deep (parameter <name>_lpd), 12 mm in from the end (<name>_lpe). Lay Flat lays the lid '
             'top up so the CNC cuts it from above.',
    'lscoop': 'Scooped pull: the finger pull becomes a smooth thumb dish instead of the flat-floored slot: deepest '
              'near the pull end (1/3 of the lid), a steep but sloped end wall, a long gentle slope up towards the '
              'middle of the lid, sloped sides; a rounded outline. Cut by a 3D toolpath with the same flat bit (NM '
              'Sheet Setup "Scooped pull"); sand it lightly after. Off: the flat slot (Shaper Origin can cut that one).',
    'lsl': 'Scoop length along the slide (its end rim 12 mm in from the lid end, <name>_lpe). Its width across '
           'follows the lid (50 mm, less on a narrow lid, <name>_lpl). Longer = a gentler slope. Parameter <name>_lsl.',
    'lround': 'Round corners: the two lid corners at the stop end get a round instead of a 45 degree chamfer. '
              'Both clear the round ends the bit leaves where the grooves stop; the round is the smallest that clears '
              'the same (about 12.5 mm with a 1/4" bit and 6 mm grooves, parameter <name>_lr). Hidden under the walls '
              'when the lid is in.',
    'lpw': 'Pull width: the finger pull slot measured along the slide (its round ends = half this). At least the bit '
           '+ 1 mm. Parameter <name>_lpw.',
    'ldir': 'Which way the lid slides: along the long side of the box or along the short side. The line below says '
            'which way it comes out.',
    'lslide': 'Through: both end walls are lower, so the lid slides out at either end. Butt: only one end wall is '
              'lower; the lid slides in there and stops in a groove in the far wall.',
    'engrave': 'Engrave names: each board\'s name in single-stroke letters on its inside face, for one V-bit pass in '
               'CAM. The lid only with Name on lid.',
    'lidname': 'Name on lid: engrave the lid\'s name too (on its underside). Off: the lid stays clean, the other boards '
               'keep their names. A sliding lid with a finger pull never gets a name.',
    'flat': 'Also make a flat copy of every board for CAM (NM Lay Flat).',
}
# which field a problem is about (first match)
FIX = [(r'^Router bit', 'bit_custom'), (r'^Finger width', 'fw'), (r'^Groove depth|^Dado depth|^Lid groove depth', 'gd'),
       (r'^Lid groove width|^Finger pull: with a lid groove', 'lw'), (r'^Scooped pull', 'lsl'), (r'^Finger pull', 'lpw'), (r'^Round lid corners', 'lround'), (r'^Slide gap', 'lgt'), (r'^Lid side play', 'lsp'), (r'^Material above', 'la'), (r'sliding lid sits too low|^Dividers would', 'h'),
       (r'^Dividers need', 'vt'), (r'^Groove up', 'h'), (r'^Bottom', 'bt'), (r'^Width and depth|^Width', 'w'),
       (r'^Depth', 'd'), (r'^Height', 'h'), (r'^Board thickness', 't'), (r'^Glue gap', 'jg')]

nm = None           # the NMJoinery module (register)
ENGINE = None       # tests: the nm_drawer module to use (else the registered one)
note = ''           # nm_edit resets it
memo = {}           # units toggle (nm_drawer.to_units)
_keep = {}          # HIDDEN values of the box being made / edited
_prev_t = [12.0]    # board thickness (mm) before the last change: bt / lw / vt equal to it follow it
typing = [False]
pending = {}
dlg = [None]


def drw():
    return ENGINE or sys.modules['nm_drawer']


def upgrade(raw):
    raw = dict(raw)
    if 'lgt' not in raw and raw.get('lg'):      # made with the slide gap per side (13 Dec, round 3): total = 2 x it
        raw['lgt'] = total_gap(raw['lg'])
    if 'jg' not in raw and raw.get('jgt'):      # 15 Dec settings: the field was the TOTAL: per side = half of it
        raw['jg'] = half_gap(raw['jgt'])        # (both there: jg wins, it is what the engine got)
    d = dict(DEFAULTS)
    d.update({k: v for k, v in raw.items() if k in DEFAULTS})
    return d


def total_gap(lg):
    """A gap per side (old boxes: slide gap, glue gap) as the total: '0.3 mm' -> '0.6 mm'."""
    try:
        return ('%.3f' % (2 * _mm(lg))).rstrip('0').rstrip('.') + ' mm'
    except Exception:
        return '2 * (%s)' % lg


def half_gap(e):
    """A total gap as the per-side value (15 Dec settings: the Glue gap field was the total): '0.4 mm' -> '0.2 mm'
    (a plain value in any unit -> mm); a formula stays one: '(<formula>) / 2'."""
    e = str(e).strip()
    try:
        if drw().PLAIN.match(e):
            return _num(_mm(e) / 2, 4) + ' mm'
    except Exception:
        pass
    return '(%s) / 2' % e


# ---- sizes in words: the chosen unit first, the other in brackets (user 13 Dec: he works in both) ----
def _num(x, nd):
    s = ('%.*f' % (nd, x)).rstrip('0').rstrip('.')
    return '0' if s in ('', '-0') else s


def mm_n(x):
    """mm to 0.1 (152, 10.9)."""
    return _num(x, 1)


def in_n(x):
    """mm as inches to 0.01 (5.98), under 0.1 in to 0.001 (0.024)."""
    v = x / 25.4
    return _num(v, 3 if 0 < abs(v) < 0.1 else 2)


def dual(xs, inches=False, sep=' x '):
    """'152 x 102 mm (5.98 x 4.02 in)', or with inches = True '5.98 x 4.02 in (152 x 102 mm)'. Small values
    (thickness, fingers, gaps) are passed with inches False: mm first."""
    xs = list(xs) if isinstance(xs, (list, tuple)) else [xs]
    m = sep.join(mm_n(x) for x in xs) + ' mm'
    i = sep.join(in_n(x) for x in xs) + ' in'
    return '%s (%s)' % (i, m) if inches else '%s (%s)' % (m, i)


def load_last():
    try:
        with open(LAST) as f:
            return upgrade(json.load(f))
    except Exception:
        return dict(DEFAULTS)


def save_last(o):
    try:
        with open(LAST, 'w') as f:
            json.dump(o, f, indent=1)
    except Exception:
        pass


def lid_name(o):
    return ['finger-joint lid', 'straight lid', 'sliding lid'][int(o['lidtype'])] if o['lid'] else ''


def to_drawer(o):
    """The NM Drawer options for this box: the drawer's defaults, then the box (layout: front and back between the
    sides, box sizes, no face / pull / slides)."""
    D = drw()
    o = upgrade(o)
    lid, lt = bool(o['lid']), int(o['lidtype'])
    d = dict(D.DEFAULTS)
    d.update(name=o['name'], single_name=o['name'], units=int(o['units']), size=0, layout=0, multi=False, nd=1,
             joints=int(o['joints']), w=o['w'], d=o['d'], h=o['h'], t=o['t'],
             relief=int(o['relief']), fr=float(o['fr']), jg=o['jg'],
             bit=o.get('bit') or 'nmj_bit', bitname=o.get('bitname', ''), bitnom=o.get('bitnom', ''),
             bottom=1 if int(o['bottom']) == 0 else 0, bt=o['bt'], gd=o['gd'], gh=o['gh'],
             divs=bool(o['divs']), div_fb=int(o['div_fb']), div_lr=int(o['div_lr']), vt=o['vt'], vd=o['gd'],
             vdrop=o['vdrop'],
             top=lid and lt == 0, lid={1: 'straight', 2: 'slide'}.get(lt, '') if lid else '',
             lw=o['lw'], la=o['la'], lgd=o['gd'], lslide=int(o['lslide']), laxis=lid_axis(o), lgt=o['lgt'],
             lsp=o['lsp'],
             lpull=bool(o['lpull']) and lid and lt == 2, lpw=o['lpw'], lround=bool(o['lround']),
             lscoop=has_scoop(o), lsl=o['lsl'],
             fw=o['fw'] if int(o['joints']) == 0 else '',
             pull=0, front=0, ff=False, engrave=bool(o['engrave']), eout=False, flat=bool(o['flat']),
             lidname=lid_named(o))
    return d


def _mm(e):
    return nm.design().unitsManager.evaluateExpression(e, 'mm') * 10


def lid_axis(o):
    """'x' (slides left / right) or 'y' (front / back) for a sliding lid: along the long side or the short side of
    the box as typed (a square box: X)."""
    long_x = _mm(o['w']) >= _mm(o['d']) - 1e-6
    return 'x' if long_x == (int(o.get('ldir', 0)) == 0) else 'y'


def slides_out(o):
    """Which way a sliding lid comes out, in words (the finger pull end first)."""
    x, butt = lid_axis(o) == 'x', int(o['lslide']) == 1
    return {(True, True): 'out to the right', (True, False): 'out to the right or left',
            (False, True): 'out the front', (False, False): 'out the front or back'}[(x, butt)]


def pull_end(o):
    """The end of a sliding lid with the finger pull: the open end (butt), the first one named (through)."""
    return 'right' if lid_axis(o) == 'x' else 'front'


def has_pull(o):
    return bool(o['lid']) and int(o['lidtype']) == 2 and bool(o['lpull'])


def has_scoop(o):
    return has_pull(o) and bool(o.get('lscoop'))


def lid_named(o):
    """The lid gets an engraved name: Engrave names + Name on lid, and no finger pull."""
    return bool(o['engrave']) and bool(o['lid']) and bool(o['lidname']) and not has_pull(o)


def lid_rounds(o):
    """The lid's stop corners are rounded: a butt sliding lid with Round lid corners."""
    return bool(o['lid']) and int(o['lidtype']) == 2 and int(o['lslide']) == 1 and bool(o['lround'])


def old_lidname(o):
    """A box made before Name on lid (14 Dec): it kept what it had, a lid name whenever it was engraved."""
    return bool(o.get('engrave')) and bool(o.get('lid'))


def _fingers(L, fw):
    """joint_core.layout, butt mode (the walls touch: tabs into slots), no flip: k tabs = (L / fw - 1) / 2 rounded
    half up, at least 1; 2k + 1 equal parts along the edge. Returns (parts, width)."""
    k = max(1, int(math.floor((L / fw - 1) / 2 + 0.5 + 1e-6)))
    return 2 * k + 1, L / (2 * k + 1)


def finger_plan(o, fw=None):
    """[(joint, edge length mm, fingers, finger width mm)] of the finger joints the box gets, as NM Box lays them out
    with the target finger width fw (mm; default the box's). A corner is as high as its lower wall (a sliding lid
    lowers the end walls to <name>_lh). Bottom between the walls / finger lid: their four edges each."""
    o = upgrade(o)
    if int(o['joints']) != 0:
        return []
    D = drw()
    v = {k: _mm(o[k]) for k in ('w', 'd', 'h', 't', 'lgt', 'lw', 'la')}
    fw = _mm(o['fw']) if fw is None else fw
    if fw <= 0:
        return []
    low = D.lid_low(to_drawer(o))
    lh = v['h']
    if low:                                     # as nm_drawer.build: lgw = max(lw + lgt; bit), lh = lzb - lgt / 2
        lgw = max(v['lw'] + v['lgt'], D.bit_mm(o))
        lh = v['h'] - v['la'] - lgw + v['lw'] - v['t']
    edges = [('corner', lh if (a in low or b in low) else v['h']) for a in ('Left', 'Right') for b in ('Front', 'Back')]
    panels = (['bottom'] if int(o['bottom']) == 1 else []) + (['lid'] if o['lid'] and int(o['lidtype']) == 0 else [])
    for p in panels:
        edges += [(p, v['d'] - 2 * v['t'])] * 2 + [(p, v['w'] - 2 * v['t'])] * 2
    return [(n, L) + _fingers(L, fw) for n, L in edges]


def finger_problem(o):
    """A finger narrower than the bit + MIN_FINGER mm, in words (None = fine)."""
    plan = finger_plan(o)
    if not plan:
        return None
    bit = drw().bit_mm(o)
    need = bit + MIN_FINGER
    if _mm(o['fw']) < need - 1e-6 or min(p[3] for p in plan) < need - 1e-6:
        fw = need
        while fw < 200 and min(p[3] for p in finger_plan(o, fw)) < need - 1e-6:
            fw += 0.5
        n, L, k, w = min(plan, key=lambda p: p[3])
        return ('Finger width: the fingers on the %s %s edge come out %s wide, less than the bit, %s, + %g mm. '
                'Make Finger width at least %s, or pick a smaller bit.'
                % (dual(L), n, dual(w), '%g mm (%s in)' % (round(bit, 2), in_n(bit)), MIN_FINGER, dual(math.ceil(fw * 10 - 1e-6) / 10)))
    return None


def needs_jg(o):
    """The glue gap is used: nm_drawer.needs_jg for this box (finger joints, a bottom in a groove, dividers in dados, a
    sliding lid); the engine makes <name>_jg then."""
    return int(o['joints']) == 0 or int(o['bottom']) == 0 or \
        (bool(o['divs']) and bool(int(o['div_lr']) or int(o['div_fb']))) or (bool(o['lid']) and int(o['lidtype']) == 2)


def needs_gd(o):
    return int(o['bottom']) == 0 or (o['divs'] and (int(o['div_lr']) or int(o['div_fb']))) or \
        (o['lid'] and int(o['lidtype']) == 2)


def check(o):
    """Problems in words (empty = fine). The groove / dado depth once (it is used for all three), then NM Drawer's."""
    o = upgrade(o)
    if int(o['joints']) == 0:
        if _mm(o['fw']) <= 0:
            return ['Finger width must be more than 0.']
        bad = finger_problem(o)
        if bad:
            return [bad]
    if needs_jg(o) and not -1e-9 <= _mm(o['jg']) <= 1 + 1e-9:     # as NM Drawer / Cabinet: per side
        return ['Glue gap per side must be 0 to 1 mm (0.3 mm = 0.6 mm total play).']
    if needs_gd(o):
        t, gd = _mm(o['t']), _mm(o['gd'])
        if t > 0 and not (t / 3 - 0.05 <= gd <= t / 2 + 0.05):    # user rule: 1/3 to 1/2 of the board
            return ['Groove depth must be 1/3 to 1/2 of the board thickness, %s, so the board stays strong.'
                    % dual([t / 3, t / 2], sep=' to ')]
    return drw().check(to_drawer(o))


def boards(o):
    """[(name, a mm, b mm)] flat sizes of the boards (fingers included, so at most this), biggest first."""
    v = {k: _mm(o[k]) for k in SHOWN}
    w, d, h, t, gd = v['w'], v['d'], v['h'], v['t'], v['gd']
    out = [('side', d, h), ('side', d, h), ('front', w, h), ('back', w, h)]
    out.append(('bottom', w - 2 * t + 2 * gd, d - 2 * t + 2 * gd) if int(o['bottom']) == 0 else ('bottom', w, d))
    if o['lid']:
        out.append(('lid', w - 2 * t + 2 * gd, d) if int(o['lidtype']) == 2 else ('lid', w, d))
    if o['divs']:
        out += [('divider', w - 2 * t + 2 * gd, h)] * int(o['div_lr']) + [('divider', d - 2 * t + 2 * gd, h)] * int(o['div_fb'])
    return sorted(out, key=lambda b: -b[1] * b[2])


def summary(o, inches=False):
    """'Box 152 x 102 x 76 mm (5.98 x 4.02 x 2.99 in), 5 boards + sliding lid; lid slides out to the right, slide gap
    0.6 mm total (0.024 in), side play 0.3 mm per side (0.6 mm total), finger pull at the right end; 7 fingers per
    corner, 10.9 mm (0.43 in); glue gap 0.3 mm per side (0.6 mm total play); biggest board 140 x 102 mm (5.51 x 4.02
    in), the lid'. Box and board sizes in the chosen units first; small values in mm first."""
    o = upgrade(o)
    v = {k: _mm(o[k]) for k in BOX}
    nd = (int(o['div_lr']) + int(o['div_fb'])) if o['divs'] else 0
    txt = 'Box %s, 5 boards' % dual([v['w'], v['d'], v['h']], inches)
    if o['lid']:
        txt += ' + ' + lid_name(o)
    if nd:
        txt += ', %d divider%s' % (nd, 's' if nd > 1 else '')
    parts = [txt]
    if o['lid'] and int(o['lidtype']) == 2:
        g = _mm(o['lgt'])
        sp = _mm(o['lsp'])
        s = 'lid slides %s, slide gap %s mm total (%s in), side play %s mm per side (%s mm total)' % (
            slides_out(o), mm_n(g), in_n(g), _num(sp, 2), _num(2 * sp, 2))
        if has_scoop(o):
            s += ', scooped finger pull at the %s end, %s long' % (pull_end(o), dual(_mm(o['lsl'])))
        elif has_pull(o):
            s += ', finger pull at the %s end, %s wide' % (pull_end(o), dual(_mm(o['lpw'])))
        parts.append(s)
    plan = [p for p in finger_plan(o) if p[0] == 'corner']
    if plan:
        per = {}
        for p in plan:
            per.setdefault(p[2], p[3])
        ns = sorted(per)
        parts.append('%s fingers per corner, %s' % (' / '.join(str(n) for n in ns),
                                                    dual([per[n] for n in ns], sep=' / ')))
    if needs_jg(o):
        jg = _mm(o['jg'])
        parts.append('glue gap %s mm per side (%s mm total play)' % (_num(jg, 3), _num(2 * jg, 3)))
    b = boards(o)[0]
    parts.append('biggest board %s, the %s' % (dual([max(b[1], b[2]), min(b[1], b[2])], inches), b[0]))
    return '; '.join(parts)


def build(o):
    """Builds the box (nm_edit.made calls this). Returns (occurrence, lines)."""
    o = upgrade(o)
    occ, lines = drw().build(to_drawer(o))
    try:
        lines.insert(0, 'Small box: ' + summary(o, int(o['units']) == 1))
    except Exception:
        pass
    return occ, lines


# ------------------------------------------------------------------------------------------------- nm_edit hooks
def back(o, now):
    """nm_edit.current: the groove depth is one field here, but three parameters (gd / vd / lgd): read the first
    one this box has. now(key) = that parameter's expression or None."""
    for k in ('gd', 'vd', 'lgd'):
        e = now(k)
        if e is not None:
            o['gd'] = e
            break
    if 'lpull' not in o:            # made before the finger pull (13 Dec): it has none, keep it so
        o['lpull'] = False
    if 'lidname' not in o:          # made before Name on lid (14 Dec): as it was built
        o['lidname'] = old_lidname(o)
    if 'lround' not in o:           # made before Round lid corners (14 Dec): chamfered
        o['lround'] = False
    if 'lscoop' not in o:           # made before Scooped pull (16 Dec): the flat slot
        o['lscoop'] = False
    e = now('jg')
    if e is not None:               # the Glue gap field is <name>_jg itself, per side (16 Dec; nm_edit read it already)
        o['jg'] = e
    elif 'jg' not in o and o.get('jgt'):
        o['jg'] = half_gap(o['jgt'])
    o.pop('jgt', None)              # 15 Dec boxes: the total field is gone
    if 'lsp' not in o:              # made before Side play (16 Dec): the lid edges stopped {ge} short: keep that
        o['lsp'] = old_lsp(o, now)
    if 'lgt' not in o:              # made with the slide gap per side (<name>_lg, or the glue gap): total = 2 x it
        lg = now('lg') or o.get('lg')
        if lg:
            o['lgt'] = total_gap(lg)
    return o


def old_lsp(o, now):
    """A box made before Side play (16 Dec): its sliding lid's edges stopped <name>_ge (1 mm) short of the groove
    bottoms, so Edit shows that and it rebuilds unchanged. Without a sliding lid: the default."""
    if o.get('lid') and int(o.get('lidtype', 0)) == 2:
        return now('ge') or '1 mm'
    return DEFAULTS['lsp']


def size_changes(rec, old, new, direct, same):
    """[(parameter, new expression)] when only sizes changed and each is a plain parameter; None = build again."""
    up = nm.design().userParameters
    pre = rec['pre']
    if 'lpull' not in old:          # made before the finger pull: none (upgrade would tick it)
        old = dict(old, lpull=False)
    if 'lidname' not in old:        # made before Name on lid: as back() reads it, so it is no change
        old = dict(old, lidname=old_lidname(old))
    if 'lround' not in old:         # made before Round lid corners: chamfered
        old = dict(old, lround=False)
    old, new = upgrade(old), upgrade(new)
    diff = [k for k in DEFAULTS if k not in ('units', 'lidname', 'lround') and not same(old[k], new[k])]
    if lid_named(old) != lid_named(new):        # Name on lid only counts when it changes what gets engraved
        return None
    if lid_rounds(old) != lid_rounds(new):      # Round lid corners: only on a butt sliding lid
        return None
    # bt / lw the same as the boards: follow {t}. 0.005 mm, not 1e-4: on a box in inches nm_edit reads a linked value
    # back as 0.4724 in = 11.999 mm, which made every size-only edit a rebuild (found 16 Dec 2026)
    linked = lambda o, k: abs(_mm(o[k]) - _mm(o['t'])) < 0.005
    for k in ('bt', 'lw', 'fw'):
        if linked(old, k) != linked(new, k):
            return None
    if new['lid'] and int(new['lidtype']) == 2 and lid_axis(old) != lid_axis(new):
        return None                             # the long side changed: the lid turns
    out = []
    b0, b1 = (old.get('bit') or 'nmj_bit').strip(), (new.get('bit') or 'nmj_bit').strip()
    if b0 != b1:
        p = up.itemByName(pre + 'bit')
        if not p:
            return None
        out.append((p, b1))
    if has_scoop(old) != has_scoop(new):        # flat slot <-> scooped dish: other features
        return None
    params = {k: (k,) for k in ('w', 'd', 'h', 't', 'la', 'jg', 'gh', 'vdrop', 'vt', 'bt', 'lw', 'fw', 'lgt', 'lsp', 'lpw', 'lsl')}
    params['gd'] = ('gd', 'vd', 'lgd')
    for k in diff:
        if k in ('bit', 'bitname', 'bitnom'):
            continue
        if k in ('bt', 'lw', 'fw') and linked(new, k):
            continue
        if k == 'lscoop' or (k == 'lsl' and not has_scoop(new)) or (k == 'lpw' and has_scoop(new)):
            continue                            # the field not in use (hidden), or the tick when it changes nothing
        if k not in params:
            return None
        names = [pre + n for n in params[k] if up.itemByName(pre + n)]
        if not names:
            return None
        for n in names:
            p = direct(up, n)
            if not p:
                return None
            out.append((p, new[k]))
    return out


# ------------------------------------------------------------------------------------------------------ dialog
def _tip(inp):
    inp.tooltip = TIPS.get(inp.id, '')
    return inp


def _dd(inputs, iid, label, names, sel):
    dd = _tip(inputs.addDropDownCommandInput(iid, label, adsk.core.DropDownStyles.TextListDropDownStyle))
    for i, n in enumerate(names):
        dd.listItems.add(n, i == int(sel))
    return dd


# ---- groups (15 Dec): Box / Bottom / Dividers / Lid / Finish. Fusion's Command.commandInputs.itemById finds the inputs
# inside a group too (NM Drawer's and NM Cabinet's dialogs rely on it); _find also looks in the groups' children, so
# the dialog keeps working if a Fusion version only searched the top level.
def _find(ins, iid):
    try:
        x = ins.itemById(iid)
    except Exception:
        x = None
    if x is not None:
        return x
    try:
        n = ins.count
    except Exception:
        return None
    for i in range(n):
        try:
            ch = getattr(ins.item(i), 'children', None)     # a group (or tab): its own inputs
            x = _find(ch, iid) if ch is not None else None
        except Exception:
            x = None
        if x is not None:
            return x
    return None


class _Ins:
    """The dialog's inputs, with an itemById that also finds the inputs inside the groups."""
    def __init__(self, raw):
        self.raw = raw

    def itemById(self, iid):
        return _find(self.raw, iid)

    def __getattr__(self, k):
        return getattr(self.raw, k)


def _ins(inputs):
    return inputs if inputs is None or isinstance(inputs, _Ins) else _Ins(inputs)


_was = {}           # group id -> its title check box as last seen (a tick folds it open / shut, a fold alone does not)


def flag(inputs, k):
    """'divs' / 'lid': the check box in the group title (an input of that id in a dialog without the groups)."""
    it = _ins(inputs).itemById
    g = it(FLAGS[k])
    if g is not None:
        return bool(g.isEnabledCheckBoxChecked)
    x = it(k)
    return bool(x.value) if x is not None else bool(DEFAULTS[k])


def _group(inputs, gid, title, expanded, check=None):
    g = inputs.addGroupCommandInput(gid, title)
    if check is not None:                       # Dividers / Lid: the tick is in the title
        g.isEnabledCheckBoxDisplayed = True
        g.isEnabledCheckBoxChecked = bool(check)
        _was[gid] = bool(check)
    g.isExpanded = bool(expanded)
    _tip(g)
    return g


def is_edit(inputs):
    """The dialog was opened by Edit (nm_edit's command), not by the NM Small Box button."""
    try:
        return inputs.command.parentCommandDefinition.id != CMD_ID
    except Exception:
        return False


def as_mm(e):
    """A plain size in another unit (a box made with Units = inch showed 0.4724 in) as mm text; formulas and mm
    stay as they are."""
    D = drw()
    try:
        if D.PLAIN.match(e) and not re.search(r'mm\s*$', e):
            return D.fmt(_mm(e), False)
    except Exception:
        pass
    return e


def sexpr(inputs, k):
    """Value input k as an expression with its unit: the box sizes follow the Units choice (nm_drawer.dexpr), the
    others are mm whatever the Units say (a bare 12 = 12 mm)."""
    D = drw()
    inputs = _ins(inputs)
    if k in BOX:
        return D.dexpr(inputs, k)
    e = inputs.itemById(k).expression
    m = D.BARE.match(e)
    if m:
        return m.group(1) + ' mm'
    if D.SUM.match(e):
        return '(%s) * 1 mm' % e.strip()
    return e


def emm(inputs, k):
    try:
        return _mm(sexpr(inputs, k))
    except Exception:
        return _ins(inputs).itemById(k).value * 10


# 420 wide (15 Dec, option C): Fusion's label column is about a third of the dialog; inside a group it is indented,
# so the longest label there ("Engrave names", ~90 px at 13 px) still fits at the 400 px minimum. "Round lid corners"
# (~105 px) became "Round corners": it sits in the Lid group now.
DIALOG_SIZE, DIALOG_MIN = (420, 720), (400, 480)


def add_inputs(inputs, o, edit=None):
    """The dialog, in five foldable groups: Box, Bottom, Dividers (tick in the title), Lid (tick in the title),
    Finish; the problem line and the summary below them, always in sight. edit: opened by Edit (None = look at the
    command): then Box starts folded, its sizes are set already."""
    D = drw()
    o = upgrade(o)
    if edit is None:
        edit = is_edit(inputs)
    memo.clear()
    _keep.clear()
    _keep.update({k: o[k] for k in HIDDEN})
    _was.clear()

    def val(c, k, label):
        e = o[k] if k in BOX else as_mm(o[k])
        return _tip(c.addValueInput(k, label, 'mm', VI(e)))
    c = _group(inputs, 'g_box', 'Box', not edit).children
    _tip(c.addStringValueInput('name', 'Name', o['name']))
    _tip(D._dropdown(c, 'units', 'Units', D.UNITS, int(o['units'])))
    val(c, 'w', 'Width')
    val(c, 'd', 'Depth')
    val(c, 'h', 'Height')
    val(c, 't', 'Thickness')
    _dd(c, 'joints', 'Joints', JOINTS, o['joints'])
    val(c, 'fw', 'Finger width')
    val(c, 'jg', 'Glue gap / side')
    D.add_bit(c, dict(o))
    for k in ('bitpick', 'bit_custom'):
        _tip(c.itemById(k))
    c = _group(inputs, 'g_bottom', 'Bottom', True).children
    _dd(c, 'bottom', 'Bottom', BOTTOMS, o['bottom'])
    val(c, 'bt', 'Bottom thick.')
    val(c, 'gd', 'Groove depth')
    c = _group(inputs, 'g_divs', 'Dividers', o['divs'], check=o['divs']).children
    _tip(c.addIntegerSpinnerCommandInput('div_lr', 'Across', 0, 10, 1, int(o['div_lr'])))
    _tip(c.addIntegerSpinnerCommandInput('div_fb', 'Along', 0, 10, 1, int(o['div_fb'])))
    val(c, 'vt', 'Divider thick.')
    c = _group(inputs, 'g_lid', 'Lid', o['lid'], check=o['lid']).children
    _dd(c, 'lidtype', 'Lid type', LIDTYPES, o['lidtype'])
    val(c, 'lw', 'Lid groove')
    val(c, 'la', 'Above groove')
    _dd(c, 'ldir', 'Lid slides', LDIRS, o['ldir'])
    val(c, 'lgt', 'Slide gap')
    val(c, 'lsp', 'Side play / side')
    _dd(c, 'lslide', 'Slide', SLIDES, o['lslide'])
    _tip(c.addBoolValueInput('lround', 'Round corners', True, '', bool(o['lround'])))
    _tip(c.addBoolValueInput('lpull', 'Finger pull', True, '', bool(o['lpull'])))
    _tip(c.addBoolValueInput('lscoop', 'Scooped pull', True, '', bool(o['lscoop'])))
    val(c, 'lpw', 'Pull width')
    val(c, 'lsl', 'Scoop length')
    c = _group(inputs, 'g_finish', 'Finish', True).children
    _tip(c.addBoolValueInput('engrave', 'Engrave names', True, '', bool(o['engrave'])))
    _tip(c.addBoolValueInput('lidname', 'Name on lid', True, '', bool(o['lidname'])))
    _tip(c.addBoolValueInput('flat', 'Lay flat', True, '', bool(o['flat'])))
    e = inputs.addTextBoxCommandInput('err', '', '', 2, True)       # outside the groups: seen when Box is folded
    e.isFullWidth = True
    e.isVisible = False
    m = inputs.addTextBoxCommandInput('msg', '', '', 4, True)
    m.isFullWidth = True                        # no empty label column: the whole width for the summary
    _last_bad[0] = ''
    inputs = _ins(inputs)
    try:
        _prev_t[0] = _mm(as_mm(o['t']))
    except Exception:
        pass
    typing[0] = False
    pending.pop('msg', None)
    dlg[0] = inputs
    show(inputs)
    D.to_units(inputs, BOX, memo)          # only the outside sizes follow the Units choice
    for k in SHOWN:
        if k not in BOX:
            try:
                inputs.itemById(k).unitType = 'mm'      # a bare number typed there is mm
            except Exception:
                pass


def _vis(inp, on):
    on = bool(on)
    if inp is not None and inp.isVisible != on:
        inp.isVisible = on


def _text(inp, html):
    if inp is not None and inp.formattedText != html:
        inp.formattedText = html


def show(inputs):
    inputs = _ins(inputs)
    it = inputs.itemById
    groove = it('bottom').selectedItem.index == 0
    divs = flag(inputs, 'divs')
    lid = flag(inputs, 'lid')
    slide = lid and it('lidtype').selectedItem.index == 2
    dn = divs and (it('div_lr').value > 0 or it('div_fb').value > 0)
    fingers = it('joints').selectedItem.index == 0
    _vis(it('gd'), groove or dn or slide)
    _vis(it('jg'), fingers or groove or dn or slide)        # = needs_jg: where the glue gap is used
    for k in ('div_lr', 'div_fb'):
        _vis(it(k), divs)
    _vis(it('vt'), dn)
    _vis(it('lidtype'), lid)
    for k in ('lw', 'la', 'lslide', 'ldir', 'lgt', 'lsp', 'lpull'):
        _vis(it(k), slide)
    pull = slide and it('lpull').value
    _vis(it('lscoop'), pull)                    # only with Finger pull
    _vis(it('lpw'), pull and not it('lscoop').value)
    _vis(it('lsl'), pull and it('lscoop').value)
    _vis(it('lround'), slide and it('lslide').selectedItem.index == 1)
    _vis(it('lidname'), it('engrave').value and lid and not (slide and it('lpull').value))
    _vis(it('fw'), fingers)
    bp = it('bitpick')
    _vis(it('bit_custom'), bool(bp.selectedItem) and bp.selectedItem.index > 0)


def read(inputs):
    D = drw()
    inputs = _ins(inputs)
    it = inputs.itemById
    o = {'name': it('name').value.strip() or 'Small box', 'units': 1 if D.inch(inputs) else 0}
    for k in SHOWN:
        o[k] = sexpr(inputs, k)
    for k in ('joints', 'bottom', 'lidtype', 'lslide', 'ldir'):
        o[k] = it(k).selectedItem.index
    for k in FLAGS:
        o[k] = flag(inputs, k)
    for k in ('lpull', 'lscoop', 'lround', 'engrave', 'lidname', 'flat'):
        o[k] = bool(it(k).value)
    o['div_lr'], o['div_fb'] = it('div_lr').value, it('div_fb').value
    o['bit'], o['bitname'], o['bitnom'] = D.bit_choice(it)
    for k in HIDDEN:
        o[k] = _keep.get(k, DEFAULTS[k])
    return upgrade(o)


def fix_field(inputs, msg):
    for pat, k in FIX:
        if re.search(pat, msg):
            return _ins(inputs).itemById(k)
    return None


_last_bad = ['']    # the problem shown last: a new one opens the folded group of its field (once, not on every check)


def open_group(inp):
    """Unfold the group holding inp (a new problem points at a field in a folded group, e.g. Box in Edit)."""
    try:
        g = inp.parentCommandInput
        if g is not None and not g.isExpanded:
            g.isExpanded = True
    except Exception:
        pass


def show_msgs(inputs, o, bad, invalid=False):
    inputs = _ins(inputs)
    if inputs is None or inputs.itemById('msg') is None:
        return
    err = inputs.itemById('err')
    if invalid:
        bad = ['a value is not a valid size (use e.g. 152 mm or 6 in).']
    html = ''
    if bad:
        html = '<span style="color:#ff6b6b"><b>OK is off:</b> %s' % bad[0]
        inp = fix_field(inputs, bad[0])
        if inp is not None:
            html += '<br><b>Fix:</b> %s' % getattr(inp, 'name', inp.id)
            if bad[0] != _last_bad[0]:
                open_group(inp)
        html += '</span>'
    _last_bad[0] = bad[0] if bad else ''
    _text(err, html)
    _vis(err, bad)
    lines = []
    if o is not None and not invalid:
        try:
            lines.append(summary(o, int(o['units']) == 1))
        except Exception:
            pass
    _text(inputs.itemById('msg'), '<br>'.join(lines + list(bad or [])))
    tips(inputs)


def tips(inputs):
    """Each size field's tooltip ends with its value in both units (a field shows one unit only)."""
    inputs = _ins(inputs)
    ins = drw().inch(inputs)
    for k in SHOWN:
        inp = inputs.itemById(k)
        if inp is None:
            continue
        try:
            extra = ' Now: %s.' % dual(_mm(sexpr(inputs, k)), ins and k in BOX)
        except Exception:
            extra = ''
        t = TIPS.get(k, '') + extra
        if inp.tooltip != t:
            inp.tooltip = t


def _full(args):
    """The dialog's whole input collection."""
    for get in (lambda: args.firingEvent.sender.commandInputs, lambda: args.inputs.command.commandInputs,
                lambda: dlg[0], lambda: args.inputs):
        try:
            ins = get()
            if ins is not None and ins.itemById('msg') is not None:
                return ins
        except Exception:
            pass
    return getattr(args, 'inputs', None)


def later(inputs, o, bad, invalid):
    """While typing: the message lines follow QUIET seconds after the last key."""
    import threading
    pending['msg'] = (inputs, o, bad, invalid)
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
            x = pending.pop('msg', None)
            if x:
                show_msgs(*x)
        except Exception:
            nm.log('small box dialog: message lines failed:\n' + traceback.format_exc())


class Changed(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        try:
            D = drw()
            inputs = _ins(_full(args))
            iid = args.input.id
            typing[0] = args.input.objectType in (adsk.core.ValueCommandInput.classType(),
                                                  adsk.core.StringValueCommandInput.classType())
            if iid == 'units':
                D.to_units(inputs, BOX, memo)      # the outside sizes only; thicknesses etc. stay as typed
            elif iid == 'bitpick':          # a tool: its library size, ready to overwrite with the caliper reading
                k = args.input.selectedItem.index if args.input.selectedItem else 0
                if 1 <= k <= len(D._tools):
                    inputs.itemById('bit_custom').expression = D.fmt(D._tools[k - 1][0] * 10, False)
            elif iid == 't':                # bottom / lid groove / dividers that were the board thickness follow it
                try:
                    t = emm(inputs, 't')
                    for k in ('bt', 'lw', 'vt', 'fw'):
                        if abs(emm(inputs, k) - _prev_t[0]) < 1e-4:
                            inputs.itemById(k).expression = inputs.itemById('t').expression
                    _prev_t[0] = t
                except Exception:
                    pass
            elif iid in FLAGS.values():     # Dividers / Lid: the tick in the group title (the group is the input)
                g = inputs.itemById(iid) or args.input
                on = bool(g.isEnabledCheckBoxChecked)
                if _was.get(iid) != on:     # ticked / unticked: open / fold it (folding by hand alone: leave it)
                    _was[iid] = on
                    g.isExpanded = on
            show(inputs)
            if iid in FLAGS.values():       # the summary at once too (Validate normally follows and does the same)
                try:
                    o = read(inputs)
                    show_msgs(inputs, o, check(o))
                except Exception:
                    pass
        except Exception:
            nm.log('small box dialog:\n' + traceback.format_exc())


class Validate(adsk.core.ValidateInputsEventHandler):
    def notify(self, args):
        inputs = _ins(_full(args))
        o, bad, invalid = None, None, False
        try:
            o = read(inputs)
            bad = check(o)
        except Exception:
            invalid = True
        args.areInputsValid = not bad and not invalid
        try:
            if pending.get('fail'):
                nm.log('small box dialog: message event not fired:\n' + pending.pop('fail'))
                pending.pop('ok', None)
            if typing[0] and pending.get('ok'):
                later(inputs, o, bad, invalid)
            else:
                pending.pop('msg', None)
                show_msgs(inputs, o, bad, invalid)
        except Exception:
            nm.log('small box dialog: messages:\n' + traceback.format_exc())


class Execute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            o = read(args.command.commandInputs)
            bad = check(o)
            if bad:
                nm.ui.messageBox('\n'.join(bad), 'NM Small Box')
                return
            save_last(o)
            import nm_edit
            nm_edit.made('smallbox', o)         # builds it + the timeline item to edit it later
        except Exception:
            nm.log('small box failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Small Box failed:\n' + traceback.format_exc())


class Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False      # starting another command = Cancel, not OK
            cmd.setDialogInitialSize(*DIALOG_SIZE)
            cmd.setDialogMinimumSize(*DIALOG_MIN)
            global note
            note = ''
            add_inputs(cmd.commandInputs, load_last(), edit=False)
            for ev, h in ((cmd.execute, Execute()), (cmd.inputChanged, Changed()), (cmd.validateInputs, Validate())):
                ev.add(h)
                nm.handlers.append(h)
        except Exception:
            nm.ui.messageBox('NM Small Box failed:\n' + traceback.format_exc())


def register(mod):
    global nm
    nm = mod
    defs = nm.ui.commandDefinitions
    old = defs.itemById(CMD_ID)
    if old:
        old.deleteMe()
    c = defs.addButtonDefinition(CMD_ID, 'NM Small Box',
                                 'A quick small box: sizes, finger or butt joints, the bottom in a groove or between '
                                 'the walls, dividers and a lid (finger joint, straight or sliding). NM Drawer '
                                 'underneath, so Change Parameters resizes it and the joints follow.',
                                 os.path.join(HERE, 'resources', 'create'))
    h = Created()
    c.commandCreated.add(h)
    nm.handlers.append(h)
    panel = nm.ui.allToolbarPanels.itemById(PANEL_ID)
    if panel and not panel.controls.itemById(CMD_ID):
        panel.controls.addCommand(c)
    try:                                    # message lines after typing stops (no event = they follow every key)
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
        nm.log('small box message event:\n' + traceback.format_exc())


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
