"""
Posted G-code check: are the engraved names inside their boards, and are the tabs really in the through cut?

On 3 Dec 2026 a cut came out with names off their boards: the engraving file and the contour file had been posted
from two different layouts. This reads the posted G-code back (one file, or several cut on the same stock) and checks
it, without Fusion:
- the through cut: the cutting tool's moves at its deepest level, one closed loop per contour (a board's outline or a
  hole). Fusion lifts the last pass over the tabs, so the loop is followed by XY continuity, not by its Z. A loop that
  lies inside no other loop is a board (outer); one inside another is a hole.
- the names: every engraving stroke (the engraving tool's feed moves between a plunge and the next retract or rapid,
  sampled every SAMPLE_MM) must lie inside exactly one loop, and its cut edge at least (cut bit radius + MARGIN_MM)
  from it: the loop is the cutter's centre, so this keeps the engraving clear of the board edge. The V-bit's own half
  width at the point's depth is added when its taper is known (from the tool lines Fusion writes in the header).
  For the summary the strokes are grouped into names (the next stroke starts within NAME_GAP_MM).
- the tabs: on each board's last lap, every lift from the deepest level straight up (same XY) by at least LIFT_MM is
  a tab. Counted per board loop and compared with the tabs planned (NM Sheet Setup) or the tab rule (by hand).
- the offcut line (NM Sheet Setup, Offcut ticked): the cutting tool's straight cut across the sheet at the planned X
  (or Y), as deep as the through cut, over the whole stock width plus the bit, every plunge in the air past the stock
  edge, and the last cutting in the file. A straight run like that is never taken for a board's loop.
- held (15 Dec 2026: a Bottom with fingers all round got no tab and came loose): a board with no tab, one tab, or all
  its tabs on one edge (it can pivot) is a failure, whatever was planned.
- cut-outs (21 Dec 2026, horseDryerStand: five 142 x 93 mm drawer-opening slugs had no tab; 16 of 21 holes were cut
  after their board's outline): a hole's loop is the cutter path inside it, so its slug is the loop's box + the bit.
  A slug at least SLUG_MM both ways needs a tab lift on its last lap and must be held (check_slugs); every hole must
  be cut before the outline of the board round it, while the board is still held by the sheet (check_order).
- the tools (15 Dec 2026: the through cut was changed by hand to T22, a 1/8" up-cut, so the file went T2 -> T22 ->
  T2): every through cut, offcut, split and groove operation (by the operation names Fusion writes as comments) must
  cut with the chosen bit, and the offcut line with the through cut's tool. Tools named by number + description
  from the file's header.
Pure Python (no Fusion import): NM Sheet Setup calls it after posting, checks/check_posted.py on files posted by hand,
and it runs offline in tests. All lengths in mm (inch files are converted).
"""
import math, re

MARGIN_MM = 0.5         # engraving edge to the board edge, at least
NAME_GAP_MM = 25.4      # summary only: a stroke starting within this of the last one belongs to the same name
SAMPLE_MM = 2.0         # engraving lines are checked at least every this much along them
JOIN_MM = 0.01          # two moves are continuous when the second starts within this of the first one's end
DEEP_MM = 0.02          # a move touches the deepest level when it comes within this of it
LIFT_MM = 1.0           # a straight-up move from the deepest level by at least this is a tab lift
ARC_STEP_MM = 0.5       # arcs are followed in chords of at most this
CELL_MM = 10.0          # grid for the loop look-ups (speed only)
THROUGH_MM = 0.5        # a through cut reaches this close to Z0 (the spoilboard) or below it
LINE_MM = 0.05          # offcut line: its moves lie within this of the planned X (or Y); a run is straight within it
HOLD_FRAC = 0.25        # held: tabs on one line need the board on both sides of it, each this x its short side
TAB_LINE_MM = 1.0       # tab lifts this close to one line are on one line
SLUG_MM = 50.0          # a cut-out's slug at least this both ways needs tabs (nm_tabs.SLUG_MM; kept here too so this
                        # file stands alone; NM Sheet Setup passes its dialog value)
CUT_OPS = ('THROUGH CUT', 'OFFCUT', 'GROOVE', 'DADO', 'SLOT', 'SCOOP')   # operations cut with the chosen bit (NM Sheet
# Setup; 'SCOOP' = "Scooped pull", the 3D pass for a scooped lid pull, 16 Dec 2026: the same bit, and never a name)

_WORD = re.compile(r'([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))')
_TOOL = re.compile(r'\bT(\d+)\s+D=([-+]?\d*\.?\d+)(?:.*?\bTAPER=([-+]?\d*\.?\d+)\s*DEG)?')
_M6 = re.compile(r'(?<![A-Z0-9.])M0*6(?![0-9.])')
_NM_TOOL = re.compile(r'^\(\s*T(\d+)\s*=\s*(.+)\)\s*$')        # NM Sheet Setup's header line "(T2 = Amana ...)"
# NM's machine-readable tool line (21 Dec 2026): "(T2 UPCUT=0.125IN D=0.25IN)", UPCUT=NONE for a bit with no up-cut tip
_NM_UPCUT = re.compile(r'^\(\s*T(\d+)\s+UPCUT=(NONE|[-+]?\d*\.?\d+)IN\s+D=([-+]?\d*\.?\d+)IN\s*\)$', re.I)


# ------------------------------------------------------------------------------------------------- reading
def _code(line):
    return re.sub(r'\([^)]*\)', ' ', line.upper()).split(';')[0].strip()


def parse(text):
    """G-code text -> {'moves': [(tool, feed, x0, y0, z0, x1, y1, z1)] in mm (feed False = G0 rapid; arcs in G17 are
    followed in short chords, a G2 / G3 with only I / J a full circle; ramp arcs in G18 / G19 as straight lines),
    'tools': {number: {'dia': mm, 'taper': deg or None}} from the header lines, 'units': 'in' / 'mm',
    'm6': the file changes tools with M6, 'ops': [{'name', 'tools': set of tools that feed under it}] in file order
    (an operation = a comment line after a blank line, as Fusion posts them), 'desc': {number: description},
    'rates': the feed rate (mm/min, None for a rapid or a feed move with no F yet) of each move, 'spindle': {tool:
    [S values in file order]}} (rates / spindle: 22 Dec 2026, NM Job Sheet's run time and feeds).
    21 Dec 2026 (G-code check: datum, floor, envelope, units): 'lines' = the file line (1-based) of each move, 'opix' =
    the index in 'ops' of the operation it is cut in (-1 before the first), 'fileix' = 0 (read(): which file),
    'scan' = [(path or None, scan(text))], 'nmtool' = {number: {'upcut_in': inch or None, 'd_in': inch}} from NM's
    "(T2 UPCUT=0.125IN D=0.25IN)" header lines.
    Tool change: on M6 when the file has any (a bare T is then the next tool being preloaded); without any M6 (the
    Avid post with "Use M6" off writes "T51" alone) a bare T is the change."""
    lines = text.splitlines()
    m6 = any(_M6.search(_code(l)) for l in lines)
    k = None
    tools_raw = {}
    st = {'x': 0.0, 'y': 0.0, 'z': None, 'g': 0, 'plane': 17, 'abs': True, 'ijabs': False, 'f': None}
    spindle = {}
    tool, nxt = None, None
    raw = []                                     # moves in file units
    ops, desc, nm_desc, last_t, prev, coded = [], {}, {}, None, '', False
    nmtool = {}
    for ln, line in enumerate(lines, 1):
        st_ = line.strip()
        pure = st_.startswith('(') and st_.endswith(')') and not _code(line)
        if pure and not prev.strip() and coded:  # after a blank line, past the header: an operation's name
            ops.append({'name': st_[1:-1].strip(), 'tools': set()})
        mu = _NM_UPCUT.match(st_) if pure else None
        if mu:
            nmtool.setdefault(int(mu.group(1)), {'upcut_in': None if mu.group(2).upper() == 'NONE' else
                                                 float(mu.group(2)), 'd_in': float(mu.group(3))})
            prev = line
            last_t = None
            continue
        mt = _NM_TOOL.match(st_) if pure else None
        if mt:
            nm_desc.setdefault(int(mt.group(1)), mt.group(2).strip())
        elif pure and last_t is not None and st_[1:2].isspace() and desc.get(last_t) is None:
            desc[last_t] = st_[1:-1].strip()     # Fusion's header: the tool's comment on the line under it
        last_t = None
        for c in re.findall(r'\(([^)]*)\)', line.upper()):
            m = _TOOL.search(c)
            if m and int(m.group(1)) not in tools_raw:
                tools_raw[int(m.group(1))] = (float(m.group(2)), float(m.group(3)) if m.group(3) else None)
            if m and pure:
                last_t = int(m.group(1))
                desc.setdefault(last_t, None)
        prev = line
        code = _code(line)
        coded = coded or bool(code) and not code.startswith('%')
        if not code or code.startswith('%'):
            continue
        words = _WORD.findall(code)
        gs = [float(v) for c, v in words if c == 'G']
        w = {c: float(v) for c, v in words if c != 'G'}
        for g in gs:
            if g == 20:
                k = k or 'in'
            elif g == 21:
                k = k or 'mm'
            elif g in (0, 1, 2, 3):
                st['g'] = int(g)
            elif g in (17, 18, 19):
                st['plane'] = int(g)
            elif g == 90:
                st['abs'] = True
            elif g == 91:
                st['abs'] = False
            elif g == 90.1:
                st['ijabs'] = True
            elif g == 91.1:
                st['ijabs'] = False
        if 'T' in w:
            nxt = int(w['T'])
            if not m6:
                tool = nxt
        if m6 and _M6.search(code):              # tool change: the T on this line, or the last one called
            tool = nxt
        if 'F' in w:
            st['f'] = w['F']
        if 'S' in w:
            spindle.setdefault(tool, []).append(w['S'])
        if any(g in (28, 30, 53) for g in gs):   # machine moves (home, machine coordinates): not part of the cut
            continue
        g = st['g']
        circle = g in (2, 3) and st['plane'] == 17 and ('I' in w or 'J' in w)
        if not any(c in w for c in 'XYZ') and not circle:
            continue
        x0, y0, z0 = st['x'], st['y'], st['z']
        if st['abs']:
            x1, y1, z1 = w.get('X', x0), w.get('Y', y0), w.get('Z', z0)
        else:
            x1, y1 = x0 + w.get('X', 0.0), y0 + w.get('Y', 0.0)
            z1 = (z0 or 0.0) + w.get('Z', 0.0) if 'Z' in w else z0
        if z0 is None:                           # the first Z: nothing known before it, a rapid there
            z0 = z1
        if g in (2, 3) and st['plane'] == 17 and ('I' in w or 'J' in w or 'R' in w):
            if 'R' in w:
                cx, cy = _centre_r(x0, y0, x1, y1, w['R'], g == 2)
            elif st['ijabs']:
                cx, cy = w.get('I', x0), w.get('J', y0)
            else:
                cx, cy = x0 + w.get('I', 0.0), y0 + w.get('J', 0.0)
            r = math.hypot(x0 - cx, y0 - cy)
            a0, a1 = math.atan2(y0 - cy, x0 - cx), math.atan2(y1 - cy, x1 - cx)
            if g == 2:                           # start = end: a full circle
                if a1 >= a0 - 1e-12:
                    a1 -= 2 * math.pi
            elif a1 <= a0 + 1e-12:
                a1 += 2 * math.pi
            raw.append((tool, True, x0, y0, z0, x1, y1, z1, (cx, cy, r, a0, a1), st['f'], ln, len(ops) - 1))
        else:
            raw.append((tool, g != 0, x0, y0, z0, x1, y1, z1, None, st['f'] if g != 0 else None, ln, len(ops) - 1))
        if ops and raw[-1][1] and tool is not None:
            ops[-1]['tools'].add(tool)
        st['x'], st['y'], st['z'] = x1, y1, z1
    f = 25.4 if k == 'in' else 1.0
    step = ARC_STEP_MM / f
    moves, rates, mlines, opix = [], [], [], []
    for t, feed, x0, y0, z0, x1, y1, z1, arc, F, ln, oi in raw:
        if z0 is None or z1 is None:
            continue
        F = F * f if F else None
        n0 = len(moves)
        if arc:
            cx, cy, r, a0, a1 = arc
            n = max(1, int(math.ceil(abs(a1 - a0) * r / step)))
            px, py, pz = x0, y0, z0
            for i in range(1, n + 1):
                a = a0 + (a1 - a0) * i / n
                qx, qy = (cx + r * math.cos(a), cy + r * math.sin(a)) if i < n else (x1, y1)
                qz = z0 + (z1 - z0) * i / n
                moves.append((t, True, px * f, py * f, pz * f, qx * f, qy * f, qz * f))
                rates.append(F)
                px, py, pz = qx, qy, qz
        else:
            moves.append((t, feed, x0 * f, y0 * f, z0 * f, x1 * f, y1 * f, z1 * f))
            rates.append(F if feed else None)
        mlines += [ln] * (len(moves) - n0)
        opix += [oi] * (len(moves) - n0)
    tools = {n: {'dia': d * f, 'taper': a} for n, (d, a) in tools_raw.items()}
    for n, d in list(desc.items()):
        if d is None:
            del desc[n]
    desc.update(nm_desc)                         # NM's own line (the tool library's full text) first
    return {'moves': moves, 'tools': tools, 'units': k or 'mm', 'm6': m6, 'ops': ops, 'desc': desc, 'rates': rates,
            'spindle': spindle, 'lines': mlines, 'opix': opix, 'fileix': [0] * len(moves),
            'scan': [(None, scan(text))], 'nmtool': nmtool}


def _centre_r(x0, y0, x1, y1, R, cw):
    """Arc centre from the R form (R < 0: the long way round)."""
    dx, dy = x1 - x0, y1 - y0
    d = math.hypot(dx, dy) or 1e-12
    h = math.sqrt(max(0.0, R * R - d * d / 4))
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    s = 1.0 if (cw == (R < 0)) else -1.0
    return mx - s * h * dy / d, my + s * h * dx / d


def read(paths):
    """parse() of one file or several (cut on the same stock, read as one program in that order)."""
    if isinstance(paths, str):
        paths = [paths]
    prog = {'moves': [], 'tools': {}, 'units': None, 'm6': False, 'ops': [], 'desc': {}, 'rates': [], 'spindle': {},
            'lines': [], 'opix': [], 'fileix': [], 'scan': [], 'nmtool': {}, 'paths': list(paths)}
    for fi, p in enumerate(paths):
        with open(p) as f:
            q = parse(f.read())
        k0 = len(prog['ops'])
        prog['lines'] += q['lines']
        prog['opix'] += [i + k0 if i >= 0 else -1 for i in q['opix']]
        prog['fileix'] += [fi] * len(q['moves'])
        prog['scan'] += [(p, q['scan'][0][1])]
        for k, v in q['nmtool'].items():
            prog['nmtool'].setdefault(k, v)
        prog['moves'] += q['moves']
        prog['rates'] += q['rates']
        for k, v in q['spindle'].items():
            prog['spindle'].setdefault(k, []).extend(v)
        prog['ops'] += q['ops']
        for k, v in q['desc'].items():
            prog['desc'].setdefault(k, v)
        prog['units'] = prog['units'] or q['units']
        prog['m6'] = prog['m6'] or q['m6']
        for k, v in q['tools'].items():
            prog['tools'].setdefault(k, v)
    return prog


def tools_used(prog):
    return sorted({m[0] for m in prog['moves'] if m[1] and m[0] is not None})


def through_tool(prog):
    """The tool that goes deepest, when it goes through (to Z0 or below); None when none does. When the file names a
    "Through cut" operation cut by one tool, that tool (15 Dec 2026: the through cut by T22 and the offcut line by
    T2 both went to Z0, and the deepest-first rule took the offcut's T2)."""
    low = [(min(min(m[4], m[7]) for m in prog['moves'] if m[0] == t and m[1]), t) for t in tools_used(prog)]
    if not low or min(low)[0] > THROUGH_MM:
        return None
    thr = set().union(*[o['tools'] for o in prog.get('ops', ()) if 'THROUGH CUT' in o['name'].upper()] or [set()])
    deep = {t for z, t in low if z <= THROUGH_MM}
    if len(thr) == 1 and thr <= deep:
        return next(iter(thr))
    return min(low)[1]


def tool_text(prog, t):
    """'T2: AMANA 46712-K SPEKTRA MORTISE COMPRESSION, ...' (number + description from the header; the size when
    there is no description)."""
    d = (prog.get('desc') or {}).get(t)
    if d:
        return 'T%s: %s' % (t, d)
    dia = (prog['tools'].get(t) or {}).get('dia')
    return 'T%s%s' % (t, ': %.3f mm bit (no description in the file header)' % dia if dia else
                      ' (not in the file header)')


# ------------------------------------------------------------------------------------------------- run time, feeds
def run_time(prog, rapid_xy_mm_min, rapid_z_mm_min):
    """Machine time of the program (22 Dec 2026, NM Job Sheet): every feed move at its own F (prog['rates']), every
    rapid at the machine's rapid speeds, each axis on its own (the slowest axis sets the time: max(|dx|, |dy|) / rapid XY,
    |dz| / rapid Z). No acceleration, no tool changes, no dwells: an estimate (the caller adds an allowance).
    Returns {'feed_s', 'rapid_s', 'total_s', 'cut_mm': feed distance, 'rapid_mm', 'no_f': feed moves without an F
    (timed at none, counted), 'per_tool': {tool: seconds}}."""
    rates = prog.get('rates') or []
    out = {'feed_s': 0.0, 'rapid_s': 0.0, 'cut_mm': 0.0, 'rapid_mm': 0.0, 'no_f': 0, 'per_tool': {}}
    rxy, rz = float(rapid_xy_mm_min) / 60.0, float(rapid_z_mm_min) / 60.0      # mm/s
    for i, m in enumerate(prog['moves']):
        t, feed, x0, y0, z0, x1, y1, z1 = m
        dx, dy, dz = abs(x1 - x0), abs(y1 - y0), abs(z1 - z0)
        if feed:
            L = math.sqrt(dx * dx + dy * dy + dz * dz)
            F = rates[i] if i < len(rates) else None
            out['cut_mm'] += L
            if not F or F <= 0:
                if L > 1e-9:
                    out['no_f'] += 1
                continue
            sec = L / (F / 60.0)
            out['feed_s'] += sec
        else:
            sec = max(max(dx, dy) / rxy if rxy > 0 else 0.0, dz / rz if rz > 0 else 0.0)
            out['rapid_s'] += sec
            out['rapid_mm'] += math.sqrt(dx * dx + dy * dy + dz * dz)
        out['per_tool'][t] = out['per_tool'].get(t, 0.0) + sec
    out['total_s'] = out['feed_s'] + out['rapid_s']
    return out


def tool_feeds(prog):
    """Per tool as the file runs it (22 Dec 2026, NM Job Sheet): {tool: {'rpm': [S values, each once, in order],
    'cut': the feed (mm/min) of most of its sideways cutting distance, 'plunge': the feed of most of its straight-down
    feed distance, or None}}."""
    rates = prog.get('rates') or []
    acc = {}
    for i, m in enumerate(prog['moves']):
        t, feed, x0, y0, z0, x1, y1, z1 = m
        if not feed:
            continue
        F = rates[i] if i < len(rates) else None
        if not F:
            continue
        a = acc.setdefault(t, {'cut': {}, 'plunge': {}})
        dxy = math.hypot(x1 - x0, y1 - y0)
        if dxy > 1e-6:
            a['cut'][F] = a['cut'].get(F, 0.0) + dxy
        elif z1 < z0:
            a['plunge'][F] = a['plunge'].get(F, 0.0) + (z0 - z1)
    out = {}
    for t in set(acc) | {k for k in (prog.get('spindle') or {}) if k is not None}:
        a = acc.get(t, {'cut': {}, 'plunge': {}})
        rpm = []
        for v in (prog.get('spindle') or {}).get(t, []):
            if v not in rpm:
                rpm.append(v)
        out[t] = {'rpm': rpm, 'cut': max(a['cut'], key=a['cut'].get) if a['cut'] else None,
                  'plunge': max(a['plunge'], key=a['plunge'].get) if a['plunge'] else None}
    return out


def tab_spots(prog, tool, seam_mm=7.0):
    """The tabs of the tool's through cut as the file cuts them (22 Dec 2026, NM Job Sheet's map): on each deepest-level
    run (cut_runs' rule), from a tab lift (straight up from the deepest level by LIFT_MM or more) to where the bit is
    back down: [{'x', 'y': the middle of the raised stretch, 'dx', 'dy': its direction (unit), 'len': its length (tab
    width + the bit), 'seam': True when the run ends raised (a tab over the contour's start: Fusion lifts, leaves and
    cuts the rest of it at the start; placed seam_mm along from the lift)}], mm, the program's XY (the setup's zero)."""
    feed = [m for m in prog['moves'] if m[0] == tool]
    zs = [min(m[4], m[7]) for m in feed if m[1]]
    if not zs:
        return []
    zmin = min(zs)
    out, cur = [], None

    def along(pts, dist):
        run = 0.0
        for a, b in zip(pts, pts[1:]):
            d = math.hypot(b[0] - a[0], b[1] - a[1])
            if run + d >= dist and d > 0:
                k = (dist - run) / d
                return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)
            run += d
        return pts[-1]

    def close(c, seam):
        pts = c['path']
        if len(pts) < 2:
            return
        L = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))
        mid = along(pts, min(seam_mm, L / 2) if seam else L / 2)
        e = pts[1] if seam else pts[-1]
        dd = math.hypot(e[0] - pts[0][0], e[1] - pts[0][1]) or 1.0
        out.append({'x': mid[0], 'y': mid[1], 'dx': (e[0] - pts[0][0]) / dd, 'dy': (e[1] - pts[0][1]) / dd,
                    'len': L, 'seam': seam})
    for m in feed:
        if not m[1]:
            if cur is not None:
                close(cur, True)
            cur = None
            continue
        lift = (m[4] <= zmin + DEEP_MM and m[7] >= zmin + LIFT_MM and math.hypot(m[5] - m[2], m[6] - m[3]) <= JOIN_MM)
        if lift:
            cur = {'path': [(m[2], m[3])]}
            continue
        if cur is not None:
            if math.hypot(m[5] - cur['path'][-1][0], m[6] - cur['path'][-1][1]) > 1e-9:
                cur['path'].append((m[5], m[6]))
            if m[7] <= zmin + DEEP_MM:           # back down: the tab ends here
                close(cur, False)
                cur = None
    if cur is not None:
        close(cur, True)
    return out


# ------------------------------------------------------------------------------------------------- loops
def cut_runs(moves, tool):
    """The tool's deepest-level contours: [{'pts': closed XY loop, 'lifts': tab lifts on it, 'at': [(x, y)]}].
    Per run of continuous cutting moves (a rapid or a jump ends it), from its first to its last move at the deepest
    level. Moves raised over a tab in between stay in (they follow the outline at a higher Z); a straight-up move
    from the deepest level by LIFT_MM or more is a tab."""
    feed = [m for m in moves if m[0] == tool]
    zs = [min(m[4], m[7]) for m in feed if m[1]]
    if not zs:
        return []
    zmin = min(zs)
    runs, cur = [], []
    for m in feed:
        if not m[1]:
            if cur:
                runs.append(cur)
            cur = []
            continue
        if cur and math.hypot(m[2] - cur[-1][5], m[3] - cur[-1][6]) > JOIN_MM:
            runs.append(cur)
            cur = []
        cur.append(m)
    if cur:
        runs.append(cur)
    out = []
    for r in runs:
        deep = [i for i, m in enumerate(r) if min(m[4], m[7]) <= zmin + DEEP_MM]
        if not deep:
            continue
        part = r[deep[0]:deep[-1] + 1]
        pts = [(part[0][2], part[0][3])]
        at = []
        for m in part:
            if math.hypot(m[5] - pts[-1][0], m[6] - pts[-1][1]) > 1e-6:
                pts.append((m[5], m[6]))
            if (m[4] <= zmin + DEEP_MM and m[7] >= zmin + LIFT_MM
                    and math.hypot(m[5] - m[2], m[6] - m[3]) <= JOIN_MM):
                at.append((m[2], m[3]))
        if len(pts) >= 3 and not _straight(pts):         # a straight run (the offcut line) is no board's loop
            out.append({'pts': pts, 'lifts': len(at), 'at': at})
    return out


def _straight(pts, tol=LINE_MM):
    """All points within tol of the line through the first point and the one farthest from it (an open straight
    cut, back and forth or not): no area, so never a board's outline or a hole."""
    x0, y0 = pts[0]
    far = max(pts, key=lambda p: math.hypot(p[0] - x0, p[1] - y0))
    L = math.hypot(far[0] - x0, far[1] - y0)
    if L < 10 * tol:
        return False
    ux, uy = (far[0] - x0) / L, (far[1] - y0) / L
    return all(abs((p[0] - x0) * uy - (p[1] - y0) * ux) <= tol for p in pts)


def cut_loops(moves, tool):
    """The tool's deepest-level contours as closed XY loops [[(x, y)]] (see cut_runs)."""
    return [r['pts'] for r in cut_runs(moves, tool)]


class _Loop:
    """A closed loop with grid look-ups: inside (even-odd) and 'is any part of it nearer than d'."""
    def __init__(self, pts):
        if pts[0] != pts[-1]:
            pts = pts + [pts[0]]
        self.pts = pts
        self.segs = list(zip(pts, pts[1:]))
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        self.box = (min(xs), min(ys), max(xs), max(ys))
        self.rows, self.cells = {}, {}
        for i, ((x1, y1), (x2, y2)) in enumerate(self.segs):
            for r in range(int(math.floor(min(y1, y2) / CELL_MM)), int(math.floor(max(y1, y2) / CELL_MM)) + 1):
                self.rows.setdefault(r, []).append(i)
                for c in range(int(math.floor(min(x1, x2) / CELL_MM)), int(math.floor(max(x1, x2) / CELL_MM)) + 1):
                    self.cells.setdefault((c, r), []).append(i)

    def inside(self, x, y):
        b = self.box
        if not (b[0] <= x <= b[2] and b[1] <= y <= b[3]):
            return False
        c = False
        for i in self.rows.get(int(math.floor(y / CELL_MM)), ()):
            (x1, y1), (x2, y2) = self.segs[i]
            if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                c = not c
        return c

    def dist(self, x, y, upto):
        """Distance from (x, y) to the loop when it is below `upto`, else `upto`."""
        b = self.box
        if x < b[0] - upto or x > b[2] + upto or y < b[1] - upto or y > b[3] + upto:
            return upto
        best = upto
        n = int(math.ceil(upto / CELL_MM))
        cx, cy = int(math.floor(x / CELL_MM)), int(math.floor(y / CELL_MM))
        seen = set()
        for i_ in range(cx - n, cx + n + 1):
            for j_ in range(cy - n, cy + n + 1):
                for i in self.cells.get((i_, j_), ()):
                    if i in seen:
                        continue
                    seen.add(i)
                    (x1, y1), (x2, y2) = self.segs[i]
                    dx, dy = x2 - x1, y2 - y1
                    L = dx * dx + dy * dy
                    t = 0.0 if L == 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / L))
                    best = min(best, math.hypot(x - x1 - t * dx, y - y1 - t * dy))
        return best


def outer_flags(loops):
    """[True / False] per _Loop: a board's outline (inside no other loop) or a hole (inside one)."""
    out = []
    for i, lp in enumerate(loops):
        x, y = lp.pts[len(lp.pts) // 2]
        out.append(not any(j != i and o.inside(x, y) for j, o in enumerate(loops)))
    return out


# ------------------------------------------------------------------------------------------------- names
def eng_pieces(moves, tool, top):
    """The engraving tool's strokes: [[(x, y, z)]] cutting points (below the stock top `top`), one stroke from a
    plunge to the next retract (back to the top or above) or rapid; along a move a point at least every SAMPLE_MM."""
    pieces, cur = [], []
    for m in moves:
        if m[0] != tool:
            continue
        x0, y0, z0, x1, y1, z1 = m[2:]
        below0, below1 = z0 < top - 1e-3, z1 < top - 1e-3
        if not m[1] or not below1:               # a rapid, or up to the top: the stroke ends
            if m[1] and below0:
                cur.append((x0, y0, z0))
            if cur:
                pieces.append(cur)
            cur = []
            continue
        if below0:
            n = max(1, int(math.ceil(math.hypot(x1 - x0, y1 - y0) / SAMPLE_MM)))
            if not cur:
                cur.append((x0, y0, z0))
            for i in range(1, n + 1):
                t = i / n
                cur.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, z0 + (z1 - z0) * t))
        else:                                    # the plunge: the stroke starts where it ends
            cur.append((x1, y1, z1))
    if cur:
        pieces.append(cur)
    return pieces


def _names(pieces):
    """Stroke indices grouped into names (summary only): a stroke starting within NAME_GAP_MM of the last one's end."""
    groups = []
    for i, p in enumerate(pieces):
        if groups and math.hypot(p[0][0] - pieces[i - 1][-1][0], p[0][1] - pieces[i - 1][-1][1]) <= NAME_GAP_MM:
            groups[-1].append(i)
        else:
            groups.append([i])
    return groups


def check(prog, top_mm, cut_tool=None, eng_tool=None, cut_dia_mm=None, taper_deg=None, depth_mm=None,
          expect_names=None):
    """Names inside their boards. prog: parse() / read() result. top_mm: the stock top (Z0 = spoilboard).
    cut_tool / eng_tool: tool numbers; None = the tool that goes through is the cutter, every other tool that cuts
    below the top an engraver. cut_dia_mm / taper_deg (the V-bit's half angle): default from the header lines.
    depth_mm: the names' depth below their face; caps the V-bit width (a name in a groove floor is not wider).
    expect_names: how many names the setup engraves (NM Sheet Setup): none found then is an error, not "nothing".
    Returns {'ok', 'pieces' (strokes), 'names', 'bad': [{'piece' (stroke), 'name', 'why', 'at', 'clear'}], 'bad_names',
    'bad_name_ids' (names with a bad stroke), 'loops',
    'text': [summary lines]}."""
    moves, tools = prog['moves'], prog['tools']
    used = tools_used(prog)
    if cut_tool is None:
        cut_tool = through_tool(prog)
    # a tool that only cuts in through cut / offcut / groove operations (named in the file) is no engraver (15 Dec
    # 2026: through cut by T22, grooves and offcut by T2: T2's grooves were read as names off their boards)
    ops = [o for o in prog.get('ops', ()) if o['tools']]
    plain = set().union(*[o['tools'] for o in ops if any(k in o['name'].upper() for k in CUT_OPS)] or [set()])
    other = set().union(*[o['tools'] for o in ops if not any(k in o['name'].upper() for k in CUT_OPS)] or [set()])
    engs = [eng_tool] if eng_tool is not None else [t for t in used if t != cut_tool
                                                    and not (t in plain and t not in other)]
    res = {'ok': True, 'pieces': 0, 'names': 0, 'bad': [], 'bad_names': 0, 'bad_name_ids': [], 'loops': 0, 'text': []}
    if eng_tool is not None and eng_tool not in used:
        res['ok'] = False
        res['text'].append('! NAMES NOT IN THE FILE: the V-bit T%s does not cut anywhere in it%s. Check the Part names '
                           'operation and post again.' % (eng_tool, ' (tools in the file: %s)' % ', '.join(
                               'T%s' % t for t in used) if used else ''))
        return res
    loops = [_Loop(p) for p in cut_loops(moves, cut_tool)] if cut_tool is not None else []
    pieces = [(t, p) for t in engs for p in eng_pieces(moves, t, top_mm)]
    res['loops'], res['pieces'] = len(loops), len(pieces)
    if not pieces:
        if expect_names:
            res['ok'] = False
            res['text'].append('! NAMES NOT IN THE FILE: %d name%s made, but T%s makes no cut below the stock top '
                               '(%g mm). Check the Part names operation and post again.'
                               % (expect_names, '' if expect_names == 1 else 's', engs[0] if engs else '?', top_mm))
        else:
            res['text'].append('Names check: no engraving in the file, nothing to check')
        return res
    if not loops:
        res['ok'] = False
        res['text'].append('! Names check: no through cut found in the file%s, the names cannot be checked'
                           % (' (T%s)' % cut_tool if cut_tool is not None else ''))
        return res
    d = cut_dia_mm if cut_dia_mm else (tools.get(cut_tool) or {}).get('dia')
    if not d:
        d = 6.35
        res['text'].append('Names check: the cutting bit size is not in the file, 6.35 mm taken')
    need = d / 2 + MARGIN_MM
    for n, (t, pts) in enumerate(pieces):
        tp = taper_deg if taper_deg is not None else (tools.get(t) or {}).get('taper')
        tw = math.tan(math.radians(tp)) if tp else 0.0
        half = ((tools.get(t) or {}).get('dia') or 1e9) / 2
        own, why, worst, at = None, None, None, None
        for x, y, z in pts:
            dep = top_mm - z if depth_mm is None else min(top_mm - z, depth_mm)
            w = min(half, max(0.0, dep) * tw)
            ins = [i for i, lp in enumerate(loops) if lp.inside(x, y)]
            if len(ins) != 1:
                why = why or ('outside every board' if not ins else 'inside a hole or two outlines')
                at = at or (x, y)
                continue
            if own is None:
                own = ins[0]
            elif ins[0] != own and not why:
                why, at = 'spread over two boards', (x, y)
            dist = min(lp.dist(x, y, need + w + 1.0) for lp in loops)
            c = dist - w - d / 2
            if worst is None or c < worst[0]:
                worst = (c, (x, y))
        if not why and worst and worst[0] < MARGIN_MM - 1e-9:
            why, at = '%.2f mm from the board edge' % worst[0], worst[1]
        if why:
            res['bad'].append({'piece': n, 'why': why, 'at': at, 'clear': worst[0] if worst else None})
    groups = _names([p for _, p in pieces])
    badset = {b['piece'] for b in res['bad']}
    of = {i: k for k, g in enumerate(groups) for i in g}
    for b in res['bad']:
        b['name'] = of[b['piece']]
    res['names'] = len(groups)
    res['bad_name_ids'] = [i for i, g in enumerate(groups) if badset.intersection(g)]
    res['bad_names'] = len(res['bad_name_ids'])
    nb, np_ = len(res['bad']), len(pieces)
    if nb:
        res['ok'] = False
        b0 = res['bad'][0]
        res['text'].append('! NAMES OFF THEIR BOARDS: %d of %d names (%d of %d strokes) are not inside one board with '
                           '%g mm to spare (first at X %.1f Y %.1f mm: %s). Do not cut this: post the names and the '
                           'through cut again from the same layout.' % (res['bad_names'], len(groups), nb, np_,
                                                                       MARGIN_MM, b0['at'][0], b0['at'][1], b0['why']))
    else:
        res['text'].append('Names checked: %d inside their boards (%d strokes, %d through-cut loop%s)'
                           % (len(groups), np_, len(loops), '' if len(loops) == 1 else 's'))
    return res


def check_file(paths, top_mm, **kw):
    """check() on one posted file or several (a list: cut on the same stock, read as one program in that order)."""
    return check(read(paths), top_mm, **kw)


# ------------------------------------------------------------------------------------------------- tabs
def rule_count(W, H):
    """The tab rule for a W x H mm board (nm_tabs.count; kept here too so this file stands alone)."""
    try:
        import nm_tabs
        return nm_tabs.count(W, H)
    except Exception:
        n = max(2, int(math.ceil(2 * (W + H) / 300.0 - 1e-9)))
        if min(W, H) < 40.0:
            n = max(n, 2 * int(math.ceil(max(W, H) / 200.0 - 1e-9)))
        return n


def hold_problem(tabs, pts, W, H):
    """Why tabs at these spots do not hold a W x H board whose outline runs through pts: 'no tabs', 'one tab only',
    'all tabs on one edge' (it can pivot about that edge); None when they hold. Same rule as nm_tabs.hold_problem
    (kept here too so this file stands alone)."""
    if not tabs:
        return 'no tabs'
    if len(tabs) == 1:
        return 'one tab only'
    d = lambda p, q: math.hypot(q[0] - p[0], q[1] - p[1])
    a, b = max(((p, q) for i, p in enumerate(tabs) for q in tabs[i + 1:]), key=lambda pq: d(*pq))
    L = d(a, b)
    if L < 1e-9:
        return 'one tab only'
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    off = lambda p: (p[0] - a[0]) * uy - (p[1] - a[1]) * ux
    if any(abs(off(t)) > TAB_LINE_MM for t in tabs):
        return None
    s = [off(p) for p in pts]
    if min(-min(s), max(s)) >= HOLD_FRAC * min(W, H) - 1e-9:
        return None
    return 'all tabs on one edge'


def check_tabs(prog, cut_tool=None, planned=None, origin=(0.0, 0.0), cut_dia_mm=None):
    """Tab lifts per board (outer through-cut loop) on its last lap.
    planned: NM Sheet Setup's plan [{'name', 'pt': (x, y) a point on the board's edge, model mm, 'tabs': n}]; each
    board is found by the loop round its point (minus `origin`, the setup's XY zero in model mm); pt None (its outline
    could not be read, so it got no tabs): one of the boards left over, which must then show none. None (a file posted
    by hand): every board is held to the tab rule for its size (the loop's box less the bit).
    Every board must also be held (hold_problem): no tab, one tab or all on one edge is a failure (its own line).
    Returns {'ok', 'boards': [{'name', 'lifts', 'want', 'box', 'held'}], 'unheld': [(name, why)], 'text'}."""
    res = {'ok': True, 'boards': [], 'text': [], 'unheld': []}
    if cut_tool is None:
        cut_tool = through_tool(prog)
    runs = cut_runs(prog['moves'], cut_tool) if cut_tool is not None else []
    if not runs:
        res['ok'] = False
        res['text'].append('! Tabs check: no through cut found in the file')
        return res
    loops = [_Loop(r['pts']) for r in runs]
    outer = outer_flags(loops)
    d = cut_dia_mm or (prog['tools'].get(cut_tool) or {}).get('dia') or 6.35
    rows = []
    if planned is not None:
        taken = {}
        unread = [b for b in planned if b['pt'] is None]
        for b in planned:
            if b['pt'] is None:
                continue
            x, y = b['pt'][0] - origin[0], b['pt'][1] - origin[1]
            hit = [i for i, lp in enumerate(loops) if outer[i] and lp.inside(x, y)]
            if not hit:
                rows.append({'name': b['name'], 'lifts': None, 'want': b['tabs'], 'box': None})
                continue
            i = hit[0]
            taken.setdefault(i, []).append(b['name'])
            rows.append({'name': b['name'], 'lifts': runs[i]['lifts'], 'want': b['tabs'], 'box': loops[i].box,
                         'loop': i})
        for i, lp in enumerate(loops):
            if outer[i] and i not in taken:
                if unread:
                    b = unread.pop(0)
                    rows.append({'name': b['name'], 'lifts': runs[i]['lifts'], 'want': 0, 'box': lp.box, 'loop': i})
                    continue
                rows.append({'name': 'loop at X %.0f Y %.0f' % lp.box[:2], 'lifts': runs[i]['lifts'], 'want': None,
                             'box': lp.box, 'loop': i})
    else:
        for i, lp in enumerate(loops):
            if not outer[i]:
                continue
            x0, y0, x1, y1 = lp.box
            # the loop's box is the board + the bit, and a little more where the lead-in / lead-out arcs stick out:
            # the rule for a board up to 4 mm smaller, so a lead arc never asks for one tab too many
            want = rule_count(max(1.0, x1 - x0 - d - 4.0), max(1.0, y1 - y0 - d - 4.0))
            rows.append({'name': 'board at X %.0f Y %.0f (about %.0f x %.0f mm)' % (x0 + d / 2, y0 + d / 2, x1 - x0 - d,
                                                                              y1 - y0 - d),
                         'lifts': runs[i]['lifts'], 'want': want, 'box': lp.box, 'loop': i})
    res['boards'] = rows
    bad = []
    merged = {i: ns for i, ns in (taken.items() if planned is not None else ()) if len(ns) > 1}
    for ns in merged.values():
        bad.append('%s: one cut runs round all of them (closer together than the bit): they will not come apart'
                   % ', '.join(ns))
    for r in rows:
        if r.get('loop') in merged:
            continue                            # said above: its lifts are the whole group's
        if r['lifts'] is None:
            bad.append('%s: no through cut found round it' % r['name'])
        elif r['want'] is None:
            bad.append('%s: a through cut that is not one of the boards (%d tabs)' % (r['name'], r['lifts']))
        elif r['lifts'] < r['want'] or (planned is not None and r['lifts'] > r['want']):
            bad.append('%s: %d tab%s in the G-code, %d %s' % (r['name'], r['lifts'], '' if r['lifts'] == 1 else 's',
                                                               r['want'], 'planned' if planned is not None else
                                                               'by the tab rule'))
    for r in rows:                              # held: no tab / one / all on one edge = it comes loose or pivots
        i = r.get('loop')
        if i is None or i in merged:
            continue
        x0, y0, x1, y1 = loops[i].box
        r['held'] = hold_problem(runs[i]['at'], loops[i].pts, max(1.0, x1 - x0 - d), max(1.0, y1 - y0 - d))
        if r['held']:
            res['unheld'].append((r['name'], r['held']))
    n_l = sum(r['lifts'] or 0 for r in rows)
    holes = sum(1 for o in outer if not o)
    if bad:
        res['ok'] = False
        n_bad = len(bad) + sum(len(ns) - 1 for ns in merged.values())    # a merged group: each of its boards
        res['text'].append('! TABS NOT AS PLANNED: %d of %d boards (%s). %s' % (
            n_bad, len(rows), '; '.join(bad[:6]) + ('; ...' if len(bad) > 6 else ''),
            ('Move those boards apart (at least the bit + 1.5 mm), run NM Sheet Setup again, then post again.'
             if merged else
             'Run NM Sheet Setup again (after a re-nest the old tab points are stale), then post again.')
            if planned is not None else 'Check the tabs in Simulate before cutting.'))
    else:
        res['text'].append('Tabs checked: %d board%s, %d tabs in the G-code%s%s' % (
            len(rows), '' if len(rows) == 1 else 's', n_l, ' as planned' if planned is not None else ' (tab rule met)',
            ', %d hole%s not counted' % (holes, '' if holes == 1 else 's') if holes else ''))
    if res['unheld']:
        res['ok'] = False
        res['text'].append('! BOARD%s NOT HELD BY TABS: %s. %s COME LOOSE OR PIVOT IN THE LAST PASS: hold %s down '
                              'yourself (screws, tape, vacuum) or fix the tabs before cutting.' % (
                                  'S' if len(res['unheld']) > 1 else '',
                                  '; '.join('%s: %s' % (n, w.upper()) for n, w in res['unheld']),
                                  'THEY CAN' if len(res['unheld']) > 1 else 'IT CAN',
                                  'them' if len(res['unheld']) > 1 else 'it'))
    return res


def _holes(prog, cut_tool):
    """(runs, loops, outer flags, {hole index: board index}) of the through cut: each hole with the board loop round
    it (the smallest outer loop holding its first point), None when it lies in no board."""
    runs = cut_runs(prog['moves'], cut_tool) if cut_tool is not None else []
    loops = [_Loop(r['pts']) for r in runs]
    outer = outer_flags(loops)
    area = lambda lp: (lp.box[2] - lp.box[0]) * (lp.box[3] - lp.box[1])
    par = {}
    for i, lp in enumerate(loops):
        if outer[i]:
            continue
        x, y = lp.pts[0]
        hit = [j for j, o in enumerate(loops) if outer[j] and o.inside(x, y)]
        par[i] = min(hit, key=lambda j: area(loops[j])) if hit else None
    return runs, loops, outer, par


def check_slugs(prog, cut_tool=None, min_mm=SLUG_MM, cut_dia_mm=None, planned=None, origin=(0.0, 0.0)):
    """Cut-out slugs (21 Dec 2026): every hole whose slug (the loop's box + the bit: the cutter runs inside the hole)
    is at least min_mm both ways must show a tab lift on its last lap and be held (hold_problem: one tab, or all on
    one edge, lets it pivot). planned: NM Sheet Setup's [{'name', 'pt': (x, y) inside the slug, model mm, 'tabs': n}]
    (found by the hole round pt - origin; its lifts must then be exactly n); None (by hand): held is enough.
    min_mm 0 or less: not checked. Returns {'ok', 'slugs': [{'name', 'size', 'lifts', 'want', 'held'}], 'untabbed',
    'unheld': [(name, why)], 'text'}."""
    res = {'ok': True, 'slugs': [], 'untabbed': 0, 'unheld': [], 'text': []}
    if min_mm is None or min_mm <= 0:
        return res
    if cut_tool is None:
        cut_tool = through_tool(prog)
    runs, loops, outer, par = _holes(prog, cut_tool)
    if not runs:
        return res                              # check_tabs says there is no through cut
    d = cut_dia_mm or (prog['tools'].get(cut_tool) or {}).get('dia') or 6.35
    want = {}
    for b in planned or ():
        if b.get('pt') is None:
            continue
        x, y = b['pt'][0] - origin[0], b['pt'][1] - origin[1]
        hit = [i for i in par if loops[i].inside(x, y)]
        if hit:
            want[min(hit, key=lambda i: (loops[i].box[2] - loops[i].box[0]) * (loops[i].box[3] - loops[i].box[1]))] = b
    rows = []
    for i in sorted(par):
        x0, y0, x1, y1 = loops[i].box
        W, H = x1 - x0 + d, y1 - y0 + d
        if min(W, H) < min_mm - 1e-9 and i not in want:
            continue
        b = want.get(i)
        name = b['name'] if b else 'cut-out at X %.0f Y %.0f (about %.0f x %.0f mm)' % (x0 - d / 2, y0 - d / 2, W, H)
        r = {'name': name, 'size': (W, H), 'lifts': runs[i]['lifts'], 'want': b['tabs'] if b else None,
             'held': hold_problem(runs[i]['at'], loops[i].pts, W, H), 'board': par[i]}
        rows.append(r)
    res['slugs'] = rows
    if not rows:
        res['text'].append('Cut-outs checked: none bigger than %g x %g mm' % (min_mm, min_mm))
        return res
    bad, odd = [], []
    for r in rows:
        if r['lifts'] == 0:
            bad.append(r['name'])
            res['unheld'].append((r['name'], 'no tab'))
        elif r['held']:
            res['unheld'].append((r['name'], r['held']))
        if r['want'] is not None and r['lifts'] != r['want']:
            odd.append('%s: %d tab%s in the G-code, %d planned' % (r['name'], r['lifts'], '' if r['lifts'] == 1
                                                                   else 's', r['want']))
    res['untabbed'] = len(bad)
    if bad:
        res['ok'] = False
        res['text'].append('! CUT-OUT%s WITHOUT A TAB: %d of %d cut-outs bigger than %g x %g mm (%s). %s LOOSE IN '
                           'THE LAST PASS AND CAN BE THROWN BY THE BIT: give %s 2 tabs (NM Sheet Setup: Tabs per '
                           'cut-out), or take %s out yourself before the last pass.'
                           % ('S' if len(bad) > 1 else '', len(bad), len(rows), min_mm, min_mm,
                              '; '.join(bad[:6]) + ('; ...' if len(bad) > 6 else ''),
                              'THEY COME' if len(bad) > 1 else 'IT COMES', 'them' if len(bad) > 1 else 'it',
                              'them' if len(bad) > 1 else 'it'))
    pivot = [(n, w) for n, w in res['unheld'] if w != 'no tab']
    if pivot:
        res['ok'] = False
        res['text'].append('! CUT-OUT%s NOT HELD: %s. %s PIVOT OR COME LOOSE IN THE LAST PASS: tabs on two opposite '
                           'sides hold a slug.' % ('S' if len(pivot) > 1 else '',
                                                   '; '.join('%s: %s' % (n, w.upper()) for n, w in pivot),
                                                   'THEY CAN' if len(pivot) > 1 else 'IT CAN'))
    if odd:
        res['ok'] = False
        res['text'].append('! CUT-OUT TABS NOT AS PLANNED: %s. Run NM Sheet Setup again, then post again.'
                           % '; '.join(odd[:6]))
    if res['ok']:
        res['text'].append('Cut-outs checked: %d bigger than %g x %g mm, all held by tabs (%d tabs)'
                           % (len(rows), min_mm, min_mm, sum(r['lifts'] for r in rows)))
    return res


def check_order(prog, cut_tool=None):
    """Holes before their board (21 Dec 2026): every hole's last lap must come before the last lap of the outline of
    the board round it (the loops come in file order; a loop is its deepest laps). A hole cut after its outline is cut
    in a board held only by its tabs: the cut can shift it, and a slug comes loose beside a loose board.
    Returns {'ok', 'holes', 'after': [(hole box, board box)], 'text'}."""
    res = {'ok': True, 'holes': 0, 'after': [], 'text': []}
    if cut_tool is None:
        cut_tool = through_tool(prog)
    runs, loops, outer, par = _holes(prog, cut_tool)
    inb = {i: j for i, j in par.items() if j is not None}
    res['holes'] = len(inb)
    if not inb:
        return res
    res['after'] = [(loops[i].box, loops[j].box) for i, j in sorted(inb.items()) if i > j]
    n = len(res['after'])
    if n:
        res['ok'] = False
        nb = len({j for i, j in inb.items() if i > j})
        res['text'].append('! HOLES CUT AFTER THEIR BOARD: %d of %d holes and cut-outs are cut after the outline of '
                           'the board round them (%d board%s), when the board is held only by its tabs. Cut the holes '
                           'first (NM Sheet Setup: Holes first; by hand: put the holes in their own operation before '
                           'the outlines).' % (n, len(inb), nb, '' if nb == 1 else 's'))
    else:
        res['text'].append('Cut order checked: all %d hole%s cut before the outline of their board'
                           % (len(inb), '' if len(inb) == 1 else 's'))
    return res


def check_tools(prog, bit=None):
    """The tools of the cutting operations (CUT_OPS, by the names in the file): each must be the chosen bit (bit: its
    number; None, a file posted by hand: not checked, grooves may have their own bit), and the offcut line (and its
    splits) must use the through cut's tool (15 Dec 2026: Through cut changed by hand to T22, Offcut line still T2: T2 -> T22 -> T2). Tools named by
    number + description. Returns {'ok', 'order': [tools in cutting order], 'text'}."""
    res = {'ok': True, 'order': [], 'text': []}
    ops = [o for o in prog.get('ops', ()) if o['tools']]
    for o in ops:                                # the tool order of the file (a change = a new entry)
        for t in sorted(o['tools']):
            if not res['order'] or res['order'][-1] != t:
                res['order'].append(t)
    cut = [o for o in ops if any(k in o['name'].upper() for k in CUT_OPS)]
    if not cut:
        if not ops:
            res['text'].append('Tools check: no operation names in the file, not checked')
        return res
    of = lambda key: set().union(*[o['tools'] for o in cut if key in o['name'].upper()] or [set()])
    thr, off = of('THROUGH CUT'), of('OFFCUT')
    ref = bit
    title = lambda n: n[:1] + n[1:].lower()
    bad = []
    if ref is not None:                          # by hand (no chosen bit): grooves may have their own bit
        wrong = [(o['name'], t) for o in cut for t in sorted(o['tools']) if t != ref]
        by = {}
        for n, t in wrong:
            by.setdefault(t, []).append(title(n))
        bad += ['%s %s %s, not the chosen bit %s' % (', '.join(ns), 'uses' if len(ns) == 1 else 'use',
                                                     tool_text(prog, t), tool_text(prog, ref)) for t, ns in by.items()]
    if thr and off and off != thr:
        bad.append('the Offcut line uses %s, a different tool from the through cut (%s)' % (
            ', '.join(tool_text(prog, t) for t in sorted(off)), ', '.join(tool_text(prog, t) for t in sorted(thr))))
    changes = len(res['order']) - 1
    need = len(set(res['order'])) - 1
    if bad:
        res['ok'] = False
        res['text'].append('! MIXED TOOLS: %s. Tool order in the file: %s (%d tool change%s%s). Check every bit '
                           'against the tool list before cutting; run NM Sheet Setup again and post from it if this '
                           'was not meant.' % ('; '.join(bad), ' -> '.join('T%s' % t for t in res['order']), changes,
                                               '' if changes == 1 else 's',
                                               ', %d more than needed' % (changes - need) if changes > need else ''))
    else:
        res['text'].append('Tools checked: %d cutting operation%s, all with %s' % (
            len(cut), '' if len(cut) == 1 else 's', tool_text(prog, ref) if ref is not None else
            'the through cut\'s tool' if thr and off else 'their tools as posted'))
    return res


# ------------------------------------------------------------------------------------------------- offcut line
def check_offcut(prog, cut_tool=None, axis='x', at_mm=0.0, span_mm=(0.0, 0.0), r_mm=3.175, top_mm=None):
    """The offcut line in the posted file. axis: 'x' (the line runs along Y at X = at_mm) or 'y'; span_mm: the stock
    from / to across the line (in the file's coordinates); r_mm: the bit radius; top_mm: the stock top.
    Checks: the cutting tool cuts on the line; its deepest level = the through cut's (the tool's other cuts); at that
    level it runs without a break from before span[0] - r to past span[1] + r (the bit clears both stock edges); every
    plunge below the stock top on the line is in the air, past the stock edge by the bit radius; no other cut (any
    tool) comes after it. Returns {'ok', 'zmin', 'passes', 'plunges', 'text'}."""
    res = {'ok': True, 'zmin': None, 'passes': 0, 'plunges': [], 'text': []}
    if cut_tool is None:
        cut_tool = through_tool(prog)
    k, j = (2, 3) if axis == 'x' else (3, 2)          # index of the move's start coordinate along / across
    moves = prog['moves']
    on = lambda m: abs(m[k] - at_mm) <= LINE_MM and abs(m[k + 3] - at_mm) <= LINE_MM
    top = top_mm if top_mm is not None else float('inf')
    cutting = lambda m: m[1] and min(m[4], m[7]) < top - 1e-3
    line = [i for i, m in enumerate(moves) if m[0] == cut_tool and m[1] and on(m)]
    A = axis.upper()
    if not line:
        res['ok'] = False
        res['text'].append('! OFFCUT LINE NOT IN THE FILE: T%s makes no cut at %s %.1f mm. Check the Offcut line '
                           'operation and post again.' % (cut_tool, A, at_mm))
        return res
    zl = min(min(moves[i][4], moves[i][7]) for i in line)
    others = [min(m[4], m[7]) for m in moves if m[0] == cut_tool and m[1] and not on(m)]
    zt = min(others) if others else None
    res['zmin'] = zl
    bad = []
    if zt is not None and abs(zl - zt) > 0.01:
        bad.append('it goes down to Z %.3f mm, the through cut to Z %.3f mm' % (zl, zt))
    deep = sorted((min(moves[i][j], moves[i][j + 3]), max(moves[i][j], moves[i][j + 3])) for i in line
                  if max(moves[i][4], moves[i][7]) <= zl + DEEP_MM)
    reach, start, gaps = None, None, 0
    for a, b in deep:
        if reach is None:
            start, reach = a, b
        elif a > reach + JOIN_MM:
            gaps += 1
            reach = max(reach, b)
        else:
            reach = max(reach, b)
    lo, hi = span_mm[0] - r_mm, span_mm[1] + r_mm
    if gaps or start is None or start > lo + JOIN_MM or reach < hi - JOIN_MM:
        bad.append('at full depth it runs from %.1f to %.1f mm, not right across the stock and the bit (%.1f to %.1f)'
                   % (start or 0.0, reach or 0.0, lo, hi))
    # plunges: a feed move straight down (same XY) that ends below the stock top
    down = lambda i: (moves[i][0] == cut_tool and moves[i][1] and moves[i][7] < moves[i][4] - 1e-6
                      and math.hypot(moves[i][5] - moves[i][2], moves[i][6] - moves[i][3]) <= JOIN_MM)
    # one plunge = a run of straight-down feed moves (F plunge to the feed height, then on down) ending below the top
    pl = [moves[i] for i in line if down(i) and moves[i][7] < top - 1e-3 and not (i + 1 < len(moves) and down(i + 1))]
    res['plunges'] = [(m[5], m[6], m[7]) for m in pl]
    inside = [m for m in pl if lo + JOIN_MM < m[j + 3] < hi - JOIN_MM]
    if inside:
        bad.append('%d plunge%s on the stock (first at %s %.1f mm)' % (len(inside), '' if len(inside) == 1 else 's',
                                                                     'Y' if axis == 'x' else 'X', inside[0][j + 3]))
    res['passes'] = len({round(min(moves[i][4], moves[i][7]), 3) for i in line
                         if abs(moves[i][7] - moves[i][4]) < 1e-6 and moves[i][7] < top - 1e-3})
    later = [i for i, m in enumerate(moves) if i > line[0] and cutting(m) and not (m[0] == cut_tool and on(m))]
    if later:
        bad.append('%d cutting move%s come after it (it must be the last cut)' % (len(later), '' if len(later) == 1
                                                                                     else 's'))
    if bad:
        res['ok'] = False
        res['text'].append('! OFFCUT LINE NOT AS PLANNED at %s %.1f mm: %s. Check it in Simulate; run NM Sheet Setup '
                           'again and post again.' % (A, at_mm, '; '.join(bad)))
    else:
        res['text'].append('Offcut line checked: %s %.1f mm, down to Z %.3f mm like the through cut, %d pass%s, '
                           '%d plunge%s all in the air past the stock edge, last cut in the file'
                           % (A, at_mm, zl, res['passes'], '' if res['passes'] == 1 else 'es', len(pl),
                              '' if len(pl) == 1 else 's'))
    return res


def check_splits(prog, cut_tool=None, axis='x', line_mm=0.0, at_mm=(), end_mm=0.0, r_mm=3.175, top_mm=None):
    """The offcut split lines in the posted file (user 12 Dec 2026). axis: the offcut line's axis ('x': the offcut line
    runs along Y at X = line_mm, so the splits run along X at Y = each of at_mm); end_mm: the sheet end the splits run
    out over (along the axis); r_mm: the bit radius; top_mm: the stock top.
    Checks for each split: the cutting tool cuts on it; at its deepest level (= the through cut's) it runs without a break
    from the offcut line to past the sheet end + the bit radius; every plunge below the stock top on it is in the air
    past the sheet end; it is cut BEFORE the offcut line (the leftover is still held while it cuts).
    Returns {'ok', 'lines': [{'at', 'zmin', 'passes', 'plunges'}], 'text'}."""
    res = {'ok': True, 'lines': [], 'text': []}
    if cut_tool is None:
        cut_tool = through_tool(prog)
    k, j = (2, 3) if axis == 'x' else (3, 2)          # index along the offcut line's axis / across it
    moves = prog['moves']
    top = top_mm if top_mm is not None else float('inf')
    A, J = axis.upper(), ('Y' if axis == 'x' else 'X')
    main = [i for i, m in enumerate(moves) if m[0] == cut_tool and m[1] and abs(m[k] - line_mm) <= LINE_MM
            and abs(m[k + 3] - line_mm) <= LINE_MM and min(m[4], m[7]) < top - 1e-3]
    others = [min(m[4], m[7]) for m in moves if m[0] == cut_tool and m[1]
              and not (abs(m[k] - line_mm) <= LINE_MM and abs(m[k + 3] - line_mm) <= LINE_MM)
              and not any(abs(m[j] - a) <= LINE_MM and abs(m[j + 3] - a) <= LINE_MM for a in at_mm)]
    zt = min(others) if others else None
    out_dir = 1.0 if end_mm > line_mm else -1.0      # the sheet end lies on this side of the offcut line
    air = end_mm + out_dir * (r_mm - JOIN_MM)        # a plunge this far out (or more) is clear of the sheet
    lo, hi = sorted((line_mm, end_mm + out_dir * r_mm))
    bad_all = []
    for a in at_mm:
        on = [i for i, m in enumerate(moves) if m[0] == cut_tool and m[1] and abs(m[j] - a) <= LINE_MM
              and abs(m[j + 3] - a) <= LINE_MM]
        info = {'at': a, 'zmin': None, 'passes': 0, 'plunges': []}
        res['lines'].append(info)
        if not on:
            bad_all.append('no cut at %s %.1f mm' % (J, a))
            continue
        zl = min(min(moves[i][4], moves[i][7]) for i in on)
        info['zmin'] = zl
        bad = []
        if zt is not None and abs(zl - zt) > 0.01:
            bad.append('down to Z %.3f mm, the through cut to Z %.3f mm' % (zl, zt))
        deep = sorted((min(moves[i][k], moves[i][k + 3]), max(moves[i][k], moves[i][k + 3])) for i in on
                      if max(moves[i][4], moves[i][7]) <= zl + DEEP_MM)
        reach, start, gaps = None, None, 0
        for p, q in deep:
            if reach is None:
                start, reach = p, q
            elif p > reach + JOIN_MM:
                gaps += 1
                reach = max(reach, q)
            else:
                reach = max(reach, q)
        if gaps or start is None or start > lo + JOIN_MM or reach < hi - JOIN_MM:
            bad.append('at full depth it runs from %.1f to %.1f mm, not from the offcut line past the sheet end (%.1f '
                       'to %.1f)' % (start or 0.0, reach or 0.0, lo, hi))
        down = lambda i: (moves[i][0] == cut_tool and moves[i][1] and moves[i][7] < moves[i][4] - 1e-6
                          and math.hypot(moves[i][5] - moves[i][2], moves[i][6] - moves[i][3]) <= JOIN_MM)
        pl = [moves[i] for i in on if down(i) and moves[i][7] < top - 1e-3 and not (i + 1 < len(moves) and down(i + 1))]
        info['plunges'] = [(m[5], m[6], m[7]) for m in pl]
        inside = [m for m in pl if (m[k + 3] - air) * out_dir < 0]
        if inside:
            bad.append('%d plunge%s on the sheet (first at %s %.1f mm)' % (len(inside), '' if len(inside) == 1 else 's',
                                                                         A, inside[0][k + 3]))
        info['passes'] = len({round(min(moves[i][4], moves[i][7]), 3) for i in on
                              if abs(moves[i][7] - moves[i][4]) < 1e-6 and moves[i][7] < top - 1e-3})
        if main and max(on) > main[0]:
            bad.append('it is cut after the offcut line has started (the pieces would be loose)')
        if bad:
            bad_all.append('%s %.1f mm: %s' % (J, a, '; '.join(bad)))
    if bad_all:
        res['ok'] = False
        res['text'].append('! OFFCUT SPLITS NOT AS PLANNED: %s. Check them in Simulate; run NM Sheet Setup again and '
                           'post again.' % ' | '.join(bad_all))
    else:
        res['text'].append('Offcut splits checked: %d line%s at %s %s mm, from the offcut line past the sheet end, as deep '
                           'as the through cut, every plunge in the air, all cut before the offcut line'
                           % (len(at_mm), '' if len(at_mm) == 1 else 's', J,
                              ', '.join('%.1f' % a for a in at_mm)))
    return res


# ------------------------------------------------------------------------------------------------- datum, floor, envelope
# 21 Dec 2026 (Fable review): what makes a file that reads fine but cuts wrong on the machine. NM Sheet Setup's
# read-back and the "Check G-code" command / checks/check_posted.py all use these (full_check), so there is one
# implementation. Z0 = the spoilboard in every NM file; XY0 = the front-left corner of the stock; G54; inch on the Avid.
FLOOR_MM = 0.05         # no feed move below Z0 (the spoilboard) by more than this: it would cut the spoilboard
REACH_MM = 0.05         # a board's (or hole's) last lap reaches Z0 within this, else it does not cut free
AIR_MM = 3.5            # the offcut line and its splits run out past the stock edge + the bit radius by NM's 3 mm
                        # (nm_sheet.OFFCUT_AIR) on purpose, to plunge in the air: up to this is a planned air end
EDGE_MM = 0.05          # envelope: a cut more than this past the stock + the bit radius is outside the stock
LONG_LINE = 120         # a line longer than this is a warning (Mach4 refused a 526-character line on 12 Dec 2026)
EXPECT = 'spoilboard'   # the Z datum NM jobs use
_GWORD = re.compile(r'G\s*0*(\d+(?:\.\d+)?)')
_EXPR = re.compile(r'#\s*\d+\s*[-+*/]|[-+*/=]\s*-?\s*#\s*\d+\s*[-+*/]|[A-Z]\s*-\s*#')
_AXIS = re.compile(r'[XYZ]\s*[-+.\d#\[]')


def scan(text):
    """The file as Mach4 reads it, line by line (no motion): {'g20', 'g21': [line numbers], 'wcs': {'G54': [lines]},
    'g91': [lines with G91], 'g91_moves': [lines that move X / Y / Z while G91 is on (not G28 / G30 / G53 lines)],
    'nested': [lines with a "(" inside a comment] (Mach4 stops: "Nested comment found", 12 Dec 2026), 'unclosed':
    [a "(" never closed on its line], 'stray': [a ")" with no "("], 'brackets': [unbalanced [ ] outside comments],
    'expr': [a # expression outside [ ], e.g. Y-#102 or #110=#100+0.5], 'long': [lines over LONG_LINE], 'head': the
    first 40 comment texts, 'n': lines}. [ ] inside a comment are fine (NM's own header has them; Mach4 ran it)."""
    out = {'g20': [], 'g21': [], 'wcs': {}, 'g91': [], 'g91_moves': [], 'nested': [], 'unclosed': [], 'stray': [],
           'brackets': [], 'expr': [], 'long': [], 'head': [], 'n': 0}
    inc = False
    for ln, line in enumerate(text.splitlines(), 1):
        out['n'] = ln
        if len(line) > LONG_LINE:
            out['long'].append(ln)
        depth, code, com = 0, [], []
        for ch in line:
            if depth == 0 and ch == ';':
                break                            # the rest of the line is a comment
            if ch == '(':
                if depth and (not out['nested'] or out['nested'][-1] != ln):
                    out['nested'].append(ln)
                depth += 1
                if depth == 1:
                    com.append('')
                continue
            if ch == ')':
                if depth == 0:
                    if not out['stray'] or out['stray'][-1] != ln:
                        out['stray'].append(ln)
                else:
                    depth -= 1
                continue
            if depth:
                com[-1] += ch
            else:
                code.append(ch)
        if depth:
            out['unclosed'].append(ln)
        if len(out['head']) < 40:
            out['head'] += [c.strip() for c in com if c.strip()][:40 - len(out['head'])]
        code = ''.join(code).upper().strip()
        if not code or code.startswith('%'):
            continue
        d, ok = 0, True
        for ch in code:
            d += (ch == '[') - (ch == ']')
            ok = ok and d >= 0
        if d or not ok:
            out['brackets'].append(ln)
        bare = code
        for _ in range(6):                       # [ ] may nest: strip the innermost first
            bare = re.sub(r'\[[^\[\]]*\]', ' ', bare)
        if '#' in bare and _EXPR.search(bare):
            out['expr'].append(ln)
        gs = [float(v) for v in _GWORD.findall(bare)]
        for g in gs:
            if g == 20:
                out['g20'].append(ln)
            elif g == 21:
                out['g21'].append(ln)
            elif 54 <= g <= 59.9 and (g == int(g) or abs(g - 54.1) < 1e-6):
                out['wcs'].setdefault('G%g' % g, []).append(ln)
            elif g == 90:
                inc = False
            elif g == 91:
                inc = True
                out['g91'].append(ln)
        if inc and _AXIS.search(re.sub(r'[GMTSFHDNOP]\s*[-+]?[\d.]+', ' ', bare)) and not any(g in (28, 30, 53)
                                                                                           for g in gs):
            out['g91_moves'].append(ln)
    return out


def _where(prog, idx, n=6):
    """'line 23, 24, 25 ...' of the moves idx (with the file name when the program is more than one file)."""
    lines, fix, paths = prog.get('lines') or [], prog.get('fileix') or [], prog.get('paths') or []
    seen = []
    for i in idx:
        if i < len(lines):
            k = (fix[i] if i < len(fix) else 0, lines[i])
            if k not in seen:
                seen.append(k)
    if not seen:
        return ''
    many = len({f for f, _ in seen}) > 1 or len(paths) > 1
    txt = ', '.join(('%s line %d' % (paths[f].rsplit('/', 1)[-1], l) if many and f < len(paths) else '%d' % l)
                    for f, l in seen[:n])
    more = len(seen) - n
    return ('lines ' if not many else '') + txt + (' and %d more' % more if more > 0 else '')


def _num_lines(lns, n=6):
    return ', '.join('%d' % l for l in lns[:n]) + (' and %d more' % (len(lns) - n) if len(lns) > n else '')


def datum(prog, thick_mm=None):
    """The file's Z zero from its deepest feed move: {'kind': 'spoilboard' (deepest ~ Z0: NM's rule) / 'top' (deepest ~
    -thickness: Z0 on the top of the sheet) / 'below' (deeper than Z0 and not -thickness) / 'above' (nothing reaches
    Z0) / 'none' (no feed move), 'deep': deepest Z mm, 'floor': the Z the through cut should reach (0, or -thickness for
    a top-of-stock file), 'top': the stock top Z (None when the thickness is not known), 'says': what the header says
    ('spoilboard' / 'top' / None)}."""
    feed = [m for m in prog['moves'] if m[1]]
    head = ' '.join(t.upper() for _, s in prog.get('scan') or () for t in s['head'])
    says = 'spoilboard' if re.search(r'Z0\s*=\s*SPOILBOARD|Z0\s*=\s*(THE\s+)?STOCK BOTTOM', head) else \
        'top' if re.search(r'Z0\s*=\s*(THE\s+)?(STOCK|SHEET|MATERIAL)\s+TOP|Z0\s*=\s*TOP', head) else None
    if not feed:
        return {'kind': 'none', 'deep': None, 'floor': 0.0, 'top': thick_mm, 'says': says}
    deep = min(min(m[4], m[7]) for m in feed)
    t = thick_mm
    if abs(deep) <= THROUGH_MM:
        kind = 'spoilboard'
    elif t and abs(deep + t) <= THROUGH_MM:
        kind = 'top'
    elif deep < -THROUGH_MM:
        kind = 'below'
    else:
        kind = 'above'
    return {'kind': kind, 'deep': deep, 'floor': -t if kind == 'top' else 0.0,
            'top': (0.0 if kind == 'top' else t) if t else None, 'says': says}


def datum_text(d, thick_mm=None, expect=EXPECT):
    """The datum line (see datum()): "!" when the file zeroes Z on the top of the stock (NM never writes those) or its
    header says one thing and the cut another."""
    t = thick_mm
    if d['kind'] == 'none':
        return 'Z datum: no feed move in the file, nothing to check'
    if d['kind'] == 'spoilboard':
        txt = ('Z0 = SPOILBOARD file: deepest cut Z %.3f mm, %s: zero Z on the spoilboard, not on the sheet'
               % (d['deep'], 'top of the stock Z %s mm' % _gnum(t) if t else 'stock thickness not given'))
        if d['says'] == 'top':
            return '! Z DATUM MIXED UP: the header says Z0 = top of the stock, the cut goes down to Z0 like a spoilboard ' \
                   'file (%s). Check the setup before cutting.' % txt
        return txt
    if d['kind'] == 'top':
        return ('! Z0 = TOP OF THE STOCK file: deepest cut Z %.3f mm = minus the stock thickness (%s mm): zero Z on the '
                'TOP of the sheet. %s Zero Z where the file says (on the sheet) or post it again with Z0 on the '
                'spoilboard.' % (d['deep'], _gnum(t), 'NM Sheet Setup never writes these and this job says spoilboard.'
                                 if expect == 'spoilboard' else ''))
    if d['kind'] == 'below':
        return ('Z datum: deepest cut Z %.3f mm, below Z0 and not minus the stock thickness%s: taken as Z0 = spoilboard '
                '(see the floor check)' % (d['deep'], ' (%s mm)' % _gnum(t) if t else ' (thickness not given)'))
    return ('Z datum: no cut reaches Z0 (deepest Z %.3f mm)%s; NM files zero Z on the spoilboard'
            % (d['deep'], ': no through cut (an engraving-only file?)' if not t or d['deep'] > t / 2 else ''))


def _gnum(v):
    return ('%.2f' % v).rstrip('0').rstrip('.') if v is not None else '?'


def check_floor(prog, floor=0.0):
    """No feed move below floor - FLOOR_MM (the spoilboard). Returns {'ok', 'deep', 'below': [move indices], 'text'}."""
    moves = prog['moves']
    below = [i for i, m in enumerate(moves) if m[1] and min(m[4], m[7]) < floor - FLOOR_MM]
    feed = [min(m[4], m[7]) for m in moves if m[1]]
    res = {'ok': not below, 'deep': min(feed) if feed else None, 'below': below, 'text': []}
    if below:
        dz = min(min(moves[i][4], moves[i][7]) for i in below)
        res['text'].append('! CUTS INTO THE SPOILBOARD: %d feed move%s go%s below %s by more than %g mm (deepest Z %.3f '
                           'mm, %.2f mm into it; %s). Do not cut this: check the depths (bottom height "from stock bottom" '
                           '0) and post again.' % (len(below), '' if len(below) == 1 else 's', 'es' if len(below) == 1
                                                   else '', 'Z0 (the spoilboard)' if floor == 0 else
                                                   'the stock bottom (Z %s mm)' % _gnum(floor), FLOOR_MM, dz, floor - dz,
                                                   _where(prog, below)))
    elif feed:
        res['text'].append('Floor checked: no cut below %s (deepest Z %.3f mm)' % (
            'Z0 = the spoilboard' if floor == 0 else 'the stock bottom (Z %s mm)' % _gnum(floor), res['deep']))
    return res


def contours(prog, tools=None, ops=None):
    """Closed contours in the file: each run of continuous feed moves of one tool (in operations `ops`, indices into
    prog['ops'], None = any; tools None = any), its loop at the run's own deepest level (cut_runs' rule per run).
    Straight runs (an offcut line, a split) and moves on the spot are not contours. One loop cut in several passes
    gives one entry per run: same_loop() tells them apart. [{'pts', 'box', 'z': its deepest Z, 'idx': [move
    indices], 'tool'}]."""
    moves = prog['moves']
    opix = prog.get('opix') or [-1] * len(moves)
    runs, cur = [], []
    for i, m in enumerate(moves):
        ok = m[1] and (tools is None or m[0] in tools) and (ops is None or opix[i] in ops)
        if not ok:
            if cur:
                runs.append(cur)
            cur = []
            continue
        if cur:
            p = moves[cur[-1]]
            if p[0] != m[0] or math.hypot(m[2] - p[5], m[3] - p[6]) > JOIN_MM:
                runs.append(cur)
                cur = []
        cur.append(i)
    if cur:
        runs.append(cur)
    out = []
    for r in runs:
        z = min(min(moves[i][4], moves[i][7]) for i in r)
        deep = [i for i in r if min(moves[i][4], moves[i][7]) <= z + DEEP_MM]
        part = [i for i in r if deep[0] <= i <= deep[-1]]
        pts = [(moves[part[0]][2], moves[part[0]][3])]
        for i in part:
            m = moves[i]
            if math.hypot(m[5] - pts[-1][0], m[6] - pts[-1][1]) > 1e-6:
                pts.append((m[5], m[6]))
        if len(pts) < 3 or _straight(pts):
            continue
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        box = (min(xs), min(ys), max(xs), max(ys))
        if box[2] - box[0] < 10 * JOIN_MM and box[3] - box[1] < 10 * JOIN_MM:
            continue                             # a plunge or a ramp on the spot
        out.append({'pts': pts, 'box': box, 'z': z, 'idx': list(r), 'tool': moves[r[0]][0]})
    return out


SAME_MM = 1.5           # two laps follow the same loop when (nearly) all of one lies within this of the other
SAME_FRAC = 0.85        # ... this share of its length (a tab over the contour start leaves a stretch out)


def same_loop(a, b):
    """Does contour a (contours()) follow contour b's loop: SAME_FRAC of a's length within SAME_MM of b's path (b's
    _Loop cached on it)? One loop's passes and laps are the same loop; a groove inside a board is not."""
    ba, bb = a['box'], b['box']
    if ba[0] > bb[2] + 5 or bb[0] > ba[2] + 5 or ba[1] > bb[3] + 5 or bb[1] > ba[3] + 5:
        return False
    lp = b.get('_loop')
    if lp is None:
        lp = b['_loop'] = _Loop(b['pts'])
    near = tot = 0.0
    pts = a['pts']
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        L = math.hypot(x1 - x0, y1 - y0)
        n = max(1, int(math.ceil(L / 5.0)))
        for k in range(n):
            t = (k + 0.5) / n
            tot += L / n
            if lp.dist(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, SAME_MM + 0.1) <= SAME_MM:
                near += L / n
    return tot > 0 and near >= SAME_FRAC * tot


def _cluster(cs):
    """Contours grouped by loop (same_loop either way); each group as its deepest member, with all moves in 'idx'."""
    reps = []
    for c in sorted(cs, key=lambda c: c['z']):
        r = next((r for r in reps if same_loop(c, r) or same_loop(r, c)), None)
        if r is None:
            reps.append(dict(c, idx=list(c['idx'])))
        else:
            r['idx'] += c['idx']
    return reps


def check_through(prog, floor=0.0, cut_tool=None, thick_mm=None):
    """Every board outline (and hole) of the through cut reaches the floor (Z0) within REACH_MM on its last lap. The
    through cut = the operations whose name has THROUGH CUT (any tool; Fusion writes the names); a file without
    operation names: the through tool's outer contours that go down past three quarters of the stock (or to 3 mm), so
    grooves are never taken for boards. A lap above the floor is fine when a deeper lap follows the same loop (the
    passes before the last). Returns {'ok', 'boards', 'holes', 'short': [{'box', 'z', 'hole', 'idx'}], 'text'}."""
    res = {'ok': True, 'boards': 0, 'holes': 0, 'short': [], 'text': []}
    ops = {i for i, o in enumerate(prog.get('ops') or ()) if 'THROUGH CUT' in o['name'].upper()}
    named = bool(ops)
    if named:
        cs = contours(prog, None, ops)
    else:
        if cut_tool is None:
            cut_tool = through_tool(prog)
        if cut_tool is None:
            res['text'].append('Through cut: none in the file (no contour reaches Z0, no "Through cut" operation)')
            return res
        lim = floor + (thick_mm / 4.0 if thick_mm else 3.0)
        cs = [c for c in contours(prog, {cut_tool}) if c['z'] <= lim]
    if not cs:
        if named:
            res['ok'] = False
            res['text'].append('! BOARDS NOT CUT FREE: the "Through cut" operations make no closed contour in the file')
        else:
            res['text'].append('Through cut: no closed contour found')
        return res
    deep = _cluster([c for c in cs if c['z'] <= floor + REACH_MM])
    high = [c for c in cs if c['z'] > floor + REACH_MM and not any(same_loop(c, d) for d in deep)]
    reps = deep + _cluster(high)
    outer = outer_flags([_Loop(r['pts']) for r in reps])
    if not named:                                # by hand: only outlines (a groove pocket lies inside its board)
        reps = [r for r, o in zip(reps, outer) if o]
        outer = [True] * len(reps)
    res['boards'] = sum(1 for o in outer if o)
    res['holes'] = len(reps) - res['boards']
    for r, o in zip(reps, outer):
        if r['z'] > floor + REACH_MM:
            res['short'].append({'box': r['box'], 'z': r['z'], 'hole': not o, 'idx': r['idx']})
    sb = [s for s in res['short'] if not s['hole']]
    sh = [s for s in res['short'] if s['hole']]
    zt = 'Z0' if floor == 0 else 'the stock bottom (Z %s mm)' % _gnum(floor)
    desc = lambda s: '%s at X %.0f Y %.0f mm (about %.0f x %.0f mm): last lap Z %.3f mm, %s' % (
        'hole' if s['hole'] else 'board', s['box'][0], s['box'][1], s['box'][2] - s['box'][0],
        s['box'][3] - s['box'][1], s['z'], _where(prog, sorted(s['idx'])[:1], 1))
    if sb:
        res['ok'] = False
        res['text'].append('! BOARD%s NOT CUT FREE: %d of %d board outlines stop above %s by more than %g mm (%s). %s '
                           'JOINED TO THE SHEET: check the through cut\'s bottom height (from stock bottom, 0) and post '
                           'again.' % ('S' if len(sb) > 1 else '', len(sb), res['boards'], zt, REACH_MM,
                                       '; '.join(desc(s) for s in sb[:4]) + ('; ...' if len(sb) > 4 else ''),
                                       'THEY STAY' if len(sb) > 1 else 'IT STAYS'))
    if sh:
        res['ok'] = False
        res['text'].append('! HOLE%s NOT CUT FREE: %d of %d holes and cut-outs stop above %s by more than %g mm (%s): '
                           'the slug stays in. Check the depths and post again.' % (
                               'S' if len(sh) > 1 else '', len(sh), res['holes'], zt, REACH_MM,
                               '; '.join(desc(s) for s in sh[:4]) + ('; ...' if len(sh) > 4 else '')))
    if not res['short']:
        res['text'].append('Through cut checked: all %d board outline%s%s reach %s on the last lap' % (
            res['boards'], '' if res['boards'] == 1 else 's',
            ' and %d hole%s' % (res['holes'], '' if res['holes'] == 1 else 's') if res['holes'] else '', zt))
    return res


def check_envelope(prog, stock_mm=None, bit_mm=None, top_mm=None, cut_tool=None):
    """XY envelope (stock_mm = (W, L), the stock from XY0 = its front-left corner): no cut (a feed move below the stock
    top) more than EDGE_MM past the stock + the bit radius, except the offcut line's and splits' planned air ends: a
    straight move square to the edge it runs out over (or a plunge / lift), at most AIR_MM past it (the 17:39 / 18:01
    horseDryerStand files: X -6.2 ... 1225.4 mm on a 1219.2 mm stock with a 1/4" bit). Returns {'ok', 'out': [(move,
    mm past)], 'air': [(move, mm past)], 'text'}."""
    res = {'ok': True, 'out': [], 'air': [], 'text': []}
    if not stock_mm:
        res['text'].append('Envelope: stock size not given, not checked')
        return res
    W, L = stock_mm
    if bit_mm is None:
        t = cut_tool if cut_tool is not None else through_tool(prog)
        bit_mm = (prog['tools'].get(t) or {}).get('dia') or 6.35
    r = bit_mm / 2.0
    top = top_mm if top_mm is not None else float('inf')
    for i, m in enumerate(prog['moves']):
        if not m[1] or min(m[4], m[7]) >= top - 1e-3:
            continue
        ends = []
        for x, y in ((m[2], m[3]), (m[5], m[6])):
            ends.append((max(-r - x, x - W - r, 0.0), max(-r - y, y - L - r, 0.0)))
        far = max(max(dx, dy) for dx, dy in ends)
        if far <= EDGE_MM:
            continue
        mx, my = abs(m[5] - m[2]), abs(m[6] - m[3])
        vert = mx <= JOIN_MM and my <= JOIN_MM
        ok = far <= AIR_MM
        for dx, dy in ends:
            if dx > EDGE_MM and dy > EDGE_MM:
                ok = False                      # past a corner: never an air end
            elif dx > EDGE_MM and not (vert or my <= LINE_MM):
                ok = False                      # past the left / right edge: only a cut along X runs out there
            elif dy > EDGE_MM and not (vert or mx <= LINE_MM):
                ok = False
        (res['air'] if ok else res['out']).append((i, far))
    size = '%s x %s mm' % (_gnum(W), _gnum(L))
    if res['out']:
        res['ok'] = False
        i0, f0 = max(res['out'], key=lambda q: q[1])
        m = prog['moves'][res['out'][0][0]]
        res['text'].append('! CUTS OUTSIDE THE STOCK: %d feed move%s go past the stock %s + the bit radius %s mm, by up '
                           'to %.1f mm (first at X %.1f Y %.1f mm, %s). The layout does not fit this stock, or XY0 is '
                           'not its front-left corner: check the stock size and the setup\'s origin.' % (
                               len(res['out']), '' if len(res['out']) == 1 else 's', size, _gnum(r), f0, m[5], m[6],
                               _where(prog, [q[0] for q in res['out']], 3)))
    else:
        res['text'].append('Envelope checked: every cut inside the stock %s + the bit radius %s mm%s' % (
            size, _gnum(r), '; %d move%s of the offcut line / splits run out past the edge into the air by up to %.1f '
                            'mm, as planned' % (len(res['air']), '' if len(res['air']) == 1 else 's',
                                                max(f for _, f in res['air'])) if res['air'] else ''))
    return res


def check_units(prog, units=None, wcs='G54'):
    """G20 / G21 present, one of them, and as the post was set (units 'in' / 'mm' / None = not known); the work offset
    (wcs, e.g. 'G54') present and no other; G91 (incremental) only where nothing moves in it. Per file. Returns
    {'ok', 'text'}."""
    res = {'ok': True, 'text': []}
    scans = prog.get('scan') or []
    many = len(scans) > 1
    name = lambda p: (' in %s' % p.rsplit('/', 1)[-1]) if many and p else ''
    for p, s in scans:
        u20, u21 = s['g20'], s['g21']
        if not u20 and not u21:
            res['ok'] = False
            res['text'].append('! NO UNITS (G20 / G21)%s: Mach4 runs it in whatever units it was last left in. Post '
                               'it again (the Avid post writes G20 for inch).' % name(p))
        elif u20 and u21:
            res['ok'] = False
            res['text'].append('! MIXED UNITS%s: G20 (inch) at line %s and G21 (mm) at line %s. Do not cut this.'
                               % (name(p), _num_lines(u20, 3), _num_lines(u21, 3)))
        else:
            got = 'in' if u20 else 'mm'
            word = 'G20 (inch)' if u20 else 'G21 (mm)'
            if units and units != got:
                res['ok'] = False
                res['text'].append('! UNITS NOT AS POSTED%s: the file says %s at line %d, the post was set to %s. Post '
                                   'it again.' % (name(p), word, (u20 or u21)[0], 'inch' if units == 'in' else 'mm'))
            else:
                res['text'].append('Units checked%s: %s at line %d%s' % (name(p), word, (u20 or u21)[0],
                                                                       ', as the post was set' if units else ''))
        w = s['wcs']
        if not w:
            res['ok'] = False
            res['text'].append('! NO WORK OFFSET (%s)%s: Mach4 runs it in whichever offset is active. Post it again '
                               'with work offset 1 (G54).' % (wcs, name(p)))
        elif set(w) != {wcs}:
            res['ok'] = False
            others = sorted(k for k in w if k != wcs)
            res['text'].append('! WORK OFFSET %s%s (line %s), NOT %s: Mach4 keeps a separate zero per offset (the 20 Nov '
                               '2026 spoilboard dive was G56). Zero that offset, or post again with %s.' % (
                                   ' / '.join(others), name(p), _num_lines(w[others[0]], 3), wcs, wcs))
        else:
            res['text'].append('Work offset checked%s: %s at line %s' % (name(p), wcs, _num_lines(w[wcs], 3)))
        if s['g91_moves']:
            res['ok'] = False
            res['text'].append('! INCREMENTAL MOVES (G91)%s: lines %s move while G91 is on: every NM / Fusion check '
                               'reads them as absolute. Do not cut this without reading those lines.'
                               % (name(p), _num_lines(s['g91_moves'])))
        elif s['g91']:
            res['text'].append('warning: G91 (incremental) at line %s%s; nothing moves in it before G90'
                               % (_num_lines(s['g91'], 3), name(p)))
    return res


def lint(prog):
    """Mach4 lint (the user's rule, 12 Dec 2026: every G-code before it is handed over): no nested, unclosed or stray
    comment brackets, [ ] balanced outside comments, no # expression outside [ ]. Long lines: a warning. Returns
    {'ok', 'text'}."""
    res = {'ok': True, 'text': []}
    scans = prog.get('scan') or []
    many = len(scans) > 1
    for p, s in scans:
        nm_ = (' in %s' % p.rsplit('/', 1)[-1]) if many and p else ''
        bad = []
        if s['nested']:
            bad.append('a "(" inside a comment at line %s (Mach4: "Nested comment found")' % _num_lines(s['nested']))
        if s['unclosed']:
            bad.append('a comment not closed at line %s' % _num_lines(s['unclosed']))
        if s['stray']:
            bad.append('a ")" with no "(" at line %s' % _num_lines(s['stray']))
        if s['brackets']:
            bad.append('[ ] not balanced at line %s' % _num_lines(s['brackets']))
        if s['expr']:
            bad.append('a # expression outside [ ] at line %s (Mach4 wants Y[-#102], #110=[#100+0.5])'
                       % _num_lines(s['expr']))
        if bad:
            res['ok'] = False
            res['text'].append('! MACH4 WILL STOP%s: %s. Fix those lines (or post again) before loading it.'
                               % (nm_, '; '.join(bad)))
        else:
            res['text'].append('Mach4 lint OK%s: comment brackets balanced and not nested, no # expression outside '
                               '[ ] (%d lines)' % (nm_, s['n']))
        if s['long']:
            res['text'].append('warning: %d line%s longer than %d characters%s (line %s; Mach4 refused a 526-character '
                               'line on 12 Dec 2026)' % (len(s['long']), '' if len(s['long']) == 1 else 's', LONG_LINE,
                                                         nm_, _num_lines(s['long'], 3)))
    return res


def check_basics(prog, thick_mm=None, stock_mm=None, bit_mm=None, units=None, wcs='G54', cut_tool=None,
                 expect=EXPECT):
    """Datum, floor, through cut reaches Z0, XY envelope, units / work offset / G91, Mach4 lint (21 Dec 2026), in that
    order. thick_mm: the stock thickness (the model's; Z0 = spoilboard, so the stock top = it); stock_mm: (W, L) from
    XY0 = the stock's front-left corner, None = not known; bit_mm: the through-cut bit (None: from the file's header);
    units: 'in' / 'mm' as the post was set (None = either). Returns {'ok', 'datum', 'text'}."""
    d = datum(prog, thick_mm)
    text = [datum_text(d, thick_mm, expect)]
    ok = not text[0].startswith('!')
    for r in (check_floor(prog, d['floor']), check_through(prog, d['floor'], cut_tool, thick_mm),
              check_envelope(prog, stock_mm, bit_mm, d['top'], cut_tool), check_units(prog, units, wcs), lint(prog)):
        ok &= r['ok']
        text += r['text']
    return {'ok': ok, 'datum': d, 'text': text}


# ------------------------------------------------------------------------------------------------- tool comments
TRIM_NOTE = '(tool notes trimmed by NM; full notes in the tool library)'


def trim_tool_comments(text):
    """The Avid post prints the tool's whole library comment (7 lines of dated history for T2) after every "Tn M6"
    (21 Dec 2026, Fable item 11). Keeps the first comment line after each M6 and puts TRIM_NOTE in place of the rest of
    that comment block (a block of one line is left as it is). Returns (new text, number of lines taken out)."""
    lines = text.split('\n')
    out, i, cut = [], 0, 0
    while i < len(lines):
        ln = lines[i]
        out.append(ln)
        i += 1
        if not _M6.search(_code(ln)):
            continue
        j = i
        while j < len(lines):
            s = lines[j].strip()
            if not (s.startswith('(') and s.endswith(')') and not _code(lines[j])):
                break
            j += 1
        if j - i >= 2:
            out.append(lines[i])
            out.append(TRIM_NOTE)
            cut += j - i - 2
            i = j
    return '\n'.join(out), cut


# ------------------------------------------------------------------------------------------------- one full report
def _norm_desc(t):
    """A tool description reduced to its words, for comparing the library's text with Fusion's header (upper case, ' IN'
    for the inch mark, no punctuation, nothing in brackets)."""
    t = re.sub(r'\[[^\]]*\]|\([^)]*\)', ' ', (t or '').upper().replace('"', ' IN '))
    return re.findall(r'[A-Z0-9/.]+', t.replace('-', ' '))


def same_desc(a, b):
    """Two tool descriptions name the same bit (one's words start the other's)."""
    x, y = _norm_desc(a), _norm_desc(b)
    if not x or not y:
        return True                              # nothing to compare
    n = min(len(x), len(y))
    return x[:n] == y[:n]


def full_check(paths, thick_mm=None, stock_mm=None, bit_mm=None, units=None, wcs='G54', slug_mm=SLUG_MM, order=True,
               top_mm=None, bit_num=None, bit_desc=None, name_depth_mm=0.75, title=None):
    """The whole check of one posted file (or two cut on the same stock) as checks/check_posted.py and NM's "Check
    G-code" command print it (21 Dec 2026: one implementation for both): the tools, datum / floor / through / envelope /
    units / Mach4 lint (check_basics), the bit picked against the file's through-cut tool (number + description), names,
    tabs, cut-outs, cut order. bit_num / bit_desc: the bit you picked (None: from the file). Returns {'ok', 'lines',
    'bad': the "!" lines, 'prog'}; raises when a file cannot be read."""
    prog = read(paths)
    files = [paths] if isinstance(paths, str) else list(paths)
    out = [title or 'NM check of posted G-code',
           '  file%s: %s' % ('s' if len(files) > 1 else '', '  +  '.join(files)),
           '  units: %s; tools that cut: %s' % (prog['units'], ', '.join('T%s' % t for t in tools_used(prog)) or 'none')]
    for t in tools_used(prog):
        d = prog['tools'].get(t)
        out.append('    %s' % tool_text(prog, t) +
                   (' (D=%.3f mm%s)' % (d['dia'], ', taper %g deg (half angle)' % d['taper'] if d['taper'] else '')
                    if d else ' (no tool line in the header)'))
        nt = prog['nmtool'].get(t)
        if nt:
            out.append('      NM tool line: D=%g in%s' % (nt['d_in'], ', up-cut tip %g in' % nt['upcut_in']
                                                         if nt['upcut_in'] is not None else ', no up-cut tip'))
    if not prog['m6']:
        out.append('  no M6 in the file: each T word taken as the tool change')
    cut = through_tool(prog)
    ok = True
    if bit_num is not None:
        if cut is not None and cut != bit_num:
            ok = False
            out.append('  ! THROUGH-CUT TOOL NOT THE BIT PICKED: the file cuts through with %s; you picked T%s: %s. '
                       'Check the bit in the collet and the tool numbers before cutting.' % (tool_text(prog, cut),
                                                                                           bit_num, bit_desc or '?'))
        elif bit_num in tools_used(prog) and bit_desc and prog['desc'].get(bit_num) and \
                not same_desc(prog['desc'][bit_num], bit_desc):
            ok = False
            out.append('  ! TOOL NUMBER AND DESCRIPTION DISAGREE: T%s in the file is "%s", the library\'s T%s is "%s". '
                       'Stop and check which bit this is.' % (bit_num, prog['desc'][bit_num], bit_num, bit_desc))
        cut = bit_num if bit_num in tools_used(prog) else cut
        if bit_mm is None:
            bit_mm = (prog['tools'].get(bit_num) or {}).get('dia')
    out.append('  through cut: %s' % (tool_text(prog, cut) if cut is not None else 'none (no tool goes down to Z0)'))
    thick = thick_mm if thick_mm is not None else top_mm
    b = check_basics(prog, thick, stock_mm, bit_mm, units, wcs, cut)
    ok &= b['ok']
    out += ['  ' + t for t in b['text']]
    top = b['datum']['top']
    engs = [t for t in tools_used(prog) if t != cut]
    if engs:
        ops = [o for o in prog.get('ops', ()) if o['tools']]
        plain = set().union(*[o['tools'] for o in ops if any(k in o['name'].upper() for k in CUT_OPS)] or [set()])
        other = set().union(*[o['tools'] for o in ops if not any(k in o['name'].upper() for k in CUT_OPS)] or [set()])
        engs = [t for t in engs if not (t in plain and t not in other)]
    if engs:
        if top is None:
            low = min(min(m[4], m[7]) for m in prog['moves'] if m[1] and m[0] in engs)
            top = low + name_depth_mm
            out.append('  stock top taken as %.2f mm (engraving bottom + %g mm); give the thickness for the exact V '
                       'width' % (top, name_depth_mm))
        res = check(prog, top, cut_tool=cut, cut_dia_mm=bit_mm)
        ok &= res['ok']
        out += ['  ' + t for t in res['text']]
        first = {}
        for x in res['bad']:
            first.setdefault(x['name'], x)
        for k in sorted(first):
            x = first[k]
            out.append('    name %d (stroke %d): %s at X %.1f Y %.1f mm' % (k + 1, x['piece'] + 1, x['why'], x['at'][0],
                                                                         x['at'][1]))
    else:
        out.append('  Names check: no engraving in the file%s, nothing to check' % ('s' if len(files) > 1 else ''))
    tr = check_tabs(prog, cut_tool=cut, cut_dia_mm=bit_mm)
    ok &= tr['ok']
    out += ['  ' + t for t in tr['text']]
    for x in tr['boards']:
        out.append('    %s: %s tab lift%s on the last lap%s' % (
            x['name'], x['lifts'], '' if x['lifts'] == 1 else 's', '' if x['want'] is None else ' (rule: %d)' % x['want']))
    sr = check_slugs(prog, cut_tool=cut, min_mm=slug_mm, cut_dia_mm=bit_mm)
    ok &= sr['ok']
    out += ['  ' + t for t in sr['text']]
    for x in sr['slugs']:
        out.append('    %s: %d tab lift%s%s' % (x['name'], x['lifts'], '' if x['lifts'] == 1 else 's',
                                                '' if not x['held'] else ' (%s)' % x['held']))
    if order:
        orr = check_order(prog, cut_tool=cut)
        ok &= orr['ok']
        out += ['  ' + t for t in orr['text']]
    tc = check_tools(prog, None)
    out += ['  ' + t for t in tc['text'] if t.startswith('!')]
    ok &= tc['ok']
    out.append('OK' if ok else '! Look at the lines starting with "!" before cutting')
    return {'ok': ok, 'lines': out, 'bad': [t.strip() for t in out if t.strip().startswith('!')], 'prog': prog}


def thickness_hint(prog):
    """The stock thickness the file's NM header names ("NM Sheet Setup: NM job 12 mm ..."), in mm, or None."""
    for _, s in prog.get('scan') or ():
        for t in s['head']:
            m = re.search(r'NM SHEET SETUP:.*?(\d+(?:\.\d+)?)\s*MM\b', t.upper())
            if m:
                return float(m.group(1))
    return None
