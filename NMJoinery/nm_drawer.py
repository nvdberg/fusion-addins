# NM Joinery - "NM Drawer": one dialog builds a whole drawer / box (clean-room).
# Every size is a user parameter (<name>_w, _d, _h, _t, ...) so Modify > Change Parameters resizes it later and
# the joints follow (they are an NM Box feature). Sketches are fully dimensioned with those parameters.
# Coordinates: x = width (left to right), y = depth (front y=0 to back), z = height (bottom z=0). Lengths in cm
# inside Fusion, parameter values in mm.
import adsk.core, adsk.fusion, os, re, json, math, traceback

CMD_ID = 'nmjDrawer'
PANEL_ID = 'SolidCreatePanel'
VI = adsk.core.ValueInput.createByString
P3 = adsk.core.Point3D.create
DIM_H = adsk.fusion.DimensionOrientations.HorizontalDimensionOrientation
DIM_V = adsk.fusion.DimensionOrientations.VerticalDimensionOrientation
NEW = adsk.fusion.FeatureOperations.NewBodyFeatureOperation
CUT = adsk.fusion.FeatureOperations.CutFeatureOperation

LAYOUTS = ['Front & back between the sides', 'Sides between front & back']
JOINTS = ['Finger joints and tabs (CNC)', 'None: butt joints (Domino, dowels, screws)']
BOTTOMS = ['Between the 4 walls (tabs into them with finger joints)', 'In a groove (slides in, e.g. plywood)']
PULLS = ['None', 'Finger pull (scoop in the top edge)', 'Hand hole (slot)', 'Notch in the top edge (rounded corners)']
SCREWS = ['None', '2 holes', '4 holes']
SIZES = ['Box outside sizes', 'Cabinet opening + slides', 'Box outside minus slides']   # index = saved value: add at the end
MINUS = 2           # 'Box outside minus slides': a face / space size (typed or picked) - slides = the box
FRONTS = ['Plain box', 'Box + false front (separate board, screwed on)', 'Box front is the drawer face']
SIZE_WORD = ['space', 'false front', 'face']     # minus slides: what Width / Height are, per box type
EJOINTS = ['Blind tabs (hidden)', 'Through tabs (show on the face)', 'Butt (no joint into the face)']
EPOS = ['Inset (inside the opening)', 'Partial overlay (laps the opening edge)', 'Full overlay (covers the cabinet edge)']
# side-mount slides: id (stored with the drawer, so the list can grow), name, gap per side (default), allowed gap range
# mm, lengths mm, gap below, drawer line, setback, slide height. All full extension.
# Lee Valley 61080 (02K49.35+, the user's 02K4950 = 500 mm zinc), from leevalley.com + its instruction sheet
# (checked 2026-11-21): 12.7-13.5 mm per side (never less), >= 1/4" (6.35 mm) under the drawer, cabinet line 61 mm up from
# the cabinet bottom 2 mm back, drawer line 44 mm up from the drawer bottom 5.2 mm back (soft-close), slide 46 mm high.
# The other Lee Valley slides: leevalley.com pages + instruction sheets (checked 2026-11-24): 1/2" +1/32" (12.7-13.5 mm)
# per side, the 200 lb 3/4" +1/64" (19.05-19.45 mm); drawer member 1/4" back from the drawer front, cabinet member
# 3/16" back from the cabinet front; screwed on the slide's own centre line. No sheet gives a clearance under the
# drawer (min_below 0); 'line' (typed slide position) = slide bottom flush with the box bottom.
IN = lambda *n: tuple(round(25.4 * x, 2) for x in n)
LV = {'below': '6.35 mm', 'min_below': 0, 'back': 6.35, 'cab_back': 4.76}
HALF = dict(LV, gap='13.1 mm', range=(12.7, 13.5))
SLIDES = [
    {'id': 'lv61080', 'name': 'Lee Valley 61080 soft-close, 100 lb', 'gap': '13.1 mm', 'range': (12.7, 13.5),
     'lengths': (450, 500, 550, 600), 'below': '6.35 mm', 'line': 44, 'cab_line': 61, 'back': 5.2, 'min_below': 6.35,
     'high': 46.04, 'sold': '450 / 500 / 550 / 600 mm'},      # 1 13/16"
    dict(HALF, id='lv100', name='Lee Valley 100 lb (02K70; same fit: Accuride 3832E, KV 8450FM)',
         lengths=IN(*range(12, 29, 2)), high=46.04, line=46.04, sold='12" to 28", every 2"'),
    dict(HALF, id='lv100ho', name='Lee Valley 100 lb hold-out, stays open (02K44)',
         lengths=IN(*range(16, 29, 2)), high=46.04, line=46.04, sold='16" to 28", every 2"'),
    dict(HALF, id='lvtouch', name='Lee Valley 100 lb touch-open, push to open (60897)',
         lengths=tuple(range(350, 701, 50)), high=44.45, line=44.45, sold='350 to 700 mm, every 50 mm'),
    dict(HALF, id='lv75', name='Lee Valley 75 lb, light drawers (02K42)',
         lengths=IN(*range(8, 27, 2)), high=38.1, line=38.1, sold='8" to 26", every 2"'),
    dict(LV, id='lv200', name='Lee Valley 200 lb, heavy drawers (02K32)', gap='19.25 mm', range=(19.05, 19.45),
         lengths=IN(16, 18, 20, 22, 24, 26, 28, 30, 32, 36), high=53.58, line=53.58,
         sold='16" to 28" every 2", 30", 32", 36"'),         # 2 7/64" high
    {'id': 'other', 'name': 'Other side-mount (type the gap)', 'gap': None},
    {'id': 'none', 'name': 'No slides (runs on the shelf or on wooden runners)', 'gap': '1 mm', 'below': '0 mm',
     'none': True},
]
OLD_SLIDES = ('lv61080', 'other', 'none')    # before 0.9.0 the drawer stored only the list position


def slide_index(raw):
    """Position in SLIDES of the slides saved in raw (by id; older saves: by the old list position)."""
    ids = [x['id'] for x in SLIDES]
    sid = raw.get('slide_id')
    if sid is None:
        i = int(raw.get('slide', 0))
        sid = OLD_SLIDES[i] if 0 <= i < len(OLD_SLIDES) else 'lv61080'
    return ids.index(sid) if sid in ids else 0


FACE_GAPS = {'ot': '25.4 mm', 'ob': '6.35 mm'}   # box front = face: 1" above the box, 1/4" below (the face hides them)


def face_gaps(o):
    """Box gaps above / below for a face drawer with slides o['slide'] (None: keep the slide's own)."""
    sp = SLIDES[int(o['slide'])]
    return None if sp.get('none') or not sp['gap'] else FACE_GAPS


SNAP = 0.05          # mm: a size typed / shown in inches (4 decimals) still counts as the catalog size


def catalog_length(o, e):
    """The slide length expression e, snapped to the slide's exact catalog length (mm) when it is within SNAP."""
    sp = SLIDES[o['slide']]
    try:
        v = nm.design().unitsManager.evaluateExpression(e, 'mm') * 10
    except Exception:
        return e
    L = next((L for L in sp.get('lengths', ()) if abs(v - L) < SNAP), None)
    return '%g mm' % L if L is not None and abs(v - L) > 1e-9 else e


def has_face(o):
    """The box front itself is the drawer face (wider / taller than the box, same board)."""
    return int(o.get('front', 0)) == 2 and not o.get('ff')


def slide_mode(o):
    """Opening mode or 'Box outside minus slides': the box width comes from a size minus the slide gaps."""
    return o['size'] in (1, MINUS)


def has_slides(o):
    """Opening mode or minus-slides mode, with real slides (not 'No slides')."""
    return slide_mode(o) and not SLIDES[o['slide']].get('none')


def outside_why(o):
    """Why this drawer cannot have its names + slide marks on the outside ('' = it can): every board must be able to
    lie outside face up, so nothing may be cut into an inside face."""
    if int(o['joints']) != 0:
        return 'it needs finger joints'
    if int(o['bottom']) != 0:
        return 'the bottom sits in a groove on the inside (choose Between the 4 walls)'
    if any(div_counts(o)):
        return 'the dividers sit in dados on the inside'
    return ''


def outside_names(o):
    """Names on the outside faces: Engrave part names + the outside box ticked, and the drawer allows it."""
    return bool(o.get('engrave') and o.get('eout')) and not outside_why(o)


def ticks_on(o):
    """Slide line ticks on the inside of the sides: the slide line groove is cut but lies face down in Lay Flat."""
    return bool(o.get('ticks')) and has_slides(o) and bool(o['marks']) and not outside_names(o)


EPOS_KEYS = {0: ('em',), 1: ('eov',), 2: ('ect', 'efo')}


def flush_inset(o):
    """Inset face on a drawer without slides: the box rides on the shelf, so the face is flush with the box
    sides and bottom (the side gap is the reveal there); the inset gap is kept at the top only."""
    return o['size'] == 1 and int(o.get('epos', 0)) == 0 and SLIDES[int(o['slide'])].get('none')


def face_past(o):
    """Face in an opening: how far it reaches past the opening edges, as a {key} expression (inset: negative)."""
    return {0: '-{em}', 1: '{eov}', 2: '{ect} - {efo}'}[int(o['epos'])]


def face_params(o):
    """The drawer's face parameters (key, {key} expression): overhangs past the box sides / top / bottom."""
    if o.get('_face_given'):                      # a bank drawer: worked out from the bank's parameters
        return [('es', o['es']), ('etop', o['etop']), ('eb', o['eb'])]
    if o['size'] == MINUS:
        return [('eb', o['eb']), ('es', '{sg}'), ('etop', '0 mm')]   # the face = the picked size, eb below the box
    if o['size'] == 1:
        if flush_inset(o):
            return [('em', o['em']), ('ep', '-{em}'), ('es', '0 mm'), ('etop', '{ot} + {ep}'), ('eb', '0 mm')]
        return ([(k, o[k]) for k in EPOS_KEYS[int(o['epos'])]] +
                [('ep', face_past(o)), ('es', '{sg} + {ep}'), ('etop', '{ot} + {ep}'), ('eb', '{ob} + {ep}')])
    if o['esame']:
        return [('es', o['es']), ('etop', '0 mm'), ('eb', '0 mm')]
    return [('es', o['es']), ('etop', o['etop']), ('eb', o['eb'])]


def face_mm(o, v):
    """Face overhangs (sides, top, bottom) in mm from the dialog values v (mm)."""
    if o.get('_face_given'):
        return v['es'], v['etop'], v['eb']
    if o['size'] == MINUS:
        return v['sg'], 0, v['eb']
    if o['size'] == 1 and flush_inset(o):
        return 0, v['ot'] - v['em'], 0
    if o['size'] == 1:
        p = {0: -v['em'], 1: v['eov'], 2: v['ect'] - v['efo']}[int(o['epos'])]
        return v['sg'] + p, v['ot'] + p, v['ob'] + p
    return (v['es'], 0, 0) if o['esame'] else (v['es'], v['etop'], v['eb'])
HEIGHTS = ['All the same', 'Graduated (each one taller than the one above)']
SPOS = ['Centred on the sides', 'Typed: line up from the bottom']
VSTOCK = [('1/2" ply (12 mm)', '12 mm'), ('1/4" ply (6 mm)', '6 mm'), ('Other', None)]

# dialog defaults (mm), the last used values are remembered in nm_drawer_last.json.
# Stock: 1/2" Baltic birch ply = 12 mm actual (metric, 9 plies; not 12.7). Groove bottom 1/4" BB = 6 mm,
# false front 3/4" BB = 18 mm. Measure the sheet and set <name>_t if it differs.
DEFAULTS = {
    'size': 0, 'ow': '560 mm', 'oh': '150 mm', 'od': '520 mm', 'slide': 0, 'slide_id': 'lv61080', 'sg': '13.1 mm', 'sl': '500 mm',
    'ot': '6 mm', 'ob': '6.35 mm', 'marks': True, 'spos': 0, 'sh': '46.04 mm',
    'sline': '44 mm', 'sback': '5.2 mm', 'obl': False, 'bl': '17 in',
    # box outside minus slides: the face / space (typed or picked in the model) and what comes off the height
    'mw': '500 mm', 'mh': '150 mm',
    'name': 'Drawer', 'layout': 0, 'joints': 0, 'w': '450 mm', 'd': '400 mm', 'h': '125 mm', 't': '12 mm', 'relief': 1, 'fr': 2.0, 'top': False,
    # glue gap per side (2 Dec 2026): fingers / tabs, bottom groove, divider dados; 0.3 mm/side = 0.6 mm total (21 Dec: 0.25 was still a little tight)
    'jg': '0.3 mm',
    # router bit (2 Dec 2026): the drawer's own, so two sets cut with different bits each keep theirs. 'nmj_bit' =
    # follow the document's bit (what drawers did before). bitname: the tool picked from the NM Shop Library
    # ("T3: Amana 46170-K ..."), '' = a typed size
    'bit': 'nmj_bit', 'bitname': '', 'bitnom': '',
    'bottom': 0, 'bt': '12 mm', 'gd': '6 mm', 'gh': '10 mm',
    'divs': False, 'div_fb': 0, 'div_lr': 0, 'vt': '12 mm', 'vd': '6 mm', 'vdrop': '10 mm',
    'pull': 0, 'pw': '80 mm', 'pd': '25 mm', 'hl': '100 mm', 'hh': '30 mm', 'pz': '40 mm',
    # notch pull (0.9.0): the kitchen-island handle, 5 x 1 3/4 in, 1/2 in corners, 1/4 in where it meets the top edge
    'uw': '127 mm', 'uh': '44.45 mm', 'ur': '12.7 mm', 'ue': '6.35 mm',
    'ff': False, 'ft': '18 mm', 'fs': '10 mm', 'ftop': '10 mm', 'fb': '10 mm', 'holes': 2, 'hd': '4.5 mm',
    'flat': False, 'nd': 1, 'heights': 0, 'step': '25 mm', 'rev': '3.175 mm', 'units': 0,
    # rows / columns (1 Dec 2026): drawers across each row, top row first ("2, 1" = 2 on top, 1 below), and the
    # partition between two drawers side by side (their slides mount on it)
    'cols': '1', 'pt': '18 mm',
    # Multiple (1 Dec 2026, box sizes / minus slides): a grid, rows below each other, columns side by side; each cell
    # [ticked, width, height] (unticked = that space left empty), top row first; the gap between them
    'multi': False, 'grows': 1, 'gcols': 2, 'grid': [], 'cgap': '3.175 mm',
    'single_name': '',      # Multiple: the Name field's own text (the group is called GRID_NAME, each drawer its own)
    # box front = drawer face (0.9.0): overhangs (box sizes), joint into the face, place in the opening
    'front': 0, 'es': '13.1 mm', 'etop': '50.8 mm', 'eb': '6.35 mm', 'esame': False, 'ejoint': 0, 'efrac': 0.75,
    'epos': 0, 'em': '3.175 mm', 'eov': '9.525 mm', 'ect': '18 mm', 'efo': '1.5875 mm', 'et': '12 mm',
    # engraved part names (0.10.0): single-stroke letters on each board's inside face, 1/4 in high
    'engrave': False, 'eh': '6.35 mm',
    # 2 Dec 2026: eout = names on the outside faces, so Lay Flat puts the outside up and the slide line grooves get
    # cut (only a drawer with nothing to cut inside: outside_ok). ticks = short slide line ticks on the inside of
    # the sides to transfer by hand. Drawers made before have neither (nm_edit.current: ticks off).
    'eout': False, 'ticks': True,
}
DROPDOWNS = ('size', 'slide', 'spos', 'heights', 'layout', 'joints', 'relief', 'bottom', 'pull', 'holes', 'front',
             'ejoint', 'epos')
FACE_KEYS = ('es', 'etop', 'eb', 'em', 'eov', 'ect', 'efo', 'et')
OPENING_KEYS = ('ow', 'oh', 'od', 'sg', 'sl', 'ot', 'ob')
MARK_KEYS = ('sh', 'sline', 'sback')
MINUS_KEYS = ('mw', 'mh')          # 'mhl' (Box height less) is gone: pick the right face / edge or type a sum
VALUE_KEYS = OPENING_KEYS + MARK_KEYS + MINUS_KEYS + ('bl', 'w', 'd', 'h', 't', 'bt', 'gd', 'gh', 'vt', 'vd', 'vdrop', 'pw', 'pd', 'hl', 'hh', 'pz',
              'uw', 'uh', 'ur', 'ue', 'ft', 'fs', 'ftop', 'fb', 'hd', 'step', 'rev', 'eh', 'pt', 'cgap', 'jg') + FACE_KEYS

# Units toggle (dialog only): plain sizes are shown in mm or inches. Formulas stay as they are. Fusion reads both, so
# the parameters simply get what the dialog shows (e.g. "17.7165 in").
UNITS = ['mm (metric)', 'inch (imperial)']
UNITS_TIP = 'Show the sizes in mm or in inches. Switching converts every plain size in the dialog; you can ' \
            'always type either (e.g. 450 mm or 17.75 in).'
PLAIN = re.compile(r'^\s*[-+]?(\d+\.?\d*|\.\d+)\s*(mm|cm|m|in|inch|ft|")?\s*$')


BARE = re.compile(r'^\s*([-+]?(?:\d+\.?\d*|\.\d+))\s*$')
SUM = re.compile(r'^[\d\s.+\-*/()]*\d[\d\s.+\-*/()]*$')     # plain numbers and + - * / ( ) only


def dexpr(inputs, k):
    """The text of size input k with its unit made explicit. The size inputs take the dialog's units (to_units
    sets their unitType), so Fusion itself turns a typed "16" into "16 in" (Units = inch) or "16 mm"; a number
    without a unit that still comes through follows the Units dropdown too."""
    e = _gi(inputs, k).expression
    m = BARE.match(e)
    if m:
        return m.group(1) + (' in' if inch(inputs) else ' mm')
    if SUM.match(e):              # sums without units ("17 - 1/4", "468 - 2 * 6.35"): in the dialog's units
        return '(%s) * 1 %s' % (e.strip(), 'in' if inch(inputs) else 'mm')
    return e


def inch(inputs):
    u = inputs.itemById('units')
    return bool(u and u.selectedItem and u.selectedItem.index == 1)


def fmt(v_mm, inches):
    """A length in mm as dialog text: mm to 0.01, or inches to 0.0001 (exact when it is a multiple of 1/64)."""
    if inches:
        x = v_mm / 25.4
        r = round(x * 64) / 64
        x = r if abs(x - r) < 1e-6 else round(x, 4)
        return ('%.6f' % x).rstrip('0').rstrip('.') + ' in'
    return ('%.2f' % v_mm).rstrip('0').rstrip('.') + ' mm'


def to_units(inputs, ids, memo):
    """Shows every plain size among the value inputs ids in the dialog's units. memo remembers the text before a
    switch, so switching back gives exactly what was there (when the value wasn't touched in between)."""
    um = nm.design().unitsManager
    inches = inch(inputs)
    for k in ids:
        inp = _gi(inputs, k)
        if not inp:
            continue
        try:
            inp.unitType = 'in' if inches else 'mm'       # a plain number typed from now on is in the dialog's units
        except Exception:
            pass
        e = inp.expression
        back = memo.get(k)
        if back and back[0] == e:
            new = back[1]
        elif PLAIN.match(e):
            try:
                was = e + (' mm' if inches else ' in') if BARE.match(e) else e   # plain number: the old units
                new = fmt(um.evaluateExpression(was, 'mm') * 10, inches)
            except Exception:
                continue
        else:
            continue
        if new != e:
            inp.expression = new
            memo[k] = (new, e)
# user parameter comments (Change Parameters)
COMMENTS = {
    'ow': 'cabinet opening width', 'oh': 'cabinet opening height',
    'od': 'cabinet opening depth (reference only: the box depth = the slide length)',
    'sg': 'slide gap per side (box width = opening or face - 2 x this)',
    'mw': 'face / space width, typed or picked in the model (box width = this - 2 x the slide gap)',
    'mh': 'face / space height, typed or picked in the model (box height = this - the height less)',
    'sl': 'slide length (= box depth unless the box has its own length)',
    'bl': 'box length (the sides), its own, not the slide length',
    'sh': 'slide height (Lee Valley 61080: 1 13/16 in)',
    'sline': 'top of the drawer slide, up from the bottom of the box sides',
    'sback': 'slide line mark: starts this far back from the box front (and ends as far from the back)',
    'smw': 'slide line mark: groove height, centred on the slide centre line (hidden under the slide)',
    'smd': 'slide line mark: groove depth into the outside of the sides',
    'ot': 'gap above the box in the opening', 'ob': 'gap below the box in the opening',
    'w': 'outside width (left to right)', 'd': 'outside depth (front to back)', 'h': 'outside height (sides)',
    't': 'board thickness (sides, front, back)', 'bt': 'bottom thickness', 'tt': 'top thickness',
    'gd': 'groove depth into the sides', 'gh': 'groove: bottom edge of the sides to the bottom panel',
    'jg': 'glue gap per side (fingers, tabs, grooves, dados; 0.3 mm = 0.6 mm total play)',
    'bit': 'router bit diameter (dogbones / T-bones, groove and dado widths)',
    'gg': 'groove clearance per side (above and below the panel)', 'gw': 'groove width (bottom + clearance, at least the bit)', 'ge': 'room at the panel edges (groove / dado ends)',
    'gc': 'bottom panel corner chamfer (clears the round groove ends the bit leaves)',
    'vt': 'divider thickness', 'vd': 'dado depth for the dividers',
    'vw': 'dado and half-lap notch width (divider + clearance, at least the bit)',
    'vc': 'divider ends step back this much inside the dados (clears the round dado ends the bit leaves)', 'vdrop': 'dividers lower than the top by',
    'pw': 'finger pull width', 'pd': 'finger pull depth (at most half the width)',
    'hl': 'hand hole length', 'hh': 'hand hole height', 'pz': 'hand hole centre below the top edge',
    'uw': 'notch pull width', 'uh': 'notch pull depth below the top edge', 'ur': 'notch pull radius at its bottom corners',
    'ue': 'notch pull radius where it meets the top edge (0 = sharp)',
    'ft': 'false front thickness', 'fs': 'false front overhang left and right', 'ftop': 'false front overhang at the top',
    'fb': 'false front overhang at the bottom', 'hd': 'screw hole diameter (box front)',
    'step': 'each drawer this much higher than the one above it', 'rev': 'gap between the faces / false fronts (1/8 in)',
    'hx': 'screw holes in from the sides', 'hz': 'screw holes in from the top and bottom',
    'es': 'face past the box sides, left and right', 'er': 'face past the right box side (side by side in a bank)',
    'ffr': 'false front past the right box side (side by side in a bank)',
    'pt': 'partition between two drawers side by side (their slides mount on it)',
    'cgap': 'grid: space between two drawers side by side and between the rows', 'etop': 'face above the top of the box sides',
    'eb': 'face below the bottom of the box sides', 'et': 'drawer face thickness (the box front)', 'fd': 'depth of the blind slots in the face (tabs of the sides / bottom)',
    'em': 'inset face: gap to the opening, all round', 'eov': 'partial overlay: face laps the opening edge by this',
    'ect': 'full overlay: cabinet board thickness (the face covers it)', 'efo': 'full overlay: face this much short of the cabinet outside',
    'ep': 'face past the opening edges (negative = inside it)',
    # lids (NM Small Box, 13 Dec 2026; NM Drawer itself never makes these)
    'lt': 'lid thickness',
    'lw': 'sliding lid: groove width = the lid edge that runs in it (less than the lid: the lid edges are rabbeted '
          'on the underside)',
    'la': 'sliding lid: wall material above the groove',
    'lgd': 'sliding lid: groove depth into the walls',
    'lgt': 'sliding lid: slide gap, the TOTAL play of the lid edge in its groove (half above, half below it)',
    'lg': 'sliding lid: play per side in the groove, above and below the lid edge (half the slide gap)',
    'lsp': 'sliding lid: side play PER SIDE between each lid edge and its groove bottom (total side-to-side play = 2 x '
           'this; a board thicker than typed makes the grooves deeper and the play bigger)',
    'lgw': 'sliding lid: groove width as cut (lid edge + 2 x play, at least the bit)',
    'lz': 'sliding lid: groove bottom, up from the bottom edge of the walls',
    'lzb': 'sliding lid: underside of the lid',
    'lh': 'sliding lid: height of the lowered front (and back) wall the lid slides over',
    'lc': 'sliding lid: corner chamfer at the stop end (clears the round groove corners the bit leaves; follows '
          'the end room ge and the side play lsp)',
    'lr': 'sliding lid: corner round at the stop end, the smallest radius that clears what the chamfer lc clears '
          '(the round ends the bit leaves where the grooves stop)',
    'lpw': 'sliding lid finger pull: slot width along the slide (its ends round, radius half this)',
    'lpd': 'sliding lid finger pull: slot depth into the lid top',
    'lpe': 'sliding lid finger pull: slot in from the lid end it slides out at',
    'lpl': 'sliding lid finger pull: slot length across the lid (50 mm, less on a narrow lid); scooped pull: the '
           'scoop width across',
    'lsl': 'sliding lid scooped pull: scoop length along the slide (its end rim {lpe} in from the lid end)',
    'lse': 'sliding lid scooped pull: deepest point in from the scoop end rim (1/4 of its length: steep end wall, '
           'long gentle inner slope)',
    'lsr': 'sliding lid scooped pull: height above the lid top of the line the scoop section turns round (the side '
           'walls are arcs of radius {lsr} + depth, so the scoop is {lpl} wide where it is {lpd} deep)',
    'fw': 'target finger width (the count follows each edge: an odd number of equal fingers, about this wide)',
}


def mm_in(x):
    """A small length (mm) in words, mm first and inches in brackets: '0.6 mm (0.024 in)' (NM Small Box lines)."""
    v = x / 25.4
    i = ('%.*f' % (3 if 0 < abs(v) < 0.1 else 2, v)).rstrip('0').rstrip('.') or '0'
    return '%s mm (%s in)' % (('%.1f' % x).rstrip('0').rstrip('.') or '0', i)


PULL_END = 12.0     # mm: the finger pull slot starts this far in from the lid end (parameter lpe)
# Round lid stop corners (14 Dec). Why the chamfer lc exists: where a lid groove stops inside a wall, the bit leaves
# its end corners round (radius bit / 2, in the wall's own plane). Seen from above, from the lid corner that keeps out
# a strip p = lgd - ge deep (the lid's stop end inside the stop wall's groove: that end stops {ge} short of its bottom)
# and q = bit / 2 - lsp + 0.3 mm long (the round groove end reaches bit / 2 in from the side groove bottom; the lid's
# side edge stops {lsp} short of that), or either way round (the round end in the side wall): p' = lgd - lsp deep,
# q' = bit / 2 - ge + 0.3 mm long. p + q = p' + q', so lc = p + q is the 45 deg cut through both far corners. A round
# of radius R clears a point (p, q) when (R - p)^2 + (R - q)^2 >= R^2, so the smallest R = p + q + sqrt(2 p q) =
# lc + sqrt(2 p q), with the larger of p q and p' q' (12.45 mm for the 1/4" bit, a 6 mm groove and lsp = ge; 1.67 x lc).
# 16 Dec: the side edges stop {lsp} (side play, default 0.3 mm) short, the stop end still {ge}; before, {ge} both ways
# and the two points were one. Both are hidden under the walls when the lid is in (the walls' inside corner, p x p'
# from the lid corner, stays outside the cut). A convex round: any bit cuts it.
LID_ROUND = ('{lc} + 1 mm * sqrt(2 * max(max({lgd} - {ge}; 0 mm) / 1 mm * max({bit} / 2 - {lsp} + 0.3 mm; 0 mm) / 1 mm; '
             'max({lgd} - {lsp}; 0 mm) / 1 mm * max({bit} / 2 - {ge} + 0.3 mm; 0 mm) / 1 mm))')
LID_CHAMFER = '{lgd} - {ge} - {lsp} + {bit} / 2 + 0.3 mm'      # lc = p + q (before 16 Dec: {lgd} - 2 * {ge} + ...)


def lid_round_mm(lgd, bit, ge=1.0, lsp=None):
    """LID_ROUND in mm (check / tests). lsp: the side play per side (None = ge, boxes before 16 Dec)."""
    lsp = ge if lsp is None else lsp
    lc = lgd - ge - lsp + bit / 2 + 0.3
    pq = max(max(lgd - ge, 0.0) * max(bit / 2 - lsp + 0.3, 0.0), max(lgd - lsp, 0.0) * max(bit / 2 - ge + 0.3, 0.0))
    return lc + math.sqrt(2 * pq)


def lid_pull(o):
    """Sliding lid with a finger pull slot in its top at the pull end (NM Small Box: right / front)."""
    return lid_kind(o) == 'slide' and bool(o.get('lpull'))


# Scooped pull (16 Dec 2026): instead of the flat-floored slot, a smooth thumb dish. Along the slide its section is two
# arcs that meet level at the deepest point: a long flat arc from the inner rim (the thumb slides in) and a short, steeper
# one up to the end rim, {lpe} in from the lid end. Deepest point {lse} = 1/4 of the length {lsl} in from the end rim.
# That section is turned round a line along the slide {lsr} above the lid top (a revolve cut), so every section across is
# an arc too: the walls slope all round (no vertical wall anywhere), the outline is a smooth rounded "thumbnail", widest
# ({lpl}) where it is deepest ({lpd} = 1/3 of the lid). One sketch + one revolve, all dimensioned from parameters, so it
# follows Change Parameters. Cut with the job's flat bit by a 3D toolpath (NM Sheet Setup "Scooped pull").
SCOOP_LEN = '38 mm'     # default length along the slide (12 mm lid: 4 mm deep, end wall 46 deg, inner slope 16 deg)
SCOOP_DEEP = 0.25       # deepest point at this share of the length, from the end rim
SCOOP_END_MAX = 60.0    # deg: the end wall at most this steep (a thumb must still get under it; the bit leaves steps)
SCOOP_SIDE_MAX = 45.0   # deg: the side walls at most this steep where the scoop is deepest


def lid_scoop(o):
    """The finger pull is a scooped dish (NM Small Box 'Scooped pull'), not the flat slot."""
    return lid_pull(o) and bool(o.get('lscoop'))


def _wall_deg(run, d):
    """Angle (deg) at the rim of an arc that is level at depth d and reaches the top run further on."""
    if run <= 0 or d <= 0:
        return 90.0
    return math.degrees(math.asin(min(1.0, 2.0 * d * run / (run * run + d * d))))


def scoop_mm(lsl, lpd, lpl):
    """The scoop in numbers (mm, deg) from its length, depth and width: end / inner run, their arc radii, the turning
    radius height lsr, the wall angles at the rim (end, inner slope, sides where deepest)."""
    le = SCOOP_DEEP * lsl
    li = lsl - le
    u = lpl / 2.0
    out = {'le': le, 'li': li, 're': (le * le + lpd * lpd) / (2 * lpd) if lpd > 0 else 0.0,
           'ri': (li * li + lpd * lpd) / (2 * lpd) if lpd > 0 else 0.0,
           'lsr': u * u / (2 * lpd) - lpd / 2 if lpd > 0 else 0.0,
           'end_deg': _wall_deg(le, lpd), 'inner_deg': _wall_deg(li, lpd), 'side_deg': _wall_deg(u, lpd)}
    return out


def scoop_min_len(lpd):
    """The shortest scoop whose end wall is at most SCOOP_END_MAX: run le >= lpd * k (2 k / (k^2 + 1) = sin)."""
    s = math.sin(math.radians(SCOOP_END_MAX))
    return lpd * (1 + math.sqrt(1 - s * s)) / s / SCOOP_DEEP


def scoop_min_width(lpd):
    s = math.sin(math.radians(SCOOP_SIDE_MAX))
    return 2 * lpd * (1 + math.sqrt(1 - s * s)) / s


def pull_across(o):
    """{key} expression of the sliding lid's width across the slide (the slot length is a share of it)."""
    return ('{d} - 2 * {t} + 2 * {lgd} - 2 * {lsp}' if lid_x(o) else '{w} - 2 * {t} + 2 * {lgd} - 2 * {lsp}')


def pull_slot(o):
    """(x0, x1, y0, y1) {key} expressions of the finger pull slot's outline in plan (its round ends inside)."""
    if lid_x(o):              # pull end = the right end (x = w); the slot runs across in Y, centred
        return ('{w} - {lpe} - {lpw}', '{w} - {lpe}', '{d} / 2 - {lpl} / 2', '{d} / 2 + {lpl} / 2')
    return ('{w} / 2 - {lpl} / 2', '{w} / 2 + {lpl} / 2', '{lpe}', '{lpe} + {lpw}')    # pull end = the front (y = 0)


def lid_kind(o):
    """'straight' (a plain board on top, lifts off) / 'slide' (in grooves near the top of the walls) / '' (none, or
    the finger-jointed Top board: o['top']). Only NM Small Box sets o['lid']; NM Drawer never does."""
    k = o.get('lid') or ''
    return k if k in ('straight', 'slide') else ''


def lid_butt(o):
    """Sliding lid: True = butt (in from one end, stops in the far wall's groove), False = through."""
    return int(o.get('lslide', 0)) == 1


def lid_x(o):
    """Sliding lid: True = it slides along X (left / right: grooves in the front and back, the sides lowered; build
    it with layout 1, sides between the front & back, so the front and back run the full width); False = along Y
    (front / back: grooves in the sides, the front (and back) lowered), as before."""
    return o.get('laxis') == 'x'


def lid_low(o):
    """The walls built lower for a sliding lid (it passes over them): Y: the front (through: + the back);
    X: the right side (through: + the left). Butt: the lid stops in the far wall's groove (back / left)."""
    if lid_kind(o) != 'slide':
        return ()
    if lid_x(o):
        return ('Right',) if lid_butt(o) else ('Left', 'Right')
    return ('Front',) if lid_butt(o) else ('Front', 'Back')


def wall_top(o):
    """Top of the room inside the box as a {key} expression: under the Top board, under a sliding lid, or the top
    of the walls. The dividers stop below it."""
    if o['top']:
        return '{h} - {tt}'
    if lid_kind(o) == 'slide':
        return '{lzb}'
    return '{h}'

HERE = os.path.dirname(os.path.abspath(__file__))
LAST = os.path.join(HERE, 'nm_drawer_last.json')
PRESETS = os.path.join(HERE, 'nm_drawer_presets.json')     # {name: dialog values}, saved from the dialog
PICK, BUILTIN = '(pick a preset)', 'Defaults (built in)'
nm = None           # the NMJoinery module (set by register)
note = ''           # one-line message from the preset buttons, shown under the dialog
applying = False    # True while a preset fills the dialog (skip the Changed side effects)


def div_counts(o):
    """(front-to-back, left-to-right) dividers that get built: none while the Dividers box is unticked (the counts
    are kept for when it is ticked again)."""
    return (int(o['div_fb']), int(o['div_lr'])) if o.get('divs', True) else (0, 0)


def bit_mm(o):
    """The drawer's bit in mm (the document's nmj_bit when it follows that; 6.35 when the design has none yet)."""
    e = (o.get('bit') or 'nmj_bit').strip()
    try:
        return nm.design().unitsManager.evaluateExpression(e, 'mm') * 10
    except Exception:
        if e == 'nmj_bit':
            return 6.35
        raise


def bit_comment(o):
    """Parameter comment for <name>_bit: which bit, by number and description when it was picked from the library."""
    if o.get('bitname'):
        return 'router bit %s%s (dogbones, groove, dados)' % (o['bitname'], measured_note(o))
    if (o.get('bit') or 'nmj_bit').strip() == 'nmj_bit':
        return 'router bit: follows the document bit nmj_bit (dogbones, groove, dados)'
    return 'router bit %s, no tool picked (dogbones, groove, dados)' % o['bit']


def jg_comment(e):
    """Parameter comment for <name>_jg from its value: 'glue gap per side (0.125 mm = 0.25 mm total play; fingers,
    tabs, grooves, dados)'. Not a size (no design yet, a typo): the plain words."""
    try:
        x = nm.design().unitsManager.evaluateExpression(e, 'mm') * 10
        f = lambda v: ('%.3f' % v).rstrip('0').rstrip('.') or '0'
        return 'glue gap per side (%s mm = %s mm total play; fingers, tabs, grooves, dados)' % (f(x), f(2 * x))
    except Exception:
        return COMMENTS['jg']


def bit_nom_mm(o):
    """The library size of the picked tool in mm, or None."""
    try:
        return nm.design().unitsManager.evaluateExpression(o['bitnom'], 'mm') * 10 if o.get('bitnom') else None
    except Exception:
        return None


def measured_note(o, short=False):
    """', measured 6.30 mm (library 6.35 mm)' when the diameter typed differs from the library's."""
    n = bit_nom_mm(o)
    try:
        d = bit_mm(o)
    except Exception:
        return ''
    if n is None or abs(d - n) < 0.005:
        return ''
    return ', measured (library %.2f mm)' % n if short else ', measured %.2f mm (library %.2f mm)' % (d, n)


def bit_line(o):
    """The result / log line that says which bit the drawer is drawn for."""
    d = bit_mm(o)
    if o.get('bitname'):
        return 'Router bit %s (%.2f mm%s): dogbones, groove and dados are drawn for it' % (
            o['bitname'], d, measured_note(o, short=True))
    if (o.get('bit') or 'nmj_bit').strip() == 'nmj_bit':
        return 'Router bit: the document bit nmj_bit (%.2f mm); no tool picked, check it is the bit in the collet' % d
    return 'Router bit %.2f mm (typed, no tool picked): check it is the bit in the collet' % d


def bit_problems(o):
    try:
        d = bit_mm(o)
    except Exception:
        return ['Router bit: type a size, e.g. 1/4 in or 6.35 mm.']
    if not 1 <= d <= 25.4:
        return ['Router bit must be 1 to 25.4 mm (1 in): check the size.']
    n = bit_nom_mm(o)
    if o.get('bitname') and n is not None and abs(d - n) > 0.5:
        t = o['bitname'].split(':')[0]
        return ['Router bit: Bit diameter %.2f mm does not fit %s, which is %.2f mm in your tool library. Type what '
                'your caliper reads on %s (it can differ up to 0.5 mm from %.2f), or pick the bit you really use in '
                'Router bit.' % (d, t, n, t, n)]
    return []


def needs_jg(o):
    """The glue gap is used: NM finger / tab joints, a grooved bottom or dividers in dados."""
    return int(o['joints']) == 0 or int(o['bottom']) == 1 or any(div_counts(o)) or lid_kind(o) == 'slide'


def upgrade(raw):
    """Saved dialog values (last used or a preset) -> a full set, older files included."""
    d = dict(DEFAULTS)
    raw = dict(raw)
    if 'div' in raw and 'div_fb' not in raw:          # before 2026-11-21: one direction + a count
        n = raw.get('div_n', 1)
        raw['div_fb'], raw['div_lr'] = {1: (n, 0), 2: (0, n)}.get(raw['div'], (0, 0))
    if 'divs' not in raw:                             # before the Dividers checkbox (1 Dec 2026): on when counted
        raw['divs'] = bool(raw.get('div_fb') or raw.get('div_lr'))
    if 'front' not in raw:                            # before 0.9.0: a false front or not
        raw['front'] = 1 if raw.get('ff') else 0
    d.update({k: v for k, v in raw.items() if k in DEFAULTS})
    if 'et' not in raw:                               # before the face had its own thickness: the board's
        d['et'] = d['t']
    d['slide'] = slide_index(raw)                     # by id: the slide list can grow without moving saved drawers
    d['slide_id'] = SLIDES[d['slide']]['id']
    return d


def load_last():
    try:
        with open(LAST) as f:
            return upgrade(json.load(f))
    except Exception:
        return dict(DEFAULTS)


def load_presets():
    try:
        with open(PRESETS) as f:
            raw = json.load(f)
        return {k: upgrade(v) for k, v in raw.items() if isinstance(v, dict)}
    except Exception:
        return {}


def save_presets(p):
    with open(PRESETS, 'w') as f:
        json.dump(p, f, indent=1, sort_keys=True)


def save_last(o):
    try:
        with open(LAST, 'w') as f:
            json.dump(o, f, indent=1)
    except Exception:
        pass


def unique_prefix(des, name):
    slug = re.sub(r'[^a-z0-9]', '', name.lower()) or 'drawer'
    if slug[0].isdigit():
        slug = 'd' + slug
    up = des.userParameters
    pre, n = slug + '_', 2
    while up.itemByName(pre + 'w') or up.itemByName(pre + 't'):
        pre, n = '%s%d_' % (slug, n), n + 1
    return pre


class Maker:
    """Fully dimensioned sketches + extrudes in one component. Expressions use {key} for the drawer's own
    parameters (expanded to <prefix>key)."""
    def __init__(self, comp, pre):
        self.comp, self.pre = comp, pre
        self.um = nm.design().unitsManager
        self.placed = {}

    def x(self, e):
        return re.sub(r'\{(\w+)\}', lambda m: self.pre + m.group(1), e)

    def ev(self, e):
        return self.um.evaluateExpression(e, 'cm')

    def dim(self, sk, a, b, ori, expr, tp):
        """Distance a-b along ori = expr (signed: negative means b lies on the minus side)."""
        v = self.ev(expr)
        gc = sk.geometricConstraints
        if abs(v) < 1e-7:
            (gc.addVerticalPoints if ori == DIM_H else gc.addHorizontalPoints)(a, b)
            return
        d = sk.sketchDimensions.addDistanceDimension(a, b, ori, tp)
        if v < 0:
            m = re.fullmatch(r'-\((.*)\)', expr)
            expr = m.group(1) if m and expr.count('(') == 1 else '-(%s)' % expr
        d.parameter.expression = expr

    def place(self, sk, pt, X, Y):
        """Puts pt at (X, Y) from the sketch origin. A point that shares X or Y with one placed before in this
        sketch is aligned to it instead (Fusion calls a second dimension to the same x 'over constrained')."""
        o = sk.originPoint
        g = pt.geometry
        done = self.placed.setdefault(sk.entityToken, [])
        gc = sk.geometricConstraints
        same = [q for q, qx, qy in done if qx == X]
        if same:
            gc.addVerticalPoints(same[0], pt)
        else:
            self.dim(sk, o, pt, DIM_H, X, P3(g.x / 2, g.y - 0.8, 0))
        same = [q for q, qx, qy in done if qy == Y]
        if same:
            gc.addHorizontalPoints(same[0], pt)
        else:
            self.dim(sk, o, pt, DIM_V, Y, P3(g.x - 0.8, g.y / 2, 0))
        done.append((pt, X, Y))

    def rect(self, sk, X0, Y0, X1, Y1):
        """Rectangle between two corners given as signed sketch-space expressions."""
        ev = self.ev
        p0, p1 = P3(ev(X0), ev(Y0), 0), P3(ev(X1), ev(Y1), 0)
        lines = sk.sketchCurves.sketchLines.addTwoPointRectangle(p0, p1)
        pts = []
        for i in range(lines.count):
            for p in (lines.item(i).startSketchPoint, lines.item(i).endSketchPoint):
                if p not in pts:
                    pts.append(p)
        near = lambda q: min(pts, key=lambda p: p.geometry.distanceTo(q))
        a, b = near(p0), near(p1)
        self.place(sk, a, X0, Y0)
        self.dim(sk, a, b, DIM_H, '(%s) - (%s)' % (X1, X0), P3((p0.x + p1.x) / 2, p1.y + 0.8, 0))
        self.dim(sk, a, b, DIM_V, '(%s) - (%s)' % (Y1, Y0), P3(p1.x + 0.8, (p0.y + p1.y) / 2, 0))

    def circle(self, sk, X, Y, dia):
        c = sk.sketchCurves.sketchCircles.addByCenterRadius(P3(self.ev(X), self.ev(Y), 0), self.ev(dia) / 2)
        self.place(sk, c.centerSketchPoint, X, Y)
        dd = sk.sketchDimensions.addDiameterDimension(c, P3(self.ev(X) + self.ev(dia), self.ev(Y) + 0.5, 0))
        dd.parameter.expression = dia
        return c

    def extrude(self, sk, op, z0=None, z1=None, parts=None, through=None):
        """through = full length of a cut both ways from the sketch plane (through-all 'symmetric' only cut one way)."""
        profs = adsk.core.ObjectCollection.create()
        for one in (sk if isinstance(sk, (list, tuple)) else [sk]):    # several sketches on one plane: one feature
            if isinstance(one, adsk.fusion.Profile):                  # one picked region of a sketch
                profs.add(one)
                continue
            for i in range(one.profiles.count):
                profs.add(one.profiles.item(i))
        ext = self.comp.features.extrudeFeatures
        ei = ext.createInput(profs, op)
        if through:
            ei.setSymmetricExtent(VI(self.x(through)), True)
        else:
            if z0 != '0':
                ei.startExtent = adsk.fusion.OffsetStartDefinition.create(VI(z0))
            ei.setDistanceExtent(False, VI('(%s) - (%s)' % (z1, z0)))
        if parts:
            ei.participantBodies = parts
        return ext.add(ei)

    def box(self, name, x0, y0, x1, y1, z0, z1, op=NEW, parts=None):
        """Plan rectangle on XY, extruded from z0 to z1. op=CUT cuts only the participant bodies."""
        x0, y0, x1, y1, z0, z1 = [self.x(e) for e in (x0, y0, x1, y1, z0, z1)]
        sk = self.comp.sketches.add(self.comp.xYConstructionPlane)
        sk.name = 'Sk ' + name
        self.rect(sk, x0, y0, x1, y1)
        f = self.extrude(sk, op, z0, z1, parts)
        f.name = name
        if op == NEW:
            b = f.bodies.item(0)
            b.name = name
            return b
        return f

    def front_sketch(self, name):
        """Sketch on the XZ plane (the front face, y = 0). Sketch x = world x, sketch y = minus world z."""
        sk = self.comp.sketches.add(self.comp.xZConstructionPlane)
        sk.name = 'Sk ' + name
        return sk

    def front_rect(self, sk, x0, z0, x1, z1):
        self.rect(sk, self.x(x0), '-(%s)' % self.x(z0), self.x(x1), '-(%s)' % self.x(z1))

    def front_circle(self, sk, x, z, dia):
        self.circle(sk, self.x(x), '-(%s)' % self.x(z), self.x(dia))

    def side_sketch(self, name):
        """Sketch on the YZ plane (x = 0). Sketch x = minus world z, sketch y = world y."""
        sk = self.comp.sketches.add(self.comp.yZConstructionPlane)
        sk.name = 'Sk ' + name
        return sk

    def side_rect(self, sk, y0, z0, y1, z1):
        self.rect(sk, '-(%s)' % self.x(z0), self.x(y0), '-(%s)' % self.x(z1), self.x(y1))

    def side_circle(self, sk, y, z, dia):
        self.circle(sk, '-(%s)' % self.x(z), self.x(y), self.x(dia))

    def notch_pull(self, top, edge_rounds, sk, cx='{w} / 2'):
        """U-notch pull down from the top edge (z = top) of the front, centred, {uw} wide, {uh} deep, bottom corners
        {ur}, and (edge_rounds) {ue} rounds where it meets the top edge. Each piece is its own sketch (as in notch()), so
        a resize never splits a region and leaves part of the cut behind. Returns what extrude() takes."""
        x0, x1 = '%s - {uw} / 2' % cx, '%s + {uw} / 2' % cx
        zb, above = '%s - {uh}' % top, '%s + 1 mm' % top
        self.front_rect(sk, x0, '%s + {ur}' % zb, x1, above)                   # full width, above the round corners
        out = [sk]
        sk = self.front_sketch('Pull middle')
        self.front_rect(sk, '%s + {ur}' % x0, zb, '%s - {ur}' % x1, above)     # between the round corners, to the bottom
        out.append(sk)
        for tag, xc in (('left', '%s + {ur}' % x0), ('right', '%s - {ur}' % x1)):
            sk = self.front_sketch('Pull corner ' + tag)
            self.front_circle(sk, xc, '%s + {ur}' % zb, '2 * {ur}')
            out.append(sk)
        if edge_rounds:   # the corner of the top edge: a square {ue} x 2{ue} minus a circle; keep the region outside it
            for tag, xa, xb, xc in (('left', '%s - {ue}' % x0, x0, '%s - {ue}' % x0),
                                    ('right', x1, '%s + {ue}' % x1, '%s + {ue}' % x1)):
                sk = self.front_sketch('Pull edge round ' + tag)
                self.front_rect(sk, xa, '%s - {ue}' % top, xb, '%s + {ue}' % top)
                self.front_circle(sk, xc, '%s - {ue}' % top, '2 * {ue}')
                r = self.ev(self.x('{ue}'))
                want = (2 - math.pi / 4) * r * r                # the square's area outside the quarter circle
                out.append(min((sk.profiles.item(i) for i in range(sk.profiles.count)),
                               key=lambda p: abs(p.areaProperties().area - want)))
        return out

    def notch(self, name, side, a0, a1, z_floor, z_open, relief):
        """Half-lap notch: a0..a1 across (x on the front plane, y on the side plane), from z_floor to z_open, plus the
        bit relief in its two inside corners (at z_floor): dogbone / T-bone sideways (into the walls) / deep (past
        the floor), the same choices as the finger joints. Returns the sketches: the notch and each relief circle get
        their own, because with thin dividers the circles overlap each other and the notch, and a sketch whose regions
        split up after a resize would leave part of the cut behind."""
        new = self.front_sketch if side == 'front' else self.side_sketch
        rect, circ = (self.front_rect, self.front_circle) if side == 'front' else (self.side_rect, self.side_circle)
        sk = new(name)
        rect(sk, a0, z_floor, a1, z_open)
        sks = [sk]
        if relief == 0:
            return sks
        r = '{bit} / 2'
        k1, k2 = {3: ('', r), 4: (r, '')}.get(relief, ('{bit} / 2 / sqrt(2)',) * 2)
        up = self.ev(self.x(z_open)) > self.ev(self.x(z_floor))
        for a, sgn, tag in ((a0, '+', 'a'), (a1, '-', 'b')):     # into the notch along the floor
            ca = '%s %s %s' % (a, sgn, k1) if k1 else a
            cz = '%s %s %s' % (z_floor, '+' if up else '-', k2) if k2 else z_floor
            sks.append(new('%s relief %s' % (name, tag)))
            circ(sks[-1], ca, cz, '{bit}')
        return sks

    def body(self, name):
        return self.comp.bRepBodies.itemByName(name)

    def corner_fillet(self, body, axis, expr, name, keep=None):
        """Round of radius {expr} on the body's straight edges along axis (0 x, 1 y, 2 z) that keep(edge) allows: the
        rounded version of corner_chamfer (NM Small Box: the sliding lid's stop corners)."""
        edges = adsk.core.ObjectCollection.create()
        for e in body.edges:
            a, b = e.startVertex.geometry, e.endVertex.geometry
            d = [abs(b.x - a.x), abs(b.y - a.y), abs(b.z - a.z)]
            if d[axis] > 1e-6 and sum(d) - d[axis] < 1e-6 and (keep is None or keep(e)):
                edges.add(e)
        ff = self.comp.features.filletFeatures
        fi = ff.createInput()
        try:
            fi.edgeSetInputs.addConstantRadiusEdgeSet(edges, VI(self.x(expr)), False)
        except AttributeError:            # older API
            fi.addConstantRadiusEdgeSet(edges, VI(self.x(expr)), False)
        f = ff.add(fi)
        f.name = name
        return f

    def corner_chamfer(self, body, axis, expr, name, keep=None):
        """45-degree chamfer of {expr} on the body's straight edges along axis (0 x, 1 y, 2 z): the corners of a
        panel that sits in grooves. The bit leaves a round end (its radius) where a groove stops inside a board, and a
        square panel corner would hit it, the same reason finger joints get dogbones. keep(edge) False skips an edge."""
        edges = adsk.core.ObjectCollection.create()
        for e in body.edges:
            a, b = e.startVertex.geometry, e.endVertex.geometry
            d = [abs(b.x - a.x), abs(b.y - a.y), abs(b.z - a.z)]
            if d[axis] > 1e-6 and sum(d) - d[axis] < 1e-6 and (keep is None or keep(e)):
                edges.add(e)
        cf = self.comp.features.chamferFeatures
        ci = cf.createInput2()
        ci.chamferEdgeSets.addEqualDistanceChamferEdgeSet(edges, VI(self.x(expr)), False)
        f = cf.add(ci)
        f.name = name
        return f


def bank_cols(o):
    """Drawers across each row, top row first (len = rows). The typed list may be shorter: the rest are 1."""
    n = int(o['nd'])
    got = [int(x) for x in re.findall(r'\d+', str(o.get('cols') or ''))][:n]
    return got + [1] * (n - len(got))


def cols_problem(o):
    """What is wrong with the typed drawers-per-row list, in words (None = fine)."""
    txt = str(o.get('cols') or '').strip()
    if re.sub(r'[\d\s,;]', '', txt):
        return 'Across: type whole numbers, top row first, e.g. 2, 1.'
    got = [int(x) for x in re.findall(r'\d+', txt)]
    if len(got) > int(o['nd']):
        return 'Across has %d numbers for %d row(s): add rows or drop numbers.' % (len(got), int(o['nd']))
    if any(x < 1 or x > 6 for x in got):
        return 'Across: 1 to 6 drawers per row.'
    return None


def is_bank(o):
    """A bank: opening mode with more than one drawer (stacked rows and / or drawers side by side), or Multiple."""
    if is_grid(o):
        return True
    return o['size'] == 1 and (int(o['nd']) > 1 or max(bank_cols(o)) > 1)


# ---- Multiple: a grid of drawers, each its own size ("Box outside sizes" / "Box outside minus slides") ----
GRID_MAX = (6, 4)          # rows, columns
GID = re.compile(r'^g\d+_(on|w|h|n)(\d+)_(\d+)$')   # a cell input of the grid table: generation, row, column
GRID_NAME = 'Drawers'      # Multiple: the group's name (parameter prefix drawers_, the edit item)
_RN = {1: [''], 2: ['Top', 'Bottom'], 3: ['Top', 'Middle', 'Bottom']}
_CN = {1: [''], 2: ['Left', 'Right'], 3: ['Left', 'Middle', 'Right'], 4: ['Left', 'Left middle', 'Right middle', 'Right']}


def auto_name(r, c, nr, nc):
    """The name a drawer gets from its place: Top Left, Bottom, Right, ... ('Drawer' when it is the only one)."""
    a = _RN[nr][r - 1] if nr in _RN else 'Row %d' % r
    b = _CN[nc][c - 1] if nc in _CN else 'Col %d' % c
    if a == b == 'Middle':
        return 'Middle'
    return ' '.join(x for x in (a, b) if x) or 'Drawer'


def cell_name(cells, r, c):
    x = cells[r - 1][c - 1]
    return (len(x) > 3 and x[3].strip()) or auto_name(r, c, len(cells), len(cells[0]))


def is_grid(o):
    """Multiple ticked, not in cabinet-opening mode (that one keeps its rows / columns bank)."""
    return bool(o.get('multi')) and o['size'] != 1


def grid_cells(o):
    """The grid as rows (top first) of cells (left first) [ticked, width, height, name ('' = from its place)],
    filled out to Rows x Columns: a new cell copies the size of the one above it, else the one to its left, else the
    single drawer's size."""
    nr = max(1, min(GRID_MAX[0], int(o.get('grows', 1))))
    nc = max(1, min(GRID_MAX[1], int(o.get('gcols', 1))))
    w0, h0 = (o['mw'], o['mh']) if o['size'] == MINUS else (o['w'], o['h'])
    old = o.get('grid') or []
    out = []
    for r in range(nr):
        row = []
        for c in range(nc):
            try:
                cell = list(old[r][c])
            except (IndexError, TypeError):
                cell = []
            if len(cell) < 3:
                src = out[r - 1][c] if r else (row[c - 1] if c else None)
                cell = [True, src[1], src[2]] if src else [True, w0, h0]
            row.append([bool(cell[0]), str(cell[1]), str(cell[2]), str(cell[3]) if len(cell) > 3 else ''])
        out.append(row)
    return out


def grid_pads(o):
    """Box sizes mode: how far a drawer reaches past its box at the sides (each), the top and the bottom ({key}
    expressions), so a cell takes the box plus these. (Minus slides: the cell is the face / space itself.)"""
    if o['ff']:
        return '{fs}', '{ftop}', '{fb}'
    if has_face(o):
        return ('{es}', '0 mm', '0 mm') if o['esame'] else ('{es}', '{etop}', '{eb}')
    return '0 mm', '0 mm', '0 mm'


def grid_mm(o):
    """The grid in mm: rows of (ticked, box w, box h, cell w, cell h), the row heights (tallest cell, empty ones
    too: they keep their space), and the overall width / height."""
    um = nm.design().unitsManager
    v = lambda e: um.evaluateExpression(e, 'mm') * 10
    minus = o['size'] == MINUS
    if minus:
        sg, mhl = v(o['sg']), (v(o['eb']) if has_face(o) else 0)     # a drawer face: the box is eb less high
    else:
        px, pt, pb = (v(re.sub(r'\{(\w+)\}', lambda m: '(%s)' % o[m.group(1)], e)) for e in grid_pads(o))
    gap = v(o['cgap'])
    rows, rh = [], []
    for line in grid_cells(o):
        row = []
        for on, W, H, _n in line:
            W, H = v(W), v(H)
            row.append((on, W - 2 * sg, H - mhl, W, H) if minus else (on, W, H, W + 2 * px, H + pt + pb))
        rows.append(row)
        rh.append(max(x[4] for x in row))
    width = max(sum(x[3] for x in row) + gap * (len(row) - 1) for row in rows)
    return rows, rh, width, sum(rh) + gap * (len(rows) - 1)


def grid_drawer(o, r, c, cells):
    """Dialog values for the drawer in row r (1 = top), column c (1 = left): the grid's values with its own size."""
    on, W, H = cells[r - 1][c - 1][:3]
    s = dict(o, multi=False, nd=1, cols='1', grid=[], name=cell_name(cells, r, c))
    if o['size'] == MINUS:
        s['mw'], s['mh'] = W, H
        s['w'] = '(%s) - 2 * (%s)' % (W, o['sg'])                                  # this drawer's box (as build():
        s['h'] = '(%s) - (%s)' % (H, o['eb']) if has_face(o) else H                # {mw} - 2 {sg}, {mh} - {eb}),
    else:                                                                           # not the hidden single one
        s['w'], s['h'] = W, H
    return s


def check_grid(o):
    out = []
    try:
        rows = grid_mm(o)[0]
        gap = nm.design().unitsManager.evaluateExpression(o['cgap'], 'mm') * 10
    except Exception:
        return ['Multiple: a width or height is not a size (use e.g. 450 mm, 17 3/4" or 17" - 6 mm).']
    if gap < 0:
        out.append('Gap between must be 0 or more.')
    if not any(x[0] for row in rows for x in row):
        out.append('Multiple: tick at least one drawer.')
    for r, row in enumerate(rows, 1):
        for c, x in enumerate(row, 1):
            if x[0] and (x[3] <= 0 or x[4] <= 0):
                out.append('Drawer %d.%d: width and height must be more than 0.' % (r, c))
    cells = grid_cells(o)
    names = [cell_name(cells, r, c).lower() for r in range(1, len(cells) + 1) for c in range(1, len(cells[0]) + 1)
             if cells[r - 1][c - 1][0]]
    twice = sorted({n for n in names if names.count(n) > 1})
    if twice:
        out.append('Two drawers have the same name (%s): give each its own.' % ', '.join(twice))
    if out:
        return out
    seen, total = {}, 0
    for r, line in enumerate(cells, 1):
        for c, x in enumerate(line, 1):
            if not x[0]:
                continue
            total += 1
            for msg in check(grid_drawer(o, r, c, cells)):
                seen.setdefault(msg, []).append(cell_name(cells, r, c))
    for msg, nums in seen.items():
        out.append('%s: %s' % (', '.join(nums), msg)
                   if len(nums) < total else msg)
    return out


def _fmax(xs):
    """Fusion's max() takes two values: nest it for more."""
    return xs[0] if len(xs) == 1 else 'max(%s; %s)' % (xs[0], _fmax(xs[1:]))


def build_grid(o):
    """Multiple: one drawer per ticked cell, columns side by side, rows below each other, every cell its own width and
    height (parameters <prefix>w<row>_<column> / <prefix>h...). A row is as high as its tallest cell, the drawers in
    it line up at the top, <prefix>cgap between them. Unticked cells keep their space. Returns (occurrences, lines)."""
    o = dict(o, sl=catalog_length(o, o['sl'])) if slide_mode(o) else dict(o)   # 19.685 in -> 500 mm exactly
    des = nm.design()
    nm.ensure_globals(des)
    um = des.unitsManager
    up = des.userParameters
    B = unique_prefix(des, o['name'])
    cells = grid_cells(o)
    nr, nc = len(cells), len(cells[0])
    minus = o['size'] == MINUS
    slides = has_slides(o)
    face = has_face(o)
    same_t = abs(um.evaluateExpression(o['bt'], 'mm') - um.evaluateExpression(o['t'], 'mm')) < 1e-6
    same_et = face and abs(um.evaluateExpression(o['et'], 'mm') - um.evaluateExpression(o['t'], 'mm')) < 1e-6
    if minus:
        keys = ['sg', 'sl'] + (['bl'] if o.get('obl') else [])
    else:
        keys = ['d']
    keys += ['t', 'bt']
    keys += ['sh'] if slides else []
    keys += ['sline'] if slides and o['spos'] == 1 else []
    keys += ['sback'] if slides and o['marks'] else []
    keys += ['gd', 'gh'] if o['bottom'] == 1 else []
    keys += ['vt', 'vd', 'vdrop'] if any(div_counts(o)) else []
    keys += ['jg'] if needs_jg(o) else []
    keys.append('bit')
    keys += {1: ['pw', 'pd'], 2: ['hl', 'hh', 'pz'], 3: ['uw', 'uh', 'ur', 'ue']}.get(o['pull'], [])
    keys += (['ft', 'fs', 'ftop', 'fb'] + (['hd'] if o['holes'] else [])) if o['ff'] else []
    if face:
        keys += ['et'] + (['eb'] if minus else ['es'] + ([] if o['esame'] else ['etop', 'eb']))
    keys.append('cgap')
    for k in keys:
        e = ('%st' % B) if (k == 'bt' and same_t) or (k == 'et' and same_et) else o[k]
        up.add(B + k, VI(e), 'mm', '%s (grid): %s' % (o['name'], bit_comment(o) if k == 'bit' else COMMENTS.get(k, k)))
    tag = lambda r, c: '%d_%d' % (r, c)
    what = 'face / space' if minus else 'box'
    for r, line in enumerate(cells, 1):
        for c, (on, W, H, _n) in enumerate(line, 1):
            for k, e, txt in (('w', W, 'width'), ('h', H, 'height')):
                up.add('%s%s%s' % (B, k, tag(r, c)), VI(e), 'mm', '%s (grid): %s (row %d, column %d): %s %s%s'
                       % (o['name'], cell_name(cells, r, c), r, c, what, txt, '' if on else ' (left empty)'))
    pads = None if minus else [re.sub(r'\{(\w+)\}', lambda m: B + m.group(1), e) for e in grid_pads(o)]

    def cw(r, c):                       # the cell's width: the face / space, or the box plus what reaches past it
        e = '%sw%s' % (B, tag(r, c))
        return e if minus or pads[0] == '0 mm' else '(%s + 2 * %s)' % (e, pads[0])

    def ch(r, c):
        e = '%sh%s' % (B, tag(r, c))
        extra = [] if minus else [p for p in pads[1:] if p != '0 mm']
        return '(%s)' % ' + '.join([e] + extra) if extra else e
    for r in range(1, nr + 1):
        up.add('%srh%d' % (B, r), VI(_fmax([ch(r, c) for c in range(1, nc + 1)])), 'mm',
               '%s (grid): row %d height (its tallest cell)' % (o['name'], r))
    padx = '%ssg' % B if minus else pads[0]                   # cell left edge -> the box side
    padz = ('%seb' % B if face else '0 mm') if minus else pads[2]   # cell bottom -> the box bottom
    if minus:
        depth = ('%sbl' % B if o.get('obl') else '%ssl' % B) + (' + %set' % B if face else '')
    else:
        depth = '%sd' % B
    if o['flat']:
        up.add(B + 'fx', VI('max(%s; %s) + 100 mm' % (_fmax([cw(r, c) for r in range(1, nr + 1)
                                                            for c in range(1, nc + 1)]), depth)), 'mm',
               '%s (grid): lay flat, room per drawer' % o['name'])
    occs, k_all = [], 0
    for r, line in enumerate(cells, 1):
        for c, (on, W, H, _n) in enumerate(line, 1):
            if not on:
                continue
            s = grid_drawer(o, r, c, cells)
            for k in keys:
                s[k] = B + k
            size = '%sw%s' % (B, tag(r, c)), '%sh%s' % (B, tag(r, c))
            if minus:
                s['mw'], s['mh'] = size
            else:
                s['w'], s['h'] = size
            s['_pre'] = '%sd%s_' % (B, tag(r, c))
            xs = [cw(r, j) for j in range(1, c)] + (['%d * %scgap' % (c - 1, B)] if c > 1 else [])
            xs += [padx] if padx != '0 mm' else []
            zs = ['%srh%d' % (B, j) for j in range(r + 1, nr + 1)] + (['%d * %scgap' % (nr - r, B)] if r < nr else [])
            zs += ['(%srh%d - %s)' % (B, r, ch(r, c))] if nc > 1 else []    # line up at the top of the row
            zs += [padz] if padz != '0 mm' else []
            s['_x'] = ' + '.join(xs) or None
            s['_z'] = ' + '.join(zs) or None
            s['_y'] = None
            s['_place'] = 'grid'
            s['_flat_dx'] = '%d * %sfx' % (k_all, B) if k_all and o['flat'] else None
            k_all += 1
            occ, sub = build(s)
            occs.append(occ)
    rows, rh, Wt, Ht = grid_mm(o)
    mm = lambda e: um.evaluateExpression(e, 'mm') * 10
    lines = ['%s: %d drawer(s), grid of %d row(s) x %d column(s), parameters %s* (each drawer: %sd1_1_* ...)'
             % (o['name'], k_all, nr, nc, B, B),
             'Overall %g x %g mm (%.4g x %.4g in), %g mm between them. The sizes are %sw<row>_<column> and '
             '%sh<row>_<column> in Change Parameters' % (round(Wt, 2), round(Ht, 2), Wt / 25.4, Ht / 25.4,
                                                         round(mm(o['cgap']), 2), B, B)]
    for r, row in enumerate(rows, 1):
        lines.append('Row %d (%g high): %s' % (r, round(rh[r - 1], 2), ', '.join(
            ('%s box %g x %g' % (cell_name(cells, r, c), round(x[1], 2), round(x[2], 2))) if x[0]
            else '%s left empty' % cell_name(cells, r, c) for c, x in enumerate(row, 1))))
    if minus:
        lines.append('Box = the cell minus 2 x %g mm slide gap wide, %s, %g mm long'
                     % (mm(o['sg']), ('%g mm less high (the face below the box)' % mm(o['eb'])) if face else 'as high',
                        mm(o['bl'] if o.get('obl') else o['sl'])))
    if face:
        lines.append('Faces %s thick%s' % (o['et'], ' = the cell sizes' if minus else ''))
    if o['flat']:
        lines.append('Flat copies for CAM made (one component per drawer)')
    nm.log('grid ' + ' | '.join(lines))
    return occs, lines


def grid_back(o, now):
    """Edit: the cell sizes as they are now in the parameters (Change Parameters may have changed them).
    now(name) = a parameter's expression or None."""
    if not is_grid(dict(DEFAULTS, **o)):
        return o
    cells = grid_cells(dict(DEFAULTS, **o))
    for r, line in enumerate(cells, 1):
        for c, cell in enumerate(line, 1):
            for i, k in ((1, 'w'), (2, 'h')):
                e = now('%s%d_%d' % (k, r, c))
                if e is not None:
                    cell[i] = e
    return dict(o, grid=cells)


def col_width(o, c):
    """Opening width (mm) of one drawer in a row of c side by side: the partitions between them come off."""
    um = nm.design().unitsManager
    ow = um.evaluateExpression(o['ow'], 'mm') * 10
    pt = um.evaluateExpression(o['pt'], 'mm') * 10 if c > 1 else 0
    return (ow - (c - 1) * pt) / c


def pull_cx(o):
    """Middle of the drawer front across (where the pull goes): the box middle, or the face's middle when a bank drawer
    side by side has its face reaching a different amount past the left and the right."""
    if o.get('ffr') and o['ff']:
        return '({w} + {ffr} - {fs}) / 2'
    if o.get('er') and has_face(o):
        return '({w} + {er} - {es}) / 2'
    return '{w} / 2'


def bank_slots(o):
    """Bank of drawers: the height of each drawer's share of the opening in mm, top drawer first."""
    um = nm.design().unitsManager
    n = int(o['nd'])
    oh = um.evaluateExpression(o['oh'], 'mm') * 10
    step = um.evaluateExpression(o['step'], 'mm') * 10 if o['heights'] == 1 else 0
    base = (oh - step * n * (n - 1) / 2) / n
    return [base + i * step for i in range(n)]


def bank_drawer(o, i, n, ref=None, slots=None, c=1, nc=1):
    """Dialog values for drawer c (1 = left) of nc in row i (1 = top) of n rows: its share of the opening, and faces
    / false fronts that cover the opening with the reveal between them. Between two drawers side by side the faces
    meet on the middle of the partition (inset: the inset gap to it). ref = bank parameter prefix (expressions),
    else numbers (mm)."""
    um = nm.design().unitsManager
    s = dict(o, nd=1, cols='1', name=('%s %d' % (o['name'], i)) if nc == 1 else '%s %d.%d' % (o['name'], i, c))
    if ref:
        e = lambda k: ref + k
        s['oh'] = ref + 's%d' % i
        if nc > 1:
            s['ow'] = ref + 'w%d' % i
    else:
        e = lambda k: '(%s)' % o[k]
        s['oh'] = '%g mm' % slots[i - 1]
        if nc > 1:
            s['ow'] = '%g mm' % col_width(o, nc)
    inner = '-%s' % e('em') if int(o.get('epos', 0)) == 0 else '%s / 2 - %s / 2' % (e('pt'), e('rev'))
    if has_face(o):                # faces cover the opening as set by Position, Reveal between them
        p = e('ep') if ref else '(%s)' % re.sub(r'\{(\w+)\}', lambda m: '(%s)' % o[m.group(1)], face_past(o))
        s['_face_given'] = True       # a cabinet may give its own reach past the side / top / bottom edge
        ps, pt, pb = ['(%s)' % o[k] if o.get(k) else p for k in ('_eps', '_ept', '_epb')]
        s['es'] = '%s + %s' % (e('sg'), ps if c == 1 else inner)
        if nc > 1:                     # left and right differ: er = past the right box side
            s['er'] = '%s + %s' % (e('sg'), ps if c == nc else inner)
        s['etop'] = '%s + %s' % (e('ot'), pt) if i == 1 else '%s - %s / 2' % (e('ot'), e('rev'))
        s['eb'] = '%s + %s' % (e('ob'), pb) if i == n else '%s - %s / 2' % (e('ob'), e('rev'))
        if flush_inset(o) and not o.get('_eps'):   # no slides: each box rides on its runner, face flush with it
            s['es'], s['eb'] = '0 mm', '0 mm'
            if nc > 1:
                s['er'] = '0 mm'
    if o['ff']:
        mid = '%s / 2 - %s / 2' % (e('pt'), e('rev'))
        s['fs'] = '%s + %s' % (e('sg'), e('fs') if c == 1 else mid)
        if nc > 1:
            s['ffr'] = '%s + %s' % (e('sg'), e('fs') if c == nc else mid)
        s['ftop'] = '%s + %s' % (e('ot'), e('ftop')) if i == 1 else '%s - %s / 2' % (e('ot'), e('rev'))
        s['fb'] = '%s + %s' % (e('ob'), e('fb')) if i == n else '%s - %s / 2' % (e('ob'), e('rev'))
    return s


def box_len(o):
    """Box length (the sides) as a {key}: the slide length, or the box's own length when ticked."""
    return '{bl}' if o.get('obl') else '{sl}'


def check(o):
    """Problems with the dialog values, in words (empty = fine)."""
    if is_bank(o):
        return bit_problems(o) + check_bank(o)
    um = nm.design().unitsManager
    v = {k: um.evaluateExpression(o[k], 'mm') * 10 for k in VALUE_KEYS}      # Fusion gives cm
    out = bit_problems(o)
    if needs_jg(o) and not 0 <= v['jg'] <= 1:
        out.append('Glue gap per side must be 0 to 1 mm (0.3 mm = 0.6 mm total play).')
    if o['size'] == MINUS:
        for k, label in (('mw', 'Width'), ('mh', 'Height'), ('sl', 'Slide length')):
            if v[k] <= 0:
                out.append('%s must be more than 0.' % label)
        if has_face(o) and v['eb'] < 0:
            out.append('Face below the box must be 0 or more.')
    if slide_mode(o):
        sp = SLIDES[o['slide']]
        opening = o['size'] == 1
        for k, label in (('ow', 'Opening width'), ('oh', 'Opening height'), ('od', 'Opening depth'), ('sl', 'Slide length')):
            if opening and v[k] <= 0:
                out.append('%s must be more than 0.' % label)
        L = v['bl'] if o.get('obl') else v['sl']
        if o.get('obl') and v['bl'] < v['sl'] - SNAP and not sp.get('none'):
            out.append('The box (%g mm) is shorter than the slides (%g mm): a longer box or shorter slides.'
                       % (v['bl'], v['sl']))
        if not opening:
            pass
        elif v['sl'] > v['od'] + SNAP:
            out.append('The slides (%g mm) are longer than the opening is deep (%g mm).' % (v['sl'], v['od']))
        elif L > v['od'] + SNAP:
            out.append('The box (%g mm) is longer than the opening is deep (%g mm).' % (L, v['od']))
        elif has_face(o) and int(o['epos']) == 0 and L + v['et'] > v['od'] + SNAP:
            out.append('An inset face needs box + face (%g mm) to fit the opening depth (%g mm): a shorter '
                       'box or an overlay face.' % (L + v['et'], v['od']))
        if opening and (v['ot'] < 0 or v['ob'] < 0):
            out.append('Gaps above and below must be 0 or more.')
        if 'range' in sp:
            lo, hi = sp['range']
            if not (lo - SNAP <= v['sg'] <= hi + SNAP):
                out.append('These slides need %g to %g mm per side (never less).' % (lo, hi))
            if not any(abs(v['sl'] - x) < SNAP for x in sp['lengths']):   # inch text: 19.685 in = 499.999 mm
                out.append('These slides come in %s.%s' % (sp['sold'], ' Pick one up to the box length.' if o.get('obl') else
                                                           ' For a box of another length tick "Own box length".'))
            if opening and v['ob'] < sp['min_below'] - SNAP:
                out.append('Leave at least %g mm under the drawer for these slides.' % sp['min_below'])
        elif v['sg'] < 0:
            out.append('The slide gap must be 0 or more.')
        hh = v['oh'] - v['ot'] - v['ob'] if opening else v['mh'] - (v['eb'] if has_face(o) else 0)
        if sp.get('none'):
            if hh < 20:
                out.append('Box would be less than 20 mm high.')
        elif v['sh'] <= 0:
            out.append('Slide height must be more than 0.')
        elif hh < v['sh'] + 2:
            out.append('Box (%g mm high) is too low for a %g mm slide.' % (hh, v['sh']))
        if has_slides(o) and o['spos'] == 1 and not (3 < v['sline'] < hh - 3):
            out.append('Slide line must be more than 3 mm up and 3 mm below the top of the box (%g mm high).' % hh)
        if has_slides(o) and o['marks']:
            if not (0 <= v['sback'] < v['sl'] / 3):
                out.append('Slide setback must be 0 or more and well under the depth.')
    for k, label in (('w', 'Width'), ('d', 'Depth'), ('h', 'Height'), ('t', 'Board thickness'), ('bt', 'Bottom thickness')):
        if v[k] <= 0:
            out.append('%s must be more than 0.' % label)
    if out:
        return out
    if v['w'] <= 2 * v['t'] + 10 or v['d'] <= 2 * v['t'] + 10:
        out.append('Width and depth must be well over 2 x the board thickness.')
    if o['bottom'] == 1:
        if not (v['t'] / 3 - 0.05 <= v['gd'] <= v['t'] / 2 + 0.05):     # user rule: 1/3 to 1/2 of the board
            out.append('Groove depth must be 1/3 to 1/2 of the board thickness (%.1f to %.1f mm), so the board '
                       'stays strong.' % (v['t'] / 3, v['t'] / 2))
        if v['gh'] < 3 or v['gh'] + v['bt'] > v['h'] - 10:
            out.append('Groove up: at least 3 mm, and the bottom must fit well below the top.')
    elif v['bt'] >= v['h'] - 10:
        out.append('Bottom too thick for this height.')
    lid = lid_kind(o)
    if lid == 'slide':        # lid thickness = the boards; play per side = the slide gap (or the glue gap), as build
        lv = {k: um.evaluateExpression(o[k], 'mm') * 10 for k in ('lw', 'la', 'lgd')}
        if o.get('lgt'):      # NM Small Box: the slide gap is the total play, half above and half below
            lgt = um.evaluateExpression(o['lgt'], 'mm') * 10
            lg = lgt / 2
            if not 0 <= lgt <= 4:
                out.append('Slide gap must be 0 to 4 mm (0 to 0.16 in) total: half above, half below the lid edge.')
        else:
            lg = um.evaluateExpression(o['lg'], 'mm') * 10 if o.get('lg') else v['jg']
            if not 0 <= lg <= 2:
                out.append('Slide gap must be 0 to 2 mm per side (0.3 mm = 0.6 mm total play in the groove).')
        lgw = max(lv['lw'] + 2 * lg, bit_mm(o))
        lzb = v['h'] - lv['la'] - lgw + lg + lv['lw'] - v['t']        # underside of the lid
        if not (v['t'] / 3 - 0.05 <= lv['lgd'] <= v['t'] / 2 + 0.05):    # user rule: 1/3 to 1/2 of the board
            out.append('Lid groove depth must be 1/3 to 1/2 of the board thickness (%.1f to %.1f mm), so the board '
                       'stays strong.' % (v['t'] / 3, v['t'] / 2))
        if not (0 < lv['lw'] <= v['t'] + 1e-6):
            out.append('Lid groove width must be more than 0 and at most the lid thickness (%g mm).' % v['t'])
        if lv['la'] < 3:
            out.append('Material above the lid groove must be at least 3 mm, or the top edge breaks off.')
        zb = v['bt'] if o['bottom'] == 0 else v['gh'] + v['bt']
        if lzb - lg < zb + 10:
            out.append('The sliding lid sits too low for this height: a taller box, a narrower groove or less '
                       'material above the groove.')
        sp = um.evaluateExpression(o['lsp'], 'mm') * 10 if o.get('lsp') else 1.0     # side play / side (else {ge})
        if o.get('lsp') and not -1e-9 <= sp <= 2 + 1e-9:
            out.append('Lid side play per side must be 0 to 2 mm (0.3 mm = 0.6 mm total play).')
        elif lv['lgd'] - 2 * sp < 2 - 1e-6:
            out.append('Lid side play: pushed to one side, the lid edge is only %s in the other groove (groove depth '
                       '- 2 x side play); it needs at least 2 mm. Less side play or deeper grooves.'
                       % mm_in(max(lv['lgd'] - 2 * sp, 0)))
        if lid_butt(o) and o.get('lround'):
            R = lid_round_mm(lv['lgd'], bit_mm(o), 1.0, sp)
            across = (v['d'] if lid_x(o) else v['w']) - 2 * v['t'] + 2 * lv['lgd'] - 2 * sp
            if 2 * R > across - 2:
                out.append('Round lid corners: radius %s does not fit a %s wide lid. Untick Round lid corners (a '
                           'chamfer instead), or a wider box.' % (mm_in(R), mm_in(across)))
        if lid_pull(o):       # the slot is in the lid top; Lay Flat lays that face up, so it needs a one-sided lid
            pw, bit = um.evaluateExpression(o['lpw'], 'mm') * 10, bit_mm(o)
            across = (v['d'] if lid_x(o) else v['w']) - 2 * v['t'] + 2 * lv['lgd'] - 2 * sp
            pl = min(50.0, max(0.4 * across, across - 40))              # as the parameter lpl
            if lid_x(o):
                along = v['w'] - ((v['t'] - lv['lgd'] + 1) if lid_butt(o) else 0)
            else:
                along = v['d'] - ((v['t'] - lv['lgd'] + 1) if lid_butt(o) else 0)
            if lv['lw'] < v['t'] - 1e-6:
                out.append('Finger pull: with a lid groove narrower than the lid, the finger pull would face the '
                           'spoilboard (Lay Flat lays the lid\'s underside rabbets up). Make Lid groove the lid '
                           'thickness, %s, or untick Finger pull.' % mm_in(v['t']))
            elif lid_scoop(o):
                sl, d = um.evaluateExpression(o.get('lsl') or SCOOP_LEN, 'mm') * 10, v['t'] / 3   # lpd = {lt} / 3
                tongue = lv['lgd'] - sp                                 # the lid edge inside each groove ({lsp})
                if sl < scoop_min_len(d) - 1e-6:
                    out.append('Scooped pull: a %s long scoop is too short for its %s depth: the end wall would be '
                               'steeper than %g deg. Make Scoop length at least %s.'
                               % (mm_in(sl), mm_in(d), SCOOP_END_MAX, mm_in(math.ceil(scoop_min_len(d)))))
                elif pl < scoop_min_width(d) - 1e-6:
                    out.append('Scooped pull: the lid is too narrow, the scoop would be only %s wide for %s depth (side '
                               'walls steeper than %g deg). A wider box, or untick Scooped pull.'
                               % (mm_in(pl), mm_in(d), SCOOP_SIDE_MAX))
                elif pl > across - 2 * tongue - 6 + 1e-6:
                    out.append('Scooped pull: the %s wide scoop comes within 3 mm of the lid grooves (the lid edges in '
                               'them must stay full thickness). A wider box, or untick Scooped pull.' % mm_in(pl))
                elif PULL_END + sl > along / 2:
                    out.append('Scooped pull: a %s long scoop %g mm in from the end takes more than half the lid, which '
                               'is %s long. A shorter scoop.' % (mm_in(sl), PULL_END, mm_in(along)))
            elif pw < bit + 1 - 1e-6:
                out.append('Finger pull width must be at least the bit + 1 mm = %g mm (%.2f in), so the bit cuts its '
                           'round ends.' % (round(bit + 1, 2), (bit + 1) / 25.4))
            elif pl < pw + 2:
                out.append('Finger pull: the lid is too narrow for a %s wide pull, it would be only %s long. A '
                           'narrower pull, or untick Finger pull.' % (mm_in(pw), mm_in(pl)))
            elif PULL_END + pw > along / 2:
                out.append('Finger pull: a %s wide pull %g mm in from the end takes more than half the lid, which is '
                           '%s long. A narrower pull, or untick Finger pull.' % (mm_in(pw), PULL_END, mm_in(along)))
    if any(div_counts(o)):
        if not (v['t'] / 3 - 0.05 <= v['vd'] <= v['t'] / 2 + 0.05):     # user rule: 1/3 to 1/2 of the board
            out.append('Dado depth must be 1/3 to 1/2 of the board thickness (%.1f to %.1f mm), so the board '
                       'stays strong.' % (v['t'] / 3, v['t'] / 2))
        if v['vt'] <= 0:
            out.append('Dividers need a thickness.')
        zb = v['bt'] if o['bottom'] == 0 else v['gh'] + v['bt']
        zt = v['h'] - ((v['bt'] if o['bottom'] == 0 else v['t']) if o['top'] else 0) - v['vdrop']
        if lid == 'slide':
            zt = lzb - v['vdrop']                           # under the sliding lid
        if zt - zb < 20:
            out.append('Dividers would be less than 20 mm high: make Lower smaller or the box higher.')
    if o['pull'] == 1 and not (0 < v['pd'] <= v['pw'] / 2):
        out.append('Finger pull depth must be more than 0 and at most half its width.')
    if o['pull'] == 2 and not (0 < v['hh'] < v['hl']):
        out.append('Hand hole: the height must be less than the length.')
    inner_w = v['w'] - 2 * v['t']
    if o['pull'] == 1 and v['pw'] > inner_w - 10:
        out.append('Finger pull is wider than the front between the sides.')
    if o['pull'] == 2 and v['hl'] > inner_w - 10:
        out.append('Hand hole is longer than the front between the sides.')
    if o['top'] and o['pull'] in (1, 3):
        out.append('A finger pull or notch needs an open box (the top board fills the top edge): use a hand hole.')
    if o['pull'] == 3:
        if not (0 < v['ur'] < v['uw'] / 2 and v['ur'] <= v['uh']):
            out.append('Notch pull: the corner radius must be more than 0, less than half the width and at most the depth.')
        if v['ue'] < 0:
            out.append('Notch pull: the top edge radius must be 0 or more.')
        if v['uw'] + 2 * v['ue'] > inner_w - 10:
            out.append('Notch pull (with its top edge rounds) is wider than the front between the sides.')
        up3 = v['ftop'] if o['ff'] else face_mm(o, v)[1] if has_face(o) else 0
        if v['h'] + up3 - v['uh'] < (v['bt'] if o['bottom'] == 0 else v['gh'] + v['bt']) + 10:
            out.append('Notch pull goes down into the bottom: make it less deep.')
    if o['pull'] == 2:
        up = v['ftop'] if o['ff'] else face_mm(o, v)[1] if has_face(o) else 0     # front reaches past the box
        edge = (v['h'] + up if has_face(o) and up > 0 else v['h']) - (
            (v['bt'] if o['bottom'] == 0 else v['t']) if o['top'] else 0)           # face: its own top edge
        hole_top = v['h'] + up - v['pz'] + v['hh'] / 2
        if hole_top > edge - 3:
            out.append('Hand hole must end 3 mm below the top edge of the box front%s: make From top bigger.'
                       % (' (under the top board)' if o['top'] else ''))
        if hole_top - v['hh'] < (v['bt'] if o['bottom'] == 0 else v['gh'] + v['bt']) + 3:
            out.append('Hand hole runs into the bottom: make From top smaller.')
    if o['ff'] and (v['ft'] <= 0 or min(v['fs'], v['ftop'], v['fb']) < 0):
        out.append('False front: thickness must be more than 0, overhangs 0 or more.')
    if has_face(o):
        es, etp, eb = face_mm(o, v)
        if v['et'] <= 0:
            out.append('Face thickness must be more than 0.')
        if o['size'] == 1 and int(o['epos']) == 0 and v['em'] < 0:
            out.append('The inset gap must be 0 or more.')
        if min(es, etp, eb) < -1e-6:
            out.append('The face would be smaller than the box (%s): %s.' % (
                ', '.join(n for n, x in (('sides', es), ('top', etp), ('bottom', eb)) if x < -1e-6),
                ('make Box gap above at least the inset gap' if flush_inset(o) else
                 'make Gap per side, Box gap above and below at least the inset gap (%g mm)' % v['em'])
                if o['size'] == 1 else 'Face below the box at most the height less' if o['size'] == MINUS
                else 'overhangs 0 or more'))
        if o['joints'] == 0 and int(o['ejoint']) == 0 and not (0.25 <= float(o['efrac']) <= 1):
            out.append('Slot depth: 0.25 to 1 x the face (1 = through).')
    return out


def check_bank(o):
    if is_grid(o):
        return check_grid(o)
    um = nm.design().unitsManager
    n = int(o['nd'])
    bad = cols_problem(o)
    if bad:
        return [bad]
    cols = bank_cols(o)
    v = {k: um.evaluateExpression(o[k], 'mm') * 10 for k in ('oh', 'ot', 'ob', 'step', 'rev', 'pt')}
    out = []
    if max(cols) > 1 and v['pt'] < 0:
        out.append('Partition must be 0 or more.')
    if max(cols) > 1 and (o['ff'] or has_face(o)) and int(o.get('epos', 0)) != 0 and v['rev'] > v['pt']:
        out.append('Side by side, the reveal can be at most the partition (the faces meet on its middle).')
    if o['heights'] == 1 and v['step'] < 0:
        out.append('Taller by must be 0 or more.')
    if (o['ff'] or has_face(o)) and (v['rev'] < 0 or v['rev'] / 2 > min(v['ot'], v['ob'])):
        out.append('Reveal must be 0 or more and at most twice the gap above / below.')
    slots = bank_slots(o)
    if slots[0] <= v['ot'] + v['ob']:
        out.append('%d drawers do not fit in %g mm.' % (n, v['oh']))
    sg, t = (um.evaluateExpression(o[k], 'mm') * 10 for k in ('sg', 't'))
    for i, nc in enumerate(cols, 1):
        inside = col_width(o, nc) - 2 * sg - 2 * t
        if nc > 1 and inside < 50:
            out.append('Row %d: %d across leaves %g mm inside each box; at least 50 mm needed (fewer across or a '
                       'wider opening).' % (i, nc, round(inside, 1)))
    if out:
        return out
    seen, total = {}, 0
    for i in range(1, n + 1):
        for c in range(1, cols[i - 1] + 1):
            total += 1
            tag = str(i) if cols[i - 1] == 1 else '%d.%d' % (i, c)
            for msg in check(bank_drawer(o, i, n, slots=slots, c=c, nc=cols[i - 1])):
                seen.setdefault(msg, []).append(tag)
    for msg, nums in seen.items():
        out.append('%s: %s' % (', '.join(nums), msg)
                   if len(nums) < total else msg)
    return out


def face_text(o, mm, bank=False):
    """One result line about the drawer face. mm(key) = value in mm."""
    joint = ('no joint into it (the sides butt against it)' if o['joints'] == 1 or int(o['ejoint']) == 2 else
             'tabs of the sides / bottom go through it' if int(o['ejoint']) == 1 else
             'blind slots %g mm deep for the tabs of the sides / bottom' % round(float(o['efrac']) * mm('et'), 2))
    if o['size'] == 1:
        pos = int(o['epos'])
        where = ('inset, %g mm gap to the opening' % mm('em') if pos == 0 else
                 'partial overlay, %g mm past the opening edges' % mm('eov') if pos == 1 else
                 'full overlay, %g mm short of the cabinet outside (cabinet board %g mm)' % (mm('efo'), mm('ect')))
        txt = 'Faces' if bank else 'Face'
        return '%s %s; %s%s' % (txt, where, joint, ', %g mm between the faces' % mm('rev') if bank else '')
    if o['size'] == MINUS:
        return 'Face = the size you gave (%g x %g mm), %s thick, %s' % (mm('mw'), mm('mh'), o['et'], joint)
    return 'Face %s thick, %s' % (o['et'], joint)


def build_bank(o):
    """Bank of drawers in one opening (open stack, no rails): one drawer per share of the opening, all sizes from the
    bank's own parameters, stacked with a Move that follows them. Returns (occurrences, text lines)."""
    if is_grid(o):
        return build_grid(o)
    o = dict(o, sl=catalog_length(o, o['sl']))       # 19.685 in -> 500 mm exactly
    des = nm.design()
    nm.ensure_globals(des)
    um = des.unitsManager
    n = int(o['nd'])
    B = unique_prefix(des, o['name'])
    same_t = abs(um.evaluateExpression(o['bt'], 'mm') - um.evaluateExpression(o['t'], 'mm')) < 1e-6
    slides = has_slides(o)
    keys = list(OPENING_KEYS) + (['sh'] if slides else []) + ['t', 'bt']
    keys += ['sline'] if slides and o['spos'] == 1 else []
    keys += ['sback'] if slides and o['marks'] else []
    keys += ['bl'] if o.get('obl') else []
    keys += ['gd', 'gh'] if o['bottom'] == 1 else []
    keys += ['vt', 'vd', 'vdrop'] if any(div_counts(o)) else []
    keys += ['jg'] if needs_jg(o) else []
    keys.append('bit')
    keys += {1: ['pw', 'pd'], 2: ['hl', 'hh', 'pz'], 3: ['uw', 'uh', 'ur', 'ue']}.get(o['pull'], [])
    keys += (['ft', 'fs', 'ftop', 'fb', 'rev'] + (['hd'] if o['holes'] else [])) if o['ff'] else []
    face = has_face(o)
    keys += (['et', 'rev'] + list(EPOS_KEYS[int(o['epos'])])) if face else []
    same_et = face and abs(um.evaluateExpression(o['et'], 'mm') - um.evaluateExpression(o['t'], 'mm')) < 1e-6
    graduated = o['heights'] == 1
    keys += ['step'] if graduated else []
    cols = bank_cols(o)
    across = max(cols) > 1
    keys += ['pt'] if across else []
    bank_c = {'fs': 'false fronts: past the opening left and right', 'ftop': 'top false front: past the opening top',
              'fb': 'bottom false front: past the opening bottom'}
    up = des.userParameters
    for k in keys:
        e = ('%st' % B) if (k == 'bt' and same_t) or (k == 'et' and same_et) else o[k]
        up.add(B + k, VI(e), 'mm', '%s (bank): %s' % (o['name'], bit_comment(o) if k == 'bit' else
                                                       bank_c.get(k) or COMMENTS.get(k, k)))
    if face:
        up.add(B + 'ep', VI(re.sub(r'\{(\w+)\}', lambda m: B + m.group(1), face_past(o))), 'mm',
               '%s (bank): %s' % (o['name'], COMMENTS['ep']))
    tri = n * (n - 1) // 2
    for i in range(1, n + 1):
        e = ('(%soh - %sstep * %d) / %d + %d * %sstep' % (B, B, tri, n, i - 1, B) if graduated
             else '%soh / %d' % (B, n))
        up.add(B + 's%d' % i, VI(e), 'mm', '%s (bank): %s %d share of the opening height (1 = top)'
               % (o['name'], 'row' if across else 'drawer', i))
        if cols[i - 1] > 1:
            up.add(B + 'w%d' % i, VI('(%sow - %d * %spt) / %d' % (B, cols[i - 1] - 1, B, cols[i - 1])), 'mm',
                   '%s (bank): row %d, opening width of each of its %d drawers side by side'
                   % (o['name'], i, cols[i - 1]))
    slots = bank_slots(o)
    mm = lambda k: um.evaluateExpression(o[k], 'mm') * 10
    total = sum(cols)
    first = '%sd1_' % B if cols[0] == 1 else '%sd1_1_' % B
    lines = ['%s: bank of %d drawers, parameters %s* (the drawers: %s* ...)' % (o['name'], total, B, first),
             'Opening %g x %g x %g mm, open stack; %s top to bottom: %s mm'
             % (mm('ow'), mm('oh'), mm('od'), 'row heights' if across else 'shares',
                ', '.join('%g' % round(x, 2) for x in slots))]
    if across:
        lines.append('Drawers across, top row first: %s; %g mm partition between two side by side (not built: it '
                     'carries their slides), faces meet on its middle' % (', '.join(map(str, cols)), mm('pt')))
    occs = []
    col = ('max(%sow + 2 * %sfs; %ssl) + 100 mm' % (B, B, B) if o['ff'] else
           'max(%sow + 2 * abs(%sep); %ssl + %set) + 100 mm' % (B, B, B, B) if face else 'max(%sow; %ssl) + 100 mm' % (B, B))
    k_all = 0
    for i in range(1, n + 1):
      nc = cols[i - 1]
      for c in range(1, nc + 1):
        s = bank_drawer(o, i, n, ref=B, c=c, nc=nc)
        for k in keys:
            if k not in ('oh', 'fs', 'ftop', 'fb', 'rev', 'step', 'pt') and not (k == 'ow' and nc > 1):
                s[k] = B + k
        s['_pre'] = '%sd%d_' % (B, i) if nc == 1 else '%sd%d_%d_' % (B, i, c)
        dx = ['%d * (%s)' % (k_all, col)] if k_all else []
        k_all += 1
        s['_flat_dx'] = ' + '.join(([o['_flat_dx0']] if o.get('_flat_dx0') else []) + dx) or None  # side by side
        s['_z'] = ' + '.join(([o['_z0']] if o.get('_z0') else []) + ['%sob' % B] +
                             ['%ss%d' % (B, j) for j in range(i + 1, n + 1)])
        xs = (['%s + %ssg' % (o['_x0'], B)] if o.get('_x0') else []) + (   # the drawer's origin is its box side
            ['%d * (%sw%d + %spt)' % (c - 1, B, i, B)] if c > 1 else [])
        s['_x'] = ' + '.join(xs) or None
        s['_place'] = 'cabinet' if o.get('_x0') else 'bank'
        s['_y'] = '-%set' % B if face and o.get('_yface') else None     # overlay face: in front of the cabinet
        occ, sub = build(s)
        occs.append(occ)
        if c > 1:                     # one result line per row
            continue
        z0 = sum(slots[i:])
        hh = slots[i - 1] - mm('ot') - mm('ob')
        tag = ('Drawer %d' % i) if nc == 1 else 'Row %d (%d drawers, each opening %g wide, box %g wide)' % (
            i, nc, round(col_width(o, nc), 2), round(col_width(o, nc) - 2 * mm('sg'), 2))
        if not slides:
            lines.append('%s: box %g high, its share starts %g mm up from the opening bottom'
                         % (tag, round(hh, 2), round(z0, 2)))
            continue
        L = hh / 2 + mm('sh') / 2 if o['spos'] == 0 else mm('sline')
        lines.append('%s: box %g high; top of its cabinet slide %g mm up from the opening bottom, its drawer '
                     'slide %g mm up from the bottom of the box sides' % (tag, round(hh, 2), round(z0 + mm('ob') + L, 2),
                                                                          round(L, 2)))
    if face:
        lines.append(face_text(o, mm, bank=True))
    if o['ff']:
        lines.append('False fronts cover the opening: %g mm past it at the sides, %g at the top, %g at the bottom, '
                     '%g mm between them' % (mm('fs'), mm('ftop'), mm('fb'), mm('rev')))
    if o['flat']:
        lines.append('Flat copies for CAM made (one component per drawer)')
    nm.log('bank ' + ' | '.join(lines))
    return occs, lines


def engrave(o, m, comp, face, nfb, nlr):
    """Each board's name on its inside face (nm_engrave), or on its outside face (outside_names). Every face: the
    axis it lies on, its reading direction r and up u (r = the way you look x u, so it reads from where you stand),
    the clear area and the cut-outs in it."""
    import nm_engrave as ne
    out = outside_names(o)
    name = o['name']
    yf = '{et}' if face else '{t}'
    zfloor = '{bt}' if o['bottom'] == 0 else '{gh} + {bt} + {gg}'      # above the bottom's tabs / groove
    lid = lid_kind(o)
    ztop = '{h} - {tt}' if o['top'] else '{lh}' if lid == 'slide' else '{h}'     # walls: below the lid groove
    zb = '{bt}' if o['bottom'] == 0 else '{gh} + {bt}'
    zt = '%s - {vdrop}' % wall_top(o)
    mid = '(%s + %s) / 2' % (zb, zt)
    dx = [('{vx%d} - {vw} / 2' % i, '{vx%d} + {vw} / 2' % i) for i in range(1, nfb + 1)]   # dados / laps
    dy = [('{vy%d} - {vw} / 2' % i, '{vy%d} + {vw} / 2' % i) for i in range(1, nlr + 1)]
    front_cut = []                            # the pull goes through the front (and the false front)
    if o['pull']:
        top = '{h} + {ftop}' if o['ff'] else '{h} + {etop}' if face else '{h}'
        cx = pull_cx(o)
        if o['pull'] == 1:
            front_cut.append((cx + ' - {pw} / 2', cx + ' + {pw} / 2', '%s - {pd}' % top, top))
        elif o['pull'] == 2:
            front_cut.append((cx + ' - {hl} / 2', cx + ' + {hl} / 2', '%s - {pz} - {hh} / 2' % top,
                              '%s - {pz} + {hh} / 2' % top))
        else:
            front_cut.append((cx + ' - {uw} / 2 - {ue}', cx + ' + {uw} / 2 + {ue}', '%s - {uh}' % top, top))
    holes = []
    if o['ff'] and o['holes']:
        for x in ('{hx}', '{w} - {hx}'):
            for z in (('{h} / 2',) if o['holes'] == 1 else ('{hz}', '{h} - {hz}')):
                holes.append(('%s - {hd} / 2' % x, '%s + {hd} / 2' % x, '%s - {hd} / 2' % z, '%s + {hd} / 2' % z))
    full = lambda spans: [(a, b, None, None) for a, b in spans]
    walls_u = (zfloor, ztop)
    tk = [(a, b, '(%s) - %g mm' % (z, ne.TICK_BAR / 2), '(%s) + %g mm' % (z, ne.TICK_BAR / 2))
          for a, b, z in tick_spans(o, face)] if ticks_on(o) else []        # the slide line ticks on the sides
    faces = [
        ('Left', ('L SIDE', 'L'), ('x', '{t}'), ('y', 1), ('z', 1), (yf, '{d} - {t}'), walls_u, full(dy) + tk),
        ('Right', ('R SIDE', 'R'), ('x', '{w} - {t}'), ('y', -1), ('z', 1), (yf, '{d} - {t}'), walls_u,
         full(dy) + tk),
        ('Front', ('FACE' if face else 'FRONT', 'F'), ('y', yf), ('x', -1), ('z', 1), ('{t}', '{w} - {t}'), walls_u,
         full(dx) + front_cut + holes),
        ('Back', ('BACK', 'BK'), ('y', '{d} - {t}'), ('x', 1), ('z', 1), ('{t}', '{w} - {t}'), walls_u, full(dx)),
        ('Bottom', ('BOTTOM', 'BOT'), ('z', zb), ('x', 1), ('y', 1), ('{t}', '{w} - {t}'), (yf, '{d} - {t}'),
         [(a, b, None, None) for a, b in (('{vx%d} - {vt} / 2' % i, '{vx%d} + {vt} / 2' % i) for i in range(1, nfb + 1))]
         + [(None, None, a, b) for a, b in (('{vy%d} - {vt} / 2' % i, '{vy%d} + {vt} / 2' % i)
                                             for i in range(1, nlr + 1))]),
    ]
    # the lid's name (NM Small Box, 14 Dec): only with o['lidname'] (NM Drawer's Top board: always, as before), and
    # never on a sliding lid with a finger pull. No name = no name side for Lay Flat: it lays a lid inside face up
    # (rabbets up), a lid with a finger pull top up (attribute FACEUP)
    lid_named = o.get('lidname', True) and not lid_pull(o)
    if o['top'] and lid_named:
        faces.append(('Top', ('TOP', 'TOP'), ('z', '{h} - {tt}'), ('x', -1), ('y', 1), ('{t}', '{w} - {t}'),
                      (yf, '{d} - {t}'), []))
    if lid == 'straight' and lid_named:      # its underside, inside the walls' outline
        faces.append(('Lid', ('LID', 'LID'), ('z', '{h}'), ('x', -1), ('y', 1), ('{t}', '{w} - {t}'),
                      ('{t}', '{d} - {t}'), []))
    elif lid == 'slide' and lid_named and lid_x(o):    # the underside of its middle, clear of the edge rabbets
        faces.append(('Lid', ('LID', 'LID'), ('z', '{lzb}'), ('x', -1), ('y', 1),
                      ('{t} + {ge}' if lid_butt(o) else '0 mm', '{w}'), ('{t} + {ge}', '{d} - {t} - {ge}'), []))
    elif lid == 'slide' and lid_named:
        faces.append(('Lid', ('LID', 'LID'), ('z', '{lzb}'), ('x', -1), ('y', 1), ('{t} + {ge}', '{w} - {t} - {ge}'),
                      ('0 mm', '{d} - {t} - {ge}' if lid_butt(o) else '{d}'), []))
    for i in range(1, nfb + 1):      # F-B dividers: notched from the top where the L-R ones cross
        faces.append(('Divider F-B %d' % i, ('DIV FB%d' % i, 'FB%d' % i), ('x', '{vx%d} + {vt} / 2' % i), ('y', 1),
                      ('z', 1), (yf, '{d} - {t}'), (zb, zt), [(a, b, mid, zt) for a, b in dy]))
    for i in range(1, nlr + 1):      # L-R dividers: notched from below where the F-B ones cross
        faces.append(('Divider L-R %d' % i, ('DIV LR%d' % i, 'LR%d' % i), ('y', '{vy%d} - {vt} / 2' % i), ('x', 1),
                      ('z', 1), ('{t}', '{w} - {t}'), (zb, zt), [(a, b, zb, mid) for a, b in dx]))
    if out:
        # outside faces, read from outside: r flips. No dados / groove there (outside_ok); the slide line groove
        # runs along both sides, so that band is out. The box front only behind a false front (never on a face
        # you see); a face keeps its name inside, the false front on its back, as before.
        mark = [(None, None, '{sline} - {sh} / 2 - {smw} / 2', '{sline} - {sh} / 2 + {smw} / 2')] \
            if has_slides(o) and o['marks'] else []
        swap = {
            'Left': (('x', '0 mm'), ('y', -1), mark),
            'Right': (('x', '{w}'), ('y', 1), mark),
            'Back': (('y', '{d}'), ('x', -1), []),
            'Bottom': (('z', '0 mm'), ('x', -1), []),         # the underside (bottom between the 4 walls)
            'Top': (('z', '{h}'), ('x', 1), []),
        }
        if o['ff']:
            swap['Front'] = (('y', '0 mm'), ('x', 1), front_cut + holes)
        faces = [(n, parts, *swap[n][:2], u, rr, ur, swap[n][2]) if n in swap else (n, parts, pl, r, u, rr, ur, ob)
                 for n, parts, pl, r, u, rr, ur, ob in faces]
    if o['ff']:                      # its back, against the box front
        faces.append(('False front', ('FALSE FRONT', 'FF'), ('y', '0 mm'), ('x', -1), ('z', 1),
                      ('-{fs}', '{w} + %s' % ('{ffr}' if o.get('ffr') else '{fs}')), ('-{fb}', '{h} + {ftop}'),
                      list(front_cut)))
    have = {b.name for b in comp.bRepBodies}
    todo = [dict(body=n, labels=ne.labels(name, *parts), plane=pl, r=r, u=u, rr=rr, ur=ur, obst=ob)
            for n, parts, pl, r, u, rr, ur, ob in faces if n in have]
    placed, missing = ne.add(comp, todo, o.get('eh') or ne.DEFAULT_H, m.x, lambda e: m.ev(e) * 10)
    txt = 'Part names on the %s faces (%s letters, for one V-bit pass: Trace / Engrave): %s' % (
        'outside' if out else 'inside', o.get('eh') or ne.DEFAULT_H, ', '.join(t for _, t in placed) or 'none')
    if out:
        txt += '. Lay Flat puts those boards outside face up'
        if has_slides(o) and o['marks']:
            try:
                n = slide_lines(o, m, comp, face)
                txt += (', so the slide line grooves face up: a %g mm line on each ("Left / Right slide line") is cut '
                        'with the names\' V-bit pass (NM Name Trace), the 1 mm groove is narrower than the end mills. '
                        'It marks the groove\'s centre line: a 60 deg V-bit 0.75 mm deep leaves a line about 0.87 mm '
                        'wide, not the full 1 mm groove' % round(n, 1))
            except Exception:
                nm.log('slide line wires failed:\n' + traceback.format_exc())
                txt += ', so the slide line grooves face up (the line for the V-bit failed, see nmj_log.txt)'
        if not o['ff']:
            txt += '; the box front keeps its name inside (its outside is the face you see)'
    elif o.get('eout'):
        txt += '. Names + slide marks outside: off, %s' % outside_why(o)
    if missing:
        txt += '. No room for: %s' % ', '.join(missing)
    return txt


def groove_y(o, face, cm):
    """The slide line groove's front and back ends (y expressions). It stops one bit width short of the front / back
    boards, so it never crosses a finger, slot or dogbone. cm(option key) = that option's value in cm."""
    clear = '{t} + {bit}'
    if face:
        y0 = '{et} + {sback}'                        # the sides start behind the face; nothing crosses them there
    else:
        y0 = clear if cm('t') + bit_mm(o) / 10 >= cm('sback') else '{sback}'
    return y0, '{d} - (%s)' % clear


def slide_lines(o, m, comp, face):
    """Names outside: a line along the slide line groove's centre on the outside of both sides ("Left slide line"),
    as long as the groove. The groove (1 mm) is narrower than any end mill, so the names' V-bit pass (NM Name Trace)
    marks it along this line (0.75 mm deep with a 60 deg bit: about 0.87 mm wide, a centre mark, not the full groove).
    A wire like the names: Lay Flat takes it with its side. Its length is fixed: a change that moves the groove ends
    rebuilds the drawer (nm_edit.size_changes). Returns the length in mm."""
    import nm_engrave as ne
    y0, y1 = groove_y(o, face, lambda k: m.ev(m.x('{%s}' % k)))
    length = round((m.ev(m.x(y1)) - m.ev(m.x(y0))) * 10, 3)
    z = '{sline} - {sh} / 2'                  # the groove's centre line
    ne.add_ticks(comp, [(side + ne.LINE, ne.slide_line('y', length), {'x': x, 'y': y0, 'z': z})
                        for side, x in (('Left', '0 mm'), ('Right', '{w}'))], m.x, 'Slide line (V-bit)')
    return length


def tick_spans(o, face):
    """The slide line ticks on each side: [(y0, y1, z)] expressions, front tick first. 1/2 in in from each end of
    the side, or just past the finger joint + one bit width where 1/2 in lands in it (the dogbones)."""
    ye = '{et}' if face else '0 mm'           # front end of the side (with a face: where it meets the face)
    yf = '{et}' if face else '{t}'            # inside of the front board: the joint ends there
    a = 'max(%s + 12.7 mm; %s + {bit})' % (ye, yf)
    b = 'min({d} - 12.7 mm; {d} - {t} - {bit})'
    z = '{sline} - {sh} / 2'                  # the slide's centre line = the groove on the outside
    return [(a, '%s + %g mm' % (a, 10.0), z), ('%s - %g mm' % (b, 10.0), b, z)]


def slide_ticks(o, m, comp, face, nlr):
    """Short ticks on the slide line on the inside of both sides, near each end: the groove on the outside lies face
    down in Lay Flat and is not cut, so you square these over to the outside before glue-up. Wires like the names
    ("Left tick 1"), so the name trace (V-bit) cuts them. Returns the summary line."""
    import nm_engrave as ne
    (fa, _, z), (_, bb, _) = tick_spans(o, face)
    mm = lambda e: m.ev(m.x(e)) * 10
    dados = [(mm('{vy%d} - {vw} / 2' % i), mm('{vy%d} + {vw} / 2' % i)) for i in range(1, nlr + 1)]
    ends = (('front', fa, 1, mm(fa), mm('%s + %g mm' % (fa, ne.TICK_LEN))),
            ('back', bb, -1, mm('%s - %g mm' % (bb, ne.TICK_LEN)), mm(bb)))
    todo, notes = [], []
    for k, (end, y, sign, y0, y1) in enumerate(ends, 1):
        if any(d0 - ne.MARGIN < y1 and y0 < d1 + ne.MARGIN for d0, d1 in dados):
            notes.append('no %s tick (a divider dado is there)' % end)
            continue
        for side, x in (('Left', '{t}'), ('Right', '{w} - {t}')):
            todo.append(('%s tick %d' % (side, k), ne.tick_lines('y', sign, 'z'), {'x': x, 'y': y, 'z': z}))
    if todo:
        ne.add_ticks(comp, todo, m.x)
    at = [round(ends[0][3] - mm('{et}' if face else '0 mm'), 1), round(mm('{d}') - ends[1][4], 1)]
    moved = '' if at == [12.7, 12.7] else ' (1/2 in is in the finger joint + bit clearance there)'
    return ('Slide line ticks on the inside of both sides, %g mm from the front end and %g mm from the back end%s: '
            'square them over to the outside (the groove there lies face down in Lay Flat)%s' % (
                at[0], at[1], moved, '; ' + ', '.join(notes) if notes else ''))


def lid_boards(o, m, up, pre, rabbet, sides):
    """The lid of a Small Box (lid_kind): a body 'Lid' in its closed place, plus for a sliding lid the grooves in the
    walls (lid_low: built lowered to {lh}). Returns the result lines.
    Straight: a plain board the box's outside size on top of the walls ({h} to {h} + {lt}), no joint.
    Sliding: grooves {lgw} wide ({lw} + 2 x {lg} play, at least the bit), {lgd} deep, {la} below the top of the walls;
    along Y (lid_x False): through = in both sides, open at the front and back; butt = in both sides and the back, open
    at the front. Along X: the same in the front and back walls, butt stopping in the left side (open at the right). The lid
    edge (thickness {lw}) rests {lg} above the groove bottom, its side edges stop {lsp} short of the groove bottoms
    (side play per side, 16 Dec; before: {ge}, as the bottom panel), a butt lid's stop end {ge} short. {lw} < {lt}:
    the edges are rabbeted on the UNDERSIDE (tongue flush with the lid top), so
    the rabbets face the inside: Lay Flat puts that face up and the CNC cuts them from above; the thick middle hangs
    below the groove, so the lowered walls ({lh} = lid underside - {lg}) let it slide over them. Butt: the two corners
    at the stop end chamfered {lc} (the bit leaves the groove's corners round), as the grooved bottom's corners."""
    v = lambda k: up.itemByName(pre + k).value * 10
    if lid_kind(o) == 'straight':
        m.box('Lid', '0', '0', '{w}', '{d}', '{h}', '{h} + {lt}')
        return ['Lid: a plain %g mm board on top of the walls (lifts off), %g x %g mm; the box is %g mm high with it'
                % (round(v('lt'), 2), round(v('w'), 2), round(v('d'), 2), round(v('h') + v('lt'), 2))]
    butt, along_x = lid_butt(o), lid_x(o)
    if along_x:               # grooves in the front and back (+ the left side: butt); the lid stops at the left
        x0, x1 = ('{t} - {lgd} + {ge}' if butt else '0', '{w}')
        y0, y1 = '{t} - {lgd} + {lsp}', '{d} - {t} + {lgd} - {lsp}'
        m.box('Lid groove', '{t} - {lgd}' if butt else '-1 mm', '{t} - {lgd}', '{w} + 1 mm', '{d} - {t} + {lgd}',
              '{lz}', '{lz} + {lgw}', CUT, sides(*(('Front', 'Back', 'Left') if butt else ('Front', 'Back'))))
    else:                     # grooves in the sides (+ the back: butt); the lid stops at the back
        x0, x1 = '{t} - {lgd} + {lsp}', '{w} - {t} + {lgd} - {lsp}'
        y0, y1 = '0', '{d} - {t} + {lgd} - {ge}' if butt else '{d}'
        m.box('Lid groove', '{t} - {lgd}', '-1 mm', '{w} - {t} + {lgd}', '{d} - {t} + {lgd}' if butt else '{d} + 1 mm',
              '{lz}', '{lz} + {lgw}', CUT, sides(*(('Left', 'Right', 'Back') if butt else ('Left', 'Right'))))
    lid = m.box('Lid', x0, y0, x1, y1, '{lzb}', '{lzb} + {lt}')
    if butt:                  # before the rabbets: the corner edge is still one straight edge through the board
        X0, X1, Y0, Y1 = [m.ev(m.x(e)) for e in (x0, x1, y0, y1)]
        if along_x:           # the two corners at the stop end (x = X0)
            at = lambda q: abs(q.x - X0) < 1e-5 and min(abs(q.y - Y0), abs(q.y - Y1)) < 1e-5
        else:                 # the two back corners (y = Y1)
            at = lambda q: abs(q.y - Y1) < 1e-5 and min(abs(q.x - X0), abs(q.x - X1)) < 1e-5
        keep = lambda e: at(e.startVertex.geometry) and at(e.endVertex.geometry)
        if o.get('lround'):   # a round instead of the chamfer, clearing the same (LID_ROUND)
            m.corner_fillet(lid, 2, '{lr}', 'Lid stop corners', keep=keep)
        else:
            m.corner_chamfer(lid, 2, '{lc}', 'Lid stop corners', keep=keep)
    if rabbet:                # underside rabbets: the lid edge = the groove width
        z0, z1 = '{lzb} - 1 mm', '{lzb} + {lt} - {lw}'
        parts = sides('Lid')
        # the thick middle clears the wall inside faces by {ge}, at least the side play (it moves that far sideways)
        if along_x:
            m.box('Lid rabbet front', '-1 mm', '{t} - {lgd} - 1 mm', '{w} + 1 mm', '{t} + max({ge}; {lsp})', z0, z1,
                  CUT, parts)
            m.box('Lid rabbet back', '-1 mm', '{d} - {t} - max({ge}; {lsp})', '{w} + 1 mm', '{d} - {t} + {lgd} + 1 mm',
                  z0, z1, CUT, parts)
            if butt:
                m.box('Lid rabbet left', '-1 mm', '{t} - {lgd} - 1 mm', '{t} + {ge}', '{d} - {t} + {lgd} + 1 mm',
                      z0, z1, CUT, parts)
        else:
            m.box('Lid rabbet left', '{t} - {lgd} - 1 mm', '-1 mm', '{t} + max({ge}; {lsp})', '{d} + 1 mm', z0, z1, CUT,
                  parts)
            m.box('Lid rabbet right', '{w} - {t} - max({ge}; {lsp})', '-1 mm', '{w} - {t} + {lgd} + 1 mm', '{d} + 1 mm',
                  z0, z1, CUT, parts)
            if butt:
                m.box('Lid rabbet back', '{t} - {lgd} - 1 mm', '{d} - {t} - {ge}', '{w} - {t} + {lgd} + 1 mm',
                      '{d} + 1 mm', z0, z1, CUT, parts)
    pull = []
    if lid_scoop(o):          # the scooped pull: a dish in the top; Lay Flat lays this lid top up (attribute faceup)
        pull = scoop_cut(o, m, up, pre, sides('Lid'))
    elif lid_pull(o):         # the finger pull slot in the top; Lay Flat lays this lid top up (attribute faceup)
        pull = pull_cut(o, m, up, pre, sides('Lid'))
    lgw, lw, lg, lt, sp = v('lgw'), v('lw'), v('lg'), v('lt'), v('lsp')
    words = {(False, False): ('through (slides out at the front or the back)', 'two sides', 'the front and back are'),
             (False, True): ('butt (slides in at the front, stops in the back wall)', 'sides and the back',
                             'the front is'),
             (True, False): ('through (slides out to the left or the right)', 'front and back', 'the two sides are'),
             (True, True): ('butt (slides out to the right, stops in the left side)', 'front, the back and the left '
                            'side', 'the right side is')}[(along_x, butt)]
    lx, ly = [round(m.ev(m.x('(%s) - (%s)' % (b, a))) * 10, 1) for a, b in ((x0, x1), (y0, y1))]
    if up.itemByName(pre + 'lgt'):
        gap = 'slide gap %s total (%slgt): %s above and below the lid edge' % (mm_in(2 * lg), pre, mm_in(lg))
    else:
        gap = '%s play per side in the groove (the slide gap, %slg)' % (mm_in(lg), pre)
    out = ['Sliding lid, %s: grooves %s wide x %s deep, %s below the top of the walls, in the %s'
           % (words[0], mm_in(lgw), mm_in(v('lgd')), mm_in(v('la')), words[1]),
           'Lid %g x %g x %g mm (%s x %s x %s in): %s; side play %s per side (%slsp), %s total; %s %s high so '
           'the lid slides over' % (lx, ly, round(lt, 1), '%.2f' % (lx / 25.4), '%.2f' % (ly / 25.4),
                                    '%.2f' % (lt / 25.4), gap, mm_in(sp), pre, mm_in(2 * sp), words[2], mm_in(v('lh')))]
    if rabbet:
        out.append('Lid edges rabbeted on the underside to %s (the groove width), %s wide: Lay Flat puts that face up'
                   % (mm_in(lw), mm_in(v('lgd') - sp + max(v('ge'), sp))))
    if butt and o.get('lround'):
        out.append('Lid corners at the stop end rounded, radius %s (%slr): clears the round groove ends the bit '
                   'leaves, as the %s chamfer would' % (mm_in(v('lr')), pre, mm_in(v('lc'))))
    elif butt:
        out.append('Lid corners at the stop end chamfered %s (the bit leaves the groove corners round)' % mm_in(v('lc')))
    out += pull
    if lgw > lw + 2 * lg + 0.01:
        out.append('Note: the lid groove is %s wide (the bit) for a %s lid edge, so the lid sits loose (%s play): a '
                   'smaller bit or a wider groove setting.' % (mm_in(lgw), mm_in(lw), mm_in(lgw - lw)))
    return out


FACEUP = ('NMJoinery', 'faceup')    # body attribute: 'outside' = NM Lay Flat lays its outside face up (nm_flat.lay)


def pull_cut(o, m, up, pre, parts):
    """The finger pull of a sliding lid (lid_pull): a slot {lpw} wide along the slide and {lpl} long across it,
    round ends (radius {lpw} / 2, so any bit up to {lpw} cuts it), {lpd} = 1/3 of the lid deep into its top, its near
    edge {lpe} in from the pull end (right / front: pull_slot). Each piece is its own sketch (as notch_pull), so a
    resize never splits a region. The lid gets the attribute FACEUP = 'outside': Lay Flat lays it top up, and the
    CNC cuts the slot from above (a lid with underside rabbets has no pull: check()). Returns the result lines."""
    x0, x1, y0, y1 = pull_slot(o)
    r, top, sks = '{lpw} / 2', '{lzb} + {lt}', []

    def sk(tag):
        k = m.comp.sketches.add(m.comp.xYConstructionPlane)
        k.name = 'Sk Lid finger pull ' + tag
        sks.append(k)
        return k
    if lid_x(o):              # the slot runs across in Y: round ends at y0 / y1
        cx = '{w} - {lpe} - {lpw} / 2'
        m.rect(sk('middle'), m.x(x0), m.x('%s + %s' % (y0, r)), m.x(x1), m.x('%s - %s' % (y1, r)))
        for tag, y in (('end 1', '%s + %s' % (y0, r)), ('end 2', '%s - %s' % (y1, r))):
            m.circle(sk(tag), m.x(cx), m.x(y), m.x('{lpw}'))
    else:                     # across in X: round ends at x0 / x1
        cy = '{lpe} + {lpw} / 2'
        m.rect(sk('middle'), m.x('%s + %s' % (x0, r)), m.x(y0), m.x('%s - %s' % (x1, r)), m.x(y1))
        for tag, x in (('end 1', '%s + %s' % (x0, r)), ('end 2', '%s - %s' % (x1, r))):
            m.circle(sk(tag), m.x(x), m.x(cy), m.x('{lpw}'))
    f = m.extrude(sks, CUT, m.x('%s - {lpd}' % top), m.x('%s + 1 mm' % top), parts)
    f.name = 'Lid finger pull'
    try:
        m.body('Lid').attributes.add(FACEUP[0], FACEUP[1], 'outside')
        laid = 'the lid is marked to lie top up in Lay Flat, so the CNC cuts the slot from above'
    except Exception:
        nm.log('lid faceup attribute failed:\n' + traceback.format_exc())
        laid = 'NOTE: the lid could not be marked top up for Lay Flat (see nmj_log.txt): check the slot faces up'
    v = lambda k: up.itemByName(pre + k).value * 10
    return ['Finger pull in the lid top at the %s end: a slot %s wide (along the slide) x %s long, round ends, %s '
            'deep (1/3 of the lid), %s in from the end (%slpw / %slpl / %slpd / %slpe); %s'
            % ('right' if lid_x(o) else 'front', mm_in(v('lpw')), mm_in(v('lpl')), mm_in(v('lpd')), mm_in(v('lpe')),
               pre, pre, pre, pre, laid)]


def _mark_faceup(m):
    """The lid lies top up in Lay Flat (FACEUP 'outside'). Returns the words for the result line."""
    try:
        m.body('Lid').attributes.add(FACEUP[0], FACEUP[1], 'outside')
        return 'the lid is marked to lie top up in Lay Flat, so the CNC cuts it from above'
    except Exception:
        nm.log('lid faceup attribute failed:\n' + traceback.format_exc())
        return 'NOTE: the lid could not be marked top up for Lay Flat (see nmj_log.txt): check the pull faces up'


def _sketch_axes(sk):
    """[(world axis 0/1/2, sign)] of the sketch's x and y directions (a sketch on a construction plane through the
    world axes, or offset from one)."""
    out = []
    for v in (sk.xDirection, sk.yDirection):
        c = (v.x, v.y, v.z)
        i = max(range(3), key=lambda k: abs(c[k]))
        out.append((i, 1 if c[i] > 0 else -1))
    return out


def scoop_cut(o, m, up, pre, parts):
    """The scooped finger pull of a sliding lid (lid_scoop): one sketch on the vertical plane down the middle of the
    lid along the slide, one revolve cut of the lid. Section (s = along the slide, z up): end rim P_e at {lpe} from the
    pull end on the lid top, deepest point P_d {lse} further in and {lpd} down, inner rim P_i {lsl} in from P_e; two
    arcs P_i-P_d and P_d-P_e, each centred on the vertical through P_d (so they meet level, tangent, and each is fixed by
    its two ends); closed 1 mm above the top. Turned +-80 deg round the line {lsr} above the top through the section
    (only the lid is cut). Returns the result lines."""
    along_x = lid_x(o)
    top, deep, cap, axz = '{lzb} + {lt}', '{lzb} + {lt} - {lpd}', '{lzb} + {lt} + 1 mm', '{lzb} + {lt} + {lsr}'
    if along_x:               # slides along X, pull end on the right (x = w); the section plane y = d / 2
        se, sd, si = '{w} - {lpe}', '{w} - {lpe} - {lse}', '{w} - {lpe} - {lsl}'
        base, off, cut_axis, s_axis = m.comp.xZConstructionPlane, '{d} / 2', 1, 0
    else:                     # slides along Y, pull end at the front (y = 0); the section plane x = w / 2
        se, sd, si = '{lpe}', '{lpe} + {lse}', '{lpe} + {lsl}'
        base, off, cut_axis, s_axis = m.comp.yZConstructionPlane, '{w} / 2', 0, 1
    cps = m.comp.constructionPlanes
    ci = cps.createInput()
    ci.setByOffset(base, VI(m.x(off)))
    cp = cps.add(ci)
    want = m.ev(m.x(off))
    got = (cp.geometry.origin.x, cp.geometry.origin.y, cp.geometry.origin.z)[cut_axis]
    if abs(got - want) > 1e-6:             # the base plane's normal points the other way: offset the other way
        cp.deleteMe()
        ci = cps.createInput()
        ci.setByOffset(base, VI('-(%s)' % m.x(off)))
        cp = cps.add(ci)
    cp.name = 'Lid scoop section plane'
    cp.isLightBulbOn = False
    sk = m.comp.sketches.add(cp)
    sk.name = 'Sk Lid scooped pull'
    ax = _sketch_axes(sk)

    def sx(s, z):             # world (s along the slide, z) -> signed sketch-space expressions (X, Y)
        w = {s_axis: m.x(s), 2: m.x(z)}
        return tuple(w[i] if sg > 0 else '-(%s)' % w[i] for i, sg in ax)

    def pt(s, z):
        X, Y = sx(s, z)
        p = sk.sketchPoints.add(P3(m.ev(X), m.ev(Y), 0))
        m.place(sk, p, X, Y)
        return p
    pe, pd, pi = pt(se, top), pt(sd, deep), pt(si, top)
    qe, qi = pt(se, cap), pt(si, cap)
    ae, ai = pt(se, axz), pt(si, axz)
    L = sk.sketchCurves.sketchLines
    L.addByTwoPoints(pe, qe)
    L.addByTwoPoints(qe, qi)
    L.addByTwoPoints(qi, pi)
    axis = L.addByTwoPoints(ae, ai)
    axis.isConstruction = True
    gc = sk.geometricConstraints
    for a, b in ((pi, pd), (pd, pe)):        # each arc: from its rim to the deepest point, centre over the deepest point
        ga, gb, g0 = a.geometry, b.geometry, pd.geometry
        # the centre lies on the line through P_d square to the lid top, equidistant from both ends
        n = (ga.x - gb.x, ga.y - gb.y)
        if ax[0][0] == 2:     # sketch x is the vertical: the centre has P_d's sketch y
            cy = g0.y
            cx = ((ga.x ** 2 - gb.x ** 2) + (ga.y - cy) ** 2 - (gb.y - cy) ** 2) / (2 * n[0])
        else:
            cx = g0.x
            cy = ((ga.y ** 2 - gb.y ** 2) + (ga.x - cx) ** 2 - (gb.x - cx) ** 2) / (2 * n[1])
        r = math.hypot(ga.x - cx, ga.y - cy)
        mid = P3(cx + (ga.x + gb.x - 2 * cx) / 2, cy + (ga.y + gb.y - 2 * cy) / 2, 0)
        k = math.hypot(mid.x - cx, mid.y - cy)
        mid = P3(cx + (mid.x - cx) * r / k, cy + (mid.y - cy) * r / k, 0)
        arc = sk.sketchCurves.sketchArcs.addByThreePoints(ga, mid, gb)
        for e, p in ((arc.startSketchPoint, a), (arc.endSketchPoint, b)):
            if e.geometry.distanceTo(p.geometry) > e.geometry.distanceTo((b if p is a else a).geometry):
                p = b if p is a else a
            gc.addCoincident(e, p)
        if ax[0][0] == 2:
            gc.addHorizontalPoints(arc.centerSketchPoint, pd)
        else:
            gc.addVerticalPoints(arc.centerSketchPoint, pd)
    prof = None
    for i in range(sk.profiles.count):
        p = sk.profiles.item(i)
        if prof is None or p.areaProperties().area < prof.areaProperties().area:
            prof = p
    rv = m.comp.features.revolveFeatures
    ri = rv.createInput(prof, axis, CUT)
    ri.setAngleExtent(True, VI('160 deg'))
    ri.participantBodies = parts
    f = rv.add(ri)
    f.name = 'Lid scooped pull'
    laid = _mark_faceup(m)
    v = lambda k: up.itemByName(pre + k).value * 10
    q = scoop_mm(v('lsl'), v('lpd'), v('lpl'))
    return ['Scooped finger pull in the lid top at the %s end: a smooth dish %s long (along the slide) x %s wide, %s '
            'deep (1/3 of the lid) at its deepest point %s in from its end rim, which is %s in from the lid end; '
            'walls slope all round: end wall %.0f deg, inner slope %.0f deg (the thumb slides in), sides up to %.0f '
            'deg (%slsl / %slpl / %slpd / %slpe); cut with a 3D toolpath by the job\'s bit (NM Sheet Setup "Scooped '
            'pull"), light sanding after; %s'
            % ('right' if along_x else 'front', mm_in(v('lsl')), mm_in(v('lpl')), mm_in(v('lpd')), mm_in(v('lse')),
               mm_in(v('lpe')), q['end_deg'], q['inner_deg'], q['side_deg'], pre, pre, pre, pre, laid)]


def build(o):
    """Builds the drawer from the dialog options o. Returns (occurrence, text lines)."""
    if slide_mode(o) and not o.get('_pre'):
        o = dict(o, sl=catalog_length(o, o['sl']))   # 19.685 in -> 500 mm exactly
    if lid_kind(o) == 'slide' and lid_x(o) and not has_face(o):
        o = dict(o, layout=1)        # lid along X: the front and back run the full width, the sides sit between
    des = nm.design()
    nm.ensure_globals(des)
    pre = o.get('_pre') or unique_prefix(des, o['name'])
    up = des.userParameters
    um = des.unitsManager
    same_t = abs(um.evaluateExpression(o['bt'], 'mm') - um.evaluateExpression(o['t'], 'mm')) < 1e-6
    face = has_face(o)
    same_et = face and abs(um.evaluateExpression(o['et'], 'mm') - um.evaluateExpression(o['t'], 'mm')) < 1e-6
    face_t = [('et', '{t}' if same_et else o['et'])] if face else []    # the face: its own thickness (3/4" on 1/2")
    if slide_mode(o):
        if o['size'] == MINUS:      # the typed / picked face size is a parameter: Change Parameters resizes the box
            params = [(k, o[k]) for k in MINUS_KEYS + ('sg', 'sl')] + [('t', o['t'])] + face_t + [
                ('w', '{mw} - 2 * {sg}'), ('d', '%s + {et}' % box_len(o) if face else box_len(o)), ('h', '{mh} - {eb}' if face else '{mh}')]
        else:
            params = [(k, o[k]) for k in OPENING_KEYS] + [('t', o['t'])] + face_t + [
                ('w', '{ow} - 2 * {sg}'), ('d', '%s + {et}' % box_len(o) if face else box_len(o)), ('h', '{oh} - {ot} - {ob}')]
        # overall depth with a face: the face is in front of the sides, the sides = the slide
        if o.get('obl'):
            params.insert(0, ('bl', o['bl']))
        if has_slides(o):
            params += [('sh', o['sh']), ('sline', '{h} / 2 + {sh} / 2' if o['spos'] == 0 else o['sline'])]
            if o['marks']:
                params += [('sback', o['sback']), ('smw', '1 mm'), ('smd', '0.5 mm')]
    else:
        params = [('t', o['t'])] + face_t + [('w', o['w']), ('d', o['d']), ('h', o['h'])]
    params += [('bt', '{t}' if same_t else o['bt'])]      # t / et come first: the face depth {sl} + {et} needs it
    if needs_jg(o):
        params.append(('jg', o['jg']))                      # glue gap per side: joints, groove, dados
    params.append(('bit', o.get('bit') or 'nmj_bit'))       # the drawer's own bit: reliefs, groove, dados, marks
    if o.get('fw') and int(o['joints']) == 0:                # Small Box: target finger width (the NM Box finger_w)
        same_fw = abs(um.evaluateExpression(o['fw'], 'mm') - um.evaluateExpression(o['t'], 'mm')) < 1e-6
        params.append(('fw', '{t}' if same_fw else o['fw']))
    blind = face and o['joints'] == 0 and int(o['ejoint']) == 0
    if face:
        params += face_params(o)
        if o.get('er'):                # side by side in a bank: the face reaches a different amount past the right
            params.append(('er', o['er']))
        if blind:
            params.append(('fd', '%g * {et}' % float(o['efrac'])))
    if o['top']:
        params.append(('tt', '{bt}' if o['bottom'] == 0 else '{t}'))
    if o['bottom'] == 1:
        params += [('gd', o['gd']), ('gh', o['gh']), ('gg', '{jg}'),
                   ('gw', 'max({bt} + 2 * {gg}; {bit})')]   # a thin bottom: the groove is as wide as the bit
    nfb, nlr = div_counts(o)
    lid = lid_kind(o)
    slide, butt = lid == 'slide', lid_butt(o)
    if o['bottom'] == 1 or nfb or nlr or slide:
        params.append(('ge', '1 mm'))
    if o['bottom'] == 1:      # 45 deg corner chamfer on the bottom panel: clears the round groove ends (bit radius)
        params.append(('gc', '{gd} - 2 * {ge} + {bit} / 2 + 0.3 mm'))
    rabbet = False
    if lid:
        params.append(('lt', '{t}'))                         # the lid: the same stock as the walls
    if slide:
        same_lw = abs(um.evaluateExpression(o['lw'], 'mm') - um.evaluateExpression(o['t'], 'mm')) < 1e-6
        rabbet = not same_lw                                 # a narrower groove: the lid edges are rabbeted
        params += [('lw', '{lt}' if same_lw else o['lw']), ('la', o['la']), ('lgd', o['lgd']),
                   ('lsp', o.get('lsp') or '{ge}')]         # side play / side (16 Dec; no setting: {ge}, as before)
        if o.get('lgt'):      # Small Box: the slide gap is the total play; lg = the play per side
            params += [('lgt', o['lgt']), ('lg', '{lgt} / 2')]
        else:                 # per side (Small Boxes before the total, 13 Dec) / no setting: the glue gap
            params.append(('lg', o.get('lg') or '{jg}'))
        params += [('lgw', 'max({lw} + 2 * {lg}; {bit})'),   # a thin lid edge: the groove is as wide as the bit
                   ('lz', '{h} - {la} - {lgw}'),             # groove bottom
                   ('lzb', '{lz} + {lg} + {lw} - {lt}'),     # lid underside: its edge rests on the groove bottom + play
                   ('lh', '{lzb} - {lg}')]                   # front (+ back) wall top: the lid slides over it
        if butt:              # the groove turns the back corners: the bit leaves them round
            params.append(('lc', LID_CHAMFER))
            if o.get('lround'):
                params.append(('lr', LID_ROUND))
        if lid_pull(o):       # finger pull slot in the lid top: 1/3 of the lid deep, 50 mm long (less if narrow)
            W = pull_across(o)
            lpl = ('lpl', 'min(50 mm; max(0.4 * (%s); %s - 40 mm))' % (W, W))
            if lid_scoop(o):  # scooped: a dish {lsl} long, {lpl} wide, {lpd} deep (no slot width {lpw})
                params += [('lsl', o.get('lsl') or SCOOP_LEN), ('lpd', '{lt} / 3'), ('lpe', '%g mm' % PULL_END), lpl,
                           ('lse', '%g * {lsl}' % SCOOP_DEEP),
                           ('lsr', '1 mm * (({lpl} / 2 / 1 mm) * ({lpl} / 2 / 1 mm) / (2 * {lpd} / 1 mm)) - {lpd} / 2')]
            else:
                params += [('lpw', o['lpw']), ('lpd', '{lt} / 3'), ('lpe', '%g mm' % PULL_END), lpl]
    if nfb or nlr:
        params += [('vt', o['vt']), ('vd', o['vd']), ('vdrop', o['vdrop'])]
        narrow = (um.evaluateExpression(o['vt'], 'mm') + 2 * um.evaluateExpression(o['jg'], 'mm')
                  < bit_mm(o) / 10 - 1e-6)                    # thin ply: the bit sets the width
        params.append(('vw', 'max({vt} + 2 * {jg}; {bit})'))   # follows vt and the bit later too
        params.append(('vc', '{bit} / 2 + 0.3 mm'))   # divider ends stepped up / down inside a closed dado end
        for key, n, span in (('vx', nfb, '{w}'), ('vy', nlr, '{d}')):
            for i in range(1, n + 1):
                if key == 'vy' and face:          # front to back: from the inside of the face
                    params.append(('vy%d' % i, '{et} + %d * ({d} - {et} - {t}) / %d' % (i, n + 1)))
                else:
                    params.append(('%s%d' % (key, i), '{t} + %d * (%s - 2 * {t}) / %d' % (i, span, n + 1)))
    if o['pull'] == 1:
        params += [('pw', o['pw']), ('pd', o['pd'])]
    elif o['pull'] == 2:
        params += [('hl', o['hl']), ('hh', o['hh']), ('pz', o['pz'])]
    elif o['pull'] == 3:
        params += [('uw', o['uw']), ('uh', o['uh']), ('ur', o['ur']), ('ue', o['ue'])]
    if o['ff']:
        params += [('ft', o['ft']), ('fs', o['fs']), ('ftop', o['ftop']), ('fb', o['fb'])]
        if o.get('ffr'):
            params.append(('ffr', o['ffr']))
        if o['holes']:
            params += [('hd', o['hd']), ('hx', '50 mm'), ('hz', '30 mm')]
    exp = lambda e: re.sub(r'\{(\w+)\}', lambda m: pre + m.group(1), e)
    for k, e in params:
        c = ('face past the left box side' if k == 'es' and o.get('er') else
             'false front past the left box side' if k == 'fs' and o.get('ffr') else
             bit_comment(o) if k == 'bit' else jg_comment(e) if k == 'jg' else COMMENTS.get(k)) or (
            '%s divider %s: centre from the %s' % (
            'front-to-back' if k.startswith('vx') else 'left-to-right', k[2:], 'left' if k.startswith('vx') else 'front'))
        up.add(pre + k, VI(exp(e)), 'mm', '%s: %s' % (o['name'], c))

    root = des.rootComponent
    occ = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    comp = occ.component
    comp.name = o['name']
    m = Maker(comp, pre)
    if face:                      # the front is the face: wider / taller than the box, the sides butt into it
        lay0 = o['layout'] == 0
        walls = (('Left', '0', '{et}', '{t}', '{d}' if lay0 else '{d} - {t}'),
                 ('Right', '{w} - {t}', '{et}', '{w}', '{d}' if lay0 else '{d} - {t}'),
                 ('Front', '-{es}', '0', '{w} + %s' % ('{er}' if o.get('er') else '{es}'), '{et}'),
                 ('Back', '{t}' if lay0 else '0', '{d} - {t}', '{w} - {t}' if lay0 else '{w}', '{d}'))
    elif o['layout'] == 0:        # front & back between the sides
        walls = (('Left', '0', '0', '{t}', '{d}'), ('Right', '{w} - {t}', '0', '{w}', '{d}'),
                 ('Front', '{t}', '0', '{w} - {t}', '{t}'), ('Back', '{t}', '{d} - {t}', '{w} - {t}', '{d}'))
    else:                         # sides between front & back
        walls = (('Front', '0', '0', '{w}', '{t}'), ('Back', '0', '{d} - {t}', '{w}', '{d}'),
                 ('Left', '0', '{t}', '{t}', '{d} - {t}'), ('Right', '{w} - {t}', '{t}', '{w}', '{d} - {t}'))
    low = lid_low(o) if not face else ()      # the sliding lid passes over these
    jointed = [m.box(n, x0, y0, x1, y1, '-{eb}' if face and n == 'Front' else '0',
                     '{h} + {etop}' if face and n == 'Front' else '{lh}' if n in low else '{h}')
               for n, x0, y0, x1, y1 in walls]
    if face and int(o['ejoint']) == 2:     # butt: the face is not jointed (glue / screws / Dominos)
        jointed = [b for b in jointed if b.name != 'Front']
    yf = '{et}' if face else '{t}'          # inside of the front board
    inner = ('{t}', yf, '{w} - {t}', '{d} - {t}')
    if o['bottom'] == 0:
        jointed.append(m.box('Bottom', *inner, '0', '{bt}'))
    if o['top']:
        jointed.append(m.box('Top', *inner, '{h} - {tt}', '{h}'))
    exprs = dict(nm.DEFAULT_EXPR)
    exprs['relief'] = str(int(o['relief']))
    exprs['ratio'] = '%g' % float(o.get('fr', 2.0))
    exprs['gap'] = pre + 'jg'                     # the drawer's own glue gap (not the document's nmj_gap)
    exprs['bit_d'] = pre + 'bit'                  # and its own bit: the finger dogbones / T-bones
    if o.get('fw') and o['joints'] == 0:          # Small Box: its own target finger width (NM Drawer: ratio x board)
        exprs['finger_w'] = pre + 'fw'
    if o['joints'] == 0:
        by_pair = ({frozenset(('Front', n)): {'depth': pre + 'fd'}
                    for n in ('Left', 'Right', 'Bottom', 'Top')} if blind else None)
        made, lines = nm.create_all([b.createForAssemblyContext(occ) for b in jointed], exprs, by_pair=by_pair)
    else:                         # plain panels that butt against each other: Domino, dowels, screws
        lines = ['No joints cut: the boards butt against each other (join them with Dominos, dowels or screws)']

    sides = lambda *names: [m.body(n) for n in names]
    if o['bottom'] == 1:
        m.box('Bottom groove', '{t} - {gd}', yf + ' - {gd}', '{w} - {t} + {gd}', '{d} - {t} + {gd}',
              '{gh} - {gg}', '{gh} - {gg} + {gw}', CUT, sides('Left', 'Right', 'Front', 'Back'))
        bot = m.box('Bottom', '{t} - {gd} + {ge}', yf + ' - {gd} + {ge}', '{w} - {t} + {gd} - {ge}',
                    '{d} - {t} + {gd} - {ge}', '{gh}', '{gh} + {bt}')
        m.corner_chamfer(bot, 2, '{gc}', 'Bottom corners')
        gc, gd, ge = [up.itemByName(pre + k).value * 10 for k in ('gc', 'gd', 'ge')]
        lines.append('Bottom %s in a %s deep groove, corners chamfered %.1f mm (the bit leaves round groove ends)'
                     % (o['bt'], o['gd'], gc))
        gw, bt = up.itemByName(pre + 'gw').value * 10, nm.design().unitsManager.evaluateExpression(o['bt'], 'mm') * 10
        if gw > bt + 2 * up.itemByName(pre + 'gg').value * 10 + 0.01:     # a bit wider than the bottom + glue gap
            lines.append('Note: the groove is %.2f mm wide (the bit) for a %.1f mm bottom, so the bottom sits loose '
                         '(%.1f mm play): glue or shim it, or a thicker bottom / smaller bit.' % (gw, bt, gw - bt))
        if gc >= 2 * (gd - ge):
            lines.append('Note: the groove is shallower than the bit radius + 0.3 mm, so the bottom corner chamfers '
                         'show a little at the inside corners.')
    if lid:
        lines += lid_boards(o, m, up, pre, rabbet, sides)
    stopped = o['top'] or slide                             # dados stop under the Top board / the sliding lid
    if nfb or nlr:
        zb = '{bt}' if o['bottom'] == 0 else '{gh} + {bt}'
        ztop = wall_top(o)
        zt = '%s - {vdrop}' % ztop                          # top edge of the dividers
        zdado = ztop if stopped else '{h} + 1 mm'

        def dado_steps(tag, x0, y0, x1, y1, div):
            # The bit leaves round ends where a dado stops (bit radius in its corners). The part of the divider
            # inside the dado steps back from a closed end by bit radius + 0.3 mm, so it never hits them. Hidden
            # in the dado. At the top it only bites when the dividers come within that of the top board; otherwise
            # it takes 0.01 mm off the hidden tongue, so the cut never misses (a cut that misses is a warning).
            m.box('Dado step %s bottom' % tag, x0, y0, x1, y1, '%s - 1 mm' % zb, '%s + {vc}' % zb, CUT, sides(div))
            if stopped:
                m.box('Dado step %s top' % tag, x0, y0, x1, y1, 'min(%s - 0.01 mm; %s - {vc})' % (zt, ztop), '%s + 1 mm' % zt,
                      CUT, sides(div))
        for i in range(1, nfb + 1):       # front to back: dados in the front and back
            c = '{vx%d}' % i
            m.box('Dado F-B %d' % i, '%s - {vw} / 2' % c, yf + ' - {vd}', '%s + {vw} / 2' % c,
                  '{d} - {t} + {vd}', zb, zdado, CUT, sides('Front', 'Back'))
            m.box('Divider F-B %d' % i, '%s - {vt} / 2' % c, yf + ' - {vd} + {ge}', '%s + {vt} / 2' % c,
                  '{d} - {t} + {vd} - {ge}', zb, zt)
            for end, (y0, y1) in (('front', (yf + ' - {vd} - 1 mm', yf)), ('back', ('{d} - {t}', '{d} - {t} + {vd} + 1 mm'))):
                dado_steps('F-B %d %s' % (i, end), '%s - {vw}' % c, y0, '%s + {vw}' % c, y1, 'Divider F-B %d' % i)
        for i in range(1, nlr + 1):       # left to right: dados in the sides
            c = '{vy%d}' % i
            m.box('Dado L-R %d' % i, '{t} - {vd}', '%s - {vw} / 2' % c, '{w} - {t} + {vd}',
                  '%s + {vw} / 2' % c, zb, zdado, CUT, sides('Left', 'Right'))
            m.box('Divider L-R %d' % i, '{t} - {vd} + {ge}', '%s - {vt} / 2' % c, '{w} - {t} + {vd} - {ge}',
                  '%s + {vt} / 2' % c, zb, zt)
            for end, (x0, x1) in (('left', ('{t} - {vd} - 1 mm', '{t}')), ('right', ('{w} - {t}', '{w} - {t} + {vd} + 1 mm'))):
                dado_steps('L-R %d %s' % (i, end), x0, '%s - {vw}' % c, x1, '%s + {vw}' % c, 'Divider L-R %d' % i)
        txt = ' + '.join(t for t in ('%d front-to-back' % nfb if nfb else '', '%d left-to-right' % nlr if nlr else '') if t)
        lines.append('%s divider(s) in %s deep dados' % (txt, o['vd']))
        if narrow:
            lines.append('Note: dados / notches as wide as the bit (%.2f mm) for the %s dividers, so the dividers '
                         'sit loose: glue or shim them, or thicker dividers / a smaller bit.' % (bit_mm(o), o['vt']))
        if nfb and nlr:                   # half-laps where they cross: F-B notched from the top, L-R from the bottom
            mid = '(%s + %s) / 2' % (zb, zt)
            relief = int(o['relief'])
            fbs = sides(*['Divider F-B %d' % i for i in range(1, nfb + 1)])
            lrs = sides(*['Divider L-R %d' % i for i in range(1, nlr + 1)])
            for i in range(1, nfb + 1):   # at each F-B divider: a notch from below in every L-R divider
                c = '{vx%d}' % i
                sk = m.notch('Lap F-B %d' % i, 'front', '%s - {vw} / 2' % c, '%s + {vw} / 2' % c, mid,
                        '%s - 1 mm' % zb, relief)
                m.extrude(sk, CUT, parts=lrs, through='2 * {d} + 10 mm').name = 'Lap F-B %d' % i
            for i in range(1, nlr + 1):   # at each L-R divider: a notch from above in every F-B divider
                c = '{vy%d}' % i
                sk = m.notch('Lap L-R %d' % i, 'side', '%s - {vw} / 2' % c, '%s + {vw} / 2' % c, mid,
                        '%s + 1 mm' % zt, relief)
                m.extrude(sk, CUT, parts=fbs, through='2 * {w} + 10 mm').name = 'Lap L-R %d' % i
            lines.append('%d half-laps where the dividers cross%s' % (nfb * nlr, ', with %s' % nm.RELIEF_NAMES[relief].lower()
                                                                       if relief else ''))
    if has_slides(o) and o['marks']:       # slide line grooves on the outside of the sides only
        # They stop one bit width short of the front / back boards, so they never cross a finger, slot or dogbone
        # (a groove over the joint would confuse the machining).
        cut = sides('Left', 'Right')
        y0, y1 = groove_y(o, face, lambda k: um.evaluateExpression(o[k], 'mm'))
        for x0, x1 in (('0', '{smd}'), ('{w} - {smd}', '{w}')):
            m.box('Slide line', x0, y0, x1, y1, '{sline} - {sh} / 2 - {smw} / 2',
                  '{sline} - {sh} / 2 + {smw} / 2', CUT, cut)    # on the slide's centre line (its screw holes)
        lines.append('Slide line grooves on both sides, on the centre line of the slide, clear of the joints')
    fronts = ['Front']
    if o['ff']:
        m.box('False front', '-{fs}', '-{ft}', '{w} + %s' % ('{ffr}' if o.get('ffr') else '{fs}'), '0', '-{fb}',
              '{h} + {ftop}')
        fronts.append('False front')
        if o['holes']:
            sk = m.front_sketch('Screw holes')
            zs = ('{h} / 2',) if o['holes'] == 1 else ('{hz}', '{h} - {hz}')
            for x in ('{hx}', '{w} - {hx}'):
                for z in zs:
                    m.front_circle(sk, x, z, '{hd}')
            m.extrude(sk, CUT, parts=sides('Front'), through='2 * {t} + 10 mm').name = 'Screw holes'
    if o['pull']:
        top = '{h} + {ftop}' if o['ff'] else '{h} + {etop}' if face else '{h}'
        sk = m.front_sketch('Pull')
        cx = pull_cx(o)
        if o['pull'] == 3:
            sk = m.notch_pull(top, um.evaluateExpression(o['ue'], 'mm') > 1e-6, sk, cx)
        elif o['pull'] == 1:        # circle through both ends of the scoop and its lowest point
            r = '({pw} * {pw} / 4 + {pd} * {pd}) / (2 * {pd})'      # Fusion rejects ^ on lengths
            m.front_circle(sk, cx, '%s - {pd} + %s' % (top, r), '2 * %s' % r)
        else:
            zc = '%s - {pz}' % top
            half = '({hl} - {hh}) / 2'
            m.front_rect(sk, '%s - %s' % (cx, half), '%s - {hh} / 2' % zc, '%s + %s' % (cx, half), '%s + {hh} / 2' % zc)
            for sgn in ('-', '+'):
                m.front_circle(sk, '%s %s %s' % (cx, sgn, half), zc, '{hh}')
        m.extrude(sk, CUT, parts=sides(*fronts), through='2 * ({t} + {ft}) + 10 mm' if o['ff'] else
                  '2 * {et} + 10 mm' if face else '2 * {t} + 10 mm').name = 'Pull'
    if o['size'] == MINUS:
        mm = lambda k: um.evaluateExpression(o[k], 'mm') * 10
        sp = SLIDES[o['slide']]
        less = mm('eb') if has_face(o) else 0
        lines.insert(0, SIZE_WORD[1 if o.get('ff') else int(o.get('front', 0))].capitalize() + ' %g x %g mm -> box %g wide (%g - 2 x %g mm slide gap) x %g high%s x %g deep'
                     % (mm('mw'), mm('mh'), mm('mw') - 2 * mm('sg'), mm('mw'), mm('sg'), mm('mh') - less,
                        (' (%g - %g face below the box)' % (mm('mh'), less)) if less else '',
                        mm('bl') if o.get('obl') else mm('sl')))
        L = (mm('mh') - less) / 2 + mm('sh') / 2 if o['spos'] == 0 else mm('sline')
        if not has_slides(o):
            lines.insert(1, 'No slides: %g mm play per side' % mm('sg'))
        else:
            lines.insert(1, '%s, %g mm, %s: top of the drawer slide %g mm up from the bottom edge of the box sides '
                         '(its centre line %g mm up), %g mm back from the box front (follows %s_sline)'
                         % (sp['name'], mm('sl'), 'centred on the sides' if o['spos'] == 0 else 'typed line', round(L, 2),
                            round(L - mm('sh') / 2, 2), mm('sback'), pre.rstrip('_')))
        lines.insert(2, 'Picked or typed sizes are parameters %smw / %smh: change them in Change Parameters'
                     % (pre, pre))
    if o['size'] == 1:
        mm = lambda k: um.evaluateExpression(o[k], 'mm') * 10
        sp = SLIDES[o['slide']]
        lines.insert(0, 'Opening %g x %g x %g mm -> box %g wide x %g high x %g deep (%g mm per side, %g above, %g below)'
                     % (mm('ow'), mm('oh'), mm('od'), mm('ow') - 2 * mm('sg'), mm('oh') - mm('ot') - mm('ob'), mm('sl'),
                        mm('sg'), mm('ot'), mm('ob')))
        hh = mm('oh') - mm('ot') - mm('ob')
        L = hh / 2 + mm('sh') / 2 if o['spos'] == 0 else mm('sline')
        if not has_slides(o):
            lines.insert(1, 'No slides: %g mm play per side, the box runs on what is under it' % mm('sg'))
        else:
            lines.insert(1, '%s, %g mm, %s: top of the drawer slide %g mm up from the bottom edge of the box sides '
                         '(its centre line %g mm up), %g mm back from the box front; top of the cabinet slide %g mm up '
                         'from the opening bottom%s (follows %s_sline in the parameters)'
                         % (sp['name'], mm('sl'), 'centred on the sides' if o['spos'] == 0 else 'typed line', round(L, 2),
                            round(L - mm('sh') / 2, 2), mm('sback'), round(mm('ob') + L, 2),
                            ', %g mm back' % sp.get('cab_back', 2) if 'line' in sp else '', pre.rstrip('_')))
            if face:
                lines[1] = lines[1].replace('back from the box front', 'back from the front of the box sides (behind the face)')
    if face and not o.get('_face_given'):
        fm = lambda k: um.evaluateExpression(pre + k, 'mm') * 10
        lines.append(face_text(o, lambda k: um.evaluateExpression(o[k], 'mm') * 10 if k in o else fm(k)))
        lines.append('Face %g x %g mm: %g past the box sides, %g above, %g below'
                     % (round(fm('w') + 2 * fm('es'), 2), round(fm('h') + fm('etop') + fm('eb'), 2),
                        round(fm('es'), 2), round(fm('etop'), 2), round(fm('eb'), 2)))
    lines.insert(0, '%s: parameters %s* (Modify > Change Parameters)' % (o['name'], pre))
    lines.insert(1, bit_line(o))
    if o.get('engrave'):          # before the move to its place: that move takes every body, the names too
        try:
            lines.append(engrave(o, m, comp, face, nfb, nlr))
        except Exception:
            nm.log('part names failed:\n' + traceback.format_exc())
            lines.append('Part names failed (see nmj_log.txt)')
    if ticks_on(o):               # same: before the move to its place
        try:
            lines.append(slide_ticks(o, m, comp, face, nlr))
        except Exception:
            nm.log('slide line ticks failed:\n' + traceback.format_exc())
            lines.append('Slide line ticks failed (see nmj_log.txt)')
    if o.get('_z') or o.get('_x') or o.get('_y'):   # bank / cabinet: to its place, follows the parameters
        bodies = adsk.core.ObjectCollection.create()
        for b in comp.bRepBodies:
            bodies.add(b)
        mi = comp.features.moveFeatures.createInput2(bodies)
        mi.defineAsTranslateXYZ(VI(o.get('_x') or '0 mm'), VI(o.get('_y') or '0 mm'), VI(o.get('_z') or '0 mm'), True)
        comp.features.moveFeatures.add(mi).name = 'To its place in the %s' % (
            o.get('_place') or ('cabinet' if o.get('_x') else 'bank'))
    if o.get('flat'):
        try:
            import nm_flat
            nm_flat.make_flat([b.createForAssemblyContext(occ) for b in comp.bRepBodies], o['name'], dx=o.get('_flat_dx'))
            lines.append('Flat copy for CAM made')
        except Exception:
            nm.log('lay flat failed:\n' + traceback.format_exc())
            lines.append('Lay flat failed (see nmj_log.txt)')
    nm.log('drawer ' + ' | '.join(lines))
    return occ, lines


# ----------------------------------------------------------------------------------------------- dialog
TIPS = {
    'size': 'Box outside sizes: type the box. Cabinet opening + slides: type the opening, the box size follows '
            '(width = opening - 2 x slide gap, height = opening - gaps, depth = slide length). Box outside minus '
            'slides: type or pick the face (or the space), no cabinet needed: width = it - 2 x slide gap, height = it '
            '(a drawer face: minus the face below the box), depth = slide length.',
    'pick': 'Click a face: it fills Width and Height. Click a standing edge: Height. Click an edge lying flat: '
            'Width (the next flat one: Height). The number becomes a parameter, so Change Parameters can change it '
            'later. You can also type sums (17 - 1/4) or a parameter name in Width / Height.',
    'mw': 'Width of the drawer face, the false front or (plain box) the space. Box width = this - 2 x Gap per side (the slides). Sums and '
          'parameter names work, as in Fusion.',
    'mh': 'Box height (a drawer face: the face height, the box is "Face below the box" less). Pick the face or edge '
          'you want, or type a sum such as 6" - 1/4".',
    'ow': 'Width of the cabinet opening (inside, side to side).', 'oh': 'Height of the opening.',
    'od': 'Depth of the opening, front edge to the back. Picks the longest slide that fits.',
    'slide': 'Sets the gap per side, the slide height / setback and the lengths the slides come in (the longest that '
             'fits the opening depth is picked). All full extension. Lee Valley 100 lb, hold-out, touch-open and 75 lb '
             'need 1/2" per side (12.7-13.5 mm); the 200 lb (heavy drawers) 3/4" (19.05-19.45 mm). Accuride 3832E / '
             'KV 8450FM fit the Lee Valley 100 lb settings. Anything else: Other side-mount, type its gap.',
    'sg': 'Room for one slide: the box is this much narrower than the opening on each side.',
    'sl': 'Slide length = box depth.',
    'ot': 'Clearance between the top of the box sides and the top of the opening (not the slide: Slide position '
          'sets where the slide sits on the box sides).',
    'marks': 'Cuts a shallow groove (0.5 mm deep, 1 mm high) on the outside of both sides, on the centre line of '
             'the slide (where its screw holes are), so you can line the drawer slide up. It sits under the slide, so it does not show. '
             'Cut it with a V-bit / engraving pass (or set <name>_smw to the bit width).',
    'spos': 'Centred: the slide sits in the middle of the box sides (its centre line = half the box height; top of '
            'slide = half the box height + half the slide height), and the cabinet line follows. Typed: you give the line (Lee Valley sheet: 44 mm).',
    'sh': 'Height of the slide itself (Lee Valley 61080: 1 13/16" = 46.04 mm).',
    'sline': 'Top of the drawer slide, up from the bottom edge of the box sides (Lee Valley 61080: 44 mm).',
    'sback': 'Where the slide starts, back from the box front (Lee Valley 61080 soft-close: 5.2 mm).',
    'ob': 'Clearance under the box sides, to the bottom of the opening (1/4" default, the slide needs at least 1/4"). '
          'With a drawer face the face hides it.',
    'preset': 'Pick a saved setup to fill in every field below. Defaults = the add-in\'s own starting values.',
    'pname': 'Name for the current setup, e.g. Kitchen drawer or Screw sorter. The same name again updates it.',
    'psave': 'Save every field below under the name above.',
    'pdel': 'Delete the preset picked above (not the drawers made with it).',
    'name': 'Name of the new component; its parameters start with this name (e.g. drawer_w).',
    'layout': 'Which boards run the full length: the sides (front and back sit between them) or the front and back.',
    'w': 'Outside width, left to right.', 'd': 'Outside depth, front to back.', 'h': 'Outside height of the sides.',
    't': 'Thickness of the sides, front and back. Default 12 mm = 1/2" Baltic birch (measure your sheet).',
    'relief': 'Inside corners of the finger joints: dogbones or T-bones (see NM Joint).',
    'bitpick': 'The router bit that will cut this drawer: it sizes the dogbones / T-bones, the bottom groove and '
               'the divider dados (never narrower than the bit). Pick it from your NM Shop Library: its number and '
               'description stay with the drawer (parameter comment, result message, Edit) and Bit diameter fills with '
               'the library size; overwrite that with what you measure. "Measured / typed size": just a diameter, no '
               'tool named. Document bit: follows nmj_bit. Parameter <name>_bit.',
    'bit_custom': 'Bit diameter in any unit (6.30 mm, 1/4 in). Picking a bit fills in its library size; type what '
                  'your caliper reads over it. It must stay within 0.5 mm of the picked bit (a bigger difference '
                  'means another bit or a typo, so OK goes off).',
    'jg': 'Glue gap (joint clearance) PER SIDE: each finger / tab is this much smaller on each side and its notch '
          'this much bigger, so the total play is twice this (0.3 mm = 0.6 mm; 0.25 was still a little tight in the 20 Dec glue-up). Also used '
          'for the bottom groove and the divider dados. Parameter <name>_jg: Change Parameters changes it later.',
    'fr': 'Finger and tab width = this x the board thickness (2 = twice the board; 2.5 or 3 = wider fingers). '
          'A low side still gets at least 3 fingers, so they come out narrower there (the result says so).',
    'joints': 'Finger joints and tabs cut by the CNC, or none: plain panels that butt against each other, '
              'for joining with a Domino, dowels or screws (no CNC needed). Sizes stay the same.',
    'top': 'Closed box: a top board, finger-jointed like the bottom.',
    'bottom': 'Finger-jointed: tabs into all four sides. In a groove: a panel that slides into a groove in the sides.',
    'bt': 'Bottom thickness (same as the boards = linked to them).',
    'gd': 'How deep the groove goes into the sides: 1/3 to 1/2 of the board thickness, so the board stays strong.',
    'gh': 'From the bottom edge of the sides to the underside of the panel.',
    'divs': 'Tick to put dividers in. Unticked: no dividers, and the counts below are kept for next time.',
    'div_fb': 'Dividers running from the front to the back (left / right compartments), in dados in the front and '
              'back, evenly spaced. Move one later with its _vx1, _vx2 ... parameter.',
    'div_lr': 'Dividers running from left to right (front / back compartments), in dados in the sides. Move one '
              'later with its _vy1, _vy2 ... parameter. With both: half-lap joints where they cross, inside corners '
              'as set in Corners.',
    'vstock': 'Divider stock. 1/4" ply = 6 mm: the dados and notches are then cut as wide as the bit (nmj_bit), '
              'e.g. 6.35 mm for a 1/4" bit. Other: type the thickness below.',
    'vt': 'Divider thickness.', 'vd': 'Dado depth in the walls: 1/3 to 1/2 of the board thickness.',
    'vdrop': 'Dividers this much lower than the top of the sides.',
    'pull': 'A cut-out in the front to pull the drawer.',
    'pw': 'Width of the scoop at the top edge.', 'pd': 'How deep the scoop goes (at most half the width).',
    'hl': 'Length of the hand hole.', 'hh': 'Height of the hand hole.', 'pz': 'From the top edge to the hole centre.',
    'uw': 'Width of the notch (between its straight sides). 127 mm = 5 in.',
    'uh': 'How far the notch goes down from the top edge. 44.45 mm = 1 3/4 in; use less on low drawers.',
    'ur': 'Radius of the two bottom corners (12.7 mm = 1/2 in). Less than half the width, at most the depth.',
    'ue': 'Radius where the notch meets the top edge, so no sharp corner for the fingers (6.35 mm = 1/4 in). '
          '0 = sharp. A 1/4 in or smaller bit cuts it in one pass.',
    'ff': 'A separate front board screwed on from the inside, overhanging the box.',
    'front': 'Plain: the box front is a board like the others. False front: a separate board screwed on, overhanging '
             'the box. Face: the box front itself is the drawer face (same board, wider / taller than the box); the '
             'sides and bottom join it end-on. Depth is then overall, face included.',
    'ejoint': 'How the sides / bottom join the face. Blind: tabs into slots that do not go through (hidden from the '
              'front). Through: the tab ends show on the face. Butt: no joint, the face is glued / screwed on.',
    'efrac': 'Blind slot depth as a part of the face thickness (0.75 = 3/4 of it; 1 = through).',
    'et': 'Face thickness: the box front can be thicker than the rest of the box, e.g. a 3/4" (18 mm) face on a '
          '1/2" (12 mm) box. The same as Board thickness = linked to it. With an Inset face the slides start one '
          'face thickness back.',
    'esame': 'The face is as high as the box sides (only wider).',
    'es': 'How far the face reaches past the box sides, left and right (the slide gap covers the slides).',
    'etop': 'How far the face reaches above the box sides (2" by default: covers the gap above in a cabinet).',
    'eb': 'How far the face reaches below the bottom of the box sides.',
    'epos': 'Inset: the face sits inside the opening with a gap all round (the slides go one face thickness back). '
            'Partial overlay: the face laps the opening edges (face frames). Full overlay: the face covers the '
            'cabinet edge, a little short of the outside so cabinets side by side keep a gap. '
            'No slides + Inset: the box rides on the shelf, so the face is flush with the box sides and bottom; '
            'Gap per side is the side reveal (set to the inset gap for you).',
    'em': 'Inset face: gap between the face and the opening, all round (1/8").',
    'eov': 'Partial overlay: how far the face laps over the opening edges (3/8" is common).',
    'ect': 'Full overlay: the cabinet board thickness at the opening edge (the face covers it).',
    'efo': 'Full overlay: the face stops this much short of the cabinet outside (1/16"; two cabinets side by side '
           'then have 1/8" between their faces).',
    'ft': 'False front thickness.', 'fs': 'Overhang left and right.', 'ftop': 'Overhang at the top.',
    'fb': 'Overhang at the bottom.', 'holes': 'Clearance holes in the box front for the screws.',
    'hd': 'Screw clearance hole diameter.',
    'obl': 'Ticked: the box gets its own length (the sides), e.g. 17 in on 400 mm slides. Unticked: the box is as '
           'long as the slides. The box must be at least as long as the slides.',
    'bl': 'Length of the box sides (without the face). Change it later in Change Parameters.',
    'nd': 'Rows of drawers stacked in this one opening (no rails between them). More than 1 = a bank: each row gets '
          'its share of the opening height; the gaps above / below apply to every drawer.',
    'cols': 'Drawers side by side in each row, top row first, e.g. "2, 1" = 2 on top, 1 full-width drawer below. '
            'Leave 1 for one drawer per row. Each drawer gets its own parameters (e.g. Bank_d1_2_ = row 1, drawer 2).',
    'pt': 'Partition between two drawers side by side (their slides mount on it). It is not built; its thickness comes '
          'off the row width, and the faces meet on its middle with the reveal between them (inset faces: the inset '
          'gap to it).',
    'heights': 'All the same, or graduated (kitchen style): each drawer is Taller by more than the one above it.',
    'step': 'How much higher each drawer is than the one above it.',
    'rev': 'Bank of drawers: the gap between the drawer faces (or false fronts), 1/8" = 3.175 mm by default. With '
           'false fronts, Sides / Top / Bottom are how far they reach past the opening edges; with face = box front, '
           'Face position sets that.',
    'flat': 'Also make a flat copy of every board in its own component, for CAM: inside face up, or the face with '
            'its engraved name up. It follows size changes.',
    'engrave': 'Puts each board\'s name (e.g. KITCHEN DRAWER 2 L SIDE) on its inside face in single-stroke capitals, '
               'clear of the joints, grooves, dados and cut-outs; shortened (KD2 L) where it does not fit. Nothing is '
               'cut from the board: the letters are lines (a body "<board> name") for one V-bit pass in CAM: Trace '
               'or Engrave, e.g. the 60 deg V-bit 0.75 mm deep (a line about 0.87 mm wide). They follow size changes and '
               'come along on the flat copies. Lay Flat puts the face with the name up.',
    'eh': 'Height of the capitals (1/4 in = 6.35 mm).',
    'eout': 'Names on the OUTSIDE faces instead (sides, back, bottom underside; the box front only behind a false '
            'front, never on a face you see). Lay Flat then puts those boards outside face up, so the slide line '
            'grooves face up. They are 1 mm wide, narrower than the end mills, so a line along each ("<board> slide '
            'line") is cut with the names\' V-bit pass (NM Name Trace): a centre mark, about 0.87 mm wide at 0.75 mm '
            'deep. Only for a drawer with nothing to cut on the '
            'inside: finger joints, '
            'bottom Between the 4 walls, no dividers. Names stay clear of the slide line groove, the joints and '
            'pull cut-outs / screw holes.',
    'ticks': 'The slide line groove is on the outside, but Lay Flat puts the sides inside face up, so the groove '
             'faces down and is not cut. This adds two short ticks (10 mm line + small bar) on the slide line on the '
             'inside of each side, 1/2 in from each end (further in where that is in the finger joint): square them '
             'over to the outside before glue-up. Cut with the name V-bit pass (NM Name Trace / Sheet Setup). Not '
             'needed with Names + slide marks outside.',
    'multi': 'Several drawers at once, in a grid: columns side by side, rows below each other. Every drawer has its '
             'own Width and Height (nothing has to add up). Untick a drawer to leave that space empty. In "Cabinet '
             'opening + slides" use Rows / Across instead.',
    'grows': 'Rows of drawers, below each other (top row first in the table).',
    'gcols': 'Drawers side by side in each row.',
    'cgap': 'Space between two drawers side by side and between the rows (0 = touching).',
    'gtab': 'Each drawer: tick = make it (untick = leave the space empty), W = width, H = height. Type sums, inches '
            '(17", 17 1/4", 17" - 6 mm) or parameter names; Pick from model fills the drawer you edited last. '
            'Minus slides: W / H are the face or space; Box sizes: they are the box. Name: each drawer its own '
            '(Top Left, Bottom, ... from its place until you type one).',
}


def _tip(inp):
    inp.tooltip = TIPS.get(inp.id, '')
    return inp


def _dropdown(ch, iid, label, names, sel):
    dd = _tip(ch.addDropDownCommandInput(iid, label, adsk.core.DropDownStyles.TextListDropDownStyle))
    for i, n in enumerate(names):
        dd.listItems.add(n, i == sel)
    return dd


def vstock_index(expr):
    um = nm.design().unitsManager
    try:
        v = um.evaluateExpression(expr, 'mm')
        return next(i for i, (_, e) in enumerate(VSTOCK) if e and abs(um.evaluateExpression(e, 'mm') - v) < 1e-6)
    except Exception:
        return len(VSTOCK) - 1


def preset_names():
    return [PICK, BUILTIN] + sorted(load_presets(), key=str.lower)


def fill_presets(dd, sel=PICK):
    global applying
    was, applying = applying, True          # refilling the list is not a pick
    try:
        dd.listItems.clear()
        for n in preset_names():
            dd.listItems.add(n, n == sel)
    finally:
        applying = was


_tools = []          # NM Shop Library flat end mills [(diameter cm, number, description)], read when the dialog opens


def bit_choice(it):
    """(bit expression, bitname, library size) from the Router bit list and the Diameter field (measured or typed)."""
    dd = it('bitpick')
    i = dd.selectedItem.index if dd.selectedItem else 0
    if i == 0:
        return 'nmj_bit', '', ''
    e = it('bit_custom').expression
    if i <= len(_tools):
        d, n, desc = _tools[i - 1]
        return e, 'T%d: %s' % (n, desc), '%g mm' % round(d * 10, 4)
    return e, '', ''


def set_bit(it, o):
    """Select the drawer's bit in the list by its tool number (else Measured / typed) and show its diameter."""
    dd, e = it('bitpick'), (o.get('bit') or 'nmj_bit').strip()
    i = 0
    if e != 'nmj_bit':
        m = re.match(r'T(\d+):', o.get('bitname') or '')
        i = next((k + 1 for k, (d, n, _) in enumerate(_tools) if m and n == int(m.group(1))), dd.listItems.count - 1)
        it('bit_custom').expression = e         # the diameter as kept (measured or typed)
    dd.listItems.item(i).isSelected = True


def add_bit(c, o):
    global _tools
    try:
        _tools = nm.library_tools()
    except Exception:
        _tools = []
    dd = _tip(c.addDropDownCommandInput('bitpick', 'Router bit', adsk.core.DropDownStyles.TextListDropDownStyle))
    gb = nm.design().userParameters.itemByName('nmj_bit')
    dd.listItems.add('Document bit nmj_bit (%s)' % (gb.expression if gb else '6.35 mm'), True)
    for d, n, desc in _tools:
        short = desc if len(desc) <= 60 else desc[:58].rstrip() + '...'
        dd.listItems.add('T%d: %s (%.2f mm)' % (n, short, d * 10), False)
    dd.listItems.add('Measured / typed size (no tool from the list)', False)
    _tip(c.addValueInput('bit_custom', 'Bit diameter', 'mm', VI('1/4 in')))
    set_bit(c.itemById, o)


def add_inputs(inputs, o):
    val = lambda ch, k, label: _tip(ch.addValueInput(k, label, 'mm', VI(o[k])))
    memo.clear()
    _tip(inputs.addStringValueInput('name', 'Name', o.get('single_name') or o['name']))   # first: Top Left, ...
    _dropdown(inputs, 'units', 'Units', UNITS, int(o.get('units', 0))).tooltip = UNITS_TIP
    _dropdown(inputs, 'front', 'Box type', FRONTS, 1 if o['ff'] else int(o.get('front', 0)))   # first: the rest follows
    val(inputs, 'jg', 'Glue gap / side')    # with the bit: what the joints are cut for, kept in sight at the top
    add_bit(inputs, o)
    add_err(inputs)
    g = inputs.addGroupCommandInput('g_preset', 'Presets')
    g.isExpanded = bool(load_presets())
    c = g.children
    fill_presets(_tip(c.addDropDownCommandInput('preset', 'Preset', adsk.core.DropDownStyles.TextListDropDownStyle)))
    _tip(c.addStringValueInput('pname', 'Save as', ''))
    _tip(c.addBoolValueInput('psave', 'Save', False, '', False))
    _tip(c.addBoolValueInput('pdel', 'Delete picked', False, '', False))
    g = inputs.addGroupCommandInput('g_open', 'Size')
    c = g.children
    _dropdown(c, 'size', 'Size from', SIZES, o['size'])
    _tip(c.addBoolValueInput('multi', 'Multiple', True, '', bool(o.get('multi'))))
    _tip(c.addIntegerSpinnerCommandInput('grows', 'Rows', 1, GRID_MAX[0], 1, int(o.get('grows', 1))))
    _tip(c.addIntegerSpinnerCommandInput('gcols', 'Side by side', 1, GRID_MAX[1], 1, int(o.get('gcols', 2))))
    val(c, 'cgap', 'Gap between')
    grid_table(c)
    sel = _tip(c.addSelectionInput('pick', 'Pick from model', 'Click an edge, a sketch line or a face'))
    for f in ('LinearEdges', 'SketchLines', 'PlanarFaces'):
        sel.addSelectionFilter(f)
    sel.setSelectionLimits(0, 1)
    val(c, 'mw', 'Width')
    val(c, 'mh', 'Height')
    for k, label in (('ow', 'Opening width'), ('oh', 'Opening height'), ('od', 'Opening depth')):
        val(c, k, label)
    _tip(c.addIntegerSpinnerCommandInput('nd', 'Rows', 1, 12, 1, int(o['nd'])))
    _tip(c.addStringValueInput('cols', 'Across, top row first', str(o.get('cols') or '1')))
    val(c, 'pt', 'Partition')
    _dropdown(c, 'heights', 'Heights', HEIGHTS, o['heights'])
    val(c, 'step', 'Taller by')
    _dropdown(c, 'slide', 'Slides', [x['name'] for x in SLIDES], o['slide'])
    for k, label in (('sg', 'Gap per side'), ('sl', 'Slide length'), ('ot', 'Box gap above'), ('ob', 'Box gap below')):
        val(c, k, label)
    _dropdown(c, 'spos', 'Slide position', SPOS, o['spos'])
    for k, label in (('sh', 'Slide height'), ('sline', 'Slide line up'), ('sback', 'Slide setback')):
        val(c, k, label)
    _tip(c.addBoolValueInput('marks', 'Mark slide lines', True, '', o['marks']))
    _tip(c.addBoolValueInput('ticks', 'Slide line ticks inside', True, '', bool(o.get('ticks'))))
    _tip(c.addBoolValueInput('obl', 'Own box length', True, '', bool(o.get('obl'))))
    val(c, 'bl', 'Box length')
    g = inputs.addGroupCommandInput('g_box', 'Box')
    c = g.children
    _dropdown(c, 'layout', 'Layout', LAYOUTS, o['layout'])
    for k, label in (('w', 'Width'), ('d', 'Depth'), ('h', 'Height'), ('t', 'Boards')):
        val(c, k, label)
    _dropdown(c, 'joints', 'Joints', JOINTS, o['joints'])
    _dropdown(c, 'relief', 'Corners', nm.RELIEF_NAMES, o['relief'])
    _tip(c.addFloatSpinnerCommandInput('fr', 'Finger x board', '', 1, 6, 0.5, float(o.get('fr', 2.0))))
    _tip(c.addBoolValueInput('top', 'Top', True, '', o['top']))
    g = inputs.addGroupCommandInput('g_bottom', 'Bottom')
    c = g.children
    _dropdown(c, 'bottom', 'Bottom', BOTTOMS, o['bottom'])
    val(c, 'bt', 'Thick')
    val(c, 'gd', 'Groove')
    val(c, 'gh', 'Up')
    g = inputs.addGroupCommandInput('g_div', 'Dividers')
    g.isExpanded = any(div_counts(o))
    c = g.children
    _tip(c.addBoolValueInput('divs', 'Dividers', True, '', bool(o['divs'])))
    _tip(c.addIntegerSpinnerCommandInput('div_fb', 'Front-to-back', 0, 20, 1, int(o['div_fb'])))
    _tip(c.addIntegerSpinnerCommandInput('div_lr', 'Left-to-right', 0, 20, 1, int(o['div_lr'])))
    _dropdown(c, 'vstock', 'Stock', [n for n, _ in VSTOCK], vstock_index(o['vt']))
    val(c, 'vt', 'Thick')
    val(c, 'vd', 'Dado')
    val(c, 'vdrop', 'Lower')
    g = inputs.addGroupCommandInput('g_pull', 'Pull')
    g.isExpanded = bool(o['pull'])
    c = g.children
    _dropdown(c, 'pull', 'Pull', PULLS, o['pull'])
    val(c, 'pw', 'Width')
    val(c, 'pd', 'Depth')
    val(c, 'hl', 'Length')
    val(c, 'hh', 'Height')
    val(c, 'pz', 'From top')
    val(c, 'uw', 'Width')
    val(c, 'uh', 'Depth')
    val(c, 'ur', 'Corner r')
    val(c, 'ue', 'Top edge r')
    g = inputs.addGroupCommandInput('g_ff', 'Face / false front')
    g.isExpanded = bool(o['ff'] or int(o.get('front', 0)))
    c = g.children
    val(c, 'et', 'Face thick')
    _dropdown(c, 'ejoint', 'Into the face', EJOINTS, int(o['ejoint']))
    _tip(c.addFloatSpinnerCommandInput('efrac', 'Slot depth x face', '', 0.25, 1, 0.05, float(o['efrac'])))
    _tip(c.addBoolValueInput('esame', 'Same height as sides', True, '', bool(o['esame'])))
    val(c, 'es', 'Past sides')
    val(c, 'etop', 'Above')
    val(c, 'eb', 'Below')
    _dropdown(c, 'epos', 'Position', EPOS, int(o['epos']))
    val(c, 'em', 'Inset gap')
    val(c, 'eov', 'Overlap')
    val(c, 'ect', 'Cabinet board')
    val(c, 'efo', 'Short of edge')
    val(c, 'ft', 'Thick')
    val(c, 'fs', 'Sides')
    val(c, 'ftop', 'Top')
    val(c, 'fb', 'Bottom')
    val(c, 'rev', 'Reveal')
    _dropdown(c, 'holes', 'Screws', SCREWS, o['holes'])
    val(c, 'hd', 'Hole dia')
    _tip(inputs.addBoolValueInput('engrave', 'Engrave part names', True, '', bool(o.get('engrave'))))
    val(inputs, 'eh', 'Letter height')
    _tip(inputs.addBoolValueInput('eout', 'Names + slide marks outside', True, '', bool(o.get('eout'))))
    _tip(inputs.addBoolValueInput('flat', 'Lay flat', True, '', o['flat']))
    inputs.addTextBoxCommandInput('msg', '', '', 3, True)
    global grid_touched, last_cell, last_pick
    grid_touched = bool(o.get('grid'))
    last_cell, last_pick = (1, 1), ''       # a new dialog: nothing of the last one (Pick fills drawer 1.1 first)
    typing[0] = False
    pending.pop('msg', None)
    seen_errs.clear()
    dlg[0] = inputs
    grid_rebuild(inputs, grid_cells(dict(DEFAULTS, **o)))
    show(inputs)
    to_units(inputs, VALUE_KEYS + grid_value_ids(), memo)
    fit(inputs)


def picked_size(ent):
    """(width, height) in mm from a picked planar face, (length, None) from an edge or sketch line, else None."""
    face = adsk.fusion.BRepFace.cast(ent)
    if face:
        lin = []
        for e in face.edges:
            ln = adsk.core.Line3D.cast(e.geometry)
            if ln:
                d = ln.startPoint.vectorTo(ln.endPoint)
                if d.length > 1e-9:
                    d.normalize()
                    lin.append((e.length * 10, d))
        if lin:
            w, dw = max(lin, key=lambda x: x[0])
            hs = [L for L, d in lin if abs(d.dotProduct(dw)) < 0.1]
            if hs:
                h = max(hs)
                return (w, h) if w >= h else (h, w)
        bb = face.boundingBox                      # not a plain rectangle: its box
        ext = sorted((bb.maxPoint.x - bb.minPoint.x, bb.maxPoint.y - bb.minPoint.y, bb.maxPoint.z - bb.minPoint.z),
                     reverse=True)
        return ext[0] * 10, ext[1] * 10
    for cls in (adsk.fusion.BRepEdge, adsk.fusion.SketchLine):
        x = cls.cast(ent)
        if x:
            return x.length * 10, None
    return None


def upright(ent):
    """True when a picked edge / sketch line stands (mostly) along Z (Fusion's up), False when it lies flat,
    None when it can not tell."""
    try:
        sl = adsk.fusion.SketchLine.cast(ent)
        g = sl.worldGeometry if sl else adsk.core.Line3D.cast(adsk.fusion.BRepEdge.cast(ent).geometry)
        d = g.startPoint.vectorTo(g.endPoint)
        d.normalize()
        return abs(d.z) > 0.9 if abs(d.z) > 0.9 or abs(d.z) < 0.1 else None
    except Exception:
        return None


# ---- Multiple: the grid table in the dialog ----
gen = 0             # table rebuild count: every input id must be new (a cleared table may still hold the old ids)
cell_ids = {}       # (row, column) -> (tick id, width id, height id) of the table now in the dialog
cell_obj = {}       # id -> the input object (in case itemById does not look inside a table)
last_cell = (1, 1)  # the drawer edited last: Pick from model fills it
grid_touched = False    # a cell was typed in (or loaded): leave it; untouched cells follow the single Width / Height
gtab_obj = [None]


def _gi(inputs, iid):
    """itemById, also for the inputs inside the grid table."""
    x = inputs.itemById(iid)
    return x if x is not None else cell_obj.get(iid)


def grid_value_ids():
    return tuple(i for r in sorted(cell_ids) for i in cell_ids[r][1:3])


def grid_table(ch):
    try:
        t = ch.addTableCommandInput('gtab', 'Drawers', 1 + GRID_MAX[1], '1:2:2:2:2')
        try:
            t.tablePresentationStyle = adsk.core.TablePresentationStyles.itemBorderTablePresentationStyle
        except Exception:
            pass
        _tip(t)
        gtab_obj[0] = t
    except Exception:
        gtab_obj[0] = None
        nm.log('drawer grid table:\n' + traceback.format_exc())


def _table(inputs):
    t = inputs.itemById('gtab')
    return t if t is not None else gtab_obj[0]


def grid_rebuild(inputs, cells):
    """(Re)fill the table: a header row, then per drawer row a tick row, a Name row, a W row and an H row."""
    global gen
    t = _table(inputs)
    if t is None:
        cell_ids.clear()                    # no table: the ids of an earlier dialog must not be read
        cell_obj.clear()
        return
    try:
        t.clear()
    except Exception:
        try:
            while t.rowCount:
                t.deleteRow(0)
        except Exception:
            pass
    gen += 1
    cell_ids.clear()
    cell_obj.clear()
    ci = t.commandInputs
    ins = inch(inputs)
    nr, nc = len(cells), len(cells[0])

    def label(row, col, txt):
        x = ci.addTextBoxCommandInput('g%d_t%d_%d' % (gen, row, col), '', txt, 1, True)
        t.addCommandInput(x, row, col)
        return x
    for c in range(1, nc + 1):
        label(0, c, '<b>%d</b>' % c if nc > 1 else '')
    cell_obj['hdr'] = label(0, 0, '')    # 'Face', 'False front', 'Space' or 'Box': what W / H are (show sets it)
    row = 1
    for r, line in enumerate(cells, 1):
        label(row, 0, '<b>Row %d</b>' % r if nr > 1 else '<b>Make</b>')
        label(row + 1, 0, 'Name')
        label(row + 2, 0, 'W')
        label(row + 3, 0, 'H')
        for c, (on, W, H, _n) in enumerate(line, 1):
            ids = tuple('g%d_%s%d_%d' % (gen, k, r, c) for k in ('on', 'w', 'h', 'n'))
            b = ci.addBoolValueInput(ids[0], '', True, '', bool(on))
            b.tooltip = 'Drawer %d.%d: ticked = make it, unticked = leave this space empty.' % (r, c)
            t.addCommandInput(b, row, c)
            cell_obj[ids[0]] = b
            n = ci.addStringValueInput(ids[3], '', cell_name(cells, r, c))
            n.tooltip = 'Drawer %d.%d: its name (component, parts, engraving). Left as it comes: from its place.' % (r, c)
            n.isEnabled = bool(on)
            t.addCommandInput(n, row + 1, c)
            cell_obj[ids[3]] = n
            for k, e, j in (('width', W, 1), ('height', H, 2)):
                v = ci.addValueInput(ids[j], '', 'in' if ins else 'mm', VI(e))
                v.tooltip = 'Drawer %d.%d %s (sums, 17", 17" - 6 mm or a parameter name work).' % (r, c, k)
                if not on:
                    v.isEnabled = False
                t.addCommandInput(v, row + 1 + j, c)
                cell_obj[ids[j]] = v
            cell_ids[(r, c)] = ids
        row += 4
    try:
        t.maximumVisibleRows = min(row, 13)
    except Exception:
        pass


def grid_read(inputs):
    """The table as grid cells [ticked, width, height], rows top first."""
    if not cell_ids:
        return []
    nr = max(r for r, c in cell_ids)
    nc = max(c for r, c in cell_ids)
    out = []
    for r in range(1, nr + 1):
        line = []
        for c in range(1, nc + 1):
            if (r, c) not in cell_ids:          # a half-built table (a cell refused its value): grid_cells fills it
                line.append([])
                continue
            on, w, h, n = cell_ids[(r, c)]
            name = _gi(inputs, n).value.strip()
            if name == auto_name(r, c, nr, nc):
                name = ''                           # from its place: follows when rows / columns change
            line.append([bool(_gi(inputs, on).value), dexpr(inputs, w), dexpr(inputs, h), name])
        out.append(line)
    return out


def grid_cell_event(inputs, iid):
    """A grid cell changed: remember it for Pick, grey out W / H of an unticked drawer. True if it was one."""
    global last_cell, grid_touched
    m = GID.match(iid)
    if not m or int(iid[1:iid.index('_')]) != gen:
        return bool(m)
    r, c = int(m.group(2)), int(m.group(3))
    last_cell = (r, c)
    grid_touched = True
    if m.group(1) == 'on':
        on = bool(_gi(inputs, iid).value)
        for j in (1, 2, 3):
            x = _gi(inputs, cell_ids[(r, c)][j])
            if x.isEnabled != on:
                x.isEnabled = on
    return True


def grid_resize(inputs):
    """Rows / Side by side changed, or Multiple / the size mode: rebuild the table, keeping what was typed."""
    o = read(inputs)
    if not grid_touched:
        o['grid'] = []                      # nothing typed yet: every drawer starts at the single Width / Height
    grid_rebuild(inputs, grid_cells(o))
    to_units(inputs, grid_value_ids(), {})


PICKS = ('pick',)
last_pick = ''      # the field the last edge pick filled (an edge lying flat goes to the other one next)


def on_pick(inputs, pk):
    """Puts a picked size into Width / Height: a face fills both; a standing edge (along Z) is the height; an edge
    lying flat is the width, the next flat one the height (a face drawn lying down). Numbers only: the build makes
    them parameters. The pick stays highlighted, so you see what was measured."""
    global note, last_pick, grid_touched
    it = lambda k: _gi(inputs, k)
    sel = it(pk)
    if sel.selectionCount < 1:
        return
    r = picked_size(sel.selection(0).entity)
    ins = inch(inputs)
    kw, kh, who = 'mw', 'mh', ''
    if it('multi').value and it('size').selectedItem.index != 1 and last_cell in cell_ids:
        kw, kh = cell_ids[last_cell][1:3]
        who = 'drawer %d.%d ' % last_cell
        grid_touched = True
    if r is None:
        note = 'Pick a flat face, a straight edge or a sketch line.'
    elif r[1] is not None:
        it(kw).expression, it(kh).expression = fmt(round(r[0], 2), ins), fmt(round(r[1], 2), ins)
        note = 'Picked face for %s%g x %g mm.' % (who, round(r[0], 2), round(r[1], 2))
    else:
        up = upright(sel.selection(0).entity)
        k = kh if up or (up is not True and last_pick == kw) else kw
        last_pick = '' if k == kh else kw
        it(k).expression = fmt(round(r[0], 2), ins)
        note = 'Picked %g mm for %s%s.%s' % (round(r[0], 2), who, 'Width' if k == kw else 'Height',
                                           ' Pick again for the Height.' if k == kw else '')


def fit_minus(inputs):
    """Box outside minus slides: box width / height / depth from the face size, the slide gap and length."""
    global note
    it = inputs.itemById
    try:
        v = {k: emm(inputs, k) for k in MINUS_KEYS + ('sg', 'sl')}
    except Exception:
        return
    face = it('front').selectedItem.index == 2
    tt = emm(inputs, 'et') if face else 0
    less = emm(inputs, 'eb') if face else 0
    w, h = v['mw'] - 2 * v['sg'], v['mh'] - less
    L = emm(inputs, 'bl') if it('obl').value else v['sl']
    for k, x in (('w', w), ('h', h), ('d', L + tt)):
        if abs(it(k).value * 10 - x) > 1e-6:
            it(k).expression = fmt(x, inch(inputs))
    if not note:
        note = '%s %g x %g -> box: %g - 2 x %g = %g mm wide (%.4g in), %s mm high.' % (
            SIZE_WORD[it('front').selectedItem.index].capitalize(), round(v['mw'], 2), round(v['mh'], 2),
            round(v['mw'], 2), round(v['sg'], 2), round(w, 2), w / 25.4,
            ('%g - %g = %g' % (round(v['mh'], 2), round(less, 2), round(h, 2))) if less else '%g' % round(h, 2))


def fit(inputs, pick_length=False):
    """Opening mode: box width / height / depth from the opening (and the longest slide that fits)."""
    global note
    it = inputs.itemById
    if it('multi').value and it('size').selectedItem.index != 1:
        try:
            o = read(inputs)
            rows, rh, W, H = grid_mm(o)
            cells = grid_cells(o)
            g = 'Grid %g x %g mm overall (%.4g x %.4g in). %s' % (round(W, 2), round(H, 2), W / 25.4, H / 25.4, '; '.join(
                ', '.join('%s %g x %g' % (cell_name(cells, r, c), round(x[1], 1), round(x[2], 1)) if x[0]
                          else '%s empty' % cell_name(cells, r, c) for c, x in enumerate(row, 1))
                for r, row in enumerate(rows, 1)))
            g += ' (boxes, W x H)'
            note = '%s %s' % (note, g) if note else g
        except Exception:
            pass
    if it('size').selectedItem.index == MINUS:
        fit_minus(inputs)
        return
    if it('size').selectedItem.index != 1:
        return
    sp = SLIDES[it('slide').selectedItem.index]
    um = nm.design().unitsManager
    try:
        mm = {k: um.evaluateExpression(dexpr(inputs, k), 'mm') * 10 for k in OPENING_KEYS}
    except Exception:
        return
    if pick_length and sp.get('none') and abs(mm['sl'] - mm['od']) > 1e-6:
        it('sl').expression = it('od').expression          # no slides: as deep as the opening
        mm['sl'] = mm['od']
    if pick_length and 'lengths' in sp:
        fits = [L for L in sp['lengths'] if L <= mm['od'] + SNAP]
        if fits and abs(fits[-1] - mm['sl']) > SNAP:
            it('sl').expression = fmt(fits[-1], inch(inputs))
            mm['sl'] = fits[-1]
    hh = mm['oh'] - mm['ot'] - mm['ob']
    ww = mm['ow'] - 2 * mm['sg']
    o = {'nd': it('nd').value, 'oh': dexpr(inputs, 'oh'), 'ow': dexpr(inputs, 'ow'), 'pt': dexpr(inputs, 'pt'),
         'heights': it('heights').selectedItem.index, 'step': dexpr(inputs, 'step'), 'cols': it('cols').value}
    cols = bank_cols(o)
    if it('nd').value > 1 or max(cols) > 1:
        try:
            hs = [x - mm['ot'] - mm['ob'] for x in bank_slots(o)]
            hh = hs[0]
            ws = [col_width(o, c) - 2 * mm['sg'] for c in cols]
            ww = ws[0]
            note = 'Drawer boxes, top to bottom: %s (Width / Height show the top row).' % ', '.join(
                ('%g high' % round(h, 1)) if c == 1 else '%d x %g wide, %g high' % (c, round(w, 1), round(h, 1))
                for h, w, c in zip(hs, ws, cols))
        except Exception:
            pass
    face = it('front').selectedItem.index == 2          # overall depth: face + sides (the sides = the slide)
    tt = um.evaluateExpression(dexpr(inputs, 'et'), 'mm') * 10 if face else 0
    L = um.evaluateExpression(dexpr(inputs, 'bl'), 'mm') * 10 if it('obl').value else mm['sl']
    for k, v in (('w', ww), ('h', hh), ('d', L + tt)):
        if abs(it(k).value * 10 - v) > 1e-6:
            it(k).expression = fmt(v, inch(inputs))


def apply(inputs, o):
    """Put a full set of dialog values into the inputs (dropdowns first, then the sizes)."""
    it = inputs.itemById
    for k in DROPDOWNS:
        it(k).listItems.item(int(o[k])).isSelected = True
    it('vstock').listItems.item(vstock_index(o['vt'])).isSelected = True
    set_bit(it, o)
    it('name').value = o['name']
    for k in VALUE_KEYS:
        it(k).expression = o[k]
    it('div_fb').value, it('div_lr').value = int(o['div_fb']), int(o['div_lr'])
    for k in ('top', 'flat', 'marks', 'ticks', 'esame', 'divs', 'obl'):
        it(k).value = bool(o.get(k))
    if o['ff']:                                   # a preset from before 0.9.0
        it('front').listItems.item(1).isSelected = True
    it('efrac').value = float(o['efrac'])
    it('nd').value = int(o['nd'])
    it('cols').value = str(o.get('cols') or '1')
    global grid_touched
    it('multi').value = bool(o.get('multi'))
    it('grows').value, it('gcols').value = int(o.get('grows', 1)), int(o.get('gcols', 2))
    grid_touched = bool(o.get('grid'))
    grid_rebuild(inputs, grid_cells(o))
    it('g_div').isExpanded = any(div_counts(o))
    it('g_pull').isExpanded = bool(o['pull'])
    it('g_ff').isExpanded = bool(o['ff'] or int(o['front']))
    it('g_open').isExpanded = bool(o['size'])
    memo.clear()
    to_units(inputs, VALUE_KEYS + grid_value_ids(), memo)            # a preset saved in the other units
    fit(inputs)


def preset_event(inputs, iid):
    """The preset dropdown and buttons. Returns True when it handled the event."""
    global note, applying
    it = inputs.itemById
    dd = it('preset')
    picked = dd.selectedItem.name if dd.selectedItem else PICK
    if iid == 'preset':
        if picked == PICK:
            return True
        o = dict(DEFAULTS) if picked == BUILTIN else load_presets().get(picked)
        if o:
            applying = True
            try:
                apply(inputs, o)
            finally:
                applying = False
            if picked != BUILTIN:
                it('pname').value = picked
            note = 'Filled in from "%s".' % picked
        return True
    if iid == 'psave':
        name = it('pname').value.strip()
        if not name or name in (PICK, BUILTIN):
            note = 'Type a name under Save as first.'
            return True
        p = load_presets()
        new = name not in p
        p[name] = read(inputs)
        save_presets(p)
        fill_presets(dd, name)
        note = ('Saved preset "%s".' if new else 'Updated preset "%s".') % name
        return True
    if iid == 'pdel':
        p = load_presets()
        if picked not in p:
            note = 'Pick one of your own presets first (the built-in one can\'t be deleted).'
            return True
        del p[picked]
        save_presets(p)
        fill_presets(dd)
        note = 'Deleted preset "%s".' % picked
        return True
    return False


def _vis(inp, on):
    """Show / hide only when it changes: every change redraws the dialog and moves the typing cursor to the front."""
    on = bool(on)
    if inp.isVisible != on:
        inp.isVisible = on


def _text(inp, html):
    """Set a text box only when the text changes (same reason as _vis)."""
    if inp.formattedText != html:
        inp.formattedText = html


def show(inputs):
    it = inputs.itemById
    mode = it('size').selectedItem.index
    opening, minus = mode == 1, mode == MINUS
    slid = opening or minus
    for k in ('ow', 'oh', 'od', 'ot', 'ob', 'nd', 'cols'):
        _vis(it(k), opening)
    for k in ('slide', 'sg', 'sl', 'obl'):
        _vis(it(k), slid)
    _vis(it('bl'), slid and it('obl').value)
    _vis(it('multi'), not opening)
    grid = it('multi').value and not opening
    _vis(it('name'), not grid)              # Multiple: each drawer has its own name in the table
    for k in ('grows', 'gcols', 'cgap'):
        _vis(it(k), grid)
    if _table(inputs) is not None:
        _vis(_table(inputs), grid)
    for k in ('mw', 'mh'):
        _vis(it(k), minus and not grid)     # Multiple: each drawer's own W / H in the table
    for k in PICKS:
        _vis(it(k), minus or grid)
    real = slid and not SLIDES[it('slide').selectedItem.index].get('none')
    for k in ('marks', 'spos', 'sh', 'sback'):
        _vis(it(k), real)
    across = max(bank_cols({'nd': it('nd').value, 'cols': it('cols').value})) > 1
    rows = opening and it('nd').value > 1
    _vis(it('heights'), rows)
    _vis(it('step'), rows and it('heights').selectedItem.index == 1)
    _vis(it('pt'), opening and across)
    bank = rows or (opening and across)
    _vis(it('sline'), real and it('spos').selectedItem.index == 1)
    for k in ('w', 'h'):
        _vis(it(k), not minus and not grid)  # minus slides: Width / Height above are the size; Multiple: the table
    for k in ('w', 'd', 'h'):
        if it(k).isEnabled == slid:            # follow the opening / the face size (change only: keeps the cursor)
            it(k).isEnabled = not slid
    groove = it('bottom').selectedItem.index == 1
    for k in ('gd', 'gh'):
        _vis(it(k), groove)
    for k in ('div_fb', 'div_lr'):
        _vis(it(k), it('divs').value)
    div = it('divs').value and (it('div_fb').value > 0 or it('div_lr').value > 0)
    for k in ('vstock', 'vt', 'vd', 'vdrop'):
        _vis(it(k), div)
    _vis(it('relief'), it('joints').selectedItem.index == 0 or div)  # dividers half-lap with it too
    _vis(it('fr'), it('joints').selectedItem.index == 0)
    bp = it('bitpick')
    _vis(it('bit_custom'), bool(bp.selectedItem) and bp.selectedItem.index > 0)
    pull = it('pull').selectedItem.index
    for k in ('pw', 'pd'):
        _vis(it(k), pull == 1)
    for k in ('hl', 'hh', 'pz'):
        _vis(it(k), pull == 2)
    for k in ('uw', 'uh', 'ur', 'ue'):
        _vis(it(k), pull == 3)
    front = it('front').selectedItem.index
    ff, face = front == 1, front == 2
    _vis(it('g_ff'), front > 0)             # plain box: nothing to set for the front
    word = SIZE_WORD[front]
    hdr = cell_obj.get('hdr')
    if hdr is not None:
        _text(hdr, '<b>%s</b>' % (word.capitalize() if minus else 'Box'))
    for k in ('ft', 'fs', 'ftop', 'fb', 'holes', 'hd'):
        _vis(it(k), ff)
    _vis(it('rev'), (ff or face) and bank)
    _vis(it('hd'), ff and it('holes').selectedItem.index > 0)
    joints = it('joints').selectedItem.index == 0
    _vis(it('ejoint'), face and joints)
    _vis(it('et'), face)
    _vis(it('efrac'), face and joints and it('ejoint').selectedItem.index == 0)
    same = it('esame').value
    _on = face and mode == 0
    _vis(it('esame'), _on)
    _vis(it('es'), _on)
    _vis(it('etop'), face and mode == 0 and not same)
    _vis(it('eb'), face and (minus or (mode == 0 and not same)))  # minus mode: the face = the picked size
    _vis(it('epos'), face and opening)
    pos = it('epos').selectedItem.index
    for k, p in (('em', 0), ('eov', 1), ('ect', 2), ('efo', 2)):
        _vis(it(k), face and opening and pos == p)
    eng = it('engrave').value
    _vis(it('eh'), eng)
    _vis(it('eout'), eng)
    why = outside_why({'joints': it('joints').selectedItem.index, 'bottom': it('bottom').selectedItem.index,
                       'divs': div, 'div_fb': it('div_fb').value, 'div_lr': it('div_lr').value})
    if it('eout').isEnabled != (not why):        # change only (same reason as _vis)
        it('eout').isEnabled = not why
    tip = TIPS['eout'] + (' Off for this drawer: %s.' % why if why else '')
    if it('eout').tooltip != tip:
        it('eout').tooltip = tip
    _vis(it('ticks'), real and it('marks').value and not (eng and it('eout').value and not why))


def read(inputs):
    it = inputs.itemById
    o = {'name': it('name').value.strip() or 'Drawer'}
    for k in DROPDOWNS:
        o[k] = it(k).selectedItem.index
    for k in VALUE_KEYS:
        o[k] = dexpr(inputs, k)
    o['div_fb'], o['div_lr'] = it('div_fb').value, it('div_lr').value
    o['nd'] = it('nd').value
    o['cols'] = it('cols').value.strip() or '1'
    o['multi'] = bool(it('multi').value)
    o['grows'], o['gcols'] = it('grows').value, it('gcols').value
    o['grid'] = grid_read(inputs)
    o['single_name'] = o['name']
    if o['multi'] and o['size'] != 1:
        o['name'] = GRID_NAME
    o['fr'] = round(it('fr').value, 2)
    for k in ('top', 'flat', 'marks', 'ticks', 'esame', 'engrave', 'eout', 'divs', 'obl'):
        o[k] = it(k).value
    o['ff'] = o['front'] == 1
    o['efrac'] = round(it('efrac').value, 2)
    o['units'] = 1 if inch(inputs) else 0
    o['slide_id'] = SLIDES[o['slide']]['id']
    o['bit'], o['bitname'], o['bitnom'] = bit_choice(it)
    return o


def emm(inputs, k):
    """A value input in mm, from its expression (.value can lag behind an expression set by code)."""
    try:
        return nm.design().unitsManager.evaluateExpression(dexpr(inputs, k), 'mm') * 10
    except Exception:
        return inputs.itemById(k).value * 10


def _mm(e):
    return nm.design().unitsManager.evaluateExpression(e, 'mm') * 10


memo = {}           # units toggle: text before the last switch, per input


def add_err(inputs):
    """A red line at the top saying why OK is greyed out (the full message is at the bottom)."""
    e = inputs.addTextBoxCommandInput('err', '', '', 2, True)
    e.isFullWidth = True
    _vis(e, False)


# which field each problem is about: (words in the message, field ids; the first one shown is used)
FIX_FIELDS = [
    (r'^Router bit: Bit diameter|^Router bit: type', ('bit_custom', 'bitpick')),
    (r'^Router bit', ('bit_custom', 'bitpick')),
    (r'^Glue gap', ('jg',)),
    (r'^Gap between', ('cgap',)),
    (r'^Multiple|^Drawer \d+\.\d+|^Two drawers', ('multi',)),
    (r'^Opening width', ('ow',)), (r'^Opening height|drawers do not fit', ('oh', 'nd')),
    (r'^Opening depth|longer than the opening is deep|inset face needs', ('od',)),
    (r'shorter than the slides', ('bl', 'sl')),
    (r'^Slide length|^These slides come in|^The slides \(', ('sl',)),
    (r'^Face below the box', ('eb',)),
    (r'^Gaps above and below', ('ot',)),
    (r'^These slides need|^The slide gap', ('sg',)),
    (r'^Leave at least', ('ob',)),
    (r'^Dividers would be less', ('vdrop',)), (r'^Dividers need', ('vt',)),
    (r'^Box would be less than 20', ('oh', 'h')),
    (r'^Slide height|too low for a', ('sh',)), (r'^Slide line', ('sline',)), (r'^Slide setback', ('sback',)),
    (r'^Width and depth', ('w', 'mw', 'ow')),
    (r'^Groove depth', ('gd',)), (r'^Groove up', ('gh',)), (r'^Bottom too thick|^Bottom thickness', ('bt',)),
    (r'^Dado depth', ('vd',)),
    (r'^Finger pull depth', ('pd',)), (r'^Finger pull is wider', ('pw',)),
    (r'^Hand hole: the height', ('hh',)), (r'^Hand hole is longer', ('hl',)), (r'^Hand hole', ('pz',)),
    (r'needs an open box', ('pull', 'top')),
    (r'^Notch pull: the corner', ('ur',)), (r'^Notch pull: the top edge', ('ue',)),
    (r'^Notch pull goes down', ('uh',)), (r'^Notch pull', ('uw',)),
    (r'^False front', ('ft',)), (r'^Face thickness', ('et',)), (r'inset gap must', ('em',)),
    (r'face would be smaller', ('sg', 'es', 'eb', 'ot')), (r'^Slot depth', ('ejoint',)),
    (r'^Partition', ('pt',)), (r'reveal can be at most|^Reveal', ('rev',)), (r'^Taller by', ('step',)),
    (r'^Row \d+: \d+ across', ('cols',)),
    (r'^Width ', ('mw', 'w')), (r'^Height ', ('mh', 'h')), (r'^Depth ', ('d',)), (r'^Board thickness', ('t',)),
]
_fixed = ['']        # the problem whose group was last opened (opened once, so it can be folded again)


def fix_field(inputs, msg):
    """The dialog field a problem is about (shown ones first), or None."""
    for pat, ids in FIX_FIELDS:
        if re.search(pat, msg):
            found = [x for x in (inputs.itemById(k) for k in ids) if x]
            return next((x for x in found if x.isVisible), found[0] if found else None)
    return None


def fix_where(inp):
    """'Box > Height' (the group, then the field) for the red line."""
    try:
        g = inp.parentCommandInput
        return ('%s &rsaquo; %s' % (g.name, inp.name)) if g else inp.name
    except Exception:
        return inp.name


def show_err(inputs, bad):
    e = inputs.itemById('err')
    if not e:
        return
    html = ''
    if bad:
        html = '<span style="color:#ff6b6b"><b>OK is off:</b> %s' % bad[0]
        inp = fix_field(inputs, bad[0])
        if inp:
            html += '<br><b>Fix:</b> %s' % fix_where(inp)
            try:
                g = inp.parentCommandInput
                if g and _fixed[0] != bad[0] and not g.isExpanded:
                    g.isExpanded = True          # open its group once, so the field is in sight
            except Exception:
                pass
        if len(bad) > 1:
            html += '<br>(%d more at the bottom)' % (len(bad) - 1)
        html += '</span>'
    _fixed[0] = bad[0] if bad else ''
    _text(e, html)
    _vis(e, bad)


class Changed(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        global note, applying
        try:
            try:
                pc = (args.input.parentCommand,)
            except Exception:
                pc = ()
            inputs = _full(args, pc)[1]         # args.inputs is only the group / table for grouped inputs
            if applying:
                return
            if preset_event(inputs, args.input.id):
                show(inputs)
                return
            note = ''
            iid = args.input.id
            typing[0] = args.input.objectType in (adsk.core.ValueCommandInput.classType(),
                                                  adsk.core.StringValueCommandInput.classType())
            if iid == 'units':
                applying = True
                try:
                    to_units(inputs, VALUE_KEYS + grid_value_ids(), memo)
                finally:
                    applying = False
                show(inputs)
                return
            ins = inch(inputs)
            cell = grid_cell_event(inputs, iid)
            if iid in ('grows', 'gcols') or (iid in ('multi', 'size', 'mw', 'mh', 'w', 'h') and not grid_touched):
                applying = True
                try:
                    grid_resize(inputs)
                finally:
                    applying = False
            if iid in PICKS:
                applying = True
                try:
                    on_pick(inputs, iid)
                finally:
                    applying = False
            if iid == 'slide':
                sp = SLIDES[args.input.selectedItem.index]
                if sp['gap']:
                    face_on = inputs.itemById('front').selectedItem.index == 2 and not sp.get('none')
                    inputs.itemById('sg').expression = fmt(_mm(sp['gap']), ins)
                    inputs.itemById('ob').expression = fmt(_mm(FACE_GAPS['ob'] if face_on else sp['below']), ins)
                    if (sp.get('none') and inputs.itemById('front').selectedItem.index == 2
                            and inputs.itemById('epos').selectedItem.index == 0):
                        inputs.itemById('sg').expression = inputs.itemById('em').expression
                if 'line' in sp:
                    inputs.itemById('sline').expression = fmt(sp['line'], ins)
                    inputs.itemById('sh').expression = fmt(sp['high'], ins)
                    inputs.itemById('sback').expression = fmt(sp['back'], ins)
            if iid in ('front', 'epos') and SLIDES[inputs.itemById('slide').selectedItem.index].get('none'):
                if (inputs.itemById('front').selectedItem.index == 2 and inputs.itemById('epos').selectedItem.index == 0
                        and emm(inputs, 'sg') < emm(inputs, 'em') - 1e-6):
                    inputs.itemById('sg').expression = inputs.itemById('em').expression   # side gap = reveal
            if iid == 'front':                   # face: 1" / 1/4" box gaps; back to the slide's own when not
                sp = SLIDES[inputs.itemById('slide').selectedItem.index]
                if sp['gap'] and not sp.get('none'):
                    ot, ob = inputs.itemById('ot'), inputs.itemById('ob')
                    plain = (_mm(DEFAULTS['ot']), _mm(sp['below']))
                    facev = (_mm(FACE_GAPS['ot']), _mm(FACE_GAPS['ob']))
                    now = (round(emm(inputs, 'ot'), 2), round(emm(inputs, 'ob'), 2))
                    face_on = args.input.selectedItem.index == 2
                    old, new = (plain, facev) if face_on else (facev, plain)
                    if all(abs(a - b) < SNAP for a, b in zip(now, old)):     # only when not typed by hand
                        ot.expression, ob.expression = fmt(new[0], ins), fmt(new[1], ins)
            if cell or iid in OPENING_KEYS + MINUS_KEYS + PICKS + (
                    'size', 'slide', 'nd', 'cols', 'pt', 'heights', 'step', 'front', 't', 'et', 'eb', 'obl', 'bl',
                    'multi', 'grows', 'gcols', 'cgap', 'w', 'h', 'esame', 'es', 'etop', 'fs', 'ftop', 'fb'):
                fit(inputs, pick_length=iid in ('od', 'slide', 'size'))
            if iid == 'bitpick':                 # a tool: its library size, ready to overwrite with the caliper reading
                k = args.input.selectedItem.index if args.input.selectedItem else 0
                if 1 <= k <= len(_tools):
                    inputs.itemById('bit_custom').expression = fmt(_tools[k - 1][0] * 10, ins)
            if args.input.id == 'bottom':        # groove: a thin panel; fingers: the board thickness
                um = nm.design().unitsManager
                bt, t = inputs.itemById('bt'), inputs.itemById('t')
                if args.input.selectedItem.index == 1 and abs(bt.value - t.value) < 1e-9:
                    bt.expression = fmt(6, ins)
                elif args.input.selectedItem.index == 0:
                    bt.expression = t.expression
            elif args.input.id == 'vstock':
                e = VSTOCK[args.input.selectedItem.index][1]
                if e:
                    inputs.itemById('vt').expression = fmt(_mm(e), ins)
            elif args.input.id == 'vt':
                i = vstock_index(args.input.expression)
                dd = inputs.itemById('vstock')
                if dd.selectedItem.index != i:
                    dd.listItems.item(i).isSelected = True
            show(inputs)
        except Exception:
            nm.log('drawer dialog:\n' + traceback.format_exc())


typing = [False]    # the last change was a key in a size / text box
pending = {}        # message lines waiting for the typing to stop
QUIET = 1.5         # seconds without a key before the message lines follow
MSG_EVENT = 'nmjDrawerMsg'


dlg = [None]        # the open dialog's full input collection (add_inputs sets it): the last fallback for _full
seen_errs = set()   # dialog errors already in nmj_log.txt (once each per dialog: Validate runs on every key)
READ_FAIL = 'read'  # show_msgs: reading the dialog failed (not a typed value)


def _full(args, cmds=()):
    """(command, full input collection) of the dialog an event came from. Validate's args.inputs can be only the
    group / table collection of the input that changed: read() then misses 'msg', 'name', ... and fails."""
    found = list(cmds)
    for get in (lambda: args.firingEvent.sender, lambda: args.inputs.command,
                lambda: args.inputs.item(0).parentCommand):
        try:
            c = get()
            if c is not None:
                found.append(c)
        except Exception:
            pass
    tries = []
    for c in found:
        try:
            tries.append((c, c.commandInputs))
        except Exception:
            pass
    tries += [(None, dlg[0]), (None, getattr(args, 'inputs', None))]
    for c, ins in tries:
        try:
            if ins is not None and ins.itemById('msg') is not None:
                return (c if c is not None else (found[0] if found else None)), ins
        except Exception:
            pass
    return (found[0] if found else None), getattr(args, 'inputs', None)


def log_once(what):
    """The traceback in nmj_log.txt, once per distinct error (the raising line + the exception type)."""
    try:
        import sys
        et, ev, tb = sys.exc_info()
        while tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
        key = (what, et.__name__ if et else '', tb.tb_frame.f_code.co_filename if tb else '', tb.tb_lineno if tb else 0)
        if key in seen_errs or len(seen_errs) > 50:
            return
        seen_errs.add(key)
        nm.log('drawer dialog: %s:\n%s' % (what, traceback.format_exc()))
    except Exception:
        pass


def show_msgs(inputs, bad, invalid=False):
    if invalid == READ_FAIL:
        _text(inputs.itemById('msg'), 'Something went wrong reading the dialog (see nmj_log.txt).')
        show_err(inputs, ['something went wrong reading the dialog (see nmj_log.txt).'])
    elif invalid:
        _text(inputs.itemById('msg'), 'A value is not a valid size (use e.g. 450 mm).')
        show_err(inputs, ['a value is not a valid size (use e.g. 450 mm or 17.75 in).'])
    else:
        _text(inputs.itemById('msg'), '<br>'.join(bad + ([note] if note else [])))
        show_err(inputs, bad)


def later(cmd, bad, invalid, inputs=None):
    """While typing: keep the message lines for QUIET seconds after the last key (every new text redraws the
    dialog and puts the cursor in front of the number). cmd: the dialog's command (its inputs are taken when the
    lines are shown); inputs: the full collection, used when there is no command."""
    import threading
    pending['msg'] = (cmd, bad, invalid, inputs)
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
                ins = x[3] if len(x) > 3 else None
                if x[0] is not None:
                    try:
                        c = x[0].commandInputs           # the command's inputs: still the open dialog
                        if c is not None and c.itemById('msg') is not None:
                            ins = c
                    except Exception:
                        pass
                show_msgs(ins, x[1], x[2])
                if not pending.get('logged'):
                    pending['logged'] = True
                    nm.log('drawer dialog: message lines follow after typing (custom event works)')
        except Exception:
            nm.log('drawer dialog: message lines after typing failed:\n' + traceback.format_exc())


class Validate(adsk.core.ValidateInputsEventHandler):
    def notify(self, args):
        cmd, inputs = None, getattr(args, 'inputs', None)
        try:
            cmd, inputs = _full(args)        # args.inputs alone can be just the table / group that changed
        except Exception:
            log_once('validate: dialog inputs not found')
        bad, invalid = None, False
        try:
            o = read(inputs)
        except Exception:
            o, invalid = None, READ_FAIL
            log_once('reading the dialog failed (OK greyed)')
        if o is not None:
            try:
                bad = check(o)
            except Exception:
                invalid = True                   # a size that is not a size (typed "abc"): Fusion cannot work it out
                log_once('check failed (OK greyed: shown as "not a valid size")')
        args.areInputsValid = not bad and not invalid
        try:
            if pending.get('fail'):
                nm.log('drawer dialog: message event not fired:\n' + pending.pop('fail'))
                pending.pop('ok', None)                  # show them at once from now on
            if typing[0] and pending.get('ok'):
                later(cmd, bad, invalid, inputs)
            else:
                pending.pop('msg', None)
                show_msgs(inputs, bad, invalid)
        except Exception:
            log_once('message lines not shown')


class Execute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            o = read(args.command.commandInputs)
            bad = check(o)
            if bad:
                nm.ui.messageBox('\n'.join(bad), 'NM Drawer')
                return
            save_last(o)
            import nm_edit
            nm_edit.made('drawer', o)           # builds it + the timeline item to edit it later
        except Exception:
            nm.log('drawer failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Drawer failed:\n' + traceback.format_exc())


class Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False      # starting another command = Cancel, not OK (an auto-OK mid-build crashed Fusion)
            cmd.setDialogInitialSize(380, 640)
            global note
            note = ''
            add_inputs(cmd.commandInputs, load_last())
            for ev, h in ((cmd.execute, Execute()), (cmd.inputChanged, Changed()), (cmd.validateInputs, Validate())):
                ev.add(h)
                nm.handlers.append(h)
        except Exception:
            nm.ui.messageBox('NM Drawer failed:\n' + traceback.format_exc())


def register(mod):
    global nm
    nm = mod
    defs = nm.ui.commandDefinitions
    old = defs.itemById(CMD_ID)
    if old:
        old.deleteMe()
    c = defs.addButtonDefinition(CMD_ID, 'NM Drawer',
                                 'Builds a whole drawer or box from its sizes: boards, finger joints, a finger-jointed '
                                 'or grooved bottom, dividers, a pull and a false front. Every size is a parameter, so '
                                 'Change Parameters resizes it later and the joints follow.',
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
        nm.log('drawer message event:\n' + traceback.format_exc())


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
