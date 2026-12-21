"""
NM Job Sheet (22 Dec 2026): one HTML page per G-code file NM Sheet Setup posts, next to it (same base name + .html),
for the garage: on the phone (Files / Dropbox preview: no scripts, so the tabs are CSS only) or on paper (the print
style shows every tab stacked, white background).

Tabs: "Before you cut" (zero rule, stock, every tool as number + full description, rpm / feeds as the file runs them,
estimated run time, hold-down, pre-flight lines), "Sheet map" (the stock to scale as the machine sees it, front-left
origin at the bottom left, each board numbered, holes and cut-outs, the tabs where the file lifts over them, the
offcut line), "Parts" (number, name, size, holes, tabs, notes), "Assembly" (21 Dec 2026: the suggested glue-up order
from nm_assembly, each board on this sheet with its map number, the rest "(other sheet)"; only when NM Sheet Setup's
"Assembly order on the job sheet" is ticked) and "Checks" (every read-back and pre-flight line).

Part numbers: front to back in rows, left to right in a row (number_order()). A board joins the current row when its
front edge lies in front of the middle of the row's first board; else it starts the next row.

Pure Python (no Fusion import): NM Sheet Setup gathers the design data (nm_sheet.sheet_data) and calls write(); the
G-code itself is read here with nm_gcheck's reader (run time, feeds, the tabs as cut). Offline tests call it directly.
"""
import html, math, os, re, subprocess, sys, tempfile, time

RAPID_XY_IN = 600.0         # in/min: Avid PRO rapid in X and Y (each axis on its own)
RAPID_Z_IN = 200.0          # in/min: Avid PRO rapid in Z
ALLOW = 0.10                # run time allowance on top of the moves (acceleration, corners, tool change)
GENERATOR = 'NM Job Sheet'  # <meta name="generator">: a job sheet of ours (it may be overwritten by the same job)
DNC = 'DO-NOT-CUT-'
TAB_REACH_MM = 3.0          # a tab lift within the bit radius + this of a board's (or hole's) edge belongs to it
BIT_MM = 6.35               # the bit when the file does not say
NUMBER_RULE = ('Numbers run front to back in rows, left to right within a row (as you stand at the front of the '
               'machine). A board joins the row when its front edge is in front of the middle of the row\'s first '
               'board.')

C = {'bg': '#0a0c0f', 'surface': '#10131a', 'panel': '#151922', 'border': '#1e2535', 'text': '#c8d4e8',
     'dim': '#4a5568', 'red': '#f43f5e', 'yellow': '#fbbf24', 'green': '#4ade80', 'blue': '#38bdf8',
     'purple': '#a78bfa', 'white': '#e2e8f0', 'grey': '#64748b'}


def esc(t):
    return html.escape(str(t), quote=True)


def _g(v, nd=1):
    """A number with at most nd decimals, no trailing zeros after the point ('12000', '6', '39.8')."""
    try:
        t = '%.*f' % (nd, float(v))
    except (TypeError, ValueError):
        return '?'
    return t.rstrip('0').rstrip('.') if '.' in t else t


def _in(mm):
    return '%s"' % _g(mm / 25.4, 2)


# ------------------------------------------------------------------------------------------------- geometry
def loop_points(pieces):
    """nm_tabs pieces [(kind, [(x, y)...])] -> one closed polygon [(x, y)] in loop order (nm_tabs.chain first)."""
    if not pieces:
        return []
    try:
        import nm_tabs
        pieces = nm_tabs.chain(pieces)
    except Exception:
        pass
    pts = []
    for _, ps in pieces:
        for p in ps:
            if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 1e-6:
                pts.append((float(p[0]), float(p[1])))
    if len(pts) > 1 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-6:
        pts.pop()
    return pts


def _seg_dist(x, y, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / L))
    px, py = a[0] + t * dx, a[1] + t * dy
    return math.hypot(x - px, y - py), (px, py), (dx, dy)


def nearest(poly, x, y):
    """(distance, foot point, segment direction) from (x, y) to the closed polygon."""
    best = (float('inf'), (x, y), (1.0, 0.0))
    for i in range(len(poly)):
        r = _seg_dist(x, y, poly[i], poly[(i + 1) % len(poly)])
        if r[0] < best[0]:
            best = r
    return best


def inside(poly, x, y):
    c = False
    n = len(poly)
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            c = not c
    return c


def _thin(poly, n=240):
    """At most about n points of the polygon (for the label search only; the drawing keeps them all)."""
    k = max(1, len(poly) // n)
    return poly[::k] if k > 1 else poly


def label_spot(poly, holes, box, grid=14):
    """(x, y, clearance): the point of the board farthest from its edges and holes, on a grid over its box and then
    a finer one round the best (so a number never lands in a cut-out or across a slot). Polygons less than 3 points:
    the middle of the box, clearance half its smaller side."""
    x0, y0, x1, y1 = box
    if len(poly) < 3:
        return (x0 + x1) / 2, (y0 + y1) / 2, min(x1 - x0, y1 - y0) / 2
    P = _thin(poly)
    Hs = [_thin(h) for h in holes if len(h) >= 3]

    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2

    def clear(x, y):
        """Clearance, less a little for the distance from the box middle (a long board's number sits in its middle)."""
        if not inside(P, x, y) or any(inside(h, x, y) for h in Hs):
            return -1.0
        c = min([nearest(P, x, y)[0]] + [nearest(h, x, y)[0] for h in Hs])
        return c - 0.02 * math.hypot(x - cx, y - cy)
    best = (-1.0, (x0 + x1) / 2, (y0 + y1) / 2)
    for gx in range(grid + 1):
        for gy in range(grid + 1):
            x, y = x0 + (x1 - x0) * (gx + 0.5) / (grid + 1), y0 + (y1 - y0) * (gy + 0.5) / (grid + 1)
            c = clear(x, y)
            if c > best[0]:
                best = (c, x, y)
    sx, sy = (x1 - x0) / (grid + 1), (y1 - y0) / (grid + 1)
    c0, bx, by = best
    for gx in range(-3, 4):
        for gy in range(-3, 4):
            x, y = bx + sx * gx / 3.5, by + sy * gy / 3.5
            c = clear(x, y)
            if c > best[0]:
                best = (c, x, y)
    c, x, y = best
    c = min([nearest(P, x, y)[0]] + [nearest(h, x, y)[0] for h in Hs]) if c >= 0 else 0.0
    return x, y, c


def number_order(boxes):
    """Board indices in part-number order (NUMBER_RULE). boxes: [(x0, y0, x1, y1)] mm, the stock's XY."""
    idx = sorted(range(len(boxes)), key=lambda i: (boxes[i][1], boxes[i][0]))
    rows = []
    for i in idx:
        if rows and boxes[i][1] < rows[-1]['mid'] - 1e-9:
            rows[-1]['items'].append(i)
        else:
            rows.append({'mid': (boxes[i][1] + boxes[i][3]) / 2, 'items': [i]})
    out = []
    for r in rows:
        out += sorted(r['items'], key=lambda i: (boxes[i][0], boxes[i][1]))
    return out


def part_numbers(boxes):
    """{board index: part number} as the map and the Parts tab number them (layout(): number_order). NM Sheet Setup
    uses it to give the assembly order the same numbers (21 Dec 2026)."""
    return {i: k + 1 for k, i in enumerate(number_order(boxes))}


def finger_tips(pieces):
    """How many finger tips the outline has (nm_tabs' rule: a straight run on a side line shorter than TIP_MAX_MM with
    outside corners at both ends), and whether it has inside corners at all (notches, finger slots)."""
    try:
        import nm_tabs
        lp = nm_tabs.chain(pieces)
        rs = nm_tabs.runs(lp)
        x0, y0, x1, y1 = nm_tabs.box_of(lp)
        on = lambda p, q: (abs(p[0] - q[0]) < 0.05 and (abs(p[0] - x0) < 0.05 or abs(p[0] - x1) < 0.05)) or \
            (abs(p[1] - q[1]) < 0.05 and (abs(p[1] - y0) < 0.05 or abs(p[1] - y1) < 0.05))
        notched = any(not (r['ok_a'] and r['ok_b']) for r in rs)
        if not notched:                         # a plain outline (a small rectangle's sides are short, not tips)
            return 0, False
        tips = sum(1 for r in rs if r['len'] < nm_tabs.TIP_MAX_MM and r['ok_a'] and r['ok_b'] and on(r['a'], r['b']))
        return tips, notched
    except Exception:
        return 0, False


# ------------------------------------------------------------------------------------------------- G-code
def read_gcode(path, d):
    """What the job sheet takes from the posted file: run time, feeds, tabs as cut, tools used. Never raises: an
    unreadable file gives {'err': text}."""
    try:
        import nm_gcheck as G
        prog = G.read(path)
    except Exception as e:
        return {'err': 'could not read the G-code: %s' % e}
    out = {'units': prog.get('units') or 'mm', 'desc': prog.get('desc') or {}, 'used': G.tools_used(prog)}
    rxy = float(d.get('rapid_xy') or RAPID_XY_IN) * 25.4
    rz = float(d.get('rapid_z') or RAPID_Z_IN) * 25.4
    try:
        out['time'] = G.run_time(prog, rxy, rz)
    except Exception as e:
        out['time_err'] = str(e)
    try:
        out['feeds'] = G.tool_feeds(prog)
    except Exception:
        out['feeds'] = {}
    cut = d.get('cut_tool')
    if cut is None:
        try:
            cut = G.through_tool(prog)
        except Exception:
            cut = None
    out['cut'] = cut
    dia = (prog['tools'].get(cut) or {}).get('dia') if cut is not None else None
    out['dia'] = float(d.get('cut_dia') or dia or BIT_MM)
    try:
        out['tabs'] = G.tab_spots(prog, cut) if cut is not None else []
    except Exception:
        out['tabs'] = []
    return out


def time_text(t, d):
    """('about 44 min', 'explanation') from run_time()."""
    tot = t['total_s'] * (1 + ALLOW)
    m = tot / 60.0
    big = ('%d h %02d min' % (int(m // 60), int(round(m % 60)))) if m >= 60 else '%d min' % max(1, int(round(m)))
    why = ('estimate: %s min of moves (feed moves %s min at their F, rapids %s min at %s in/min XY and %s in/min Z) + '
           '%d %% = %s min. No acceleration; tool changes and dwells not counted.'
           % (_g(t['total_s'] / 60), _g(t['feed_s'] / 60), _g(t['rapid_s'] / 60),
              _g(d.get('rapid_xy') or RAPID_XY_IN, 0), _g(d.get('rapid_z') or RAPID_Z_IN, 0), int(round(ALLOW * 100)),
              _g(m)))
    if t.get('no_f'):
        why += ' %d feed move%s had no feed rate and are not timed.' % (t['no_f'], '' if t['no_f'] == 1 else 's')
    return 'about ' + big, why


def feed_text(f, units):
    """'12000 rpm · cut 150 in/min · plunge 75 in/min' as the file runs the tool."""
    parts = []
    if f.get('rpm'):
        parts.append(' / '.join('%s rpm' % _g(v, 0) for v in f['rpm']))
    for k, lab in (('cut', 'cut'), ('plunge', 'plunge')):
        v = f.get(k)
        if v:
            parts.append('%s %s' % (lab, ('%s in/min' % _g(v / 25.4)) if units == 'in' else '%s mm/min' % _g(v, 0)))
    return ' \u00b7 '.join(parts)


# ------------------------------------------------------------------------------------------------- data -> layout
def layout(d, gc):
    """Numbers, polygons and tabs per board (all in the stock's XY, mm). Returns (parts in number order, loose tabs)."""
    boards = d.get('boards') or []
    boxes = [b['box'] for b in boards]
    nos = part_numbers(boxes)                   # the same numbers the assembly order gets (nm_sheet.assembly_html)
    parts = []
    for i in sorted(nos, key=nos.get):
        b = dict(boards[i])
        b['no'] = nos[i]
        b['poly'] = loop_points(b.get('pieces'))
        b['hpolys'] = [loop_points(h) for h in (b.get('holes') or [])]
        b['tabs'], b['htabs'] = [], [[] for _ in b['hpolys']]
        parts.append(b)
    loose = []
    r = (gc.get('dia') or BIT_MM) / 2
    for sp in gc.get('tabs') or []:
        best = None                              # (distance, part, hole index or None, foot, direction)
        for p in parts:
            x0, y0, x1, y1 = p['box']
            if not (x0 - r - 10 <= sp['x'] <= x1 + r + 10 and y0 - r - 10 <= sp['y'] <= y1 + r + 10):
                continue
            cands = ([(None, p['poly'])] if len(p['poly']) >= 3 else []) + \
                [(j, h) for j, h in enumerate(p['hpolys']) if len(h) >= 3]
            for j, poly in cands:
                dist, foot, dr = nearest(poly, sp['x'], sp['y'])
                if best is None or dist < best[0]:
                    best = (dist, p, j, foot, dr)
        if best is None or best[0] > r + TAB_REACH_MM:
            loose.append(sp)
            continue
        dist, p, j, foot, dr = best
        L = math.hypot(*dr) or 1.0
        mark = {'x': foot[0], 'y': foot[1], 'dx': dr[0] / L, 'dy': dr[1] / L,
                'w': max(2.0, min(20.0, sp['len'] - 2 * r))}
        (p['tabs'] if j is None else p['htabs'][j]).append(mark)
    return parts, loose


# ------------------------------------------------------------------------------------------------- SVG map
def svg_map(d, parts, loose, gc):
    st = d['stock']
    W, L = float(st['w']), float(st['l'])
    big = max(W, L, 1.0)
    m = big * 0.09
    fs = big / 42.0                             # number size on a board
    sy = lambda y: L - y                         # machine Y (back = up on the page)
    out = ['<svg class="map" viewBox="%s %s %s %s" xmlns="http://www.w3.org/2000/svg" role="img" '
           'aria-label="Sheet map">' % (_g(-m, 2), _g(-m * 0.6, 2), _g(W + 1.6 * m, 2), _g(L + 1.6 * m, 2))]
    out.append('<rect class="st-stock" x="0" y="0" width="%s" height="%s"/>' % (_g(W, 2), _g(L, 2)))
    # sizes and the origin / axes
    tf = big / 70.0
    out.append('<text class="st-dim" x="%s" y="%s" font-size="%s" text-anchor="middle">%s mm (X)</text>'
               % (_g(W / 2, 2), _g(L + m * 0.55, 2), _g(tf, 2), _g(W)))
    out.append('<text class="st-dim" x="%s" y="%s" font-size="%s" text-anchor="middle" transform="rotate(-90 %s %s)">'
               '%s mm (Y)</text>' % (_g(-m * 0.55, 2), _g(L / 2, 2), _g(tf, 2), _g(-m * 0.55, 2), _g(L / 2, 2), _g(L)))
    a = m * 0.75
    out.append('<g class="st-axis" stroke-width="%s">' % _g(big / 500.0, 3))
    out.append('<line x1="0" y1="%s" x2="%s" y2="%s"/><line x1="0" y1="%s" x2="0" y2="%s"/>'
               % (_g(L, 2), _g(a, 2), _g(L, 2), _g(L, 2), _g(L - a, 2)))
    h = a * 0.18
    out.append('<polygon class="st-axis-head" points="%s,%s %s,%s %s,%s"/>' % (
        _g(a, 2), _g(L, 2), _g(a - h, 2), _g(L - h * 0.5, 2), _g(a - h, 2), _g(L + h * 0.5, 2)))
    out.append('<polygon class="st-axis-head" points="0,%s %s,%s %s,%s"/>' % (
        _g(L - a, 2), _g(-h * 0.5, 2), _g(L - a + h, 2), _g(h * 0.5, 2), _g(L - a + h, 2)))
    out.append('</g>')
    out.append('<text class="st-axis-t" x="%s" y="%s" font-size="%s">X+</text>' % (_g(a + h * 0.3, 2), _g(L + tf * 0.35, 2), _g(tf, 2)))
    out.append('<text class="st-axis-t" x="%s" y="%s" font-size="%s" text-anchor="middle">Y+</text>' % (
        _g(0, 2), _g(L - a - h * 0.4, 2), _g(tf, 2)))
    out.append('<circle class="st-origin" cx="0" cy="%s" r="%s"/>' % (_g(L, 2), _g(big / 160.0, 2)))
    out.append('<text class="st-origin-t" x="%s" y="%s" font-size="%s">XY0 (front-left)</text>' % (
        _g(-m * 0.1, 2), _g(L + m * 0.3, 2), _g(tf * 0.85, 2)))
    out.append('<text class="st-dim" x="%s" y="%s" font-size="%s" text-anchor="middle">BACK</text>' % (
        _g(W / 2, 2), _g(-m * 0.2, 2), _g(tf * 0.9, 2)))
    out.append('<text class="st-dim" x="%s" y="%s" font-size="%s" text-anchor="middle">FRONT (you stand here)</text>' % (
        _g(W / 2, 2), _g(L + m * 0.95, 2), _g(tf * 0.9, 2)))
    pth = lambda poly: 'M' + ' L'.join('%s,%s' % (_g(x, 2), _g(sy(y), 2)) for x, y in poly) + ' Z'
    sw = big / 900.0
    # boards: fill, holes (even-odd), outline
    for p in parts:
        cls = 'st-board tip' if p.get('tip') else 'st-board'
        if len(p['poly']) >= 3:
            dd = pth(p['poly']) + ''.join(' ' + pth(hp) for hp in p['hpolys'] if len(hp) >= 3)
            out.append('<path class="%s" fill-rule="evenodd" stroke-width="%s" d="%s"/>' % (cls, _g(sw * (1.6 if p.get('tip') else 1), 3), dd))
        else:                                   # outline unread: its box, dashed
            x0, y0, x1, y1 = p['box']
            out.append('<rect class="st-board unread" stroke-width="%s" x="%s" y="%s" width="%s" height="%s"/>'
                       % (_g(sw, 3), _g(x0, 2), _g(sy(y1), 2), _g(x1 - x0, 2), _g(y1 - y0, 2)))
        for j, hp in enumerate(p['hpolys']):    # a cut-out whose slug is held: tinted
            if len(hp) >= 3 and p['htabs'][j]:
                out.append('<path class="st-slug" stroke-width="%s" d="%s"/>' % (_g(sw * 0.8, 3), pth(hp)))
    # offcut line and splits
    for ln in d.get('offcut') or []:
        (x0, y0), (x1, y1) = ln['a'], ln['b']
        out.append('<line class="st-off" x1="%s" y1="%s" x2="%s" y2="%s" stroke-width="%s" stroke-dasharray="%s,%s"/>'
                   % (_g(x0, 2), _g(sy(y0), 2), _g(x1, 2), _g(sy(y1), 2), _g(sw * 1.5, 3), _g(big / 120, 2), _g(big / 200, 2)))
    # tabs: a short yellow bar on the edge, along it
    th = max(big / 260.0, 2.5)
    for p in parts:
        for mk in p['tabs'] + [t for ts in p['htabs'] for t in ts]:
            w = max(mk['w'], big / 220.0)
            x0, y0 = mk['x'] - mk['dx'] * w / 2, mk['y'] - mk['dy'] * w / 2
            x1, y1 = mk['x'] + mk['dx'] * w / 2, mk['y'] + mk['dy'] * w / 2
            out.append('<line class="st-tab" x1="%s" y1="%s" x2="%s" y2="%s" stroke-width="%s"/>'
                       % (_g(x0, 2), _g(sy(y0), 2), _g(x1, 2), _g(sy(y1), 2), _g(th, 2)))
    for sp in loose:                            # a tab on no board's edge (should not happen): a ring, so it is seen
        out.append('<circle class="st-tab-loose" cx="%s" cy="%s" r="%s" stroke-width="%s"/>'
                   % (_g(sp['x'], 2), _g(sy(sp['y']), 2), _g(th * 2, 2), _g(th / 2, 2)))
    # numbers: in the board when it fits, else outside with a leader line
    for p in parts:
        x0, y0, x1, y1 = p['box']
        bw, bh = x1 - x0, y1 - y0
        lx, ly, cl = label_spot(p['poly'], p['hpolys'], p['box'])
        f = min(fs, 0.62 * min(bw, bh), 1.5 * cl)        # a number this big fits in the clear spot
        if f >= fs * 0.45:
            out.append('<text class="st-num" x="%s" y="%s" font-size="%s" text-anchor="middle" dominant-baseline="central">%d</text>'
                       % (_g(lx, 2), _g(sy(ly), 2), _g(f, 2), p['no']))
            if p.get('tip'):
                out.append('<text class="st-tiptxt" x="%s" y="%s" font-size="%s" text-anchor="middle">tip tabs</text>'
                           % (_g(lx, 2), _g(sy(ly) + f * 0.75, 2), _g(f * 0.3, 2)))
        else:
            f = fs * 0.6
            right = x1 + f * 1.6 <= W + m * 0.5
            tx = x1 + f * 1.2 if right else x0 - f * 1.2
            ty = (y0 + y1) / 2
            out.append('<line class="st-leader" x1="%s" y1="%s" x2="%s" y2="%s" stroke-width="%s"/>'
                       % (_g(lx, 2), _g(sy(ly), 2), _g(tx + (-f * 0.45 if right else f * 0.45), 2), _g(sy(ty), 2), _g(sw, 3)))
            out.append('<text class="st-num small" x="%s" y="%s" font-size="%s" text-anchor="middle" dominant-baseline="central">%d</text>'
                       % (_g(tx, 2), _g(sy(ty), 2), _g(f, 2), p['no']))
    out.append('</svg>')
    return '\n'.join(out)


# ------------------------------------------------------------------------------------------------- HTML
CSS = """
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600;700&family=Barlow+Condensed:wght@700;900&family=Barlow:wght@400;500;600;700&display=swap');
:root{--bg:#0a0c0f;--surface:#10131a;--panel:#151922;--border:#1e2535;--text:#c8d4e8;--dim:#4a5568;--red:#f43f5e;
--yellow:#fbbf24;--green:#4ade80;--blue:#38bdf8;--purple:#a78bfa;--white:#e2e8f0;--grey:#64748b;}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--text);font-family:'Barlow',sans-serif;padding:20px 16px 50px}
.page{max-width:1100px;margin:0 auto}
header{border-bottom:2px solid var(--border);padding-bottom:12px;margin-bottom:14px}
h1{font-family:'Barlow Condensed',sans-serif;font-size:clamp(24px,4vw,42px);font-weight:900;color:#fff;line-height:1.05}
h1 em{font-style:normal;color:var(--yellow)}
.sub{font-family:'IBM Plex Mono',monospace;font-size:10px;color:var(--dim);letter-spacing:2px;margin-top:6px;text-transform:uppercase;word-break:break-all}
.dnc{background:rgba(244,63,94,0.14);border:2px solid var(--red);border-radius:6px;padding:14px 16px;margin-bottom:14px;color:var(--red)}
.dnc b{display:block;font-family:'Barlow Condensed',sans-serif;font-weight:900;font-size:clamp(28px,6vw,54px);letter-spacing:1px;line-height:1}
.dnc p{font-size:14px;margin-top:8px;line-height:1.5}
.tabs{display:flex;border-bottom:1px solid var(--border);margin-bottom:16px;overflow-x:auto}
.tab{padding:8px 16px;border-bottom:2px solid transparent;margin-bottom:-1px;font-weight:700;font-size:11px;letter-spacing:1px;text-transform:uppercase;color:var(--dim);cursor:pointer;transition:all .2s;white-space:nowrap}
.tab:hover{color:var(--text)}
.pane{display:none}
.tab-radio{position:absolute;opacity:0;pointer-events:none}
#tab-cut:checked ~ #pane-cut,#tab-map:checked ~ #pane-map,#tab-parts:checked ~ #pane-parts,#tab-asm:checked ~ #pane-asm,#tab-checks:checked ~ #pane-checks{display:block}
#tab-cut:checked ~ .tabs label[for="tab-cut"],#tab-map:checked ~ .tabs label[for="tab-map"],
#tab-parts:checked ~ .tabs label[for="tab-parts"],#tab-asm:checked ~ .tabs label[for="tab-asm"],#tab-checks:checked ~ .tabs label[for="tab-checks"]{color:var(--yellow);border-bottom-color:var(--yellow)}
.pane-title{display:none;font-family:'Barlow Condensed',sans-serif;font-weight:900;font-size:22px;margin:0 0 8px}
.zero{background:rgba(251,191,36,0.06);border:1px solid rgba(251,191,36,0.4);border-radius:6px;padding:14px 16px;margin-bottom:12px}
.zero h3,.note-card h3{font-family:'IBM Plex Mono',monospace;font-size:9px;letter-spacing:2px;text-transform:uppercase;margin-bottom:8px;color:var(--dim)}
.zero h3{color:var(--yellow)}
.zero .big{font-family:'Barlow Condensed',sans-serif;font-weight:900;font-size:clamp(22px,4.4vw,38px);color:#fff;line-height:1.15}
.zero .big em{font-style:normal;color:var(--yellow)}
.zero .mid{font-family:'IBM Plex Mono',monospace;font-size:13px;margin-top:6px;color:var(--text)}
.note-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:10px;margin-top:10px}
.note-card{background:var(--panel);border:1px solid var(--border);border-radius:4px;padding:12px 14px}
.note-card p{font-size:13px;line-height:1.6}
.note-card.wide{grid-column:1/-1}
.mono,.val{font-family:'IBM Plex Mono',monospace}
.val{font-size:13px;color:var(--white)}
.tool{border-left:3px solid var(--blue);padding:6px 10px;margin:6px 0;background:rgba(56,189,248,0.04)}
.tool .tn{font-family:'IBM Plex Mono',monospace;font-size:14px;font-weight:700;color:#fff}
.tool .chk{font-size:12px;color:var(--yellow);margin-top:3px}
.tool .fd{font-family:'IBM Plex Mono',monospace;font-size:11px;color:var(--text);margin-top:3px}
.lines{list-style:none;font-size:13px;line-height:1.5}
.lines li{padding:5px 8px 5px 10px;border-left:3px solid var(--border);margin:3px 0;background:rgba(255,255,255,0.015);word-break:break-word}
.lines li.bad{border-left-color:var(--red);color:var(--red);background:rgba(244,63,94,0.06)}
.lines li.warn{border-left-color:var(--yellow);color:var(--yellow);background:rgba(251,191,36,0.05)}
.lines li.ok{border-left-color:var(--green)}
.lines li.ok::before{content:'\\2713  ';color:var(--green)}
.lines li.info{border-left-color:var(--blue)}
h2{font-family:'IBM Plex Mono',monospace;font-size:10px;letter-spacing:2px;text-transform:uppercase;color:var(--dim);margin:16px 0 6px}
.diagram-wrap{background:var(--surface);border:1px solid var(--border);border-radius:6px;overflow:auto;padding:8px}
svg.map{display:block;width:100%;height:auto;max-height:85vh;font-family:'IBM Plex Mono',monospace}
.st-stock{fill:#0d1118;stroke:var(--grey);stroke-width:1.2}
.st-board{fill:rgba(200,212,232,0.07);stroke:var(--text)}
.st-board.tip{stroke:var(--yellow);stroke-dasharray:6,3}
.st-board.unread{fill:none;stroke-dasharray:4,4}
.st-slug{fill:rgba(251,191,36,0.07);stroke:rgba(251,191,36,0.5)}
.st-tab{stroke:var(--yellow);stroke-linecap:butt}
.st-tab-loose{fill:none;stroke:var(--red)}
.st-off{stroke:#8a96ab}
.st-num{fill:#fff;font-family:'Barlow Condensed',sans-serif;font-weight:900}
.st-tiptxt{fill:var(--yellow);font-family:'IBM Plex Mono',monospace}
.st-leader{stroke:var(--text)}
.st-dim,.st-axis-t,.st-origin-t{fill:var(--dim);font-family:'IBM Plex Mono',monospace;letter-spacing:1px}
.st-axis line{stroke:var(--green)}
.st-axis-head{fill:var(--green)}
.st-axis-t{fill:var(--green)}
.st-origin{fill:var(--green)}
.st-origin-t{fill:var(--green)}
.legend{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:6px;margin-top:10px}
.leg{display:flex;align-items:center;gap:8px;background:var(--panel);border:1px solid var(--border);padding:6px 10px;border-radius:3px;font-size:11px}
.leg-line{width:28px;height:3px;border-radius:2px;flex-shrink:0}
table{width:100%;border-collapse:collapse;font-size:13px}
th{font-family:'IBM Plex Mono',monospace;font-size:9px;letter-spacing:2px;text-transform:uppercase;color:var(--dim);text-align:left;border-bottom:1px solid var(--border);padding:6px 8px}
td{border-bottom:1px solid var(--border);padding:7px 8px;vertical-align:top}
td.no{font-family:'Barlow Condensed',sans-serif;font-weight:900;font-size:22px;color:#fff;width:46px}
td.num{font-family:'IBM Plex Mono',monospace;white-space:nowrap}
td .body{display:block;font-family:'IBM Plex Mono',monospace;font-size:10px;color:var(--dim)}
.tablewrap{overflow-x:auto;background:var(--panel);border:1px solid var(--border);border-radius:4px}
.warn{background:rgba(251,191,36,0.08);border:1px solid rgba(251,191,36,0.3);border-radius:4px;padding:10px 14px;font-size:13px;line-height:1.6;margin-top:12px;color:var(--yellow)}
.foot{font-family:'IBM Plex Mono',monospace;font-size:9px;color:var(--dim);margin-top:24px;letter-spacing:1px}
.nm-asm-note{font-family:'IBM Plex Mono',monospace;font-size:11px;color:var(--grey);background:var(--panel);border:1px solid var(--border);border-radius:4px;padding:8px 12px;margin-bottom:10px;line-height:1.5}
.nm-asm-note b{font-weight:400}
ol.nm-asm-steps{list-style:none;counter-reset:asm;font-size:14px;line-height:1.55}
ol.nm-asm-steps li{counter-increment:asm;position:relative;padding:7px 10px 7px 44px;border-left:3px solid var(--border);margin:4px 0;background:rgba(255,255,255,0.015)}
ol.nm-asm-steps li::before{content:counter(asm);position:absolute;left:10px;top:5px;font-family:'Barlow Condensed',sans-serif;font-weight:900;font-size:20px;color:#fff;width:26px;text-align:right}
ol.nm-asm-steps li.nm-asm-close{border-left-color:var(--yellow);background:rgba(251,191,36,0.05)}
ol.nm-asm-steps li.nm-asm-unit{border-left-color:var(--text)}
ol.nm-asm-steps li.nm-asm-loose,ol.nm-asm-steps li.nm-asm-start{border-left-color:var(--grey)}
.nm-asm-captured{background:rgba(251,191,36,0.08);border:1px solid rgba(251,191,36,0.3);border-radius:4px;padding:10px 14px;font-size:13px;line-height:1.6;margin-top:12px;color:var(--yellow)}
.nm-asm-guess{font-family:'IBM Plex Mono',monospace;font-size:11px;color:var(--grey);margin-top:10px}
.nm-asm-none{font-family:'IBM Plex Mono',monospace;font-size:13px;color:var(--grey);background:var(--panel);border:1px solid var(--border);border-radius:4px;padding:10px 14px}
@media print{
 @page{margin:12mm}
 body{background:#fff;color:#111;padding:0;font-size:12px}
 .tabs,.tab-radio{display:none}
 .pane{display:block !important;margin-bottom:10mm}
 #pane-map,#pane-parts,#pane-asm,#pane-checks{break-before:page}
 .pane-title{display:block;color:#000}
 h1,.zero .big,.tool .tn,td.no{color:#000}
 h1 em,.zero .big em{color:#000;text-decoration:underline}
 .sub,h2,th,.note-card h3,.foot,td .body{color:#444}
 .zero{background:#fff;border:2px solid #000}
 .zero h3{color:#000}
 .zero .mid,.val,.note-card p,.tool .fd{color:#111}
 .note-card,.tablewrap,.diagram-wrap{background:#fff;border-color:#999}
 .tool{background:#fff;border-left-color:#000}
 .tool .chk{color:#000;font-weight:700}
 td{border-color:#bbb}
 .lines li{background:#fff;color:#111;border-left-color:#999}
 .lines li.bad{color:#b00020;border-left-color:#b00020;font-weight:700}
 .lines li.warn{color:#7a5200;border-left-color:#c08a00}
 .lines li.ok{border-left-color:#1a7f37}
 .lines li.ok::before{color:#1a7f37}
 .dnc{background:#fff;color:#b00020;border:3px solid #b00020}
 .warn{background:#fff;color:#7a5200;border-color:#c08a00}
 .leg{background:#fff;border-color:#999;color:#111}
 svg.map{max-height:none}
 .st-stock{fill:#fff;stroke:#000}
 .st-board{fill:#eef1f5;stroke:#000}
 .st-board.tip{stroke:#a06d00}
 .st-slug{fill:#fff4d6;stroke:#a06d00}
 .st-tab{stroke:#d08a00}
 .st-off{stroke:#555}
 .st-num{fill:#000}
 .st-tiptxt{fill:#a06d00}
 .st-leader{stroke:#000}
 .st-dim{fill:#444}
 .st-axis line{stroke:#1a7f37}
 .st-axis-head,.st-axis-t,.st-origin,.st-origin-t{fill:#1a7f37}
 .nm-asm-note,.nm-asm-none{background:#fff;color:#444;border-color:#999}
 ol.nm-asm-steps li{background:#fff;color:#111;border-left-color:#999}
 ol.nm-asm-steps li::before{color:#000}
 ol.nm-asm-steps li.nm-asm-close{border-left-color:#c08a00;font-weight:600}
 .nm-asm-captured{background:#fff;color:#7a5200;border-color:#c08a00}
 .nm-asm-guess{color:#444}
}
"""


def line_class(t, readback=False):
    s = t.strip()
    if s.startswith('!'):
        return 'bad'
    if s.lower().startswith('warning') or s.startswith('Pre-flight') and 'warning' in s:
        return 'warn'
    return 'ok' if readback else 'info'


def lines_html(lines, readback=False):
    if not lines:
        return '<p class="mono" style="font-size:12px;color:var(--dim)">none</p>'
    return '<ul class="lines">' + ''.join('<li class="%s">%s</li>' % (line_class(t, readback), esc(t.strip()))
                                          for t in lines if t and t.strip()) + '</ul>'


def tool_label(text):
    """'T2 = Amana ...' -> ('T2', 'Amana ...')."""
    m = re.match(r'^\s*T(\d+)\s*[=:]\s*(.+)$', text or '')
    return ('T%s' % m.group(1), m.group(2).strip()) if m else ('', (text or '').strip())


def render(d, gc=None):
    """The job sheet's HTML. d: the data nm_sheet.sheet_data gathers (see write()); gc: read_gcode() of the file."""
    gc = gc if gc is not None else read_gcode(d['gcode'], d)
    parts, loose = layout(d, gc)
    st = d['stock']
    base = os.path.basename(d['gcode'])
    dnc = list(d.get('dnc') or [])
    if base.startswith(DNC) and not dnc:
        dnc = ['the read-back found a reason not to cut it (see Checks)']
    title = '%sJob sheet \u2014 %s' % ('DO NOT CUT \u2014 ' if dnc else '', d.get('setup') or d.get('job') or base)
    H = ['<!DOCTYPE html>', '<html lang="en">', '<head>', '<meta charset="UTF-8">',
         '<meta name="viewport" content="width=device-width, initial-scale=1.0">',
         '<meta name="generator" content="%s">' % GENERATOR, '<meta name="nm-gcode" content="%s">' % esc(base),
         '<title>%s</title>' % esc(title), '<style>%s</style>' % CSS, '</head>', '<body>', '<div class="page">']
    H.append('<header><h1>%s<em>%s</em></h1><div class="sub">%s</div></header>' % (
        'Job sheet \u2014 ', esc(d.get('setup') or d.get('job') or base),
        esc(' \u00b7 '.join(x for x in (d.get('doc'), d.get('when'), base,
                                       'posted as it is' if d.get('asis') else '') if x))))
    if dnc:
        H.append('<div class="dnc"><b>DO NOT CUT THIS FILE</b><p>The read-back found: %s. %sFix it in Fusion and run NM '
                 'Sheet Setup again.</p></div>' % (esc('; '.join(dnc)), ('It was saved as %s, not under its own name. '
                                                                         % esc(base)) if base.startswith(DNC) else ''))
    ids = [('cut', 'Before you cut'), ('map', 'Sheet map'), ('parts', 'Parts (%d)' % len(parts))]
    asm = 'assembly' in d                       # 21 Dec 2026: the assembly order tab (NM Sheet Setup's tick)
    if asm:
        ids.append(('asm', 'Assembly'))
    ids.append(('checks', 'Checks'))
    H.append(''.join('<input type="radio" name="tabs" class="tab-radio" id="tab-%s"%s>' % (k, ' checked' if i == 0 else '')
                     for i, (k, _) in enumerate(ids)))
    H.append('<div class="tabs">' + ''.join('<label class="tab" for="tab-%s">%s</label>' % (k, esc(v)) for k, v in ids)
             + '</div>')
    # ------------------------------------------------------------ before you cut
    P = ['<div id="pane-cut" class="pane"><div class="pane-title">Before you cut</div>']
    P.append('<div class="zero"><h3>Zero (work offset G54)</h3>'
             '<div class="big">Z0 = <em>SPOILBOARD</em> (not the top of the sheet)</div>'
             '<div class="big">XY0 = <em>FRONT-LEFT CORNER</em> OF THE STOCK</div>'
             '<div class="mid">Work offset G54 \u00b7 X to the right, Y away from you \u00b7 stock %s x %s mm, %s mm thick</div></div>'
             % (_g(st['w']), _g(st['l']), _g(st['t'])))
    P.append('<div class="note-grid">')
    P.append('<div class="note-card"><h3>Job</h3><p><span class="val">%s</span><br>setup %s<br>%s<br>file <span class="mono" '
             'style="word-break:break-all">%s</span>'
             '<br><span class="mono" style="font-size:10px;color:var(--dim);word-break:break-all">%s</span></p></div>'
             % (esc(d.get('job') or ''), esc(d.get('setup') or ''), esc(d.get('when') or ''), esc(base),
                esc(os.path.dirname(d['gcode']))))
    meas = st.get('measured')                   # 21 Dec 2026: the sheet as measured (NM Sheet Setup "Measured thickness")
    P.append('<div class="note-card"><h3>Stock</h3><p><span class="val">%s x %s mm, %s mm thick</span><br>%s x %s x %s'
             '<br>%s<br>%s</p></div>' % (_g(st['w']), _g(st['l']), _g(st['t']), _in(st['w']), _in(st['l']), _in(st['t']),
                                         esc(st.get('name') or ''),
                                         ('measured <span class="val">%s mm</span> (model %s mm). %s' % (
                                             _g(meas, 2), _g(st['t']), esc(st.get('fit') or '')))
                                         if meas is not None else 'measured: not typed (the model\'s thickness used)'))
    if 'time' in gc:
        big, why = time_text(gc['time'], d)
        P.append('<div class="note-card"><h3>Run time</h3><p><span class="val" style="font-size:18px">%s</span><br>'
                 '<span style="font-size:11px">%s</span></p></div>' % (esc(big), esc(why)))
    else:
        P.append('<div class="note-card"><h3>Run time</h3><p>%s</p></div>' % esc(gc.get('err') or gc.get('time_err') or 'not known'))
    # tools
    T = ['<div class="note-card wide"><h3>Tools (number + full description)</h3>']
    named = {}
    for n, text in d.get('tools') or []:
        named[n] = text
    roles = d.get('roles') or {}
    for n in sorted(named):
        tn, desc = tool_label(named[n])
        f = (gc.get('feeds') or {}).get(n) or {}
        T.append('<div class="tool"><div class="tn">%s: %s</div>%s<div class="chk">Check the bit in the collet matches '
                 'this, and Mach4 tool %s length = 0.</div>%s</div>' % (
                     esc(tn or 'T%s' % n), esc(desc), ('<div class="fd">%s</div>' % esc(roles[n])) if roles.get(n) else '',
                     esc(n), ('<div class="fd">%s</div>' % esc(feed_text(f, gc.get('units')))) if f else ''))
    unnamed = [t for t in (gc.get('used') or []) if t not in named]
    for t in unnamed:                           # a tool in the file with no description from the library: stop
        desc = (gc.get('desc') or {}).get(t)
        T.append('<div class="tool" style="border-left-color:var(--red)"><div class="tn" style="color:var(--red)">T%s: %s'
                 '</div><div class="chk" style="color:var(--red)">STOP: this tool is in the G-code but not in NM Sheet '
                 'Setup\'s tool list. Check its number and description against the tool library before cutting.</div>'
                 '</div>' % (esc(t), esc(desc or 'no description')))
    T.append('</div>')
    P += T
    P.append('<div class="note-card wide"><h3>How did it fit?</h3><p>After the glue-up, tell Claude how the joints fitted '
             '(too tight / good / too loose), or pick it in NM Sheet Setup &gt; Fit log (or edit nm_fitlog.jsonl next '
             'to the add-in). Each cut tunes the glue gap.</p></div>')    # 21 Dec 2026: the fit log's verdict
    if d.get('holddown'):
        P.append('<div class="note-card wide" style="border-color:rgba(251,191,36,0.4)"><h3 style="color:var(--yellow)">'
                 'Hold-down</h3><p style="color:var(--yellow)">"Hold-down" was ticked: hold down every board the tabs do '
                 'not hold (screws, tape, vacuum) before the last pass. See the lines below and the Checks tab.</p></div>')
    if d.get('top'):
        P.append('<div class="note-card wide"><h3>From the run (pre-flight and the top of the report)</h3>%s</div>'
                 % lines_html(d['top']))
    P.append('</div>')
    ntabs = sum(len(p['tabs']) + sum(len(x) for x in p['htabs']) for p in parts)
    P.append('<div class="warn">Tabs: %d in this file (yellow on the Sheet map). %s Pencil the number on each part as it '
             'comes off the sheet (Parts tab).</div>' % (ntabs, 'Sand them off after.' if ntabs else ''))
    P.append('</div>')
    H += P
    # ------------------------------------------------------------ sheet map
    M = ['<div id="pane-map" class="pane"><div class="pane-title">Sheet map</div>', '<div class="diagram-wrap">',
         svg_map(d, parts, loose, gc), '</div>']
    M.append('<div class="legend">'
             '<div class="leg"><div class="leg-line" style="background:#c8d4e8"></div><span>Board (number = Parts tab)</span></div>'
             '<div class="leg"><div class="leg-line" style="background:#fbbf24"></div><span>Tab (where the file lifts)</span></div>'
             '<div class="leg"><div class="leg-line" style="background:repeating-linear-gradient(90deg,#fbbf24 0 6px,transparent 6px 9px)"></div><span>Board with finger-tip tabs (4 mm)</span></div>'
             '<div class="leg"><div class="leg-line" style="background:rgba(251,191,36,0.5)"></div><span>Cut-out held by tabs</span></div>'
             '<div class="leg"><div class="leg-line" style="background:repeating-linear-gradient(90deg,#8a96ab 0 6px,transparent 6px 10px)"></div><span>Offcut line / splits</span></div>'
             '<div class="leg"><div class="leg-line" style="background:#4ade80"></div><span>XY0 front-left, X+ right, Y+ back</span></div>'
             '</div>')
    M.append('<p class="mono" style="font-size:11px;margin-top:10px;color:var(--dim)">%s Seen from above, as on the machine. '
             'Outlines from the boards\' bottom faces; tabs read back from the G-code.</p>' % esc(NUMBER_RULE))
    if loose:
        M.append('<div class="warn" style="color:var(--red);border-color:var(--red)">%d tab lift%s in the G-code lie on no '
                 'board\'s edge (red rings): check them in Simulate.</div>' % (len(loose), '' if len(loose) == 1 else 's'))
    M.append('</div>')
    H += M
    # ------------------------------------------------------------ parts
    R = ['<div id="pane-parts" class="pane"><div class="pane-title">Parts</div>',
         '<div class="warn" style="margin:0 0 10px">Pencil the number on each part as it comes off the sheet.</div>',
         '<div class="tablewrap"><table><thead><tr><th>#</th><th>Board</th><th>Size W x L x T mm</th>'
         '<th>Holes / cut-outs</th><th>Tabs</th><th>Notes</th></tr></thead><tbody>']
    for p in parts:
        x0, y0, x1, y1 = p['box']
        a, b = sorted((x1 - x0, y1 - y0))
        holes = []
        for j, hp in enumerate(p['hpolys']):
            if len(hp) < 3:
                continue
            xs, ys = [q[0] for q in hp], [q[1] for q in hp]
            hw, hl = sorted((max(xs) - min(xs), max(ys) - min(ys)))
            holes.append('%s x %s%s' % (_g(hw, 0), _g(hl, 0), ' (%d tab%s)' % (len(p['htabs'][j]), '' if len(p['htabs'][j]) == 1 else 's')
                                        if p['htabs'][j] else ''))
        notes = []
        tips, notched = finger_tips(p.get('pieces')) if p.get('pieces') else (0, False)
        if tips:
            notes.append('finger joints (%d tips)' % tips)
        elif notched:
            notes.append('notched edge')
        for n, depth in p.get('grooves') or []:
            notes.append('%d groove%s / dado%s on top, %s mm deep' % (n, '' if n == 1 else 's', '' if n == 1 else 's', _g(depth)))
        if p.get('tip'):
            notes.append('finger-tip tabs (4 mm)')
        if not p.get('pieces'):
            notes.append('outline not read: its box drawn')
        nt = len(p['tabs'])
        R.append('<tr><td class="no">%d</td><td>%s%s</td><td class="num">%s x %s x %s</td><td>%s</td><td class="num">%s</td>'
                 '<td>%s</td></tr>' % (
                     p['no'], esc(p['name']),
                     ('<span class="body">body %s</span>' % esc(p['body'])) if p.get('body') and p['body'] != p['name'] else '',
                     _g(a), _g(b), _g(p.get('t') or st['t']), esc(', '.join(holes)) if holes else '\u2014',
                     nt if (d.get('tabs_on') or nt) else '\u2014', esc('; '.join(notes)) if notes else ''))
    R.append('</tbody></table></div>')
    R.append('<p class="mono" style="font-size:12px;margin-top:10px">Total: %d part%s. %s</p>' % (
        len(parts), '' if len(parts) == 1 else 's', esc(NUMBER_RULE)))
    R.append('</div>')
    H += R
    # ------------------------------------------------------------ assembly (21 Dec 2026)
    if asm:
        H += assembly_pane(d)
    # ------------------------------------------------------------ checks
    K = ['<div id="pane-checks" class="pane"><div class="pane-title">Checks</div>']
    K.append('<h2>Read-back of this G-code</h2>' + lines_html(d.get('readback') or [], True))
    K.append('<h2>Pre-flight and top of the report</h2>' + lines_html(d.get('top') or []))
    K.append('<h2>Setup report</h2>' + lines_html(d.get('report') or []))
    K.append('</div>')
    H += K
    H.append('<div class="foot">NM SHEET SETUP \u00b7 JOB SHEET \u00b7 %s \u00b7 CHECK EVERY VALUE AGAINST THE MACHINE BEFORE '
             'CUTTING</div>' % esc(d.get('when') or ''))
    H += ['</div>', '</body>', '</html>']
    return '\n'.join(H)


ASM_NONE = 'No assembly order (no NM joints found)'
ASM_RULE = ('#numbers are the part numbers on the Sheet map and in the Parts tab. A board marked "(other sheet)" is '
            'cut from another sheet or job; "(not laid flat)" is in no Lay Flat (not cut by NM Sheet Setup).')


def assembly_pane(d):
    """The Assembly tab: d['assembly'] = nm_assembly.html_fragment() text (made by NM Sheet Setup, so this module
    needs no Fusion), or None with d['assembly_msg'] = one line (no NM joints, or the error). Never raises; a script
    tag in the fragment is shown as text, never run."""
    A = ['<div id="pane-asm" class="pane"><div class="pane-title">Assembly order</div>']
    try:
        frag = d.get('assembly')
        frag = frag if isinstance(frag, str) else ''
        if re.search(r'<\s*/?\s*script', frag, re.I):
            frag = '<pre class="nm-asm-none">%s</pre>' % esc(frag)
        if frag.strip():
            A.append(frag)
            A.append('<p class="mono" style="font-size:11px;margin-top:10px;color:var(--dim)">%s</p>' % esc(ASM_RULE))
        else:
            msg = ' '.join(str(d.get('assembly_msg') or ASM_NONE).split())
            A.append('<p class="nm-asm-none">%s</p>' % esc(msg))
    except Exception as e:
        A.append('<p class="nm-asm-none">No assembly order: %s</p>' % esc(e))
    A.append('</div>')
    return A


# ------------------------------------------------------------------------------------------------- files
def _ours(path, gname):
    """The file at path is our job sheet for the G-code called gname (it may be overwritten)."""
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            head = f.read(4096)
    except Exception:
        return False
    return ('<meta name="generator" content="%s">' % GENERATOR) in head and \
        ('<meta name="nm-gcode" content="%s">' % esc(gname)) in head


def sheet_path(gcode):
    """The job sheet's path: next to the G-code, its base name + .html. A file of that name that is not this job's
    own sheet (another job, the user's own) is never overwritten: then -jobsheet.html, -jobsheet-2.html ..."""
    root = os.path.splitext(gcode)[0]
    gname = os.path.basename(gcode)
    p = root + '.html'
    if not os.path.exists(p) or _ours(p, gname):
        return p
    k = 1
    while True:
        p = root + ('-jobsheet.html' if k == 1 else '-jobsheet-%d.html' % k)
        if not os.path.exists(p) or _ours(p, gname):
            return p
        k += 1


def write(d):
    """Writes the job sheet next to d['gcode'] (sheet_path) and returns its path. d (all lengths mm, the stock's XY
    with XY0 = its front-left corner): job, setup, doc, when, gcode (path), asis, dnc [reasons], stock {w, l, t,
    name}, tools [(number, 'T2 = description')], roles {number: text}, cut_tool, cut_dia, holddown, tabs_on,
    boards [{name, body, pieces, holes [pieces], box (x0, y0, x1, y1), t, grooves [(count, depth)], tip}],
    offcut [{a: (x, y), b: (x, y)}], top, readback, report (lines), rapid_xy, rapid_z (in/min); assembly (21 Dec 2026,
    only with the tick: an HTML fragment, or None) and assembly_msg (the line shown when there is no fragment)."""
    text = render(d)
    path = sheet_path(d['gcode'])
    folder = os.path.dirname(path) or '.'
    fd, tmp = tempfile.mkstemp(prefix='.nm_jobsheet_', suffix='.html', dir=folder)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        raise
    return path


def open_file(path):
    """Opens the job sheet with the default browser (Mac: open; Windows: os.startfile; else xdg-open). Returns None,
    or the error text (never raises)."""
    try:
        if sys.platform.startswith('win'):
            os.startfile(path)                  # Windows only
        elif sys.platform == 'darwin':
            subprocess.Popen(['open', path])
        else:
            subprocess.Popen(['xdg-open', path])
        return None
    except Exception as e:
        return str(e)
