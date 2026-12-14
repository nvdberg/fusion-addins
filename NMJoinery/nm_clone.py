"""
NM Clone: copies of a box (or any component) in a row beside it, a set gap apart (clean-room).

Pick one or more components, set how many copies and the gap (edge to edge, default 1 in). The copies are linked:
the same component again, so resizing one box (Change Parameters, Edit NM Drawer / Small Box) resizes them all.
The gap is measured between the outsides of the picked parts together (their box, fingers included), so it stays
the same whatever the box size at the time of cloning. The dialog shows the copies while you change the numbers.
"""
import os, json, traceback
import adsk.core, adsk.fusion

CMD_ID = 'nmjClone'
PANEL_ID = 'SolidCreatePanel'
HERE = os.path.dirname(os.path.abspath(__file__))
LAST_FILE = os.path.join(HERE, 'nm_clone_last.json')
VI = adsk.core.ValueInput.createByString
DIRS = [('To the right (+X)', 1, 0), ('To the left (-X)', -1, 0), ('Behind (+Y)', 0, 1), ('In front (-Y)', 0, -1)]
DEFAULTS = {'count': 1, 'gap': '1 in', 'dir': 0}
MAX_COPIES = 50
nm = None


def load_last():
    o = dict(DEFAULTS)
    try:
        with open(LAST_FILE) as f:
            d = json.load(f)
        if isinstance(d.get('count'), int) and 1 <= d['count'] <= MAX_COPIES:
            o['count'] = d['count']
        if isinstance(d.get('gap'), str) and d['gap'].strip():
            o['gap'] = d['gap']
        if isinstance(d.get('dir'), int) and 0 <= d['dir'] < len(DIRS):
            o['dir'] = d['dir']
    except Exception:
        pass
    return o


def save_last(o):
    try:
        with open(LAST_FILE, 'w') as f:
            json.dump(o, f)
    except Exception as e:
        nm.log('clone: last settings not saved: %s' % e)


def top_occ(occ):
    """The root-level occurrence an occurrence sits in (itself when it is root-level)."""
    while occ is not None and occ.assemblyContext is not None:
        occ = occ.assemblyContext
    return occ


def picked(sel):
    """Root-level occurrences of the picked entities, each once, in pick order; and whether a pick was moved up to
    its top-level component."""
    out, keys, moved = [], set(), False
    for i in range(sel.selectionCount):
        e = sel.selection(i).entity
        occ = e if isinstance(e, adsk.fusion.Occurrence) else getattr(e, 'assemblyContext', None)
        if occ is None:
            continue
        t = top_occ(occ)
        if t is None:
            continue
        moved = moved or t.fullPathName != occ.fullPathName
        if t.fullPathName not in keys:
            keys.add(t.fullPathName)
            out.append(t)
    return out, moved


def _bodies(occ):
    """Visible solid bodies of an occurrence and everything in it, in the root context."""
    out = []
    for b in occ.bRepBodies:                    # proxies already (occ is root-level or itself a proxy)
        if b.isSolid and b.isVisible:
            out.append(b)
    for c in occ.childOccurrences:
        if c.isVisible:
            out += _bodies(c)
    return out


def box_of(occs):
    """(min x, min y, max x, max y) in cm of the picked parts' solid bodies together (sketches and construction
    left out), or None."""
    lo, hi = None, None
    for o in occs:
        for b in _bodies(o):
            bb = b.boundingBox
            a, c = bb.minPoint, bb.maxPoint
            lo = (a.x, a.y) if lo is None else (min(lo[0], a.x), min(lo[1], a.y))
            hi = (c.x, c.y) if hi is None else (max(hi[0], c.x), max(hi[1], c.y))
    if lo is None or hi[0] - lo[0] < 1e-6 or hi[1] - lo[1] < 1e-6:
        return None
    return (lo[0], lo[1], hi[0], hi[1])


def step(box, gap, d):
    """The move (dx, dy) in cm from one copy to the next: the parts' size along the direction + the gap."""
    _, sx, sy = DIRS[d]
    w, h = box[2] - box[0], box[3] - box[1]
    return (sx * (w + gap), sy * (h + gap))


def mm_text(cm):
    return ('%.1f' % (cm * 10)).rstrip('0').rstrip('.')


def summary(occs, n, gap, d):
    box = box_of(occs)
    if not occs or box is None:
        return 'Pick the box (or boxes) to copy.'
    dx, dy = step(box, gap, d)
    size = abs(dx) or abs(dy)
    across = (box[2] - box[0]) if dx else (box[3] - box[1])
    row = across + n * size
    names = ', '.join(o.component.name for o in occs[:3]) + (' ...' if len(occs) > 3 else '')
    return ('%s: %d cop%s, %d in the row, %s mm apart (%.2f in); the row is %s mm long.'
            % (names, n, 'y' if n == 1 else 'ies', n + 1, mm_text(gap), gap / 2.54, mm_text(row)))


def make_copies(occs, n, gap, d):
    """n linked copies of the picked root-level occurrences, each set moved one step further. Returns the new ones."""
    root = nm.design().rootComponent
    box = box_of(occs)
    dx, dy = step(box, gap, d)
    new = []
    for k in range(1, n + 1):
        for o in occs:
            m = o.transform2.copy()
            t = m.translation
            t.add(adsk.core.Vector3D.create(dx * k, dy * k, 0))
            m.translation = t
            new.append(root.occurrences.addExistingComponent(o.component, m))
    return new


def _read(inputs):
    um = nm.design().unitsManager
    gi = inputs.itemById('gap')
    o = {'count': int(inputs.itemById('count').value), 'dir': inputs.itemById('dir').selectedItem.index,
         'gap': gi.expression}
    try:
        gap = um.evaluateExpression(gi.expression, 'mm') if gi.isValidExpression else None
    except Exception:
        gap = None
    return o, gap


def problem(occs, n, gap):
    if not occs:
        return 'Pick the box (or boxes) to copy.'
    if gap is None:
        return 'The gap could not be read.'
    if gap < 0:
        return 'The gap cannot be below 0.'
    if not 1 <= n <= MAX_COPIES:
        return 'Copies: 1 to %d.' % MAX_COPIES
    if box_of(occs) is None:
        return 'The picked parts have no size (nothing visible in them?).'
    return None


class Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False
            inputs = cmd.commandInputs
            o = load_last()
            s = inputs.addSelectionInput('pick', 'Box to copy', 'Pick the box (a component); several work too')
            s.addSelectionFilter('Occurrences')
            s.setSelectionLimits(1, 0)
            s.tooltip = ('The box (component) to copy. Picking a board inside it takes the whole box. Several '
                         'components are copied together as one group.')
            try:                                  # a component picked before starting
                for i in range(nm.ui.activeSelections.count):
                    e = nm.ui.activeSelections.item(i).entity
                    if isinstance(e, adsk.fusion.Occurrence):
                        s.addSelection(e)
            except Exception:
                pass
            c = inputs.addIntegerSpinnerCommandInput('count', 'Copies', 1, MAX_COPIES, 1, o['count'])
            c.tooltip = 'How many copies to add next to it (1 copy = 2 boxes in the row).'
            g = inputs.addValueInput('gap', 'Gap between', 'mm', VI(o['gap']))
            g.tooltip = ('The space between the boxes, outside to outside (fingers included). Default 1 in '
                         '(25.4 mm): room for the bit and for a hand between parts.')
            dd = inputs.addDropDownCommandInput('dir', 'Direction', adsk.core.DropDownStyles.TextListDropDownStyle)
            for i, x in enumerate(DIRS):
                dd.listItems.add(x[0], i == o['dir'])
            dd.tooltip = 'Which way the row of copies goes, seen from the top (Front = the ViewCube FRONT).'
            inputs.addTextBoxCommandInput('note', '', 'Pick the box to copy.', 3, True)
            inputs.addTextBoxCommandInput('how', '', '<i>Linked copies: resize one box and all of them follow.</i>',
                                          2, True)
            for ev, h in ((cmd.inputChanged, Changed()), (cmd.validateInputs, Validate()),
                          (cmd.executePreview, Preview()), (cmd.execute, Execute())):
                ev.add(h)
                nm.handlers.append(h)
        except Exception:
            nm.ui.messageBox('NM Clone failed:\n' + traceback.format_exc())


def _note(inputs):
    occs, moved = picked(inputs.itemById('pick'))
    o, gap = _read(inputs)
    why = problem(occs, o['count'], gap)
    t = why or summary(occs, o['count'], gap / 10.0, o['dir'])
    if moved and not why:
        t += ' (a board was picked: its whole box is copied)'
    if gap is not None and 0 <= gap < 25.4 - 1e-6 and not why:
        t += ' Less than 1 in apart: check the bit fits between them.'
    inputs.itemById('note').formattedText = t
    return occs, o, gap, why


class Changed(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        try:
            _note(args.input.parentCommand.commandInputs)
        except Exception:
            nm.log('clone dialog:\n' + traceback.format_exc())


class Validate(adsk.core.ValidateInputsEventHandler):
    def notify(self, args):
        try:
            inputs = args.inputs
            occs, _ = picked(inputs.itemById('pick'))
            o, gap = _read(inputs)
            args.areInputsValid = problem(occs, o['count'], gap) is None
        except Exception:
            args.areInputsValid = False


class Preview(adsk.core.CommandEventHandler):
    """The copies show while the dialog is open; OK keeps exactly what is shown."""
    def notify(self, args):
        try:
            inputs = args.command.commandInputs
            occs, o, gap, why = _note(inputs)
            if why:
                return
            make_copies(occs, o['count'], gap / 10.0, o['dir'])
            args.isValidResult = True
            save_last(o)
        except Exception:
            nm.log('clone preview:\n' + traceback.format_exc())


class Execute(adsk.core.CommandEventHandler):
    """Only runs when the preview could not be kept (Fusion then calls execute)."""
    def notify(self, args):
        try:
            inputs = args.command.commandInputs
            occs, _ = picked(inputs.itemById('pick'))
            o, gap = _read(inputs)
            why = problem(occs, o['count'], gap)
            if why:
                nm.ui.messageBox(why, 'NM Clone')
                return
            new = make_copies(occs, o['count'], gap / 10.0, o['dir'])
            save_last(o)
            nm.log('clone: %d copies of %s, gap %s mm' % (len(new), ', '.join(x.component.name for x in occs),
                                                           mm_text(gap / 10.0)))
        except Exception:
            nm.log('clone failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Clone failed:\n' + traceback.format_exc())


def register(mod):
    global nm
    nm = mod
    unregister(mod)                             # button + definition: a button left on a deleted definition is dead
    defs = nm.ui.commandDefinitions
    old = defs.itemById(CMD_ID)
    if old:
        old.deleteMe()
    c = defs.addButtonDefinition(CMD_ID, 'NM Clone',
                                 'Linked copies of a box (or any component) in a row next to it, a set gap apart '
                                 '(default 1 in). Resize one and all follow.',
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
