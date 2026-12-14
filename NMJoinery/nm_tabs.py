"""
Smart holding tabs for the through cut of NM Sheet Setup: where on a board's outline the tabs go.

Pure geometry in mm, no Fusion import, so it can be tested offline. nm_sheet.py feeds it the board's bottom outline
(the outer loop of its bottom face: straight edges exactly, arcs / splines as short polylines) and puts a sketch point
at every spot it returns; Fusion's contour then gets exactly those tabs (manual tabs, no distance tabs).

The rules (approved by the user, 7 Dec 2026):
- Tabs only on straight runs of the OUTER outline that lie on an outer side line (the sides of its box), at least one
  bit diameter + half a tab away from the ends of the run (corners, finger walls). Never on curves, never in finger
  notches (their floors are not on a side line), never on holes (only the outer loop is used).
- A short run on a side line is a finger tip: one tab, in the middle of the tip.
- How many: max(2, ceil(box perimeter / PER_TAB_MM)); a narrow part (short side < NARROW_MM) gets at least one every
  NARROW_GAP_MM along each long side. Shared over the 4 sides by their length; both long sides always get at least
  one (opposite sides hold it, so it cannot pivot on one tab); short sides give theirs up first.
- A side with no room: its tab goes to the opposite side, then the other sides. Still short (an odd shape with no
  runs on its box sides): any straight outer edge long enough, with outside corners at both ends (so never a notch
  floor or a finger wall). Fewer than the rule: a warning, never silently.
"""
import math

TAB_W_MM = 8.0          # tab length along the cut
TAB_H_MM = 3.2          # tab height (1/8"): holds a small part without rattling, still snaps off cleanly
PER_TAB_MM = 300.0      # one tab per this much of the box perimeter (at least 2)
NARROW_MM = 40.0        # a part narrower than this ...
NARROW_GAP_MM = 200.0   # ... gets a tab at least every this much along each long side
# Tab density (NM Sheet Setup "Density", user 8 Dec 2026): (one tab per this much box perimeter, narrow parts one every
# this much along each long side). Only how many: where they may go stays the same rules.
DENSITY = {'Normal': (PER_TAB_MM, NARROW_GAP_MM), 'More': (200.0, 150.0), 'Most': (150.0, 100.0)}
DENSITIES = ('Normal', 'More', 'Most')
BIT_MM = 6.35           # clearance from the run's ends when the bit's own diameter is not known (1/4")
TIP_MAX_MM = 60.0       # a straight run on a side line shorter than this is a finger tip: one tab in its middle
ON_LINE_MM = 0.05       # a run lies on a side line when both its ends are this close to it
JOIN_MM = 0.01          # outline pieces whose ends meet within this are joined into the loop
STRAIGHT_DEG = 0.5      # straight pieces turning less than this are one run (an edge split in two)
SMOOTH_DEG = 5.0        # a corner turning less than this is a tangent join (a line running into an arc): then the
                        # arc decides: bending outward (a rounded outside corner) is fine, inward (a radiused
                        # cut-out's floor) is not
BEND_DEG = 30.0         # how far along such an arc its bend is followed
SIDES = ('front', 'back', 'left', 'right')       # min Y, max Y, min X, max X (as the board lies on the sheet)
OPPOSITE = {'front': 'back', 'back': 'front', 'left': 'right', 'right': 'left'}


# ------------------------------------------------------------------------------------------------- outline
def _d(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


def chain(pieces, tol=JOIN_MM):
    """Pieces [(kind, [points])] (kind 'L' = straight edge, 'C' = curve as a polyline) in any order and direction
    -> one closed loop, each piece pointing on to the next. Fusion's loop edges are not always in loop order or
    direction, so they are joined by their end points. Raises ValueError when they do not close into one loop."""
    left = [(k, [tuple(p[:2]) for p in pts]) for k, pts in pieces if len(pts) >= 2]
    if not left:
        raise ValueError('empty outline')
    out = [left.pop(0)]
    while left:
        end = out[-1][1][-1]
        for i, (k, pts) in enumerate(left):
            if _d(end, pts[0]) <= tol:
                out.append(left.pop(i))
                break
            if _d(end, pts[-1]) <= tol:
                out.append((k, pts[::-1]))
                left.pop(i)
                break
        else:
            raise ValueError('outline pieces do not join up (gap at %.3f, %.3f)' % end)
    if _d(out[-1][1][-1], out[0][1][0]) > tol:
        raise ValueError('outline is not closed')
    return out


def from_polyline(pts, min_line=1.0):
    """A closed polyline (a tool path read from G-code, say) as pieces: segments of at least min_line mm are
    straight edges, shorter ones (arc samples) curves. Closed with a last segment when its ends differ."""
    pts = [tuple(p[:2]) for p in pts]
    if _d(pts[0], pts[-1]) > 1e-9:
        pts = pts + [pts[0]]
    out = []
    for a, b in zip(pts, pts[1:]):
        if _d(a, b) <= 1e-9:
            continue
        out.append(('L' if _d(a, b) >= min_line else 'C', [a, b]))
    return out


def _area2(loop):
    pts = [p for _, ps in loop for p in ps[:-1]]
    return sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))


def _turn(d1, d2):
    """Signed turn angle (rad) from direction d1 to d2."""
    return math.atan2(d1[0] * d2[1] - d1[1] * d2[0], d1[0] * d2[0] + d1[1] * d2[1])


def _dir(a, b):
    L = _d(a, b) or 1.0
    return ((b[0] - a[0]) / L, (b[1] - a[1]) / L)


def runs(loop):
    """The straight runs of a closed loop (from chain()): [{'a', 'b', 'len', 'ok_a', 'ok_b'}]. Touching straight
    pieces in line are one run. ok_a / ok_b: the corner at that end turns outward (an outside corner), or is a tangent
    join into a curve that bends outward (a rounded outside corner),
    so the run is part of the outer edge there (a notch floor or a finger wall has an inside corner)."""
    sgn = 1.0 if _area2(loop) >= 0 else -1.0     # anticlockwise: outside corners turn left
    segs = []                                     # (kind, a, b) every polyline step, in loop order
    for k, ps in loop:
        for a, b in zip(ps, ps[1:]):
            if _d(a, b) > 1e-9:
                segs.append((k, a, b))
    n = len(segs)
    if n == 0:
        return []
    # start just after a break (a curve step or a real corner), so a run is never split at the loop's seam
    def brk(i):
        k0, a0, b0 = segs[i - 1]
        k1, a1, b1 = segs[i]
        return k0 != 'L' or k1 != 'L' or abs(_turn(_dir(a0, b0), _dir(a1, b1))) > math.radians(STRAIGHT_DEG)
    start = next((i for i in range(n) if brk(i)), None)
    if start is None:
        return []                                 # never happens for a closed loop of straight pieces
    order = segs[start:] + segs[:start]
    out, cur = [], None
    for i, (k, a, b) in enumerate(order):
        if k != 'L':
            if cur:
                out.append(cur)
                cur = None
            continue
        if cur and abs(_turn(_dir(cur['a'], cur['b']), _dir(a, b))) <= math.radians(STRAIGHT_DEG) \
                and _d(cur['b'], a) <= JOIN_MM:
            cur['b'] = b
            cur['last'] = i
        else:
            if cur:
                out.append(cur)
            cur = {'a': a, 'b': b, 'first': i, 'last': i}
        if i == len(order) - 1 and cur:
            out.append(cur)
            cur = None
    for r in out:
        r['len'] = _d(r['a'], r['b'])
        dr = _dir(r['a'], r['b'])
        _, pa, pb = order[r['first'] - 1]          # the step before the run (wraps round: the loop is closed)
        _, na, nb = order[(r['last'] + 1) % len(order)]
        ta, tb = _turn(_dir(pa, pb), dr), _turn(dr, _dir(na, nb))
        smooth = math.radians(SMOOTH_DEG)
        r['ok_a'] = ta * sgn > 0 if abs(ta) >= smooth else _bend(order, r['first'] - 1, -1, ta) * sgn > 0
        r['ok_b'] = tb * sgn > 0 if abs(tb) >= smooth else _bend(order, r['last'] + 1, 1, tb) * sgn > 0
    return out


def _bend(order, i, step, acc):
    """Signed turn of the curve running on from step i (step +1: forward, the curve after a run's end; -1: backward,
    the curve before its start), followed until it has turned BEND_DEG or a straight piece comes. A tangent join is
    an outside corner when this (with the join's own small turn, acc) bends outward."""
    n = len(order)
    prev = None
    for k in range(n):
        kind, a, b = order[(i + step * k) % n]
        if kind == 'L' and k > 0:
            break
        d = _dir(a, b)
        if prev is not None:
            acc += _turn(d, prev) if step < 0 else _turn(prev, d)
            if abs(acc) >= math.radians(BEND_DEG):
                break
        prev = d
    return acc


def box_of(loop):
    xs = [p[0] for _, ps in loop for p in ps]
    ys = [p[1] for _, ps in loop for p in ps]
    return min(xs), min(ys), max(xs), max(ys)


# ------------------------------------------------------------------------------------------------- how many
def density(name):
    """(per, gap) mm for a density name; anything unknown = Normal."""
    return DENSITY.get(name, DENSITY['Normal'])


def count(W, H, per=PER_TAB_MM, gap=NARROW_GAP_MM):
    """Tabs a W x H board (mm) needs (one per `per` mm of box perimeter; narrow: one every `gap` mm per long side)."""
    n = max(2, int(math.ceil(2 * (W + H) / per - 1e-9)))
    if min(W, H) < NARROW_MM:
        n = max(n, 2 * int(math.ceil(max(W, H) / gap - 1e-9)))
    return n


def split(n, W, H, gap=NARROW_GAP_MM):
    """n tabs over the sides {'front', 'back', 'left', 'right'} by their length; both long sides at least 1 (and on a
    narrow part one every NARROW_GAP_MM); the short sides give theirs up first."""
    L = {'front': W, 'back': W, 'left': H, 'right': H}
    per = 2 * (W + H)
    k = {s: int(round(n * L[s] / per)) for s in SIDES}
    lng = ('front', 'back') if W >= H else ('left', 'right')
    for s in lng:
        k[s] = max(1, k[s])
        if min(W, H) < NARROW_MM:
            k[s] = max(k[s], int(math.ceil(L[s] / gap - 1e-9)))
    while sum(k.values()) > n:
        s = max((s for s in SIDES if k[s] > (1 if s in lng else 0)), key=lambda s: (s not in lng, k[s]), default=None)
        if s is None:
            break
        k[s] -= 1
    while sum(k.values()) < n:
        s = max(lng, key=lambda s: L[s] / (k[s] + 1))
        k[s] += 1
    return k


# ------------------------------------------------------------------------------------------------- where
def _side_runs(rs, box, clear):
    """{side: [(lo, hi, run)]}: the runs on each side line, as intervals along it, long enough for a tab."""
    x0, y0, x1, y1 = box
    out = {s: [] for s in SIDES}
    need = TAB_W_MM + 2 * clear
    for r in rs:
        (ax, ay), (bx, by) = r['a'], r['b']
        for s, ax_, v in (('front', 'y', y0), ('back', 'y', y1), ('left', 'x', x0), ('right', 'x', x1)):
            if ax_ == 'y' and abs(ay - v) <= ON_LINE_MM and abs(by - v) <= ON_LINE_MM:
                lo, hi = sorted((ax, bx))
            elif ax_ == 'x' and abs(ax - v) <= ON_LINE_MM and abs(bx - v) <= ON_LINE_MM:
                lo, hi = sorted((ay, by))
            else:
                continue
            r['side'] = s
            if hi - lo >= need - 1e-9:
                out[s].append((lo, hi, r))
    return out


def _place_side(cand, k, base, L, clear):
    """Up to k spots (positions along the side line) on the side's runs, spread evenly: a finger tip gets its middle
    (one per tip), a long run the even spot clamped clear of its ends."""
    used = []
    for j in range(k):
        t = base + L * (j + 0.5) / k
        best = None
        for lo, hi, _ in cand:
            tip = hi - lo < TIP_MAX_MM
            q = (lo + hi) / 2 if tip else min(max(t, lo + clear + TAB_W_MM / 2), hi - clear - TAB_W_MM / 2)
            if any(abs(q - u) < (hi - lo if tip else 0) + TAB_W_MM + 2 * clear - 1e-9 for u in used):
                continue
            # a tie (two tips as near): the lower one, so opposite sides pick the same spot and face each other
            if best is None or (round(abs(q - t), 6), q) < (round(abs(best - t), 6), best):
                best = q
        if best is None:
            continue
        used.append(best)
    return sorted(used)


def _free_spots(rs, taken, clear):
    """More spots for an odd shape: on any straight outer run (outside corners or smooth at both ends) long enough;
    a short run gets its middle, a long one the spot farthest from the tabs already there."""
    need = TAB_W_MM + 2 * clear
    cand = []
    for r in rs:
        if r['len'] < need - 1e-9 or not (r['ok_a'] and r['ok_b']):
            continue
        a, b, L = r['a'], r['b'], r['len']
        at = lambda s: (a[0] + (b[0] - a[0]) * s / L, a[1] + (b[1] - a[1]) * s / L)
        if L < TIP_MAX_MM:
            cand.append((at(L / 2), L))
        else:
            lo, hi = clear + TAB_W_MM / 2, L - clear - TAB_W_MM / 2
            m = max(1, int((hi - lo) / 5.0))
            cand += [(at(lo + (hi - lo) * i / m), L) for i in range(m + 1)]
    return cand


def plan(loop, clear=BIT_MM, box=None, dens='Normal'):
    """Tabs for one board. loop: its OUTER outline as pieces (chain() is applied), mm. clear: the bit diameter.
    box: (x0, y0, x1, y1) of the side lines; default the outline's own box.
    Returns {'tabs': [(x, y)], 'need': n, 'warnings': [text], 'per_side': {side: count}, 'size': (W, H)}."""
    loop = chain(loop)
    box = box or box_of(loop)
    x0, y0, x1, y1 = box
    W, H = x1 - x0, y1 - y0
    per, gap = density(dens)
    n = count(W, H, per, gap)
    k = split(n, W, H, gap)
    rs = runs(loop)
    sr = _side_runs(rs, box, clear)
    geo = {'front': ('y', y0, x0, W), 'back': ('y', y1, x0, W), 'left': ('x', x0, y0, H), 'right': ('x', x1, y0, H)}
    got = {s: _place_side(sr[s], k[s], geo[s][2], geo[s][3], clear) if k[s] else [] for s in SIDES}
    # a side that could not take all of its share: the opposite side first, then the others, longest first
    short = [(s, k[s] - len(got[s])) for s in SIDES if len(got[s]) < k[s]]
    for s, miss in short:
        for _ in range(miss):
            for o in [OPPOSITE[s]] + sorted((x for x in SIDES if x not in (s, OPPOSITE[s])), key=lambda x: -geo[x][3]):
                if not sr[o]:
                    continue
                more = _place_side(sr[o], len(got[o]) + 1, geo[o][2], geo[o][3], clear)
                if len(more) > len(got[o]):
                    got[o] = more
                    break
            else:
                break
    pt = lambda s, q: (q, geo[s][1]) if geo[s][0] == 'y' else (geo[s][1], q)
    tabs = [pt(s, q) for s in SIDES for q in got[s]]
    extra = 0
    if len(tabs) < n:                                   # an odd shape: any straight outer edge long enough
        cand = _free_spots([r for r in rs if 'side' not in r], tabs, clear)
        gap = TAB_W_MM + 2 * clear
        while len(tabs) < n:
            ok = [(c, L) for c, L in cand if all(_d(c, t) >= gap - 1e-9 for t in tabs)]
            if not ok:
                break
            c = max(ok, key=lambda cl: (min((_d(cl[0], t) for t in tabs), default=1e9), cl[1]))[0]
            tabs.append(c)
            extra += 1
    warn = []
    if not tabs:
        warn.append('no tabs: no straight outside edge long enough for one (%.1f mm)' % (TAB_W_MM + 2 * clear))
    elif len(tabs) < n:
        warn.append('%d of %d tabs: no straight edge for the rest' % (len(tabs), n))
    lng = ('front', 'back') if W >= H else ('left', 'right')
    if tabs and not extra and any(not got[s] for s in lng):
        warn.append('no tab on the %s side (no straight edge there): it can pivot, hold it down'
                    % ' / '.join(s for s in lng if not got[s]))
    per = {s: len(got[s]) for s in SIDES}
    per['other'] = extra
    return {'tabs': tabs, 'need': n, 'warnings': warn, 'per_side': per, 'size': (W, H)}


def outer(loops):
    """The outer loop of several (holes too): the one with the biggest box."""
    def area(lp):
        x0, y0, x1, y1 = box_of(chain(lp))
        return (x1 - x0) * (y1 - y0)
    return max(loops, key=area)
