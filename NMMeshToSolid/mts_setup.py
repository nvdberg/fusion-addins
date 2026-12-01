"""
The calculation engine of NM Mesh to Solid and its own Python.

Fusion's Python has no numpy / scipy, so the fitting runs outside Fusion in a private Python with the
libraries listed in requirements.txt.  This file finds that Python, and installs it the first time:

    <data folder>/uv/        the uv tool (astral.sh/uv), downloaded from its GitHub releases
    <data folder>/python/    a Python of its own (does not touch any Python already on the computer)
    <data folder>/venv/      the libraries
    <data folder>/numba/     the engine's inner loops as machine code (made once, on this computer)
    <data folder>/ready.txt  which requirements.txt the venv was made for

data folder:  Mac      ~/Library/Application Support/NMMeshToSolid
              Windows  %LOCALAPPDATA%\\NMMeshToSolid
To remove everything again: delete that folder.  Nothing is installed anywhere else, nothing about you or
your designs is sent; only downloads (uv from github.com, Python and the libraries from their public sites).

No adsk import here, so it can be tested outside Fusion:  python3 mts_setup.py
"""
import hashlib, io, os, shutil, subprocess, sys, tarfile, time, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
WIN = sys.platform.startswith('win')
PYTHON_VERSION = '3.14'
NO_WINDOW = 0x08000000 if WIN else 0                      # no black console window flashing up on Windows
MODULES = 'numpy, scipy, trimesh, rtree, manifold3d, fast_simplification, networkx, shapely, skimage'
UV_URL = 'https://github.com/astral-sh/uv/releases/latest/download/'


def data_dir():
    d = os.environ.get('NM_MTS_DATA')
    if d:
        return d
    if WIN:
        return os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~\\AppData\\Local'), 'NMMeshToSolid')
    return os.path.expanduser('~/Library/Application Support/NMMeshToSolid')


def engine_dir():
    """The engine scripts: engine/ inside the add-in (installed copy), else the working folder next to Add-ins/."""
    d = os.path.join(HERE, 'engine')
    if os.path.isfile(os.path.join(d, 'mts_engine.py')):
        return d
    return os.path.normpath(os.path.join(HERE, '..', '..', '..', 'MeshToSolid'))


def requirements():
    for p in (os.path.join(HERE, 'requirements.txt'), os.path.join(engine_dir(), 'requirements.txt')):
        if os.path.isfile(p):
            return p
    return os.path.join(HERE, 'requirements.txt')


def fast():
    """The libraries that only make it faster (numba). Not every computer has them; the engine runs without too."""
    p = os.path.join(os.path.dirname(requirements()), 'requirements-fast.txt')
    return p if os.path.isfile(p) else ''


def _stamp():
    h = hashlib.sha256()
    for p in (requirements(), fast()):
        if p:
            with open(p, 'rb') as f:
                h.update(f.read().replace(b'\r\n', b'\n'))
    return h.hexdigest()[:16]


def _venv_python(d=None):
    v = os.path.join(d or data_dir(), 'venv')
    return os.path.join(v, 'Scripts', 'python.exe') if WIN else os.path.join(v, 'bin', 'python')


def _dev_python():
    """A hand-made venv on the developer's machine; never present on a normal install."""
    if os.environ.get('NM_MTS_DATA'):
        return ''
    p = os.path.expanduser('~/.venvs/meshfit/bin/python')
    return p if os.path.isfile(p) else ''


def ready():
    """True when the engine can run: the libraries are installed for this requirements.txt."""
    if _dev_python():
        return True
    try:
        with open(os.path.join(data_dir(), 'ready.txt'), encoding='utf-8') as f:
            return f.read().strip() == _stamp() and os.path.isfile(_venv_python())
    except Exception:
        return False


def python():
    """The Python that runs the engine."""
    return _dev_python() or _venv_python()


def clean_env():
    """Fusion's own Python settings must not leak into the engine's Python (it would load Fusion's modules)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(('PYTHON', 'DYLD_', 'VIRTUAL_ENV', 'UV_', 'NUMBA_'))}
    if not _dev_python():                                  # the add-in's own folder may be read-only, the data folder is not
        env['NUMBA_CACHE_DIR'] = os.path.join(data_dir(), 'numba')
    return env


def _uv_name():
    if WIN:
        arm = 'ARM64' in (os.environ.get('PROCESSOR_ARCHITEW6432') or os.environ.get('PROCESSOR_ARCHITECTURE') or '')
        return ('uv-aarch64-pc-windows-msvc.zip' if arm else 'uv-x86_64-pc-windows-msvc.zip')
    arm = False
    try:                                                   # true also when Fusion itself runs under Rosetta
        arm = subprocess.run(['/usr/sbin/sysctl', '-n', 'hw.optional.arm64'], capture_output=True, text=True,
                             timeout=10).stdout.strip() == '1'
    except Exception:
        arm = os.uname().machine == 'arm64'
    return 'uv-aarch64-apple-darwin.tar.gz' if arm else 'uv-x86_64-apple-darwin.tar.gz'


def _fetch(url):
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'fusion-addin-setup'})
        with urllib.request.urlopen(req, timeout=120) as f:
            return f.read()
    except Exception as e:
        if WIN or not os.path.isfile('/usr/bin/curl'):
            raise
        r = subprocess.run(['/usr/bin/curl', '-fsSL', '--max-time', '300', url], capture_output=True, timeout=320)
        if r.returncode != 0 or not r.stdout:
            raise RuntimeError('download failed: %s (%s)' % (url, e))
        return r.stdout


def _get_uv(d, say):
    exe = os.path.join(d, 'uv', 'uv.exe' if WIN else 'uv')
    if os.path.isfile(exe):
        return exe
    name = _uv_name()
    say('Downloading the installer tool (uv) ...')
    data = _fetch(UV_URL + name)
    os.makedirs(os.path.join(d, 'uv'), exist_ok=True)
    want = os.path.basename(exe)
    if name.endswith('.zip'):
        zf = zipfile.ZipFile(io.BytesIO(data))
        m = [n for n in zf.namelist() if n.replace('\\', '/').split('/')[-1] == want]
        blob = zf.read(m[0]) if m else None
    else:
        tf = tarfile.open(fileobj=io.BytesIO(data), mode='r:gz')
        m = [n for n in tf.getmembers() if n.isfile() and n.name.split('/')[-1] == want]
        blob = tf.extractfile(m[0]).read() if m else None
    if not blob:
        raise RuntimeError('no %s in %s' % (want, name))
    with open(exe + '.part', 'wb') as f:
        f.write(blob)
    os.chmod(exe + '.part', 0o755)
    os.replace(exe + '.part', exe)
    return exe


def _call(cmd, env, say, label, tick, timeout=1800):
    """Run one step; call tick() while it runs so Fusion's window stays alive. Raises with the step's last lines."""
    say(label)
    log = os.path.join(data_dir(), 'setup_log.txt')
    with open(log, 'ab') as out:
        out.write(('\n== %s\n%s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), ' '.join(cmd))).encode('utf-8'))
        out.flush()
        p = subprocess.Popen(cmd, env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=NO_WINDOW)
        t0 = time.time()
        while p.poll() is None:
            if tick() is False:
                p.kill()
                raise RuntimeError('stopped')
            if time.time() - t0 > timeout:
                p.kill()
                raise RuntimeError('%s took longer than %d minutes' % (label, timeout // 60))
            time.sleep(0.1)
    if p.returncode != 0:
        with open(log, encoding='utf-8', errors='replace') as f:
            raise RuntimeError('%s failed:\n%s' % (label, f.read()[-1500:]))


def install(say=lambda m: None, tick=lambda: None):
    """Install the engine's Python and libraries into the data folder (a few minutes, about 400 MB).
    say(text) reports the step, tick() is called about ten times a second (return False to stop).
    Safe to run again: a half-made install is replaced. Raises RuntimeError with a readable reason."""
    d = data_dir()
    os.makedirs(d, exist_ok=True)
    try:
        os.remove(os.path.join(d, 'ready.txt'))
    except OSError:
        pass
    uv = _get_uv(d, say)
    env = clean_env()
    env.update(UV_PYTHON_INSTALL_DIR=os.path.join(d, 'python'), UV_CACHE_DIR=os.path.join(d, 'cache'),
               UV_LINK_MODE='copy', UV_NO_CONFIG='1', UV_PYTHON_PREFERENCE='only-managed', UV_NO_PROGRESS='1')
    venv = os.path.join(d, 'venv')
    shutil.rmtree(venv, ignore_errors=True)
    _call([uv, 'venv', '--python', PYTHON_VERSION, venv], env, say, 'Downloading its own Python %s ...' % PYTHON_VERSION, tick)
    py = _venv_python(d)
    _call([uv, 'pip', 'install', '--python', py, '--only-binary', ':all:', '-r', requirements()], env, say,
          'Downloading the libraries (numpy, scipy, trimesh ...); this is the long step ...', tick)
    _call([py, '-E', '-s', '-c', 'import ' + MODULES], clean_env(), say, 'Checking the libraries ...', tick, timeout=300)
    try:                                                   # only for speed: without it everything still works, slower
        shutil.rmtree(os.path.join(d, 'numba'), ignore_errors=True)
        _call([uv, 'pip', 'install', '--python', py, '--only-binary', ':all:', '-r', fast()], env, say,
              'Downloading the libraries that make it fast (numba) ...', tick)
        _call([py, '-E', '-s', os.path.join(engine_dir(), 'mts_warm.py')], clean_env(), say,
              'Getting the engine up to speed (once, about a minute) ...', tick, timeout=600)
    except Exception:
        pass
    shutil.rmtree(os.path.join(d, 'cache'), ignore_errors=True)
    with open(os.path.join(d, 'ready.txt'), 'w', encoding='utf-8') as f:
        f.write(_stamp())
    say('Ready.')
    return py


if __name__ == '__main__':
    print('data folder:', data_dir())
    print('engine     :', engine_dir())
    if ready() and '--force' not in sys.argv:
        print('ready      :', python())
    else:
        print('installed  :', install(say=print))
