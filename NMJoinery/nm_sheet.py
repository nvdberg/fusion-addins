"""
NM Sheet Setup (Manufacture > Setup): CAM setups and G-code for the Lay Flat boards in one go.

One setup per thickness, or per sheet when Lay Flat nested the boards on sheets ("Sheet 1 - 12 mm" bodies become the
stock). Origin: the front-left (min X, min Y) corner of the stock, Z0 = the stock bottom = the spoilboard. Operations,
in cutting order:
  1. Part names: the NM Name Trace with a 60 deg V-bit (when the boards have engraved names)
  2. Grooves and dados: a 2D pocket on the floors that face up (Lay Flat puts the inside face up); floors only as
     wide as the bit get a slot instead (a pocket cannot fit a bit in a slot its own width)
  3. Through cut: a 2D contour on each board's bottom outline, holes included, 0.01" into the spoilboard
Run it again after a change: the setups it made before (same names) are replaced.
Writes one G-code file per setup, named from an editable pattern, with every tool as number + description in the header.
"""
import json, os, re, time, traceback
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
DEFAULTS = {'job': '', 'bit': '', 'stepdown': '0.3 in', 'gstep': '3 mm', 'tabs': False, 'names': True, 'vbit': '',
            'depth': '0.5 mm', 'post': '', 'units': 0, 'pattern': '{doc}-{job}-{thick}{sheet}-{tools}',
            'folder': os.path.join('~', 'Documents', 'G-Codes', '{job}'), 'write': True}
UNITS = [('inch (G20)', 'InchesOutput'), ('mm (G21)', 'MillimetersOutput')]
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
    """[(job name, Flat occurrence)]: the Lay Flat components ("Flat <name>")."""
    out = []
    for oc in des.rootComponent.allOccurrences:
        path = oc.fullPathName.split('+')
        if oc.component.name.startswith('Flat ') and not any(p.startswith('Flat ') for p in path[:-1]):
            out.append((oc.component.name[5:], oc))
    return out


def groups(occ):
    """The job's boards per stock piece: [{'thick': mm text, 'sheet': label or '', 'stock': sheet body or None,
    'boards': [...]}], thickest first."""
    boards, sheets = [], []
    for b in occ.bRepBodies:
        if not b.isSolid:
            continue
        m = SHEET_RE.match(b.name)
        (sheets if m else boards).append((b, m))
    by_t = {}
    for b, _ in boards:
        bb = b.boundingBox
        by_t.setdefault(_mm(bb.maxPoint.z - bb.minPoint.z), []).append(b)
    out = []
    for t in sorted(by_t, key=float, reverse=True):
        pieces, rest = [], list(by_t[t])
        for s, m in sheets:
            if m.group(3) != t:
                continue
            sb = s.boundingBox
            inside = lambda b: sb.minPoint.x - EPS <= (b.boundingBox.minPoint.x + b.boundingBox.maxPoint.x) / 2 <= sb.maxPoint.x + EPS \
                and sb.minPoint.y - EPS <= (b.boundingBox.minPoint.y + b.boundingBox.maxPoint.y) / 2 <= sb.maxPoint.y + EPS
            on = [b for b in rest if inside(b)]
            if on:
                rest = [b for b in rest if b not in on]
                pieces.append(('sheet%s' % m.group(2) if m.group(2) else 'leftover', s, on))
        if rest:
            pieces.append(('big' if pieces else '', None, rest))     # not on a sheet (too big, or no nesting)
        n_left = sum(1 for p in pieces if p[0] == 'leftover')
        k = 0
        for lab, s, bs in pieces:
            if lab == 'leftover':
                k += 1
                lab = 'leftover%d' % k if n_left > 1 else 'leftover'
            out.append({'thick': t, 'sheet': lab if len(pieces) > 1 or lab.startswith('leftover') else '',
                        'stock': s, 'boards': bs})
    return out


def setup_name(job, g):
    s = g['sheet']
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


def check(g, dia):
    """Warnings for features the bit cannot cut (dia in cm)."""
    out = []
    for b in g['boards']:
        f = bottom_face(b)
        small = [lp for lp in f.loops if not lp.isOuter and _loop_size(lp) < dia - EPS] if f else []
        if small:
            out.append('%s: %d hole%s smaller than the bit (%s mm): not cut, drill by hand'
                       % (b.name, len(small), '' if len(small) == 1 else 's', ', '.join(sorted({_mm(_loop_size(l)) for l in small}))))
        thin = [fl for fl in floors(b) if _narrow(fl) < dia - EPS]
        if thin:
            out.append('%s: %d groove%s narrower than the bit (%s mm): not cut'
                       % (b.name, len(thin), '' if len(thin) == 1 else 's', ', '.join(sorted({_mm(_narrow(fl)) for fl in thin}))))
        if f is None:
            out.append('%s: no flat bottom face found: not cut' % b.name)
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
    for s in [s for s in cam.setups if s.name == name]:
        s.deleteMe()                            # made by an earlier run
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
    _set(P, 'wcs_origin_boxPoint', "'bottom 1'")
    _set(P, 'job_workOffset', '1')              # G54 (another number once sent the bit into the spoilboard)
    bit = o['bit']
    made = []
    if o['names'] and o.get('vbit') is not None:
        import nm_trace
        op, n, ch, skipped = nm_trace.make(s, o['vbit'], o['depth'])
        if op:
            made.append('%s: %d names' % (op.name, n))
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
        made.append('%s: %d floor%s' % (op.name, len(fs), '' if len(fs) == 1 else 's'))
    # through cut: the bottom outline of every board, holes included
    outs = [f for f in (bottom_face(b) for b in g['boards']) if f]
    if outs:
        oi = s.operations.createInput('contour2d')
        oi.tool = bit
        oi.displayName = 'Through cut'
        op = s.operations.add(oi)
        q = op.parameters
        _face_sel(q, 'contours', outs, False)
        for k, v in (('bottomHeight_mode', "'from stock bottom'"), ('bottomHeight_offset', '-0.01 in'),
                     ('doMultipleDepths', 'true'), ('maximumStepdown', o['stepdown']), ('use_tool_stepdown', 'false'),
                     ('useEvenStepdowns', 'false'), ('doRamp', 'true')):
            _set(q, k, v)
        if o['tabs']:
            for k, v in (('group_tabs', 'true'), ('tabShape', "'rectangular'"), ('tabWidth', '8 mm'),
                         ('tabHeight', '2 mm'), ('tabPositioning', "'distance'"), ('tabDistance', '200 mm')):
                _set(q, k, v)
        made.append('Through cut: %d board%s%s' % (len(outs), '' if len(outs) == 1 else 's', ', tabs' if o['tabs'] else ''))
    return s, made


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
    lines[at:at] = head
    with open(path, 'w') as f:
        f.write('\n'.join(lines))
    return path


def run_job(cam, job, occ, o):
    """Makes the job's setups (and G-code when o['write']). Returns report lines."""
    rep = []
    doc = doc_name()
    for g in groups(occ):
        s, made = make_setup(cam, job, g, o)
        rep.append('%s (%d board%s%s):' % (s.name, len(g['boards']), '' if len(g['boards']) == 1 else 's',
                                         ', stock ' + g['stock'].name if g['stock'] else ''))
        rep += ['  ! ' + w for w in check(g, _dia(o['bit']))]
        rep += ['  ' + m for m in made]
        if not wait(cam, s):
            rep.append('  ! toolpaths still calculating: not posted')
            continue
        bad = ['%s: %s' % (op.name, op.error if op.hasError else 'no toolpath') for op in s.operations
               if op.hasError or not op.isToolpathValid]
        warn = ['%s: %s' % (op.name, op.warning) for op in s.operations if op.hasWarning]
        rep += ['  ! ' + w for w in bad] + ['  warning ' + w for w in warn]
        tools = tools_of(s)
        rep += ['  ' + describe(tools[n]) for n in sorted(tools)]
        if o['write'] and not bad:
            name = file_name(o['pattern'], doc, job, g, tools.keys(), s.name)
            path = post(cam, s, o['post'], o['units'], folder_of(o['folder'], doc, job), name, tools)
            rep.append('  G-code: ' + path)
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
            for g in groups(occ):
                nums = {_num(bit)} if bit else set()
                if inputs.itemById('names').value and state['vbits']:
                    nums.add(_num(state['vbits'][inputs.itemById('vbit').selectedItem.index][1]))
                rows.append('<b>%s</b>: %d board%s &rarr; %s' % (setup_name(job, g), len(g['boards']),
                            '' if len(g['boards']) == 1 else 's', file_name(pat, doc, job, g, nums, setup_name(job, g))))
                if bit:
                    rows += ['&nbsp;&nbsp;! ' + w for w in check(g, _dia(bit))]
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
            cmd.setDialogInitialSize(520, 560)
            inputs = cmd.commandInputs
            cam, des = _cam(), _des()
            state['jobs'] = jobs(des) if des else []
            state['bits'] = bits(cam) if cam else []
            import nm_trace
            state['vbits'] = nm_trace.tools(cam) if cam else []
            state['posts'] = posts(cam) if cam else []
            dd = lambda id_, label, items, want, tip: _dd(inputs, id_, label, items, want, tip)
            js = [j for j, _ in state['jobs']] + (['All (%d jobs)' % len(state['jobs'])] if len(state['jobs']) > 1 else [])
            dd('job', 'Boards', js, last['job'], 'The Lay Flat boards to set up (one "Flat ..." component per job).')
            want = last['bit'] or next((lb for lb, _ in state['bits'] if 'ompression' in lb), '')
            dd('bit', 'Cutting bit', [lb for lb, _ in state['bits']], want,
               'Cuts the grooves, dados and the boards out. Its feeds and speeds come from the tool library.')
            v = inputs.addValueInput('stepdown', 'Through-cut stepdown', 'mm', adsk.core.ValueInput.createByString(last['stepdown']))
            v.tooltip = 'Deepest pass of the through cut. With a compression bit the first pass should go past its up-cut tip.'
            v = inputs.addValueInput('gstep', 'Groove stepdown', 'mm', adsk.core.ValueInput.createByString(last['gstep']))
            v.tooltip = 'Deepest pass in grooves and dados.'
            b = inputs.addBoolValueInput('tabs', 'Tabs', True, '', last['tabs'])
            b.tooltip = 'Holding tabs on the through cut: 8 mm wide, 2 mm high, about every 200 mm. Off with a vacuum table or screws.'
            inputs.addBoolValueInput('names', 'Engrave part names', True, '', last['names'])
            dd('vbit', 'V-bit', [lb for lb, _ in state['vbits']], last['vbit'], '60 deg V-bit for the names.')
            v = inputs.addValueInput('depth', 'Name depth', 'mm', adsk.core.ValueInput.createByString(last['depth']))
            pl = [lb for lb, _ in state['posts']]
            dd('post', 'Post processor', pl, last['post'] if last['post'] in pl else    # saved post gone: the Avid one
               next((lb for lb in pl if 'avid' in lb.lower()), ''), 'Writes the G-code.')
            dd('units', 'G-code units', [u for u, _ in UNITS], UNITS[_units_index(last['units'])][0],
               'Avid / Mach4 machines run in inches.')
            s = inputs.addStringValueInput('pattern', 'File name', last['pattern'])
            s.tooltip = ('Fields: %s. {sheet} is "-sheet1", "-sheet2" ... only when a thickness needs more than one '
                         'sheet. Spaces become dashes.' % FIELDS)
            s = inputs.addStringValueInput('folder', 'Folder', last['folder'])
            s.tooltip = 'Where the G-code goes. {job} and {doc} are filled in; the folder is made if needed.'
            inputs.addBoolValueInput('browse', 'Choose folder...', False, '', False)
            inputs.addBoolValueInput('write', 'Write the G-code now', True, '', last['write'])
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
            if args.input.id == 'names':
                _show(inputs)
            if args.input.id in ('job', 'bit', 'names', 'vbit', 'pattern'):
                _preview(inputs)
        except Exception:
            nm.log('sheet setup dialog:\n' + traceback.format_exc())


class Validate(adsk.core.ValidateInputsEventHandler):
    def notify(self, args):
        try:
            i = args.inputs
            ok = bool(state['jobs']) and bool(state['bits']) and bool(i.itemById('pattern').value.strip())
            for k in ('stepdown', 'gstep', 'depth'):
                v = i.itemById(k)
                ok = ok and v.isValidExpression and v.value > 0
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
            last.update(job=i.itemById('job').selectedItem.name, bit=blab, stepdown=i.itemById('stepdown').expression,
                        gstep=i.itemById('gstep').expression, tabs=i.itemById('tabs').value, names=i.itemById('names').value,
                        vbit=vlab or last['vbit'], depth=i.itemById('depth').expression, post=plab, units=units,
                        pattern=i.itemById('pattern').value.strip(), folder=i.itemById('folder').value.strip(),
                        write=i.itemById('write').value)
            save()
            o = {'bit': bit, 'stepdown': last['stepdown'], 'gstep': last['gstep'], 'tabs': last['tabs'], 'names': names,
                 'vbit': vbit, 'depth': last['depth'], 'post': ppath, 'units': UNITS[units][1],
                 'pattern': last['pattern'], 'folder': last['folder'], 'write': last['write']}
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
