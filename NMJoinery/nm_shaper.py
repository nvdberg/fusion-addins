"""
NM Shaper Export (SOLID > CREATE): every flat board as an SVG for the Shaper Origin, in one go (clean-room).

Pick a Lay Flat component (NM Lay Flat's "Flat <job>") or flat boards. Each board lies with its work face up (Lay Flat
puts the inside up). OK writes one SVG per board, "<prefix>-<board>.svg", and "<prefix> cut list.txt".
What goes in a board's SVG, read from its solid (the BRep), seen from above:
  - exterior cut: the board's outline (fingers, dogbones, round corners as they are), depth = the board thickness;
  - interior cuts: holes right through the board, depth = the thickness, each its own shape;
  - pockets: every flat face that looks up below the top (grooves, dados, rabbets, steps, a finger pull slot),
    depth = top - that face; each face is its own shape with its own depth. Where a pocket runs out of the board
    (out the edge, into a hole or into a deeper pocket) its shape runs on past the edge by the bit radius + 1 mm
    (RUN_OUT): the Origin keeps the whole bit inside a pocket's line, so a pocket that stopped exactly at the edge would
    leave a little round of wood in each corner there (a sliding lid would catch on it). Islands (wood that stays
    higher inside a pocket) stay out of the pocket (a hole in its shape, even-odd fill).
  - guides: the engraved part name (NM Engrave's "<board> name" wires) and slide line ticks, in blue, never cut.
Faces that look down inside the board (work on the face that is down), and sloped or curved faces (a roundover, a
V-groove) cannot be cut from the top with a straight bit: they are named in the cut list, not exported. A scooped finger
pull (NM Small Box "Scooped pull", 16 Dec 2026: a 3D dish in the lid top) is left out with its own note: any flat pocket
of its outline would cut below the dish where it is shallow, so it is cut on the CNC (NM Sheet Setup) or by hand.
Shaper's rules followed (public help only): mm units (width / height in mm, viewBox in mm, so 1 unit = 1 mm), the
SVG y axis points down (Y is flipped), cut types by colour (COLOURS), depth per shape as shaper:cutDepth (Shaper help
"Manual SVG Cut Depth Encoding", needs Origin software Jenner or newer; older ones ask for the depth on the tool).
The button can be hidden with NM Sheet Setup's tick "Show NM Shaper Export" (nm_sheet_settings.json, 'shaper').
"""
import datetime, json, math, os, re, sys, traceback
import adsk.core, adsk.fusion

CMD_ID = 'nmjShaperExport'
PANEL_ID = 'SolidCreatePanel'
HERE = os.path.dirname(os.path.abspath(__file__))
LAST_FILE = os.path.join(HERE, 'nm_shaper_last.json')            # last folder + Names tick (not shipped)
SHOW_FILE = os.path.join(HERE, 'nm_sheet_settings.json')         # NM Sheet Setup's settings: 'shaper' = show the button
SHOW_KEY = 'shaper'
SHAPER_NS = 'http://www.shapertools.com/namespaces/shaper'
# Cut type encoding. Source: Shaper Origin Product Manual (PKG-00056-C, page "Designing for Origin"):
#   interior cut = black stroke and white fill, exterior cut = black stroke and black fill, on-line cut = gray stroke,
#   pocketing cut = gray fill, guide = blue stroke or blue fill.
# Shaper help "Create an Origin-readable gray in Inkscape": a gray is red = green = blue, opacity 100 %.
# Shaper does not publish hex values in text: pure black / white / blue and a mid gray (127, 127, 127) are used.
# Shaper help "Cut Type Encoding": closed shapes can be any type, open shapes only guide or on-line; the line width
# does not change the cut (STROKE_W is for the eye only).
COLOURS = {
    'exterior': {'fill': '#000000', 'stroke': '#000000'},
    'interior': {'fill': '#FFFFFF', 'stroke': '#000000'},
    'online': {'fill': 'none', 'stroke': '#7F7F7F'},
    'pocket': {'fill': '#7F7F7F', 'stroke': 'none'},
    'guide': {'fill': 'none', 'stroke': '#0000FF'},
}
STROKE_W = 0.2                  # mm
CHORD = 0.005                   # cm (0.05 mm): curves are written as short straight lines this close to the curve
TOL = 0.01                      # mm: points this close are the same (edge on the outline, faces at one height)
ZTOL = 0.01                     # mm: faces at the same height
RUN_MIN = 4.0                   # mm: the least run-out past an open pocket edge (bit unknown: 1/4" bit + margin)
DEFAULT_BIT = 6.35              # mm, when the design has no NM bit
DEFAULT_FOLDER = os.path.join('~', 'Documents', 'Shaper Origin')
nm = None


# ------------------------------------------------------------------------------------------- pure helpers (offline)
def num(v, nd=3):
    """A number for the SVG: at most nd decimals, no trailing zeros, never '-0'."""
    t = ('%.*f' % (nd, v)).rstrip('0').rstrip('.')
    return '0' if t in ('-0', '') else t


def depth_text(mm):
    """shaper:cutDepth value in mm, e.g. '6mm', '6.35mm' (0.01 mm steps)."""
    return num(mm, 2) + 'mm'


def mm_in(mm, nd=1):
    """'6 mm (0.236 in)'."""
    return '%s mm (%s in)' % (num(mm, nd), num(mm / 25.4, 3))


def safe_name(text):
    """A file name part: no characters that Mac / Windows refuse, single spaces."""
    t = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '-', text or '').strip()
    return re.sub(r'\s+', ' ', t).strip(' .') or 'board'


def file_names(prefix, boards):
    """'<prefix>-<board>.svg' per board name, each once ('Left', 'Left' -> 'Left', 'Left-2')."""
    out, seen = [], {}
    p = safe_name(prefix)
    for b in boards:
        n = '%s-%s' % (p, safe_name(b))
        k = n.lower()
        seen[k] = seen.get(k, 0) + 1
        out.append((n if seen[k] == 1 else '%s-%d' % (n, seen[k])) + '.svg')
    return out


def area(poly):
    """Signed area (mm2): > 0 counter-clockwise (model view from above, y up)."""
    n = len(poly)
    return sum(poly[i][0] * poly[(i + 1) % n][1] - poly[(i + 1) % n][0] * poly[i][1] for i in range(n)) / 2.0


def bbox(polys):
    xs = [p[0] for q in polys for p in q]
    ys = [p[1] for q in polys for p in q]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def inside(pt, poly):
    """Point strictly inside a closed polygon (ray casting; on the line counts as either)."""
    x, y = pt
    n, c = len(poly), False
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xc = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if xc > x:
                c = not c
    return c


def seg_dist(p, a, b):
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L))
    return math.hypot(p[0] - ax - t * dx, p[1] - ay - t * dy)


def on_line(p, poly, tol=TOL):
    n = len(poly)
    return any(seg_dist(p, poly[i], poly[(i + 1) % n]) <= tol for i in range(n))


def interior_point(poly):
    """A point well inside a polygon: the middle of the widest span on a few horizontal lines."""
    b = bbox([poly])
    best = None
    for k in range(1, 10):
        y = b[1] + (b[3] - b[1]) * k / 10.0
        xs = []
        n = len(poly)
        for i in range(n):
            (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
            if (y1 > y) != (y2 > y):
                xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
        xs.sort()
        for j in range(0, len(xs) - 1, 2):
            w = xs[j + 1] - xs[j]
            if best is None or w > best[0]:
                best = (w, ((xs[j] + xs[j + 1]) / 2, y))
    return best[1] if best else ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def simplify(poly, tol=1e-4):
    """Drops repeated points and points on a straight line between their neighbours (Fusion splits edges)."""
    pts = []
    for p in poly:
        if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > tol:
            pts.append(p)
    if len(pts) > 1 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= tol:
        pts.pop()
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
            if seg_dist(b, a, c) <= tol:
                pts.pop(i)
                changed = True
                break
    return pts


def _cross_segs(a, b, c, d):
    """Segments ab and cd cross (proper crossing, not touching at the ends)."""
    def o(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    d1, d2, d3, d4 = o(c, d, a), o(c, d, b), o(a, b, c), o(a, b, d)
    return ((d1 > 1e-9 and d2 < -1e-9) or (d1 < -1e-9 and d2 > 1e-9)) and \
           ((d3 > 1e-9 and d4 < -1e-9) or (d3 < -1e-9 and d4 > 1e-9))


def is_simple(poly):
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            if _cross_segs(a, b, poly[j], poly[(j + 1) % n]):
                return False
    return True


def _bridge(pts, segs, run, e):
    """The bridge over an open run (segment indices, in order): its two neighbouring walls carried on past it by e and
    joined by a straight line. Returns (A index, [A', B'], B index, the added area as a polygon)."""
    n = len(pts)
    i, j = run[0], run[-1]
    ia, ib = i, (j + 1) % n
    A, B = pts[ia], pts[ib]
    u_in, u_out = segs[(i - 1) % n][2], segs[(j + 1) % n][2]
    A2 = (A[0] + u_in[0] * e, A[1] + u_in[1] * e)
    B2 = (B[0] - u_out[0] * e, B[1] - u_out[1] * e)
    inner = [pts[(i + k) % n] for k in range(1, len(run))]   # the run's own corners between A and B
    return ia, [A2, B2], ib, [A, A2, B2, B] + inner[::-1]


def _free_area(poly, free, edge=(), step=0.5):
    """Every grid point (step mm) inside poly, and points along its edges, are free to cut. Points on edge (the board
    edge being bridged: in or out there is a toss-up) are skipped."""
    near = lambda pt: any(seg_dist(pt, edge[k], edge[k + 1]) < 0.05 for k in range(len(edge) - 1))
    x0, y0, x1, y1 = bbox([poly])
    nx, ny = max(2, int((x1 - x0) / step) + 1), max(2, int((y1 - y0) / step) + 1)
    for a in range(nx + 1):
        for b in range(ny + 1):
            pt = (x0 + (x1 - x0) * a / nx, y0 + (y1 - y0) * b / ny)
            if inside(pt, poly) and not free(pt) and not near(pt):
                return False
    m = len(poly)
    for k in range(m):
        p, q = poly[k], poly[(k + 1) % m]
        for t in (0.25, 0.5, 0.75):
            pt = (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)
            if not free(pt) and not near(pt):
                return False
    return True


def _assemble(pts, segs, chosen, bridges, e, free, start):
    """pts with the edges in chosen moved out by e and the runs in bridges bridged; (new loop, problem or None)."""
    n = len(pts)
    br = {}
    for r in bridges:
        ia, mid, ib, area_poly = _bridge(pts, segs, r, e)
        run_pts = [area_poly[0]] + area_poly[4:][::-1] + [area_poly[3]]
        if free and not _free_area(area_poly, free, run_pts):
            return None, 'it would cut into wood'
        br[ia] = (mid, ib)
    out, i, seen = [], start, 0
    while seen < n:
        a1, _, u1, n1 = segs[i - 1]
        a2, _, u2, n2 = segs[i]
        d1 = e if (i - 1) % n in chosen else 0.0
        d2 = e if i in chosen else 0.0
        p = pts[i]
        if not d1 and not d2:
            new = [p]
        else:
            cr = u1[0] * u2[1] - u1[1] * u2[0]
            if abs(cr) < math.sin(math.radians(8)):  # (nearly) straight on
                if abs(d1 - d2) < 1e-9:
                    nx, ny = n1[0] + n2[0], n1[1] + n2[1]
                    L = math.hypot(nx, ny) or 1.0
                    new = [(p[0] + nx / L * d1, p[1] + ny / L * d1)]
                else:                            # a step: out along the one, then the other
                    new = [(p[0] + n1[0] * d1, p[1] + n1[1] * d1), (p[0] + n2[0] * d2, p[1] + n2[1] * d2)]
            else:
                q1 = (a1[0] + n1[0] * d1, a1[1] + n1[1] * d1)    # line 1: q1 + s u1; line 2: q2 + t u2
                q2 = (a2[0] + n2[0] * d2, a2[1] + n2[1] * d2)
                s_ = ((q2[0] - q1[0]) * u2[1] - (q2[1] - q1[1]) * u2[0]) / cr
                new = [(q1[0] + s_ * u1[0], q1[1] + s_ * u1[1])]
            for q in new:
                if math.hypot(q[0] - p[0], q[1] - p[1]) > 2.5 * e:
                    return None, 'a corner would run too far'
                if free and not (free(q) and free(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2))):
                    return None, 'it would cut into wood'
        out += new
        if i in br:                              # A: then the bridge, then on from B
            mid, ib = br[i]
            out += mid
            seen += (ib - i) % n
            i = ib
            continue
        i = (i + 1) % n
        seen += 1
    out = simplify(out)
    if len(out) < 3 or not is_simple(out):
        return None, 'the shape would cross itself'
    if area(out) < area(pts) - 1e-6:
        return None, 'the shape would shrink'
    return out, None


def run_out(loop, is_open, e, free=None):
    """A pocket's outer loop run on past its open edges by e (mm), so the bit can reach right into the corners where
    the pocket meets the edge (the Origin keeps the whole bit inside a pocket's line). is_open(a, b, normal, e) -> True
    when the strip outside segment a-b (normal side, e wide) is free to cut (outside the board, a hole or a deeper
    pocket); free(pt) -> no wood above the floor there. Each run of open edges is tried on its own, longest first:
      1. moved out by e: a vertex moves to where its two (moved) neighbouring edge lines meet, so a wall next to an
         open edge simply runs on;
      2. else (a small round, e.g. a dogbone, that cannot move out by e) bridged: its two neighbouring walls run on by
         e past it and a straight line joins them, when all of that added area is free to cut.
    Returns (new loop, open runs done, [problem per run that could not be done])."""
    pts = simplify(loop)
    if len(pts) < 3:
        return loop, 0, []
    if area(pts) < 0:
        pts = pts[::-1]
    n = len(pts)
    segs, opn = [], []
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
        nrm = (u[1], -u[0])                      # outward for a counter-clockwise loop
        segs.append((a, b, u, nrm))
        opn.append(bool(is_open(a, b, nrm, e)))
    if not any(opn) or all(opn):                 # nothing open / the whole board is the pocket
        return pts, 0, []
    start = next(i for i in range(n) if not opn[i])
    runs, cur = [], []
    for k in range(1, n + 1):
        i = (start + k) % n
        if opn[i]:
            cur.append(i)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    seglen = lambda i: math.hypot(segs[i][1][0] - segs[i][0][0], segs[i][1][1] - segs[i][0][1])
    runs.sort(key=lambda r: -sum(seglen(i) for i in r))
    chosen, bridges, best, fails, done = set(), [], pts, [], 0
    for r in runs:
        new, why = _assemble(pts, segs, chosen | set(r), bridges, e, free, start)
        if not why:
            chosen |= set(r)
        else:
            new, why2 = _assemble(pts, segs, chosen, bridges + [r], e, free, start)
            if why2:
                fails.append(why)
                continue
            bridges.append(r)
        best, done = new, done + 1
    return best, done, fails


# ------------------------------------------------------------------------------------------- SVG and cut list
def _d(loops, fx, fy):
    """Path data of closed loops (model mm) in SVG coordinates."""
    out = []
    for lp in loops:
        if len(lp) < 2:
            continue
        x, y = fx(lp[0][0]), fy(lp[0][1])
        s = ['M%s %s' % (num(x), num(y))]
        s += ['L%s %s' % (num(fx(p[0])), num(fy(p[1]))) for p in lp[1:]]
        out.append(' '.join(s) + ' Z')
    return ' '.join(out)


def _d_open(lines, fx, fy):
    """Path data of open polylines."""
    out = []
    for ln in lines:
        if len(ln) < 2:
            continue
        out.append('M%s %s ' % (num(fx(ln[0][0])), num(fy(ln[0][1]))) +
                   ' '.join('L%s %s' % (num(fx(p[0])), num(fy(p[1]))) for p in ln[1:]))
    return ' '.join(out)


def _attr(kind):
    c = COLOURS[kind]
    s = 'fill="%s" stroke="%s"' % (c['fill'], c['stroke'])
    if c['stroke'] != 'none':
        s += ' stroke-width="%s"' % num(STROKE_W)
    return s


def _esc(t):
    return (t or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


def svg_text(b, guides=True):
    """The SVG of one board (dict from read_board / tests): 'name', 'thick', 'outline', 'holes', 'pockets'
    [{'depth', 'loops': [outer, islands...], 'runout'}], 'guides' [polylines]. Model mm, y up -> SVG y down: the
    board's outline box starts at (0, 0) top-left; the viewBox holds the run-outs too."""
    x0, y0, x1, y1 = bbox([b['outline']])
    fx = lambda x: x - x0
    fy = lambda y: y1 - y
    allp = [b['outline']] + [lp for p in b['pockets'] for lp in p['loops'][:1]] + \
        ([ln for ln in b['guides']] if guides else [])
    bx0, by0, bx1, by1 = bbox(allp)
    vx, vy, vw, vh = fx(bx0), fy(by1), bx1 - bx0, by1 - by0
    t = b['thick']
    rows = ['<?xml version="1.0" encoding="UTF-8"?>',
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:shaper="%s" width="%smm" height="%smm" '
            'viewBox="%s %s %s %s">' % (SHAPER_NS, num(vw), num(vh), num(vx), num(vy), num(vw), num(vh)),
            '<title>%s</title>' % _esc(b['name']),
            '<desc>%s: %s x %s mm, %s mm thick. Made by NM Shaper Export (NM Joinery). Depths in shaper:cutDepth: '
            'check them on the Origin.</desc>' % (_esc(b['name']), num(x1 - x0, 2), num(y1 - y0, 2), num(t, 2))]
    rows.append('<path id="exterior" %s shaper:cutDepth="%s" d="%s"/>' % (_attr('exterior'), depth_text(t),
                                                                         _d([b['outline']], fx, fy)))
    for i, h in enumerate(b['holes']):
        rows.append('<path id="interior-%d" %s shaper:cutDepth="%s" d="%s"/>' % (i + 1, _attr('interior'),
                                                                                depth_text(t), _d([h], fx, fy)))
    for i, p in enumerate(sorted(b['pockets'], key=lambda p: p['depth'])):
        rows.append('<path id="pocket-%d-%s%s" %s fill-rule="evenodd" shaper:cutDepth="%s" d="%s"/>' % (
            i + 1, depth_text(p['depth']), '-runout' if p.get('runout') else '', _attr('pocket'),
            depth_text(p['depth']), _d(p['loops'], fx, fy)))
    if guides and b['guides']:
        rows.append('<path id="guide-name" %s d="%s"/>' % (_attr('guide'), _d_open(b['guides'], fx, fy)))
    rows.append('</svg>')
    return '\n'.join(rows) + '\n'


def depths(b):
    return sorted({round(p['depth'], 2) for p in b['pockets']})


def summary(boards):
    """'6 boards: 4 with pockets; depths 4, 6 mm (0.157, 0.236 in)'."""
    ok = [b for b in boards if not b.get('skip')]
    if not ok:
        return 'Pick a Lay Flat component or flat boards.'
    n = len(ok)
    wp = [b for b in ok if b['pockets']]
    ds = sorted({d for b in ok for d in depths(b)})
    t = '%d board%s: %d with pockets' % (n, '' if n == 1 else 's', len(wp))
    if ds:
        t += '; depths %s mm (%s in)' % (', '.join(num(d, 2) for d in ds), ', '.join(num(d / 25.4, 3) for d in ds))
    holes = sum(len(b['holes']) for b in ok)
    if holes:
        t += '; %d hole%s' % (holes, '' if holes == 1 else 's')
    skip = [b for b in boards if b.get('skip')]
    if skip:
        t += '. Left out: ' + ', '.join('%s (%s)' % (b['name'], b['skip']) for b in skip)
    warn = sum(len(b['warn']) for b in ok)
    if warn:
        t += '. %d warning%s (see the cut list)' % (warn, '' if warn == 1 else 's')
    return t + '.'


def bit_text(bit):
    if not bit:
        return 'Router bit: none found in the design. Dogbones and slots are drawn for %s.' % mm_in(DEFAULT_BIT, 2)
    if bit.get('label'):
        return 'Router bit: %s, %s (from %s)' % (bit['label'], mm_in(bit['mm'], 2), bit['param'])
    return 'Router bit: %s (from %s, no tool named)' % (mm_in(bit['mm'], 2), bit['param'])


def cutlist_text(prefix, boards, names, doc='', when=None, guides=True):
    """The cut list: per board its file, size, the cuts in cutting order with their depths, its bit and warnings."""
    when = when or datetime.date.today()
    rows = ['NM Shaper Export - %s - %s' % (prefix, when.strftime('%d %b %Y')),
            'Design: %s' % doc if doc else None,
            'One SVG per board, in mm. Cut types by colour; each shape carries its depth (shaper:cutDepth).',
            'Encoded depths need Origin software "Jenner" or newer; on older software type each depth on the tool.',
            'CHECK EVERY DEPTH ON THE ORIGIN BEFORE YOU CUT, and that the bit in the Origin is the bit named below.',
            'Cut order per board: pockets first, then interior cuts (holes), then the exterior (the outline) last.',
            'Through cuts are set to the board thickness: add a little on the tool if your work surface allows.',
            '']
    rows = [r for r in rows if r is not None]
    for b, fn in zip(boards, names):
        if b.get('skip'):
            rows += ['%s: left out (%s)' % (b['name'], b['skip']), '']
            continue
        x0, y0, x1, y1 = bbox([b['outline']])
        w, h, t = x1 - x0, y1 - y0, b['thick']
        rows.append('%s   (%s)' % (b['name'], fn))
        rows.append('  Size %s x %s mm (%s x %s in), %s thick' % (num(w, 1), num(h, 1), num(w / 25.4, 3),
                                                                 num(h / 25.4, 3), mm_in(t)))
        rows.append('  ' + bit_text(b.get('bit')))
        k = 1
        by = {}
        for p in b['pockets']:
            by.setdefault(round(p['depth'], 2), []).append(p)
        for d in sorted(by):
            ps = by[d]
            ro = sum(1 for p in ps if p.get('runout'))
            rows.append('  %d. Pocket %s deep: %d shape%s%s' % (
                k, mm_in(d, 2), len(ps), '' if len(ps) == 1 else 's',
                ' (%d run%s past the edge, by %s)' % (ro, '' if ro == 1 else 's', mm_in(b['run'], 1)) if ro else ''))
            k += 1
        if b['holes']:
            rows.append('  %d. Interior (through) %s deep: %d hole%s' % (k, mm_in(t, 2), len(b['holes']),
                                                                        '' if len(b['holes']) == 1 else 's'))
            k += 1
        rows.append('  %d. Exterior (through) %s deep: the outline' % (k, mm_in(t, 2)))
        if guides and b['guides']:
            rows.append('     Guide (not cut): the part name / marks, in blue')
        for wn in b['warn']:
            rows.append('  ! ' + wn)
        for nt in b.get('notes', []):
            rows.append('  - ' + nt)
        rows.append('')
    return '\n'.join(rows)


# ------------------------------------------------------------------------------------------- reading the boards
def _nz(f):
    try:
        return f.evaluator.getNormalAtPoint(f.pointOnFace)[1].z
    except Exception:
        return 0.0


def _ends_at(pts, a, c, tol=1e-4):
    d = lambda p, q: math.sqrt((p.x - q.x) ** 2 + (p.y - q.y) ** 2 + (p.z - q.z) ** 2)
    s, e = pts[0], pts[-1]
    return (d(s, a) < tol and d(e, c) < tol) or (d(s, c) < tol and d(e, a) < tol)


def edge_points(e, body):
    """Points (Point3D, model space, cm) along an edge from its start vertex to its end vertex."""
    a, c = e.startVertex.geometry, e.endVertex.geometry          # vertices: in the model's space
    if isinstance(e.geometry, adsk.core.Line3D):
        return [a, c]
    ev = e.evaluator
    ok, p0, p1 = ev.getParameterExtents()
    ok2, pts = ev.getStrokes(p0, p1, CHORD) if ok else (False, [])
    if not ok2 or len(pts) < 2:
        raise ValueError('could not read an edge')
    pts = list(pts)
    # strokes can come in the component's own space (nm_sheet.board_outline): move them by the occurrence then
    if not _ends_at(pts, a, c) and body.assemblyContext:
        m = body.assemblyContext.transform2
        moved = []
        for p in pts:
            p = p.copy()
            p.transformBy(m)
            moved.append(p)
        pts = moved
    if not _ends_at(pts, a, c):
        raise ValueError('could not read a curved edge where it lies')
    if pts[0].distanceTo(a) > pts[0].distanceTo(c) and a.distanceTo(c) > 1e-6:
        pts = pts[::-1]
    return pts


def loop_poly(lp, body):
    """A face loop as a closed polygon [(x, y)] in mm (seen from above)."""
    out = []
    for ce in lp.coEdges:
        pts = edge_points(ce.edge, body)
        if ce.isOpposedToEdge:
            pts = pts[::-1]
        q = [(p.x * 10, p.y * 10) for p in pts]
        if out and math.hypot(q[0][0] - out[-1][0], q[0][1] - out[-1][1]) < 1e-3:
            q = q[1:]
        out += q
    return simplify(out)


def face_info(f, body):
    outer, inner = None, []
    for lp in f.loops:
        p = loop_poly(lp, body)
        if lp.isOuter:
            outer = p
        else:
            inner.append(p)
    return {'z': f.boundingBox.minPoint.z * 10, 'outer': outer, 'inner': inner, 'area': f.area, 'box': bbox([outer])}


def covers(fi, pt):
    b = fi.get('box')
    if b and not (b[0] - 1e-6 <= pt[0] <= b[2] + 1e-6 and b[1] - 1e-6 <= pt[1] <= b[3] + 1e-6):
        return False
    return inside(pt, fi['outer']) and not any(inside(pt, h) for h in fi['inner'])


def height_at(faces, pt):
    """The highest flat face (up or down) over a point, or None: nothing there (outside the board or a through hole)."""
    zs = [fi['z'] for fi in faces if covers(fi, pt)]
    return max(zs) if zs else None


def _dish_face(f, bb, inset=0.1):
    """A curved face that looks up and lies inside the board (a scooped pull), not along its edge (a roundover): its
    box is at least inset (cm) inside the board's box, below the top and above the bottom."""
    try:
        if isinstance(f.geometry, adsk.core.Plane):
            return False
        a = f.boundingBox
        return (a.minPoint.x > bb.minPoint.x + inset and a.maxPoint.x < bb.maxPoint.x - inset and
                a.minPoint.y > bb.minPoint.y + inset and a.maxPoint.y < bb.maxPoint.y - inset and
                a.minPoint.z > bb.minPoint.z + 1e-4 and a.maxPoint.z <= bb.maxPoint.z + 1e-4)
    except Exception:
        return False


def read_board(body, wires=(), bit=None, fast=False):
    """A laid-flat board as a dict for svg_text / cutlist_text. 'skip': why it cannot be exported. fast: no run-outs
    (the dialog's summary)."""
    b = {'name': body.name, 'warn': [], 'notes': [], 'bit': bit, 'holes': [], 'pockets': [], 'guides': []}
    bb = body.boundingBox
    z0, z1 = bb.minPoint.z * 10, bb.maxPoint.z * 10
    b['thick'] = z1 - z0
    planes = [f for f in body.faces if isinstance(f.geometry, adsk.core.Plane)]
    if not planes:
        b['skip'] = 'no flat face'
        return b
    big = max(planes, key=lambda f: f.area)
    if abs(_nz(big)) < 0.999:
        b['skip'] = 'not lying flat: lay it flat first (NM Lay Flat)'
        return b
    ups, downs, sloped, dish = [], [], 0, 0
    for f in body.faces:
        nz = _nz(f)
        if isinstance(f.geometry, adsk.core.Plane) and nz > 0.999:
            ups.append(f)
        elif isinstance(f.geometry, adsk.core.Plane) and nz < -0.999:
            downs.append(f)
        elif nz > 0.05 and _dish_face(f, bb):
            dish += 1
        elif abs(nz) > 0.01:
            sloped += 1
    zf = lambda f: f.boundingBox.minPoint.z * 10
    tops = [f for f in ups if abs(zf(f) - z1) < ZTOL]
    bots = [f for f in downs if abs(zf(f) - z0) < ZTOL]
    floors = [f for f in ups if z0 + ZTOL < zf(f) < z1 - ZTOL]
    ceilings = [f for f in downs if z0 + ZTOL < zf(f) < z1 - ZTOL]
    if not tops or not bots:
        b['skip'] = 'no flat top and bottom'
        return b
    info = {f.entityToken: face_info(f, body) for f in ups + downs}
    allf = list(info.values())
    # the outline seen from above: the bottom (or the top, when the work below runs out the edge) holding every face
    cands = [max(bots, key=lambda f: f.area), max(tops, key=lambda f: f.area)]
    ext = None
    for f in cands:
        o = info[f.entityToken]['outer']
        if all(inside(p, o) or on_line(p, o, 0.02) for fi in allf for p in fi['outer']):
            ext = f
            break
    if ext is None:
        ext = max(cands, key=lambda f: abs(area(info[f.entityToken]['outer'])))
        b['warn'].append('Its outline could not be read exactly (work on both faces runs out the edge): check the '
                         'outline in the SVG.')
    if len(bots) > 1:
        b['warn'].append('Its bottom is in %d pieces (a groove right across the face that is down?).' % len(bots))
    E = info[ext.entityToken]
    b['outline'] = E['outer']
    # holes right through: a hole of the outline face that no other flat face covers
    for h in E['inner']:
        pt = interior_point(h)
        if not any(covers(fi, pt) for fi in allf if fi is not E):
            b['holes'].append(h)                 # (a pocket from below is covered by its ceiling: warned below)
    run = max(RUN_MIN, (bit['mm'] if bit else DEFAULT_BIT) / 2 + 1.0)
    b['run'] = run

    def is_open(zfl):
        def f(a, c, nrm, e):
            # free to cut: at points across the strip beside the edge, no wood above this floor
            for s in (0.1, 0.3, 0.5, 0.7, 0.9):
                for k in (0.05, e * 0.5, e):
                    pt = (a[0] + (c[0] - a[0]) * s + nrm[0] * k, a[1] + (c[1] - a[1]) * s + nrm[1] * k)
                    h = height_at(allf, pt)
                    if h is not None and h > zfl + ZTOL:
                        return False
            return True
        return f

    def free(zfl):
        return lambda pt: (lambda h: h is None or h <= zfl + ZTOL)(height_at(allf, pt))
    hidden, failed = 0, []
    for f in floors:
        fi = info[f.entityToken]
        pt = interior_point(fi['outer']) if not fi['inner'] else _inside_region(fi)
        if any(covers(c, pt) and c['z'] > fi['z'] + ZTOL for c in (info[g.entityToken] for g in ceilings)):
            hidden += 1                          # wood above it: not reachable from the top
            continue
        islands = []
        for h in fi['inner']:
            q = interior_point(h)
            hz = height_at([x for x in allf if x is not fi], q)
            if hz is not None and hz > fi['z'] + ZTOL:
                islands.append(h)                # wood that stays higher inside the pocket
        if fast:
            outer, moved = fi['outer'], 0
        else:
            outer, moved, fails = run_out(fi['outer'], is_open(fi['z']), run, free(fi['z']))
            failed += fails
        b['pockets'].append({'depth': z1 - fi['z'], 'loops': [outer] + islands, 'runout': bool(moved),
                             'islands': len(islands)})
    if failed:
        b['warn'].append('%d place%s where a pocket runs out of the board (round a curve or a dogbone) could not be '
                         'run past the edge (%s): the bit leaves a small round of wood in the corners there; clean '
                         'them with a chisel.' % (len(failed), '' if len(failed) == 1 else 's', failed[0]))
    isl = sum(p['islands'] for p in b['pockets'])
    if isl:
        b['warn'].append('%d island%s (wood left standing inside a pocket): check the Origin leaves %s.' % (
            isl, '' if isl == 1 else 's', 'it' if isl == 1 else 'them'))
    if hidden:
        b['warn'].append('%d pocket floor%s under wood (cut from the side): not in the SVG.' % (
            hidden, '' if hidden == 1 else 's'))
    if ceilings:
        b['warn'].append('%d face%s on the underside (work on the face that is down, e.g. a groove there): the Origin '
                         'cuts from the top only, not in the SVG. Turn the board over for %s.' % (
                             len(ceilings), '' if len(ceilings) == 1 else 's', 'it' if len(ceilings) == 1 else 'them'))
    if dish:
        b['warn'].append('Scooped finger pull (a 3D dish, %d curved face%s): not in the SVG, the Origin cuts flat '
                         'floors only and any flat pocket of its outline would cut below the dish where it is shallow. '
                         'Cut it on the CNC (NM Sheet Setup: "Scooped pull"), or carve and sand it by hand; or untick '
                         'Scooped pull in the box for the flat slot, which the Origin cuts.' % (dish, '' if dish == 1 else 's'))
    if sloped:
        b['warn'].append('%d sloped or curved face%s (a roundover, a chamfer, a V-groove): not in the SVG.' % (
            sloped, '' if sloped == 1 else 's'))
    # guides: the engraved name and marks, when they lie on the top
    down = 0
    for w in wires:
        segs = []
        for e in w.edges:
            pts = edge_points(e, w)
            if all(abs(p.z * 10 - z1) < 0.05 for p in pts):
                segs.append([(p.x * 10, p.y * 10) for p in pts])
            elif all(abs(p.z * 10 - z0) < 0.05 for p in pts):
                down += 1
        b['guides'] += _chain(segs)
    if down:
        b['notes'].append('Its name / marks are on the face that is down: not shown (the file name says which board).')
    return b


def _inside_region(fi):
    """A point inside a face's outer loop and outside its holes."""
    o = fi['outer']
    x0, y0, x1, y1 = bbox([o])
    for k in range(1, 20):
        for j in range(1, 20):
            p = (x0 + (x1 - x0) * j / 20.0, y0 + (y1 - y0) * k / 20.0)
            if covers(fi, p):
                return p
    return interior_point(o)


def _chain(segs, tol=1e-3):
    """Joins line pieces that meet end to start into polylines (a shorter file)."""
    out = []
    for s in segs:
        if out and math.hypot(out[-1][-1][0] - s[0][0], out[-1][-1][1] - s[0][1]) < tol:
            out[-1] += s[1:]
        else:
            out.append(list(s))
    return out


# ------------------------------------------------------------------------------------------- what was picked
def _flat_feature(comp):
    try:
        for cf in comp.features.customFeatures:
            if cf.definition and cf.definition.id == 'NMWoodworks.Flat':
                return cf
    except Exception:
        pass
    return None


def _sheet_re():
    try:
        import nm_sheet
        return nm_sheet.SHEET_RE
    except Exception:
        return re.compile(r'^(Sheet (\d+)|Leftover .+?) - ([\d.]+) mm(?: \([^()]*\))*$')


def _bodies_of(occ, out):
    for b in occ.bRepBodies:
        if b.isVisible:
            out.append(b)
    for c in occ.childOccurrences:
        if c.isVisible:
            _bodies_of(c, out)


def picked(entities):
    """[(board body, [its wire bodies], job name)] from the picks: a Lay Flat component = its boards (not the sheet
    bodies), any other component = its visible solid bodies, a body = itself. Each board once."""
    import nm_engrave as ne
    sre = _sheet_re()
    out, seen = [], set()
    for e in entities:
        if isinstance(e, adsk.fusion.Occurrence):
            bs = []
            _bodies_of(e, bs)
            n = e.component.name
            job = n[5:] if ne.is_flat_comp(e.component) and n.startswith('Flat ') else n
        elif isinstance(e, adsk.fusion.BRepBody):
            ctx = e.assemblyContext
            bs = [e] + ([w for w in ctx.bRepBodies if not w.isSolid] if ctx else
                        [w for w in e.parentComponent.bRepBodies if not w.isSolid])
            n = ctx.component.name if ctx else e.parentComponent.name
            job = n[5:] if n.startswith('Flat ') else n
        else:
            continue
        solids = [b for b in bs if b.isSolid and not sre.match(b.name)]
        wires = [b for b in bs if not b.isSolid]
        for b in solids:
            k = ((b.assemblyContext.fullPathName if b.assemblyContext else ''), b.name)
            if k in seen:
                continue
            seen.add(k)
            mine = [w for w in wires if ne.board_of(w.name) == b.name and
                    (w.assemblyContext.fullPathName if w.assemblyContext else '') == k[0]]
            out.append((b, mine, job))
    return out


def _made_prefix(des, occ_name):
    """The parameter prefix of the NM Drawer / Small Box / Cabinet that made the occurrence, or None."""
    try:
        for comp in des.allComponents:
            for cf in comp.features.customFeatures:
                try:
                    if cf.definition.id != 'nmjMade':
                        continue
                    cv = cf.customNamedValues
                    if occ_name in json.loads(cv.value('occs') or '[]'):
                        return cv.value('pre')
                except Exception:
                    pass
    except Exception:
        pass
    return None


def bit_of(des, src):
    """{'mm', 'param', 'label'} of the bit the board was drawn for: its box's <name>_bit, else nmj_bit; or None."""
    up = des.userParameters
    names = []
    try:
        occ = src.assemblyContext if src is not None else None
        while occ is not None and occ.assemblyContext is not None:
            occ = occ.assemblyContext
        pre = _made_prefix(des, occ.name) if occ is not None else None
        if pre:
            names.append(pre + 'bit')
    except Exception:
        pass
    names.append('nmj_bit')
    for n in names:
        p = up.itemByName(n)
        if p is None:
            continue
        lab = ''
        m = re.match(r'^router bit (T\d+:.*?)(?:, measured.*?)? \(dogbones', p.comment or '')
        if m:
            lab = m.group(1)
        return {'mm': p.value * 10, 'param': n, 'label': lab}
    return None


def source_of(body):
    """The board a Lay Flat copy was made from (same name in the Lay Flat feature's sources), or the body itself."""
    try:
        import nm_engrave as ne
        ctx = body.assemblyContext
        comp = ctx.component if ctx else body.parentComponent
        if not ne.is_flat_comp(comp):
            return body
        cf = _flat_feature(comp)
        if cf is None:
            return None
        deps = sorted((d for d in cf.dependencies if re.match(r'^b\d+$', d.id)), key=lambda d: int(d.id[1:]))
        srcs = [d.entity for d in deps]
        bfs = [f for f in comp.features.baseFeatures if f.name == 'Flat boards']
        if bfs:
            bf = bfs[0]
            for i in range(min(bf.bodies.count, len(srcs))):
                if bf.bodies.item(i).name == body.name:
                    return srcs[i]
        for s in srcs:
            if s is not None and s.name == body.name:
                return s
    except Exception:
        pass
    return None


def read_all(entities, fast=False):
    des = nm.design()
    out = []
    for body, wires, job in picked(entities):
        try:
            b = read_board(body, wires, bit_of(des, source_of(body)), fast)
        except Exception as ex:
            nm.log('shaper export: %s not read:\n%s' % (body.name, traceback.format_exc()))
            b = {'name': body.name, 'skip': 'could not be read (%s)' % ex}
        b['job'] = job
        out.append(b)
    return out


# ------------------------------------------------------------------------------------------- files
def load_last():
    o = {'folder': DEFAULT_FOLDER, 'names': True}
    try:
        with open(LAST_FILE) as f:
            d = json.load(f)
        if isinstance(d.get('folder'), str) and d['folder'].strip():
            o['folder'] = d['folder']
        if isinstance(d.get('names'), bool):
            o['names'] = d['names']
    except Exception:
        pass
    return o


def save_last(o):
    try:
        with open(LAST_FILE, 'w') as f:
            json.dump(o, f, indent=1)
    except Exception as e:
        if nm:
            nm.log('shaper export: last settings not saved: %s' % e)


def write_all(folder, prefix, boards, guides=True, doc='', when=None):
    """Writes the SVGs and the cut list. Returns ([svg paths], cut list path)."""
    folder = os.path.expanduser(folder)
    os.makedirs(folder, exist_ok=True)
    ok = [b for b in boards if not b.get('skip')]
    names = file_names(prefix, [b['name'] for b in ok])
    paths = []
    for b, fn in zip(ok, names):
        p = os.path.join(folder, fn)
        with open(p, 'w', encoding='utf-8') as f:
            f.write(svg_text(b, guides))
        paths.append(p)
    it = iter(names)
    all_names = [('' if b.get('skip') else next(it)) for b in boards]
    cl = os.path.join(folder, '%s cut list.txt' % safe_name(prefix))
    with open(cl, 'w', encoding='utf-8') as f:
        f.write(cutlist_text(prefix, boards, all_names, doc, when, guides))
    return paths, cl


# ------------------------------------------------------------------------------------------- show / hide the button
def shown():
    """NM Sheet Setup's tick "Show NM Shaper Export" (default on)."""
    try:
        with open(SHOW_FILE) as f:
            v = json.load(f).get(SHOW_KEY, True)
        return bool(v)
    except Exception:
        return True


def set_shown(on):
    """Adds or removes the button in SOLID > CREATE at once (the command stays defined)."""
    ui = adsk.core.Application.get().userInterface
    panel = ui.allToolbarPanels.itemById(PANEL_ID)
    if not panel:
        return False
    ctl = panel.controls.itemById(CMD_ID)
    if on and not ctl:
        d = ui.commandDefinitions.itemById(CMD_ID)
        if d:
            panel.controls.addCommand(d)
    elif not on and ctl:
        ctl.deleteMe()
    return True


# ------------------------------------------------------------------------------------------- dialog
state = {'boards': [], 'auto_prefix': True, 'auto_val': ''}


def _picks(inputs):
    s = inputs.itemById('sel')
    return [s.selection(i).entity for i in range(s.selectionCount)]


def _doc():
    try:
        return re.sub(r' v\d+$', '', adsk.core.Application.get().activeDocument.name).strip()
    except Exception:
        return ''


def _refresh(inputs):
    boards = read_all(_picks(inputs), fast=True)
    state['boards'] = boards
    if state['auto_prefix']:
        jobs = [b['job'] for b in boards if b.get('job')]
        want = jobs[0] if jobs else (_doc() or 'Shaper')
        p = inputs.itemById('prefix')
        state['auto_val'] = want
        if p.value != want:
            p.value = want
    t = summary(boards)
    box = inputs.itemById('info')
    if box.formattedText != t:
        box.formattedText = t


class Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False
            cmd.okButtonText = 'Write SVGs'
            cmd.setDialogInitialSize(440, 360)
            inputs = cmd.commandInputs
            o = load_last()
            state.update(boards=[], auto_prefix=True, auto_val='')
            s = inputs.addSelectionInput('sel', 'Boards', 'Pick a Lay Flat component or flat boards')
            s.addSelectionFilter('Occurrences')
            s.addSelectionFilter('SolidBodies')
            s.setSelectionLimits(1, 0)
            s.tooltip = ('A Lay Flat component ("Flat ...", from NM Lay Flat): all its boards. Or single boards that '
                         'lie flat, work face up.')
            try:                                  # picked before starting, else the only Lay Flat component
                for i in range(nm.ui.activeSelections.count):
                    e = nm.ui.activeSelections.item(i).entity
                    if isinstance(e, (adsk.fusion.Occurrence, adsk.fusion.BRepBody)):
                        s.addSelection(e)
                if not s.selectionCount:
                    import nm_engrave as ne
                    root = nm.design().rootComponent
                    fl = [x for x in root.allOccurrences if ne.is_flat_comp(x.component) and x.isVisible
                          and not ne.in_flat(x.assemblyContext)]
                    if len(fl) == 1:
                        s.addSelection(fl[0])
            except Exception:
                pass
            f = inputs.addStringValueInput('folder', 'Folder', o['folder'])
            f.tooltip = 'Where the SVG files and the cut list go. The folder is made if needed.'
            inputs.addBoolValueInput('browse', 'Choose folder', False, '', False).tooltip = 'Pick the folder.'
            p = inputs.addStringValueInput('prefix', 'File name', '')
            p.tooltip = 'Start of each file name: "<this>-<board>.svg". Default: the job (Lay Flat) name.'
            n = inputs.addBoolValueInput('names', 'Names as guides', True, '', o['names'])
            n.tooltip = ('The engraved part name (NM Engrave) goes in as a blue guide, so you see which board it is. '
                         'Never cut. No engraved name: the file name says which board.')
            inputs.addTextBoxCommandInput('info', '', '', 4, True).isFullWidth = True
            _refresh(inputs)
            for ev, h in ((cmd.inputChanged, Changed()), (cmd.validateInputs, Validate()), (cmd.execute, Execute())):
                ev.add(h)
                nm.handlers.append(h)
        except Exception:
            nm.log('shaper export dialog failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Shaper Export failed:\n' + traceback.format_exc())


class Changed(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        try:
            inputs = args.input.parentCommand.commandInputs
            iid = args.input.id
            if iid == 'browse':
                dlg = nm.ui.createFolderDialog()
                dlg.title = 'Folder for the Shaper SVG files'
                if dlg.showDialog() == adsk.core.DialogResults.DialogOK:
                    inputs.itemById('folder').value = dlg.folder
                return
            if iid == 'prefix':
                v = inputs.itemById('prefix').value.strip()     # typed by hand: keep it; emptied: fill in again
                state['auto_prefix'] = not v or v == state['auto_val']
                return
            if iid == 'sel':
                _refresh(inputs)
        except Exception:
            nm.log('shaper export dialog:\n' + traceback.format_exc())


class Validate(adsk.core.ValidateInputsEventHandler):
    def notify(self, args):
        try:
            i = args.inputs
            args.areInputsValid = (any(not b.get('skip') for b in state['boards']) and
                                   bool(i.itemById('folder').value.strip()) and bool(i.itemById('prefix').value.strip()))
        except Exception:
            args.areInputsValid = False


class Execute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            i = args.command.commandInputs
            folder = i.itemById('folder').value.strip()
            prefix = i.itemById('prefix').value.strip()
            guides = i.itemById('names').value
            save_last({'folder': folder, 'names': guides})
            boards = read_all(_picks(i))
            paths, cl = write_all(folder, prefix, boards, guides, _doc())
            warn = sum(len(b.get('warn', [])) for b in boards if not b.get('skip'))
            msg = ('%d SVG file%s and the cut list written to:\n%s\n\n%s' % (
                len(paths), '' if len(paths) == 1 else 's', os.path.expanduser(folder), summary(boards)))
            if warn:
                msg += '\n\nRead the warnings in "%s".' % os.path.basename(cl)
            msg += '\n\nCheck every depth on the Origin before you cut.'
            nm.log('shaper export: %d files in %s' % (len(paths), folder))
            nm.ui.messageBox(msg, 'NM Shaper Export')
        except Exception:
            nm.log('shaper export failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Shaper Export failed:\n' + traceback.format_exc())


def register(mod):
    global nm
    nm = mod
    unregister(mod)                             # button + definition: a button left on a deleted definition is dead
    c = nm.ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'NM Shaper Export',
        'Every flat board as an SVG for the Shaper Origin, in one go: outline, holes and pockets with their depths, '
        'the part name as a guide. Plus a cut list. (Hide it: NM Sheet Setup, Show NM Shaper Export.)',
        os.path.join(HERE, 'resources', 'create'))
    h = Created()
    c.commandCreated.add(h)
    nm.handlers.append(h)
    if shown():
        set_shown(True)


def unregister(mod):
    ui = mod.ui
    panel = ui.allToolbarPanels.itemById(PANEL_ID)
    if panel and panel.controls.itemById(CMD_ID):
        panel.controls.itemById(CMD_ID).deleteMe()
    d = ui.commandDefinitions.itemById(CMD_ID)
    if d:
        d.deleteMe()
