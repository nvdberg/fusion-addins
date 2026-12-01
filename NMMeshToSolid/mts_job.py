"""
Mesh to Solid in the background: OK closes the dialog, the engine works outside Fusion, and the finished solid is added in
one go (one Undo step) when the user is not in the middle of something.

A thread only fires a custom event; everything that touches Fusion happens in tick(), on Fusion's own thread.
"""
import json, os, threading, time, traceback
import adsk.core, adsk.fusion
import mts_core

HERE = os.path.dirname(os.path.abspath(__file__))
app = adsk.core.Application.get()
ui = app.userInterface
EVENT = 'nmMeshToSolidTick'
BUILD = 'nmMeshToSolidBuild'
PANEL = 'nmMeshToSolidPanel'
JOBS = []                                     # the first one is being worked on, the others wait for it
S = {'h': [], 'stop': None, 'fired': False, 'busy': False, 'log': None, 'shown': {}}


def log(m):
    if S['log']:
        S['log'](m)


class Told:
    """Progress of a job: to the small window; while the solid is being built also Fusion's own progress window."""
    def __init__(self, job):
        self.job = job; self.pd = None

    def say(self, msg, pct):
        self.job.msg, self.job.pct = msg, pct
        show(self.job)
        if self.pd:
            self.pd.say(msg, pct)
        self.tick()

    def tick(self):
        if self.pd:
            self.pd.tick()
        if self.job.cancel:
            raise mts_core.Cancelled('Cancelled. Nothing was changed.')


class Job:
    def __init__(self, meshes, smooth, round_, hide):
        self.name = meshes[0].name if len(meshes) == 1 else '%d meshes' % len(meshes)
        self.doc = app.activeDocument
        self.docname = self.doc.name
        self.state, self.msg, self.pct, self.cancel, self.eng, self.free, self.t0 = 'new', 'Reading the mesh ...', 2, False, None, 0, time.time()
        self.told = Told(self)
        self.gen = mts_core.solid_steps(meshes, smooth, round_, hide, self.told)
        self.result = None                    # (bodies, summary, report) or the error text

    def advance(self, res=None, err=None):
        """Run on to the next wait: state 'run' (engine working), 'ready' (solid to be built) or 'done'."""
        try:
            self.eng = self.gen.throw(err) if err is not None else self.gen.send(res)
            self.state = 'run' if self.eng else 'ready'
            self.free = 0
        except StopIteration as e:
            self.state, self.result = 'done', e.value
        except RuntimeError as ex:            # also Cancelled: a message for the user, nothing was changed
            self.state, self.result = 'done', str(ex)
        except Exception:
            self.state, self.result = 'done', 'Mesh to Solid failed:\n' + traceback.format_exc()[-1500:]

    def kill(self):
        if self.eng:
            self.eng.kill()


def blocked(job):
    """Why the solid cannot be added right now ('' = go ahead)."""
    if not job.doc.isActive:
        return 'Ready. Go back to "%s" to get the solid.' % job.docname
    des = adsk.fusion.Design.cast(app.activeProduct)
    if not des:
        return 'Ready. Go to the Design workspace to get the solid.'
    if not adsk.fusion.Component.cast(des.activeEditObject):
        return 'Ready. Finish what you are editing (sketch, form, base feature) to get the solid.'
    if ui.activeCommand not in ('', 'SelectCommand'):
        return 'Ready. Finish the command you are in to get the solid.'
    return ''


def tick():
    S['fired'] = False
    if S['busy'] or not JOBS:
        return
    S['busy'] = True
    job = JOBS[0]
    try:
        if not job.doc.isValid:
            job.kill(); job.gen.close(); job.state, job.result = 'done', 'The document was closed, so no solid was made.'
        elif job.state == 'new':
            job.advance()
        elif job.state == 'run':
            if job.cancel:
                job.kill(); job.advance(err=mts_core.Cancelled('Cancelled. Nothing was changed.'))
            else:
                try:
                    res, err = job.eng.poll(), None
                except Exception as ex:
                    res, err = None, ex
                if res is not None or err is not None:
                    job.kill(); job.advance(res, err)
        elif job.state == 'ready':
            if job.cancel:
                job.advance(err=mts_core.Cancelled('Cancelled. Nothing was changed.'))
            else:
                why = blocked(job)
                job.free = 0 if why else job.free + 1
                if why:
                    job.msg = why
                elif job.free > 1:            # free twice in a row: not between two clicks
                    job.msg = 'Building the solid in Fusion ...'
                    job.state = 'build'; job.t_build = time.time()
                    ui.commandDefinitions.itemById(BUILD).execute()
        elif job.state == 'build' and time.time() - job.t_build > 20 and not job.told.pd:
            job.state = 'ready'               # the build command never started: try again
        if job.state == 'done':
            finish(job)
        show(job)
    except Exception:
        log('tick: ' + traceback.format_exc())
    finally:
        S['busy'] = False


def finish(job):
    if job in JOBS:
        JOBS.remove(job)
    job.gen.close()
    if not JOBS:
        halt()
        if S.get('awake'):
            S['awake'].__exit__(); S['awake'] = None
    log('%s: %s' % (job.name, job.result if isinstance(job.result, str) else job.result[1]))


# ---------------------------------------------------------------- the small window
def panel(make=False):
    p = ui.palettes.itemById(PANEL)
    if not p and make:
        p = ui.palettes.add(PANEL, 'Mesh to Solid', os.path.join(HERE, 'job.html').replace('\\', '/'), True, True, True, 360, 250, True)
        p.dockingState = adsk.core.PaletteDockingStates.PaletteDockStateFloating
        h = FromPage(); p.incomingFromHTML.add(h); S['h'].append(h)
    return p


def show(job):
    d = {'name': job.name, 'state': job.state, 'msg': job.msg, 'pct': job.pct, 'secs': round(time.time() - job.t0), 'more': len(JOBS) - 1}
    if job.state == 'done':
        ok = not isinstance(job.result, str)
        d.update(ok=ok, text=job.result[1] if ok else job.result, more=len(JOBS))
        d['good'] = ok and 'FAILED' not in d['text']
    S['shown'] = d
    try:
        p = panel()
        if p:
            p.sendInfoToHTML('job', json.dumps(d))
    except Exception:
        pass


class FromPage(adsk.core.HTMLEventHandler):
    def notify(self, args):
        try:
            a = adsk.core.HTMLEventArgs.cast(args)
            if a.action == 'cancel' and JOBS:
                JOBS[0].cancel = True; JOBS[0].msg = 'Stopping ...'
            elif a.action == 'close' and panel():
                panel().isVisible = False
            if S['shown'] and panel():
                panel().sendInfoToHTML('job', json.dumps(S['shown']))
        except Exception:
            log(traceback.format_exc())


# ---------------------------------------------------------------- the build: a command without a dialog, so it is one Undo step
class BuildCreated(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            c = args.command
            c.isRepeatable = False
            for ev, cls in ((c.execute, BuildExecute), (c.destroy, BuildGone)):
                h = cls(); ev.add(h); S['h'].append(h)
        except Exception:
            log(traceback.format_exc())


class BuildExecute(adsk.core.CommandEventHandler):
    def notify(self, args):
        job = JOBS[0] if JOBS else None
        if not job or job.state != 'build':
            return
        S['busy'] = True
        try:
            job.told.pd = mts_core.Progress('Mesh to Solid: ' + job.name)
            job.advance()
        finally:
            if job.told.pd:
                job.told.pd.hide(); job.told.pd = None
            S['busy'] = False


class BuildGone(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            job = JOBS[0] if JOBS else None
            if job and job.state == 'build':  # pushed aside before it could start: wait for the next quiet moment
                job.state = 'ready'
        except Exception:
            pass


# ---------------------------------------------------------------- heartbeat
class Tick(adsk.core.CustomEventHandler):
    def notify(self, args):
        try:
            tick()
        except Exception:
            log(traceback.format_exc())


def _beat(stop):
    while not stop.wait(0.25):
        if not S['fired'] or time.time() - S['fired'] > 5:      # (never more than one waiting in Fusion's queue)
            S['fired'] = time.time()
            try:
                if not app.fireCustomEvent(EVENT, ''):
                    S['fired'] = False
            except Exception:
                return


def halt():
    if S['stop']:
        S['stop'].set(); S['stop'] = None


def busy():
    return bool(JOBS)


def launch(meshes, smooth=True, round_=True, hide=True):
    """Start a conversion (or put it in the queue) and return at once."""
    job = Job(meshes, smooth, round_, hide)
    JOBS.append(job)
    if len(JOBS) == 1:
        mts_core._tidy_work()
        S['awake'] = mts_core.Awake().__enter__()
    p = panel(True)
    p.isVisible = True
    show(JOBS[0])
    if not S['stop']:
        S['stop'] = threading.Event(); S['fired'] = False
        threading.Thread(target=_beat, args=(S['stop'],), daemon=True).start()
    return job


def start(logger=None):
    S['log'] = logger
    try:
        app.unregisterCustomEvent(EVENT)
    except Exception:
        pass
    ev = app.registerCustomEvent(EVENT)
    h = Tick(); ev.add(h); S['h'].append(h)
    d = ui.commandDefinitions.itemById(BUILD)
    if d:
        d.deleteMe()
    d = ui.commandDefinitions.addButtonDefinition(BUILD, 'Mesh to Solid', 'Adds the finished solid')
    h = BuildCreated(); d.commandCreated.add(h); S['h'].append(h)


def stop():
    halt()
    for j in JOBS:
        j.kill(); j.gen.close()
    del JOBS[:]
    if S.get('awake'):
        S['awake'].__exit__(); S['awake'] = None
    p = ui.palettes.itemById(PANEL)
    if p:
        p.deleteMe()
    d = ui.commandDefinitions.itemById(BUILD)
    if d:
        d.deleteMe()
    try:
        app.unregisterCustomEvent(EVENT)
    except Exception:
        pass
    S['h'] = []
