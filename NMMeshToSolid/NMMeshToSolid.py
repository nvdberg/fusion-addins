"""
NMMeshToSolid - Fusion add-in: Solid > Create > NM-MeshtoSketch.

Pick a mesh body and a plane (construction plane or flat face, plus an optional offset).
The add-in cuts the mesh there and draws the section as TRUE geometry - lines, arcs, circles,
with round sizes (R3.3, D18.5, 1/4"...) - in a new sketch on that plane, ready to extrude / revolve
into an editable solid.  The fitting runs outside Fusion (engine/mts_engine.py in its own Python, see mts_setup.py).
"""
import os, sys, traceback, importlib
import math, bisect
import adsk.core, adsk.fusion

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import mts_setup  # noqa: E402
import mts_core  # noqa: E402

app = adsk.core.Application.get()
ui = app.userInterface
CMD_ID = 'nmMeshSectionSketch'
SOLID_ID = 'nmMeshToSolid'
PANEL_ID = 'SolidCreatePanel'
handlers = []


def log(msg):
    try:
        app.log('NMMeshToSolid: ' + msg)
    except Exception:
        pass


_declined = []


def install_engine():
    """Download the engine's own Python and libraries, with a progress window. True when it is ready."""
    pd = ui.createProgressDialog()
    pd.isCancelButtonShown = True
    pd.show('Mesh to Solid: one-time set-up', 'Starting ...', 0, 5, 0)
    n = [0]

    def say(m):
        n[0] += 1
        pd.message = m + '\n(takes a few minutes; Fusion waits meanwhile)'
        pd.progressValue = min(n[0], 5)
        adsk.doEvents()

    def tick():
        adsk.doEvents()
        return not pd.wasCancelled

    try:
        mts_setup.install(say, tick)
        log('engine installed in ' + mts_setup.data_dir())
        return True
    finally:
        pd.hide()


def ensure_engine(again=True):
    """True when the engine can run. Asks once to install it (again=False: not if the user already said no)."""
    if mts_setup.ready():
        return True
    if not again and _declined:
        return False
    B = adsk.core.MessageBoxButtonTypes
    r = ui.messageBox('Mesh to Solid needs its calculation engine: a Python of its own with numpy, scipy and a few '
                      'more libraries.\n\nInstall it now? One time only: about 300 MB to download, a few minutes. '
                      'It goes into one folder of its own and changes nothing else on this computer:\n%s\n\n'
                      'Nothing about you or your designs is sent.' % mts_setup.data_dir(),
                      'Mesh to Solid: one-time set-up', B.YesNoButtonType)
    if r != adsk.core.DialogResults.DialogYes:
        _declined.append(1)
        return False
    try:
        install_engine()
    except Exception as e:
        log('engine set-up failed: %s' % e)
        ui.messageBox('The set-up did not finish:\n\n%s\n\nNothing is broken. It needs internet; try again later '
                      '(click the command again). Details: %s'
                      % (str(e)[-900:], os.path.join(mts_setup.data_dir(), 'setup_log.txt')), 'Mesh to Solid: one-time set-up')
        return False
    return mts_setup.ready()


DIRS = ('Top (XY)', 'Front (XZ)', 'Side (YZ)', 'Pick a plane or flat face', 'All three: Top + Front + Side')
_MESH = {}


def mesh_data(body):
    """(node coordinates cm, triangle node indices, bounding-box centre) of a mesh body; kept per body."""
    try:
        key = body.entityToken
    except Exception:
        key = body.name
    d = _MESH.get(key)
    if d is None:
        m = body.displayMesh
        co = list(m.nodeCoordinatesAsDouble); idx = list(m.nodeIndices)
        c = [(min(co[k::3]) + max(co[k::3])) / 2.0 for k in range(3)]
        _MESH.clear(); d = _MESH[key] = (co, idx, c)
    return d


def base_plane(body, which, picked=None):
    """(plane entity, point on it, unit normal, distance from the plane to the middle of the mesh in cm)."""
    comp = body.parentComponent
    ent = picked if picked is not None else (comp.xYConstructionPlane, comp.xZConstructionPlane, comp.yZConstructionPlane)[which]
    g = ent.geometry; n = g.normal; n.normalize(); c = mesh_data(body)[2]
    d0 = (c[0] - g.origin.x) * n.x + (c[1] - g.origin.y) * n.y + (c[2] - g.origin.z) * n.z
    return ent, adsk.core.Point3D.create(c[0] - d0 * n.x, c[1] - d0 * n.y, c[2] - d0 * n.z), n, d0


_CUT = {}


def section_segments(body, p, n, off):
    """Where the plane through p + off*n cuts the mesh triangles: flat list x,y,z,x,y,z per line piece (cm).
    Per mesh + direction the heights of all points are kept and the triangles sorted by their lowest point, so a
    drag step only looks at triangles that can reach the plane."""
    co, idx, _ = mesh_data(body)
    nx, ny, nz = n.x, n.y, n.z
    key = (id(co), round(nx, 9), round(ny, 9), round(nz, 9))
    if _CUT.get('key') != key:
        d = [co[k] * nx + co[k + 1] * ny + co[k + 2] * nz for k in range(0, len(co), 3)]
        ia = idx[0::3]; ib = idx[1::3]; ic = idx[2::3]
        da = [d[i] for i in ia]; db = [d[i] for i in ib]; dc = [d[i] for i in ic]
        lo = list(map(min, da, db, dc)); hi = list(map(max, da, db, dc))
        order = sorted(range(len(lo)), key=lo.__getitem__)
        _CUT.clear(); _CUT.update(key=key, v=(d, ia, ib, ic, hi, order, [lo[i] for i in order]))
    d, ia, ib, ic, hi, order, slo = _CUT['v']
    c = (p.x * nx + p.y * ny + p.z * nz) + off
    out = []
    for t in order[:bisect.bisect_right(slo, c)]:
        if hi[t] <= c:
            continue
        a, b, e = ia[t], ib[t], ic[t]; da, db, de = d[a] - c, d[b] - c, d[e] - c
        if (da > 0) == (db > 0) == (de > 0):
            continue
        pts = []
        for (i, di), (j, dj) in (((a, da), (b, db)), ((b, db), (e, de)), ((e, de), (a, da))):
            if (di > 0) != (dj > 0):
                s = di / (di - dj); i3 = 3 * i; j3 = 3 * j
                pts += [co[i3] + s * (co[j3] - co[i3]), co[i3 + 1] + s * (co[j3 + 1] - co[i3 + 1]), co[i3 + 2] + s * (co[j3 + 2] - co[i3 + 2])]
        if len(pts) == 6:
            out += pts
    return out


def draw_preview(body, p, n, off):
    """Red section outline + the cutting plane's frame as custom graphics (preview only).  Returns line pieces drawn."""
    seg = section_segments(body, p, n, off)
    grp = body.parentComponent.customGraphicsGroups.add()
    if seg:
        ln = grp.addLines(adsk.fusion.CustomGraphicsCoordinates.create(seg), [], False)
        ln.weight = 3; ln.depthPriority = 2
        ln.color = adsk.fusion.CustomGraphicsSolidColorEffect.create(adsk.core.Color.create(255, 70, 50, 255))
    # frame of the plane around the mesh
    co = mesh_data(body)[0]; lo = [min(co[k::3]) for k in range(3)]; hi = [max(co[k::3]) for k in range(3)]
    u = adsk.core.Vector3D.create(1, 0, 0) if abs(n.x) < 0.9 else adsk.core.Vector3D.create(0, 1, 0)
    v = n.crossProduct(u); v.normalize(); u = v.crossProduct(n); u.normalize()
    o = (p.x + off * n.x, p.y + off * n.y, p.z + off * n.z)
    cs = [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    pu = [(q[0] - o[0]) * u.x + (q[1] - o[1]) * u.y + (q[2] - o[2]) * u.z for q in cs]
    pv = [(q[0] - o[0]) * v.x + (q[1] - o[1]) * v.y + (q[2] - o[2]) * v.z for q in cs]
    m = 0.08 * max(max(pu) - min(pu), max(pv) - min(pv))
    box = [(min(pu) - m, min(pv) - m), (max(pu) + m, min(pv) - m), (max(pu) + m, max(pv) + m), (min(pu) - m, max(pv) + m)]
    fr = []
    for k in range(4):
        for a, b in (box[k], box[(k + 1) % 4]):
            fr += [o[0] + a * u.x + b * v.x, o[1] + a * u.y + b * v.y, o[2] + a * u.z + b * v.z]
    f = grp.addLines(adsk.fusion.CustomGraphicsCoordinates.create(fr), [], False)
    f.weight = 1; f.color = adsk.fusion.CustomGraphicsSolidColorEffect.create(adsk.core.Color.create(245, 197, 66, 255))
    return len(seg) // 6


def plane_axes(n):
    """Two unit directions u, v in the plane with normal n (u x v = n)."""
    u = adsk.core.Vector3D.create(1, 0, 0) if abs(n.x) < 0.9 else adsk.core.Vector3D.create(0, 1, 0)
    v = n.crossProduct(u); v.normalize(); u = v.crossProduct(n); u.normalize()
    return u, v


def tilt(n, a, b):
    """Normal of the plane after turning it a rad about its first in-plane direction and b rad about the second."""
    u, v = plane_axes(n); o = adsk.core.Point3D.create(0, 0, 0); n2 = n.copy()
    for ang, ax in ((a, u), (b, v)):
        if abs(ang) > 1e-12:
            m = adsk.core.Matrix3D.create(); m.setToRotation(ang, ax, o); n2.transformBy(m)
    n2.normalize()
    return n2


def make_plane(comp, o, n):
    """Construction plane through point o with normal n, at any angle.  Direct design: straight from the geometry;
    parametric design: through three points of a small helper sketch."""
    cp = comp.constructionPlanes; pi = cp.createInput()
    try:
        pi.setByPlane(adsk.core.Plane.create(o, n)); pl = cp.add(pi)
    except Exception:
        u, v = plane_axes(n); s = max(1.0, 0.5 * max(abs(c) for c in (o.x, o.y, o.z)))
        sk = comp.sketches.add(comp.xYConstructionPlane); sk.name = 'Mesh section plane points'
        pts = [sk.sketchPoints.add(sk.modelToSketchSpace(adsk.core.Point3D.create(o.x + s * (a * u.x + b * v.x), o.y + s * (a * u.y + b * v.y), o.z + s * (a * u.z + b * v.z))))
               for a, b in ((0, 0), (1, 0), (0, 1))]
        pi = cp.createInput(); pi.setByThreePoints(pts[0], pts[1], pts[2]); pl = cp.add(pi)
        sk.isLightBulbOn = False
    pl.name = 'Mesh section plane'
    return pl


def do_section(body, plane, offset_cm=0.0, tol_mm=0.01, system=None, dims=True, point=None, normal=None, name=None):
    """What the command does; also callable from a script for testing.  Returns (sketch, report).
    With point + normal (a tilted cut) the plane is built there (offset along that normal); else it is `plane` + offset."""
    if normal is not None:
        o = adsk.core.Point3D.create(point.x + offset_cm * normal.x, point.y + offset_cm * normal.y, point.z + offset_cm * normal.z)
        plane = make_plane(body.parentComponent, o, normal)
        if name:
            plane.name = name + ' plane'
    elif abs(offset_cm) > 1e-9:
        comp = plane.body.parentComponent if isinstance(plane, adsk.fusion.BRepFace) else plane.component
        pi = comp.constructionPlanes.createInput()
        pi.setByOffset(plane, adsk.core.ValueInput.createByReal(offset_cm))
        plane = comp.constructionPlanes.add(pi)
        plane.name = (name + ' plane') if name else 'Mesh section plane'
    return mts_core.section_to_sketch(body, plane, tol_mm, system, dims=dims, name=name)


def _inputs(cmd):
    i = cmd.commandInputs
    return (i.itemById('mesh'), i.itemById('plane'), i.itemById('offset'), i.itemById('tol'), i.itemById('units'))


def _where(cmd):
    """(mesh body, plane entity, point on plane, normal, middle distance) from the dialog, or None while incomplete."""
    i = cmd.commandInputs; mesh = i.itemById('mesh'); plane = i.itemById('plane'); k = i.itemById('dir').selectedItem.index
    if not mesh.selectionCount:
        return None
    body = mesh.selection(0).entity
    if k == 3:
        if not plane.selectionCount:
            return None
        return (body,) + base_plane(body, 3, plane.selection(0).entity)
    return (body,) + base_plane(body, k if k < 3 else 0)


def _num(v):
    return ('%.2f' % v).rstrip('0').rstrip('.') or '0'


def cuts(body, k, picked=None, off=0.0, a=0.0, b=0.0, count=1, step=0.0):
    """Every cut the settings ask for: list of (plane entity, point on it, normal, offset cm, tilted, sketch name).
    Names say what the cut is: "<mesh> Front @ 7.5 mm" (distance from the origin plane / the picked plane)."""
    view = ('Top', 'Front', 'Side', 'Section')
    if k == 4:
        out = []
        for j in range(3):
            ent, p, n, d0 = base_plane(body, j)
            out.append((ent, p, n, d0, False, '%s %s @ %s mm' % (body.name, view[j], _num(d0 * 10))))
        return out
    ent, p, n, d0 = base_plane(body, k, picked)
    tl = abs(a) > 1e-9 or abs(b) > 1e-9
    n2 = tilt(n, a, b) if tl else n
    lab = view[k] + (' tilt %s / %s deg' % (_num(math.degrees(a)), _num(math.degrees(b))) if tl else '')
    return [(ent, p, n2, off + j * step, tl, '%s %s @ %s mm' % (body.name, lab, _num((off + j * step) * 10))) for j in range(max(1, int(count)))]


def _cuts(cmd):
    i = cmd.commandInputs; w = _where(cmd)
    if not w:
        return None, []
    k = i.itemById('dir').selectedItem.index
    return w[0], cuts(w[0], k, w[1] if k == 3 else None, i.itemById('offset').value, i.itemById('rotA').value,
                      i.itemById('rotB').value, i.itemById('count').value, i.itemById('step').value)


class CmdCreated(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            ensure_engine(False)
            cmd = args.command
            i = cmd.commandInputs
            s = i.addSelectionInput('mesh', 'Mesh body', 'The mesh (STL / OBJ / 3MF) to take the section from')
            s.addSelectionFilter('MeshBodies')
            s.setSelectionLimits(1, 1)
            dd = i.addDropDownCommandInput('dir', 'Cut', adsk.core.DropDownStyles.TextListDropDownStyle)
            for k, n in enumerate(DIRS):
                dd.listItems.add(n, k == 0)
            p = i.addSelectionInput('plane', 'Plane', 'Construction plane, origin plane or flat face: the sketch goes here')
            p.addSelectionFilter('ConstructionPlanes')
            p.addSelectionFilter('PlanarFaces')
            p.setSelectionLimits(0, 1)
            p.isVisible = False
            i.addDistanceValueCommandInput('offset', 'Offset', adsk.core.ValueInput.createByReal(0))
            i.addAngleValueCommandInput('rotA', 'Tilt 1', adsk.core.ValueInput.createByString('0 deg'))
            i.addAngleValueCommandInput('rotB', 'Tilt 2', adsk.core.ValueInput.createByString('0 deg'))
            i.addIntegerSpinnerCommandInput('count', 'Number of cuts', 1, 50, 1, 1)
            st = i.addValueInput('step', 'Spacing', 'mm', adsk.core.ValueInput.createByString('5 mm'))
            st.isVisible = False
            i.addBoolValueInput('dims', 'Auto-dimension', True, '', True)
            i.addValueInput('tol', 'Fit tolerance', 'mm', adsk.core.ValueInput.createByString('0.01 mm'))
            u = i.addDropDownCommandInput('units', 'Round sizes to', adsk.core.DropDownStyles.TextListDropDownStyle)
            for n, sel in (('Auto (mm or inch)', True), ('mm', False), ('inch', False)):
                u.listItems.add(n, sel)
            i.addTextBoxCommandInput('info', '', 'Section points that sit on the mesh walls are fitted with lines, '
                                     'arcs and circles; sizes snap to round values within the tolerance.<br>The red outline is a live preview: '
                                     'drag the arrow to move the cut, the two dials to tilt it. Number of cuts > 1 makes a row of sketches, '
                                     'Spacing apart; "All three" makes Top, Front and Side through the middle in one go.', 6, True)
            h = Changed(); cmd.inputChanged.add(h); handlers.append(h)
            h = Execute(); cmd.execute.add(h); handlers.append(h)
            h = Preview(); cmd.executePreview.add(h); handlers.append(h)
        except Exception:
            ui.messageBox('NM-MeshtoSketch failed to open:\n' + traceback.format_exc())


class Changed(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        try:
            cmd = args.inputs.command if hasattr(args.inputs, 'command') else args.firingEvent.sender
            i = cmd.commandInputs; plane = i.itemById('plane'); off = i.itemById('offset'); k = i.itemById('dir').selectedItem.index
            rA = i.itemById('rotA'); rB = i.itemById('rotB'); cid = args.input.id
            if cid == 'dir':
                plane.isVisible = k == 3
                if k != 3:
                    plane.clearSelection()
                for x in ('offset', 'rotA', 'rotB', 'count'):
                    i.itemById(x).isVisible = k != 4
            if cid in ('dir', 'count'):
                i.itemById('step').isVisible = k != 4 and i.itemById('count').value > 1
            if cid in ('mesh', 'plane', 'dir'):                       # start in the middle of the mesh, flat
                w = _where(cmd)
                if w and k != 4:
                    body, ent, p, n, d0 = w; u, v = plane_axes(n)
                    rA.value = 0.0; rB.value = 0.0
                    off.setManipulator(p, n); rA.setManipulator(p, v, n); rB.setManipulator(p, n, u)
                    off.value = 0.0 if k == 3 else d0
            elif cid in ('rotA', 'rotB'):                             # the arrow follows the tilted plane
                w = _where(cmd)
                if w:
                    off.setManipulator(w[2], tilt(w[3], rA.value, rB.value))
        except Exception:
            log(traceback.format_exc())


class Preview(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            body, cs = _cuts(args.command)
            if body and len(mesh_data(body)[1]) <= 3 * 800000:        # very large meshes: no live outline
                for ent, p, n, o, tl, nm in cs:
                    draw_preview(body, p, n, o)
            args.isValidResult = False
        except Exception:
            log(traceback.format_exc())


class Execute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            if not ensure_engine():
                return
            importlib.reload(mts_core)
            mesh, plane, off, tol, units = _inputs(args.command)
            body, cs = _cuts(args.command)
            if not cs:
                raise ValueError('Pick a mesh body' + (' and a plane.' if mesh.selectionCount else '.'))
            system = {'mm': 'mm', 'inch': 'inch'}.get(units.selectedItem.name)
            dm = args.command.commandInputs.itemById('dims').value; names = []; rep = []
            for ent, p, n, o, tl, nm in cs:
                try:
                    sk, r = do_section(body, ent, o, tol.value * 10.0, system, dm, p if tl else None, n if tl else None, nm)
                    names.append(sk.name); rep += ['== %s ==' % sk.name] + r
                except Exception as ex:
                    rep += ['== cut %d: no sketch (%s) ==' % (len(names) + 1, str(ex).splitlines()[0][:150] if str(ex) else type(ex).__name__)]
            ui.messageBox('%d of %d sketch(es) made: %s\n\n%s' % (len(names), len(cs), ', '.join(names), '\n'.join(rep[:60])), 'NM-MeshtoSketch')
        except ValueError as e:
            ui.messageBox(str(e), 'NM-MeshtoSketch')
        except Exception:
            ui.messageBox('NM-MeshtoSketch failed:\n' + traceback.format_exc())


def do_solid(meshes, smooth=True, round_=True, hide=True):
    """One click: every picked mesh body -> solid bodies. Also callable from a script. Returns (bodies, summary, report)."""
    bodies, rep, tot = [], [], {}
    for m in meshes:
        made, r = mts_core.facets_to_solid(m, fuse=0.05 if smooth else 0.0, cyl=round_, cone=round_)
        bodies += made; rep += ['== %s ==' % m.name] + r
        for k, v in mts_core.facets_to_solid.last.items():
            tot[k] = max(tot.get(k, 0), v, key=abs) if k in ('worst_vol_pct', 'smooth_worst_mm') else tot.get(k, 0) + v
        if hide and made and mts_core.facets_to_solid.last['failed'] == 0:
            try:
                m.isLightBulbOn = False
            except Exception:
                pass
    path = os.path.join(mts_core.WORK, 'last_report.txt')
    open(path, 'w').write('\n'.join(rep))
    s = ['%d of %d shell(s) are solid bodies.' % (tot.get('solid', 0), tot.get('shells', 0)),
         '%d faces: %d true cylinder faces, %d cone faces, %d fillet / ball faces.' % (tot.get('faces', 0), tot.get('cyl', 0), tot.get('cone', 0), tot.get('torus', 0)),
         'Largest volume difference to the mesh: %+.3f %%.' % tot.get('worst_vol_pct', 0)]
    if tot.get('smooth_patches'):
        s.append('Sculpted mesh: %d smooth curved patches, at most %.2f mm from the mesh.' % (tot['smooth_patches'], tot['smooth_worst_mm']))
    if tot.get('fillets') or tot.get('chamfers'):
        s.append('%d true fillet(s) and %d true chamfer(s) made as real Fusion features.' % (tot.get('fillets', 0), tot.get('chamfers', 0)))
    if tot.get('blend'):
        s.append('%d free-form blend area(s) made into smooth fitted faces.' % tot['blend'])
    if tot.get('kept_faceted'):
        s.append('%d curved area(s) still faceted (%d small flat faces): no smooth face fits them closely enough.' % (tot['kept_faceted'], tot.get('facet_faces', 0)))
    if tot.get('fallback'):
        s.append('%d shell(s): round faces did not hold, exact flat faces used.' % tot['fallback'])
    if tot.get('failed'):
        s.append('%d shell(s) FAILED, the mesh is left visible.' % tot['failed'])
    if tot.get('joints'):
        s.append('%d moving joint(s) found (see report).' % tot['joints'])
    s.append('%.0f s. Full report: %s' % (tot.get('seconds', 0), path))
    return bodies, '\n'.join(s), rep


class SolidCreated(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            ensure_engine(False)
            cmd = args.command
            i = cmd.commandInputs
            s = i.addSelectionInput('mesh', 'Mesh body', 'Mesh bodies (STL / OBJ / 3MF) to turn into solid bodies')
            s.addSelectionFilter('MeshBodies')
            s.setSelectionLimits(1, 0)
            i.addBoolValueInput('round', 'True cylinders, arcs and cones', True, '', True)
            i.addBoolValueInput('smooth', 'Merge near-flat facets (0.05 mm)', True, '', True)
            i.addBoolValueInput('hide', 'Hide the mesh afterwards', True, '', True)
            i.addTextBoxCommandInput('info', '', 'Pick the mesh and press OK. Faceted pins, holes and arcs become true '
                                     'cylinders, chamfers become cones, flat areas become single faces. Every solid is '
                                     'checked against the mesh volume.', 4, True)
            h = SolidExecute(); cmd.execute.add(h); handlers.append(h)
        except Exception:
            ui.messageBox('Mesh to Solid failed to open:\n' + traceback.format_exc())


class SolidExecute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            if not ensure_engine():
                return
            importlib.reload(mts_core)
            i = args.command.commandInputs
            sel = i.itemById('mesh')
            meshes = [sel.selection(k).entity for k in range(sel.selectionCount)]
            _, summary, _ = do_solid(meshes, i.itemById('smooth').value, i.itemById('round').value, i.itemById('hide').value)
            ui.messageBox(summary, 'Mesh to Solid')
        except RuntimeError as ex:
            ui.messageBox(str(ex), 'Mesh to Solid')
        except Exception:
            ui.messageBox('Mesh to Solid failed:\n' + traceback.format_exc())


def run(context):
    try:
        d = ui.commandDefinitions.itemById(CMD_ID)
        if d:
            d.deleteMe()
        d = ui.commandDefinitions.addButtonDefinition(
            CMD_ID, 'NM-MeshtoSketch',
            'Cut a mesh body with a plane and draw the section as true lines, arcs and circles with round sizes, '
            'in a new sketch, to model an editable solid from.',
            os.path.join(HERE, 'resources'))
        h = CmdCreated(); d.commandCreated.add(h); handlers.append(h)
        panel = ui.allToolbarPanels.itemById(PANEL_ID)
        if panel and not panel.controls.itemById(CMD_ID):
            panel.controls.addCommand(d).isPromoted = True
        d2 = ui.commandDefinitions.itemById(SOLID_ID)
        if d2:
            d2.deleteMe()
        d2 = ui.commandDefinitions.addButtonDefinition(
            SOLID_ID, 'Mesh to Solid',
            'Turn a mesh body into a real solid body in one step: faceted pins, holes and arcs become true cylinders, '
            'chamfers become cones, near-flat facets are merged. The result is checked against the mesh.',
            os.path.join(HERE, 'resources'))
        h = SolidCreated(); d2.commandCreated.add(h); handlers.append(h)
        for pid in (PANEL_ID, 'ParaMeshModifyPanel', 'MeshModifyPanel'):
            pn = ui.allToolbarPanels.itemById(pid)
            if pn and not pn.controls.itemById(SOLID_ID):
                pn.controls.addCommand(d2).isPromoted = (pid == PANEL_ID)
        log('started')
        try:
            import mts_update
            mts_update.start('NMMeshToSolid', HERE, log)
        except Exception:
            log('update check not started:\n' + traceback.format_exc())
    except Exception:
        log('failed to start:\n' + traceback.format_exc())


def stop(context):
    try:
        import mts_update
        mts_update.stop_('NMMeshToSolid')
    except Exception:
        pass
    try:
        panel = ui.allToolbarPanels.itemById(PANEL_ID)
        c = panel and panel.controls.itemById(CMD_ID)
        if c:
            c.deleteMe()
        d = ui.commandDefinitions.itemById(CMD_ID)
        if d:
            d.deleteMe()
        for pid in (PANEL_ID, 'ParaMeshModifyPanel', 'MeshModifyPanel'):
            pn = ui.allToolbarPanels.itemById(pid)
            c = pn and pn.controls.itemById(SOLID_ID)
            if c:
                c.deleteMe()
        d = ui.commandDefinitions.itemById(SOLID_ID)
        if d:
            d.deleteMe()
    except Exception:
        log(traceback.format_exc())
