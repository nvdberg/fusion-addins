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

_WORD = re.compile(r'([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))')
_TOOL = re.compile(r'\bT(\d+)\s+D=([-+]?\d*\.?\d+)(?:.*?\bTAPER=([-+]?\d*\.?\d+)\s*DEG)?')
_M6 = re.compile(r'(?<![A-Z0-9.])M0*6(?![0-9.])')


# ------------------------------------------------------------------------------------------------- reading
def _code(line):
    return re.sub(r'\([^)]*\)', ' ', line.upper()).split(';')[0].strip()


def parse(text):
    """G-code text -> {'moves': [(tool, feed, x0, y0, z0, x1, y1, z1)] in mm (feed False = G0 rapid; arcs in G17 are
    followed in short chords, a G2 / G3 with only I / J a full circle; ramp arcs in G18 / G19 as straight lines),
    'tools': {number: {'dia': mm, 'taper': deg or None}} from the header lines, 'units': 'in' / 'mm',
    'm6': the file changes tools with M6}.
    Tool change: on M6 when the file has any (a bare T is then the next tool being preloaded); without any M6 (the
    Avid post with "Use M6" off writes "T51" alone) a bare T is the change."""
    lines = text.splitlines()
    m6 = any(_M6.search(_code(l)) for l in lines)
    k = None
    tools_raw = {}
    st = {'x': 0.0, 'y': 0.0, 'z': None, 'g': 0, 'plane': 17, 'abs': True, 'ijabs': False}
    tool, nxt = None, None
    raw = []                                     # moves in file units
    for line in lines:
        for c in re.findall(r'\(([^)]*)\)', line.upper()):
            m = _TOOL.search(c)
            if m and int(m.group(1)) not in tools_raw:
                tools_raw[int(m.group(1))] = (float(m.group(2)), float(m.group(3)) if m.group(3) else None)
        code = _code(line)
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
            raw.append((tool, True, x0, y0, z0, x1, y1, z1, (cx, cy, r, a0, a1)))
        else:
            raw.append((tool, g != 0, x0, y0, z0, x1, y1, z1, None))
        st['x'], st['y'], st['z'] = x1, y1, z1
    f = 25.4 if k == 'in' else 1.0
    step = ARC_STEP_MM / f
    moves = []
    for t, feed, x0, y0, z0, x1, y1, z1, arc in raw:
        if z0 is None or z1 is None:
            continue
        if arc:
            cx, cy, r, a0, a1 = arc
            n = max(1, int(math.ceil(abs(a1 - a0) * r / step)))
            px, py, pz = x0, y0, z0
            for i in range(1, n + 1):
                a = a0 + (a1 - a0) * i / n
                qx, qy = (cx + r * math.cos(a), cy + r * math.sin(a)) if i < n else (x1, y1)
                qz = z0 + (z1 - z0) * i / n
                moves.append((t, True, px * f, py * f, pz * f, qx * f, qy * f, qz * f))
                px, py, pz = qx, qy, qz
        else:
            moves.append((t, feed, x0 * f, y0 * f, z0 * f, x1 * f, y1 * f, z1 * f))
    tools = {n: {'dia': d * f, 'taper': a} for n, (d, a) in tools_raw.items()}
    return {'moves': moves, 'tools': tools, 'units': k or 'mm', 'm6': m6}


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
    prog = {'moves': [], 'tools': {}, 'units': None, 'm6': False}
    for p in paths:
        with open(p) as f:
            q = parse(f.read())
        prog['moves'] += q['moves']
        prog['units'] = prog['units'] or q['units']
        prog['m6'] = prog['m6'] or q['m6']
        for k, v in q['tools'].items():
            prog['tools'].setdefault(k, v)
    return prog


def tools_used(prog):
    return sorted({m[0] for m in prog['moves'] if m[1] and m[0] is not None})


def through_tool(prog):
    """The tool that goes deepest, when it goes through (to Z0 or below); None when none does."""
    low = [(min(min(m[4], m[7]) for m in prog['moves'] if m[0] == t and m[1]), t) for t in tools_used(prog)]
    return min(low)[1] if low and min(low)[0] <= THROUGH_MM else None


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
    engs = [eng_tool] if eng_tool is not None else [t for t in used if t != cut_tool]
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


def check_tabs(prog, cut_tool=None, planned=None, origin=(0.0, 0.0), cut_dia_mm=None):
    """Tab lifts per board (outer through-cut loop) on its last lap.
    planned: NM Sheet Setup's plan [{'name', 'pt': (x, y) a point on the board's edge, model mm, 'tabs': n}]; each
    board is found by the loop round its point (minus `origin`, the setup's XY zero in model mm); pt None (its outline
    could not be read, so it got no tabs): one of the boards left over, which must then show none. None (a file posted
    by hand): every board is held to the tab rule for its size (the loop's box less the bit).
    Returns {'ok', 'boards': [{'name', 'lifts', 'want', 'box'}], 'text'}."""
    res = {'ok': True, 'boards': [], 'text': []}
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
                    rows.append({'name': b['name'], 'lifts': runs[i]['lifts'], 'want': 0, 'box': lp.box})
                    continue
                rows.append({'name': 'loop at X %.0f Y %.0f' % lp.box[:2], 'lifts': runs[i]['lifts'], 'want': None,
                             'box': lp.box})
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
                         'lifts': runs[i]['lifts'], 'want': want, 'box': lp.box})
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
