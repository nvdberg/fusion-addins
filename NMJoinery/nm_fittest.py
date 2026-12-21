"""
NM Fit Test (Design > Create): a small test plate for one sheet, to find the gap that fits before a real job.

You measure the sheet with calipers and type that thickness. It makes a "Flat Fit test <t> mm" component, already
flat, so NM Sheet Setup and NM Name Trace take it straight away (no Lay Flat needed):
  - Fit plate, one column per gap (default +0.2 / +0.25 / +0.3 / +0.35 mm per side, round the 0.3 default):
      finger slots: open notches strip width + 2 gap wide from the front edge, as deep as a real finger joint (t + gap / 2),
                    through. Width is what matters: both the finger and the notch are cut by the bit; the sheet's faces are not.
                    A real NM Joint corner makes the finger 1 gap narrower and the notch 1 gap wider (gap / 2 per wall on
                    both boards): together 2 gap of play. Here the strip is nominal and the slot takes all of it: same fit.
      holes (option):       peg diameter + 2 gap, through (round fit; turn the peg 90 deg to see X / Y backlash)
      blind slots (option): pockets (strip width + 2 gap) x (t + 2 gap), 3/4 of t deep, like behind a drawer face
    every slot has its corner relief (dogbones by default, the same as the joints); engraved: the gap, the finger
    slot's real width, the rule SLOT IS STRIP + 2 X GAP, and the thickness on top: one "Fit plate name" wire for the Name Trace.
  - Fit strip: a plain strip from the same sheet, the finger: stand its end in the notches.
  - Fit peg: a round disc from the same sheet for the holes (small: use tabs in NM Sheet Setup, or tape it down).
Bit: pick it in the dialog (the global nmj_bit, a bit from the NM Shop Library or Custom, e.g. 1/4 in); it is the
<prefix>bit parameter and sizes every dogbone / T-bone, so make it the bit that will cut the plate.
Sizes are parameters (<prefix>t, <prefix>g1..., <prefix>bit, Change Parameters); the engraved numbers are not, so for another
thickness run it again.
"""
import os, re, math, traceback
import adsk.core, adsk.fusion

CMD_ID = 'nmjFitTest'
PANEL_ID = 'SolidCreatePanel'
HERE = os.path.dirname(os.path.abspath(__file__))
VI = adsk.core.ValueInput.createByString
NEW = adsk.fusion.FeatureOperations.NewBodyFeatureOperation
CUT = adsk.fusion.FeatureOperations.CutFeatureOperation
RELIEFS = ['None (square)', 'Dogbones', 'T-bones sideways (into the slot walls)', 'T-bones deep (past the slot end)']
DEFAULTS = {'t': '12 mm', 'gaps': '0.2, 0.25, 0.3, 0.35', 'sw': '24 mm', 'sl': '150 mm', 'holes': True, 'pd': '20 mm', 'blind': False,
            'efrac': 0.75, 'relief': 1, 'th': '5 mm', 'bit': 'nmj_bit'}
PLATE, STRIP, PEG = 'Fit plate', 'Fit strip', 'Fit peg'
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


def gaps_of(text):
    """'0, 0.1, .2 0.3' -> [0.0, 0.1, 0.2, 0.3] (mm per side); None when it does not read."""
    try:
        out = [float(x) for x in re.split(r'[,;\s]+', (text or '').strip()) if x]
    except ValueError:
        return None
    return out if 1 <= len(out) <= 6 and all(0 <= g <= 2 for g in out) else None


def label(g):
    """0 -> '+0', 0.1 -> '+0.1', 0.25 -> '+0.25'."""
    return '+' + ('%.2f' % g).rstrip('0').rstrip('.')


def bit_mm(o):
    """The chosen bit in mm: the global nmj_bit (6.35 when the design has none yet) or the typed size."""
    des = nm.design()
    e = (o.get('bit') or 'nmj_bit').strip()
    if e == 'nmj_bit':
        b = des.userParameters.itemByName('nmj_bit')
        return b.value * 10 if b else 6.35
    return des.unitsManager.evaluateExpression(e, 'mm') * 10       # Fusion gives cm


def bit_text(d_mm):
    """6.35 -> '1/4 IN', 6 -> '6 MM' (the engraving font has no inch mark)."""
    f = nm.frac(d_mm / 10)
    if '/' in f or abs(d_mm / 25.4 - round(d_mm / 25.4)) < 1e-3:
        return f.replace('"', '') + ' IN'
    return ('%.2f' % d_mm).rstrip('0').rstrip('.') + ' MM'


def check(o):
    """Problems with the options (empty when it can be built)."""
    um = nm.design().unitsManager
    mm = lambda k: um.evaluateExpression(o[k], 'mm') * 10          # Fusion gives cm
    bit = bit_mm(o)
    out = []
    if not 1 <= bit <= 25.4:
        out.append('Bit diameter 1 to 25.4 mm (1 in): check the number.')
    g = gaps_of(o['gaps'])
    if g is None:
        out.append('Gaps: 1 to 6 numbers from 0 to 2 (mm per side), e.g. 0, 0.1, 0.2, 0.3')
        g = [0]
    if not 3 <= mm('t') <= 40:
        out.append('Thickness 3 to 40 mm: check the number.')
    if mm('sw') < bit + 1:
        out.append('Strip width must be more than the bit (%.2f mm) + 1 mm.' % bit)
    if mm('sl') < 2 * mm('t'):
        out.append('The strip must be at least twice as long as the sheet is thick.')
    if o['holes'] and mm('pd') < bit + 1:
        out.append('Peg diameter must be more than the bit (%.2f mm) + 1 mm.' % bit)
    if o['blind'] and mm('t') < bit + 0.5:
        out.append('Blind slots need a sheet thicker than the bit (%.2f mm).' % bit)
    if o['blind'] and not 0.25 <= float(o['efrac']) <= 1:
        out.append('Blind slot depth: 0.25 to 1 x the thickness.')
    return out


def _wire(texts, h_cm):
    """One wire body with all texts: [(text, x centre cm, baseline y cm)], flat at z 0."""
    import nm_engrave as E
    k = h_cm / E.CELL_H
    curves = []
    for text, xc, yb in texts:
        for line in E.strokes(E.clean(text)):
            pts = [adsk.core.Point3D.create(xc + x * k, yb + y * k, 0) for x, y in line]
            for a, b in zip(pts, pts[1:]):
                if a.distanceTo(b) > 1e-6:
                    curves.append(adsk.core.Line3D.create(a, b))
    w = adsk.fusion.TemporaryBRepManager.get().createWireFromCurves(curves, True)
    return w[0] if isinstance(w, (list, tuple)) else w


def build(o):
    """Makes the fit test from the options o in the active design. Returns (occurrence, text lines)."""
    import nm_drawer as dr
    import nm_engrave as E
    des = nm.design()
    nm.ensure_globals(des)
    um, up = des.unitsManager, des.userParameters
    mm = lambda e: um.evaluateExpression(e, 'mm') * 10             # Fusion gives cm
    gaps = gaps_of(o['gaps'])
    n = len(gaps)
    tm = mm(o['t'])
    thick = ('%.2f' % tm).rstrip('0').rstrip('.')
    if '.' not in thick:
        thick += '.0'
    pre = dr.unique_prefix(des, 'fit' + thick.replace('.', 'p'))
    h, M = mm(o['th']), E.MARGIN
    bd = bit_mm(o)
    r = bd / 2                                            # bit radius, mm
    gmax = max(gaps)
    holes_on, blind_on = bool(o['holes']), bool(o['blind'])
    # rows from the front edge (y = 0) up, in mm: finger slots, labels, blind slots, labels, holes, labels, title
    y_l1 = tm + gmax / 2 + r + M                          # past the relief at the slot ends
    y_w1 = y_l1 + h + M                                   # second line: the slot's real width
    y, rows_t = y_w1 + h + M, [y_l1]                      # next free y, gap label rows
    y_b = y_h = 0
    if blind_on:
        y_b = y + r + tm / 2 + gmax                       # blind slot centre line
        rows_t.append(y_b + tm / 2 + gmax + r + M)
        y = rows_t[-1] + h + M
    if holes_on:
        y_h = y + mm(o['pd']) / 2 + gmax                  # hole centre line
        rows_t.append(y_h + mm(o['pd']) / 2 + gmax + M)
        y = rows_t[-1] + h + M
    y_s = y + M                                           # 'SLOT IS STRIP + 2 X GAP', title above it
    y_ti = y_s + h + M
    ph = y_ti + h + 2 * M
    params = [('t', o['t']), ('bit', o.get('bit') or 'nmj_bit')] + [('g%d' % (i + 1), '%g mm' % g) for i, g in enumerate(gaps)] + [('sw', o['sw']), ('sl', o['sl'])]
    if blind_on:
        params += [('fd', '%g * {t}' % float(o['efrac'])), ('yb', '%g mm' % y_b)]
    if holes_on:
        params += [('pd', o['pd']), ('yh', '%g mm' % y_h)]
    params += [('p', '%s + 2 * %g mm + 4 * {bit} / 2 + 6 mm' % ('max({sw}; {pd})' if holes_on else '{sw}', gmax)),
               ('ph', '%g mm' % ph), ('pw', '%d * {p}' % n)]
    notes = {'t': 'sheet thickness as measured (calipers)', 'bit': 'bit diameter (sets the dogbones / T-bones)', 'sw': 'strip width (the finger; slots = this + 2 gap)',
             'sl': 'strip length', 'fd': 'blind slot depth',
             'pd': 'peg diameter (holes = this + 2 gap)', 'p': 'column spacing', 'yb': 'blind slot row (centre)',
             'yh': 'hole row (centre)', 'ph': 'plate depth', 'pw': 'plate width'}
    ex = lambda e: re.sub(r'\{(\w+)\}', lambda m: pre + m.group(1), e)
    for k, e in params:
        up.add(pre + k, VI(ex(e)), 'mm', 'Fit test %s mm: %s' % (thick, notes.get(k, 'gap per side, column ' + k[1:])))

    occ = des.rootComponent.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    comp = occ.component
    comp.name = 'Flat Fit test %s mm' % thick
    m = dr.Maker(comp, pre)
    plate = m.box(PLATE, '0', '0', '{pw}', '{ph}', '0', '{t}')
    relief = int(o['relief'])
    q = '{bit} / 2 / sqrt(2)'

    def corner(x, y, sx, sy, axis):
        """Relief circle sketch for the inside corner (x, y); (sx, sy) = signs into the slot; axis = the slot's
        length direction ('x' / 'y'): sideways T-bones go across it, deep ones along it."""
        if relief == 1:
            cx, cy = '%s %s %s' % (x, sx, q), '%s %s %s' % (y, sy, q)
        elif (relief == 2) == (axis == 'y'):          # off the corner along y
            cx, cy = x, '%s %s {bit} / 2' % (y, sy)
        else:
            cx, cy = '%s %s {bit} / 2' % (x, sx), y
        sk = comp.sketches.add(comp.xYConstructionPlane)
        sk.name = 'Sk fit relief'
        m.circle(sk, m.x(cx), m.x(cy), m.x('{bit}'))
        return sk

    fingers, blind, holes, texts = [], [], [], []
    for i in range(n):
        c, g = '(%d + 0.5) * {p}' % i, '{g%d}' % (i + 1)
        xc = (i + 0.5) * m.ev(m.x('{p}')) * 10
        # finger slot: open at the front edge, the strip stands in it like the other board's finger
        x0, x1, y1 = '%s - {sw} / 2 - %s' % (c, g), '%s + {sw} / 2 + %s' % (c, g), '{t} + %s / 2' % g
        sk = comp.sketches.add(comp.xYConstructionPlane)
        sk.name = 'Sk fit finger %d' % (i + 1)
        m.rect(sk, m.x(x0), m.x('-1 mm'), m.x(x1), m.x(y1))
        fingers.append(sk)
        if relief:
            fingers += [corner(x0, y1, '+', '-', 'y'), corner(x1, y1, '-', '-', 'y')]
        if blind_on:
            # blind slot: the strip's end (t x strip width) goes in
            bx0, bx1 = '%s - {sw} / 2 - %s' % (c, g), '%s + {sw} / 2 + %s' % (c, g)
            by0, by1 = '{yb} - {t} / 2 - %s' % g, '{yb} + {t} / 2 + %s' % g
            sk = comp.sketches.add(comp.xYConstructionPlane)
            sk.name = 'Sk fit blind %d' % (i + 1)
            m.rect(sk, m.x(bx0), m.x(by0), m.x(bx1), m.x(by1))
            blind.append(sk)
            if relief:
                blind += [corner(bx, by, sx, sy, 'x') for bx, sx in ((bx0, '+'), (bx1, '-')) for by, sy in ((by0, '+'), (by1, '-'))]
        if holes_on:
            sk = comp.sketches.add(comp.xYConstructionPlane)
            sk.name = 'Sk fit hole %d' % (i + 1)
            m.circle(sk, m.x(c), m.x('{yh}'), m.x('{pd} + 2 * %s' % g))
            holes.append(sk)
        texts += [(label(gaps[i]), xc, y) for y in rows_t] + [('%.2f' % (mm(o['sw']) + 2 * gaps[i]), xc, y_w1)]
    pw = m.ev(m.x('{pw}')) * 10
    bt = bit_text(bd)
    for title in ('%s MM - %s BIT - GAP PER SIDE' % (thick, bt), '%s MM - %s BIT' % (thick, bt), '%s MM' % thick):
        if E.width_mm(E.clean(title), h) <= pw - 2 * M:
            break
    sws = ('%.2f' % mm(o['sw'])).rstrip('0').rstrip('.')
    for rule in ('SLOT IS STRIP %s + 2 X GAP' % sws, 'STRIP + 2 X GAP', '2 X GAP'):
        if E.width_mm(E.clean(rule), h) <= pw - 2 * M:
            break
    for name, sks, z0 in (('Fit finger slots', fingers, '-1 mm'), ('Fit blind slots', blind, '{t} - {fd}'), ('Fit holes', holes, '-1 mm')):
        if sks:
            m.extrude(sks, CUT, m.x(z0), m.x('{t} + 1 mm'), [plate]).name = name

    # 25 mm apart, as Lay Flat leaves round finger boards: a 1/2" bit runs round 10 mm gaps as one cut (8 Dec 2026)
    m.box(STRIP, '{pw} + 25 mm', '0', '{pw} + 25 mm + {sw}', '{sl}', '0', '{t}')
    if holes_on:
        sk = comp.sketches.add(comp.xYConstructionPlane)
        sk.name = 'Sk ' + PEG
        m.circle(sk, m.x('{pw} + 50 mm + {sw} + {pd} / 2'), m.x('{pd} / 2'), m.x('{pd}'))
        f = m.extrude(sk, NEW, '0', m.x('{t}'))
        f.name = PEG
        f.bodies.item(0).name = PEG

    # engraved sizes: one wire on the plate top (built at z 0, moved up by t, so it stays on top after a change)
    tw = [x for x in texts if E.width_mm(E.clean(x[0]), h) < m.ev(m.x('{p}')) * 10 - 2] + [(rule, pw / 2, y_s), (title, pw / 2, y_ti)]
    w = _wire([(E.clean(s), xc / 10, y / 10) for s, xc, y in tw], h / 10)
    bf = comp.features.baseFeatures.add()
    bf.startEdit()
    try:
        comp.bRepBodies.add(w, bf)
    finally:
        bf.finishEdit()
    bf.name = 'Fit test sizes'
    wb = bf.bodies.item(0)
    wb.name = PLATE + E.SUFFIX
    oc = adsk.core.ObjectCollection.create()
    oc.add(wb)
    mi = comp.features.moveFeatures.createInput2(oc)
    mi.defineAsTranslateXYZ(VI('0 mm'), VI('0 mm'), VI(m.x('{t}')), True)
    comp.features.moveFeatures.add(mi).name = 'Fit test sizes on top'

    bad = [des.timeline.item(i).name for i in range(des.timeline.count)
           if des.timeline.item(i).healthState != adsk.fusion.FeatureHealthStates.HealthyFeatureHealthState]
    lines = ['Fit test %s mm: plate %.0f x %.0f mm, %d columns (%s mm per side), strip %s x %s%s'
             % (thick, pw, ph, n, ' / '.join(label(g) for g in gaps), o['sw'], o['sl'], ', peg %s' % o['pd'] if holes_on else ''),
             'Finger slots %s wide%s; relief: %s for a %s bit (%.2f mm, %sbit = %s); parameters %s...'
             % (' / '.join('%.2f' % (mm(o['sw']) + 2 * g) for g in gaps),
                ', blind slots %.2f mm deep' % (float(o['efrac']) * tm) if blind_on else '', RELIEFS[relief], bt.lower().replace(' in', '"'), bd, pre, o.get('bit') or 'nmj_bit', pre)]
    if len(tw) < len(texts) + 2:
        lines.append('Some labels did not fit between the columns: make the text smaller')
    if bad:
        lines.append('Check the timeline: %s' % ', '.join(bad))
    return occ, lines


# ------------------------------------------------------------------------------------------------- dialog
def _bit_expr(inputs):
    dd = inputs.itemById('bit')
    i = dd.selectedItem.index if dd.selectedItem else 0
    bits = _bits
    if i == 0:
        return 'nmj_bit'
    if i <= len(bits):
        return '%g mm' % round(bits[i - 1][0] * 10, 4)
    return inputs.itemById('bit_custom').expression


_bits = []


def _opts(inputs):
    it = inputs.itemById
    return {'bit': _bit_expr(inputs), 't': it('t').expression, 'gaps': it('gaps').value, 'sw': it('sw').expression, 'sl': it('sl').expression,
            'holes': it('holes').value, 'pd': it('pd').expression, 'blind': it('blind').value, 'efrac': it('efrac').value,
            'relief': it('relief').selectedItem.index, 'th': it('th').expression}


def _info(inputs):
    box = inputs.itemById('info')
    _vis(inputs.itemById('pd'), inputs.itemById('holes').value)
    _vis(inputs.itemById('efrac'), inputs.itemById('blind').value)
    dd = inputs.itemById('bit')
    _vis(inputs.itemById('bit_custom'), bool(dd.selectedItem) and dd.selectedItem.index == dd.listItems.count - 1)
    try:
        o = _opts(inputs)
        bad = check(o)
    except Exception:
        _text(box, 'Fill in every size.')
        return
    if bad:
        _text(box, '<br>'.join(bad))
        return
    g = gaps_of(o['gaps'])
    sw = nm.design().unitsManager.evaluateExpression(o['sw'], 'mm') * 10
    bd = bit_mm(o)
    box.formattedText = ('Dogbones for a %s bit (%.2f mm). ' % (bit_text(bd).lower().replace(' in', '"'), bd) +
                         '%d columns. Slots for the %.2f mm strip (2 x the gap wider): %s mm. The number that fits goes '
                         'straight into NM Joint as its gap. Then NM Sheet Setup on "Flat Fit test", NM Name Trace.'
                         % (len(g), sw, ', '.join('%s = %.2f' % (label(x), sw + 2 * x) for x in g)))


class Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False
            inputs = cmd.commandInputs

            def val(id_, name, tip):
                v = inputs.addValueInput(id_, name, 'mm', VI(last[id_]))
                v.tooltip = tip
            val('t', 'Sheet thickness (measured)', 'Measure the sheet with calipers in a few places and type the '
                'average: the slots are cut this deep (+ gap / 2), as in a real joint.')
            s = inputs.addStringValueInput('gaps', 'Gaps per side (mm)', last['gaps'])
            s.tooltip = 'The glue gap on each side of a finger. The opening is cut 2 x this wider than the strip: 0.1 = 0.2 in '\
                'total. One column per gap, each engraved: 0.2, 0.25, 0.3, 0.35 tests round the 0.3 default (NM joints use nmj_gap).'
            val('sw', 'Strip width', 'The test strip is the finger; every slot is this + 2 x the gap. About 2 x the '
                'thickness is what NM Joint makes (24 mm for 12 mm).')
            val('sl', 'Strip length', 'Long enough to hold while you push it in.')
            hc = inputs.addBoolValueInput('holes', 'Round holes + peg', True, '', bool(last['holes']))
            hc.tooltip = 'A row of round holes and a round peg: the round fit and X / Y backlash (turn the peg 90 deg).'
            val('pd', 'Peg diameter', 'The round peg (cut from the same sheet); the holes are this + 2 x the gap.')
            bc = inputs.addBoolValueInput('blind', 'Blind slots', True, '', bool(last['blind']))
            bc.tooltip = 'A row of pockets as behind a drawer face: here the thickness of the sheet matters too.'
            f = inputs.addFloatSpinnerCommandInput('efrac', 'Blind slot depth x thickness', '', 0.25, 1, 0.05,
                                                   float(last['efrac']))
            f.tooltip = 'As in NM Drawer: 0.75 = the tab slots behind a drawer face.'
            d = inputs.addDropDownCommandInput('relief', 'Corners', adsk.core.DropDownStyles.TextListDropDownStyle)
            for i, nme in enumerate(RELIEFS):
                d.listItems.add(nme, i == int(last['relief']))
            d.tooltip = 'Use the same as your joints, so the test shows how they will fit.'
            global _bits
            try:
                _bits = nm.library_bits()
            except Exception:
                _bits = []
            dd = inputs.addDropDownCommandInput('bit', 'Bit', adsk.core.DropDownStyles.TextListDropDownStyle)
            dd.tooltip = 'The bit that will cut the plate: it sets the dogbone / T-bone size. Pick the global nmj_bit (the ' \
                'joints in this design use it), a bit from the NM Shop Library, or Custom and type it, e.g. 1/4 in.'
            gb = nm.design().userParameters.itemByName('nmj_bit')
            dd.listItems.add('Global nmj_bit (%s)' % (gb.expression if gb else '6.35 mm'), True)
            for dcm, nums in _bits:
                dd.listItems.add('%s  %.2f mm   T%s' % (nm.frac(dcm), dcm * 10, ' T'.join(str(k) for k in nums)), False)
            dd.listItems.add('Custom', False)
            cust = inputs.addValueInput('bit_custom', 'Bit diameter', 'mm', VI('1/4 in'))
            cust.tooltip = 'Type the bit size in any unit: 1/4 in, 6.35 mm, 6 mm.'
            e = (last.get('bit') or 'nmj_bit').strip()
            if e != 'nmj_bit':
                try:
                    v = nm.design().unitsManager.evaluateExpression(e, 'mm')
                except Exception:
                    v = None
                idx = next((i for i, (dcm, _) in enumerate(_bits) if v is not None and abs(dcm - v) < 1e-4), None)
                if idx is not None and e.replace(' ', '').endswith('mm'):
                    dd.listItems.item(idx + 1).isSelected = True
                else:
                    dd.listItems.item(dd.listItems.count - 1).isSelected = True
                    cust.expression = e
            val('th', 'Text height', 'Engraved gap sizes, thickness and bit (one wire for NM Name Trace).')
            inputs.addTextBoxCommandInput('info', '', '', 5, True).isFullWidth = True
            _info(inputs)
            for ev, h in ((cmd.execute, Execute()), (cmd.inputChanged, Changed()), (cmd.validateInputs, Validate())):
                ev.add(h)
                nm.handlers.append(h)
        except Exception:
            nm.log('fit test dialog failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Fit Test failed:\n' + traceback.format_exc())


class Changed(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        try:
            _info(args.input.parentCommand.commandInputs)
        except Exception:
            nm.log('fit test dialog:\n' + traceback.format_exc())


class Validate(adsk.core.ValidateInputsEventHandler):
    def notify(self, args):
        try:
            inputs = args.inputs
            ok = all(inputs.itemById(k).isValidExpression for k in ('t', 'sw', 'sl', 'pd', 'th', 'bit_custom'))
            args.areInputsValid = ok and not check(_opts(inputs))
        except Exception:
            args.areInputsValid = False


class Execute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            des = nm.design()
            if des.designType != adsk.fusion.DesignTypes.ParametricDesignType:
                nm.ui.messageBox('NM Fit Test needs timeline history: turn on "Capture Design History".')
                return
            o = _opts(args.command.commandInputs)
            last.update(o)
            occ, lines = build(o)
            nm.log('fit test: ' + ' | '.join(lines))
            nm.ui.messageBox('\n'.join(lines + ['', 'Next: NM Sheet Setup (Manufacture), then NM Name Trace for the '
                                                'numbers. Stand the strip in each slot like a finger; the one that goes in '
                                                'by hand and holds is your gap: type that number in NM Joint.']), 'NM Fit Test')
        except Exception:
            nm.log('fit test failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Fit Test failed:\n' + traceback.format_exc())


def register(mod):
    global nm
    nm = mod
    unregister(mod)
    c = nm.ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'NM Fit Test',
        'A test plate for one sheet: finger slots (and round holes, blind slots) at a few gaps, each engraved, with a strip '
        'and a peg from the same sheet. Cut it first to see which gap fits.',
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
