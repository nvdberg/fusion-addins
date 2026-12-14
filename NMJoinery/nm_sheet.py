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
  3. Through cut: a 2D contour on each board's bottom outline, holes included, down to Z0 = the spoilboard top (user 12 Dec 2026; was 0.01" into it). Tabs (when
     ticked) are placed by nm_tabs.py: on the straight outside edges, a finger tip's middle, never in a notch or a
     corner; they are sketch points in "NM tab points - <setup>" (drag one and regenerate to move it). With tabs the
     through cut ends with a thin last pass (LAST_PASS; approved together with the 3.2 mm tabs and their count).
  4. Offcut line (when ticked): one straight through cut across the sheet, Gap past the farthest board along the
     sheet's long axis, so the leftover comes off as a clean rectangle. Same bit, depths and passes as the through cut,
     no tabs, its ends in the air past the stock edges (a plain plunge there). Its line is in "NM offcut line - <setup>".
     Split (when ticked, user 12 Dec 2026): the leftover is cut into even pieces no wider than Max piece by straight
     lines square to the offcut line, from the air past the sheet edge up to the offcut line. They are their own
     operation, "Offcut splits", cut BEFORE the offcut line, while the leftover is still held by the sheet; the offcut
     line comes last and frees the pieces. Same sketch, bit, depths and passes; pieces never narrower than SPLIT_MIN.
Run it again after a change: the setups it made before (same names) are replaced, their tab and offcut sketches too.
Writes one G-code file per setup, named from an editable pattern, with every tool as number + description in the header.
After posting, the file is read back (nm_gcheck.py): every engraved name must lie inside its board's through cut.
The report also warns when this document's copy of a bit runs other feeds than the tool library's bit (same GUID).
"""
import json, math, os, re, time, traceback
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
            'osplit': False, 'opiece': '650 mm'}
UNITS = [('inch (G20)', 'InchesOutput'), ('mm (G21)', 'MillimetersOutput')]
LAST_PASS = '0.06 in'                                       # through cut with tabs: the thin last pass
TAB_SKETCH = 'NM tab points - '                             # + setup name: the sketch holding the tab spots
OFFCUT_SKETCH = 'NM offcut line - '                         # + setup name: the sketch holding the offcut line
OFFCUT_AIR = 0.3                                            # cm: the offcut line's ends run this far past the bit
                                                            # radius beyond the stock edges (enters and leaves in air)
OFFCUT_MIN = 0.5                                            # cm: an offcut must be at least the bit + this, else none
SPLIT_MIN = 15.0                                            # cm: split offcut pieces are never narrower (150 mm)
FEED_TOL = 0.01                                             # feed check: a difference above 1 % is reported
PLANS = {}                  # setup name -> {'names': names made, 'tabs': [{'name', 'pt', 'tabs'}], 'offcut': plan}:
                            # for the read-back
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

last = dict(DEFAULTS)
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
                           'and they do not come apart. Move them apart (Lay Flat leaves 25 mm round finger boards) '
                           'or pick a smaller bit' % (bs[i].name, bs[j].name, _mm(d), _mm(dia)))
    return out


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


def bits(cam):
    """Flat end mills (compression bits included): this document's, then the local and cloud libraries."""
    global _lib
    found, labels = [], set()

    def add(t, where):
        lb = 'T%s %s (%s)' % (_num(t), _js(t).get('description') or 'end mill', where)
        if lb not in labels:
            labels.add(lb)
            found.append((lb, t))
    try:
        lib = cam.documentToolLibrary
        for i in range(lib.count):
            if _is_cutter(_js(lib.item(i))):
                add(lib.item(i), 'this document')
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
    for t, where in sorted(_lib, key=lambda x: _num(x[0]) == 0):
        add(t, where)
    return found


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


def _face_sel(params, key, faces, pocket):
    cp = params.itemByName(key).value
    cs = cp.getCurveSelections()
    cs.clear()
    for f in faces:
        if pocket:
            cs.createNewPocketSelection().inputGeometry = [f]
        else:
            fc = cs.createNewFaceContourSelection()
            fc.inputGeometry = [f]
            fc.loopType = adsk.cam.LoopTypes.AllLoops
    cp.applyCurveSelections(cs)


def make_setup(cam, job, g, o):
    """One setup with its operations. o: bit, stepdown, gstep, tabs, names, vbit, depth (Tools / expressions)."""
    name = setup_name(job, g)
    PLANS[name] = {'names': None, 'tabs': None, 'offcut': None}
    for s in [s for s in cam.setups if s.name == name]:
        s.deleteMe()                            # made by an earlier run
    for sk_name in (TAB_SKETCH + name, OFFCUT_SKETCH + name):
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
    # through cut: the bottom outline of every board, holes included. No ramp: Fusion's 2D contour ramp runs a whole
    # lap per depth whatever the ramp angle (tested 8 Dec 2026: 2 / 5 deg / default gave the same path, ~6 laps for 3
    # depths); the bit plunges at the lead-in in the waste instead (a mortise compression bit is made to plunge)
    outs = [f for f in (bottom_face(b) for b in g['boards']) if f]
    if outs:
        oi = s.operations.createInput('contour2d')
        oi.tool = bit
        oi.displayName = 'Through cut'
        op = s.operations.add(oi)
        q = op.parameters
        _face_sel(q, 'contours', outs, False)
        miss = _try_set(q, (('bottomHeight_mode', "'from stock bottom'"), ('bottomHeight_offset', '0 in'),
                            ('doMultipleDepths', 'true'), ('maximumStepdown', o['stepdown']),
                            ('use_tool_stepdown', 'false'), ('useEvenStepdowns', 'false'), ('doRamp', 'false'),
                            ('entry_distance', '0 mm'), ('entry_radius', '0.5 mm')))   # plunge 0.5 mm out: clear of the board and of a neighbour 8 mm away
        if _corners(q, 'Through cut'):
            made.append('Inside corners: 70 % feed for 3 mm (feed optimization), smoothing off')
        if miss:
            made.append('! Through cut: this Fusion has no %s setting: left at its default. Check the depth (down to Z0, '
                        'the spoilboard top) and the passes in Simulate' % ', '.join('"%s"' % k for k in miss))
        if o['tabs']:
            made += tabs(q, g, o, name, len(outs))
        else:
            made.append('Through cut: %d board%s' % (len(outs), '' if len(outs) == 1 else 's'))
        if o.get('offcut'):
            made += offcut(s, q, g, o, name)    # last: after every board is cut free
    return s, made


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
    k = 'x' if hi_(sb, 'x') - lo_(sb, 'x') >= hi_(sb, 'y') - lo_(sb, 'y') else 'y'
    j = 'y' if k == 'x' else 'x'
    bbs = [b.boundingBox for b in g['boards']]
    lo, hi = min(lo_(bb, k) for bb in bbs), max(hi_(bb, k) for bb in bbs)
    r = dia / 2
    up = hi_(sb, k) - hi >= lo - lo_(sb, k)          # the + end has the most stock left (ties: the + end)
    c = hi + gap + r if up else lo - gap - r
    rest = hi_(sb, k) - (c + r) if up else (c - r) - lo_(sb, k)
    if rest < dia + OFFCUT_MIN - EPS:
        return {'skip': 'only %s mm of sheet would be left past the cut (%s mm gap + the bit), less than the bit + %s mm'
                        % (_mm(max(rest, 0.0)), _mm(gap), _mm(OFFCUT_MIN))}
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
    if 'skip' in pl:
        return ['Offcut line: none, ' + pl['skip']]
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
    return [(k, [(p.x * 10, p.y * 10) for p in ps]) for k, ps in raw], f.boundingBox.minPoint.z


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


def tabs(q, g, o, setup, n_out):
    """Smart tabs on the through cut q (its parameters): nm_tabs picks the spots per board, a sketch point marks each
    one, and the contour gets exactly those (tab count 0 + manual tabs). An older Fusion without manual tabs: the old
    tabs by distance, with a warning. Returns the summary lines (warnings start with '! ')."""
    import nm_tabs as nt
    fin = 'last pass ' + LAST_PASS.replace(' in', '"')
    miss = _try_set(q, (('group_tabs', 'true'), ('tabShape', "'rectangular'"), ('tabWidth', '%g mm' % nt.TAB_W_MM),
                        ('tabHeight', '%g mm' % nt.TAB_H_MM)))
    if miss:                                        # no tabs of the right size can be set: none, said loudly
        _try_set(q, (('group_tabs', 'false'),))
        PLANS.setdefault(setup, {})['tabs'] = 'off'
        return ['Through cut: %d board%s, no tabs' % (n_out, '' if n_out == 1 else 's'),
                '! Tabs not set: this Fusion has no %s setting. No tabs: hold the parts down another way'
                % ', '.join('"%s"' % k for k in miss)]
    lmiss = _try_set(q, (('numberOfFinishingStepdowns', '1'), ('finishingStepdown', LAST_PASS),
                         ('useEvenStepdowns', 'false')))
    if lmiss:
        fin = 'no thin last pass'
    try:
        clear = _dia(o['bit']) * 10                 # the bit's own diameter keeps a tab clear of corners and walls
    except Exception:
        clear = nt.BIT_MM
    pts, warns, plan = [], [], []
    for b in g['boards']:
        try:
            ol = board_outline(b)
            if ol is None:
                continue                            # check() already says: no flat bottom face, not cut
            pieces, z = ol
            r = nt.plan(pieces, clear, dens=o.get('tabn', 'Normal'))
        except Exception as e:
            nm.log('sheet setup: tabs on %s:\n%s' % (b.name, traceback.format_exc()))
            warns.append('%s: no tabs: %s' % (b.name, e))
            plan.append({'name': b.name, 'pt': None, 'tabs': 0})      # its outline unread: found by elimination
            continue
        pts += [(x / 10, y / 10, z) for x, y in r['tabs']]
        warns += ['%s: %s' % (b.name, w) for w in r['warnings']]
        plan.append({'name': b.name, 'pt': pieces[0][1][0], 'tabs': len(r['tabs'])})   # a point on its edge, mm
    if lmiss:
        warns.insert(0, 'Through cut: this Fusion has no %s setting: no thin last pass, check the passes in Simulate'
                     % ', '.join('"%s"' % k for k in lmiss))
    high = '1/8" high' if abs(nt.TAB_H_MM - 3.2) < 0.05 else '%g mm high' % nt.TAB_H_MM
    if not pts:                                     # no board has a straight edge for one: no tabs at all, said so
        _try_set(q, (('group_tabs', 'false'),))
        PLANS.setdefault(setup, {})['tabs'] = plan          # every board 0: the file must show none
        return ['Through cut: %d board%s, no tabs, %s' % (n_out, '' if n_out == 1 else 's', fin),
                '! No board got a tab (see below): hold the parts down another way'] + ['! ' + w for w in warns]
    sk = None
    try:
        sk, sps = _tab_sketch(TAB_SKETCH + setup, pts)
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
            PLANS.setdefault(setup, {})['tabs'] = 'off'
            return ['Through cut: %d board%s, no tabs, %s' % (n_out, '' if n_out == 1 else 's', fin),
                    '! Tabs not set: this Fusion takes neither manual tabs nor tabs by distance. No tabs: hold the '
                    'parts down another way']
        return ['Through cut: %d board%s, tabs every 200 mm (old way), %s, %s' % (
                    n_out, '' if n_out == 1 else 's', high, fin),
                '! Smart tabs could not be set in this Fusion (no manual tabs): the tabs are by distance and can land '
                'in finger notches or corners. Check every tab in Simulate before cutting.']
    PLANS.setdefault(setup, {})['tabs'] = plan      # what the posted file must show (tabs_check)
    dens = o.get('tabn', 'Normal')
    dens = '' if dens == 'Normal' else '%s: 1 per %g mm, ' % (dens, nt.density(dens)[0])
    return ['Through cut: %d board%s, %d tabs (smart, %s%s, %s)' % (n_out, '' if n_out == 1 else 's', len(pts), dens,
                                                                      high, fin)] + ['! ' + w for w in warns]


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
    clean = lambda x: x.replace('(', '[').replace(')', ']')
    head = ['(' + clean(describe(tools[n])) + ')' for n in sorted(tools)]
    head.append('(NM Sheet Setup: %s. XY0 = front-left corner of the stock, Z0 = spoilboard [stock bottom], G54)'
                % clean(s.name))
    at = next((i + 1 for i, x in enumerate(lines[:5]) if x.startswith('(')), 1 if lines and lines[0].startswith('%') else 0)
    lines[at:at] = [w for h in head for w in _wrap_comment(h)]
    with open(path, 'w') as f:
        f.write('\n'.join(lines))
    return path


def run_job(cam, job, occ, o):
    """Makes the job's setups (and G-code when o['write']). Returns report lines."""
    rep = []
    doc = doc_name()
    off = []
    gs = groups(occ, left=off)
    if off:
        rep.append(left_text(job, off))
    for g in gs:
        s, made = make_setup(cam, job, g, o)
        rep.append('%s (%d board%s%s):' % (s.name, len(g['boards']), '' if len(g['boards']) == 1 else 's',
                                         ', stock ' + g['stock'].name if g['stock'] else ''))
        rep += ['  ' + _bang(w) + w for w in check(g, _dia(o['bit']), o['names'] and o.get('vbit') is not None)]
        close = too_close(g, _dia(o['bit']))
        rep += ['  ! ' + w for w in close]
        rep += ['  ' + m for m in made]
        if not wait(cam, s):
            rep.append('  ! toolpaths still calculating: not posted')
            continue
        bad = ['%s: %s' % (op.name, op.error if op.hasError else 'no toolpath') for op in s.operations
               if op.hasError or not op.isToolpathValid]
        oc = (PLANS.get(s.name) or {}).get('offcut')
        # boards run together: the file would not cut them apart; an offcut line too near a board would cut into it
        stop = bad or close or (oc is not None and not oc.get('ok'))
        warn = ['%s: %s' % (op.name, op.warning) for op in s.operations if op.hasWarning]
        rep += ['  ! ' + w for w in bad] + ['  warning ' + w for w in warn]
        tools = tools_of(s)
        rep += ['  ' + describe(tools[n]) for n in sorted(tools)]
        rep += ['  ' + w for w in feed_lines(s, tools)]     # a warning only: posting goes on
        if o['write'] and not stop:
            name = file_name(o['pattern'], doc, job, g, tools.keys(), s.name)
            path = post(cam, s, o['post'], o['units'], folder_of(o['folder'], doc, job), name, tools)
            rep.append('  G-code: ' + path)
            want = (PLANS.get(s.name) or {}).get('names')
            if o['names'] and o.get('vbit') is not None and want != 0:      # 0: no names op, nothing to look for
                rep += ['  ' + t for t in names_check(path, g, o, want)]
            if o['tabs']:
                rep += ['  ' + t for t in tabs_check(path, s, g, o)]
            if oc:
                rep += ['  ' + t for t in offcut_check(path, s, g, o)]
        elif o['write']:
            rep.append('  ! not posted: fix the errors above first')
    return rep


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
        for job, occ in _picked_jobs(inputs):
            off = []
            gs = groups(occ, left=off)
            if off:
                rows.append('<b>%s</b>' % left_text(job, off))
            for g in gs:
                nums = {_num(bit)} if bit else set()
                if inputs.itemById('names').value and state['vbits']:
                    nums.add(_num(state['vbits'][inputs.itemById('vbit').selectedItem.index][1]))
                rows.append('<b>%s</b>: %d board%s &rarr; %s' % (setup_name(job, g), len(g['boards']),
                            '' if len(g['boards']) == 1 else 's', file_name(pat, doc, job, g, nums, setup_name(job, g))))
                if bit:
                    rows += ['&nbsp;&nbsp;' + _bang(w) + w for w in check(g, _dia(bit), inputs.itemById('names').value
                                                                 and bool(state['vbits']))]
                    oc, og = inputs.itemById('offcut'), inputs.itemById('ogap')
                    if oc is not None and oc.value and og is not None and og.isValidExpression and og.value > 0:
                        pl = offcut_plan(g, _dia(bit), og.value)
                        rows.append('&nbsp;&nbsp;' + ('Offcut line: none, ' + pl['skip'] if 'skip' in pl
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
            state['bits'] = bits(cam) if cam else []
            import nm_trace
            state['vbits'] = nm_trace.tools(cam) if cam else []
            state['posts'] = posts(cam) if cam else []
            dd = lambda id_, label, items, want, tip: _dd(inputs, id_, label, items, want, tip)
            js = [j for j, _ in state['jobs']] + (['All (%d jobs)' % len(state['jobs'])] if len(state['jobs']) > 1 else [])
            dd('job', 'Boards', js, last['job'], 'Boards: the Lay Flat boards to set up (one "Flat ..." component per job).')
            want = last['bit'] or next((lb for lb, _ in state['bits'] if 'ompression' in lb), '')
            dd('bit', 'Bit', [lb for lb, _ in state['bits']], want,
               'Cutting bit: cuts the grooves, dados and the boards out. Its feeds and speeds come from the tool library.')
            v = inputs.addValueInput('stepdown', 'Step', 'mm', adsk.core.ValueInput.createByString(last['stepdown']))
            v.tooltip = 'Through-cut stepdown: deepest pass of the through cut. With a compression bit the first pass should go past its up-cut tip.'
            v = inputs.addValueInput('gstep', 'Groove', 'mm', adsk.core.ValueInput.createByString(last['gstep']))
            v.tooltip = 'Groove stepdown: deepest pass in grooves and dados.'
            b = inputs.addBoolValueInput('tabs', 'Tabs', True, '', last['tabs'])
            b.tooltip = ('Holding tabs on the through cut, 8 mm wide and 3.2 mm (1/8") high: on the straight outside '
                         'edges of each board, in the middle of a finger tip, never in a notch or a corner. How many: '
                         'see Density (Normal = one per 300 mm of edge), at least 2, both long sides held. The last pass is a thin 0.06". The tab '
                         'spots are points in the "NM tab points" sketch: drag one and regenerate to move it. '
                         'Off with a vacuum table or screws.')
            import nm_tabs
            dd('tabn', 'Density', list(nm_tabs.DENSITIES), last['tabn'],
               'How many tabs: Normal = one per 300 mm of board edge (narrow parts one every 200 mm per long side), '
               'More = one per 200 mm (150), Most = one per 150 mm (100). Where they go stays the same: straight '
               'outside edges only, never in a notch, a corner or on a curve. More tabs hold better, more to sand off.')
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
            inputs.addTextBoxCommandInput('info', '', '', 8, True).isFullWidth = True
            _show(inputs)
            _preview(inputs)
            for ev, h in ((cmd.execute, Execute()), (cmd.inputChanged, Changed()), (cmd.validateInputs, Validate())):
                ev.add(h)
                nm.handlers.append(h)
        except Exception:
            nm.log('sheet setup dialog failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Sheet Setup failed:\n' + traceback.format_exc())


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
            if args.input.id in ('names', 'offcut', 'tabs', 'osplit'):
                _show(inputs)
            if args.input.id in ('job', 'bit', 'names', 'vbit', 'pattern', 'offcut', 'ogap', 'osplit', 'opiece'):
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
            ps, pp = i.itemById('osplit'), i.itemById('opiece')
            if i.itemById('offcut') is not None and i.itemById('offcut').value and ps is not None and ps.value:
                ok = ok and pp.isValidExpression and pp.value >= SPLIT_MIN - EPS
            if i.itemById('write').value:
                ok = ok and bool(state['posts']) and bool(i.itemById('folder').value.strip())
            if i.itemById('names').value:
                ok = ok and bool(state['vbits'])
            args.areInputsValid = ok
        except Exception:
            args.areInputsValid = False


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
                        tabn=i.itemById('tabn').selectedItem.name if i.itemById('tabn') is not None else last['tabn'])
            save()
            mm = lambda k: '%g mm' % (i.itemById(k).value * 10)   # evaluated, with its unit: "3" is never 3 in
            o = {'bit': bit, 'stepdown': mm('stepdown'), 'gstep': mm('gstep'), 'tabs': last['tabs'], 'tabn': last['tabn'], 'names': names,
                 'vbit': vbit, 'depth': mm('depth'), 'post': ppath, 'units': UNITS[units][1],
                 'pattern': last['pattern'], 'folder': last['folder'], 'write': last['write'],
                 'offcut': last['offcut'], 'ogap': mm('ogap') if og else last['ogap'],
                 'osplit': last['osplit'], 'opiece': mm('opiece') if pp else last['opiece']}
            global _feedlib
            _feedlib = None                     # the feed check reads the tool libraries afresh, once this run
            rep = []
            for job, occ in _picked_jobs(i):
                rep += run_job(cam, job, occ, o)
            nm.log('sheet setup:\n' + '\n'.join(rep))
            nm.ui.messageBox('\n'.join(rep), 'NM Sheet Setup')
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
