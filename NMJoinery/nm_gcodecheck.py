"""
NM Check G-code (21 Dec 2026, Manufacture > Setup, next to NM Sheet Setup): reads any posted G-code file (.tap, .nc,
.gcode: from NM Sheet Setup, a Fusion post by hand, VCarve ...) and shows every check NM's read-back makes, without
Fusion's CAM and without changing anything:
- the Z datum (Z0 = spoilboard; a file that zeroes on the top of the stock is "!"), no cut below Z0, every board's last
  lap reaches Z0, every cut inside the stock + the bit (when the stock size is given; the offcut line's planned air
  ends allowed), G20 / G21 as expected, the work offset (G54), G91 only where nothing moves, the Mach4 lint (no nested
  comment brackets, no # expression outside [ ]);
- the bit picked (from the tool library, or "From the file") against the file's through-cut tool, by number + full
  description (a number whose description disagrees is "!");
- names inside their boards, tabs (the tab rule, every board held), cut-outs bigger than the size limit held by tabs,
  holes cut before their board.
The same code as checks/check_posted.py (nm_gcheck.full_check). The report shows in the dialog, "!" lines first in red,
and goes to the NMJoinery log. Every field is remembered (nm_sheet's settings file, keys gc_*). Read only.
"""
import html, os, re, traceback
import adsk.core, adsk.fusion, adsk.cam

CMD_ID = 'nmjCheckGcode'
PANEL_ID = 'CAMJobPanel'
AFTER_ID = 'nmjSheetSetup'                  # the button goes right after NM Sheet Setup's
HERE = os.path.dirname(os.path.abspath(__file__))
FROM_FILE = 'From the file'
UNITS = [('Either (G20 or G21)', None), ('inch (G20)', 'in'), ('mm (G21)', 'mm')]
WCS = ['G54', 'G55', 'G56', 'G57', 'G58', 'G59']
FILTER = 'G-code (*.tap *.nc *.gcode *.ngc *.txt);;All files (*.*)'
RED, DIM = '#e5484d', '#8a96ab'
nm = None
state = {'bits': [], 'last_html': ''}


def _sheet():
    import nm_sheet
    return nm_sheet


def parse_stock(text):
    """'1219.2 x 2438.4 mm', '1219.2x2438.4', '48 x 96 in', '48in x 96in', '48" x 96"' -> (W, L) in mm; blank -> None.
    Raises ValueError with a plain reason."""
    t = (text or '').strip().lower().replace('\u00d7', 'x').replace('*', 'x').replace(',', '.')
    if not t:
        return None
    inch = bool(re.search(r'(in|inch|inches|")\b|"', t))
    cm = not inch and bool(re.search(r'\bcm\b|\dcm', t))
    nums = re.findall(r'\d*\.?\d+', t)
    rest = re.sub(r'\d*\.?\d+|mm|cm|inches|inch|in|"|x|\s', '', t)
    if len(nums) != 2 or rest:
        raise ValueError('stock size "%s": type it as X x Y, e.g. 1219.2 x 2438.4 mm or 48 x 96 in' % text.strip())
    k = 25.4 if inch else 10.0 if cm else 1.0
    w, l = float(nums[0]) * k, float(nums[1]) * k
    if min(w, l) <= 0:
        raise ValueError('stock size "%s": both sizes must be more than 0' % text.strip())
    return round(w, 3), round(l, 3)       # 48 in = 1219.2 mm, not 1219.1999999 (21 Dec 2026)


def run_check(path, thick_mm, stock_mm, bit, slug_mm, units, wcs):
    """nm_gcheck.full_check on the file with the dialog's values. bit: a Fusion tool (its number, description and
    diameter are checked against the file) or None (from the file). Returns full_check's result."""
    import nm_gcheck
    S = _sheet()
    kw = {}
    if bit is not None:
        d = S.describe(bit)
        kw = {'bit_num': S._num(bit), 'bit_desc': d.split(' = ', 1)[1] if ' = ' in d else d,
              'bit_mm': S._dia(bit) * 10}
    return nm_gcheck.full_check(path, thick_mm=thick_mm, stock_mm=stock_mm, units=units, wcs=wcs, slug_mm=slug_mm,
                                title='NM Check G-code', **kw)


def report_html(lines):
    """The report for the dialog: the "!" lines first, in red, then the rest (dim for the detail lines)."""
    bad = [ln.strip() for ln in lines if ln.strip().startswith('!')]
    rest = [ln for ln in lines if not ln.strip().startswith('!')]
    out = []
    if bad:
        out.append('<b><span style="color:%s">%d thing%s to look at before cutting:</span></b>' % (
            RED, len(bad), '' if len(bad) == 1 else 's'))
        out += ['<span style="color:%s">%s</span>' % (RED, html.escape(b)) for b in bad]
        out.append('')
    else:
        out.append('<b>No "!" lines: the checks found nothing against this file.</b>')
    for ln in rest:
        t = html.escape(ln.strip())
        out.append(('&nbsp;&nbsp;&nbsp;&nbsp;<span style="color:%s">%s</span>' % (DIM, t)) if ln.startswith('    ')
                   else t)
    return '<br>'.join(out)


def _values(inputs):
    """(path, thickness mm, stock (W, L) or None, bit Tool or None, slug mm, units, wcs, problem text or None)."""
    S = _sheet()
    path = os.path.expanduser(inputs.itemById('gc_file').value.strip())
    th = inputs.itemById('gc_thick')
    sl = inputs.itemById('gc_slug')
    why = None
    try:
        stock = parse_stock(inputs.itemById('gc_stock').value)
    except ValueError as e:
        stock, why = None, str(e)
    if not path:
        why = why or 'Pick a G-code file (Browse).'
    elif not os.path.isfile(path):
        why = why or 'No such file: %s' % path
    if not (th.isValidExpression and th.value > 0):
        why = why or 'Stock thickness: type a thickness above 0 (e.g. 12 mm).'
    if not (sl.isValidExpression and sl.value >= 0):
        why = why or 'Cut-outs over: type a size, 0 or more.'
    bi = inputs.itemById('gc_bit').selectedItem
    bit = None
    if bi is not None and bi.index > 0 and bi.index - 1 < len(state['bits']):
        lb, bit = state['bits'][bi.index - 1]
        if lb.startswith(S.CLASH):
            why = why or 'This bit\'s number is a different bit in your NM Shop Library: pick your own tool.'
    ui = inputs.itemById('gc_units').selectedItem
    units = UNITS[ui.index][1] if ui is not None else 'in'
    wi = inputs.itemById('gc_wcs').selectedItem
    wcs = wi.name if wi is not None else 'G54'
    return (path, th.value * 10 if th.isValidExpression else None, stock, bit,
            sl.value * 10 if sl.isValidExpression else 50.0, units, wcs, why)


def _check(inputs, log=True):
    """Runs the check with the dialog's values and puts the report in the dialog (and the log). Returns the lines."""
    box = inputs.itemById('gc_report')
    path, th, stock, bit, slug, units, wcs, why = _values(inputs)
    if why:
        _set(box, '<span style="color:%s"><b>%s</b></span>' % (RED, html.escape(why)))
        return None
    try:
        res = run_check(path, th, stock, bit, slug, units, wcs)
    except Exception as e:
        nm.log('check G-code %s:\n%s' % (path, traceback.format_exc()))
        _set(box, '<span style="color:%s"><b>! Could not read %s: %s</b></span>' % (RED, html.escape(path),
                                                                                    html.escape(str(e))))
        return None
    lines = res['lines']
    if stock is None:
        lines.insert(3, '  (stock size not given: the envelope is not checked; type it as X x Y to check it)')
    _set(box, report_html(lines))
    if log:
        nm.log('check G-code:\n' + '\n'.join(lines))
    return lines


def _set(box, html_):
    if box is not None and box.formattedText != html_:
        box.formattedText = html_
        state['last_html'] = html_


def _remember(inputs):
    """The dialog's values into nm_sheet's settings (gc_* keys) and saved."""
    S = _sheet()
    S.load()
    last = S.last
    last['gc_file'] = inputs.itemById('gc_file').value.strip()
    for k in ('gc_thick', 'gc_slug'):
        v = inputs.itemById(k)
        if v.isValidExpression:
            last[k] = v.expression
    last['gc_stock'] = inputs.itemById('gc_stock').value.strip()
    bi = inputs.itemById('gc_bit').selectedItem
    last['gc_bit'] = '' if bi is None or bi.index == 0 else bi.name
    ui = inputs.itemById('gc_units').selectedItem
    last['gc_units'] = ui.index if ui is not None else 1
    wi = inputs.itemById('gc_wcs').selectedItem
    last['gc_wcs'] = wi.name if wi is not None else 'G54'
    S.save()


class Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            S = _sheet()
            S.load()
            last = S.last
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False
            cmd.okButtonText = 'Close'
            cmd.setDialogInitialSize(640, 640)
            cmd.setDialogMinimumSize(520, 480)
            inputs = cmd.commandInputs
            cam = S._cam()
            try:
                state['bits'] = S.bits(cam, bool(last.get('otherlibs'))) if cam else []
            except Exception:
                nm.log('check G-code: bit list:\n' + traceback.format_exc())
                state['bits'] = []
            v = inputs.addStringValueInput('gc_file', 'G-code file', last.get('gc_file') or '')
            v.tooltip = 'The posted G-code to check (.tap, .nc, .gcode). Type the path or use Browse.'
            inputs.addBoolValueInput('gc_browse', 'Browse', False, '', False).tooltip = 'Pick the G-code file.'
            v = inputs.addValueInput('gc_thick', 'Stock thickness', 'mm',
                                     adsk.core.ValueInput.createByString(last.get('gc_thick') or '12 mm'))
            v.tooltip = ('The sheet\'s thickness (the model\'s). NM files zero Z on the spoilboard, so this is the top of '
                         'the stock: it tells a spoilboard file (deepest cut Z 0) from one zeroed on the top of the '
                         'sheet (deepest cut minus the thickness), and sets the V-bit width for the names check.')
            v = inputs.addStringValueInput('gc_stock', 'Stock size X x Y', last.get('gc_stock') or '')
            v.tooltip = ('The stock from XY0 = its front-left corner, X (left to right) by Y (front to back), e.g. '
                         '1219.2 x 2438.4 mm or 48 x 96 in. Every cut must stay inside it + the bit radius (the offcut '
                         'line\'s ends may run 3 mm past it into the air, as NM plans them). Blank = not known: the '
                         'envelope is not checked.')
            labels = [FROM_FILE] + [lb for lb, _ in state['bits']]
            want = last.get('gc_bit') or FROM_FILE
            d = inputs.addDropDownCommandInput('gc_bit', 'Through-cut bit', adsk.core.DropDownStyles.TextListDropDownStyle)
            for lb in labels:
                d.listItems.add(lb, lb == (want if want in labels else FROM_FILE))
            d.tooltip = ('The bit you will cut through with, from your tool library: its number and description are '
                         'checked against the file (a different tool number, or the same number with another '
                         'description, is "!"), and its size is used for the checks. "From the file": the tool that goes '
                         'down to Z0, sized from the file\'s header.')
            v = inputs.addValueInput('gc_slug', 'Tab cut-outs over', 'mm',
                                     adsk.core.ValueInput.createByString(last.get('gc_slug') or '50 mm'))
            v.tooltip = ('A cut-out whose slug is at least this both ways must have tabs and be held (NM Sheet Setup\'s '
                         '"Tab cut-outs over"). 0 = not checked.')
            d = inputs.addDropDownCommandInput('gc_units', 'Units', adsk.core.DropDownStyles.TextListDropDownStyle)
            ui = last.get('gc_units', 1)
            ui = ui if isinstance(ui, int) and 0 <= ui < len(UNITS) else 1
            for k, (lb, _) in enumerate(UNITS):
                d.listItems.add(lb, k == ui)
            d.tooltip = 'Units the file must be in: the Avid / Mach4 runs inch (G20). Either: G20 or G21, but one must be there.'
            d = inputs.addDropDownCommandInput('gc_wcs', 'Work offset', adsk.core.DropDownStyles.TextListDropDownStyle)
            w = last.get('gc_wcs') if last.get('gc_wcs') in WCS else 'G54'
            for x in WCS:
                d.listItems.add(x, x == w)
            d.tooltip = ('The work offset you zero in Mach4 (G54 for NM jobs). Any other offset in the file is "!": '
                         'Mach4 keeps a separate zero per offset (the 20 Nov 2026 spoilboard dive was G56).')
            inputs.addBoolValueInput('gc_run', 'Check now', False, '', False).tooltip = (
                'Read the file and run every check with the values above. Nothing is written.')
            box = inputs.addTextBoxCommandInput('gc_report', '', 'Pick a file (Browse), then Check now.', 16, True)
            box.isFullWidth = True
            for ev, h in ((cmd.execute, Execute()), (cmd.inputChanged, Changed()), (cmd.validateInputs, Validate())):
                ev.add(h)
                nm.handlers.append(h)
        except Exception:
            nm.log('check G-code dialog failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Check G-code failed:\n' + traceback.format_exc())


class Changed(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        try:
            inputs = args.input.parentCommand.commandInputs
            k = args.input.id
            if k == 'gc_browse':
                dlg = nm.ui.createFileDialog()
                dlg.isMultiSelectEnabled = False
                dlg.title = 'G-code to check'
                dlg.filter = FILTER
                dlg.filterIndex = 0
                cur = os.path.expanduser(inputs.itemById('gc_file').value.strip())
                if cur and os.path.isdir(os.path.dirname(cur)):
                    dlg.initialDirectory = os.path.dirname(cur)
                if dlg.showOpen() == adsk.core.DialogResults.DialogOK and dlg.filename:
                    inputs.itemById('gc_file').value = dlg.filename
                    _check(inputs)
                return
            if k == 'gc_run':
                _check(inputs)
                return
            if k in ('gc_file', 'gc_thick', 'gc_stock', 'gc_bit', 'gc_slug', 'gc_units', 'gc_wcs') and \
                    state.get('last_html'):
                box = inputs.itemById('gc_report')
                note = '<i>Values changed: press Check now for a fresh report.</i><br>'
                if box is not None and not box.formattedText.startswith(note):
                    box.formattedText = note + state['last_html']
        except Exception:
            nm.log('check G-code dialog:\n' + traceback.format_exc())


class Validate(adsk.core.ValidateInputsEventHandler):
    def notify(self, args):
        args.areInputsValid = True              # Close always works: the command changes nothing


class Execute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            inputs = args.command.commandInputs
            _remember(inputs)
            nm.log('check G-code closed (values saved)')
        except Exception:
            nm.log('check G-code:\n' + traceback.format_exc())


def register(mod):
    global nm
    nm = mod
    unregister(mod)
    c = nm.ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'NM Check G-code',
        'Check a posted G-code file before cutting: Z zero on the spoilboard, nothing below it, every board cut free, '
        'every cut on the stock, units and work offset, Mach4 lint, the bit, names, tabs, cut-outs and cut order. '
        'Read only.', os.path.join(HERE, 'resources', 'edit'))
    h = Created()
    c.commandCreated.add(h)
    nm.handlers.append(h)
    panel = nm.ui.allToolbarPanels.itemById(PANEL_ID)
    if panel:
        if panel.controls.itemById(AFTER_ID):
            panel.controls.addCommand(c, AFTER_ID, False)
        else:
            panel.controls.addCommand(c)


def unregister(mod):
    ui = mod.ui
    panel = ui.allToolbarPanels.itemById(PANEL_ID)
    if panel and panel.controls.itemById(CMD_ID):
        panel.controls.itemById(CMD_ID).deleteMe()
    d = ui.commandDefinitions.itemById(CMD_ID)
    if d:
        d.deleteMe()
