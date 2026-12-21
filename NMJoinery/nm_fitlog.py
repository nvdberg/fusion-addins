"""
NM fit log (21 Dec 2026): how the joints of each cut fitted, so the glue gap can be tuned from real cuts (the
owner's rule: every real cut feeds the model as numbers).

- Measured thickness: plywood is rarely its nominal thickness. NM's slots across a board are cut for the model's
  thickness + 2 x the glue gap, so a sheet that is thicker than the model eats into the gap on each side:
  gap_eff = gap - (measured - model) / 2. eff_gaps() / advice() say what that does to the joints.
- The log: one JSON line per posted G-code file in nm_fitlog.jsonl next to this file (date, job, sheet model +
  measured thickness, bit as number + description, glue gap(s), groove finishing pass, verdict). NM Sheet Setup
  appends after each run; its dialog shows the last 3 entries with a verdict dropdown (blank / too tight / good / too
  loose) that writes back here. Or tell Claude, or edit the file by hand.
Robust on purpose: a broken line is skipped (and kept as it is when the file is rewritten), nothing here raises into
the caller (append / set_verdict return False, read returns what it could read).
Pure Python (no Fusion import): offline tests use it directly. PATH can be pointed elsewhere (tests: a copy).
"""
import json, os, re, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, 'nm_fitlog.jsonl')     # the log; a test sets its own copy here (never the real one)
VERDICTS = ('', 'too tight', 'good', 'too loose')
GAP_LO, GAP_HI = 0.2, 0.45                       # mm per side: outside this the effective glue gap is shown yellow
GAP_AIM = 0.3                                    # NM's default glue gap per side (nm_drawer / nm_smallbox 'jg')
FAR_MM = 2.0                                     # a measured value this far off the model: "is it the right sheet?"


def parse_mm(text):
    """'12.3', '12.3 mm', '1.23 cm', '0.485 in', '0.485"' -> mm (float); blank -> None. Raises ValueError for anything
    else (the dialog then says why and keeps OK off until it is fixed or cleared)."""
    t = (text or '').strip().lower().replace(',', '.')
    if not t:
        return None
    m = re.match(r'^([-+]?\d*\.?\d+)\s*(mm|cm|in|inch|inches|"|)$', t)
    if not m:
        raise ValueError('"%s" is not a thickness: type it like 12.3 mm or 0.485 in' % text.strip())
    v = float(m.group(1)) * {'mm': 1.0, '': 1.0, 'cm': 10.0, 'in': 25.4, 'inch': 25.4, 'inches': 25.4, '"': 25.4}[m.group(2)]
    if not 0.5 <= v <= 200:
        raise ValueError('%s mm is not a sheet thickness' % _g(v))
    return v


def _g(v, nd=2):
    return ('%.*f' % (nd, v)).rstrip('0').rstrip('.') if v is not None else ''


def eff_gaps(gaps_mm, model_mm, measured_mm):
    """[(name, gap, effective gap per side)] for slots across the thickness: gap - (measured - model) / 2."""
    d = (measured_mm - model_mm) / 2.0 if measured_mm is not None and model_mm is not None else 0.0
    return [(n, g, g - d) for n, g in gaps_mm]


def advice(gaps_mm, model_mm, measured_mm, lo=GAP_LO, hi=GAP_HI):
    """(text, warn): the effective glue gap per side on this sheet, plainly, and what to do when it is outside lo..hi
    (warn True: show it yellow). gaps_mm: [(parameter name, mm per side)] from the design (nmj_gap, <name>_jg)."""
    if measured_mm is None:
        return ('Measured thickness blank: the model\'s %s mm is used.' % _g(model_mm), False) if model_mm else ('', False)
    diff = measured_mm - model_mm
    far = abs(diff) > FAR_MM
    head = 'Sheet %s mm, model %s mm (%s%s mm).' % (_g(measured_mm), _g(model_mm), '+' if diff >= 0 else '',
                                                     _g(diff))
    if far:
        head += ' That is far off: is it the right sheet?'
    if not gaps_mm:
        return (head + ' No glue gap parameter (nmj_gap, <name>_jg) in this design: no effective gap to show.', far)
    eg = eff_gaps(gaps_mm, model_mm, measured_mm)
    effs = [e for _, _, e in eg]
    lo_e, hi_e = min(effs), max(effs)
    rng = '%s mm' % _g(lo_e) if abs(hi_e - lo_e) < 0.005 else '%s to %s mm' % (_g(lo_e), _g(hi_e))
    names = ', '.join(n for n, _, _ in eg[:4]) + (' ...' if len(eg) > 4 else '')
    txt = '%s Glue gap per side in slots across the thickness: %s (%s).' % (head, rng, names)
    step = abs(diff) / 2.0
    one = len(eg) == 1
    if lo_e < lo - 1e-9:
        txt += (' Thicker sheet: joints will be tight. Raise the glue gap by %s mm%s (Change Parameters), or plane / '
                'sand the boards.' % (_g(step), ' (to %s mm)' % _g(eg[0][1] + step) if one else ' each'))
        return txt, True
    if hi_e > hi + 1e-9:
        txt += (' Thinner sheet: joints will be loose. Lower the glue gap by %s mm%s (Change Parameters), or plan on '
                'more glue / a shim.' % (_g(step), ' (to %s mm)' % _g(max(0.0, eg[0][1] - step)) if one else ' each'))
        return txt, True
    return txt + ' Within %s to %s mm: fine.' % (_g(lo), _g(hi)), far


def depth_note(model_mm, measured_mm):
    """Z0 is the spoilboard, so grooves and names are cut down from the model's top: on a thicker sheet they come out
    deeper by the difference, on a thinner one shallower. A plain line, '' when there is nothing to say."""
    if measured_mm is None or model_mm is None or abs(measured_mm - model_mm) < 0.05:
        return ''
    d = measured_mm - model_mm
    return ('Z0 is the spoilboard: grooves, dados and names are cut from the model\'s top (%s mm), so on this sheet '
            'they come out %s mm %s.' % (_g(model_mm), _g(abs(d)), 'deeper' if d > 0 else 'shallower'))


# ------------------------------------------------------------------------------------------------- the log file
def entry(job, setup, gcode, model_mm, measured_mm, bit_text, gaps_mm, groove_finish=None, when=None):
    """One log line (a dict). bit_text: 'T2: <full description>'; gaps_mm: [(name, mm)]; groove_finish: True / False /
    None (not known)."""
    when = when or time.strftime('%Y-%m-%d %H:%M')
    eg = eff_gaps(gaps_mm, model_mm, measured_mm)
    return {'id': '%s %s' % (time.strftime('%Y%m%d-%H%M%S'), os.path.basename(gcode or '')),
            'date': when, 'job': job, 'setup': setup, 'gcode': gcode, 'sheet_model_mm': model_mm,
            'measured_mm': measured_mm, 'bit': bit_text,
            'glue_gaps_mm': {n: round(g, 4) for n, g in gaps_mm},
            'glue_gap_eff_mm': [round(min(e for _, _, e in eg), 4), round(max(e for _, _, e in eg), 4)] if eg else None,
            'groove_finish': groove_finish, 'verdict': ''}


def append(e, path=None):
    """Adds the entry as one line at the end of the log. True when written."""
    p = path or PATH
    try:
        line = json.dumps(e, ensure_ascii=False, default=str)
        with open(p, 'a', encoding='utf-8') as f:
            if f.tell() > 0:
                try:
                    with open(p, 'rb') as r:
                        r.seek(-1, os.SEEK_END)
                        if r.read(1) != b'\n':
                            f.write('\n')
                except Exception:
                    pass
            f.write(line + '\n')
        return True
    except Exception:
        return False


def read(path=None):
    """[(line index, entry)] of every readable line, oldest first. A broken line, a line that is not a JSON object, or
    a missing file is skipped (never raises)."""
    p = path or PATH
    out = []
    try:
        with open(p, encoding='utf-8', errors='replace') as f:
            raw = f.read().split('\n')
    except Exception:
        return out
    for i, ln in enumerate(raw):
        if not ln.strip():
            continue
        try:
            e = json.loads(ln)
        except Exception:
            continue
        if isinstance(e, dict):
            out.append((i, e))
    return out


def last(n=3, path=None):
    """The newest n entries, newest first: [(line index, entry)]."""
    return read(path)[::-1][:n]


def set_verdict(key, verdict, path=None):
    """Writes the verdict ('' / 'too tight' / 'good' / 'too loose') into the entry whose 'id' is key (or whose line
    index is key, an int). Every other line, broken ones too, is kept as it was; the file is replaced in one go (a
    temp file next to it, then os.replace). True when written."""
    if verdict not in VERDICTS:
        return False
    p = path or PATH
    try:
        with open(p, encoding='utf-8', errors='replace') as f:
            raw = f.read().split('\n')
    except Exception:
        return False
    hit = False
    for i, ln in enumerate(raw):
        if not ln.strip():
            continue
        try:
            e = json.loads(ln)
        except Exception:
            continue
        if not isinstance(e, dict) or not ((isinstance(key, int) and i == key) or e.get('id') == key):
            continue
        e['verdict'] = verdict
        e['verdict_date'] = time.strftime('%Y-%m-%d %H:%M')
        raw[i] = json.dumps(e, ensure_ascii=False, default=str)
        hit = True
        break
    if not hit:
        return False
    try:
        fd, tmp = tempfile.mkstemp(prefix='.nm_fitlog_', dir=os.path.dirname(os.path.abspath(p)))
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write('\n'.join(raw))
        os.replace(tmp, p)
        return True
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False


def label(e):
    """A short line for the dialog: '21 Dec 14:30 · horseDryerStand 12 mm (measured 12.3) · T2'."""
    try:
        d = time.strftime('%d %b %H:%M', time.strptime(e.get('date', ''), '%Y-%m-%d %H:%M'))
    except Exception:
        d = str(e.get('date') or '?')
    bit = str(e.get('bit') or '')
    m = re.match(r'^(T\d+)', bit)
    meas = e.get('measured_mm')
    return '%s \u00b7 %s %s mm%s \u00b7 %s' % (d, e.get('job') or '?', _g(e.get('sheet_model_mm')) or '?',
                                             ' (measured %s)' % _g(meas) if meas else '', m.group(1) if m else '?')
