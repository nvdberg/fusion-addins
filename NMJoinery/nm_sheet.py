"""
NM Sheet Setup (Manufacture > Setup): CAM setups and G-code for the Lay Flat boards in one go.

One setup per thickness, or per sheet when Lay Flat nested the boards on sheets ("Sheet 1 - 12 mm" bodies become the
stock), and one per piece of your own that got boards (NM Sheet Stock's "offcut-13Dec-no1": the setup and G-code file
carry its name). Origin: the front-left (min X, min Y) corner of the stock, Z0 = the stock bottom = the spoilboard. The setup's
X / Y are the design's (no orientation is set, Fusion's default is used): Lay Flat sheets and NM Sheet Stock lie as
on the machine, width along X (left to right), length along Y (front to back). Operations, in cutting order:
  1. Part names: the NM Name Trace with a 60 deg V-bit (when the boards have engraved names)
  2. Grooves and dados: a 2D pocket on the floors that face up (Lay Flat puts the inside face up, or the face with
     the engraved name); floors only as wide as the bit get a slot instead (a pocket cannot fit a bit in a slot its
     own width). Grooves on the face that is down cannot be cut from the top: a warning says so
  2b. Scooped pull (NM Small Box "Scooped pull", 16 Dec 2026): a lid whose finger pull is a smooth 3D dish gets a 3D
     finishing pass with the same flat bit (no tool change): SCOOP_STRATEGY ('parallel', passes along the slide, or
     'scallop'), stepover SCOOP_STEPOVER, the machining boundary = the dish's rim (the inside loop of the lid top), tool
     centre on it. Fusion keeps a 3D toolpath clear of every model surface, so the bit never cuts below the dish or into
     the lid top round it (checked against the model in the 16 Dec tests). Light sanding after (a flat bit leaves
     small steps on the slopes)
  3a. Through cut, inside (21 Dec 2026, "Holes first", on by default): every hole and cut-out of the boards (the
     inside loops of their bottom faces) in its own 2D contour BEFORE the outlines, same bit, depths and passes, so
     each hole is cut while its board is still held by the sheet (horseDryerStand: 16 of 21 holes were cut after
     their board's outline). A cut-out whose slug is bigger than "Tab cut-outs bigger than" (50 mm) both ways gets
     "Tabs per cut-out" (2) tabs on its long sides (nm_tabs.slug_plan), points in "NM tab points - <setup> (inside)".
  3. Through cut: a 2D contour on each board's bottom outline (outer loop only when Holes first; holes included
     otherwise), down to Z0 = the spoilboard top (user 12 Dec 2026; was 0.01" into it). Tabs (when
     ticked) are placed by nm_tabs.py: on the straight outside edges, a finger tip's middle, never in a notch or a
     corner; they are sketch points in "NM tab points - <setup>" (drag one and regenerate to move it). With tabs the
     through cut ends with a thin last pass (LAST_PASS; approved together with the 3.2 mm tabs and their count).
     Boards the 8 mm tabs cannot hold (fingers on every side, 15 Dec 2026) get 4 mm tabs (as many) on their finger
     tips in their own operation, "Through cut, finger-tip tabs" (Fusion has one tab width per operation), cut right
     after the main through cut with the same depths and passes; their points are in "NM tab points - <setup> (finger
     tips)". A board still not held (no tab, one, or all on one edge) is named at the top of the report and its
     setup gets no G-code unless "Hold-down" is ticked (the user holds it down).
  4. Offcut line (when ticked): one straight through cut across the sheet, Gap past the farthest board along the
     sheet's long axis, so the leftover comes off as a clean rectangle. Same bit, depths and passes as the through cut,
     no tabs, its ends in the air past the stock edges (a plain plunge there). Its line is in "NM offcut line - <setup>".
     Split (when ticked, user 12 Dec 2026): the leftover is cut into even pieces no wider than Max piece by straight
     lines square to the offcut line, from the air past the sheet edge up to the offcut line. They are their own
     operation, "Offcut splits", cut BEFORE the offcut line, while the leftover is still held by the sheet; the offcut
     line comes last and frees the pieces. Same sketch, bit, depths and passes; pieces never narrower than SPLIT_MIN.
Run it again after a change: the setups it made before (same names) are replaced, their tab and offcut sketches too.
"Post as it is" (21 Dec 2026): no rebuild; the job's existing NM setups (changed by hand in Fusion, say: tabs taken
off or added) are regenerated and posted with the NM header, and every read-back check runs, the tabs held to the
tab rule and the held check, with a summary of what changed against NM's plan (stored on the setup as attributes,
so it survives a restart). Without it, a setup changed by hand is named in the dialog before it is rebuilt.
Writes one G-code file per setup, named from an editable pattern, with every tool as number + description in the header.
After posting, the file is read back (nm_gcheck.py): every engraved name must lie inside its board's through cut,
the tabs as planned and holding every board, every cutting operation with the chosen bit (no mixed tools).
The report also warns when this document's copy of a bit runs other feeds than the tool library's bit (same GUID).
Pre-flight (22 Dec 2026, gate()): before any G-code is written (normal run and Post as it is) the design is checked:
timeline items with an error (warnings only said), the timeline marker rolled back, Lay Flat copies that no longer
match their boards (volume / sorted sizes, tolerances in the dialog), a Lay Flat that recorded parameters it could not
watch, a bit bigger than the dogbones were made for, and parts of boards the bit cannot cut (check()); visible boards
in no Lay Flat are a warning. Problems go at the top of the report; a blocking one keeps the G-code from being written
unless "Post anyway (I checked the problems)" is ticked. Each file is posted to a scratch folder and read back there:
when the read-back finds a reason not to cut it (names off their boards, a board or cut-out not held, holes after
their board with Holes first, mixed tools) it is saved as DO-NOT-CUT-<name> (an older good file is never touched).
A run that stops with an error still shows its report so far and the files already written (run_all).
Job sheet (22 Dec 2026, nm_jobsheet.py; "Job sheet (HTML next to the G-code)", on by default): every posted file (normal
run and Post as it is, DO-NOT-CUT- ones too) gets an HTML page next to it, same base name + .html: zero rule, stock,
every tool as number + full description with its rpm / feeds, estimated run time (feed moves at their F, rapids at
"Rapid XY" / "Rapid Z", +10 %), the sheet map with every board numbered and the tabs as the file cuts them, the parts
table and every check line. CSS-only tabs (phone previews run no scripts), a print style for paper.
Assembly order on the job sheet (21 Dec 2026, "Assembly order on the job sheet" in the "Job sheet" group, on by
default): a tab "Assembly" with nm_assembly's suggested glue-up order for the whole design, each board cut from this
sheet with its number from the map (#7), the others "(other sheet)" (assembly_html). It never stops the job sheet or
the run: no NM joints or an error is one line on the tab (the error in the log).
"""
import json, math, os, re, shutil, tempfile, time, traceback
import adsk.core, adsk.fusion, adsk.cam

CMD_ID = 'nmjSheetSetup'
PANEL_ID = 'CAMJobPanel'
HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, 'nm_sheet_settings.json')     # remembered choices (your folder etc.); not shipped
PREFIX = 'NM '                                              # setup names: "NM <job> 12 mm sheet 1"
# Lay Flat's sheet bodies: "Sheet 1 - 12 mm", "Leftover 600 x 900 - 18 mm", "Sheet 1 - 12 mm (used part cut away)";
# any "(...)" after it is accepted too (Fusion's " (1)" on a copied body), else the sheet would be cut out as a board
SHEET_RE = re.compile(r'^(Sheet (\d+)|Leftover .+?) - ([\d.]+) mm(?: \([^()]*\))*$')
EPS = 1e-4                                                  # cm
FIELDS = '{doc} {job} {thick} {sheet} {tools} {setup}'
DEFAULTS = {'job': '', 'bit': '', 'stepdown': '0.25 in', 'gstep': '3 mm', 'tabs': False, 'names': True, 'vbit': '',
            'depth': '0.75 mm', 'post': '', 'units': 0, 'pattern': '{doc}-{job}-{thick}{sheet}-{tools}',
            'folder': os.path.join('~', 'Documents', 'G-Codes', '{job}'), 'write': True, 'offcut': False,
            'ogap': '20 mm', 'tabn': 'Normal',
            'osplit': False, 'opiece': '650 mm',
            'shaper': True,             # NM Shaper Export's button in SOLID > CREATE shown (nm_shaper.shown / set_shown)
            'otherlibs': False,         # Bit list: also the vendor catalogues (15 Dec: your NM Shop Library only)
            # 21 Dec 2026, shown in the dialog and remembered (user: every value visible and adjustable there):
            'slugmin': '50 mm',         # "Tab cut-outs bigger than": a slug at least this both ways gets tabs
            'slugtabs': 2,              # "Tabs per cut-out" (0 = none)
            'tabgap': '85 mm',          # "Least tab spacing" on a side (prefilled from the density, nm_tabs.MIN_GAP_MM)
            'holesfirst': True,         # "Holes first": holes and cut-outs in their own through cut before the outlines
            # 22 Dec 2026, pre-flight check (group "Pre-flight checks" in the dialog, remembered):
            'pf_vol': 0.5,              # "Copy volume within" (%): a Lay Flat copy whose volume is further off its board's
            'pf_size': '0.2 mm',        # "Copy sizes within": ... or whose sizes (sorted, any orientation) are further off
            'pf_bit': '0.05 mm',        # "Bit over dogbones": the CAM bit may be this much bigger than the dogbone bit
            'pf_thick': '0.1 mm',       # "Loose board thickness": a visible body this near a sheet thickness, in no Lay Flat
            # 22 Dec 2026, NM Job Sheet (remembered): the HTML next to each G-code file, open it, the run-time rapids
            'jobsheet': True,           # "Job sheet (HTML next to the G-code)"
            'jsopen': False,            # "Open it after posting" (default browser)
            'rapidxy': 600.0,           # "Rapid XY" in/min: Avid PRO (nm_jobsheet.RAPID_XY_IN)
            'rapidz': 200.0,            # "Rapid Z" in/min: Avid PRO (nm_jobsheet.RAPID_Z_IN)
            'jsasm': True,              # 21 Dec 2026: "Assembly order on the job sheet" (the Assembly tab, nm_assembly)
            # 21 Dec 2026 (G-code check + fit log), remembered:
            'mthick': {},               # "Measured thickness" per thickness group, as typed: {"12": "12.3 mm"}; blank or
                                        # missing = the model's thickness (nm_fitlog.parse_mm reads it)
            'gtrim': True,              # "Short tool comments in the G-code": the tool's long library comment cut to
                                        # its first line after each M6 (nm_gcheck.trim_tool_comments)
            # "Check G-code" command (nm_gcodecheck.py), remembered:
            'gc_file': '',              # the last file checked
            'gc_thick': '12 mm',        # stock thickness
            'gc_stock': '',             # stock size X x Y ("1219.2 x 2438.4 mm"); blank = not known (no envelope check)
            'gc_bit': '',               # the through-cut bit's label in the list; '' = from the file
            'gc_slug': '50 mm',         # cut-outs at least this both ways must have tabs
            'gc_units': 1,              # units the file must have: 0 either, 1 inch (G20), 2 mm (G21)
            'gc_wcs': 'G54'}            # work offset the file must use
# not remembered on purpose: "Post anyway (I checked the problems)" ('anyway') starts unticked every time
# not remembered on purpose: "Post as it is" starts unticked every time (like Hold-down), so a changed design is never
# posted from old setups by a tick left on from last time
UNITS = [('inch (G20)', 'InchesOutput'), ('mm (G21)', 'MillimetersOutput')]
LAST_PASS = '0.06 in'                                       # through cut with tabs: the thin last pass
TAB_SKETCH = 'NM tab points - '                             # + setup name: the sketch holding the tab spots
TIP_SKETCH = ' (finger tips)'                               # + after that: the finger-tip tabs' own through cut
TIP_OP = 'Through cut, finger-tip tabs'                     # its name (no brackets: the post strips them from comments)
INSIDE_OP = 'Through cut, inside'                           # holes and cut-outs, before the outlines (21 Dec 2026)
INSIDE_SKETCH = ' (inside)'                                 # + after TAB_SKETCH + setup: the cut-outs' tab points
ATTR = 'NMJoinery'                                          # setup attributes (group): 'plan' (json), 'fp'
# the setup's program comment (a manual Fusion post may print it as a comment; short: Mach4 refuses lines over 100)
PROGRAM_COMMENT = 'Z0 = SPOILBOARD, XY0 = FRONT-LEFT CORNER OF THE STOCK, G54'
# operation settings that make a setup's fingerprint (hand edits show as a change; feeds too: a rebuild resets them)
FP_KEYS = ('maximumStepdown', 'finishingStepdown', 'numberOfFinishingStepdowns', 'group_tabs', 'tabWidth', 'tabHeight',
           'tabsPerContour', 'tabPositioning', 'tabDistance', 'bottomHeight_mode', 'bottomHeight_offset',
           'topHeight_mode', 'topHeight_offset', 'compensationType', 'stepover', 'doLeadIn', 'doLeadOut',
           'tool_feedCutting', 'tool_spindleSpeed')
OFFCUT_SKETCH = 'NM offcut line - '                         # + setup name: the sketch holding the offcut line
OFFCUT_AIR = 0.3                                            # cm: the offcut line's ends run this far past the bit
                                                            # radius beyond the stock edges (enters and leaves in air)
OFFCUT_MIN = 0.5                                            # cm: an offcut must be at least the bit + this, else none
OFFCUT_SQUARE = 1.1                                         # the stock is clearly longer one way above this ratio:
                                                            # the offcut line keeps to the long axis (when it fits)
SPLIT_MIN = 15.0                                            # cm: split offcut pieces are never narrower (150 mm)
FEED_TOL = 0.01                                             # feed check: a difference above 1 % is reported
PLANS = {}                  # setup name -> {'names': names made, 'tabs': [{'name', 'pt', 'tabs'}], 'offcut': plan,
                            # 'slugs': [{'name', 'pt', 'tabs'}]}: for the read-back (also on the setup: ATTR 'plan')
nm = None


def _vis(inp, on):
    """Show / hide only when it changes: every change redraws the dialog and moves the typing cursor to the front."""
    on = bool(on)
    if inp.isVisible != on:
        inp.isVisible = on


def _text(inp, html):
    """Set a text box only when the text changes (same reason as _vis)."""
    if inp.formattedText != html:
        inp.formattedText = html

last = dict(DEFAULTS, mthick={})
_lib = None                                                 # [(Tool, library name)] read once (cloud is slow)


def load():
    """Remembered choices; a value of the wrong type (old or hand-edited file) keeps the default instead."""
    try:
        with open(SETTINGS) as f:
            saved = json.load(f)
        for k, v in saved.items():
            d = DEFAULTS.get(k)
            if d is None:
                continue
            if isinstance(d, bool):
                ok = isinstance(v, (bool, int))
                v = bool(v)
            elif isinstance(d, dict):           # 21 Dec 2026: 'mthick' {"12": "12.3 mm"}; only text values kept
                ok = isinstance(v, dict)
                v = {str(a): b for a, b in v.items() if isinstance(b, str)} if ok else v
            elif isinstance(d, float):
                ok = isinstance(v, (int, float)) and not isinstance(v, bool)
                v = float(v) if ok else v
            elif isinstance(d, int):
                ok = isinstance(v, int) and not isinstance(v, bool)
            else:
                ok = isinstance(v, str)
            if ok:
                last[k] = v
    except Exception:
        pass


def _units_index(v):
    """The saved G-code units as an index into UNITS; anything odd (old or hand-edited file) -> 0 = inch."""
    try:
        i = int(v)
    except Exception:
        return 0
    return i if 0 <= i < len(UNITS) else 0


def save():
    try:
        with open(SETTINGS, 'w') as f:
            json.dump(last, f, indent=1)
    except Exception:
        nm.log('sheet setup: settings not saved:\n' + traceback.format_exc())


# ------------------------------------------------------------------------------------------------- boards
def _nz(f):
    return f.evaluator.getNormalAtPoint(f.pointOnFace)[1].z if isinstance(f.geometry, adsk.core.Plane) else 0


def _mm(cm):
    return ('%.1f' % (cm * 10)).rstrip('0').rstrip('.')


def jobs(des):
    """[(job name, Flat occurrence)]: the Lay Flat components ("Flat <name>", or renamed: found by their Lay Flat
    feature)."""
    import nm_engrave as ne
    out = []
    for oc in des.rootComponent.allOccurrences:
        if ne.is_flat_comp(oc.component) and not ne.in_flat(oc.assemblyContext):
            n = oc.component.name
            out.append((n[5:] if n.startswith('Flat ') else n, oc))
    return out


def own_sheets(occ):
    """Your own pieces a nested Lay Flat filled first (bodies outside the Flat component): ([(body, thickness in cm,
    label)], in their order). They are the CAM stock of the boards on them, so their cut-away parts count.
    Label: flats made since 13 Dec 2026 ('stock_names') name each piece after its body ("offcut-13Dec-no1"), except
    one old NM Sheet Stock body ("Sheet stock 12 mm"); flats made before, with their one start sheet: 'sheet1'."""
    out = []
    try:
        for cf in occ.component.features.customFeatures:
            if cf.definition.id != 'NMWoodworks.Flat':
                continue
            try:
                o = json.loads(cf.customNamedValues.value('nest'))
                if not o.get('stock'):
                    continue
            except Exception:
                continue
            deps = {}
            for d in cf.dependencies:
                if (d.id == 'stock' or re.match(r'^stock\d+$', d.id)) and d.entity:
                    deps[d.id] = d.entity
            ids = sorted(deps, key=lambda i: int(i[5:] or 1))      # stock, stock2, stock3 ...
            bodies = [deps[i] for i in ids]
            named = 'stock_names' in o and not (len(bodies) == 1 and bodies[0].name.startswith('Sheet stock'))
            labels = piece_labels([b.name for b in bodies]) if named else ['sheet%d' % (k + 1) for k in range(len(bodies))]
            for b, lab in zip(bodies, labels):
                bb = b.boundingBox
                out.append((b, bb.maxPoint.z - bb.minPoint.z, lab))
    except Exception:
        pass
    return out


def own_sheet(occ):
    """The (first) start sheet: (body, thickness in cm) or None (as before 13 Dec 2026)."""
    own = own_sheets(occ)
    return own[0][:2] if own else None


def piece_labels(names):
    """Your pieces' names as setup / file labels, each once ("a", "a" -> "a", "a-2")."""
    out, seen = [], {}
    for n in names:
        lab = re.sub(r'\s+', '-', (n or 'piece').strip())
        seen[lab] = seen.get(lab, 0) + 1
        out.append(lab if seen[lab] == 1 else '%s-%d' % (lab, seen[lab]))
    return out


def flat_nested(occ):
    """The Lay Flat of this job nested its boards on sheets (layout 'Nested on sheets')."""
    try:
        for cf in occ.component.features.customFeatures:
            if cf.definition.id == 'NMWoodworks.Flat':
                return bool(json.loads(cf.customNamedValues.value('nest')).get('layout'))
    except Exception:
        pass
    return False


def groups(occ, own=None, left=None):
    """The job's boards per stock piece: [{'thick': mm text, 'sheet': label or '', 'stock': sheet body or None,
    'boards': [...], 'piece': True for one of your own named pieces}], thickest first. own: your pieces as
    own_sheets() gives them (for tests; None = read from the Lay Flat feature).
    Nested (sheets or your pieces in the job, or the Lay Flat says so): a board on no sheet or piece (too big, or
    not placed with "Only my pieces") gets no setup (stock None would cut it from a box round itself); it goes in
    the list left (when given) so the report names it. In a row (not nested): one setup per thickness, its stock a
    box round the boards, as before."""
    boards, sheets = [], []                     # sheets: (body, 'sheet1' / 'leftover' / piece label, thickness, piece)
    for b in occ.bRepBodies:
        if not b.isSolid:
            continue
        m = SHEET_RE.match(b.name)
        if m:
            sheets.append((b, 'sheet%s' % m.group(2) if m.group(2) else 'leftover', m.group(3), False))
        else:
            boards.append((b, None))
    by_t = {}
    for b, _ in boards:
        bb = b.boundingBox
        by_t.setdefault(_mm(bb.maxPoint.z - bb.minPoint.z), []).append(b)
    own = own_sheets(occ) if own is None else own
    mine = []
    for body, th, lab in own:                   # the thickness group within 0.3 mm of it (as Lay Flat matched it)
        near = [t for t in by_t if abs(float(t) / 10 - th) <= 0.03 + 1e-6]
        if near:
            mine.append((body, lab, min(near, key=lambda t: abs(float(t) / 10 - th)), not re.match(r'^sheet\d+$', lab)))
    sheets = mine + sheets                      # your pieces first (as Lay Flat filled them)
    nested = bool(sheets) or flat_nested(occ)
    out = []
    for t in sorted(by_t, key=float, reverse=True):
        pieces, rest = [], list(by_t[t])
        for s, lab, st, pc in sheets:
            if st != t:
                continue
            sb = s.boundingBox
            inside = lambda b: sb.minPoint.x - EPS <= (b.boundingBox.minPoint.x + b.boundingBox.maxPoint.x) / 2 <= sb.maxPoint.x + EPS \
                and sb.minPoint.y - EPS <= (b.boundingBox.minPoint.y + b.boundingBox.maxPoint.y) / 2 <= sb.maxPoint.y + EPS
            on = [b for b in rest if inside(b)]
            if on:
                rest = [b for b in rest if b not in on]
                pieces.append((lab, s, on, pc))
        if rest and nested:                     # on no sheet or piece: no setup, named in the report
            if left is not None:
                left.extend(rest)
        elif rest:
            pieces.append(('', None, rest, False))     # in a row: the boards are their own stock
        n_left = sum(1 for p in pieces if p[0] == 'leftover')
        k = 0
        for lab, s, bs, pc in pieces:
            if lab == 'leftover':
                k += 1
                lab = 'leftover%d' % k if n_left > 1 else 'leftover'
            out.append({'thick': t, 'sheet': lab if pc or len(pieces) > 1 or lab.startswith('leftover') else '',
                        'stock': s, 'boards': bs, 'piece': pc})
    return out


def left_text(job, boards):
    """'! Flat box: not cut, on no sheet or piece of yours (Lay Flat left them beside): Big top (12 mm)'."""
    return '! Flat %s: not cut, on no sheet or piece of yours (Lay Flat left %s beside): %s' % (
        job, 'it' if len(boards) == 1 else 'them', ', '.join(
            '%s (%s mm)' % (b.name, _mm(b.boundingBox.maxPoint.z - b.boundingBox.minPoint.z)) for b in boards))


def setup_name(job, g):
    s = g['sheet']
    if g.get('piece'):                          # your own piece: its name as it is ("NM job 12 mm offcut-13Dec-no1")
        return '%s%s %s mm %s' % (PREFIX, job, g['thick'], s)
    s = re.sub(r'(\D+)(\d*)', lambda m: ' %s %s' % (m.group(1), m.group(2)), s).rstrip() if s else ''
    return '%s%s %s mm%s' % (PREFIX, job, g['thick'], s)


def bottom_face(b):
    z0 = b.boundingBox.minPoint.z
    fs = [f for f in b.faces if _nz(f) < -0.999 and abs(f.boundingBox.minPoint.z - z0) < EPS]
    return max(fs, key=lambda f: f.area) if fs else None


def floors(b):
    """Faces that look up, strictly between the board's bottom and top: groove / dado / pocket floors."""
    bb = b.boundingBox
    return [f for f in b.faces if _nz(f) > 0.999 and bb.minPoint.z + EPS < f.boundingBox.minPoint.z < bb.maxPoint.z - EPS]


def ceilings(b):
    """Faces that look down, strictly between the board's bottom and top: grooves / pockets in the face that is down
    (the router cuts from the top only, so they are not cut)."""
    bb = b.boundingBox
    return [f for f in b.faces if _nz(f) < -0.999 and bb.minPoint.z + EPS < f.boundingBox.minPoint.z < bb.maxPoint.z - EPS]


def _up_curved(f, bb):
    """A curved face that looks up and lies inside the board's top area, below its top (a scooped pull's dish), not a
    vertical round (dogbone, round corner) or a face reaching the board's edge."""
    try:
        if isinstance(f.geometry, adsk.core.Plane) or f.evaluator.getNormalAtPoint(f.pointOnFace)[1].z < 0.05:
            return False
        a = f.boundingBox
        return (a.minPoint.z > bb.minPoint.z + EPS and a.maxPoint.z < bb.maxPoint.z + EPS and
                a.minPoint.x > bb.minPoint.x + EPS and a.maxPoint.x < bb.maxPoint.x - EPS and
                a.minPoint.y > bb.minPoint.y + EPS and a.maxPoint.y < bb.maxPoint.y - EPS)
    except Exception:
        return False


def scoops(b):
    """The board's scooped-pull faces (curved, looking up, below the top): [] for every board but such a lid."""
    bb = b.boundingBox
    return [f for f in b.faces if _up_curved(f, bb)]


def scoop_rim(b, faces):
    """The board's top face whose inside loop is the scoop's rim: (face, only_scoop) where only_scoop = its inside
    loops all touch the scoop (then the face contour 'inside loops' is exactly the rim), or (None, False)."""
    bb = b.boundingBox
    keys = {f.entityToken for f in faces}
    for f in b.faces:
        if not (isinstance(f.geometry, adsk.core.Plane) and _nz(f) > 0.999 and
                abs(f.boundingBox.maxPoint.z - bb.maxPoint.z) < EPS):
            continue
        inner = [lp for lp in f.loops if not lp.isOuter]
        touch = [lp for lp in inner if any(any(g.entityToken in keys for g in e.faces) for e in lp.edges)]
        if touch:
            return f, len(touch) == len(inner)
    return None, False


def slide_angle(faces):
    """The slide direction of a scoop as a pass angle (deg, from +X): its dish surfaces are turned round a line along
    the slide (a Torus' axis); None when it cannot be read."""
    for f in faces:
        g = f.geometry
        if isinstance(g, adsk.core.Torus) and abs(g.axis.z) < 0.01:
            a = math.degrees(math.atan2(g.axis.y, g.axis.x)) % 180.0
            return round(a, 3)
    return None


def _narrow(f):
    bb = f.boundingBox
    return min(bb.maxPoint.x - bb.minPoint.x, bb.maxPoint.y - bb.minPoint.y)


def _loop_size(lp):
    bb = None
    for e in lp.edges:
        if bb is None:
            bb = e.boundingBox.copy()
        else:
            bb.combine(e.boundingBox)
    return min(bb.maxPoint.x - bb.minPoint.x, bb.maxPoint.y - bb.minPoint.y) if bb else 0


LINE_OK = 'slide line: marked down its centre by the V-bit name trace, not the end mill'     # check(): info
LINE_TOL = 0.1                                              # cm: the slide line wire is as long as its groove floor


def _bang(w):
    """'! ' before a warning, nothing before the info line."""
    return '' if w.endswith(LINE_OK) else '! '


def _slide_line(b):
    """The board's "<board> slide line" wire (NM Drawer, names outside), None when it has none."""
    try:
        import nm_engrave
        ctx = b.assemblyContext
        sib = ctx.bRepBodies if ctx else b.parentComponent.bRepBodies
        w = next((x for x in (sib.itemByName(n) for n in nm_engrave.wire_names(b.name, nm_engrave.LINE)) if x), None)
        return w if w is not None and not w.isSolid and w.isVisible else None
    except Exception:
        return None


def _on_line(fl, w):
    """The groove floor fl runs under the wire w (seen from the top): the slide line groove that line cuts."""
    a, c = fl.boundingBox, w.boundingBox
    return all(getattr(a.minPoint, k) - 0.01 <= getattr(c.minPoint, k) and getattr(c.maxPoint, k)
               <= getattr(a.maxPoint, k) + 0.01 for k in 'xy')


def _along(fl, w):
    """The wire w runs along the groove floor fl (seen from the top): inside it across, overlapping it lengthwise."""
    a, c = fl.boundingBox, w.boundingBox
    k, j = ('x', 'y') if a.maxPoint.x - a.minPoint.x < a.maxPoint.y - a.minPoint.y else ('y', 'x')
    return (getattr(a.minPoint, k) - 0.01 <= getattr(c.minPoint, k) and getattr(c.maxPoint, k) <= getattr(a.maxPoint, k) + 0.01
            and getattr(c.minPoint, j) < getattr(a.maxPoint, j) and getattr(c.maxPoint, j) > getattr(a.minPoint, j))


def _long(bb):
    return max(bb.maxPoint.x - bb.minPoint.x, bb.maxPoint.y - bb.minPoint.y)


def check(g, dia, names=True):
    """Warnings for features the bit cannot cut (dia in cm). names: the names' V-bit trace is made (it also cuts the
    drawer slide line where a "<board> slide line" wire runs along that groove)."""
    out = []
    for b in g['boards']:
        f = bottom_face(b)
        small = [lp for lp in f.loops if not lp.isOuter and _loop_size(lp) < dia - EPS] if f else []
        if small:
            out.append('%s: %d hole%s smaller than the bit (%s mm): not cut, drill by hand'
                       % (b.name, len(small), '' if len(small) == 1 else 's', ', '.join(sorted({_mm(_loop_size(l)) for l in small}))))
        thin = [fl for fl in floors(b) if _narrow(fl) < dia - EPS]
        w = _slide_line(b) if thin else None
        line = [fl for fl in thin if w is not None and _along(fl, w)]
        if line:
            thin = [fl for fl in thin if fl not in line]
            # the wire has a fixed length: after Change Parameters it can be shorter or longer than the groove now
            fits = all(_on_line(fl, w) and abs(_long(fl.boundingBox) - _long(w.boundingBox)) <= LINE_TOL for fl in line)
            if not names:
                out.append('%s: slide line groove not cut: tick "Names" (its V-bit trace cuts it)' % b.name)
            elif fits:
                out.append('%s: %s' % (b.name, LINE_OK))
            else:
                out.append('%s: slide line groove not cut: its V-bit line is %s mm, the groove %s mm (sizes changed); '
                           'edit the drawer so the line is drawn again' % (b.name, _mm(_long(w.boundingBox)),
                                                                          '/'.join(_mm(_long(fl.boundingBox)) for fl in line)))
        if thin:
            out.append('%s: %d groove%s narrower than the bit (%s mm): not cut'
                       % (b.name, len(thin), '' if len(thin) == 1 else 's', ', '.join(sorted({_mm(_narrow(fl)) for fl in thin}))))
        down = ceilings(b)
        if down:
            out.append('%s: %d groove%s on the face that is down (%s mm wide): not cut, the router cuts from the top '
                       'only (turn the board over, or for the drawer slide line use the ticks inside)'
                       % (b.name, len(down), '' if len(down) == 1 else 's', ', '.join(sorted({_mm(_narrow(c)) for c in down}))))
        if f is None:
            out.append('%s: no flat bottom face found: not cut' % b.name)
    return out


def _hidden_names(g):
    """How many '<board> name' wires of the group's boards are hidden (Name Trace only takes visible ones)."""
    n = 0
    for b in g['boards']:
        try:
            ctx = b.assemblyContext
            sib = ctx.bRepBodies if ctx else b.parentComponent.bRepBodies
            n += sum(1 for i in range(sib.count) if not sib.item(i).isSolid and not sib.item(i).isVisible and
                     sib.item(i).name.startswith(b.name + ' name'))
        except Exception:
            nm.log('sheet setup: hidden names on %s:\n%s' % (b.name, traceback.format_exc()))
    return n


def too_close(g, dia, margin=0.15):
    """Boards nearer each other than the bit (dia, cm) + margin (1.5 mm: the plunge at the lead-in sits 1 mm out, tested 8 Dec 2026): one through cut runs round both (Fusion merges the
    two paths) and they never come apart (8 Dec 2026: fit test parts 10 mm apart with a 1/2" bit). Lines, one per
    pair; empty when all clear."""
    out = []
    lim = dia + margin
    bs = g['boards']
    mm_ = adsk.core.Application.get().measureManager
    for i in range(len(bs)):
        a = bs[i].boundingBox
        for j in range(i + 1, len(bs)):
            c = bs[j].boundingBox
            gx = max(c.minPoint.x - a.maxPoint.x, a.minPoint.x - c.maxPoint.x, 0)
            gy = max(c.minPoint.y - a.maxPoint.y, a.minPoint.y - c.maxPoint.y, 0)
            if math.hypot(gx, gy) >= lim:
                continue                        # their boxes are far enough apart: so are they
            try:
                d = mm_.measureMinimumDistance(bs[i], bs[j]).value
            except Exception:
                nm.log('sheet setup: spacing %s / %s:\n%s' % (bs[i].name, bs[j].name, traceback.format_exc()))
                d = math.hypot(gx, gy)          # the boxes' gap: never more than the real one
            if d < lim:
                out.append('%s and %s are %s mm apart, closer than the bit (%s mm): the cut runs round both as one '
                           'and they do not come apart. Move them apart (Lay Flat leaves 20 mm round finger boards, 2 x the bit + 6 mm with a bigger bit) '
                           'or pick a smaller bit' % (bs[i].name, bs[j].name, _mm(d), _mm(dia)))
    return out


# Scooped pull: 3D finishing pass. A flat 1/4" bit on the dish: passes along the slide follow the steep end wall down its
# fall line (no steps there); across, the side walls slope at most ~20 deg, so a 0.5 mm stepover leaves steps of at most
# 0.5 x tan 20 deg = 0.18 mm at the rim, near 0 in the middle: a minute with 180 grit. Measured 16 Dec (posted G-code
# vs the exact dish): parallel 0.8 min, left to sand max 0.17 / mean 0.03 mm; scallop the same time, max 0.34 / mean
# 0.04 mm (its rings cross the steep end wall). Depth 4 mm at 0.5 mm side engagement: light work for the bit, one pass, no roughing.
SCOOP_OP = 'Scooped pull'
SCOOP_STRATEGY = 'parallel'
SCOOP_STEPOVER = '0.5 mm'


def scoop_op(s, bit, boards, made):
    """The 3D pass for every scooped pull in the setup (boards: [(board, its scoop faces)]). Returns the operation or
    None (notes in made)."""
    rims, angle, bad = [], None, []
    for b, fs in boards:
        rim, only = scoop_rim(b, fs)
        if rim is None or not only:
            bad.append(b.name)
            continue
        rims.append(rim)
        angle = angle if angle is not None else slide_angle(fs)
    if bad:
        made.append('! %s: scooped pull not machined: its rim could not be read from the lid top (other openings in it?). '
                    'Make the 3D pass by hand (%s, boundary = the scoop rim) or untick Scooped pull'
                    % (', '.join(bad), SCOOP_STRATEGY))
    if not rims:
        return None
    oi = s.operations.createInput(SCOOP_STRATEGY)
    oi.tool = bit
    oi.displayName = SCOOP_OP
    op = s.operations.add(oi)
    q = op.parameters
    _set(q, 'boundaryMode', "'selection'")
    cp = q.itemByName('machiningBoundarySel').value
    cs = cp.getCurveSelections()
    cs.clear()
    for f in rims:
        fc = cs.createNewFaceContourSelection()
        fc.inputGeometry = [f]
        fc.loopType = adsk.cam.LoopTypes.OnlyInsideLoops
    cp.applyCurveSelections(cs)
    items = [('boundaryContainment', "'center'"), ('boundaryOffset', '0 mm'), ('stepover', SCOOP_STEPOVER),
             ('useStockToLeave', 'false'), ('tolerance', '0.01 mm'), ('smoothingFilter', 'false')]
    if SCOOP_STRATEGY == 'parallel':
        items.append(('passAngle', '%g deg' % (angle or 0.0)))
    miss = _try_set(q, items)
    how = ('passes along the slide' if SCOOP_STRATEGY == 'parallel' and angle is not None else
           'passes along X (slide direction not read)' if SCOOP_STRATEGY == 'parallel' else 'constant stepover rings')
    made.append('%s: %d lid%s, 3D %s, %s, stepover %s, boundary = the scoop rim; sand lightly after'
                % (SCOOP_OP, len(rims), '' if len(rims) == 1 else 's', SCOOP_STRATEGY, how, SCOOP_STEPOVER))
    if miss:
        made.append('! %s: this Fusion has no %s setting: left at its default. Check it in Simulate before cutting'
                    % (SCOOP_OP, ', '.join('"%s"' % k for k in miss)))
    return op


# ------------------------------------------------------------------------------------------------- tools
def _js(t):
    return json.loads(t.toJson())


def _num(t):
    return _js(t).get('post-process', {}).get('number') or 0


def describe(t):
    """'T3 = Amana 46170-K ...' for headers and messages (number + full description, never just a number)."""
    d = _js(t)
    g = d.get('geometry', {})
    unit = d.get('unit', 'millimeters')
    dia = g.get('DC', 0) * (25.4 if unit == 'inches' else 1)
    txt = d.get('description', '').strip()
    pid = d.get('product-id', '').strip()
    if pid and pid not in txt:                  # the library text usually starts with maker + part number already
        txt = ('%s %s %s' % (d.get('vendor', ''), pid, txt)).strip()
    return 'T%s = %s (%s mm %s)' % (_num(t), txt or d.get('type', 'tool'), ('%.2f' % dia).rstrip('0').rstrip('.'),
                                    d.get('type', ''))


def _is_cutter(d):
    return d.get('type') == 'flat end mill'


SHOP = 'NM Shop Library'          # your own tool library (its numbers are the tools in your rack): listed first
CLASH = '\u26a0 '                  # a label starting with this: its number is a different bit in your library
shop_found = [False]              # the last bits(): a shop library was there (the "Other libraries" tick shows)


def _desc_key(d):
    return ' '.join((d.get('description') or '').lower().split())


def bits(cam, others=False):
    """Flat end mills (compression bits included). With your NM Shop Library (15 Dec 2026, user): its tools first,
    by number (a copy already in this document stands in for its library entry); then this document's other tools;
    the vendor catalogues (every tool T1) only with others=True. A tool whose number is a different bit in your
    library is labelled CLASH + "not your Tn" and cannot be used (Validate). No shop library (another computer):
    this document's tools, then every library, as before."""
    global _lib
    found, labels = [], set()

    def add(t, where, note=''):
        lb = 'T%s %s (%s)%s' % (_num(t), _js(t).get('description') or 'end mill', where, note)
        if lb not in labels:
            labels.add(lb)
            found.append((lb, t))
    doc = []
    try:
        lib = cam.documentToolLibrary
        for i in range(lib.count):
            if _is_cutter(_js(lib.item(i))):
                doc.append(lib.item(i))
    except Exception:
        nm.log('sheet setup: document tools:\n' + traceback.format_exc())
    if _lib is None:
        _lib = []
        try:
            lm = adsk.cam.CAMManager.get().libraryManager.toolLibraries
            for loc in (adsk.cam.LibraryLocations.LocalLibraryLocation, adsk.cam.LibraryLocations.CloudLibraryLocation):
                for url in lm.childAssetURLs(lm.urlByLocation(loc)):
                    try:
                        lib = lm.toolLibraryAtURL(url)
                        for i in range(lib.count):
                            if _is_cutter(_js(lib.item(i))):
                                _lib.append((lib.item(i), url.leafName))
                    except Exception:
                        nm.log('sheet setup: library %s:\n%s' % (url.toString(), traceback.format_exc()))
        except Exception:
            nm.log('sheet setup: libraries:\n' + traceback.format_exc())
    shop = sorted([(t, w) for t, w in _lib if w.startswith(SHOP)], key=lambda x: (x[1] != max(
        w for _, w in _lib if w.startswith(SHOP)), _num(x[0])))
    shop_found[0] = bool(shop)
    if not shop:                                    # as before 15 Dec
        for t in doc:
            add(t, 'this document')
        for t, where in sorted(_lib, key=lambda x: _num(x[0]) == 0):
            add(t, where)
        return found
    mine = {}                                       # number -> (description key, description) of your tool
    for t, _ in shop:
        d = _js(t)
        mine.setdefault(_num(t), (_desc_key(d), (d.get('description') or '').strip()))

    def note(t):
        n, d = _num(t), _js(t)
        if n in mine and mine[n][0] != _desc_key(d):
            return CLASH, ' \u2014 NOT your T%s (%s)' % (n, mine[n][1])
        if n not in mine:
            return '', ' \u2014 not in your library'
        return '', ''
    same = {}                                       # your tool already in this document: use that copy
    for t in doc:
        if note(t) == ('', ''):
            same.setdefault(_num(t), t)
    for t, where in shop:
        n = _num(t)
        if n in same and _desc_key(_js(same[n])) == _desc_key(_js(t)):
            add(same.pop(n), where + ', in this document')
        else:
            add(t, where)
    for t in doc:
        if any(t is u for _, u in found):
            continue
        pre, nt = note(t)
        if pre:
            lb = CLASH + 'T%s %s (this document)%s' % (_num(t), _js(t).get('description') or 'end mill', nt)
            if lb not in labels:
                labels.add(lb)
                found.append((lb, t))
        else:
            add(t, 'this document', nt)
    if others:
        for t, where in _lib:
            if where.startswith(SHOP):
                continue
            pre, nt = note(t)
            lb = pre + 'T%s %s (%s)%s' % (_num(t), _js(t).get('description') or 'end mill', where, nt)
            if lb not in labels:
                labels.add(lb)
                found.append((lb, t))
    return found


def _doc_bit_mm(des):
    """The document bit nmj_bit in mm (None if there is none)."""
    try:
        p = des.userParameters.itemByName('nmj_bit')
        return p.value * 10 if p else None
    except Exception:
        return None


def default_bit(items, last_bit, doc_bit_mm=None):
    """The label to pick: the last one used if it is still there and not a clash; else your compression bit of the
    document bit's size (nmj_bit); else your first compression bit; else the first."""
    labs = [lb for lb, _ in items]
    if last_bit in labs and not last_bit.startswith(CLASH):
        return last_bit
    ok = [(lb, t) for lb, t in items if not lb.startswith(CLASH)]
    comp = [(lb, t) for lb, t in ok if 'ompression' in lb]
    if doc_bit_mm:
        for lb, t in comp:
            try:
                if abs(_dia(t) * 10 - doc_bit_mm) < 0.05:
                    return lb
            except Exception:
                pass
    return (comp or ok or items or [('', None)])[0][0]


def _dia(t):
    d = _js(t)
    return d['geometry']['DC'] * (2.54 if d.get('unit') == 'inches' else 0.1)      # cm


def posts(cam):
    """[(label, path)]: your own posts first (Avid CNC etc.), then Fusion's generic Mach4 post."""
    out = []
    try:
        p = cam.personalPostFolder
        if os.path.isdir(p):
            out += [(f[:-4] + ' (my posts)', os.path.join(p, f)) for f in sorted(os.listdir(p)) if f.endswith('.cps')]
    except Exception:
        nm.log('sheet setup: personal posts:\n' + traceback.format_exc())
    g = os.path.join(cam.genericPostFolder, 'mach4mill.cps')
    if os.path.isfile(g):
        out.append(('Mach4 (Fusion generic)', g))
    return out


# ------------------------------------------------------------------------------------------------- building
def _set(params, name, expr):
    p = params.itemByName(name)
    if p is None:
        raise RuntimeError('Fusion has no "%s" setting any more' % name)
    p.expression = expr


def _try_set(params, items):
    """Sets what this Fusion has of [(name, expression)]; returns the names it does not have (or refused), so one
    renamed setting in another Fusion version is a warning instead of stopping the whole run."""
    miss = []
    for k, v in items:
        try:
            _set(params, k, v)
        except Exception:
            miss.append(k)
    return miss


# Inside corners (user 12 Dec 2026): feed optimization on, mild: 70 % feed for 3 mm into a corner turning >= 45 deg,
# arcs up to 0.6 x the bit count as corners (the dogbones). Not lower: at 15,300 rpm a thinner chip rubs and burns.
# Smoothing off: the joints are exact lines and arcs already; arc fitting could only round the dogbones.
CORNERS = (('useFeedOptimization', 'true'), ('reducedFeedChange', '45 deg'), ('reducedFeedDistance', '3 mm'),
           ('reducedFeedRadius', 'tool_diameter * 0.6'), ('reducedFeedrate', 'tool_feedCutting * 0.7'),
           ('smoothingFilter', 'false'))


def _corners(q, what):
    miss = _try_set(q, CORNERS)
    if miss:
        nm.log('sheet setup: %s: no %s setting (feed optimization / smoothing left at Fusion default)' % (what, miss))
    return not miss


def _face_sel(params, key, faces, pocket, loops=None):
    """Faces as the operation's geometry: pocket selections, or face contours of the loops `loops` (adsk.cam.LoopTypes:
    AllLoops = the default, OnlyOutsideLoops = the outlines, OnlyInsideLoops = the holes, 21 Dec 2026). A face contour
    keeps the tool off the face, so a hole is cut from inside it, an outline from outside: Fusion picks the side."""
    cp = params.itemByName(key).value
    cs = cp.getCurveSelections()
    cs.clear()
    for f in faces:
        if pocket:
            cs.createNewPocketSelection().inputGeometry = [f]
        else:
            fc = cs.createNewFaceContourSelection()
            fc.inputGeometry = [f]
            fc.loopType = adsk.cam.LoopTypes.AllLoops if loops is None else loops
    cp.applyCurveSelections(cs)


def make_setup(cam, job, g, o):
    """One setup with its operations. o: bit, stepdown, gstep, tabs, names, vbit, depth (Tools / expressions)."""
    name = setup_name(job, g)
    PLANS[name] = {'names': None, 'tabs': None, 'offcut': None, 'unheld': [], 'slugs': None, 'tips': []}
    for s in [s for s in cam.setups if s.name == name]:
        s.deleteMe()                            # made by an earlier run
    for sk_name in (TAB_SKETCH + name, TAB_SKETCH + name + TIP_SKETCH, TAB_SKETCH + name + INSIDE_SKETCH,
                    OFFCUT_SKETCH + name):
        try:
            drop_sketch(sk_name)                # its tab points / offcut line too (made again below when ticked)
        except Exception:
            nm.log('sheet setup: old sketch %s not deleted:\n%s' % (sk_name, traceback.format_exc()))
    si = cam.setups.createInput(adsk.cam.OperationTypes.MillingOperation)
    si.models = g['boards']
    si.name = name
    if g['stock']:
        si.stockSolids = [g['stock']]
    s = cam.setups.add(si)
    if s.name != name:
        s.name = name
    P = s.parameters
    if g['stock']:
        _set(P, 'job_stockMode', "'solid'")
    else:
        _set(P, 'job_stockMode', "'default'")
        _set(P, 'job_stockOffsetMode', "'keep'")
    _set(P, 'wcs_origin_mode', "'stockPoint'")
    _set(P, 'wcs_origin_boxPoint', "'bottom 1'")        # the stock box's front-left-bottom corner (min X, min Y, min Z)
    _set(P, 'job_workOffset', '1')              # G54 (another number once sent the bit into the spoilboard)
    # the zero in the program comment too (21 Dec 2026): a post made by hand in Fusion then may carry it (whether
    # the Avid post prints it is not known); a missing setting is only logged
    if _try_set(P, (('job_programComment', "'%s'" % PROGRAM_COMMENT),)):
        nm.log('sheet setup: no job_programComment setting in this Fusion')
    bit = o['bit']
    made = []
    if o['names'] and o.get('vbit') is not None:
        import nm_trace
        op, n, ch, skipped = nm_trace.make(s, o['vbit'], o['depth'], sheet_ok=False)    # boards only, never a sheet
        made.append('Part names: %d (%d left out)' % (n if op else 0, skipped))
        if not op and _hidden_names(g):     # nothing engraved because the name wires are hidden (not: no names)
            made.append('! Part names: none to engrave. Only visible "<board> name" wires are cut: show the Flat '
                        'component (eye in the browser) and run again, or untick Names')
        PLANS[name]['names'] = n if op else 0
    # grooves / dados: one op per floor height; floors as wide as the bit get a slot
    dia = _dia(bit)
    by = {}
    for b in g['boards']:
        for f in floors(b):
            w = _narrow(f)
            if w < dia - EPS:
                continue                        # reported by check()
            kind = 'slot' if w < dia + 0.025 else 'pocket2d'
            by.setdefault((kind, round(f.boundingBox.minPoint.z * 10, 2)), []).append(f)
    for (kind, z), fs in sorted(by.items(), key=lambda x: (-x[0][1], x[0][0])):
        oi = s.operations.createInput(kind)
        oi.tool = bit
        oi.displayName = '%s at %s mm' % ('Grooves (slot)' if kind == 'slot' else 'Grooves and dados', ('%.2f' % z).rstrip('0').rstrip('.'))
        op = s.operations.add(oi)
        q = op.parameters
        _face_sel(q, 'pockets', fs, True)
        _set(q, 'useStockToLeave', 'false')     # Fusion's pocket default leaves 0.5 mm
        if kind == 'pocket2d':
            _set(q, 'pockets_detectOpenPockets', 'true')   # closed mode cut into a wall in a test
        _set(q, 'doMultipleDepths', 'true')
        _set(q, 'maximumStepdown', o['gstep'])
        _corners(q, op.name)
        made.append('%s: %d floor%s' % (op.name, len(fs), '' if len(fs) == 1 else 's'))
    # scooped lid pulls (3D dish): their own 3D pass, same bit, before the through cut (the board is still held)
    sc = [(b, fs) for b, fs in ((b, scoops(b)) for b in g['boards']) if fs]
    if sc:
        scoop_op(s, bit, sc, made)
    # through cut: the bottom outline of every board, holes included. No ramp: Fusion's 2D contour ramp runs a whole
    # lap per depth whatever the ramp angle (tested 8 Dec 2026: 2 / 5 deg / default gave the same path, ~6 laps for 3
    # depths); the bit plunges at the lead-in in the waste instead (a mortise compression bit is made to plunge)
    outs = [(i, f) for i, f in enumerate(bottom_face(b) for b in g['boards']) if f]
    if outs:
        # with tabs: planned first, so boards that need finger-tip tabs (narrower: Fusion has one tab width per
        # operation) get their own through cut right after the main one; every other board keeps 8 mm tabs
        import nm_tabs as nt
        plans = plan_tabs(g, o) if o['tabs'] else {}
        tip = [(i, f) for i, f in outs if (plans.get(i) or {}).get('r') and plans[i]['r']['tab_w'] < nt.TAB_W_MM]
        main = [(i, f) for i, f in outs if i not in {j for j, _ in tip}]
        PLANS[name]['tips'] = [g['boards'][i].name for i, _ in tip]     # the job sheet marks them (22 Dec 2026)
        cuts = [('Through cut', main, nt.TAB_W_MM, TAB_SKETCH + name)] if main else []
        if tip:
            cuts.append((TIP_OP if main else 'Through cut', tip, nt.TAB_W_TIP_MM, TAB_SKETCH + name + TIP_SKETCH))
        # holes and cut-outs (21 Dec 2026): their own through cut before the outlines ("Holes first"), the slugs'
        # tabs in its sketch; else in the outline's operation as before (AllLoops), their tabs in that one's sketch
        first_holes = bool(o.get('holesfirst', True))
        slugs = plan_slugs(g, o) if o['tabs'] else []
        hf = hole_faces(g, dia)
        nh = sum(1 for f in hf for lp in f.loops if not lp.isOuter and _loop_size(lp) >= dia - EPS)
        holes_txt = '%d hole%s in %d board%s' % (nh, '' if nh == 1 else 's', len(hf), '' if len(hf) == 1 else 's')
        first = None
        if first_holes and hf:
            q = _through_op(s, bit, hf, o, INSIDE_OP, made, loops=adsk.cam.LoopTypes.OnlyInsideLoops)
            first = q
            if o['tabs']:
                made += tabs(q, g, o, name, 0, plans=[], sketch=TAB_SKETCH + name + INSIDE_SKETCH, title=INSIDE_OP,
                             slugs=slugs, what=holes_txt + ', before the outlines')
            else:
                made.append('%s: %s, before the outlines' % (INSIDE_OP, holes_txt))
        own = {}                                # holes not first: each cut-out goes with its board's outline
        if not first_holes:
            for p in slugs:
                own.setdefault(p['board'], []).append(p)
        for title, part, width, sk_name in cuts:
            q = _through_op(s, bit, [f for _, f in part], o, title, made,
                            loops=adsk.cam.LoopTypes.OnlyOutsideLoops if first_holes else None)
            first = first or q
            if o['tabs']:
                bnames = {g['boards'][i].name for i, _ in part}
                made += tabs(q, g, o, name, len(part), plans=[plans[i] for i, _ in part if i in plans], width=width,
                             sketch=sk_name, title=title,
                             slugs=[p for b_ in bnames for p in own.get(b_, [])])
            else:
                made.append('Through cut: %d board%s' % (len(part), '' if len(part) == 1 else 's'))
        mn, ns = slug_opts(o)
        if o['tabs'] and slugs and not ns:
            made.append('! Cut-outs: %d bigger than %g mm get no tabs ("Tabs per cut-out" is 0): they come loose in '
                        'the last pass; take them out before it' % (len(slugs), mn))
        elif o['tabs'] and slugs:
            made.append('Cut-outs held: %d of %d bigger than %g mm (%d tab%s each)'
                        % (sum(1 for p in slugs if 'err' not in p and not p['r']['held']), len(slugs), mn, ns,
                           '' if ns == 1 else 's'))
        if not first_holes and hf:
            made.append('! Holes first is off: %s are cut with their board\'s outline, maybe after it' % holes_txt)
        if o.get('offcut'):
            made += offcut(s, first, g, o, name)    # last: after every board is cut free
    remember(s, o)
    return s, made


def _through_op(s, bit, faces, o, title, made, loops=None):
    """A through cut (2D contour) on these bottom faces (loops: which of their loops, _face_sel): down to Z0, the
    step, no ramp, the small lead-in, the inside corner feed. Notes go in made. Returns its parameters."""
    oi = s.operations.createInput('contour2d')
    oi.tool = bit
    oi.displayName = title
    op = s.operations.add(oi)
    q = op.parameters
    _face_sel(q, 'contours', faces, False, loops)
    miss = _try_set(q, (('bottomHeight_mode', "'from stock bottom'"), ('bottomHeight_offset', '0 in'),
                        ('doMultipleDepths', 'true'), ('maximumStepdown', o['stepdown']),
                        ('use_tool_stepdown', 'false'), ('useEvenStepdowns', 'false'), ('doRamp', 'false'),
                        ('entry_distance', '0 mm'), ('entry_radius', '0.5 mm')))   # plunge 0.5 mm out: clear of the board and of a neighbour 8 mm away
    note = 'Inside corners: 70 % feed for 3 mm (feed optimization), smoothing off'
    if _corners(q, title) and note not in made:
        made.append(note)
    if miss:
        made.append('! %s: this Fusion has no %s setting: left at its default. Check the depth (down to Z0, '
                    'the spoilboard top) and the passes in Simulate' % (title, ', '.join('"%s"' % k for k in miss)))
    return q


# ------------------------------------------------------------------------------------------------- offcut line
def _gap_cm(o):
    """The offcut gap from o['ogap'] ('20 mm', as Execute passes it) in cm."""
    v = str(o.get('ogap') or DEFAULTS['ogap']).split()
    return float(v[0]) * {'mm': 0.1, 'cm': 1.0, 'in': 2.54}.get(v[1] if len(v) > 1 else 'mm', 0.1)


def offcut_plan(g, dia, gap):
    """Where the offcut line goes (all in cm, model space; dia = the bit, gap = board edge to the bit's near edge).
    The sheet's long axis; the end of it with the most stock left past the boards; the line's centre at the farthest
    board's extent + gap + bit radius (the bodies lie flat with straight sides, so their bounding box reaches exactly
    as far as the board does along the axis). Returns {'skip': reason} or the plan."""
    if not g.get('stock'):
        return {'skip': 'no sheet stock (the boards are their own stock): nothing to cut off'}
    if not g['boards']:
        return {'skip': 'no boards'}
    sb = g['stock'].boundingBox
    lo_ = lambda bb, k: getattr(bb.minPoint, k)
    hi_ = lambda bb, k: getattr(bb.maxPoint, k)
    span = {a: hi_(sb, a) - lo_(sb, a) for a in 'xy'}
    long_ = 'x' if span['x'] >= span['y'] else 'y'
    bbs = [b.boundingBox for b in g['boards']]
    r = dia / 2
    need = dia + OFFCUT_MIN - EPS

    def cand(k, up):
        """The line along axis k at its + (up) or - end: (k, up, c, rest, area of the leftover)."""
        lo, hi = min(lo_(bb, k) for bb in bbs), max(hi_(bb, k) for bb in bbs)
        c = hi + gap + r if up else lo - gap - r
        rest = hi_(sb, k) - (c + r) if up else (c - r) - lo_(sb, k)
        return k, up, c, rest, rest * span['y' if k == 'x' else 'x']

    # today's choice: the long axis, the end with the most stock left (ties: the + end)
    lo0, hi0 = min(lo_(bb, long_) for bb in bbs), max(hi_(bb, long_) for bb in bbs)
    first = cand(long_, hi_(sb, long_) - hi0 >= lo0 - lo_(sb, long_))
    # 15 Dec 2026 (live run, a 16.5 x 16.5 in square piece): the tie went to X with only 10-23.5 mm left past the
    # boards ("none") while 83.7 mm was left along Y. Kept when the piece is clearly longer one way and it works;
    # else both axes and both ends are tried and the one leaving the most stock (area) wins (ties: long axis, + end)
    if not (max(span.values()) > OFFCUT_SQUARE * min(span.values()) and first[3] >= need):
        order = [first] + [cand(k, up) for k in (long_, 'y' if long_ == 'x' else 'x') for up in (True, False)]
        ok_ = [c_ for c_ in order if c_[3] >= need]
        first = max(ok_, key=lambda c_: c_[4]) if ok_ else max(order, key=lambda c_: c_[3])
    k, up, c, rest, _a = first
    j = 'y' if k == 'x' else 'x'
    if rest < need:
        return {'skip': 'only %s mm of sheet would be left past the cut (%s mm gap + the bit), less than the bit + %s mm'
                        % (_mm(max(rest, 0.0)), _mm(gap), _mm(OFFCUT_MIN)), 'short': True}
    return {'axis': k, 'across': j, 'c': c, 'up': up, 'r': r, 'gap': gap, 'rest': rest,
            'width': hi_(sb, j) - lo_(sb, j), 'from': lo_(sb, j) - r - OFFCUT_AIR, 'to': hi_(sb, j) + r + OFFCUT_AIR,
            'z': lo_(sb, 'z'), 'k0': lo_(sb, k), 'k1': hi_(sb, k), 'j0': lo_(sb, j)}


def _len_cm(v, default):
    """'650 mm' / '65 cm' / '25 in' (as Execute passes it) in cm."""
    v = str(v or default).split()
    return float(v[0]) * {'mm': 0.1, 'cm': 1.0, 'in': 2.54}.get(v[1] if len(v) > 1 else 'mm', 0.1)


def split_plan(pl, piece):
    """The split lines across the offcut (cm, model space): the offcut's width cut into n even pieces, each no wider
    than piece (but never narrower than SPLIT_MIN: then fewer, a bit wider). Each line runs along the offcut line's
    axis, from the air past the sheet end ('from': bit radius + OFFCUT_AIR beyond it) to the offcut line's centre
    ('to'), so the cut enters in the air and its end meets the offcut cut. Returns {'skip': reason} or the plan."""
    W = pl['width']
    n = max(1, int(math.ceil(W / piece - 1e-9)))
    while n > 1 and W / n < SPLIT_MIN - EPS:
        n -= 1
    if n == 1:
        return {'skip': 'the offcut is %s mm wide, not wider than Max piece %s mm' % (_mm(W), _mm(piece))}
    w = W / n
    end = pl['k1'] + pl['r'] + OFFCUT_AIR if pl['up'] else pl['k0'] - pl['r'] - OFFCUT_AIR
    return {'n': n, 'w': w, 'at': [pl['j0'] + i * w for i in range(1, n)], 'from': end, 'to': pl['c'],
            'piece': piece, 'depth': pl['rest']}


def split_text(pl, sp):
    """'Offcut splits: 1 line at Y = 609.5 mm: 2 pieces of 609.5 x 475 mm, cut before the offcut line'."""
    j = pl['across'].upper()
    at = ', '.join('%.1f' % ((a - pl['j0']) * 10) for a in sp['at'])
    return 'Offcut splits: %d line%s at %s = %s mm: %d pieces of %s x %s mm (centre to centre), cut before the offcut line' % (
        len(sp['at']), '' if len(sp['at']) == 1 else 's', j, at, sp['n'], _mm(sp['w']), _mm(sp['depth']))


def offcut_text(pl):
    """'Offcut line: X = 812.0 mm, 20 mm past the last board; offcut 400 x 1220 mm' (X in the setup: from the stock's
    front-left corner, as the G-code)."""
    return 'Offcut line: %s = %.1f mm, %s mm past the last board; offcut %s x %s mm' % (
        pl['axis'].upper(), (pl['c'] - pl['k0']) * 10, _mm(pl['gap']), _mm(pl['rest']), _mm(pl['width']))


def _line_dist(ln, b, pl):
    """Smallest distance (cm) from the offcut line to board b: Fusion's measure on the real geometry; the bounding
    box along the axis when Fusion cannot measure."""
    try:
        return adsk.core.Application.get().measureManager.measureMinimumDistance(ln, b).value
    except Exception:
        nm.log('sheet setup: offcut distance to %s:\n%s' % (b.name, traceback.format_exc()))
        bb = b.boundingBox
        k = pl['axis']
        return max(pl['c'] - getattr(bb.maxPoint, k), getattr(bb.minPoint, k) - pl['c'])


def offcut(s, through, g, o, setup):
    """The offcut line as the setup's last operation: a 2D contour on one open sketch line, tool centre on the line
    (compensation off), no lead-in / lead-out, no tabs, the through cut's depths and passes. Report lines."""
    PLANS.setdefault(setup, {})['offcut'] = None
    dia = _dia(o['bit'])
    pl = offcut_plan(g, dia, _gap_cm(o))
    if 'skip' in pl:        # ticked but no room for it: a warning ('! '); no sheet stock / no boards: plain
        return [('! ' if pl.get('short') else '') + 'Offcut line: none, ' + pl['skip']]
    k, j = pl['axis'], pl['across']
    pt = lambda a, b_: adsk.core.Point3D.create(*([a, b_] if k == 'x' else [b_, a]), pl['z'])
    root = drop_sketch(OFFCUT_SKETCH + setup)
    sk = root.sketches.add(root.xYConstructionPlane)
    sk.name = OFFCUT_SKETCH + setup
    ln = sk.sketchCurves.sketchLines.addByTwoPoints(sk.modelToSketchSpace(pt(pl['c'], pl['from'])),
                                                     sk.modelToSketchSpace(pt(pl['c'], pl['to'])))
    # check (a): the line's centre is at least gap + bit radius from every board (real geometry)
    need = pl['gap'] + pl['r'] - 0.005
    near = [(b.name, d) for b, d in ((b, _line_dist(ln, b, pl)) for b in g['boards']) if d < need]
    # the through cut's depths and passes, as it has them now (tabs on: its thin last pass too)
    same = [(n, through.itemByName(n).expression) for n in (
        'topHeight_mode', 'topHeight_offset', 'bottomHeight_mode', 'bottomHeight_offset', 'doMultipleDepths',
        'maximumStepdown', 'use_tool_stepdown', 'useEvenStepdowns', 'numberOfFinishingStepdowns', 'finishingStepdown')
        if through.itemByName(n) is not None]
    plain = same + [('compensationType', "'off'"), ('doLeadIn', 'false'), ('doLeadOut', 'false'), ('doRamp', 'false'),
                    ('group_tabs', 'false')]

    def line_op(name, lines):
        oi = s.operations.createInput('contour2d')
        oi.tool = o['bit']
        oi.displayName = name
        op = s.operations.add(oi)
        q = op.parameters
        cp = q.itemByName('contours').value
        cs = cp.getCurveSelections()
        cs.clear()
        for ln_ in lines:                       # one chain per line: each open line cut on its own
            cs.createNewChainSelection().inputGeometry = [ln_]
        cp.applyCurveSelections(cs)
        return _try_set(q, plain)

    # the splits first (in creation order = cutting order): the leftover is still held by the sheet while they cut
    sp, miss = None, []
    out = [offcut_text(pl)]
    if o.get('osplit'):
        sp = split_plan(pl, _len_cm(o.get('opiece'), DEFAULTS['opiece']))
        if 'skip' in sp:
            out.append('Offcut splits: none, ' + sp['skip'])
            sp = None
        else:
            # drawn from the air end to the offcut line: Fusion starts an open line at its first point (proven in the
            # posted-file check: every split plunge must be in the air)
            sl = [sk.sketchCurves.sketchLines.addByTwoPoints(sk.modelToSketchSpace(pt(sp['from'], a)),
                                                             sk.modelToSketchSpace(pt(sp['to'], a))) for a in sp['at']]
            miss += line_op('Offcut splits', sl)
            out.append(split_text(pl, sp))
    miss += [m for m in line_op('Offcut line', [ln]) if m not in miss]
    ok = not near and not miss
    if miss:
        out.append('! Offcut line: this Fusion has no %s setting: not posted. Untick Offcut, or check the line in '
                   'Simulate and post by hand' % ', '.join('"%s"' % m for m in miss))
    for n, d in near:
        out.append('! Offcut line: its centre is only %s mm from %s, it needs %s mm (%s mm gap + %s mm bit radius): '
                   'not posted' % (_mm(d), n, _mm(pl['gap'] + pl['r']), _mm(pl['gap']), _mm(pl['r'])))
    PLANS[setup]['offcut'] = dict(pl, ok=ok, split=sp)
    return out


# ------------------------------------------------------------------------------------------------- tabs
def board_outline(b):
    """(pieces, z): the board's bottom outline for nm_tabs, in mm: the outer loop of its bottom face, straight edges
    exactly, curves as short polylines (they never get a tab), and the bottom's Z in cm. None: no flat bottom."""
    f = bottom_face(b)
    lp = next((l for l in f.loops if l.isOuter), None) if f else None
    if lp is None:
        return None
    return _loop_pieces(b, lp), f.boundingBox.minPoint.z


def _loop_pieces(b, lp):
    """One loop of a board's face as nm_tabs pieces in mm (model space): straight edges exactly, curves as short
    polylines. Raises ValueError when an edge cannot be read (board_outline; the cut-outs too, 21 Dec 2026)."""
    raw = []
    for e in lp.edges:
        a, c = e.startVertex.geometry, e.endVertex.geometry      # the vertices are in the model's space (proven)
        if isinstance(e.geometry, adsk.core.Line3D):
            raw.append(('L', [a, c]))
            continue
        ev = e.evaluator
        ok, p0, p1 = ev.getParameterExtents()
        ok2, pts = ev.getStrokes(p0, p1, 0.005) if ok else (False, [])
        if not ok2 or len(pts) < 2:
            raise ValueError('could not read an edge of its outline')
        # a curve's strokes can come in the component's own space: then (only this piece) to the model's, by its
        # own end points; a piece already in place is never moved twice
        pts = list(pts)
        if not _ends_at(pts, a, c) and b.assemblyContext:
            m = b.assemblyContext.transform2
            moved = []
            for p in pts:
                p = p.copy()
                p.transformBy(m)
                moved.append(p)
            pts = moved
        if not _ends_at(pts, a, c):
            raise ValueError('could not read a curved edge of its outline where it lies')
        raw.append(('C', pts))
    return [(k, [(p.x * 10, p.y * 10) for p in ps]) for k, ps in raw]


def _ends_at(pts, a, c, tol=1e-4):
    """The polyline pts runs from a to c (either way round), in cm."""
    d = lambda p, q: math.sqrt((p.x - q.x) ** 2 + (p.y - q.y) ** 2 + (p.z - q.z) ** 2)
    s, e = pts[0], pts[-1]
    return (d(s, a) < tol and d(e, c) < tol) or (d(s, c) < tol and d(e, a) < tol)


def drop_sketch(name):
    """Deletes the sketches called `name` (the tab points of an earlier run); returns the root component."""
    root = _des().rootComponent
    for sk in [sk for sk in root.sketches if sk.name == name]:
        sk.deleteMe()
    return root


def _tab_sketch(name, pts):
    """A sketch `name` on the root XY plane with a point at every (x, y, z) in cm (model space); an older one of
    that name (an earlier run) goes first. Returns (sketch, [SketchPoint])."""
    root = drop_sketch(name)
    sk = root.sketches.add(root.xYConstructionPlane)
    sk.name = name
    sk.isComputeDeferred = True
    try:
        out = [sk.sketchPoints.add(sk.modelToSketchSpace(adsk.core.Point3D.create(x, y, z))) for x, y, z in pts]
    finally:
        sk.isComputeDeferred = False
    return sk, out


def _clear_mm(o):
    """The bit's own diameter (mm): keeps a tab clear of corners and walls."""
    import nm_tabs as nt
    try:
        return _dia(o['bit']) * 10
    except Exception:
        return nt.BIT_MM


def plan_tabs(g, o):
    """nm_tabs' plan for each board of the group (reads the outlines, changes nothing): {board index: {'name', 'z',
    'pieces', 'r': plan} or {'name', 'err'}}; boards without a flat bottom are left out (check() reports them)."""
    import nm_tabs as nt
    clear, out = _clear_mm(o), {}
    for i, b in enumerate(g['boards']):
        try:
            ol = board_outline(b)
            if ol is None:
                continue
            pieces, z = ol
            out[i] = {'name': b.name, 'z': z, 'pieces': pieces,
                      'r': nt.plan(pieces, clear, dens=o.get('tabn', 'Normal'), space=space_mm(o))}
        except Exception as e:
            nm.log('sheet setup: tabs on %s:\n%s' % (b.name, traceback.format_exc()))
            out[i] = {'name': b.name, 'err': e}
    return out


def _len_mm(v, default):
    """'50 mm' / '5 cm' / '2 in' or a number (mm) -> mm (the dialog passes '%g mm')."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return _len_cm(v, default) * 10


def slug_opts(o):
    """(least slug size mm, tabs per cut-out) from o (dialog values, else the nm_tabs defaults)."""
    import nm_tabs as nt
    try:
        n = max(0, int(o.get('slugtabs', nt.SLUG_TABS)))
    except (TypeError, ValueError):
        n = nt.SLUG_TABS
    return _len_mm(o.get('slugmin'), '%g mm' % nt.SLUG_MM), n


def space_mm(o):
    """The least tab spacing (mm) from o['tabgap'] (the dialog's "Least tab spacing"); None = nm_tabs' own default."""
    v = o.get('tabgap')
    if v in (None, ''):
        return None
    try:
        return _len_mm(v, '0 mm')
    except Exception:
        return None


def hole_faces(g, dia):
    """The bottom faces of the group's boards with at least one hole the bit can cut (21 Dec 2026: only those go in the
    inside through cut; a face whose holes are all smaller than the bit would leave Fusion an empty operation)."""
    out = []
    for b in g['boards']:
        f = bottom_face(b)
        if f and any(not lp.isOuter and _loop_size(lp) >= dia - EPS for lp in f.loops):
            out.append(f)
    return out


def plan_slugs(g, o):
    """nm_tabs.slug_plan for every hole of the group's boards whose slug is big ("Tab cut-outs bigger than", both
    ways), 21 Dec 2026: [{'name': '<board> cut-out 1 (142 x 93 mm)', 'z', 'pieces', 'r': plan, 'pt': (x, y) mm well
    inside the hole, 'board'}] or {'name', 'err', 'board'} when its edges could not be read. Reads only."""
    import nm_tabs as nt
    clear = _clear_mm(o)
    mn, n = slug_opts(o)
    out = []
    for b in g['boards']:
        f = bottom_face(b)
        if f is None:
            continue
        k = 0
        for lp in f.loops:
            if lp.isOuter:
                continue
            try:
                pieces = _loop_pieces(b, lp)
                r = nt.slug_plan(pieces, clear, n, mn)
            except Exception as e:
                nm.log('sheet setup: cut-out in %s:\n%s' % (b.name, traceback.format_exc()))
                if _loop_size(lp) * 10 >= mn - 1e-6:
                    k += 1
                    out.append({'name': '%s cut-out %d' % (b.name, k), 'err': e, 'board': b.name})
                continue
            if not r['big']:
                continue
            k += 1
            W, H = r['size']
            out.append({'name': '%s cut-out %d (%.0f x %.0f mm)' % (b.name, k, W, H), 'z': f.boundingBox.minPoint.z,
                        'pieces': pieces, 'r': r, 'pt': nt.inside_point(pieces), 'board': b.name})
    return out


def _slug_parts(slugs, setup, n_want):
    """Sketch points (cm), plan entries for the read-back, warnings and boards not held for the cut-outs' tabs.
    A cut-out that cannot be held while tabs are asked for (n_want > 0) goes in PLANS[setup]['unheld'] (no G-code
    unless Hold-down); n_want 0 (the user's choice): a warning only."""
    pts, plan, warns, bad = [], [], [], []
    for p in slugs:
        if 'err' in p:
            warns.append('%s: no tabs: %s' % (p['name'], p['err']))
            if n_want:
                bad.append((p['name'], 'no tabs (its edge could not be read)'))
            continue
        r = p['r']
        pts += [(x / 10, y / 10, p['z']) for x, y in r['tabs']]
        plan.append({'name': p['name'], 'pt': p['pt'], 'tabs': len(r['tabs'])})
        warns += ['%s: %s' % (p['name'], w) for w in r['warnings']]
        if n_want and r['held']:
            bad.append((p['name'], r['held']))
    PLANS.setdefault(setup, {})['slugs'] = (PLANS[setup].get('slugs') or []) + plan
    _unheld(setup, bad)
    return pts, warns


def _store_tabs(setup, plan):
    """PLANS[setup]['tabs'] for the read-back: a second through cut adds its boards to the first one's list."""
    cur = PLANS.setdefault(setup, {}).get('tabs')
    if isinstance(cur, list) and isinstance(plan, list):
        cur.extend(plan)
    else:
        PLANS[setup]['tabs'] = plan


def _unheld(setup, names_why):
    """Boards that will not be held by tabs: [(name, why)] (posting stops for them unless Hold-down is ticked)."""
    PLANS.setdefault(setup, {}).setdefault('unheld', []).extend(names_why)


def tabs(q, g, o, setup, n_out, plans=None, width=None, sketch=None, title='Through cut', slugs=(), what=None):
    """Smart tabs on the through cut q (its parameters): nm_tabs picks the spots per board (plans: plan_tabs() of
    the boards of this cut; None = all boards of g), a sketch point marks each one, and the contour gets exactly
    those (tab count 0 + manual tabs), width wide (default nm_tabs.TAB_W_MM). An older Fusion without manual tabs:
    the old tabs by distance, with a warning. Boards left without a hold (no tab, one, all on one edge) go in
    PLANS[setup]['unheld']. slugs: plan_slugs() entries whose tab points go in the same sketch (the inside through
    cut, or the outline's own when holes are not cut first; 21 Dec 2026); what: the count text instead of "n boards".
    Returns the summary lines (warnings start with '! ')."""
    import nm_tabs as nt
    if plans is None:
        plans = list(plan_tabs(g, o).values())
    width = width or nt.TAB_W_MM
    sketch = sketch or TAB_SKETCH + setup
    nb = what or '%d board%s' % (n_out, '' if n_out == 1 else 's')
    n_want = slug_opts(o)[1]
    fin = 'last pass ' + LAST_PASS.replace(' in', '"')
    miss = _try_set(q, (('group_tabs', 'true'), ('tabShape', "'rectangular'"), ('tabWidth', '%g mm' % width),
                        ('tabHeight', '%g mm' % nt.TAB_H_MM)))
    if miss:                                        # no tabs of the right size can be set: none, said loudly
        _try_set(q, (('group_tabs', 'false'),))
        _store_tabs(setup, 'off')
        _unheld(setup, [(p['name'], 'no tabs (this Fusion cannot set them)') for p in plans] +
                [(p['name'], 'no tabs (this Fusion cannot set them)') for p in slugs if n_want])
        return ['%s: %s, no tabs' % (title, nb),
                '! Tabs not set: this Fusion has no %s setting. No tabs: hold the parts down another way'
                % ', '.join('"%s"' % k for k in miss)]
    lmiss = _try_set(q, (('numberOfFinishingStepdowns', '1'), ('finishingStepdown', LAST_PASS),
                         ('useEvenStepdowns', 'false')))
    if lmiss:
        fin = 'no thin last pass'
    pts, warns, plan, notes, bad = [], [], [], [], []
    for p in plans:
        if 'err' in p:
            warns.append('%s: no tabs: %s' % (p['name'], p['err']))
            plan.append({'name': p['name'], 'pt': None, 'tabs': 0})      # its outline unread: found by elimination
            bad.append((p['name'], 'no tabs (its outline could not be read)'))
            continue
        r, z = p['r'], p['z']
        pts += [(x / 10, y / 10, z) for x, y in r['tabs']]
        warns += ['%s: %s' % (p['name'], w) for w in r['warnings']]
        if r.get('note'):
            notes.append('%s: %s' % (p['name'], r['note']))
        if r.get('held'):
            bad.append((p['name'], r['held']))
        plan.append({'name': p['name'], 'pt': p['pieces'][0][1][0], 'tabs': len(r['tabs'])})   # a point on its edge, mm
    _unheld(setup, bad)
    n_board_pts = len(pts)
    if slugs:
        spts, swarn = _slug_parts(slugs, setup, n_want)
        pts += spts
        warns += swarn
    if lmiss:
        warns.insert(0, '%s: this Fusion has no %s setting: no thin last pass, check the passes in Simulate'
                     % (title, ', '.join('"%s"' % k for k in lmiss)))
    high = '1/8" high' if abs(nt.TAB_H_MM - 3.2) < 0.05 else '%g mm high' % nt.TAB_H_MM
    if not pts:                                     # no board has a straight edge for one: no tabs at all, said so
        _try_set(q, (('group_tabs', 'false'),))
        _store_tabs(setup, plan)                    # every board 0: the file must show none
        if not plans:                               # the inside through cut: no cut-out got a tab
            return ['%s: %s, no tabs%s' % (title, nb, '' if not slugs else ', ' + fin)] + ['! ' + w for w in warns]
        return ['%s: %s, no tabs, %s' % (title, nb, fin),
                '! No board got a tab (see below): hold the parts down another way'] + ['! ' + w for w in warns]
    sk = None
    try:
        sk, sps = _tab_sketch(sketch, pts)
        _set(q, 'tabPositioning', "'tabCount'")
        _set(q, 'tabsPerContour', '0')              # no tabs of Fusion's own: only the ones placed here
        tp = q.itemByName('tabPositions')
        if tp is None:
            raise RuntimeError('Fusion has no "tabPositions" setting')
        tp.value.value = sps
    except Exception:
        nm.log('sheet setup: manual tabs not set, tabs by distance instead:\n' + traceback.format_exc())
        try:
            if sk is not None and sk.isValid:
                sk.deleteMe()
        except Exception:
            pass
        if _try_set(q, (('tabPositioning', "'distance'"), ('tabDistance', '200 mm'))):
            _try_set(q, (('group_tabs', 'false'),))
            _store_tabs(setup, 'off')
            _unheld(setup, [(p['name'], 'no tabs (this Fusion cannot set them)') for p in plans
                            if (p['name'], 'no tabs (its outline could not be read)') not in bad] +
                    [(p['name'], 'no tabs (this Fusion cannot set them)') for p in slugs if n_want and 'err' not in p])
            return ['%s: %s, no tabs, %s' % (title, nb, fin),
                    '! Tabs not set: this Fusion takes neither manual tabs nor tabs by distance. No tabs: hold the '
                    'parts down another way']
        return ['%s: %s, tabs every 200 mm (old way), %s, %s' % (title, nb, high, fin),
                '! Smart tabs could not be set in this Fusion (no manual tabs): the tabs are by distance and can land '
                'in finger notches or corners. Check every tab in Simulate before cutting.']
    _store_tabs(setup, plan)                        # what the posted file must show (tabs_check)
    dens = o.get('tabn', 'Normal')
    gap = nt.min_gap(dens, space_mm(o))
    dens = ('' if dens == 'Normal' else '%s: 1 per %g mm, ' % (dens, nt.density(dens)[0])) + \
        ('at least %g mm apart, ' % gap if gap else '')
    wide = '' if abs(width - nt.TAB_W_MM) < 1e-6 else '%g mm wide, ' % width
    sl = ''
    if slugs:
        ns = sum(1 for p in slugs if 'err' not in p and p['r']['tabs'])
        sl = ', %d cut-out%s held by %d tabs' % (ns, '' if ns == 1 else 's', len(pts) - n_board_pts)
    if not plans:                                   # the inside through cut: its cut-outs' tabs only
        return ['%s: %s%s (%s, %s)' % (title, nb, sl, high, fin)] + notes + ['! ' + w for w in warns]
    return ['%s: %s, %d tabs (smart, %s%s%s, %s)%s' % (title, nb, n_board_pts, dens, wide, high, fin, sl)] + notes + \
        ['! ' + w for w in warns]


# ------------------------------------------------------------------------------------------------- stored plan
def _param_text(q, k):
    p = q.itemByName(k)
    if p is None:
        return None
    try:
        return p.expression
    except Exception:
        return None


def fingerprint(s):
    """A short hash of what NM Sheet Setup set in the setup: per operation its name, strategy, tool number, FP_KEYS,
    how many geometry selections it has and its tab points (count and where, 0.1 mm). Taking tabs off or adding them
    in a contour, moving a tab point, adding or deleting an operation, changing a depth or a feed: all change it
    (21 Dec 2026). Anything unreadable counts as None (never raises)."""
    import hashlib
    rows = []
    for op in s.operations:
        row = []
        try:
            q = op.parameters
            row = [op.name, op.strategy, _num(op.tool)] + [_param_text(q, k) for k in FP_KEYS]
            for key in ('contours', 'pockets', 'machiningBoundarySel'):
                p = q.itemByName(key)
                if p is not None:
                    try:
                        row.append((key, p.value.getCurveSelections().count))
                    except Exception:
                        row.append((key, None))
            tp = q.itemByName('tabPositions')
            if tp is not None:
                try:
                    ents = list(tp.value.value)
                    spots = []
                    for e in ents:
                        g = getattr(e, 'worldGeometry', None) or getattr(e, 'geometry', None)
                        spots.append((round(g.x * 10, 1), round(g.y * 10, 1)) if g is not None and hasattr(g, 'x')
                                     else getattr(e, 'objectType', '?'))
                    row.append(('tabs', len(ents), sorted(spots, key=str)))
                except Exception:
                    row.append(('tabs', None))
        except Exception:
            row.append('?')
        rows.append(row)
    return hashlib.sha1(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _attr(s, key):
    try:
        a = s.attributes.itemByName(ATTR, key)
        return a.value if a else None
    except Exception:
        return None


def _set_attr(s, key, value):
    try:
        a = s.attributes.itemByName(ATTR, key)
        if a:
            a.value = value
        else:
            s.attributes.add(ATTR, key, value)
        return True
    except Exception:
        nm.log('sheet setup: attribute %s not stored:\n%s' % (key, traceback.format_exc()))
        return False


def stored(s):
    """What remember() stored on the setup: {'tabs', 'slugs', 'names', 'offcut', 'o': {...}} or {} (made before 21 Dec
    2026, or unreadable)."""
    try:
        v = _attr(s, 'plan')
        return json.loads(v) if v else {}
    except Exception:
        return {}


def notes_text(s, tools):
    """The setup's notes: the NM header (zero, tools by number + description), lines of at most 90 characters (a post
    that prints notes must not give Mach4 a line over 100)."""
    lines = ['NM Sheet Setup: %s' % s.name, PROGRAM_COMMENT + ' (Z0 = the stock bottom)']
    lines += [describe(tools[n]) for n in sorted(tools)]
    out = []
    for ln in lines:
        out += [w[1:-1] for w in _wrap_comment('(' + ln + ')', 90)]
    return '\n'.join(out)


def remember(s, o):
    """Stores the plan of the setup just made on it (attributes 'plan' and 'fp', 21 Dec 2026): PLANS is in memory only,
    so after a restart "Post as it is" can still compare with it, and the dialog can tell a setup changed by hand.
    Also writes the NM header into the setup's notes. Never stops the run."""
    try:
        pl = PLANS.get(s.name) or {}
        try:
            tools = tools_of(s)
        except Exception:
            tools = {}
        keep = {'tabs': pl.get('tabs'), 'slugs': pl.get('slugs'), 'names': pl.get('names'), 'offcut': pl.get('offcut'),
                'unheld': pl.get('unheld') or [], 'made': time.strftime('%d %b %Y %H:%M'), 'tips': pl.get('tips') or [],
                'o': {'bit': _num(o['bit']), 'bit_text': describe(o['bit']), 'tabs': bool(o['tabs']),
                      'tabn': o.get('tabn'), 'tabgap': space_mm(o), 'slugmin': slug_opts(o)[0],
                      'slugtabs': slug_opts(o)[1], 'holesfirst': bool(o.get('holesfirst', True)),
                      'depth': o.get('depth'), 'names': bool(o.get('names')),
                      'vbit': _num(o['vbit']) if o.get('vbit') is not None else None}}
        _set_attr(s, 'plan', json.dumps(keep, default=str))
        _set_attr(s, 'fp', fingerprint(s))
        try:
            s.notes = notes_text(s, tools)
        except Exception:
            nm.log('sheet setup: setup notes not set:\n' + traceback.format_exc())
    except Exception:
        nm.log('sheet setup: plan not stored on %s:\n%s' % (s.name, traceback.format_exc()))


KNOWN_OPS = ('Part names', 'Grooves', SCOOP_OP, 'Through cut', 'Offcut splits', 'Offcut line')


def hand_edited(s):
    """(True / False / None, why): was the setup changed by hand since NM Sheet Setup made it? By its fingerprint
    (remember()); a setup made before 21 Dec 2026 has none: then True when it has an operation NM does not make, or a
    through cut whose tabs differ from the points in its NM tab sketch (tabs taken off or added in the contour),
    else None (cannot tell)."""
    try:
        fp = _attr(s, 'fp')
        if fp:
            ch = fp != fingerprint(s)
            return ch, 'changed since NM made it' if ch else ''
        return _looks_edited(s)
    except Exception:
        nm.log('sheet setup: hand edit check on %s:\n%s' % (s.name, traceback.format_exc()))
        return None, 'could not be read'


def _looks_edited(s):
    """hand_edited() for a setup without a fingerprint: an operation NM does not make, or a through cut with another
    number of tabs than its NM tab sketch has points (the sketch's own origin point not counted)."""
    try:
        for op in s.operations:
            if not any(op.name.startswith(k) for k in KNOWN_OPS):
                return True, 'operation "%s" added by hand' % op.name
        root = _des().rootComponent
        for op in s.operations:
            if not op.name.startswith('Through cut'):
                continue
            tp = op.parameters.itemByName('tabPositions')
            if tp is None:
                continue
            sk_name = TAB_SKETCH + s.name + (TIP_SKETCH if op.name == TIP_OP else INSIDE_SKETCH if op.name == INSIDE_OP
                                             else '')
            sk = next((k for k in root.sketches if k.name == sk_name), None)
            if sk is None:
                continue
            n_sk = sk.sketchPoints.count - 1        # less the sketch's own origin point
            n_op = len(list(tp.value.value or []))
            if n_op != n_sk:
                return True, '%s has %d tabs, NM placed %d' % (op.name, n_op, n_sk)
        return None, 'made before 21 Dec 2026: cannot tell'
    except Exception:
        nm.log('sheet setup: hand edit check on %s:\n%s' % (s.name, traceback.format_exc()))
        return None, 'could not be read'


def wcs_origin(s, g):
    """The setup's XY zero in model mm: the stock's (or the boards') front-left
    corner, as make_setup sets it ('bottom 1').
    Not from setup.workCoordinateSystem: in a Fusion test (8 Dec 2026) its origin came back in mm, not cm, so x 10
    gave a zero 10 times too far out. The stock corner is what make_setup sets the zero to."""
    bbs = [g['stock'].boundingBox] if g.get('stock') else [b.boundingBox for b in g['boards']]
    return min(bb.minPoint.x for bb in bbs) * 10, min(bb.minPoint.y for bb in bbs) * 10


def tabs_check(path, s, g, o):
    """Reads the posted file back: the tab lifts per board on the through cut's last lap = the tabs planned (a stale
    tab sketch after a re-nest, or tabs Fusion added or dropped, show here). Summary lines."""
    try:
        import nm_gcheck
        plan = (PLANS.get(s.name) or {}).get('tabs')     # None: tabs by distance (old way): held to the tab rule
        if plan == 'off':
            return []
        res = nm_gcheck.check_tabs(nm_gcheck.read(path), cut_tool=_num(o['bit']), planned=plan,
                                   origin=wcs_origin(s, g) if plan is not None else (0.0, 0.0),
                                   cut_dia_mm=_dia(o['bit']) * 10)
        return res['text']
    except Exception:
        nm.log('sheet setup: tabs check:\n' + traceback.format_exc())
        return ['! Tabs check failed (see the NMJoinery log): look at every tab in Simulate before cutting']


def slugs_check(path, s, g, o, planned=None):
    """Reads the posted file back (21 Dec 2026): every cut-out bigger than "Tab cut-outs bigger than" shows its tabs
    and is held (nm_gcheck.check_slugs; planned: the cut-outs' plan, None = held is enough). Returns (lines, unheld)."""
    try:
        import nm_gcheck
        res = nm_gcheck.check_slugs(nm_gcheck.read(path), cut_tool=_num(o['bit']), min_mm=slug_opts(o)[0],
                                    cut_dia_mm=_dia(o['bit']) * 10, planned=planned,
                                    origin=wcs_origin(s, g) if planned is not None else (0.0, 0.0))
        return res['text'], res['unheld'], res
    except Exception:
        nm.log('sheet setup: cut-outs check:\n' + traceback.format_exc())
        return ['! Cut-outs check failed (see the NMJoinery log): look at the cut-outs in Simulate before cutting'], [], None


def order_check(path, o):
    """Reads the posted file back (21 Dec 2026): every hole cut before its board's outline (nm_gcheck.check_order)."""
    try:
        import nm_gcheck
        return nm_gcheck.check_order(nm_gcheck.read(path), cut_tool=_num(o['bit']))['text']
    except Exception:
        nm.log('sheet setup: cut order check:\n' + traceback.format_exc())
        return ['! Cut order check failed (see the NMJoinery log): check in Simulate that the holes come first']


def names_check(path, g, o, expect=None):
    """Reads the posted file back: every engraved name inside its board's through cut (nm_gcheck). expect: names the
    Part names operation made (none found in the file is then an error). Summary lines."""
    try:
        import nm_gcheck
        try:
            depth = float(str(o.get('depth', '')).split()[0])      # '0.75 mm' (Execute passes it in mm)
        except Exception:
            depth = None
        res = nm_gcheck.check_file(path, float(g['thick']), cut_tool=_num(o['bit']), eng_tool=_num(o['vbit']),
                                   cut_dia_mm=_dia(o['bit']) * 10, depth_mm=depth, expect_names=expect)
        return res['text']
    except Exception:
        nm.log('sheet setup: names check:\n' + traceback.format_exc())
        return ['! Names check failed (see the NMJoinery log): look at the names in Simulate before cutting']


# ------------------------------------------------------------------------------------------------- feed check
_feedlib = None             # {'guid': {guid: (json, library)}, 'num': {(number, description): (json, library)}}: per run


def _feed_index():
    """Every tool of the local and cloud libraries by GUID (and by number + description), read once per run (a
    library changed between runs is seen at the next run)."""
    global _feedlib
    if _feedlib is None:
        _feedlib = {'guid': {}, 'num': {}}
        try:
            lm = adsk.cam.CAMManager.get().libraryManager.toolLibraries
            for loc in (adsk.cam.LibraryLocations.LocalLibraryLocation, adsk.cam.LibraryLocations.CloudLibraryLocation):
                for url in lm.childAssetURLs(lm.urlByLocation(loc)):
                    try:
                        lib = lm.toolLibraryAtURL(url)
                        for i in range(lib.count):
                            d = _js(lib.item(i))
                            if d.get('guid'):
                                _feedlib['guid'].setdefault(d['guid'], (d, url.leafName))
                            key = ((d.get('post-process') or {}).get('number'), (d.get('description') or '').strip())
                            _feedlib['num'].setdefault(key, (d, url.leafName))
                    except Exception:
                        nm.log('sheet setup: feed check, library %s:\n%s' % (url.toString(), traceback.format_exc()))
        except Exception:
            nm.log('sheet setup: feed check, libraries:\n' + traceback.format_exc())
    return _feedlib


def _presets(d):
    return [p for p in ((d.get('start-values') or {}).get('presets') or []) if isinstance(p, dict)]


def _differs(a, b):
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return False                            # a value missing on one side: nothing to compare
    return abs(a - b) > FEED_TOL * max(abs(a), abs(b), 1e-9)


def feed_check(t, ops=()):
    """'! T2 = ...: this document's copy runs 94/47 in/min, the library says 162/81. ...' when this document's copy
    of the bit t runs other speeds / feeds than the library's bit of the same GUID (or same number + description),
    by more than 1 %. ops: the setup's operations with this tool: their preset is the one compared first. None when
    they agree or the library bit is not found (no false alarms)."""
    d = _js(t)
    idx = _feed_index()
    hit = idx['guid'].get(d.get('guid')) if d.get('guid') else None
    if hit is None:
        hit = idx['num'].get(((d.get('post-process') or {}).get('number'), (d.get('description') or '').strip()))
    if hit is None:
        return None
    lib, where = hit
    mine, theirs = _presets(d), {p.get('name'): p for p in _presets(lib)}
    pairs = [(p, theirs[p.get('name')]) for p in mine if p.get('name') in theirs]
    if not pairs and mine and theirs:           # no names in common: the first (default) presets
        pairs = [(mine[0], _presets(lib)[0])]
    keys = ('n', 'v_f', 'v_f_plunge')
    bad = [(a, b) for a, b in pairs if any(_differs(a.get(k), b.get(k)) for k in keys)]
    if not bad:
        return None
    # the preset the operations run (their cutting feed matches it) goes first
    run_f = []
    for op in ops:
        try:
            v = op.parameters.itemByName('tool_feedCutting').value          # a FloatParameterValue
            run_f.append(float(getattr(v, 'value', v)))
        except Exception:
            pass
    unit_f = 25.4 if d.get('unit') == 'inches' else 1.0          # an op's feed value is in mm/min (seen 8 Dec 2026)
    used = [ab for ab in bad if any(not _differs(f / unit_f, ab[0].get('v_f')) for f in run_f)]
    a, b = (used or bad)[0]
    u = 'in/min' if d.get('unit') == 'inches' else 'mm/min'
    rpm = lambda p: '%s rpm, ' % _g(p.get('n')) if _differs(a.get('n'), b.get('n')) else ''
    fp = lambda p: '%s/%s %s' % (_g(p.get('v_f')), _g(p.get('v_f_plunge')), u)
    return ('! %s: this document\'s copy runs %s%s (preset "%s"), the library (%s) says %s%s. Pick the bit again from '
            'the library (or update the library).' % (describe(t), rpm(a), fp(a), a.get('name', ''), where, rpm(b),
                                                      fp(b)))


def _g(v):
    try:
        return ('%.1f' % float(v)).rstrip('0').rstrip('.')
    except (TypeError, ValueError):
        return '?'


def feed_lines(s, tools):
    """feed_check for every tool the setup uses; never stops the run (a failure is logged, nothing said)."""
    out = []
    for n in sorted(tools):
        try:
            ops = [op for op in s.operations if _num(op.tool) == n]
        except Exception:
            ops = []
        try:
            w = feed_check(tools[n], ops)
        except Exception:
            nm.log('sheet setup: feed check T%s:\n%s' % (n, traceback.format_exc()))
            w = None
        if w:
            out.append(w)
    return out


def offcut_check(path, s, g, o):
    """Reads the posted file back: the offcut line where planned, as deep as the through cut, entries in the air,
    last in the file (nm_gcheck.check_offcut). Summary lines."""
    try:
        import nm_gcheck
        pl = (PLANS.get(s.name) or {}).get('offcut')
        if not pl:
            return []
        ox, oy = wcs_origin(s, g)
        k0 = ox if pl['axis'] == 'x' else oy
        j0 = oy if pl['axis'] == 'x' else ox
        res = nm_gcheck.check_offcut(nm_gcheck.read(path), cut_tool=_num(o['bit']), axis=pl['axis'],
                                     at_mm=pl['c'] * 10 - k0, span_mm=(pl['j0'] * 10 - j0,
                                                                       (pl['j0'] + pl['width']) * 10 - j0),
                                     r_mm=pl['r'] * 10, top_mm=float(g['thick']))
        out = res['text']
        sp = pl.get('split')
        if sp:
            r2 = nm_gcheck.check_splits(nm_gcheck.read(path), cut_tool=_num(o['bit']), axis=pl['axis'],
                                        line_mm=pl['c'] * 10 - k0, at_mm=[a * 10 - j0 for a in sp['at']],
                                        end_mm=(pl['k1'] if pl['up'] else pl['k0']) * 10 - k0, r_mm=pl['r'] * 10,
                                        top_mm=float(g['thick']))
            out = out + r2['text']
        return out
    except Exception:
        nm.log('sheet setup: offcut check:\n' + traceback.format_exc())
        return ['! Offcut check failed (see the NMJoinery log): look at the offcut line in Simulate before cutting']


def wait(cam, what, secs=300):
    fut = cam.generateToolpath(what)
    t0 = time.time()
    while not fut.isGenerationCompleted and time.time() - t0 < secs:
        adsk.doEvents()
        time.sleep(0.05)
    return fut.isGenerationCompleted


def tools_of(s):
    """{number: Tool} of the setup's operations; raises when one number is used for two different bits."""
    seen = {}
    for op in s.operations:
        t = op.tool
        n = _num(t)
        if n in seen and describe(seen[n]) != describe(t):
            raise RuntimeError('T%s is two different bits in "%s":\n%s\n%s\nGive them their own numbers in the tool '
                               'library.' % (n, s.name, describe(seen[n]), describe(t)))
        seen.setdefault(n, t)
    return seen


def file_name(pattern, doc, job, g, nums, setup):
    vals = {'doc': doc, 'job': job, 'thick': g['thick'] + 'mm', 'sheet': '-' + g['sheet'] if g['sheet'] else '',
            'tools': '-'.join('T%s' % n for n in sorted(nums)), 'setup': setup}
    try:
        txt = pattern.format(**vals)
    except (KeyError, IndexError, ValueError):
        txt = DEFAULTS['pattern'].format(**vals)
    txt = re.sub(r'[\\/:*?"<>|()]+', '', txt)
    txt = re.sub(r'\s+', '-', txt.strip())      # no spaces: dashes only
    txt = re.sub(r'-{2,}', '-', txt).strip('-.')
    return txt or 'nm-sheet'


def folder_of(text, doc, job):
    try:
        f = text.format(doc=doc, job=job)
    except (KeyError, IndexError, ValueError):
        f = text
    return os.path.abspath(os.path.expanduser(f))


def doc_name():
    d = adsk.core.Application.get().activeDocument
    return re.sub(r'\s+v\d+$', '', d.name) if d else 'Untitled'


COMMENT_MAX = 100       # Mach4 refuses a long line ("Command too long", 12 Dec 2026: 526 chars) and draws no toolpath


def _wrap_comment(c, n=COMMENT_MAX):
    """'(long text)' -> ['(part 1)', '(part 2)', ...], each at most n characters of text, split at spaces."""
    t = c[1:-1] if c.startswith('(') and c.endswith(')') else c
    out = []
    while len(t) > n:
        cut = t.rfind(' ', 0, n)
        cut = cut if cut >= 40 else n
        out.append('(' + t[:cut] + ')')
        t = t[cut:].lstrip()
    return out + ['(' + t + ')']


def post(cam, s, post_path, units, folder, name, tools):
    os.makedirs(folder, exist_ok=True)
    t0 = time.time() - 1
    pi = adsk.cam.PostProcessInput.create(name, post_path, folder, getattr(adsk.cam.PostOutputUnitOptions, units))
    pi.isOpenInEditor = False
    if not cam.postProcess(s, pi):
        raise RuntimeError('posting "%s" failed' % s.name)
    out = [os.path.join(folder, f) for f in os.listdir(folder)
           if os.path.splitext(f)[0] == name and os.path.getmtime(os.path.join(folder, f)) >= t0]
    if not out:
        raise RuntimeError('posted "%s" but found no file in %s' % (s.name, folder))
    path = max(out, key=os.path.getmtime)
    with open(path) as f:
        lines = f.read().split('\n')
    clean = lambda x: x.replace(' (', ' - ').replace('(', '').replace(')', '')   # 21 Dec 2026: no ( or [ inside a comment (Mach4 lint rule)
    head = ['(' + clean(describe(tools[n])) + ')' for n in sorted(tools)]
    head.append('(NM Sheet Setup: %s. XY0 = front-left corner of the stock, Z0 = spoilboard = stock bottom, G54)'
                % clean(s.name))
    at = next((i + 1 for i, x in enumerate(lines[:5]) if x.startswith('(')), 1 if lines and lines[0].startswith('%') else 0)
    lines[at:at] = [w for h in head for w in _wrap_comment(h)]
    with open(path, 'w') as f:
        f.write('\n'.join(lines))
    return path


def unheld_text(setup, unheld, ticked, write=True):
    """The line at the very top of the report for boards the tabs do not hold (15 Dec 2026: the Bottom got no tab,
    the report had it as one warning line among many, it came loose in the last pass). ticked: Hold-down is ticked."""
    who = '; '.join('%s: %s' % (n, w) for n, w in unheld).upper()
    many = len(unheld) > 1
    cut = ['cut-out' in n for n, _ in unheld]       # 21 Dec 2026: a cut-out's slug can be the one not held
    kind = ('CUT-OUTS' if many else 'CUT-OUT') if all(cut) else 'BOARDS AND CUT-OUTS' if any(cut) else \
        'BOARDS' if many else 'BOARD'
    them = 'them' if many else 'it'
    if ticked:
        what = '"Hold-down" is ticked: hold %s down yourself before the last pass.' % them
    elif write:
        what = ('G-CODE NOT WRITTEN: hold %s down yourself and tick "Hold-down", or change the edges / untick Tabs, '
                'then run again.' % them)
    else:
        what = 'Before writing G-code: hold %s down yourself and tick "Hold-down", or change the edges.' % them
    return '! %s NOT HELD BY TABS IN %s: %s. %s COME LOOSE OR PIVOT IN THE LAST PASS. %s' % (
        kind, setup.upper(), who, 'THEY CAN' if many else 'IT CAN', what)


def tools_check(path, o):
    """Reads the posted file back: every through cut, offcut and groove operation cuts with the chosen bit, the offcut
    line with the through cut's tool (nm_gcheck.check_tools). Summary lines."""
    try:
        import nm_gcheck
        return nm_gcheck.check_tools(nm_gcheck.read(path), _num(o['bit']))['text']
    except Exception:
        nm.log('sheet setup: tools check:\n' + traceback.format_exc())
        return ['! Tools check failed (see the NMJoinery log): check every tool change in the file before cutting']


# ------------------------------------------------------------------------------------------------- G-code basics, header
# 21 Dec 2026: datum / floor / through cut reaches Z0 / XY envelope / units / work offset / Mach4 lint on every posted
# file (nm_gcheck.check_basics, the same code as the "Check G-code" command and checks/check_posted.py); the measured
# sheet thickness and NM's machine-readable tool lines in the header; the Avid post's long tool comments trimmed.
BITS_JSON = None            # routerBits/bits.json (the shop's bit list, with extra.upcut); None = looked for above this
                            # folder (absent in a shared copy: then no tool lines are added); a test may set a path


def basics_check(path, g, o):
    """Reads the posted file back: Z0 = spoilboard, nothing below it, every board's last lap reaches it, every cut
    inside the stock + the bit (when the setup has a real stock body; the offcut line's air ends allowed), G20 / G21 as
    the post was set, G54, no G91 moves, the Mach4 lint. Summary lines."""
    try:
        import nm_gcheck
        stock = None
        if g.get('stock') is not None:
            bb = g['stock'].boundingBox
            stock = ((bb.maxPoint.x - bb.minPoint.x) * 10, (bb.maxPoint.y - bb.minPoint.y) * 10)
        units = 'mm' if str(o.get('units', '')).startswith('Millimeters') else 'in'
        return nm_gcheck.check_basics(nm_gcheck.read(path), thick_mm=float(g['thick']), stock_mm=stock,
                                      bit_mm=_dia(o['bit']) * 10, units=units, wcs='G54',
                                      cut_tool=_num(o['bit']))['text']
    except Exception:
        nm.log('sheet setup: G-code basics check:\n' + traceback.format_exc())
        return ['! G-code basics check failed (see the NMJoinery log): check the zero, the depths and the units in '
                'Simulate before cutting']


def glue_gaps(des=None):
    """[(parameter name, mm per side)]: the design's glue gaps, nmj_gap and every <name>_jg (NM Drawer / Cabinet /
    Small Box). [] when there are none or they cannot be read."""
    out = []
    try:
        des = des or _des()
        ups = des.userParameters
        try:
            items = [ups.item(i) for i in range(ups.count)]
        except Exception:
            items = list(ups)
        for p_ in items:
            n = getattr(p_, 'name', '') or ''
            if n == 'nmj_gap' or n.endswith('_jg'):
                out.append((n, float(p_.value) * 10))
    except Exception:
        return []
    return sorted(out, key=lambda q: (q[0] != 'nmj_gap', q[0]))


def measured_mm(o, g):
    """The measured thickness (mm) for this setup's thickness group from o['mthick'] ({"12": 12.3}), None = the
    model's."""
    try:
        v = (o.get('mthick') or {}).get(g['thick'])
        return float(v) if v is not None else None
    except Exception:
        return None


def measured_line(o, g, gaps=None):
    """The G-code header comment for a measured sheet ('' when none was typed): plain, no brackets inside."""
    m = measured_mm(o, g)
    if m is None:
        return ''
    import nm_fitlog
    gaps = glue_gaps() if gaps is None else gaps
    eg = nm_fitlog.eff_gaps(gaps, float(g['thick']), m)
    gtxt = ''
    if eg:
        lo, hi = min(e for _, _, e in eg), max(e for _, _, e in eg)
        gtxt = ': glue gap per side %s mm' % (nm_fitlog._g(lo) if abs(hi - lo) < 0.005 else '%s to %s' % (
            nm_fitlog._g(lo), nm_fitlog._g(hi)))
    return 'Stock measured %s mm thick, model %s mm%s' % (nm_fitlog._g(m), g['thick'], gtxt)


def _bits_json():
    """The shop's bits.json ({'bits': [...]}) or None (not found / unreadable: a shared copy has none)."""
    p = BITS_JSON
    if p is None:
        d = HERE
        for _ in range(6):
            d = os.path.dirname(d)
            c = os.path.join(d, 'routerBits', 'bits.json')
            if os.path.isfile(c):
                p = c
                break
    if not p or not os.path.isfile(p):
        return None
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        nm.log('sheet setup: %s not read:\n%s' % (p, traceback.format_exc()))
        return None


def _fmt_in(v):
    return ('%.4f' % v).rstrip('0').rstrip('.')


def upcut_lines(tools, notes=None):
    """NM's machine-readable tool lines for the header, one per tool: "T2 UPCUT=0.125IN D=0.25IN" (UPCUT=NONE when
    bits.json gives no up-cut tip), the bit found in bits.json by its GUID, else by number + description. A number
    whose description in bits.json is another bit gets no line and a "!" note (never guessed). [] without bits.json."""
    data = _bits_json()
    if not data:
        return []
    bits_ = [b for b in data.get('bits') or [] if isinstance(b, dict) and isinstance(b.get('fusion'), dict)]
    out = []
    for n in sorted(tools):
        t = tools[n]
        try:
            j = json.loads(t.toJson())
        except Exception:
            j = {}
        guid = j.get('guid')
        desc = (j.get('description') or '').strip()
        hit = next((b for b in bits_ if guid and b['fusion'].get('guid') == guid), None)
        if hit is None:
            same_n = [b for b in bits_ if b['fusion'].get('number') == n]
            hit = next((b for b in same_n if (b['fusion'].get('description') or '').strip() == desc), None)
            if hit is None and same_n:
                if notes is not None:
                    notes.append('! T%s in this setup is "%s", but routerBits/bits.json has T%s = "%s": no up-cut line '
                                 'written. Check which bit this is.' % (n, desc or '?', n,
                                                                        same_n[0]['fusion'].get('description')))
                continue
        if hit is None:
            continue
        try:
            d_in = _dia(t) / 2.54
        except Exception:
            continue
        up = (hit.get('extra') or {}).get('upcut')
        out.append('T%s UPCUT=%s D=%sIN' % (n, (_fmt_in(float(up)) + 'IN') if isinstance(up, (int, float)) else 'NONE',
                                           _fmt_in(d_in)))
    return out


def dress(path, o, g, tools, extra=()):
    """Finishes a posted NM file (21 Dec 2026): the tool comments trimmed ("Short tool comments in the G-code", on by
    default; nm_gcheck.trim_tool_comments), then under the NM header the extra lines (the measured thickness) and the
    machine-readable tool lines (upcut_lines). Returns report notes; never stops the run (a failure is a "!" note and
    the file is left as the post wrote it)."""
    notes = []
    try:
        import nm_gcheck
        with open(path) as f:
            text = f.read()
        if o.get('gtrim', DEFAULTS['gtrim']):
            text, n = nm_gcheck.trim_tool_comments(text)
            if n:
                notes.append('Tool comments: %d line%s of tool notes trimmed after M6 (full notes in the tool library)'
                             % (n, '' if n == 1 else 's'))
        add = [x for x in extra if x] + upcut_lines(tools, notes)
        if add:
            lines = text.split('\n')
            i = next((k for k, x in enumerate(lines[:20]) if x.startswith('(NM Sheet Setup:')), None)
            if i is None:                       # no NM header (should not happen): after the first comment line
                i = next((k for k, x in enumerate(lines[:5]) if x.startswith('(')), 0)
            else:
                j = i
                while j < i + 3 and j + 1 < len(lines) and not lines[j].rstrip().endswith('G54)'):
                    j += 1
                i = j if lines[j].rstrip().endswith('G54)') else i
            clean = lambda x: x.replace(' (', ' - ').replace('(', '').replace(')', '')   # 21 Dec 2026: no ( or [ inside a comment (Mach4 lint rule)
            lines[i + 1:i + 1] = [w for h in add for w in _wrap_comment('(' + clean(h) + ')')]
            text = '\n'.join(lines)
        with open(path, 'w') as f:
            f.write(text)
    except Exception as e:
        nm.log('sheet setup: G-code header / tool comments:\n' + traceback.format_exc())
        notes.append('! G-code header lines / tool comment trim not done (%s); the file is as the post wrote it' % e)
    return notes


def groove_finish(s):
    """True / False: the setup's grooves have a finishing pass; None when it cannot be told (no groove operation, or
    no parameter that says so)."""
    try:
        seen = None
        for op in s.operations:
            if not op.name.startswith('Grooves'):
                continue
            for k in ('doFinishingPasses', 'finishingPasses', 'useFinishingPasses', 'doFinishingPass'):
                p_ = op.parameters.itemByName(k)
                v = getattr(getattr(p_, 'value', None), 'value', None) if p_ is not None else None
                if isinstance(v, bool):
                    seen = bool(seen) or v
                    break
        return seen
    except Exception:
        return None


def fit_record(final, s, g, o, job, tools, gaps=None):
    """One fit log line for a posted file (nm_fitlog.append). Returns a report line, or None when not written."""
    try:
        import nm_fitlog
        gaps = glue_gaps() if gaps is None else gaps
        bit = o.get('bit')
        e = nm_fitlog.entry(job, s.name, final, float(g['thick']), measured_mm(o, g),
                            'T%s: %s' % (_num(bit), describe(bit)[len('T%s = ' % _num(bit)):]) if bit is not None
                            else None, gaps, groove_finish(s))
        if nm_fitlog.append(e):
            return 'Fit log: line added (tell Claude how it fitted, or pick it in NM Sheet Setup > Fit log)'
        return '! Fit log: could not write %s' % nm_fitlog.PATH
    except Exception:
        nm.log('sheet setup: fit log:\n' + traceback.format_exc())
        return None


# ------------------------------------------------------------------------------------------------- pre-flight gate
# 22 Dec 2026 (Fable review, risks 1-4): before any G-code is written, the design is checked for what makes a file that
# looks fine but cuts wrong. Each problem is a line at the very top of the report; a blocking one stops the posting
# (setups are still made, so they can be looked at) unless "Post anyway (I checked the problems)" is ticked. A check
# that fails itself never stops the run: it says "could not check ..." (a warning) and logs why.
FLAT_ID = 'NMWoodworks.Flat'                # Lay Flat's custom feature (nm_flat.FLAT_ID)
JOINT_ID = 'NMWoodworks.JointT2'            # NM Joint / NM Box (NMJoinery.FEAT_ID), when nm does not say
FLAT_WATCH_MAX = 64                         # nm_flat.MAX_WATCH: a flat made before 22 Dec 2026 with this many watches
                                            # may have dropped some (it did not record them)
ANYWAY = 'Post anyway (I checked the problems)'
_NOT_CUT = ('not cut', 'no flat bottom face')     # check() lines that mean part of a board is not cut (item 6)


def pf_opts(o):
    """The pre-flight tolerances from o (dialog values, else DEFAULTS): (volume fraction, size cm, bit mm, thickness
    cm)."""
    try:
        vol = float(o.get('pf_vol', DEFAULTS['pf_vol'])) / 100.0
    except (TypeError, ValueError):
        vol = DEFAULTS['pf_vol'] / 100.0
    return (vol, _len_cm(o.get('pf_size'), DEFAULTS['pf_size']), _len_mm(o.get('pf_bit'), DEFAULTS['pf_bit']),
            _len_cm(o.get('pf_thick'), DEFAULTS['pf_thick']))


def _design_of(occ):
    try:
        d = adsk.fusion.Design.cast(occ.component.parentDesign)
        if d:
            return d
    except Exception:
        pass
    return _des()


def _names_list(names, n=8):
    names = list(names)
    return ', '.join(names[:n]) + (', ... (%d in all)' % len(names) if len(names) > n else '')


def pf_timeline(des):
    """Item 1: timeline items that are not healthy. [(blocking, text)]: errors and lost references block (a board
    may not be what the screen shows), other warnings do not (an NM feature that computed with warnings, 'API_COMPUTE_WARNING', is a
    warning); the marker not at the end blocks (the boards are as they were at that point)."""
    try:
        tl = des.timeline
    except Exception:
        return []                               # direct modelling: no timeline, nothing to check
    if tl is None:
        return []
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

    def label(t):
        try:
            m = (t.errorOrWarningMessage or '').strip()
        except Exception:
            m = ''
        m = re.sub(r'<[^>]+>', ' ', m)          # Fusion's message has <b> / <br/> in it
        m = re.sub(r'\s+', ' ', m).strip()
        return '%s%s' % (t.name, ' [%s]' % m[:80] if m else '')

    def lost_ref(t):
        # 21 Dec 2026 Fusion check: an extrude whose sketch was deleted is only a WARNING ("Profile 1 missing,
        # 1 Reference Failures"), and Lay Flat's lost board is FEATURE_REFERENCE_LOST: the body may not be what the
        # screen shows, so these block like errors. A plain "computed with warnings" (NM notes) stays a warning.
        try:
            m = (t.errorOrWarningMessage or '')
        except Exception:
            m = ''
        return bool(re.search(r'referen|missing|\blost\b', m, re.I))
    errs += [t for t in warns if lost_ref(t)]
    warns = [t for t in warns if not lost_ref(t)]
    out = []
    if errs:
        out.append((True, 'Timeline: %d item%s with an error or a lost reference: %s. A board may not be what you see: fix %s (or delete '
                          '%s), then run again' % (len(errs), '' if len(errs) == 1 else 's',
                                                  _names_list(label(t) for t in errs),
                                                  'it' if len(errs) == 1 else 'them', 'it' if len(errs) == 1 else 'them')))
    if warns:
        out.append((False, 'Timeline: %s computed with warnings: check %s' % (
            _names_list(label(t) for t in warns), 'it' if len(warns) == 1 else 'them')))
    try:
        if tl.markerPosition < tl.count:
            out.append((True, 'Timeline: the marker is rolled back (at item %d of %d): the boards are as they were '
                              'there, not as designed. Drag the marker to the end, then run again'
                       % (tl.markerPosition, tl.count)))
    except Exception:
        pass
    return out


def _flat_feats(comp):
    out = []
    for cf in comp.features.customFeatures:
        try:
            if cf.definition.id == FLAT_ID:
                out.append(cf)
        except Exception:
            pass
    return out


def _flat_sources(cf):
    """The boards a flat feature copies, in order (dependencies b0, b1 ...; as nm_flat.sources)."""
    deps = sorted((d for d in cf.dependencies if re.match(r'^b\d+$', d.id)), key=lambda d: int(d.id[1:]))
    return [d.entity for d in deps]


def _base_bodies(cf):
    try:
        for f in cf.features:
            bf = adsk.fusion.BaseFeature.cast(f)
            if bf:
                return [bf.bodies.item(i) for i in range(bf.bodies.count)]
    except Exception:
        pass
    return []


def _dims(b):
    """A body's three sizes (cm), smallest first, whichever way it lies: its oriented minimum box (Fusion 2023+),
    else its box along the axes."""
    try:
        ob = b.orientedMinimumBoundingBox
        d = sorted([ob.length, ob.width, ob.height])
        if all(v > 0 for v in d):
            return d
    except Exception:
        pass
    bb = b.boundingBox
    return sorted([bb.maxPoint.x - bb.minPoint.x, bb.maxPoint.y - bb.minPoint.y, bb.maxPoint.z - bb.minPoint.z])


def _same_shape(a, b, vol, size):
    """(same, why): the flat copy b still matches its board a: volume within vol (fraction), sorted sizes within size
    (cm)."""
    va, vb = a.volume, b.volume
    da, db = _dims(a), _dims(b)
    off = abs(va - vb) / max(abs(va), 1e-9)
    worst = max(abs(x - y) for x, y in zip(da, db))
    if off <= vol + 1e-12 and worst <= size + 1e-9:
        return True, ''
    return False, 'board %s mm, copy %s mm, volume %.1f %% off' % (
        ' x '.join(_mm(v) for v in reversed(da)), ' x '.join(_mm(v) for v in reversed(db)), off * 100)


def _copy_candidates(cf, comp, srcs):
    """For each board of the flat feature, its flat copies to compare with: [body] from the feature's own base
    feature (index i = board i, as Lay Flat made them), or, when Fusion does not list those, every body in the Flat
    component named after the board ("Left", "Left (1)"). Returns (lists, how)."""
    bs = _base_bodies(cf)
    if len(bs) >= len(srcs):
        return [[c] for c in bs[:len(srcs)]], 'feature'
    try:
        stored = json.loads(cf.customNamedValues.value('names'))
    except Exception:
        stored = []
    pool = [b for b in comp.bRepBodies if b.isSolid and not SHEET_RE.match(b.name)]
    out = []
    for i, s in enumerate(srcs):
        want = {s.name} | ({stored[i]} if i < len(stored) and stored[i] else set())
        pat = [re.compile(r'^%s(?: \(\d+\)| \[[^\]]*\])?$' % re.escape(w)) for w in want]   # 21 Dec 2026: Lay Flat may name a copy 'Front [middle]'
        out.append([b for b in pool if any(p.match(b.name) for p in pat)])
    return out, 'names'


def pf_flats(occ, o):
    """Item 2: every Lay Flat copy of the job still matches its board (volume and sorted sizes, pf_opts), and every
    board it follows is still there. [(blocking, text)]."""
    vol, size, _, _ = pf_opts(o)
    out = []
    for cf in _flat_feats(occ.component):
        srcs = _flat_sources(cf)
        gone = sum(1 for s in srcs if s is None)
        if gone:
            out.append((True, 'Lay Flat %s: %d board%s it follows %s gone, %s copy is the old one: re-run Lay Flat'
                        % (cf.name, gone, '' if gone == 1 else 's', 'is' if gone == 1 else 'are',
                           'its' if gone == 1 else 'their')))
            continue
        cands, how = _copy_candidates(cf, occ.component, srcs)
        bad, lost = [], []
        for s, cs in zip(srcs, cands):
            if not s.isSolid:
                continue                        # an engraved name (wire): nothing to measure
            if not cs:
                lost.append(s.name)
                continue
            res = [_same_shape(s, c, vol, size) for c in cs]
            if not any(r[0] for r in res):
                bad.append('%s (%s)' % (s.name, res[0][1]))
        if bad:
            out.append((True, 'Lay Flat %s: %d flat cop%s no longer match%s %s board%s: %s. The board changed after '
                              'Lay Flat and the copy did not follow: double-click the NM Flat feature and press OK, or '
                              're-run Lay Flat' % (cf.name, len(bad), 'y' if len(bad) == 1 else 'ies',
                                                   'es' if len(bad) == 1 else '', 'its' if len(bad) == 1 else 'their',
                                                   '' if len(bad) == 1 else 's', _names_list(bad, 4))))
        if lost:
            out.append((False, 'Lay Flat %s: no flat copy found for %s (looked up by %s)' % (
                cf.name, _names_list(lost), 'name' if how == 'names' else 'feature')))
    return out


def pf_watch(occ, o):
    """Item 3: a Lay Flat whose boards have more parameters than it watches does not follow a change to the rest
    (nm_flat.watch, 64 at most). Blocking when the flat recorded dropped ones (made since 22 Dec 2026); a warning for
    an older flat that watches the full 64 (it may have dropped some, it did not say)."""
    out = []
    for cf in _flat_feats(occ.component):
        a = cf.attributes.itemByName(ATTR, 'unwatched')
        if a is not None:
            n = int(a.value or 0)
            if n > 0:
                try:
                    names = json.loads(cf.attributes.itemByName(ATTR, 'unwatched_names').value)
                except Exception:
                    names = []
                out.append((True, 'Lay Flat %s does not follow all its boards: re-run Lay Flat or split it (%d '
                                  'parameter%s not watched%s)' % (cf.name, n, '' if n == 1 else 's',
                                                                  ': ' + _names_list(names, 6) if names else '')))
            continue
        nw = 0
        while True:
            try:
                p = cf.parameters.itemById('w%d' % nw)
            except Exception:
                p = None
            if p is None:
                break
            nw += 1
        if nw >= FLAT_WATCH_MAX:
            out.append((False, 'Lay Flat %s (made before 22 Dec 2026) watches the most parameters it can (%d): it may '
                               'not follow every board size. Re-run Lay Flat once so it records what it drops'
                        % (cf.name, nw)))
    return out


def _flat_source_list(des):
    """Every board any Lay Flat in the design copies."""
    out = []
    for _, oc in jobs(des):
        for cf in _flat_feats(oc.component):
            out += [s for s in _flat_sources(cf) if s is not None]
    return out


def _same(x, y):
    try:
        return x == y or x.entityToken == y.entityToken
    except Exception:
        return False


def pf_loose(des, occ, o, gs):
    """Item 4 (a warning, never blocking): visible solid bodies as thick as one of the job's sheets (within
    pf_opts' thickness) that are in no Lay Flat: a board forgotten when Lay Flat was run is not cut."""
    import nm_engrave as ne
    _, _, _, tol = pf_opts(o)
    thicks = sorted({float(g['thick']) / 10.0 for g in gs})
    if not thicks:
        return []
    srcs = _flat_source_list(des)
    found = []

    def take(b, ctx):
        try:
            if not b.isSolid or not b.isVisible or SHEET_RE.match(b.name):
                return
        except Exception:
            return
        bb = b.boundingBox
        t = min(bb.maxPoint.x - bb.minPoint.x, bb.maxPoint.y - bb.minPoint.y, bb.maxPoint.z - bb.minPoint.z)
        if not any(abs(t - th) <= tol + 1e-9 for th in thicks):
            return
        if any(_same(b, s) for s in srcs):
            return
        found.append('%s%s (%s mm)' % ('%s/' % ctx if ctx else '', b.name, _mm(t)))
    root = des.rootComponent
    for b in root.bRepBodies:
        take(b, '')
    for oc in root.allOccurrences:
        try:
            if ne.in_flat(oc) or oc.component.name.startswith('Sheet stock'):
                continue
            if not oc.isVisible:
                continue
        except Exception:
            continue
        for b in oc.bRepBodies:
            take(b, oc.name)
    if not found:
        return []
    return [(False, '%d visible board%s as thick as a sheet in this job %s in no Lay Flat, so %s not cut: %s. Add %s '
                    'to a Lay Flat (or hide %s if %s not a part)'
             % (len(found), '' if len(found) == 1 else 's', 'is' if len(found) == 1 else 'are',
                'it is' if len(found) == 1 else 'they are', _names_list(found, 6), 'it' if len(found) == 1 else 'them',
                'it' if len(found) == 1 else 'them', 'it is' if len(found) == 1 else 'they are'))]


def _job_joints(des, occ):
    """The NM Joint / NM Box features that cut this job's boards ([(feature, None)]); every one in the design when
    the link cannot be read (entity tokens do not always match), [] when the design has none."""
    fid = getattr(nm, 'FEAT_ID', JOINT_ID) or JOINT_ID
    allj = []
    for comp in des.allComponents:
        for cf in comp.features.customFeatures:
            try:
                if cf.definition.id == fid:
                    allj.append(cf)
            except Exception:
                pass
    if not allj:
        return []
    natives = []
    for cf in _flat_feats(occ.component):
        for s in _flat_sources(cf):
            if s is not None:
                try:
                    natives.append(s.nativeObject if s.assemblyContext else s)
                except Exception:
                    natives.append(s)
    toks = set()
    for n in natives:
        try:
            toks.add(n.entityToken)
        except Exception:
            pass
    mine = []
    for cf in allj:
        try:
            bt = json.loads(cf.customNamedValues.value('boards'))
            if toks.intersection(bt):
                mine.append(cf)
        except Exception:
            pass
    return mine or allj


def _param_mm(cf, pid):
    try:
        p = cf.parameters.itemById(pid)
        return p.value * 10 if p is not None else None
    except Exception:
        return None


def pf_bit(des, occ, o, bit):
    """Item 5: the CAM bit is no bigger than the bit the dogbones / T-bones / narrowest slots were made for (+ pf_opts'
    bit tolerance): the joints' own 'bit_d' (NM Drawer / Cabinet / Small Box bits flow into it), or the document bit
    nmj_bit when the design has no NM joints. Blocking."""
    if bit is None:
        return []
    _, _, tol, _ = pf_opts(o)
    cut = _dia(bit) * 10
    made = []                                   # (mm, where)
    for cf in _job_joints(des, occ):
        v = _param_mm(cf, 'bit_d')
        if v:
            made.append((v, cf.name))
    if not made:
        try:
            p = des.userParameters.itemByName('nmj_bit')
            if p is not None:
                made.append((p.value * 10, 'nmj_bit'))
        except Exception:
            pass
    if not made:
        return []
    small = min(v for v, _ in made)
    if cut <= small + tol + 1e-9:
        return []
    who = [w for v, w in made if abs(v - small) < 1e-6]
    return [(True, 'the dogbones were made for a %s mm bit (%s); %s is bigger, the fingers will not seat. Pick a %s mm '
                   'bit, or make the joints for this bit (nmj_bit / the drawer\'s bit), then run again'
             % (('%.2f' % small).rstrip('0').rstrip('.'), _names_list(who, 3), describe(bit),
                ('%.2f' % small).rstrip('0').rstrip('.')))]


def pf_notcut(g, bit, names):
    """Item 6: check()'s "not cut" lines (grooves on the face that is down, grooves narrower than the bit, holes
    smaller than the bit, a slide line groove not cut, no flat bottom): part of a board would not be cut. Blocking,
    except holes smaller than the bit (21 Dec 2026, user's shop: screw / dowel holes are drilled by hand on purpose,
    so a block there would need the override on every drawer): a warning line."""
    return [(not _drill_by_hand(w), w) for w in check(g, _dia(bit), names)
            if not w.endswith(LINE_OK) and any(k in w for k in _NOT_CUT)]


def _drill_by_hand(w):
    """check()'s line for holes smaller than the bit (they are drilled by hand)."""
    return 'smaller than the bit' in w and 'drill by hand' in w


def _pf_try(out, what, fn, *args):
    """Runs one check; a check that fails says "could not check" (a warning) and logs why, never stops the run."""
    try:
        out += fn(*args)
    except Exception:
        nm.log('sheet setup: pre-flight, %s:\n%s' % (what, traceback.format_exc()))
        out.append((False, 'could not check %s (see the NMJoinery log): look at it yourself before cutting' % what))


def gate(cam, job, occ, o, gs, cheap=False):
    """The pre-flight check of one job. Returns {'job': [(blocking, text)] for the whole job, 'groups': {setup name:
    [(blocking, text)]}, 'block': {setup name: True when its G-code must not be written}, 'top': lines for TOP}.
    cheap: for the dialog preview (no loose-board search, no per-setup "not cut" lines: those are in the preview
    already). occ None (no Lay Flat component, offline tests): nothing to check."""
    res = {'job': [], 'groups': {}, 'block': {}, 'top': []}
    if occ is None:
        return res
    des = _design_of(occ)
    if des is None:
        return res
    items = res['job']
    _pf_try(items, 'the timeline', pf_timeline, des)
    _pf_try(items, 'the Lay Flat copies against their boards', pf_flats, occ, o)
    _pf_try(items, 'what the Lay Flat watches', pf_watch, occ, o)
    if not cheap:
        _pf_try(items, 'for boards in no Lay Flat', pf_loose, des, occ, o, gs)
    asis = bool(o.get('asis'))
    bit_lines = set()
    for g in gs:
        name = setup_name(job, g)
        gi = res['groups'].setdefault(name, [])
        bit = o.get('bit')
        names = bool(o.get('names')) and o.get('vbit') is not None
        if asis:                                # posted as it is: the bit the setup's through cut really uses
            s = next((x for x in cam.setups if x.name == name), None) if cam is not None else None
            if s is not None:
                bit = _op_tool(s, 'Through cut') or bit
                names = _op_tool(s, 'Part names') is not None
        tmp = []
        _pf_try(tmp, 'the bit against the dogbones', pf_bit, des, occ, o, bit)
        for b, t in tmp:                        # one line per bit, not per setup
            if t not in bit_lines:
                bit_lines.add(t)
                gi.append((b, t))
            elif b:
                gi.append((b, None))            # blocks this setup too, said once
        if not cheap and bit is not None:
            _pf_try(gi, 'what the bit cannot cut in %s' % name,
                    lambda g=g, bit=bit, names=names, name=name: [(b, '%s: %s' % (name, t))
                                                                  for b, t in pf_notcut(g, bit, names)])
    job_block = any(b for b, _ in items)
    for g in gs:
        name = setup_name(job, g)
        res['block'][name] = job_block or any(b for b, _ in res['groups'][name])
    every = items + [(b, t) for n in res['groups'] for b, t in res['groups'][n] if t]
    blocking = [t for b, t in every if b]
    warns = [t for b, t in every if not b]
    if not every:
        return res
    anyway = bool(o.get('anyway'))
    if blocking and anyway:
        head = ('! PRE-FLIGHT %s: "%s" IS TICKED: G-CODE WRITTEN DESPITE %s BELOW.'
                % (job.upper(), ANYWAY.upper(), 'THE PROBLEM' if len(blocking) == 1 else 'THESE %d PROBLEMS' % len(blocking)))
    elif blocking and o.get('write', True):
        head = ('! PRE-FLIGHT %s: G-CODE NOT WRITTEN, %s. Fix %s, or tick "%s" and run again.'
                % (job.upper(), 'A PROBLEM BELOW' if len(blocking) == 1 else '%d PROBLEMS BELOW' % len(blocking),
                   'it' if len(blocking) == 1 else 'them', ANYWAY))
    elif blocking:
        head = '! PRE-FLIGHT %s: fix %s before writing G-code.' % (job.upper(), 'this' if len(blocking) == 1 else 'these')
    else:
        head = 'Pre-flight %s: %s (G-code is written):' % (job, 'a warning' if len(warns) == 1 else '%d warnings' % len(warns))
    res['top'] = [head] + ['  ! ' + t for t in blocking] + ['  warning: ' + t for t in warns]
    return res


# ------------------------------------------------------------------------------------------------- read-back: do not cut
DNC = 'DO-NOT-CUT-'                         # prefix of a file whose read-back found a reason not to cut it (22 Dec 2026)
# read-back lines (nm_gcheck) that mean "do not cut this file", with when they count: None = always, 'held' = not when
# Hold-down is ticked (the user holds those down), 'slug' = not with Hold-down or 0 tabs per cut-out (taken out by
# hand, said before posting), 'order' = only when the setup was made with Holes first
DNC_LINES = ((re.compile(r'^! NAMES OFF THEIR BOARDS'), 'names off their boards', None),
             (re.compile(r'^! BOARDS? NOT HELD BY TABS'), 'boards not held by tabs', 'held'),
             (re.compile(r'^! CUT-OUTS? WITHOUT A TAB'), 'cut-outs without a tab', 'slug'),
             (re.compile(r'^! CUT-OUTS? NOT HELD'), 'cut-outs not held', 'held'),
             (re.compile(r'^! HOLES CUT AFTER THEIR BOARD'), 'holes cut after their board', 'order'),
             (re.compile(r'^! MIXED TOOLS'), 'mixed tools', None),
             # 21 Dec 2026 (nm_gcheck.check_basics): the zero, the depths, the stock, the units, Mach4
             (re.compile(r'^! CUTS INTO THE SPOILBOARD'), 'cuts into the spoilboard', None),
             (re.compile(r'^! (BOARDS?|HOLES?) NOT CUT FREE'), 'parts not cut free', None),
             (re.compile(r'^! CUTS OUTSIDE THE STOCK'), 'cuts outside the stock', None),
             (re.compile(r'^! Z0 = TOP OF THE STOCK|^! Z DATUM MIXED UP'), 'Z zero not on the spoilboard', None),
             (re.compile(r'^! (NO UNITS|MIXED UNITS|UNITS NOT AS POSTED)'), 'units', None),
             (re.compile(r'^! (NO WORK OFFSET|WORK OFFSET )'), 'work offset', None),
             (re.compile(r'^! INCREMENTAL MOVES'), 'incremental moves (G91)', None),
             (re.compile(r'^! MACH4 WILL STOP'), 'Mach4 would stop on it', None))


def dont_cut(lines, holddown=False, slugtabs=2, holesfirst=True):
    """The reasons in the read-back lines not to cut the file (DNC_LINES), in order, each once."""
    out = []
    for ln in lines:
        t = ln.strip()
        for rx, why, when in DNC_LINES:
            if not rx.match(t) or why in out:
                continue
            if when == 'held' and holddown:
                continue
            if when == 'slug' and (holddown or not slugtabs):
                continue
            if when == 'order' and not holesfirst:
                continue
            out.append(why)
    return out


WRITTEN = []                # G-code files written in this run (the report lists them when the run stops with an error)


def place(path, dest_dir, why, setup):
    """Moves a posted, read-back file from the scratch folder to the G-code folder: under its own name when the
    read-back found nothing against it, else as DO-NOT-CUT-<name> (never over another file: -2, -3 ...). An older
    file with the good name is never deleted or touched. Returns (final path, TOP line or None)."""
    os.makedirs(dest_dir, exist_ok=True)
    base = os.path.basename(path)
    good = os.path.join(dest_dir, base)
    if not why:
        shutil.move(path, good)
        WRITTEN.append(good)
        return good, None
    root, ext = os.path.splitext(base)
    bad = os.path.join(dest_dir, DNC + base)
    k = 2
    while os.path.exists(bad):
        bad = os.path.join(dest_dir, '%s%s-%d%s' % (DNC, root, k, ext))
        k += 1
    shutil.move(path, bad)
    WRITTEN.append(bad)
    line = ('! DO NOT CUT THE G-CODE OF %s: THE READ-BACK FOUND %s. SAVED AS %s, NOT UNDER ITS OWN NAME; fix it and run '
            'again.' % (setup.upper(), '; '.join(why).upper(), os.path.basename(bad)))
    if os.path.exists(good):
        line += (' An older %s from an earlier run is still in the folder (left as it was): it is not the file just '
                 'made.' % base)
    return bad, line


TOP = []                    # lines for the very top of the report (Execute puts them first): boards not held


def run_job(cam, job, occ, o, rep=None):
    """Makes the job's setups (and G-code when o['write']). Returns report lines (the boards not held by tabs and the
    pre-flight problems also go in TOP, for the top of the report). rep: a list to add the lines to as they come
    (22 Dec 2026: Execute passes its own, so a run that stops with an error still shows what it did)."""
    rep = [] if rep is None else rep
    if o.get('asis'):
        return post_as_is(cam, job, occ, o, rep)
    doc = doc_name()
    off = []
    gs = groups(occ, left=off)
    if off:
        rep.append(left_text(job, off))
    pf = gate(cam, job, occ, o, gs)             # pre-flight: blocking problems keep the G-code from being written
    TOP.extend(pf['top'])
    for g in gs:
        old = next((x for x in cam.setups if x.name == setup_name(job, g)), None)
        was = hand_edited(old)[0] if old is not None else None
        s, made = make_setup(cam, job, g, o)
        if was:
            made.insert(0, '! It had been changed by hand in Fusion: rebuilt, those changes are gone (tick "Post as '
                           'it is" to keep them next time)')
        k0, t0 = len(rep), len(TOP)             # this setup's report and top lines (for its job sheet)
        rep.append('%s (%d board%s%s):' % (s.name, len(g['boards']), '' if len(g['boards']) == 1 else 's',
                                         ', stock ' + g['stock'].name if g['stock'] else ''))
        rep += ['  ' + _bang(w) + w for w in check(g, _dia(o['bit']), o['names'] and o.get('vbit') is not None)]
        close = too_close(g, _dia(o['bit']))
        rep += ['  ! ' + w for w in close]
        rep += ['  ' + m for m in made]
        unheld = (PLANS.get(s.name) or {}).get('unheld') or [] if o['tabs'] else []
        hold = bool(unheld) and not o.get('holddown')
        if unheld:
            line = unheld_text(s.name, unheld, not hold, o['write'])
            TOP.append(line)
            rep.append('  ' + line)
        if not wait(cam, s):
            rep.append('  ! toolpaths still calculating: not posted')
            continue
        bad = ['%s: %s' % (op.name, op.error if op.hasError else 'no toolpath') for op in s.operations
               if op.hasError or not op.isToolpathValid]
        oc = (PLANS.get(s.name) or {}).get('offcut')
        # boards run together: the file would not cut them apart; an offcut line too near a board would cut into it;
        # a board without a hold (no tabs, or all on one edge) comes loose, unless Hold-down is ticked
        other = bad or close or (oc is not None and not oc.get('ok'))
        pf_stop = pf['block'].get(s.name) and not o.get('anyway')
        stop = other or hold or pf_stop
        warn = ['%s: %s' % (op.name, op.warning) for op in s.operations if op.hasWarning]
        rep += ['  ! ' + w for w in bad] + ['  warning ' + w for w in warn]
        tools = tools_of(s)
        rep += ['  ' + describe(tools[n]) for n in sorted(tools)]
        rep += ['  ' + w for w in feed_lines(s, tools)]     # a warning only: posting goes on
        if o['write'] and not stop:
            name = file_name(o['pattern'], doc, job, g, tools.keys(), s.name)
            # 22 Dec 2026: posted to a scratch folder and read back there; only then moved to the G-code folder,
            # as DO-NOT-CUT-<name> when the read-back found a reason not to cut it (an older good file is left alone)
            tmp = tempfile.mkdtemp(prefix='nm_post_')
            try:
                path = post(cam, s, o['post'], o['units'], tmp, name, tools)
                gaps = glue_gaps()
                dn = dress(path, o, g, tools, [measured_line(o, g, gaps)])     # 21 Dec 2026: header, tool comments
                at = len(rep)
                back = basics_check(path, g, o)     # 21 Dec 2026: datum, floor, cut free, envelope, units, Mach4 lint
                want = (PLANS.get(s.name) or {}).get('names')
                if o['names'] and o.get('vbit') is not None and want != 0:      # 0: no names op, nothing to look for
                    back += names_check(path, g, o, want)
                if o['tabs']:
                    back += tabs_check(path, s, g, o)
                    pl = (PLANS.get(s.name) or {}).get('slugs')
                    back += slugs_check(path, s, g, o, pl if isinstance(pl, list) else None)[0]
                back += order_check(path, o)
                if oc:
                    back += offcut_check(path, s, g, o)
                back += tools_check(path, o)
                rep += ['  ' + t for t in back]
                rep += ['  ' + t for t in dn]
                why = dont_cut(back, holddown=bool(o.get('holddown')), slugtabs=slug_opts(o)[1] if o['tabs'] else 0,
                               holesfirst=bool(o.get('holesfirst', True)))
                final, line = place(path, folder_of(o['folder'], doc, job), why, s.name)
                rep.insert(at, '  G-code: ' + final)
                if line:
                    TOP.append(line)
                    rep.append('  ' + line)
                else:                               # 21 Dec 2026: a fit log line per file kept under its own name
                    fl = fit_record(final, s, g, o, job, tools, gaps)
                    if fl:
                        rep.append('  ' + fl)
                jl = job_sheet(final, s, g, o, job, occ, back, rep[k0:at], pf['top'] + TOP[t0:], tools, why=why)
                if jl:
                    rep.insert(at + 1, '  ' + jl)
            finally:
                _drop_dir(tmp)
        elif o['write']:
            rep.append('  ! not posted: %s' % ('fix the errors above first' if other else 'boards not held by tabs (see the '
                                               'top): tick "Hold-down" if you hold them down yourself' if hold else
                                               'pre-flight problems (see the top): fix them, or tick "%s"' % ANYWAY))
    return rep


def _drop_dir(tmp):
    """Empties and removes a scratch folder of ours (only its own files; never fails)."""
    try:
        for f in os.listdir(tmp):
            try:
                os.remove(os.path.join(tmp, f))
            except Exception:
                pass
        os.rmdir(tmp)
    except Exception:
        pass


def _op_tool(s, start):
    """The tool of the setup's first operation whose name starts with `start` (None when there is none)."""
    for op in s.operations:
        if op.name.startswith(start):
            try:
                return op.tool
            except Exception:
                return None
    return None


def tab_diff(prog, cut_tool, dia_mm, st, origin):
    """What changed against NM's stored plan st (stored()): (removed, added, boards changed) tab counts over the
    boards and the cut-outs (a cut-out NM gave no tabs counts all its tabs as added). None without a plan."""
    import nm_gcheck
    tabs = st.get('tabs')
    if not isinstance(tabs, list):
        return None
    rm = add = ch = 0
    for r in nm_gcheck.check_tabs(prog, cut_tool=cut_tool, planned=tabs, origin=origin, cut_dia_mm=dia_mm)['boards']:
        if r['lifts'] is None or r['want'] is None:
            continue
        rm, add, ch = rm + max(0, r['want'] - r['lifts']), add + max(0, r['lifts'] - r['want']), ch + (r['lifts'] != r['want'])
    sl = st.get('slugs') if isinstance(st.get('slugs'), list) else []
    so = st.get('o') or {}
    for r in nm_gcheck.check_slugs(prog, cut_tool=cut_tool, min_mm=so.get('slugmin') or nm_gcheck.SLUG_MM,
                                   cut_dia_mm=dia_mm, planned=sl, origin=origin)['slugs']:
        want = r['want'] or 0
        rm, add, ch = rm + max(0, want - r['lifts']), add + max(0, r['lifts'] - want), ch + (r['lifts'] != want)
    return rm, add, ch


def post_as_is(cam, job, occ, o, rep=None):
    """"Post as it is" (21 Dec 2026): no rebuild. The job's NM setups as they are now (changed by hand in Fusion, say)
    are regenerated and posted with the NM header to a scratch folder, read back with every check (tabs: the tab rule
    + held, cut-outs, cut order, names, offcut, tools; and what changed against the plan stored on the setup), then
    moved to the G-code folder. A board or cut-out not held: the file is not kept unless Hold-down is ticked."""
    import nm_gcheck
    rep = [] if rep is None else rep
    doc = doc_name()
    off = []
    gs = groups(occ, left=off)
    if off:
        rep.append(left_text(job, off))
    pf = gate(cam, job, occ, o, gs)             # pre-flight (22 Dec 2026): as for a normal run
    TOP.extend(pf['top'])
    for g in gs:
        name = setup_name(job, g)
        s = next((x for x in cam.setups if x.name == name), None)
        if s is None:
            rep.append('! %s: no such setup to post as it is: run NM Sheet Setup without "Post as it is" first' % name)
            continue
        st = stored(s)
        ed, why = hand_edited(s)
        k0, t0 = len(rep), len(TOP)             # this setup's report and top lines (for its job sheet)
        rep.append('%s (posted as it is, %d board%s%s):' % (name, len(g['boards']), '' if len(g['boards']) == 1 else 's',
                                                           ', stock ' + g['stock'].name if g['stock'] else ''))
        rep.append('  ' + ('changed by hand in Fusion (%s)' % why if ed else 'as NM made it' if ed is False else
                           'cannot tell whether it was changed by hand (%s)' % why))
        if not st:
            rep.append('  NM\'s plan is not stored on it (made before 21 Dec 2026): tabs judged by the tab rule only')
        if not wait(cam, s):
            rep.append('  ! toolpaths still calculating: not posted')
            continue
        bad = ['%s: %s' % (op.name, op.error if op.hasError else 'no toolpath') for op in s.operations
               if op.hasError or not op.isToolpathValid]
        warn = ['%s: %s' % (op.name, op.warning) for op in s.operations if op.hasWarning]
        rep += ['  ! ' + w for w in bad] + ['  warning ' + w for w in warn]
        try:
            tools = tools_of(s)
        except Exception as e:
            rep.append('  ! %s' % e)
            continue
        rep += ['  ' + describe(tools[n]) for n in sorted(tools)]
        rep += ['  ' + w for w in feed_lines(s, tools)]
        vb_ = _op_tool(s, 'Part names')
        try:                                    # what the setup's bit cannot cut (22 Dec 2026; also in the pre-flight)
            rep += ['  ' + _bang(w) + w for w in check(g, _dia(_op_tool(s, 'Through cut') or o['bit']),
                                                      vb_ is not None)]
        except Exception:
            nm.log('sheet setup: as it is, not-cut check:\n' + traceback.format_exc())
        pf_stop = pf['block'].get(name) and not o.get('anyway')
        if bad or pf_stop or not o['write']:
            if o['write']:
                rep.append('  ! not posted: %s' % ('fix the errors above first' if bad else
                                                   'pre-flight problems (see the top): fix them, or tick "%s"' % ANYWAY))
            continue
        bit = _op_tool(s, 'Through cut') or o['bit']
        vb = _op_tool(s, 'Part names')
        so = st.get('o') or {}
        o2 = dict(o, bit=bit, vbit=vb, depth=so.get('depth') or o.get('depth'),
                  slugmin='%g mm' % (so.get('slugmin') or slug_opts(o)[0]))
        fname = file_name(o['pattern'], doc, job, g, tools.keys(), s.name)
        tmp = tempfile.mkdtemp(prefix='nm_asis_')
        try:
            path = post(cam, s, o['post'], o['units'], tmp, fname, tools)
            gaps = glue_gaps()
            dn = dress(path, o2, g, tools, [measured_line(o2, g, gaps)])     # 21 Dec 2026: header, tool comments
            prog = nm_gcheck.read(path)
            cut, dia = _num(bit), _dia(bit) * 10
            lines = basics_check(path, g, o2)       # 21 Dec 2026: datum, floor, cut free, envelope, units, Mach4 lint
            want = st.get('names')
            if vb is not None and want != 0:
                lines += names_check(path, g, o2, want)
            tr = nm_gcheck.check_tabs(prog, cut_tool=cut, planned=None, cut_dia_mm=dia)
            lines += tr['text']
            stext, sunheld, _r = slugs_check(path, s, g, o2, None)     # held is enough: the changes are the user's
            lines += stext
            lines += order_check(path, o2)
            if st.get('offcut'):
                PLANS[s.name] = dict(PLANS.get(s.name) or {}, offcut=st['offcut'])
                lines += offcut_check(path, s, g, o2)
            lines += nm_gcheck.check_tools(prog, cut)['text']
            d = tab_diff(prog, cut, dia, st, wcs_origin(s, g))
            unheld = list(tr['unheld']) + [u for u in sunheld]
            if d is not None:
                rm, add, ch = d
                lines.append('Against NM\'s plan: %s; %s' % (
                    'no tab changed' if not (rm or add) else 'you removed %d tab%s and added %d' % (
                        rm, '' if rm == 1 else 's', add),
                    'all boards and cut-outs still held' if not unheld else 'NOT ALL HELD (see above)'))
            at = len(rep)
            rep += ['  ' + t for t in lines]
            rep += ['  ' + t for t in dn]
            if unheld and not o.get('holddown'):
                line = unheld_text(s.name, unheld, False, True)
                TOP.append(line)
                rep.append('  ' + line)
                continue                        # the file stays in the scratch folder, removed below
            # 22 Dec 2026: a reason not to cut it -> DO-NOT-CUT-<name> (held problems only stop it without Hold-down,
            # above; holes after their board count when NM made the setup with Holes first)
            why = dont_cut(lines, holddown=bool(o.get('holddown')), slugtabs=so.get('slugtabs', 2),
                           holesfirst=bool(so.get('holesfirst', False)))
            dest, dline = place(path, folder_of(o['folder'], doc, job), why, s.name)
            rep.append('  G-code: ' + dest)
            if dline:
                TOP.append(dline)
                rep.append('  ' + dline)
            else:                                   # 21 Dec 2026: a fit log line per file kept under its own name
                fl = fit_record(dest, s, g, o2, job, tools, gaps)
                if fl:
                    rep.append('  ' + fl)
            if unheld:
                rep.append('  ' + unheld_text(s.name, unheld, True, True))
            jl = job_sheet(dest, s, g, dict(o2, tabs=bool(so.get('tabs', o.get('tabs')))), job, occ, lines,
                           rep[k0:at], pf['top'] + TOP[t0:], tools, asis=True, why=why)
            if jl:
                rep.append('  ' + jl)
        finally:
            _drop_dir(tmp)
    return rep


# ------------------------------------------------------------------------------------------------- job sheet
SHEETS = []                 # job sheets written in this run ("Open it after posting" opens them; 22 Dec 2026)


def _flat_src(occ):
    """{flat copy's body name: the board it copies} for the Lay Flats in the job's component (never raises)."""
    src = {}
    try:
        if occ is not None:
            for cf in _flat_feats(occ.component):
                for c, s_ in zip(_base_bodies(cf), _flat_sources(cf)):
                    if s_ is not None:
                        src[c.name] = s_
    except Exception:
        nm.log('sheet setup: job sheet names:\n' + traceback.format_exc())
    return src


def board_labels(occ, boards):
    """The boards' names for the job sheet: the name of the board each flat copy comes from; when that name is on
    more than one board (the drawers' Fronts), with its component's occurrence ("Front [middle (1)]"; ':1' dropped
    when the names stay apart without it), as NM Joint's edit list does. A copy whose board is not known: its own name
    (Fusion keeps those apart: "Left (1)")."""
    src = _flat_src(occ)

    def ctx(b):
        try:
            oc = src[b.name].assemblyContext if b.name in src else None
            return oc.name if oc is not None else None
        except Exception:
            return None
    base = [src[b.name].name if b.name in src else re.sub(r' \(\d+\)$', '', b.name) for b in boards]
    cnt = {}
    for n in base:
        cnt[n] = cnt.get(n, 0) + 1
    ctxs = [ctx(b) for b in boards]
    short = [re.sub(r':\d+$', '', c) if c else c for c in ctxs]
    use = short if len({c for c in short if c}) == len({c for c in ctxs if c}) else ctxs
    return ['%s [%s]' % (n, c) if cnt[n] > 1 and c else b.name for b, n, c in zip(boards, base, use)]


ASM = {}                    # assembly plans worked out in this run, per document (run_all clears it; 21 Dec 2026)
ASM_MATCH = ('Part numbers: no board on this sheet could be matched to a board in the assembly order, so no #numbers '
             'are shown. Match the parts by name.')


ASM_HIDDEN = ('No assembly order: the design has NM joints, but their boards are hidden (the order is worked out from '
              'the visible boards). Show the 3D model and run NM Sheet Setup again.')


def _has_nm_joints(des, feat_id):
    """The design has at least one NM Joint / NM Box feature (in any component). Never raises."""
    try:
        for comp in des.allComponents:
            for cf in comp.features.customFeatures:
                try:
                    if cf.definition.id == feat_id:
                        return True
                except Exception:
                    pass
    except Exception:
        pass
    return False


def _doc_key(des):
    try:
        return des.parentDocument.name
    except Exception:
        return ''


def assembly_html(occ, g, boards):
    """The job sheet's Assembly tab (21 Dec 2026): (html fragment, None) or (None, one line). nm_assembly.plan() of the
    whole design (once per run and document: ASM), html_fragment with numbers = {board key of the board each flat copy
    comes from: the part number the map gives that copy} (nm_jobsheet.part_numbers of the same boxes, so they match)
    and the boards not on this sheet marked "(other sheet)" (in another Lay Flat) or "(not laid flat)" (a board whose
    name is on a copy here that could not be tied to it: "(number not known: see Parts)"). A board key
    that is not in the plan falls back to the board's name only when that name is on one board in the plan and on one
    copy here. No joints in the plan: ASM_HIDDEN when the design has NM joint features (their boards hidden), else
    nm_jobsheet.ASM_NONE. Never raises: an error is the line (and the log)."""
    try:
        import nm_assembly, nm_jobsheet
        des = _design_of(occ)
        key = _doc_key(des)
        if key not in ASM:
            try:
                ASM[key] = nm_assembly.plan(des)
            except Exception as e:
                nm.log('sheet setup: assembly order:\n' + traceback.format_exc())
                ASM[key] = {'error': '%s: %s' % (type(e).__name__, e)}
        P = ASM[key]
        if not isinstance(P, dict):
            return None, nm_jobsheet.ASM_NONE
        if P.get('error'):
            return None, 'No assembly order: %s (see the NMJoinery log)' % P['error']
        if not P.get('joints'):
            if _has_nm_joints(des, nm_assembly.FEAT_ID):    # joints there, but their boards hidden: plan() reads
                return None, ASM_HIDDEN                    # visible bodies only
            return None, nm_jobsheet.ASM_NONE
        pk = P.get('boards') or {}
        by_name = {}
        for k, v in pk.items():
            by_name.setdefault(v.get('name'), []).append(k)
        nos = nm_jobsheet.part_numbers([b['box'] for b in boards])
        src = _flat_src(occ)
        here = [src[b.name].name if b.name in src else re.sub(r' \(\d+\)$', '', b.name) for b in g['boards']]
        numbers = {}
        for i, b in enumerate(g['boards']):
            k = None
            if b.name in src:
                try:
                    k = nm_assembly.board_key(src[b.name])
                except Exception:
                    k = None
            if k not in pk:
                ks = by_name.get(here[i]) or []
                k = ks[0] if len(ks) == 1 and here.count(here[i]) == 1 else None
            if k is not None and k not in numbers and i in nos:
                numbers[k] = nos[i]
        others = {}
        if numbers:
            flat_keys, flat_names = set(), set()
            try:
                for s_ in _flat_source_list(des):
                    try:
                        flat_keys.add(nm_assembly.board_key(s_))
                        flat_names.add(s_.name)
                    except Exception:
                        pass
            except Exception:
                nm.log('sheet setup: assembly order, Lay Flat boards:\n' + traceback.format_exc())
            for k, v in pk.items():
                if k not in numbers:
                    if v.get('name') in here:       # a copy here has that name but could not be tied to this board
                        others[k] = 'number not known: see Parts'
                    elif k in flat_keys or v.get('name') in flat_names:
                        others[k] = 'other sheet'
                    else:
                        others[k] = 'not laid flat'
        frag = nm_assembly.html_fragment(P, numbers, others)
        if not numbers and g['boards']:
            nm.log('sheet setup: assembly order: no board of %d on this sheet matched the plan (%d boards)' % (
                len(g['boards']), len(pk)))
            frag = '<p class="nm-asm-captured">%s</p>' % ASM_MATCH + frag
        return frag, None
    except Exception as e:
        try:
            nm.log('sheet setup: assembly order on the job sheet:\n' + traceback.format_exc())
        except Exception:
            pass
        return None, 'No assembly order: %s: %s (see the NMJoinery log)' % (type(e).__name__, e)


def sheet_data(s, g, o, job, occ, path, readback, report, top, tools, asis=False, why=()):
    """What nm_jobsheet.write needs (its docstring), from the design: the stock, every board's bottom outline and
    holes as nm_tabs reads them (board_outline / _loop_pieces, the same data the tab planner uses), grooves, the
    finger-tip-tab boards and the offcut line from the plan; all moved to the setup's XY (XY0 = the stock's front-left
    corner, wcs_origin), mm."""
    ox, oy = wcs_origin(s, g)
    sh = lambda pcs: [(k, [(x - ox, y - oy) for x, y in ps]) for k, ps in pcs]
    bbs = [g['stock'].boundingBox] if g.get('stock') else [b.boundingBox for b in g['boards']]
    x0, y0 = min(bb.minPoint.x for bb in bbs), min(bb.minPoint.y for bb in bbs)
    x1, y1 = max(bb.maxPoint.x for bb in bbs), max(bb.maxPoint.y for bb in bbs)
    z0, z1 = min(bb.minPoint.z for bb in bbs), max(bb.maxPoint.z for bb in bbs)
    stock = {'w': (x1 - x0) * 10, 'l': (y1 - y0) * 10, 't': (z1 - z0) * 10,
             'name': ('stock: ' + g['stock'].name) if g.get('stock') else 'stock: a box round the boards'}
    meas = measured_mm(o, g)                    # 21 Dec 2026: the sheet as measured, and what it does to the joints
    if meas is not None:
        try:
            import nm_fitlog
            stock['measured'] = meas
            stock['fit'] = nm_fitlog.advice(glue_gaps(), float(g['thick']), meas)[0]
        except Exception:
            nm.log('sheet setup: job sheet measured thickness:\n' + traceback.format_exc())
    pl = PLANS.get(s.name) or {}
    st = stored(s) if (asis or not pl) else {}
    tips = set((st.get('tips') if asis else None) or pl.get('tips') or st.get('tips') or [])
    labels = board_labels(occ, g['boards'])
    boards = []
    for b, lab in zip(g['boards'], labels):
        bb = b.boundingBox
        pieces, holes, grooves = None, [], []
        try:
            ol = board_outline(b)
            pieces = sh(ol[0]) if ol else None
        except Exception:
            nm.log('sheet setup: job sheet outline of %s:\n%s' % (b.name, traceback.format_exc()))
        try:
            f = bottom_face(b)
            for lp in (f.loops if f else []):
                if not lp.isOuter:
                    try:
                        holes.append(sh(_loop_pieces(b, lp)))
                    except Exception:
                        nm.log('sheet setup: job sheet hole in %s:\n%s' % (b.name, traceback.format_exc()))
        except Exception:
            nm.log('sheet setup: job sheet holes of %s:\n%s' % (b.name, traceback.format_exc()))
        try:
            by = {}
            for fl in floors(b):
                dep = round((bb.maxPoint.z - fl.boundingBox.minPoint.z) * 10, 1)
                by[dep] = by.get(dep, 0) + 1
            grooves = [(n, dep) for dep, n in sorted(by.items())]
        except Exception:
            grooves = []
        boards.append({'name': lab, 'body': b.name, 'pieces': pieces, 'holes': holes,
                       'box': (bb.minPoint.x * 10 - ox, bb.minPoint.y * 10 - oy, bb.maxPoint.x * 10 - ox,
                               bb.maxPoint.y * 10 - oy),
                       't': (bb.maxPoint.z - bb.minPoint.z) * 10, 'grooves': grooves, 'tip': b.name in tips})
    lines = []
    oc = pl.get('offcut') if pl else st.get('offcut')
    if asis and st.get('offcut'):
        oc = st['offcut']
    if isinstance(oc, dict) and 'c' in oc:
        k = oc['axis']
        pt = lambda a, b_: ((a if k == 'x' else b_) * 10 - ox, (b_ if k == 'x' else a) * 10 - oy)
        lines.append({'a': pt(oc['c'], oc['from']), 'b': pt(oc['c'], oc['to'])})
        sp = oc.get('split')
        if isinstance(sp, dict):
            for a in sp.get('at') or []:
                lines.append({'a': pt(sp['from'], a), 'b': pt(sp['to'], a)})
    bit, vbit = o.get('bit'), o.get('vbit')
    roles = {}
    try:
        roles[_num(bit)] = 'cutting bit: grooves, dados and the through cut (the boards out)'
    except Exception:
        pass
    try:
        if vbit is not None:
            roles[_num(vbit)] = 'V-bit: engraves the part names'
    except Exception:
        pass
    try:
        cut_dia = _dia(bit) * 10
    except Exception:
        cut_dia = None
    d = {'job': job, 'setup': s.name, 'doc': doc_name(), 'when': time.strftime('%d %b %Y %H:%M'), 'gcode': path,
            'asis': bool(asis), 'dnc': list(why or ()), 'stock': stock,
            'tools': [(n, describe(tools[n])) for n in sorted(tools)], 'roles': roles,
            'cut_tool': _num(bit) if bit is not None else None, 'cut_dia': cut_dia,
            'holddown': bool(o.get('holddown')), 'tabs_on': bool(o.get('tabs')), 'boards': boards, 'offcut': lines,
            'top': list(top or []), 'readback': list(readback or []), 'report': [r.strip() for r in report or []],
            'rapid_xy': float(o.get('rapidxy') or DEFAULTS['rapidxy']),
            'rapid_z': float(o.get('rapidz') or DEFAULTS['rapidz'])}
    if o.get('jsasm', False):                   # 21 Dec 2026: the Assembly tab (not there = off, as before)
        d['assembly'], d['assembly_msg'] = assembly_html(occ, g, boards)
    return d


def job_sheet(path, s, g, o, job, occ, readback, report, top, tools, asis=False, why=()):
    """Writes the job sheet of the posted file `path` next to it (o['jobsheet']; not there = off, as before 22 Dec 2026)
    and returns the report line ("Job sheet: <path>"), or a "!" line when it could not be written (the G-code is not
    affected; logged). None when job sheets are off."""
    if not o.get('jobsheet', False):
        return None
    try:
        import nm_jobsheet
        p = nm_jobsheet.write(sheet_data(s, g, o, job, occ, path, readback, report, top, tools, asis, why))
        SHEETS.append(p)
        return 'Job sheet: ' + p
    except Exception as e:
        nm.log('sheet setup: job sheet for %s:\n%s' % (path, traceback.format_exc()))
        return '! Job sheet not written (%s: %s, see the NMJoinery log); the G-code is not affected' % (
            type(e).__name__, e)


# ------------------------------------------------------------------------------------------------- dialog
def _cam():
    doc = adsk.core.Application.get().activeDocument
    return adsk.cam.CAM.cast(doc.products.itemByProductType('CAMProductType')) if doc else None


def _des():
    doc = adsk.core.Application.get().activeDocument
    return adsk.fusion.Design.cast(doc.products.itemByProductType('DesignProductType')) if doc else None


state = {'jobs': [], 'bits': [], 'vbits': [], 'posts': []}


def _picked_jobs(inputs):
    js = state['jobs']
    i = inputs.itemById('job').selectedItem.index
    return js if i == len(js) else [js[i]]


def _preview(inputs):
    box = inputs.itemById('info')
    if not state['jobs']:
        _text(box, 'No Lay Flat boards in this design: run NM Drawer / NM Cabinet with "Lay flat", or Lay Flat.')
        return
    try:
        bit = state['bits'][inputs.itemById('bit').selectedItem.index][1] if state['bits'] else None
        doc, pat = doc_name(), inputs.itemById('pattern').value
        rows = []
        bs = inputs.itemById('bit')
        if bs is not None and bs.selectedItem and bs.selectedItem.name.startswith(CLASH):
            rows.append('<b>\u26a0 This bit\'s number is a different bit in your NM Shop Library: pick your own '
                        'tool (OK stays off).</b>')
        asis = _val(inputs, 'asis', False)
        cam = _cam()
        if asis:
            rows.append('<b>Post as it is: no rebuild.</b> The setups below are posted as they are in Fusion now '
                        '(your changes kept) and every check runs on the file.')
        for job, occ in _picked_jobs(inputs):
            off = []
            gs = groups(occ, left=off)
            if off:
                rows.append('<b>%s</b>' % left_text(job, off))
            rows += preview_preflight(inputs, cam, job, occ, gs, bit, asis)
            for g in gs:
                old = next((x for x in cam.setups if x.name == setup_name(job, g)), None) if cam else None
                ed, why = hand_edited(old) if old is not None else (None, '')
                if asis:
                    rows.append('<b>%s</b>: %s' % (setup_name(job, g), 'no such setup yet: untick Post as it is'
                                                  if old is None else 'changed by hand (%s)' % why if ed else
                                                  'as NM made it' if ed is False else why))
                    continue
                if ed:
                    rows.append('<b>! NM Sheet Setup will rebuild %s and drop your hand edits (%s); tick Post as it '
                                'is to keep them.</b>' % (setup_name(job, g), why))
                nums = {_num(bit)} if bit else set()
                if inputs.itemById('names').value and state['vbits']:
                    nums.add(_num(state['vbits'][inputs.itemById('vbit').selectedItem.index][1]))
                rows.append('<b>%s</b>: %d board%s &rarr; %s' % (setup_name(job, g), len(g['boards']),
                            '' if len(g['boards']) == 1 else 's', file_name(pat, doc, job, g, nums, setup_name(job, g))))
                if bit:
                    rows += ['&nbsp;&nbsp;' + _bang(w) + w for w in check(g, _dia(bit), inputs.itemById('names').value
                                                                 and bool(state['vbits']))]
                    ht = holes_text(g, _dia(bit), inputs)
                    if ht:
                        rows.append('&nbsp;&nbsp;' + ht)
                    oc, og = inputs.itemById('offcut'), inputs.itemById('ogap')
                    if oc is not None and oc.value and og is not None and og.isValidExpression and og.value > 0:
                        pl = offcut_plan(g, _dia(bit), og.value)
                        bang = '! ' if pl.get('short') else ''
                        rows.append('&nbsp;&nbsp;' + (bang + 'Offcut line: none, ' + pl['skip'] if 'skip' in pl
                                                      else offcut_text(pl)))
                        os_, op_ = inputs.itemById('osplit'), inputs.itemById('opiece')
                        if ('skip' not in pl and os_ is not None and os_.value and op_ is not None
                                and op_.isValidExpression and op_.value >= SPLIT_MIN - EPS):
                            sp = split_plan(pl, op_.value)
                            rows.append('&nbsp;&nbsp;' + ('Offcut splits: none, ' + sp['skip'] if 'skip' in sp
                                                          else split_text(pl, sp)))
        _text(box, '<br>'.join(rows))
    except Exception:
        _text(box, 'Preview failed (see the NMJoinery log).')
        nm.log('sheet setup preview:\n' + traceback.format_exc())


def preview_preflight(inputs, cam, job, occ, gs, bit, asis):
    """The pre-flight check in the dialog (22 Dec 2026): the cheap items (timeline, Lay Flat copies and watches, the
    bit against the dogbones), worked out again only when the job, bit or a tolerance changed. Rows (HTML)."""
    try:
        o = {'bit': bit, 'asis': asis, 'write': _val(inputs, 'write', True), 'anyway': _val(inputs, 'anyway', False),
             'names': False, 'vbit': None, 'pf_vol': _val(inputs, 'pf_vol', DEFAULTS['pf_vol']),
             'pf_size': '%g mm' % (_val(inputs, 'pf_size', 0.02) * 10), 'pf_bit': '%g mm' % (_val(inputs, 'pf_bit', 0.005) * 10)}
        key = (job, describe(bit) if bit is not None else '', asis, o['pf_vol'], o['pf_size'], o['pf_bit'])
        cache = state.setdefault('pf', {})
        if key not in cache:
            cache.clear()
            cache[key] = gate(cam, job, occ, o, gs, cheap=True)
        res = cache[key]
        every = res['job'] + [(b, t) for n in res['groups'] for b, t in res['groups'][n] if t]
        if not every:
            return []
        out = []
        for b, t in every:
            out.append(('<b>! Pre-flight: %s</b>' % t) if b else 'Pre-flight warning: %s' % t)
        if any(b for b, _ in every):
            out.append('<b>%s</b>' % ('"%s" is ticked: the G-code is written anyway.' % ANYWAY if o['anyway'] else
                                      'No G-code is written while these stand (or tick "%s").' % ANYWAY))
        return out
    except Exception:
        nm.log('sheet setup: pre-flight preview:\n' + traceback.format_exc())
        return ['Pre-flight: could not check here (see the NMJoinery log); it runs again on OK.']


def _val(inputs, k, default):
    """An input's value (a bool / integer / length in cm), default when it is not there."""
    i = inputs.itemById(k)
    if i is None:
        return default
    try:
        return i.value
    except Exception:
        return default


def _loop_dims_mm(lp):
    """(width, length) of a loop's box in mm."""
    bb = None
    for e in lp.edges:
        if bb is None:
            bb = e.boundingBox.copy()
        else:
            bb.combine(e.boundingBox)
    if bb is None:
        return 0.0, 0.0
    return (bb.maxPoint.x - bb.minPoint.x) * 10, (bb.maxPoint.y - bb.minPoint.y) * 10


def holes_text(g, dia, inputs):
    """The preview line on holes and cut-outs (21 Dec 2026): how many, cut first or not, how many slugs get tabs."""
    hf = hole_faces(g, dia)
    loops = [lp for f in hf for lp in f.loops if not lp.isOuter and _loop_size(lp) >= dia - EPS]
    if not loops:
        return ''
    first = _val(inputs, 'holesfirst', True)
    txt = '%d hole%s in %d board%s, %s' % (len(loops), '' if len(loops) == 1 else 's', len(hf),
                                           '' if len(hf) == 1 else 's', 'cut first (Through cut, inside)' if first
                                           else '! cut with their board\'s outline (Holes first is off)')
    if _val(inputs, 'tabs', False):
        mn = _val(inputs, 'slugmin', 5.0) * 10
        n = int(_val(inputs, 'slugtabs', 2))
        big = sum(1 for lp in loops if min(_loop_dims_mm(lp)) >= mn - 1e-6)
        if big:
            txt += '; %d cut-out%s bigger than %g mm: %s' % (big, '' if big == 1 else 's', mn,
                                                            '%d tab%s each' % (n, '' if n == 1 else 's') if n else
                                                            '! no tabs (Tabs per cut-out 0): they come loose')
    return txt


class Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            load()
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False
            cmd.setDialogInitialSize(640, 600)
            cmd.setDialogMinimumSize(560, 520)  # wide enough for the long bit names (a narrow dialog cut them off)
            inputs = cmd.commandInputs
            cam, des = _cam(), _des()
            state['jobs'] = jobs(des) if des else []
            state['pf'] = {}                    # the preview's pre-flight results: worked out afresh each time
            state['bits'] = bits(cam, bool(last.get('otherlibs'))) if cam else []
            import nm_trace
            state['vbits'] = nm_trace.tools(cam) if cam else []
            state['posts'] = posts(cam) if cam else []
            dd = lambda id_, label, items, want, tip: _dd(inputs, id_, label, items, want, tip)
            js = [j for j, _ in state['jobs']] + (['All (%d jobs)' % len(state['jobs'])] if len(state['jobs']) > 1 else [])
            dd('job', 'Boards', js, last['job'], 'Boards: the Lay Flat boards to set up (one "Flat ..." component per job).')
            inputs.addBoolValueInput('asis', 'Post as it is', True, '', False).tooltip = (
                'Post the setups NM Sheet Setup made before, as they are now in Fusion, without rebuilding them: '
                'keeps what you changed by hand (tabs taken off or added, passes added). The G-code gets the NM '
                'header and every check runs on it; the tabs are judged by the tab rule and whether every board and '
                'cut-out is held, with what you changed against NM\'s plan. Starts unticked every time, so a changed '
                'design is never posted from old setups by mistake.')
            want = default_bit(state['bits'], last['bit'], _doc_bit_mm(des))
            dd('bit', 'Bit', [lb for lb, _ in state['bits']], want,
               'Cutting bit: cuts the grooves, dados and the boards out. Its feeds and speeds come from the tool '
               'library. Your NM Shop Library comes first; a bit marked \u26a0 has a number that is a different bit '
               'in your library and cannot be used.')
            if shop_found[0]:
                inputs.addBoolValueInput('otherlibs', 'Other libraries', True, '', bool(last.get('otherlibs'))).tooltip = (
                    'Also list the vendor catalogues (BitsBits, Whiteside ...). Their tools are all numbered T1: a '
                    'number that is a different bit in your NM Shop Library is marked \u26a0 and cannot be used.')
            add_measured_inputs(inputs)         # 21 Dec 2026: the sheet as measured, effective glue gap
            v = inputs.addValueInput('stepdown', 'Step', 'mm', adsk.core.ValueInput.createByString(last['stepdown']))
            v.tooltip = 'Through-cut stepdown: deepest pass of the through cut. With a compression bit the first pass should go past its up-cut tip.'
            v = inputs.addValueInput('gstep', 'Groove', 'mm', adsk.core.ValueInput.createByString(last['gstep']))
            v.tooltip = 'Groove stepdown: deepest pass in grooves and dados.'
            b = inputs.addBoolValueInput('tabs', 'Tabs', True, '', last['tabs'])
            b.tooltip = ('Holding tabs on the through cut, 8 mm wide and 3.2 mm (1/8") high: on the straight outside '
                         'edges of each board, in the middle of a finger tip, never in a notch or a corner. How many: '
                         'see Density and Least spacing, at least 2, both long sides held; big cut-outs get their own '
                         '(Tab cut-outs over). The last pass is a thin 0.06". The tab '
                         'spots are points in the "NM tab points" sketch: drag one and regenerate to move it. '
                         'A board with fingers on every side (too short for 8 mm tabs) gets 4 mm tabs on '
                         'its finger tips, in its own through cut ("Through cut, finger-tip tabs"). '
                         'Off with a vacuum table or screws.')
            import nm_tabs
            inputs.addBoolValueInput('holddown', 'Hold-down', True, '', False).tooltip = (
                'I hold down myself (screws, tape, vacuum) every board the tabs cannot hold: one that gets no tab, '
                'or tabs on one edge only (it can pivot). Without this tick no G-code is written for a setup with '
                'such a board; the report names it at the top. Starts unticked every time.')
            dd('tabn', 'Density', list(nm_tabs.DENSITIES), last['tabn'],
               'How many tabs: Normal = one per 100 mm of board edge, mostly on the long sides, never closer than '
               'Least spacing on a side (short ends up to 150 mm get none once each long side has 3, under 95 mm once '
               'it has 2). Fewer = one per 300 mm (the old Normal), More = one per '
               '70 mm, Most = one per 55 mm. Boards longer than about 400 mm: the spacing grows to about 200 mm '
               '(More 150, Most 110). Where they go stays the same: straight outside edges only, never in a '
               'notch, a corner or on a curve. More tabs hold better, more to sand off.')
            v = inputs.addValueInput('tabgap', 'Least spacing', 'mm', adsk.core.ValueInput.createByString(last['tabgap']))
            v.tooltip = ('Least tab spacing: two tabs on one side of a board are never closer than this (a 340 mm side '
                         'with 85 mm: 4 tabs). Short ends up to 150 mm get none once each long side has 3. Prefilled '
                         'from Density (Normal 85, More 70, Most 55 mm); not used with Fewer.')
            v = inputs.addValueInput('slugmin', 'Tab cut-outs over', 'mm', adsk.core.ValueInput.createByString(last['slugmin']))
            v.tooltip = ('A hole whose piece (the slug that falls out, a drawer opening say) is at least this both ways '
                         'gets tabs, so it cannot come loose and be thrown by the bit in the last pass. Smaller holes: '
                         'no tabs.')
            v = inputs.addIntegerSpinnerCommandInput('slugtabs', 'Tabs per cut-out', 0, 8, 1, int(last['slugtabs']))
            v.tooltip = ('Tabs on each big cut-out: on its two long sides, in the middle of the longest straight edge '
                         '(never in a finger slot). 2 holds it; 0 = none (take the slugs out yourself before the last '
                         'pass).')
            inputs.addBoolValueInput('holesfirst', 'Holes first', True, '', last['holesfirst']).tooltip = (
                'Cut every hole and cut-out in its own through cut ("Through cut, inside") before the board outlines, '
                'while each board is still held by the sheet. Off: holes are cut with their board\'s outline, often '
                'after it.')
            inputs.addBoolValueInput('offcut', 'Offcut', True, '', last['offcut']).tooltip = (
                'Straight through cut across the sheet past the farthest board, so the leftover comes off as a clean '
                'offcut')
            v = inputs.addValueInput('ogap', 'Gap', 'mm', adsk.core.ValueInput.createByString(last['ogap']))
            v.tooltip = ('Offcut gap: from the nearest board edge to the near edge of the offcut cut. Same bit, depths '
                         'and passes as the through cut, no tabs; cut last.')
            inputs.addBoolValueInput('osplit', 'Split', True, '', last['osplit']).tooltip = (
                'Split the leftover into even pieces with straight lines square to the offcut line, so it comes off '
                'in handy, usable pieces. They are cut before the offcut line, while the leftover is still held by '
                'the sheet; no tabs.')
            v = inputs.addValueInput('opiece', 'Max piece', 'mm', adsk.core.ValueInput.createByString(last['opiece']))
            v.tooltip = ('Widest piece: the leftover\'s width is cut into as few even pieces as keep each one no wider '
                         'than this (a 1220 mm sheet with 650 mm: 2 pieces of 610 mm). At least 150 mm.')
            inputs.addBoolValueInput('names', 'Names', True, '', last['names']).tooltip = (
                'Engrave part names: each board\'s name with the V-bit (the visible "<board> name" wires).')
            dd('vbit', 'V-bit', [lb for lb, _ in state['vbits']], last['vbit'], 'V-bit: the 60 deg V-bit for the names.')
            v = inputs.addValueInput('depth', 'Depth', 'mm', adsk.core.ValueInput.createByString(last['depth']))
            v.tooltip = 'Name depth: how deep the V-bit engraves the names.'
            pl = [lb for lb, _ in state['posts']]
            dd('post', 'Post', pl, last['post'] if last['post'] in pl else    # saved post gone: the Avid one
               next((lb for lb in pl if 'avid' in lb.lower()), ''), 'Post processor: writes the G-code.')
            dd('units', 'Units', [u for u, _ in UNITS], UNITS[_units_index(last['units'])][0],
               'G-code units: Avid / Mach4 machines run in inches.')
            s = inputs.addStringValueInput('pattern', 'File', last['pattern'])
            s.tooltip = ('File name. Fields: %s. {sheet} is "-sheet1", "-sheet2" ... only when a thickness needs more than one '
                         'sheet. Spaces become dashes.' % FIELDS)
            s = inputs.addStringValueInput('folder', 'Folder', last['folder'])
            s.tooltip = 'Folder: where the G-code goes. {job} and {doc} are filled in; the folder is made if needed.'
            inputs.addBoolValueInput('browse', 'Browse', False, '', False).tooltip = 'Choose the folder for the G-code.'
            inputs.addBoolValueInput('write', 'Write', True, '', last['write']).tooltip = (
                'Write the G-code now (and read it back: names and tabs checked).')
            inputs.addBoolValueInput('gtrim', 'Short tool comments in the G-code', True, '',
                                     bool(last['gtrim'])).tooltip = (
                'The Avid post prints the tool\'s whole comment from the tool library (for T2 seven lines of dated '
                'notes) after every tool change. With this ticked only its first line stays, with a note that the rest '
                'is in the tool library. The tool library itself is not changed.')
            inputs.addBoolValueInput('jobsheet', 'Job sheet (HTML next to the G-code)', True, '',
                                     bool(last['jobsheet'])).tooltip = (
                'For every G-code file written, a page next to it with the same name + .html: the zero (Z0 = '
                'spoilboard, XY0 = front-left corner), the stock, each tool by number and full description with its '
                'speeds and feeds, the estimated run time, a map of the sheet with every part numbered and the tabs, '
                'the parts list and every check. Opens on the phone (Files / Dropbox) and prints for the garage.')
            inputs.addBoolValueInput('jsopen', 'Open it after posting', True, '', bool(last['jsopen'])).tooltip = (
                'Open each job sheet in your web browser as soon as it is written.')
            inputs.addBoolValueInput('anyway', ANYWAY, True, '', False).tooltip = (
                'Before any G-code is written, the design is checked (pre-flight): timeline items with an error, Lay '
                'Flat copies that no longer match their boards, a Lay Flat that does not follow all its boards, a bit '
                'bigger than the one the dogbones were made for, and parts of boards the bit cannot cut. Any of those '
                'stops the G-code (the problems are listed at the top of the report). Tick this only when you have '
                'looked at each problem and want the G-code anyway. Starts unticked every time.')
            add_preflight_inputs(inputs)
            add_jobsheet_inputs(inputs)
            add_fitlog_inputs(inputs)           # 21 Dec 2026: the last 3 fit log lines with their verdict
            inputs.addBoolValueInput('shaper', 'Show NM Shaper Export', True, '', last['shaper']).tooltip = (
                'Shaper Origin export button in SOLID > CREATE. Untick to hide it.')
            inputs.addTextBoxCommandInput('info', '', '', 8, True).isFullWidth = True
            _show(inputs)
            _preview(inputs)
            for ev, h in ((cmd.execute, Execute()), (cmd.inputChanged, Changed()), (cmd.validateInputs, Validate())):
                ev.add(h)
                nm.handlers.append(h)
        except Exception:
            nm.log('sheet setup dialog failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Sheet Setup failed:\n' + traceback.format_exc())


def _thicks():
    """The thickness groups of every Lay Flat job in the design (strings as groups() gives them: '12', '18.5'), thinnest
    first."""
    out = set()
    for job, occ in state.get('jobs') or []:
        try:
            out |= {g['thick'] for g in groups(occ)}
        except Exception:
            nm.log('sheet setup: thickness groups of %s:\n%s' % (job, traceback.format_exc()))
    try:
        return sorted(out, key=float)
    except Exception:
        return sorted(out)


def add_measured_inputs(inputs):
    """Measured thickness (21 Dec 2026): per thickness group, typed (blank = the model's), remembered per group; the
    effective glue gap per side shown under it (yellow outside 0.2 to 0.45 mm, with plain advice)."""
    state['thicks'] = _thicks()
    state['mthick'] = dict(last.get('mthick') or {})
    state['gaps'] = glue_gaps()
    ks = state['thicks']
    d = _dd(inputs, 'mt_grp', 'Sheet', ['%s mm sheets' % k for k in ks] or ['(no boards)'],
            '%s mm sheets' % ks[0] if ks else '(no boards)',
            'Which sheets the measured thickness below is for (one value per thickness).')
    d.isVisible = len(ks) > 1
    v = inputs.addStringValueInput('mthick', 'Measured thickness', state['mthick'].get(ks[0], '') if ks else '')
    v.tooltip = ('Measure the sheet with calipers in 3 places and type the average (e.g. 12.3 mm, or 0.485 in). Blank = '
                 'the model\'s thickness. It goes in the G-code header, the job sheet and the fit log, and the glue gap '
                 'per side it leaves in the joints is shown below. Remembered for each thickness.')
    inputs.addTextBoxCommandInput('mt_info', '', '', 3, True).isFullWidth = True
    _mt_show(inputs)


def _mt_key(inputs):
    ks = state.get('thicks') or []
    if not ks:
        return None
    d = inputs.itemById('mt_grp')
    i = d.selectedItem.index if d is not None and d.selectedItem else 0
    return ks[i] if 0 <= i < len(ks) else ks[0]


def mt_text(key, typed, gaps):
    """(HTML, valid) for the measured-thickness box: what the typed value does to the joints (nm_fitlog.advice),
    yellow when the effective glue gap is outside 0.2 to 0.45 mm; an unreadable value is invalid (OK stays off)."""
    import nm_fitlog
    if key is None:
        return 'No Lay Flat boards: nothing to measure.', True
    try:
        m = nm_fitlog.parse_mm(typed)
    except ValueError as e:
        return '<span style="color:#c08a00"><b>Measured thickness: %s.</b> Fix it or clear the field.</span>' % e, False
    txt, warn = nm_fitlog.advice(gaps, float(key), m)
    dn = nm_fitlog.depth_note(float(key), m)
    html = txt + ((' ' + dn) if dn else '')
    return ('<span style="color:#c08a00"><b>%s</b></span>' % html) if warn else html, True


def _mt_show(inputs):
    box = inputs.itemById('mt_info')
    if box is None:
        return
    k = _mt_key(inputs)
    html, _ok = mt_text(k, state['mthick'].get(k, '') if k else '', state.get('gaps') or [])
    _text(box, html)


def mt_values(keys=None):
    """{thickness: mm} of the typed values that read (o['mthick']); blank ones left out."""
    import nm_fitlog
    out = {}
    for k, v in (state.get('mthick') or {}).items():
        if keys is not None and k not in keys:
            continue
        try:
            m = nm_fitlog.parse_mm(v)
        except ValueError:
            continue
        if m is not None:
            out[k] = m
    return out


FIT_BLANK = '-'             # the fit log dropdown's "not said yet" (Fusion's lists show an empty name badly)


def add_fitlog_inputs(inputs):
    """Fit log (21 Dec 2026), folded: the last 3 lines of nm_fitlog.jsonl, each with a dropdown (- / too tight /
    good / too loose) that writes the verdict back at once."""
    import nm_fitlog
    g = inputs.addGroupCommandInput('g_fit', 'Fit log')
    g.isExpanded = False
    c = g.children
    try:
        ents = nm_fitlog.last(3)
    except Exception:
        ents = []
    state['fit'] = [e.get('id') if e.get('id') else i for i, e in ents]
    for n, (i, e) in enumerate(ents):
        lab = nm_fitlog.label(e)
        cur = e.get('verdict') if e.get('verdict') in nm_fitlog.VERDICTS else ''
        names = [FIT_BLANK] + list(nm_fitlog.VERDICTS[1:])
        d = c.addDropDownCommandInput('fit%d' % n, lab.split(' \u00b7 ')[0] + ' ' + str(e.get('job') or ''),
                                      adsk.core.DropDownStyles.TextListDropDownStyle)
        for x in names:
            d.listItems.add(x, x == (cur or FIT_BLANK))
        d.tooltip = ('How did the joints of this cut fit? %s. Saved to the fit log at once (nm_fitlog.jsonl next to the '
                     'add-in), or tell Claude.' % lab)
    c.addTextBoxCommandInput('fit_info', '', ('Each G-code file NM writes adds a line to the fit log (sheet, measured '
                                              'thickness, bit, glue gap). Pick how the joints fitted; it is saved at '
                                              'once.') if ents else
                             'No fit log yet: each G-code file NM writes adds a line here.', 2, True).isFullWidth = True
    return g


def fit_changed(inp):
    """A fit log dropdown changed: writes its verdict back (never raises)."""
    try:
        import nm_fitlog
        n = int(inp.id[3:])
        key = (state.get('fit') or [])[n]
        v = inp.selectedItem.name if inp.selectedItem else FIT_BLANK
        ok = nm_fitlog.set_verdict(key, '' if v == FIT_BLANK else v)
        box = inp.parentCommand.commandInputs.itemById('fit_info')
        if box is not None:
            _text(box, ('Saved: %s.' % ('cleared' if v == FIT_BLANK else v)) if ok else
                  'Not saved: the fit log could not be written (see the NMJoinery log).')
        if not ok:
            nm.log('sheet setup: fit log verdict not written for %s' % key)
    except Exception:
        nm.log('sheet setup: fit log verdict:\n' + traceback.format_exc())


def add_preflight_inputs(inputs):
    """The pre-flight tolerances (22 Dec 2026), in their own group, folded away; remembered."""
    g = inputs.addGroupCommandInput('g_pre', 'Pre-flight checks')
    g.isExpanded = False
    c = g.children
    v = c.addFloatSpinnerCommandInput('pf_vol', 'Copy volume within', '', 0.0, 20.0, 0.1, float(last['pf_vol']))
    v.tooltip = ('Lay Flat copies: a flat copy whose volume differs from its board by more than this many percent '
                 'no longer matches it (the board changed after Lay Flat): no G-code. 0.5 % catches a 12 mm board made '
                 '0.1 mm thicker.')
    v = c.addValueInput('pf_size', 'Copy sizes within', 'mm', adsk.core.ValueInput.createByString(last['pf_size']))
    v.tooltip = ('Lay Flat copies: a flat copy whose length, width or thickness (whichever way it lies) differs from '
                 'its board by more than this no longer matches it: no G-code.')
    v = c.addValueInput('pf_bit', 'Bit over dogbones', 'mm', adsk.core.ValueInput.createByString(last['pf_bit']))
    v.tooltip = ('The cutting bit may be at most this much bigger than the bit the dogbones and T-bones were made '
                 'for (each NM joint\'s bit, or nmj_bit). A bigger bit leaves the inside corners round and the '
                 'fingers will not seat: no G-code.')
    v = c.addValueInput('pf_thick', 'Loose board thickness', 'mm', adsk.core.ValueInput.createByString(last['pf_thick']))
    v.tooltip = ('A visible body this close to the thickness of one of the job\'s sheets, that is in no Lay Flat, is '
                 'named as a warning (a board you may have forgotten to lay flat: it would not be cut). Only a '
                 'warning.')
    return g


def add_jobsheet_inputs(inputs):
    """The job sheet's run-time rapids (22 Dec 2026) and the Assembly tab tick (21 Dec 2026), in their own group "Job
    sheet", folded away; remembered."""
    g = inputs.addGroupCommandInput('g_js', 'Job sheet')
    g.isExpanded = False
    c = g.children
    v = c.addFloatSpinnerCommandInput('rapidxy', 'Rapid XY (in/min)', '', 1.0, 5000.0, 10.0, float(last['rapidxy']))
    v.tooltip = ('How fast the machine moves in X and Y when it is not cutting (a rapid), in inches per minute. Used '
                 'only for the run time on the job sheet. Avid PRO: 600.')
    v = c.addFloatSpinnerCommandInput('rapidz', 'Rapid Z (in/min)', '', 1.0, 5000.0, 10.0, float(last['rapidz']))
    v.tooltip = ('How fast the machine moves up and down when it is not cutting, in inches per minute. Used only for '
                 'the run time on the job sheet. Avid PRO: 200.')
    c.addBoolValueInput('jsasm', 'Assembly order on the job sheet', True, '', bool(last['jsasm'])).tooltip = (
        'Adds a tab "Assembly" to each job sheet: the suggested order to glue the design up, worked out from its NM '
        'joints (the same as NM Check\'s assembly order). Each board cut from that sheet has its number from the sheet '
        'map (#7), boards from another sheet are marked "(other sheet)". A suggestion only: dry fit first.')
    return g


def _dd(inputs, id_, label, items, want, tip):
    d = inputs.addDropDownCommandInput(id_, label, adsk.core.DropDownStyles.TextListDropDownStyle)
    pick = next((i for i, x in enumerate(items) if x == want), 0)
    for i, x in enumerate(items):
        d.listItems.add(x, i == pick)
    d.tooltip = tip
    return d


def _show(inputs):
    on = inputs.itemById('names').value
    for k in ('vbit', 'depth'):
        _vis(inputs.itemById(k), on)
    _vis(inputs.itemById('ogap'), inputs.itemById('offcut').value)
    if inputs.itemById('osplit') is not None:
        _vis(inputs.itemById('osplit'), inputs.itemById('offcut').value)
        _vis(inputs.itemById('opiece'), inputs.itemById('offcut').value and inputs.itemById('osplit').value)
    if inputs.itemById('tabn') is not None:
        _vis(inputs.itemById('tabn'), inputs.itemById('tabs').value)
    tb = inputs.itemById('tabs').value
    tn = inputs.itemById('tabn')
    for k in ('slugmin', 'slugtabs'):
        if inputs.itemById(k) is not None:
            _vis(inputs.itemById(k), tb)
    if inputs.itemById('tabgap') is not None:
        _vis(inputs.itemById('tabgap'), tb and not (tn is not None and tn.selectedItem and tn.selectedItem.name == 'Fewer'))
    if inputs.itemById('holddown') is not None:
        _vis(inputs.itemById('holddown'), inputs.itemById('tabs').value)
    js = inputs.itemById('jobsheet')
    if js is not None and inputs.itemById('jsopen') is not None:
        _vis(inputs.itemById('jsopen'), js.value)
    if js is not None and inputs.itemById('jsasm') is not None:
        _vis(inputs.itemById('jsasm'), js.value)


def _show_shaper(on):
    """The tick "Show NM Shaper Export": saved at once and the button shown / hidden in SOLID > CREATE."""
    last['shaper'] = bool(on)
    save()
    try:
        import sys, importlib
        m = sys.modules.get('nm_shaper') or importlib.import_module('nm_shaper')
        m.set_shown(bool(on))
    except Exception:
        nm.log('sheet setup: Shaper Export button not changed:\n' + traceback.format_exc())


class Changed(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        try:
            inputs = args.input.parentCommand.commandInputs
            if args.input.id == 'browse':
                dlg = nm.ui.createFolderDialog()
                dlg.title = 'Folder for the G-code'
                if dlg.showDialog() == adsk.core.DialogResults.DialogOK:
                    inputs.itemById('folder').value = dlg.folder
                return
            if args.input.id == 'otherlibs':   # rebuild the Bit list, keep the pick if it is still there
                dd_ = inputs.itemById('bit')
                cur = dd_.selectedItem.name if dd_.selectedItem else ''
                cam = _cam()
                state['bits'] = bits(cam, args.input.value) if cam else []
                labs = [lb for lb, _ in state['bits']]
                pick = cur if cur in labs else default_bit(state['bits'], cur, _doc_bit_mm(_des()))
                dd_.listItems.clear()
                for lb in labs:
                    dd_.listItems.add(lb, lb == pick)
                _preview(inputs)
                return
            if args.input.id == 'shaper':      # at once (saved now: Cancel keeps it too), not on OK
                _show_shaper(args.input.value)
                return
            if args.input.id == 'mt_grp':      # 21 Dec 2026: show that thickness's own measured value
                k = _mt_key(inputs)
                f = inputs.itemById('mthick')
                if f is not None and k is not None and f.value != state['mthick'].get(k, ''):
                    f.value = state['mthick'].get(k, '')
                _mt_show(inputs)
                return
            if args.input.id == 'mthick':
                k = _mt_key(inputs)
                if k is not None:
                    state['mthick'][k] = args.input.value.strip()
                _mt_show(inputs)
                return
            if re.match(r'^fit\d$', args.input.id):  # a fit log verdict: written at once (Cancel keeps it too)
                fit_changed(args.input)
                return
            if args.input.id == 'tabn':         # the least spacing prefilled from the density (typed values kept until then)
                import nm_tabs
                d = inputs.itemById('tabn').selectedItem.name
                gi = inputs.itemById('tabgap')
                if gi is not None and d in nm_tabs.MIN_GAP_MM:
                    gi.value = nm_tabs.MIN_GAP_MM[d] / 10.0
            if args.input.id in ('names', 'offcut', 'tabs', 'osplit', 'tabn', 'jobsheet'):
                _show(inputs)
            if args.input.id in ('job', 'bit', 'names', 'vbit', 'pattern', 'offcut', 'ogap', 'osplit', 'opiece',
                                 'tabs', 'slugmin', 'slugtabs', 'holesfirst', 'asis', 'anyway', 'pf_vol', 'pf_size',
                                 'pf_bit', 'write'):
                _preview(inputs)
        except Exception:
            nm.log('sheet setup dialog:\n' + traceback.format_exc())


class Validate(adsk.core.ValidateInputsEventHandler):
    def notify(self, args):
        try:
            i = args.inputs
            ok = bool(state['jobs']) and bool(state['bits']) and bool(i.itemById('pattern').value.strip())
            for k in ('stepdown', 'gstep', 'depth') + (('ogap',) if i.itemById('offcut') is not None and i.itemById('offcut').value else ()):
                v = i.itemById(k)
                ok = ok and v.isValidExpression and v.value > 0
            if i.itemById('tabs').value:
                for k in ('slugmin', 'tabgap'):
                    v = i.itemById(k)
                    if v is not None and v.isVisible:
                        ok = ok and v.isValidExpression and v.value > 0
            for k in ('pf_size', 'pf_bit', 'pf_thick'):     # pre-flight tolerances: 0 or more
                v = i.itemById(k)
                if v is not None:
                    ok = ok and v.isValidExpression and v.value >= 0
            v = i.itemById('pf_vol')
            if v is not None:
                ok = ok and bool(getattr(v, 'isValidExpression', True)) and v.value >= 0
            for k in ('rapidxy', 'rapidz'):             # job sheet run time: a real speed
                v = i.itemById(k)
                if v is not None:
                    ok = ok and bool(getattr(v, 'isValidExpression', True)) and v.value > 0
            ps, pp = i.itemById('osplit'), i.itemById('opiece')
            if i.itemById('offcut') is not None and i.itemById('offcut').value and ps is not None and ps.value:
                ok = ok and pp.isValidExpression and pp.value >= SPLIT_MIN - EPS
            if i.itemById('write').value:
                ok = ok and bool(state['posts']) and bool(i.itemById('folder').value.strip())
            if i.itemById('names').value:
                ok = ok and bool(state['vbits'])
            bs = i.itemById('bit')
            if bs is not None and bs.selectedItem and bs.selectedItem.name.startswith(CLASH):
                ok = False                      # its number is a different bit in your library (safety rule)
            for k, v in (state.get('mthick') or {}).items():    # 21 Dec 2026: a measured value that does not read
                if k in (state.get('thicks') or []) and not mt_text(k, v, [])[1]:
                    ok = False                  # (the box under it says why; clearing the field is the way out)
            args.areInputsValid = ok
        except Exception:
            args.areInputsValid = False


def run_all(cam, picked, o):
    """Every picked job (Execute). Returns (report lines, error text or None). 22 Dec 2026 (Fable risk 1): when a job
    stops with an error, the report still shows everything done before it (TOP first, then the lines so far), then
    the error and the G-code files already written in this run, so none is taken for missing or for checked."""
    rep = []
    del TOP[:]
    del WRITTEN[:]
    del SHEETS[:]
    ASM.clear()                                 # 21 Dec 2026: the assembly order is worked out afresh each run
    err = None
    try:
        for job, occ in picked:
            run_job(cam, job, occ, o, rep)
    except Exception:
        err = traceback.format_exc()
    out = (TOP + [''] if TOP else []) + rep      # not held, pre-flight, do not cut: first, so they cannot be missed
    if err:
        last_line = (err.strip().split('\n') or ['?'])[-1]
        out += ['', '! NM SHEET SETUP STOPPED WITH AN ERROR: %s' % last_line,
                'Everything above was done before the error; the rest was not.']
        if WRITTEN:
            out.append('G-code files written in this run before it (each read back as reported above):')
            out += ['  ' + p for p in WRITTEN]
        else:
            out.append('No G-code file was written in this run.')
        out += ['', 'The error in full (also in the NMJoinery log):'] + err.rstrip().split('\n')
    return out, err


def open_sheets(paths):
    """Opens each job sheet with the default browser ("Open it after posting"); report lines for any that would not
    open (never raises)."""
    out = []
    try:
        import nm_jobsheet
        for p in paths:
            err = nm_jobsheet.open_file(p)
            if err:
                out.append('! Job sheet not opened (%s): %s' % (err, p))
    except Exception as e:
        out.append('! Job sheets not opened: %s' % e)
    return out


class Execute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            i = args.command.commandInputs
            cam = _cam()
            sel = lambda k, lst: lst[i.itemById(k).selectedItem.index]
            blab, bit = sel('bit', state['bits'])
            names = i.itemById('names').value and bool(state['vbits'])
            vlab, vbit = sel('vbit', state['vbits']) if names else ('', None)
            plab, ppath = sel('post', state['posts']) if state['posts'] else ('', '')
            units = i.itemById('units').selectedItem.index
            oc, og = i.itemById('offcut'), i.itemById('ogap')
            ps, pp = i.itemById('osplit'), i.itemById('opiece')
            last.update(osplit=bool(ps and ps.value), opiece=pp.expression if pp else last['opiece'],
                        job=i.itemById('job').selectedItem.name, bit=blab, stepdown=i.itemById('stepdown').expression,
                        gstep=i.itemById('gstep').expression, tabs=i.itemById('tabs').value, names=i.itemById('names').value,
                        vbit=vlab or last['vbit'], depth=i.itemById('depth').expression, post=plab, units=units,
                        pattern=i.itemById('pattern').value.strip(), folder=i.itemById('folder').value.strip(),
                        write=i.itemById('write').value, offcut=bool(oc and oc.value),
                        ogap=og.expression if og else last['ogap'],
                        tabn=i.itemById('tabn').selectedItem.name if i.itemById('tabn') is not None else last['tabn'],
                        shaper=i.itemById('shaper').value if i.itemById('shaper') is not None else last['shaper'],
                        otherlibs=i.itemById('otherlibs').value if i.itemById('otherlibs') is not None else last.get('otherlibs', False))
            for k in ('slugmin', 'tabgap'):
                if i.itemById(k) is not None and i.itemById(k).isValidExpression:
                    last[k] = i.itemById(k).expression
            if i.itemById('slugtabs') is not None:
                last['slugtabs'] = int(i.itemById('slugtabs').value)
            if i.itemById('holesfirst') is not None:
                last['holesfirst'] = bool(i.itemById('holesfirst').value)
            for k in ('pf_size', 'pf_bit', 'pf_thick'):
                if i.itemById(k) is not None and i.itemById(k).isValidExpression:
                    last[k] = i.itemById(k).expression
            if i.itemById('pf_vol') is not None:
                last['pf_vol'] = float(i.itemById('pf_vol').value)
            for k in ('jobsheet', 'jsopen', 'jsasm'):
                if i.itemById(k) is not None:
                    last[k] = bool(i.itemById(k).value)
            for k in ('rapidxy', 'rapidz'):
                if i.itemById(k) is not None and i.itemById(k).value > 0:
                    last[k] = float(i.itemById(k).value)
            # 21 Dec 2026: measured thickness per thickness group (blank forgets it), short tool comments
            last['mthick'] = {k: v.strip() for k, v in (state.get('mthick') or {}).items() if str(v).strip()}
            if i.itemById('gtrim') is not None:
                last['gtrim'] = bool(i.itemById('gtrim').value)
            save()
            mm = lambda k: '%g mm' % (i.itemById(k).value * 10)   # evaluated, with its unit: "3" is never 3 in
            o = {'bit': bit, 'stepdown': mm('stepdown'), 'gstep': mm('gstep'), 'tabs': last['tabs'], 'tabn': last['tabn'], 'names': names,
                 'vbit': vbit, 'depth': mm('depth'), 'post': ppath, 'units': UNITS[units][1],
                 'pattern': last['pattern'], 'folder': last['folder'], 'write': last['write'],
                 'offcut': last['offcut'], 'ogap': mm('ogap') if og else last['ogap'],
                 'osplit': last['osplit'], 'opiece': mm('opiece') if pp else last['opiece'],
                 'holddown': bool(i.itemById('holddown') is not None and i.itemById('holddown').value),
                 # 21 Dec 2026: the cut-outs, the least tab spacing (None with Fewer: not used), holes first, as it is
                 'slugmin': mm('slugmin') if i.itemById('slugmin') is not None else last['slugmin'],
                 'slugtabs': last['slugtabs'],
                 'tabgap': (mm('tabgap') if i.itemById('tabgap') is not None and last['tabn'] != 'Fewer' else None),
                 'holesfirst': last['holesfirst'],
                 'asis': bool(i.itemById('asis') is not None and i.itemById('asis').value),
                 # 22 Dec 2026: pre-flight tolerances (remembered) and the override tick (never remembered)
                 'pf_vol': last['pf_vol'],
                 'pf_size': mm('pf_size') if i.itemById('pf_size') is not None else last['pf_size'],
                 'pf_bit': mm('pf_bit') if i.itemById('pf_bit') is not None else last['pf_bit'],
                 'pf_thick': mm('pf_thick') if i.itemById('pf_thick') is not None else last['pf_thick'],
                 'anyway': bool(i.itemById('anyway') is not None and i.itemById('anyway').value),
                 # 22 Dec 2026: NM Job Sheet (remembered)
                 'jobsheet': last['jobsheet'], 'jsopen': last['jsopen'], 'rapidxy': last['rapidxy'],
                 'rapidz': last['rapidz'], 'jsasm': last['jsasm'],
                 # 21 Dec 2026: measured thickness {thickness: mm} and short tool comments (both remembered)
                 'mthick': mt_values(state.get('thicks')), 'gtrim': last['gtrim']}
            global _feedlib
            _feedlib = None                     # the feed check reads the tool libraries afresh, once this run
            rep, err = run_all(cam, _picked_jobs(i), o)
            if o['jsopen'] and SHEETS:
                rep += open_sheets(SHEETS)
            nm.log('sheet setup:\n' + '\n'.join(rep))
            if err:
                nm.log('sheet setup stopped with an error:\n' + err)
            nm.ui.messageBox('\n'.join(rep), 'NM Sheet Setup' + (': stopped with an error' if err else ''))
        except Exception:
            nm.log('sheet setup failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Sheet Setup failed:\n' + traceback.format_exc())


def register(mod):
    global nm
    nm = mod
    unregister(mod)
    c = nm.ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'NM Sheet Setup',
        'CAM setups and G-code for the Lay Flat boards: one setup per thickness (per sheet when nested), part names, '
        'grooves and dados, then the through cut. Every tool is listed by number and description in the G-code.',
        os.path.join(HERE, 'resources', 'create'))
    h = Created()
    c.commandCreated.add(h)
    nm.handlers.append(h)
    panel = nm.ui.allToolbarPanels.itemById(PANEL_ID)
    if panel:
        panel.controls.addCommand(c)


def unregister(mod):
    ui = mod.ui
    panel = ui.allToolbarPanels.itemById(PANEL_ID)
    if panel and panel.controls.itemById(CMD_ID):
        panel.controls.itemById(CMD_ID).deleteMe()
    d = ui.commandDefinitions.itemById(CMD_ID)
    if d:
        d.deleteMe()
