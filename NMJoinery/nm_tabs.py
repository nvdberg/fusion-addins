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
- Denser Normal (16 Dec 2026, from the user's own tabs on the 12 mm small box: about one per 85-95 mm of perimeter,
  mostly on the long sides): Normal = one per 100 mm of box perimeter (the old 300 is 'Fewer', still count()'s
  default and the least a file posted by hand must show, nm_gcheck). Once each long side has 2 or more, a short
  side under SHORT_SIDE_MM gives its tabs to the long sides (the long sides hold it, end tabs only add sanding),
  unless the board is then not held (hold_problem): then the plain share. Big boards: the spacing grows smoothly to
  CAP_MM (Normal 200, More 150, Most 110) between a long side of 350 and 450 mm (see spacing()).
- A side with no room: its tab goes to the opposite side, then the other sides. Still short (an odd shape with no
  runs on its box sides): any straight outer edge long enough, with outside corners at both ends (so never a notch
  floor or a finger wall). Fewer than the rule: a warning, never silently.
- Least spacing (21 Dec 2026, horseDryerStand: the user took 23 of 233 tabs off by hand, mid-side tabs 68 mm apart on
  340 x 82 boards and the end tabs of 356 x 146 boards): on a side, k tabs spread evenly are side / k apart, so a side
  takes at most floor(side / spacing) of them (at least 1). Spacing: MIN_GAP_MM per density (Normal 85, More 70, Most
  55 mm; Fewer none: it is the least rule already), or the value typed in NM Sheet Setup ("Least tab spacing"). A side
  of SMALL_TABS x SMALL_GAP_MM (165 mm) or more may still take SMALL_TABS (3): the user's own Lid on the 16 Dec small
  box (171 mm, 3 tabs 57 mm apart). A short end up to SHORT_END_MM gets none once each long side takes 3 or more (the
  long sides hold it; they may take its share within the spacing), except with finger-tip tabs (a board with fingers
  all round keeps one per end: the 16 Dec Bottom). Narrow parts keep their own rule (one every NARROW_GAP_MM). Never
  fewer than the least rule (count(), what nm_gcheck holds a file to).
- Cut-out slugs (21 Dec 2026): the piece inside a hole of a board (a drawer opening) comes loose in the last pass and
  can be thrown by the bit. A slug bigger than SLUG_MM both ways gets SLUG_TABS tabs (8 mm, same as the outline) on its
  longest pair of opposite straight sides, in their middles (slug_plan). Smaller holes: no tabs.
- Finger-tip tabs (15 Dec 2026: a Bottom with fingers all round got no tab, came loose in the last pass and moved):
  when the 8 mm tabs do not hold the board (none, one, or all on one side so it can pivot, see hold_problem), it is
  planned again with TAB_W_TIP_MM tabs: a finger tip then takes one when the tool lift fits on it with TIP_END_MM to
  spare at each corner. Same count as the 8 mm rule (16 Dec 2026: was doubled while Normal was one per 300 mm), but
  never less tab width in all than 8 mm tabs by the old rule (so 'Fewer' still doubles: as before).
  Those boards go in their own through cut with tabWidth TAB_W_TIP_MM (Fusion has one tab width per operation); the
  others keep 8 mm.

How Fusion makes a tab (measured 15 Dec 2026 in smallSlidingBox.tap: 8 mm tabs, 1/8" bit, every lift 11.176 mm long):
it lifts the cutter centre over tabWidth + the bit diameter, centred on the tab point, so the bridge left on the edge
is tabWidth wide. The lift must stay on the straight of the tool path, else the bridge runs into the corner. A normal
tab keeps half a bit more at each end (run >= tab + 2 bit diameters: 20.7 mm for 8 mm and a 1/4" bit); a finger-tip
tab only TIP_END_MM (tip >= tab + 1 bit + 2 x TIP_END_MM: 10.55 mm for 4 mm and a 1/4" bit). On a tip (outside corners
at both ends) the straight of the path is exactly as long as the tip, and the bridge still ends half a bit + TIP_END_MM
from each corner, so the finger's corners are cut clean.
"""
import math

TAB_W_MM = 8.0          # tab length along the cut
TAB_H_MM = 3.2          # tab height (1/8"): holds a small part without rattling, still snaps off cleanly
TAB_W_TIP_MM = 4.0      # finger-tip tabs (15 Dec 2026): 4 x 3.2 mm of birch ply (one cross-grain ply in it) holds
                        # ~100 N, far more than a small box part weighs or a 0.06" last pass pushes; narrower and a
                        # ply can split off along the grain. As many of them as 8 mm tabs would be (16 Dec 2026)
TIP_END_MM = 0.1        # finger-tip tab: its tool lift ends at least this far from the tip's corners (Fusion's path
                        # tolerance 0.01 mm, the post's 0.0001"; past it the bridge only runs into the corner: looks)
HOLD_FRAC = 0.25        # tabs all on one line hold the board only with material on both sides of that line, each
                        # side at least this x the board's short side (else it can pivot about the line: one edge)
TAB_LINE_MM = 1.0       # tabs this close to one line are on one line
PER_TAB_MM = 300.0      # the least: one tab per this much of the box perimeter (at least 2) = 'Fewer', the Normal
                        # before 16 Dec 2026; count()'s default, so nm_gcheck holds a file posted by hand to it
NARROW_MM = 40.0        # a part narrower than this ...
NARROW_GAP_MM = 200.0   # ... gets a tab at least every this much along each long side
SHORT_SIDE_MM = 95.0    # a short side under this gives its tabs to the long sides once they have 2 each (16 Dec 2026)
# Tab density (NM Sheet Setup "Density", user 8 Dec 2026; denser 16 Dec 2026): (one tab per this much box perimeter,
# narrow parts one every this much along each long side). Only how many: where they may go stays the same rules.
# 'Fewer' = the Normal before 16 Dec 2026 (same spots as then); old saved settings with 'Normal' get the new Normal.
DENSITY = {'Fewer': (PER_TAB_MM, NARROW_GAP_MM), 'Normal': (100.0, 100.0), 'More': (70.0, 70.0), 'Most': (55.0, 55.0)}
DENSITIES = ('Fewer', 'Normal', 'More', 'Most')
# Big boards (user 16 Dec 2026): the dense spacing above is for small parts. From a long side of CAP_FROM_MM to
# CAP_FULL_MM the spacing is allowed to grow, smoothly, to CAP_MM (the dense rule still wins while it is the wider:
# up to about 400 mm); past CAP_FULL_MM about one tab per CAP_MM, at most ceil(side / CAP_MM) on a side (so never
# closer than side / that). Fewer has no cap (the old rule), and no board gets fewer than Fewer gives.
CAP_MM = {'Normal': 200.0, 'More': 150.0, 'Most': 110.0}
# Least spacing on a side (21 Dec 2026, see the rules above): a side takes at most floor(side / this) tabs. Fewer has
# none (it is the least rule). NM Sheet Setup shows it as "Least tab spacing" (prefilled from here, can be typed).
# Normal 85 mm, from the user's own hand edits on horseDryerStand: the mid-side tabs 68 mm apart came off, they kept
# 4 per 340-356 mm side (85-89 mm apart); 85 gives about their 210 tabs on that job (100 would leave 3 per such side)
MIN_GAP_MM = {'Normal': 85.0, 'More': 70.0, 'Most': 55.0}
SHORT_END_MM = 150.0    # a short end up to this gets no tabs once each long side takes 3 or more (21 Dec 2026)
SMALL_TABS = 3          # a side at least SMALL_TABS x SMALL_GAP_MM long may always take this many (21 Dec 2026: the
SMALL_GAP_MM = 55.0     # user's own 16 Dec lid, 171 mm, 3 tabs 57 mm apart); never more than the typed spacing allows
                        # below it (a smaller typed spacing wins)
SLUG_MM = 50.0          # a cut-out's slug at least this both ways gets tabs (21 Dec 2026; "Tab cut-outs bigger than")
SLUG_TABS = 2           # that many, on opposite straight sides ("Tabs per cut-out"; 0 = none)
CAP_FROM_MM = 350.0
CAP_FULL_MM = 450.0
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


def _cap(W, H, dens):
    """The big-board spacing (mm) for this board, 0 = none: CAP_MM times how far the long side is from CAP_FROM_MM
    to CAP_FULL_MM (0 to 1), so it grows smoothly and the dense rule keeps the small boards."""
    cap = CAP_MM.get(dens if dens in DENSITY else 'Normal', 0.0)
    return cap * min(1.0, max(0.0, (max(W, H) - CAP_FROM_MM) / (CAP_FULL_MM - CAP_FROM_MM)))


def spacing(W, H, dens='Normal'):
    """(per, gap) mm for a W x H board at a density: density(), each widened to _cap() when that is wider."""
    per, gap = density(dens)
    c = _cap(W, H, dens)
    return max(per, c), max(gap, c)


def side_most(W, H, dens='Normal'):
    """{side: at most ceil(side / _cap()) tabs} (long sides at least 1); None: no cap (Fewer, or a board under
    CAP_FROM_MM). Spread evenly, k tabs on a side are side / k apart."""
    c = _cap(W, H, dens)
    if c <= 0:
        return None
    L = {'front': W, 'back': W, 'left': H, 'right': H}
    lng = ('front', 'back') if W >= H else ('left', 'right')
    return {s: max(1 if s in lng else 0, int(math.ceil(L[s] / c - 1e-9))) for s in SIDES}


def min_gap(dens='Normal', space=None):
    """The least spacing (mm) of tabs on a side at a density: space when given (typed in NM Sheet Setup), else
    MIN_GAP_MM; 0 = none (Fewer: the least rule already, 21 Dec 2026)."""
    if dens not in MIN_GAP_MM and dens in DENSITY:
        return 0.0
    if space is not None:
        return max(0.0, float(space))
    return MIN_GAP_MM.get(dens, MIN_GAP_MM['Normal'])


def gap_most(W, H, gap):
    """{side: at most floor(side / gap), at least 1}: k tabs spread evenly on a side are side / k apart, so they are
    never closer than gap (21 Dec 2026); a side of SMALL_TABS x SMALL_GAP_MM or more may take SMALL_TABS. None: no
    floor (gap 0, or a narrow part: its own rule holds it)."""
    if not gap or gap <= 0 or min(W, H) < NARROW_MM:
        return None
    L = {'front': W, 'back': W, 'left': H, 'right': H}
    sg = min(SMALL_GAP_MM, gap)
    return {s: max(1, int(math.floor(L[s] / gap + 1e-9)),
                   SMALL_TABS if L[s] >= SMALL_TABS * sg - 1e-9 else 0) for s in SIDES}


def caps(W, H, dens='Normal', space=None, ends=True):
    """{side: at most} for a W x H board: the big-board cap (side_most) and the least spacing (gap_most), the lower of
    the two; ends: a short end up to SHORT_END_MM then gets none once each long side takes 3 or more (21 Dec 2026).
    None: no cap at all."""
    a, b = side_most(W, H, dens), gap_most(W, H, min_gap(dens, space))
    if a is None and b is None:
        return None
    out = {s: min(x[s] for x in (a, b) if x is not None) for s in SIDES}
    lng = ('front', 'back') if W >= H else ('left', 'right')
    sht = ('left', 'right') if W >= H else ('front', 'back')
    # not where the big-board cap (a) is what thins the long sides: dropping the ends as well made the count fall by 2
    # at the step from 419 to 420 mm (21 Dec 2026)
    if ends and b is not None and min(W, H) <= SHORT_END_MM and all(out[s] >= 3 for s in lng) and \
            all(a is None or b[s] <= a[s] for s in lng):
        give = sum(out[s] for s in sht)
        for s in sht:
            out[s] = 0
        for s in lng:                           # the long sides take the ends' share, within the spacing and the
            out[s] = min(b[s], a[s] if a else b[s], out[s] + (give + 1) // 2)       # big-board cap
    return out


def tab_count(W, H, dens='Normal', space=None):
    """Tabs plan() aims for on a W x H board (8 mm tabs) at a density: count() at spacing(); on a big board at most
    one per _cap() of the sides, a side shorter than the cap counting only side / cap of its length (so a short end
    adds little, smoothly: no jump in the count) and no more than the sides take (side_most); no more than the least
    spacing lets the sides take (caps(), 21 Dec 2026; space: the typed spacing, None = MIN_GAP_MM); never fewer than
    the least rule (Fewer)."""
    n = count(W, H, *spacing(W, H, dens))
    c = _cap(W, H, dens)
    if c > 0:
        use = sum(L * min(1.0, L / c) for L in (W, W, H, H))
        n = min(n, max(2, int(math.ceil(use / c - 1e-9))), sum(side_most(W, H, dens).values()))
    cp = caps(W, H, dens, space)
    if cp is not None:
        n = min(n, sum(cp.values()))
    return max(count(W, H), n)


def count(W, H, per=PER_TAB_MM, gap=NARROW_GAP_MM):
    """Tabs a W x H board (mm) needs (one per `per` mm of box perimeter; narrow: one every `gap` mm per long side).
    The default is the least rule ('Fewer'); plan() uses the chosen density (default Normal)."""
    n = max(2, int(math.ceil(2 * (W + H) / per - 1e-9)))
    if min(W, H) < NARROW_MM:
        n = max(n, 2 * int(math.ceil(max(W, H) / gap - 1e-9)))
    return n


def split(n, W, H, gap=NARROW_GAP_MM, drop_short=True, most=None):
    """n tabs over the sides {'front', 'back', 'left', 'right'} by their length; both long sides at least 1 (and on a
    narrow part one every NARROW_GAP_MM); the short sides give theirs up first. drop_short: once both long sides have
    2 or more, a short side under SHORT_SIDE_MM gives its tabs to the long sides (they are then spread evenly).
    most: {side: at most} (side_most, big boards); only exceeded when n asks for more than they take in all."""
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
    sht = ('left', 'right') if W >= H else ('front', 'back')
    drop = drop_short and min(W, H) < SHORT_SIDE_MM and all(k[s] >= 2 for s in lng)
    if drop:
        for s in sht:
            k[s] = 0
    if most:
        for s in SIDES:
            k[s] = min(k[s], most[s])
    while sum(k.values()) < n:
        room = lambda ss: [s for s in ss if not most or k[s] < most[s]]
        s = max(room(lng) or room(sht) or lng, key=lambda s: L[s] / (k[s] + 1))
        k[s] += 1
    return k


# ------------------------------------------------------------------------------------------------- where
def _need(L, clear, w, tip_end):
    """The shortest run that takes a tab of width w: a finger tip (shorter than TIP_MAX_MM) the tool lift (w + the
    bit) + tip_end at each end, a long run w + 2 bit diameters. With tip_end None (8 mm tabs) half a bit: both rules
    are then the approved w + 2 bit diameters."""
    te = clear / 2 if tip_end is None else tip_end
    return w + clear + 2 * te if L < TIP_MAX_MM else w + 2 * clear


def _side_runs(rs, box, clear, w=TAB_W_MM, tip_end=None):
    """{side: [(lo, hi, run)]}: the runs on each side line, as intervals along it, long enough for a tab."""
    x0, y0, x1, y1 = box
    out = {s: [] for s in SIDES}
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
            if hi - lo >= _need(hi - lo, clear, w, tip_end) - 1e-9:
                out[s].append((lo, hi, r))
    return out


def _place_side(cand, k, base, L, clear, w=TAB_W_MM):
    """Up to k spots (positions along the side line) on the side's runs, spread evenly: a finger tip gets its middle
    (one per tip), a long run the even spot clamped clear of its ends."""
    used = []
    for j in range(k):
        t = base + L * (j + 0.5) / k
        best = None
        for lo, hi, _ in cand:
            tip = hi - lo < TIP_MAX_MM
            q = (lo + hi) / 2 if tip else min(max(t, lo + clear + w / 2), hi - clear - w / 2)
            if any(abs(q - u) < (hi - lo if tip else 0) + w + 2 * clear - 1e-9 for u in used):
                continue
            # a tie (two tips as near): the lower one, so opposite sides pick the same spot and face each other
            if best is None or (round(abs(q - t), 6), q) < (round(abs(best - t), 6), best):
                best = q
        if best is None:
            continue
        used.append(best)
    return sorted(used)


def _free_spots(rs, taken, clear, w=TAB_W_MM, tip_end=None):
    """More spots for an odd shape: on any straight outer run (outside corners or smooth at both ends) long enough;
    a short run gets its middle, a long one the spot farthest from the tabs already there."""
    cand = []
    for r in rs:
        if r['len'] < _need(r['len'], clear, w, tip_end) - 1e-9 or not (r['ok_a'] and r['ok_b']):
            continue
        a, b, L = r['a'], r['b'], r['len']
        at = lambda s: (a[0] + (b[0] - a[0]) * s / L, a[1] + (b[1] - a[1]) * s / L)
        if L < TIP_MAX_MM:
            cand.append((at(L / 2), L))
        else:
            lo, hi = clear + w / 2, L - clear - w / 2
            m = max(1, int((hi - lo) / 5.0))
            cand += [(at(lo + (hi - lo) * i / m), L) for i in range(m + 1)]
    return cand


def hold_problem(tabs, pts, W, H):
    """Why tabs at these spots do not hold a W x H board whose outline runs through pts: 'no tabs', 'one tab only'
    or 'all tabs on one edge' (all on one line with the board on one side of it: it can pivot about that edge, as
    the Front / Back of the 15 Dec box with 2 tabs on their back edge); None when they hold (tabs not on one line,
    or the line runs through the board with at least HOLD_FRAC of the short side on both sides of it)."""
    if not tabs:
        return 'no tabs'
    if len(tabs) == 1:
        return 'one tab only'
    a, b = max(((p, q) for i, p in enumerate(tabs) for q in tabs[i + 1:]), key=lambda pq: _d(*pq))
    L = _d(a, b)
    if L < 1e-9:
        return 'one tab only'
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    off = lambda p: (p[0] - a[0]) * uy - (p[1] - a[1]) * ux
    if any(abs(off(t)) > TAB_LINE_MM for t in tabs):
        return None                                     # not on one line: no axis to turn about
    s = [off(p) for p in pts]
    if min(-min(s), max(s)) >= HOLD_FRAC * min(W, H) - 1e-9:
        return None
    return 'all tabs on one edge'


def _plan_at(loop, box, clear, dens, w, tip_end, space=None):
    """The tabs of width w for one board (chained loop, box of its side lines); tip_end None: the 8 mm rules,
    else finger-tip tabs (tips take a tab with tip_end to spare, same count; at least the old total width). Short
    sides left out (split's drop_short) only when the board is still held that way; else the plain share."""
    r = _plan_split(loop, box, clear, dens, w, tip_end, True, space)
    if r['held'] is None or not r.pop('dropped'):
        r.pop('dropped', None)
        return r
    p = _plan_split(loop, box, clear, dens, w, tip_end, False, space)
    p.pop('dropped')
    return p if p['held'] is None else r


def _plan_split(loop, box, clear, dens, w, tip_end, drop_short, space=None):
    x0, y0, x1, y1 = box
    W, H = x1 - x0, y1 - y0
    per, gap = spacing(W, H, dens)
    n = tab_count(W, H, dens, space)
    if w < TAB_W_MM - 1e-9:     # narrower tabs: never less tab width in all than 8 mm tabs by the least rule (Fewer)
        n = max(n, int(math.ceil(count(W, H) * TAB_W_MM / w - 1e-9)))
    # the caps per side (big boards, least spacing); the short ends' drop belongs to drop_short (21 Dec 2026), so
    # the plain share (a board not held without its end tabs) may give the ends theirs again
    most = caps(W, H, dens, space, ends=drop_short and tip_end is None)
    k = split(n, W, H, gap, drop_short, most)
    dropped = drop_short and k != split(n, W, H, gap, False, caps(W, H, dens, space, ends=False))
    rs = runs(loop)
    sr = _side_runs(rs, box, clear, w, tip_end)
    geo = {'front': ('y', y0, x0, W), 'back': ('y', y1, x0, W), 'left': ('x', x0, y0, H), 'right': ('x', x1, y0, H)}
    got = {s: _place_side(sr[s], k[s], geo[s][2], geo[s][3], clear, w) if k[s] else [] for s in SIDES}
    # a side that could not take all of its share: the opposite side first, then the others, longest first
    short = [(s, k[s] - len(got[s])) for s in SIDES if len(got[s]) < k[s]]
    for s, miss in short:
        for _ in range(miss):
            for o in [OPPOSITE[s]] + sorted((x for x in SIDES if x not in (s, OPPOSITE[s])), key=lambda x: -geo[x][3]):
                if not sr[o]:
                    continue
                more = _place_side(sr[o], len(got[o]) + 1, geo[o][2], geo[o][3], clear, w)
                if len(more) > len(got[o]):
                    got[o] = more
                    break
            else:
                break
    pt = lambda s, q: (q, geo[s][1]) if geo[s][0] == 'y' else (geo[s][1], q)
    tabs = [pt(s, q) for s in SIDES for q in got[s]]
    extra = 0
    if len(tabs) < n:                                   # an odd shape: any straight outer edge long enough
        cand = _free_spots([r for r in rs if 'side' not in r], tabs, clear, w, tip_end)
        gap = w + 2 * clear
        while len(tabs) < n:
            ok = [(c, L) for c, L in cand if all(_d(c, t) >= gap - 1e-9 for t in tabs)]
            if not ok:
                break
            c = max(ok, key=lambda cl: (min((_d(cl[0], t) for t in tabs), default=1e9), cl[1]))[0]
            tabs.append(c)
            extra += 1
    warn = []
    if not tabs:
        warn.append('no tabs: no straight outside edge long enough for one (%.1f mm; a finger tip %.2f mm)'
                    % (w + 2 * clear, TAB_W_TIP_MM + clear + 2 * TIP_END_MM))
    elif len(tabs) < n:
        warn.append('%d of %d tabs: no straight edge for the rest' % (len(tabs), n))
    lng = ('front', 'back') if W >= H else ('left', 'right')
    if tabs and not extra and any(not got[s] for s in lng):
        warn.append('no tab on the %s side (no straight edge there): it can pivot, hold it down'
                    % ' / '.join(s for s in lng if not got[s]))
    pts = [p for _, ps in loop for p in ps]
    held = hold_problem(tabs, pts, W, H)
    if held and tabs and not any('pivot' in x for x in warn):
        warn.append('%s: it can pivot, hold it down' % held)
    ps = {s: len(got[s]) for s in SIDES}
    ps['other'] = extra
    return {'tabs': tabs, 'need': n, 'warnings': warn, 'per_side': ps, 'size': (W, H), 'tab_w': w,
            'tip': tip_end is not None, 'held': held, 'note': '', 'dropped': dropped}


def plan(loop, clear=BIT_MM, box=None, dens='Normal', tips=True, space=None):
    """Tabs for one board. loop: its OUTER outline as pieces (chain() is applied), mm. clear: the bit diameter.
    box: (x0, y0, x1, y1) of the side lines; default the outline's own box. tips: False never plans finger-tip tabs.
    space: the least tab spacing on a side (mm, NM Sheet Setup's "Least tab spacing"); None = MIN_GAP_MM.
    Returns {'tabs': [(x, y)], 'need': n, 'warnings': [text], 'per_side': {side: count}, 'size': (W, H),
    'tab_w': the tab width these spots need (TAB_W_MM, or TAB_W_TIP_MM for finger-tip tabs), 'tip': finger-tip tabs,
    'held': None when the tabs hold it, else why not (hold_problem), 'note': a plain line on finger-tip tabs}."""
    loop = chain(loop)
    box = box or box_of(loop)
    r = _plan_at(loop, box, clear, dens, TAB_W_MM, None, space)
    if r['held'] is None or not tips:
        return r
    t = _plan_at(loop, box, clear, dens, TAB_W_TIP_MM, TIP_END_MM, space)
    # the finger-tip plan when it holds; else the one that comes closest (more tabs), the 8 mm one on a tie
    if t['held'] is None or (r['held'] != 'all tabs on one edge' and len(t['tabs']) > len(r['tabs'])):
        why = 'none' if not r['tabs'] else r['held']
        t['note'] = ('finger-tip tabs: %d of %g mm (8 mm tabs: %s)' % (len(t['tabs']), TAB_W_TIP_MM, why))
        return t
    return r


def slug_plan(loop, clear=BIT_MM, n=SLUG_TABS, min_mm=SLUG_MM, w=TAB_W_MM):
    """Tabs for the slug of one cut-out (21 Dec 2026): loop = the hole's outline as pieces (an inner loop of the board's
    bottom face; chain() is applied), mm. A slug at least min_mm both ways ('big') gets n tabs of width w: half on
    each of the two long sides of its box (the longest pair of opposite sides; the first takes the odd one), each on
    the longest straight run of the hole's edge that faces that side from its outer half (long enough for the tab +
    2 bit diameters, as on an outline), as near the side's middle as it allows. So a drawer opening with finger slots
    in its edge gets its tabs on the long edges between the slots, never in a slot (a slot's floor is a short run;
    horseDryerStand 21 Dec 2026: the user put theirs on the long bottom edge and on the top edge between the slots).
    No run on a long side: the short sides; none at all: one tab on the longest straight run, else none (warned;
    'held' says why it is not held). The cutter runs inside the hole (in the slug), so its tool lift sits on the
    slug's side of the edge: same room rule as an outline tab.
    Returns {'tabs': [(x, y)], 'size': (W, H), 'big', 'need': n (0 when not big), 'warnings', 'held', 'tab_w': w,
    'tip': False, 'note': '', 'per_side': {side: count}}."""
    loop = chain(loop)
    x0, y0, x1, y1 = box_of(loop)
    W, H = x1 - x0, y1 - y0
    big = min(W, H) >= min_mm - 1e-9
    out = {'tabs': [], 'size': (W, H), 'big': big, 'need': n if big and n > 0 else 0, 'warnings': [], 'held': None,
           'tab_w': w, 'tip': False, 'note': '', 'per_side': {}}
    if not big or n <= 0:
        return out
    need = w + 2 * clear
    sgn = 1.0 if _area2(loop) >= 0 else -1.0      # anticlockwise: the slug lies left of each run
    rs = [r for r in runs(loop) if r['len'] >= need - 1e-9]
    lim = math.cos(math.radians(STRAIGHT_DEG))
    # side: (outward normal, along-axis index, middle along it, test 'in the outer half')
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    geo = {'front': ((0, -1), 0, mx, lambda p: p[1] <= my), 'back': ((0, 1), 0, mx, lambda p: p[1] >= my),
           'left': ((-1, 0), 1, my, lambda p: p[0] <= mx), 'right': ((1, 0), 1, my, lambda p: p[0] >= mx)}

    def cands(side):
        nrm, ax, mid, half = geo[side]
        out_ = []
        for r in rs:
            d = _dir(r['a'], r['b'])
            o = (d[1] * sgn, -d[0] * sgn)         # the run's outward normal (away from the slug)
            if o[0] * nrm[0] + o[1] * nrm[1] < lim or not (half(r['a']) and half(r['b'])):
                continue
            lo, hi = sorted((r['a'][ax], r['b'][ax]))
            near = max(lo, min(hi, mid))
            # longest first (a slot's floor is short), then nearest the side's middle
            out_.append(((round(r['len'], 3), -round(abs(near - mid), 3)), r))
        return [r for _, r in sorted(out_, key=lambda kr: kr[0], reverse=True)]

    def spots(r, k, mid, ax):
        """k spots on run r, clear of its ends and of each other; one: as near the side's middle as it allows."""
        L = r['len']
        a, b = r['a'], r['b']
        lo, hi = clear + w / 2, L - clear - w / 2
        k = max(0, min(k, int((hi - lo) / need) + 1 if hi >= lo else 0))
        if k == 1:
            t = (mid - a[ax]) / (b[ax] - a[ax]) * L if abs(b[ax] - a[ax]) > 1e-9 else L / 2
            ts = [min(max(t, lo), hi)]
        else:
            ts = [min(max(L * (j + 0.5) / k, lo), hi) for j in range(k)]
        return [(a[0] + (b[0] - a[0]) * t / L, a[1] + (b[1] - a[1]) * t / L) for t in ts]

    def side_tabs(side, k):
        got = []
        for r in cands(side):
            if len(got) >= k:
                break
            got += spots(r, k - len(got), geo[side][2], geo[side][1])
        return got
    pairs = [('front', 'back'), ('left', 'right')] if W >= H else [('left', 'right'), ('front', 'back')]
    for s1, s2 in pairs:
        t1, t2 = side_tabs(s1, (n + 1) // 2), side_tabs(s2, n // 2)
        if t1 and (t2 or n == 1):
            out['tabs'] = t1 + t2
            out['per_side'] = {s1: len(t1), s2: len(t2)}
            break
    if not out['tabs'] and rs:
        r = max(rs, key=lambda r: r['len'])
        out['tabs'] = [((r['a'][0] + r['b'][0]) / 2, (r['a'][1] + r['b'][1]) / 2)]    # one: not held (warned)
    pts = [p for _, ps in loop for p in ps]
    out['held'] = hold_problem(out['tabs'], pts, W, H)
    if not out['tabs']:
        out['warnings'].append('no tabs: no straight edge long enough for one (%.1f mm): it comes loose in the last '
                               'pass' % need)
    elif out['held']:
        out['warnings'].append('%s: it can pivot or come loose in the last pass' % out['held'])
    elif len(out['tabs']) < n:
        out['warnings'].append('%d of %d tabs: no straight edge for the rest' % (len(out['tabs']), n))
    return out


def inside_point(loop):
    """A point well inside a closed loop (chained): the middle of the widest stretch inside it along the line across
    the middle of its box (21 Dec 2026: finds a cut-out's hole in the posted G-code, whose path runs a bit radius in
    from the edge; the box centre is outside an L-shaped hole)."""
    loop = chain(loop)
    x0, y0, x1, y1 = box_of(loop)
    pts = [p for _, ps in loop for p in ps]
    for f in (0.5, 0.37, 0.63, 0.25, 0.75):
        y = y0 + (y1 - y0) * f
        xs = sorted(a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]) for a, b in zip(pts, pts[1:] + pts[:1])
                    if (a[1] > y) != (b[1] > y))
        spans = [(xs[i + 1] - xs[i], (xs[i] + xs[i + 1]) / 2) for i in range(0, len(xs) - 1, 2)]
        if spans:
            return max(spans)[1], y
    return (x0 + x1) / 2, (y0 + y1) / 2


def outer(loops):
    """The outer loop of several (holes too): the one with the biggest box."""
    def area(lp):
        x0, y0, x1, y1 = box_of(chain(lp))
        return (x1 - x0) * (y1 - y0)
    return max(loops, key=area)
