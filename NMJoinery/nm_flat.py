# NM Joinery - "NM Lay Flat": a copy of every board laid flat for CAM, inside face up, in its own component
# (clean-room). It is a custom feature that depends on the source bodies, so it follows every size change.
# Each board: the normal of its largest flat face is its thickness direction; the face that looks toward the
# middle of its own component's boards is the inside and ends up facing +Z; the longest straight edge of that big
# face runs along X. Then either:
# - in a row: boards stacked along Y with a spacing, next to the originals (+X side), bottoms at Z = 0, or
# - nested on sheets: per thickness, the boards' outlines (+ spacing) are packed on sheets (leftover pieces first,
#   then standard or custom sheets), each sheet a translucent body of its own (use it as CAM stock: From solid).
#   Sheets lie as on the machine: width left to right (X), length front to back (Y), next to the model.
#   Outlines are rectangles (the board's box, fingers included); grain stays along the sheet length unless turning
#   is allowed. A board with finger joints (has_fingers) gets at least finger_gap() round it (20 mm with a 1/4" bit,
#   16 Dec 2026; was 25 mm): the waste piece in each notch then stays joined to the sheet instead of being cut free
#   by the neighbour's cut and coming loose.
#   The packer tries several orders and rules and keeps the layout with the fewest sheets.
#   Start on my pieces: sheet bodies of your own (NM Sheet Stock, or any flat solids; a picked component = all its
#   bodies) are filled first, each with the boards of its thickness; what you cut away from a piece (a used corner, a
#   notch, a hole) stays free of boards, and the boards land on it. "Only my pieces": no new sheets, boards that do
#   not fit are listed in the note. (13 Dec 2026: several pieces; before it one start sheet, dependency 'stock'.)
#   Boards left over on your pieces (or going to a new sheet while your pieces are in use): a harder search on your
#   pieces (harder(), 15 Dec 2026), and with Only my pieces the smallest change that fits them all (fit_tip). The
#   dialogs show what OK would give in a "With these settings" line (live_text).
import adsk.core, adsk.fusion, os, json, math, re, traceback, datetime, time

FLAT_ID = 'NMWoodworks.Flat'
CMD_ID = 'nmjLayFlat'
STOCK_ID = 'nmjSheetStock'                  # NM Sheet Stock: makes your pieces (sheet bodies) to start on
STOCK_COMP = 'Sheet stock'                  # its components' names start with this (never boards, see _skip)
STOCK_CLEAR = 10.0                        # cm kept between the model and new Sheet stock (behind it)
PIECE_GAP = 5.0                           # cm between your pieces, laid out in a row behind the model
PIECE_MAX = 50                            # most pieces in one go
STOCK_FEAT = 'NMWoodworks.SheetStock'     # the timeline item of a Sheet stock (holds its rows; double-click = edit)
STOCK_EDIT_ID = 'nmjSheetStockEdit'
STOCK_EDIT_NAME = 'Edit NM Sheet Stock'
SIZE_TOL = 1e-3                           # cm (0.01 mm): two sizes closer than this are the same
ATTR = 'NMJoinery'                        # attribute group: 'grain' = 'Y' on a piece (its length runs along its Y)
EDIT_ID = 'nmjLayFlatEdit'
PANEL_ID = 'SolidCreatePanel'
VI = adsk.core.ValueInput.createByString
HERE = os.path.dirname(os.path.abspath(__file__))
LAST_FILE = os.path.join(HERE, 'nm_flat_last.json')      # the dialog's last settings (not shared)
STOCK_LAST = os.path.join(HERE, 'nm_stock_last.json')    # NM Sheet Stock's last name and pieces (not shared)
LAYOUTS = ['In a row', 'Nested on sheets']
SHEETS = [('4 x 8 ft (48 x 96 in)', '96 in', '48 in'),       # (name, length front to back (Y), width left to right (X))
          ('5 x 5 ft Baltic birch (60 x 60 in)', '60 in', '60 in'),
          ('4 x 4 ft (48 x 48 in)', '48 in', '48 in'),
          ('2 x 4 ft (24 x 48 in)', '48 in', '24 in'),
          ('2440 x 1220 mm', '2440 mm', '1220 mm'),
          ('2500 x 1250 mm', '2500 mm', '1250 mm'),
          ('Custom size', None, None)]
CUSTOM = len(SHEETS) - 1
# where the filling starts on a sheet: rows across the whole width from that end, each row from that side
CORNERS = ['Front-right', 'Front-left', 'Back-right', 'Back-left']
BITS = [('1/8" bit (3.2 mm)', 3.175), ('1/4" bit (6.35 mm)', 6.35), ('3/8" bit (9.5 mm)', 9.525),
        ('1/2" bit (12.7 mm)', 12.7), ('3 mm bit', 3.0), ('6 mm bit', 6.0), ('8 mm bit', 8.0), ('10 mm bit', 10.0),
        ('12 mm bit', 12.0), ('Minimum distance (type it)', None)]
BIT_FREE = len(BITS) - 1
BIT_EXTRA = 2.0                         # mm added to the bit diameter: the spacing a picked bit gives
# Room round a nested board with finger joints (the notch waste must stay joined to the sheet), 16 Dec 2026 (user: 20 mm
# instead of 25). With the 1/4" bit (T2: Amana 46712-K Spektra Mortise Compression, 1/4" D x 1" CL x 1/4" SH) the two
# neighbouring contours leave 20 - 2 x 6.35 = 7.3 mm of sheet web between the parts (25 mm left 12.3 mm): enough to
# keep the notch waste attached. Never less than 2 x the bit + 6 mm, so a bigger bit gets more (3/8": 25.05 mm).
# The bit is Lay Flat's own bit choice (BITS); with "Minimum distance (type it)" it is not known: the 1/4" bit.
# How it combines with the Spacing setting: a finger board keeps max(finger gap, spacing) from every neighbour (dd),
# plain boards keep the spacing; so a Spacing of 25 mm still gives 25 mm everywhere.
FINGER_GAP_MIN = 2.0                    # cm (20 mm)
FINGER_WEB = 0.6                        # cm: the finger gap is at least 2 x the bit + this (6 mm of web)
FINGER_BIT = 0.635                      # cm: the bit taken when Lay Flat does not know it (a typed spacing)


def finger_gap(bit=None):
    """cm: the least space round a finger board for a bit of this diameter (cm; None = FINGER_BIT)."""
    return max(FINGER_GAP_MIN, 2 * (bit if bit else FINGER_BIT) + FINGER_WEB)


def bit_of(o):
    """Lay Flat's bit (cm) from the settings o ('bit' = an index in BITS), None when it is not known."""
    try:
        b = int(o.get('bit'))
        return BITS[b][1] / 10 if 0 <= b < len(BITS) and BITS[b][1] else None
    except Exception:
        return None


FINGER_GAP = finger_gap()               # cm (20 mm): with the 1/4" bit; other modules and tests read this name
PLAIN_CM2 = 0.05                        # cm2: an outline this much smaller than its box is no plain rectangle


def bit_gap(i):
    return ('%.3f' % (BITS[i][1] + BIT_EXTRA)).rstrip('0').rstrip('.') + ' mm'


DEFAULTS = {'gap': '20 mm', 'layout': 0, 'sheet': 0, 'sl': '96 in', 'sw': '48 in', 'margin': '20 mm',
            'rotate': False, 'offcuts': '', 'bit': 1, 'showsheets': True, 'corner': 0,
            'only': False, 'pmargin': '10 mm',   # only: no new sheets; pmargin: edge margin on your own pieces
            'names': False, 'nameh': '6.35 mm'}  # Name every board (nm_names, 21 Dec 2026) and its letter height
# "Sheet 1 used" (0.10): a used rectangle on sheet 1 as parameters. No longer in the dialog (Start on sheet does it),
# but flats made with it keep these parameters and still nest around it
BLOCK_KEYS = ('bw', 'bh', 'bx', 'by', 'bt')
NEST_KEYS = ('layout', 'sheet', 'rotate', 'offcuts', 'bit', 'showsheets', 'corner', 'only', 'pmargin')   # in 'nest'
STOCK_TOL = 0.03                        # cm: a start sheet takes the boards within 0.3 mm of its thickness
STEP = 0.5                              # cm: slanted / curved edges of a start sheet are kept clear in 5 mm bands
WASTE = 25.0                            # cm2: a start sheet's used parts may be joined into one box blocking this much more
SHEET_GAP, ROW_GAP = 10.0, 20.0         # cm between sheets / between the rows of different thicknesses
EPS = 1e-6
nm = None


def _vis(inp, on):
    """Show / hide only when it changes: every change redraws the dialog and moves the typing cursor to the front."""
    on = bool(on)
    if inp.isVisible != on:
        inp.isVisible = on


def _text(inp, html):
    """Set a text box only when the text changes (same reason as _vis)."""
    if inp.formattedText != html:
        inp.formattedText = html

definition = None
stock_definition = None                   # NM Sheet Stock's timeline item type (register)
_menu = []                                # the right-click menu handler (register / unregister)


def _vec(a, b):
    return adsk.core.Vector3D.create(b.x - a.x, b.y - a.y, b.z - a.z)


def _centre(bb):
    return adsk.core.Point3D.create(*[(getattr(bb.minPoint, c) + getattr(bb.maxPoint, c)) / 2 for c in 'xyz'])


def _big_face(body):
    best = None
    for f in body.faces:
        if isinstance(f.geometry, adsk.core.Plane) and (best is None or f.area > best.area):
            best = f
    return best


def _move(tb, dx, dy, dz):
    t = adsk.core.Matrix3D.create()
    t.translation = adsk.core.Vector3D.create(dx, dy, dz)
    for b in (tb if isinstance(tb, list) else [tb]):     # a board with its engraved name: moved together
        adsk.fusion.TemporaryBRepManager.get().transform(b, t)


def _turn(grp, m):
    for b in grp:
        adsk.fusion.TemporaryBRepManager.get().transform(b, m)


def pair_names(bodies):
    """{index of a name (wire body, NM Engrave) -> index of its board}: by name ('Left name' on 'Left', in the same
    component), else the board whose box holds it."""
    def key(b):
        return b.assemblyContext.fullPathName if b.assemblyContext else ''
    solids = [i for i, b in enumerate(bodies) if b.isSolid]
    by_name = {(key(bodies[i]), bodies[i].name): i for i in solids}
    out = {}
    for i, b in enumerate(bodies):
        if b.isSolid:
            continue
        j = by_name.get((key(b), b.name[:-5])) if b.name.endswith(' name') else None
        if j is None:
            bb = b.boundingBox
            for k in solids:
                c = bodies[k].boundingBox.copy()
                c.expand(adsk.core.Point3D.create(c.minPoint.x - 0.01, c.minPoint.y - 0.01, c.minPoint.z - 0.01))
                c.expand(adsk.core.Point3D.create(c.maxPoint.x + 0.01, c.maxPoint.y + 0.01, c.maxPoint.z + 0.01))
                if c.contains(bb.minPoint) and c.contains(bb.maxPoint):
                    j = k
                    break
        if j is not None:
            out[i] = j
    return out


# ------------------------------------------------------------------------------------------------ nesting
def _inside(a, b):
    return a[0] >= b[0] - EPS and a[1] >= b[1] - EPS and a[0] + a[2] <= b[0] + b[2] + EPS and a[1] + a[3] <= b[1] + b[3] + EPS


class _Bin:
    """One sheet, packed with the MaxRects method (free rectangles may overlap)."""
    def __init__(self, key, L, W):
        self.key, self.L, self.W = key, L, W
        self.free = [(0.0, 0.0, L, W)]
        self.placed = []                        # (part id, x, y, turned)
        self.area = 0.0
        self.ext = (0.0, 0.0)                  # how far the boards reach along the length / across
        self.meta = None                       # your own piece: what arrange() needs to put the boards on it

    def find(self, w, h, turn, heur, ins=0.0):
        """ins: the part keeps this far from the bin's own edges (a plain board in a bin widened for finger room)."""
        best = None
        for fx, fy, fw, fh in self.free:
            if ins > EPS:
                x0, y0 = max(fx, ins), max(fy, ins)
                fw, fh = min(fx + fw, self.L - ins) - x0, min(fy + fh, self.W - ins) - y0
                fx, fy = x0, y0
                if fw <= EPS or fh <= EPS:
                    continue
            for pw, ph, r in (((w, h, False), (h, w, True)) if turn else ((w, h, False),)):
                if pw <= fw + EPS and ph <= fh + EPS:
                    lw, lh = fw - pw, fh - ph
                    s = ((min(lw, lh), max(lw, lh)) if heur == 0 else     # best short side fit
                         (fw * fh - pw * ph, min(lw, lh)) if heur == 1 else   # best area fit
                         (fy + ph, fx) if heur == 2 else                   # bottom left
                         (fx + pw, fy + ph) if heur == 3 else              # left end first: one clean offcut
                         (fx, fy))                                         # in rows across, from the start end
                    if best is None or s < best[0]:
                        best = (s, fx, fy, pw, ph, r)
        return best

    def clone(self):
        b = _Bin(self.key, self.L, self.W)
        b.free = list(self.free)
        b.meta = self.meta
        return b

    def put(self, pid, f):
        _, x, y, w, h, r = f
        self.placed.append((pid, x, y, r))
        self.area += w * h
        self.ext = (max(self.ext[0], x + w), max(self.ext[1], y + h))
        self.cut(x, y, w, h)

    def cut(self, x, y, w, h):
        """Takes x, y, w, h out of the free space (a placed board, or a used part of the sheet)."""
        out = []
        for fr in self.free:
            fx, fy, fw, fh = fr
            if x >= fx + fw - EPS or x + w <= fx + EPS or y >= fy + fh - EPS or y + h <= fy + EPS:
                out.append(fr)
                continue
            if x > fx + EPS:
                out.append((fx, fy, x - fx, fh))
            if x + w < fx + fw - EPS:
                out.append((x + w, fy, fx + fw - x - w, fh))
            if y > fy + EPS:
                out.append((fx, fy, fw, y - fy))
            if y + h < fy + fh - EPS:
                out.append((fx, y + h, fw, fy + fh - y - h))
        self.free = [a for i, a in enumerate(out)
                     if not any(j != i and _inside(a, b) and (not _inside(b, a) or j < i) for j, b in enumerate(out))]


def pack(parts, offcuts, sheet, turn, block=None, first=None, inset=None):
    """parts [(id, w, h)], offcuts [(key, L, W)] (filled first), sheet (L, W) or None; all sizes include the spacing.
    block: (x, y, w, h) already used on the first new sheet (that sheet gets .blocked = True).
    first: a _Bin filled before everything else (your own start sheet, its used parts already cut out), or a list
    of them (your pieces): they are tried in a few orders (as given, biggest first, smallest first).
    Returns (the sheets that got parts, ids that fit nowhere): the best of several orders and placement rules.
    Best = the fewest parts left and sheets, then the boards reaching the least far along the length (x) on the last
    sheet, then on the others: they fill rows across the whole width from the start end, and what is left is one
    clean strip across the far end (past a used part the rows take the whole width again).
    With several pieces of your own, after the parts left and the new sheets: the least on new sheets (the most on
    your pieces), then the fewest pieces used (the others stay whole).
    inset: {part id: distance} a part keeps from every bin's edges (see arrange: finger room only between boards)."""
    orders = (lambda p: -p[1] * p[2], lambda p: -max(p[1], p[2]), lambda p: -(p[1] + p[2]),
              lambda p: -p[1], lambda p: -p[2], lambda p: -min(p[1], p[2]))
    firsts = [] if first is None else list(first) if isinstance(first, (list, tuple)) else [first]
    many = len(firsts) > 1
    fos = [list(range(len(firsts)))]
    if many:
        room = lambda i: sum(f[2] * f[3] for f in firsts[i].free)
        for fo in (sorted(fos[0], key=lambda i: -room(i)), sorted(fos[0], key=room)):
            if fo not in fos:
                fos.append(fo)
    best = None
    for fo in fos:
        for order in orders:
            for heur in (0, 1, 2, 3, 4):
                bins = [firsts[i].clone() for i in fo] + [_Bin(k, L, W) for k, L, W in offcuts]
                n_off, left, blk = len(bins), [], block
                for pid, w, h in sorted(parts, key=order):
                    ins = inset.get(pid, 0.0) if inset else 0.0
                    for b in bins:
                        f = b.find(w, h, turn, heur, ins)
                        if f:
                            b.put(pid, f)
                            break
                    else:
                        if sheet and blk:                   # the part-used sheet is the first new one
                            b = _Bin('sheet', *sheet)
                            b.cut(*blk)
                            b.blocked, blk = True, None
                            bins.append(b)
                            f = b.find(w, h, turn, heur, ins)
                            if f:
                                b.put(pid, f)
                                continue
                        b = _Bin('sheet', *sheet) if sheet else None
                        f = b.find(w, h, turn, heur, ins) if b else None
                        if f:
                            b.put(pid, f)
                            bins.append(b)
                        else:
                            left.append(pid)
                new = [b for b in bins[n_off:] if b.placed]
                own = [b for b in bins[:len(fo)] if b.placed]
                last = new[-1] if new else None     # least on the last new sheet, the biggest clean offcut, packed tight
                if last is None and own:
                    last = own[-1]                  # all on your own pieces: keep the last one's biggest clean offcut
                reach = round(last.ext[0], 1) if last else 0.0
                others = round(sum(b.ext[0] for b in bins if b.placed and b is not last), 1)
                score = (len(left), len(new), round(sum(b.area for b in new), 1) if many else 0.0,
                         len(own) if many else 0, reach, others, round(last.area, 1) if last else 0.0,
                         -round(max((f[2] * f[3] for f in last.free), default=0.0), 1) if last else 0.0,
                         round(last.ext[0] * last.W + last.ext[1] * last.L, 1) if last else 0.0)
                if best is None or score < best[0]:
                    best = (score, [b for b in bins if b.placed], left)
    return best[1], best[2]


# ------------------------------------------------------------------------------------------------ try harder (15 Dec 2026)
# pack() is quick but greedy: on the user's 16.5 in piece it left a Small Box's lid out where a fit exists (by eye
# and by search). When boards are left over (or would open a new sheet) while your own pieces are in use, these
# search harder, piece by piece, in the boards' own frame (x along the piece length from the start corner, y across,
# both from the edge margin): every order of the boards and both turns, each board at its first free spot (least
# far along, then across), the same layout reached twice searched once; above FIT_EXACT boards on a piece: many
# orders (fixed ones, then seeded shuffles). Spacing as arrange() keeps it: plain boards the spacing apart, a board
# with finger joints max(finger gap, spacing) from every neighbour, the edge margin to the piece edges, cut-away parts
# (grown by the margin) free, finger boards D more from them. The work is counted in steps, not seconds, so the
# same input always gives the same layout (the clock only stops a run that would pass FIT_HARD seconds).
# Note: pack() packs a finger board as its box + dd all round, so two finger boards end up finger gap + dd apart
# (30 mm at 10 mm spacing); the harder search keeps exactly max(finger gap, spacing) between them, the rule itself.
FIT_EXACT = 8                           # boards on one piece searched over every order and turn
FIT_STEPS = 600000                      # work steps for one Lay Flat compute (a step is about 1.5 to 3 us: 1 to 2 s)
FIT_LIVE = 80000                        # the same for the dialog's "With these settings" line (under 0.3 s)
FIT_HARD = 2.5                          # seconds: never more, whatever the steps say
FIT_FULL = 6                            # up to this many boards: also every free corner, not only the first spot
ORDERS_MAX, ORDERS_STILL = 200, 40      # more boards than FIT_EXACT: at most this many orders, or this many without gain


class _Budget:
    """Work steps left for the harder search, and the clock that stops it at FIT_HARD seconds."""
    def __init__(self, steps, hard=FIT_HARD, end=None):
        self.left, self.cut, self.n = steps, False, 0
        self.end = end if end is not None else time.perf_counter() + hard

    def take(self, k=1):
        self.left -= k
        self.n += 1
        if self.left < 0 or (self.n & 127 == 0 and time.perf_counter() > self.end):
            self.left, self.cut = -1, True
        return self.left >= 0

class _Fit:
    """One piece: w x h boards placed in its own frame 0..U x 0..V (the boards themselves, without spacing)."""

    def __init__(self, U, V, gap, fc, D, obst, turn, bud):
        self.U, self.V, self.gap, self.fc, self.D, self.turn, self.bud = U, V, gap, fc, D, turn, bud
        self.obst = list(obst)              # (x0, y0, x1, y1): plain boards stay out, finger boards D further
        self.obf = [(a - D, b - D, c + D, d + D) for a, b, c, d in self.obst] if D > EPS else self.obst

    def ok(self, lay, x, y, w, h, f):
        if x < -EPS or y < -EPS or x + w > self.U + EPS or y + h > self.V + EPS:
            return False
        for q in lay:
            c = self.fc if (f or q[4]) else self.gap
            if x < q[2] + c - EPS and x + w + c > q[0] + EPS and y < q[3] + c - EPS and y + h + c > q[1] + EPS:
                return False
        for o in (self.obf if f else self.obst):
            if x < o[2] - EPS and x + w > o[0] + EPS and y < o[3] - EPS and y + h > o[1] + EPS:
                return False
        return True

    def spots(self, lay, w, h, f, first=True):
        """Where a w x h board can go among the boards in lay [(x0, y0, x1, y1, finger, ...)]: the first free spot
        (least far along x, then y), or with first=False every free spot pushed against something on both sides.
        Every free place can slide back to one of these, so a board that has none fits nowhere."""
        if not self.bud.take(1 + len(lay)):
            return []
        if w > self.U + EPS or h > self.V + EPS:
            return []
        gap, fc = self.gap, self.fc
        cl = [(q[2] + (fc if (f or q[4]) else gap), q[3] + (fc if (f or q[4]) else gap)) for q in lay]
        obs = self.obf if f else self.obst
        xs = sorted(set([0.0] + [c[0] for c in cl] + [o[2] for o in obs]))
        ys = sorted(set([0.0] + [c[1] for c in cl] + [o[3] for o in obs]))
        out = []
        for x in xs:
            if x + w > self.U + EPS:
                break
            for y in ys:
                if y + h > self.V + EPS:
                    break
                if self.ok(lay, x, y, w, h, f):
                    if first:
                        return [(x, y)]
                    if (x < EPS or not self.ok(lay, x - 1e-3, y, w, h, f)) and \
                            (y < EPS or not self.ok(lay, x, y - 1e-3, w, h, f)):
                        out.append((x, y))
        return out

    def run(self, boards, must=(), full=False):
        """boards [(id, w, h, finger)]: the most of them on the piece, all of must among them (else none).
        Returns {id: (x, y, turned)}; the best is the most boards, then the most area, then the least far along."""
        must = set(must)
        if len(boards) > FIT_EXACT:
            return self.orders(boards, must)
        cls = {}
        for b in sorted(boards, key=lambda b: b[0] not in must):     # the same size: the ones that must, first
            cls.setdefault((round(b[1], 5), round(b[2], 5), bool(b[3])), []).append(b[0])
        keys = sorted(cls, key=lambda k: (-k[0] * k[1], -max(k[0], k[1]), k))
        mk = {k for k in keys if must & set(cls[k])}
        need = {k: len(must & set(cls[k])) for k in mk}
        n_all, best, seen = len(boards), [None], set()

        def score(lay):
            return (len(lay), round(sum((q[2] - q[0]) * (q[3] - q[1]) for q in lay), 3),
                    -round(max(q[2] for q in lay), 3) if lay else 0.0, -round(max(q[3] for q in lay), 3) if lay else 0.0)

        def keep(lay):
            got = {}
            for q in lay:
                got[q[5]] = got.get(q[5], 0) + 1
            if any(got.get(k, 0) < need[k] for k in mk):
                return
            s = score(lay)
            if best[0] is None or s > best[0][0]:
                best[0] = (s, list(lay))

        def dfs(lay, left):
            if self.bud.left < 0:
                return True
            kids = []
            for k in keys:
                if not left[k]:
                    continue
                w, h, f = k
                for r in ((False, True) if self.turn and abs(w - h) > EPS else (False,)):
                    a, b_ = (h, w) if r else (w, h)
                    for s in self.spots(lay, a, b_, f, not full):
                        kids.append((k, r, s, a, b_))
            if not kids:
                keep(lay)
                return len(lay) == n_all
            ks = set(c[0] for c in kids)
            for k in mk:                    # a board that must be on this piece fits nowhere now: dead end
                placed = len(cls[k]) - left[k]
                if k not in ks and placed < need[k]:
                    return False
            if best[0] is not None and len(lay) + sum(left[k] for k in ks) <= best[0][0][0]:
                return False                # cannot beat the best: every board that still fits, at most
            for k, r, (x, y), a, b_ in kids:
                q = (x, y, x + a, y + b_, k[2], k, r)
                st = frozenset((p[5], p[6], round(p[0], 6), round(p[1], 6)) for p in lay + [q])
                if st in seen:
                    continue
                seen.add(st)
                left[k] -= 1
                stop = dfs(lay + [q], left)
                left[k] += 1
                if stop:
                    return True
            return False
        dfs([], {k: len(v) for k, v in cls.items()})
        if best[0] is None:
            return {}
        out, nxt = {}, {k: 0 for k in cls}
        for q in sorted(best[0][1], key=lambda q: (q[0], q[1])):
            k = q[5]
            out[cls[k][nxt[k]]] = (q[0], q[1], q[6])
            nxt[k] += 1
        return out

    def orders(self, boards, must):
        """Many boards on one piece: each order of a fixed list and then seeded shuffles, every board at its first
        free spot (turned when that spot is nearer the start). Stops at all placed or when the steps run out."""
        import random
        keys = (lambda b: -b[1] * b[2], lambda b: -max(b[1], b[2]), lambda b: -(b[1] + b[2]),
                lambda b: -b[1], lambda b: -b[2], lambda b: -min(b[1], b[2]))
        base = sorted(boards, key=lambda b: (b[0] not in must, -b[1] * b[2], b[0]))
        rnd = random.Random(len(boards) * 7919 + int(sum(b[1] * 1000 + b[2] for b in boards)))
        best, still = None, 0
        seqs = [sorted(boards, key=lambda b, kf=kf: (b[0] not in must, kf(b), b[0])) for kf in keys]
        for n in range(ORDERS_MAX):
            if still >= ORDERS_STILL:           # no better layout for a while: this is it
                break
            if n < len(seqs):
                seq = seqs[n]
            else:
                rest = [b for b in base if b[0] not in must]
                rnd.shuffle(rest)
                head = [b for b in base if b[0] in must]
                rnd.shuffle(head)
                seq = head + rest
            lay, pos, bad = [], {}, False
            for i, w, h, f in seq:
                got = None
                for r in ((False, True) if self.turn and abs(w - h) > EPS else (False,)):
                    a, b_ = (h, w) if r else (w, h)
                    s = self.spots(lay, a, b_, f)
                    if s and (got is None or s[0] < got[0]):
                        got = (s[0], r, a, b_)
                if self.bud.left < 0:
                    break
                if got is None:
                    if i in must:
                        bad = True
                        break
                    continue
                (x, y), r, a, b_ = got
                lay.append((x, y, x + a, y + b_, f))
                pos[i] = (x, y, r)
            if self.bud.left < 0 and n:
                break
            if bad:
                continue
            s = (len(pos), round(sum((q[2] - q[0]) * (q[3] - q[1]) for q in lay), 3),
                 -round(max((q[2] for q in lay), default=0.0), 3))
            if best is None or s > best[0]:
                best, still = (s, pos), 0
            else:
                still += 1
            if len(pos) == len(boards):
                break
        return best[1] if best else {}


def fit_piece(geo, boards, must, gap, D, turn, bud, full=True):
    """The best layout of boards [(id, w, h, finger)] on one piece geo = (U, V, cut-away parts) -> {id: (x, y, r)}.
    The first spot of every order first; when that leaves boards out, small sets also try every free corner."""
    fc = gap + D if D > EPS else gap
    ft = _Fit(geo[0], geo[1], gap, fc, D, geo[2], turn, bud)
    pos = ft.run(boards, must)
    if full and len(pos) < len(boards) and len(boards) <= FIT_FULL and bud.left > 0:
        more = ft.run(boards, must, full=True)
        if len(more) > len(pos):
            pos = more
    return pos


def piece_geo(st, fu, fv, pm, gap):
    """Your piece in the packer's frame (flipped to start at the chosen corner): (blocks for the bin cut, as
    arrange() has always cut them, and (U, V, cut-away parts) in the boards' frame for the harder search)."""
    blocks = [(st['L'] - ux - uw if fu else ux, st['W'] - uy - uh if fv else uy, uw, uh)
              for ux, uy, uw, uh in st['blocks']]
    c = max(pm, gap)                        # a cut-away edge is a sheet edge: the edge margin (at least the spacing)
    E = coarse([(ux - c, uy - c, uw + 2 * c, uh + 2 * c) for ux, uy, uw, uh in blocks])
    return E, (st['L'] - 2 * pm, st['W'] - 2 * pm, [(ux - pm, uy - pm, ux - pm + uw, uy - pm + uh) for ux, uy, uw, uh in E])


def piece_bin(st, fu, fv, pm, gap, D):
    """Your piece as pack()'s first bin: D wider on each side (finger room), its cut-away parts taken out, .meta =
    (st, fu, fv) for arrange(), .geo for the harder search."""
    fb = _Bin('mine', st['L'] - 2 * pm + gap + 2 * D, st['W'] - 2 * pm + gap + 2 * D)
    E, fb.geo = piece_geo(st, fu, fv, pm, gap)        # cut-away parts grown by max(pm, gap)
    for ux, uy, uw, uh in E:
        fb.cut(ux - pm + gap + D, uy - pm + gap + D, uw - gap, uh - gap)   # a board at p (from pm - D + p) keeps c
    fb.meta = (st, fu, fv)
    return fb


def _to_bin(fb, pos, sizes, dd, D):
    """A fresh copy of your piece's bin with the boards at pos (boards' frame) as pack() would have put them: a
    finger board's packer spot is its own corner (arrange adds dd), a plain board's lies D further (the inset)."""
    b = fb.clone()
    for pid, (x, y, r) in sorted(pos.items(), key=lambda t: (t[1][0], t[1][1], t[0])):
        sh = 0.0 if pid in dd else D
        w, h = sizes[pid]
        b.placed.append((pid, x + sh, y + sh, r))
        b.area += w * h
        b.ext = (max(b.ext[0], x + sh + (h if r else w)), max(b.ext[1], y + sh + (w if r else h)))
    return b


def harder(firsts, bins, left, sizes, dd, D, gap, turn, bud, only, repack, full=True):
    """pack()'s result made better where it can: boards left over (Only my pieces) or on leftovers / new sheets
    are tried on your pieces with the harder search. firsts: your pieces' bins (fresh, .geo set), bins / left: what
    pack() gave, sizes {id: (w, h)}, repack(ids) -> (bins, left) for what still has to go elsewhere (not only).
    Returns (bins, left, changed). Taken only when it places more boards, or as many on fewer new sheets / pieces."""
    mine = {id(b.meta): b for b in bins if b.key == 'mine'}
    on = {k: [p[0] for p in mine[id(f.meta)].placed] if id(f.meta) in mine else [] for k, f in enumerate(firsts)}
    if only:
        extra = list(left)
    else:
        extra = list(left) + [p[0] for b in bins if b.key != 'mine' for p in b.placed]
    if not extra:
        return bins, left, False
    if not only:                            # new sheets allowed: worth it only if it can save one (by area)
        cap = sum((f.geo[0] + gap) * (f.geo[1] + gap) for f in firsts) - sum(
            (sizes[i][0] + gap) * (sizes[i][1] + gap) for k in on for i in on[k])
        need = sum((sizes[i][0] + gap) * (sizes[i][1] + gap) for i in extra if i not in left)
        if need > cap + EPS:
            return bins, left, False
    fin = lambda i: i in dd
    bl = lambda ids: [(i, sizes[i][0], sizes[i][1], fin(i)) for i in ids]

    def result(lays, rest):
        """bins for the layouts {piece k: pos} (others as pack had them), + what goes elsewhere."""
        nb = []
        for k, f in enumerate(firsts):
            if k in lays:
                if lays[k]:
                    nb.append(_to_bin(f, lays[k], sizes, dd, D))
            elif id(f.meta) in mine:
                nb.append(mine[id(f.meta)])
        if only:
            return nb + [b for b in bins if b.key != 'mine'], sorted(rest, key=lambda i: left.index(i)
                                                                     if i in left else len(left) + i)
        ob, ol = repack(rest) if rest else ([], [])
        return nb + ob, ol

    def score(nb, nl):
        return (len(nl), sum(1 for b in nb if b.key == 'sheet'), sum(1 for b in nb if b.key not in ('mine', 'sheet')),
                round(sum(sizes[p[0]][0] * sizes[p[0]][1] for b in nb if b.key != 'mine' for p in b.placed), 1),
                sum(1 for b in nb if b.key == 'mine'))
    best = (score(bins, left), bins, left)
    # A: each piece in use keeps its boards and takes what it can of the rest; then the unused pieces
    order = [k for k in on if on[k]] + [k for k in on if not on[k]]
    rest, lays = list(extra), {}
    for k in order:
        if not rest or bud.left < 0:
            break
        pos = fit_piece(firsts[k].geo, bl(on[k] + rest), on[k], gap, D, turn, bud, full)
        if pos and len(pos) > len(on[k]):
            lays[k] = pos
            rest = [i for i in rest if i not in pos]
    if lays:
        nb, nl = result(lays, rest)
        s = score(nb, nl)
        if s < best[0]:
            best = (s, nb, nl)
    # B: start again, the roomiest piece first, each taking the most boards it can (fewer pieces in use)
    if bud.left > 0 and len(firsts) > 1:
        pool = [i for k in on for i in on[k]] + extra
        pool = sorted(set(pool), key=pool.index)
        room = lambda k: firsts[k].geo[0] * firsts[k].geo[1]
        lays2, rest2 = {}, list(pool)
        for k in sorted(range(len(firsts)), key=lambda k: (-room(k), k)):
            if not rest2 or bud.left < 0:
                break
            pos = fit_piece(firsts[k].geo, bl(rest2), (), gap, D, turn, bud, full)
            lays2[k] = pos
            rest2 = [i for i in rest2 if i not in pos]
        if bud.left >= 0:
            for k in range(len(firsts)):
                lays2.setdefault(k, {})
            nb, nl = result(lays2, rest2)
            s = score(nb, nl)
            if s < best[0]:
                best = (s, nb, nl)
    return best[1], best[2], best[1] is not bins


def fit_tip(pcs, bins, left, sizes, flats, dd, gap, pm, o, bud):
    """Boards left over on your pieces (Only my pieces): the smallest single change that fits them all, as one
    plain sentence ('' when none is found). Tried each alone, the cheap way first: the edge margin on your pieces
    (15, 10, 5 mm, never below 5), the spacing (5 mm steps down to the bit + 1 mm, or 8 mm with no bit picked; finger
    boards keep the finger gap), turning boards (when off). Each kind is first tried at its far end: no fit there, none
    nearer either (a smaller margin or spacing only ever gives more room). Every fit said was found, by the same
    search and spacing rules as the layout itself."""
    ids = [p[0] for b in bins if b.key == 'mine' for p in b.placed] + list(left)
    fing = {}
    fgap = finger_gap(bit_of(o))

    def fingers(i, g):
        if g >= fgap - EPS:
            return False
        if gap < fgap - EPS:
            return i in dd
        if i not in fing:
            fing[i] = bool(has_fingers(flats[i][0]))
        return fing[i]

    def allfit(pm2, g2, rot):
        """The layout steps again with the change (pack(), then the harder search): all of ids on your pieces?"""
        dd2 = {i: fgap - g2 for i in ids if fingers(i, g2)}
        D2 = fgap - g2 if dd2 else 0.0
        parts2 = [(i, sizes[i][0] + g2 + 2 * dd2.get(i, 0.0), sizes[i][1] + g2 + 2 * dd2.get(i, 0.0)) for i in ids]
        ins2 = {i: D2 for i in ids if i not in dd2} if D2 else None
        fs = [piece_bin(st, fu, fv, pm2, g2, D2) for st, fu, fv in pcs if min(st['L'], st['W']) > 2 * pm2 + EPS]
        if not fs:
            return False
        b2, l2 = pack(parts2, [], None, rot, None, fs, ins2)
        if l2 and bud.left >= 0:
            b2, l2, _ = harder(fs, b2, l2, sizes, dd2, D2, g2, rot, bud, True, None, full=False)
        return not l2

    def first(cands, f):
        """The candidate nearest the setting now that fits (cands from near to far), or None. Tried from the far
        end inwards up to the first that does not fit: a fit is cheap to find, a miss is costly to be sure of, so
        one miss per kind; when the steps run out the nearest fit found so far is said (it was found, so it fits)."""
        got = None
        for c in reversed(cands):
            if bud.left < 0 or not f(c):
                break
            got = c
        return got
    out = []
    lab = 'Edge margin on my pieces' if o.get('pmargin') is not None else 'Edge margin'
    v = first([c for c in (1.5, 1.0, 0.5) if c < pm - EPS], lambda c: allfit(c, gap, o['rotate']))
    if v is not None:
        out.append('%s %s mm' % (lab, _mm(v)))
    b = o.get('bit')
    lo = (BITS[b][1] + 1.0) / 10 if isinstance(b, int) and 0 <= b < len(BITS) and BITS[b][1] else 0.8
    lo = math.ceil(lo * 20 - 1e-6) / 20     # up to a whole half mm (1/4" bit: 7.5 mm, never 7.35 shown as 7.3)
    cands = [k * 0.5 for k in range(int(gap / 0.5 + EPS), 0, -1) if lo + EPS < k * 0.5 < gap - EPS]
    if lo < gap - EPS:
        cands.append(lo)
    v = first(cands, lambda c: allfit(pm, c, o['rotate']))
    if v is not None:
        fb = any(fingers(i, v) for i in ids)
        out.append('Spacing %s mm%s' % (_mm(v), ' (finger boards keep %s mm)' % _mm(fgap) if fb else ''))
    if not o['rotate'] and bud.left >= 0 and allfit(pm, gap, True):
        out.append('Turn boards 90° on')
    if out:
        return 'All %d fit with %s.' % (len(ids), ', or '.join(out))
    if bud.left < 0:
        return ''
    return 'No single change found that fits all %d (edge margin down to 5 mm, spacing down to %s mm%s).' % (
        len(ids), _mm(lo), ', turning' if not o['rotate'] else '')


def parse_offcuts(text):
    """'600 x 900; 450 x 1200 x 18' -> [(length, width, thickness or None)] in cm, length >= width. Plain numbers are
    mm; '24 in x 30 in' works too. Raises ValueError with a readable message."""
    um = nm.design().unitsManager if nm else None
    out = []
    for piece in re.split(r'[;,\n]+', text or ''):
        piece = piece.strip()
        if not piece:
            continue
        toks = [t.strip() for t in re.split(r'\s*[xX×*]\s*', piece) if t.strip()]
        if len(toks) not in (2, 3):
            raise ValueError('Leftover "%s": write it as length x width, or length x width x thickness' % piece)
        try:
            v = [um.evaluateExpression(t, 'mm') for t in toks]
        except Exception:
            raise ValueError('Leftover "%s": could not read the sizes' % piece)
        if min(v) <= 0:
            raise ValueError('Leftover "%s": sizes must be above 0' % piece)
        L, W = max(v[:2]), min(v[:2])
        out.append((L, W, v[2] if len(v) == 3 else None))
    return out


def _mm(cm):
    return ('%.1f' % (cm * 10)).rstrip('0').rstrip('.')


# ------------------------------------------------------------------------------------------------ your own sheet
def _merge(iv):
    """Sorted, touching / overlapping x intervals joined."""
    out = []
    for a, b in sorted(iv):
        if out and a <= out[-1][1] + EPS:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _meet(p, q):
    """Where two interval lists both are."""
    out, i, j = [], 0, 0
    while i < len(p) and j < len(q):
        a, b = max(p[i][0], q[j][0]), min(p[i][1], q[j][1])
        if b > a + EPS:
            out.append((a, b))
        if p[i][1] < q[j][1]:
            i += 1
        else:
            j += 1
    return out


def _inside_band(segs, ya, yb):
    """The x intervals inside the outline (even-odd) over the whole band ya..yb (no corner strictly inside it).
    A slanted edge counts with the side of the band that keeps the interval inside."""
    ym = (ya + yb) / 2
    xs = []
    for (x0, y0), (x1, y1) in segs:
        if (y0 > ym) != (y1 > ym):
            xa = x0 + (x1 - x0) * (ya - y0) / (y1 - y0)
            xb = x0 + (x1 - x0) * (yb - y0) / (y1 - y0)
            xs.append(((xa + xb) / 2, min(xa, xb), max(xa, xb)))
    xs.sort()
    return _merge([(xs[i][2], xs[i + 1][1]) for i in range(0, len(xs) - 1, 2) if xs[i + 1][1] > xs[i][2] + EPS])


def free_blocks(top, bot, L, W, step=STEP):
    """What is NOT free on a sheet seen from above, as rectangles [(x, y, w, h)] in its own frame (0..L along the
    length, 0..W across), plus the free area. Free = inside the top face(s) and inside the bottom face(s), so a part
    cut away, a hole, a pocket (top lower there) or a cut from below all count as used. top / bot: the faces' edges
    as segments [((x0, y0), (x1, y1))], all loops, any order or direction (inside = an odd number of crossings).
    Cut in bands at every corner height: exact for edges along the sheet's length / width; slanted and curved edges
    are kept clear in bands of at least `step` (a little more is blocked there, never less)."""
    ys = sorted(set(round(y, 6) for sg in (top, bot) for a, b in sg for y in (a[1], b[1])) | {0.0, round(W, 6)})
    ys = [y for y in ys if -EPS <= y <= W + EPS]
    bands = [(ya, yb, _meet(_inside_band(top, ya, yb), _inside_band(bot, ya, yb)))
             for ya, yb in zip(ys, ys[1:]) if yb - ya > EPS]
    rows, run = [], None                    # thin bands (curves: many corners) joined into rows of >= step
    for ya, yb, fr in bands:
        if yb - ya >= step:
            if run:
                rows.append(run)
                run = None
            rows.append((ya, yb, fr))
        else:
            run = (ya, yb, fr) if run is None else (run[0], yb, _meet(run[2], fr))
            if run[1] - run[0] >= step:
                rows.append(run)
                run = None
    if run:
        rows.append(run)
    out, open_, area = [], {}, 0.0
    for ya, yb, fr in rows:
        area += sum(b - a for a, b in fr) * (yb - ya)
        cuts, x = [], 0.0
        for a, b in fr:
            if a > x + EPS:
                cuts.append((x, a))
            x = max(x, b)
        if x < L - EPS:
            cuts.append((x, L))
        now = {}
        for a, b in cuts:                   # the same cut as in the row below: one taller rectangle
            k = (round(a, 5), round(b, 5))
            r = open_.pop(k, None)
            if r and abs(r[1] - ya) < EPS:
                now[k] = (r[0], yb)
            else:
                if r:
                    out.append((k, r))
                now[k] = (ya, yb)
        out += list(open_.items())
        open_ = now
    out += list(open_.items())
    return [(a, y0, b - a, y1 - y0) for (a, b), (y0, y1) in out], area


def coarse(rects, waste=WASTE):
    """Fewer, bigger used rectangles [(x, y, w, h)]: two are joined into their box while that blocks at most `waste`
    more than they do (a round hole cut in bands is many thin rectangles; every one slows the nesting down).
    Only ever more blocked, never less."""
    rs = [[x, y, x + w, y + h, w * h] for x, y, w, h in rects]     # x0, y0, x1, y1, area really used (at least)
    joined = True
    while joined:
        joined = False
        for i in range(len(rs)):
            a = rs[i]
            best = None
            for j in range(i + 1, len(rs)):
                b = rs[j]
                box = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                ov = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
                real = a[4] + b[4] - ov
                extra = (box[2] - box[0]) * (box[3] - box[1]) - real
                if extra <= waste + EPS and (best is None or extra < best[0]):
                    best = (extra, j, list(box) + [real])
            if best:
                rs[i] = best[2]
                del rs[best[1]]
                joined = True
                break
    return [(x0, y0, x1 - x0, y1 - y0) for x0, y0, x1, y1, _ in rs]


def _grain(segs, pts):
    """The angle of the sheet's length: along its longest straight edge, turned to the longer side."""
    best, ang = 0.0, 0.0
    for (x0, y0), (x1, y1) in segs:
        d = math.hypot(x1 - x0, y1 - y0)
        if d > best + EPS:
            best, ang = d, math.atan2(y1 - y0, x1 - x0)
    ang = (ang + math.pi / 4) % (math.pi / 2) - math.pi / 4
    if abs(ang) < 1e-7:
        ang = 0.0
    c, s = math.cos(ang), math.sin(ang)
    us = [c * x + s * y for x, y in pts]
    vs = [-s * x + c * y for x, y in pts]
    if max(vs) - min(vs) > max(us) - min(us) + EPS:
        ang += math.pi / 2                   # long side across: the length (grain) runs along the other edge
    return ang


def _segs(face, m=None):
    """A face's edges as straight pieces in XY (all loops: outline and holes). m: a transform for the points."""
    out = []
    for lp in face.loops:
        for e in lp.edges:
            ev = e.evaluator
            ok, p0, p1 = ev.getParameterExtents()
            ok2, pts = ev.getStrokes(p0, p1, 0.005) if ok else (False, [])
            if not ok2 or len(pts) < 2:
                raise ValueError('Could not read an edge of the sheet.')
            q = []
            for p in pts:
                if m is not None:
                    p = p.copy()
                    p.transformBy(m)
                q.append((p.x, p.y))
            out += list(zip(q, q[1:]))
    return out


def _ctx_mats(body):
    """Ways to bring a body's edges from its component's space to the model's: the context's transform2, and the
    occurrences' own transforms joined by hand down the chain (a piece in a component inside "Sheet stock ...")."""
    ctx = body.assemblyContext
    if not ctx:
        return []
    out = [ctx.transform2]
    try:
        m, o = adsk.core.Matrix3D.create(), ctx
        while o:
            n = o.nativeObject if o.assemblyContext else o
            m.transformBy((n or o).transform2)
            o = o.assemblyContext
        out.append(m)
    except Exception:
        pass
    return out


def _face_up(body):
    """The board's own say on which face goes up: 'outside' when NM Small Box marked it (attribute 'faceup': a
    sliding lid with a finger pull slot in its top), else '' (inside face up, as always)."""
    try:
        a = (body.nativeObject if body.assemblyContext else body).attributes.itemByName(ATTR, 'faceup')
        return a.value if a is not None else ''
    except Exception:
        return ''


def up_flip(to, mark='', side=None):
    """Lay flat: True = turn the big face's normal n round before it is laid pointing up. to = n . (board centre ->
    middle of its box): > 0, n points inside. The face that goes up: the outside when the board is marked
    (_face_up 'outside': a lid with a finger pull in its top, with or without engraved names), else the side with
    the engraved name (side = n . (board centre -> name), None = no name), else the inside."""
    if mark in ('outside', 'top'):
        to = -to
    elif side is not None and abs(side) > 1e-4:
        to = side
    return to < -1e-6


def _grain_y(body, m):
    """The angle (in XY) of a piece's own Y axis when NM Sheet Stock marked it ('grain' = 'Y': its length runs
    along Y), else None. m: its component's transform to the model (None: lies as made)."""
    try:
        a = (body.nativeObject if body.assemblyContext else body).attributes.itemByName(ATTR, 'grain')
        if a is None or a.value != 'Y':
            return None
        v = adsk.core.Vector3D.create(0, 1, 0)
        if m is not None:
            v.transformBy(m)
        return math.atan2(v.y, v.x)
    except Exception:
        return None


def sheet_shape(body, step=STEP):
    """Your own sheet as the nesting needs it: {'t': thickness, 'z0': bottom, 'L', 'W': its length / width,
    'ox', 'oy', 'ang': where its frame (lower left, length along) lies in XY, 'blocks': used parts [(x, y, w, h)] in
    its frame, 'free': free area, 'box': (x0, y0, x1, y1) in XY, 'name'}. Raises ValueError (a readable message)."""
    bb = body.boundingBox
    z0, z1 = bb.minPoint.z, bb.maxPoint.z
    t = z1 - z0
    tops, bots = [], []
    for f in body.faces:
        if not isinstance(f.geometry, adsk.core.Plane):
            continue
        fb = f.boundingBox
        if fb.maxPoint.z - fb.minPoint.z > 1e-4:
            continue
        if abs(fb.maxPoint.z - z1) < 1e-4:
            tops.append(f)
        elif abs(fb.minPoint.z - z0) < 1e-4:
            bots.append(f)
    dx, dy = bb.maxPoint.x - bb.minPoint.x, bb.maxPoint.y - bb.minPoint.y
    if not tops or not bots or t >= min(dx, dy) - EPS:
        raise ValueError('The sheet "%s" must lie flat, its big face up (thickness along Z).' % body.name)

    def read(m):
        return [s for f in tops for s in _segs(f, m)], [s for f in bots for s in _segs(f, m)]

    def fits(sg):
        xs = [p[0] for s in sg for p in s]
        ys = [p[1] for s in sg for p in s]
        return (abs(min(xs) - bb.minPoint.x) < 0.01 and abs(max(xs) - bb.maxPoint.x) < 0.01 and
                abs(min(ys) - bb.minPoint.y) < 0.01 and abs(max(ys) - bb.maxPoint.y) < 0.01)
    top, bot = read(None)
    ms = _ctx_mats(body)
    used = None
    for m in ms:                                # edges in the component's own space: to the model's
        if fits(top + bot):
            break
        top, bot = read(m)
        used = m
    if not fits(top + bot):
        raise ValueError('Could not read the outline of the sheet "%s".' % body.name)
    pts = [p for s in top + bot for p in s]
    ang = _grain(top, pts)
    gy = _grain_y(body, used or (ms[-1] if ms else None))
    if gy is not None:                          # a square piece of NM Sheet Stock: its length (the grain) is its Y
        c, s_ = math.cos(ang), math.sin(ang)
        us = [c * x + s_ * y for x, y in pts]
        vs = [-s_ * x + c * y for x, y in pts]
        if abs((max(us) - min(us)) - (max(vs) - min(vs))) < 0.05:
            ang = gy
    c, s_ = math.cos(ang), math.sin(ang)
    u0 = min(c * x + s_ * y for x, y in pts)
    v0 = min(-s_ * x + c * y for x, y in pts)
    loc = lambda p: (c * p[0] + s_ * p[1] - u0, -s_ * p[0] + c * p[1] - v0)
    top = [(loc(a), loc(b)) for a, b in top]
    bot = [(loc(a), loc(b)) for a, b in bot]
    L = max(max(a[0], b[0]) for a, b in top + bot)
    W = max(max(a[1], b[1]) for a, b in top + bot)
    blocks, free = free_blocks(top, bot, L, W, step)
    return {'t': t, 'z0': z0, 'L': L, 'W': W, 'ang': ang, 'ox': c * u0 - s_ * v0, 'oy': s_ * u0 + c * v0,
            'blocks': blocks, 'free': free, 'name': body.name,
            'box': (bb.minPoint.x, bb.minPoint.y, bb.maxPoint.x, bb.maxPoint.y)}


def board_thick(b):
    """A board's thickness: its extent along the normal of its largest flat face (the way Lay Flat lays it)."""
    f = _big_face(b) if b.isSolid else None
    if f is None:
        return None
    n = f.geometry.normal
    d = [v.geometry.x * n.x + v.geometry.y * n.y + v.geometry.z * n.z for v in b.vertices]
    return (max(d) - min(d)) / (n.length or 1.0) if d else None


def has_fingers(b):
    """A laid-flat board whose outline is not a plain rectangle (finger joints, tenons, a cut corner): the outer
    loop of its bottom face covers clearly less (PLAIN_CM2) than its own box. Its area is used, not its edge count:
    Fusion can split a straight edge in two (more edges, still a rectangle), and a hole is not in the outer loop.
    None (falsy) when it cannot be read: the board then keeps the plain spacing (as before) and arrange() names it."""
    try:
        import nm_tabs
        z0 = b.boundingBox.minPoint.z
        fs = [f for f in b.faces if isinstance(f.geometry, adsk.core.Plane)
              and abs(f.boundingBox.minPoint.z - z0) < 1e-4 and abs(f.boundingBox.maxPoint.z - z0) < 1e-4]
        if not fs:
            return None
        f = max(fs, key=lambda f: f.area)
        lp = next((l for l in f.loops if l.isOuter), None)
        if lp is None:
            return None
        pieces = []
        for e in lp.edges:
            ev = e.evaluator
            ok, p0, p1 = ev.getParameterExtents()
            ok2, pts = ev.getStrokes(p0, p1, 0.005) if ok else (False, [])
            if not ok2 or len(pts) < 2:
                return None
            pieces.append(('C', [(p.x, p.y) for p in pts]))
        loop = nm_tabs.chain(pieces, 1e-4)
        q = [p for _, ps in loop for p in ps[:-1]]
        area = abs(sum(q[i][0] * q[(i + 1) % len(q)][1] - q[(i + 1) % len(q)][0] * q[i][1] for i in range(len(q)))) / 2
        x0, y0, x1, y1 = nm_tabs.box_of(loop)
        return (x1 - x0) * (y1 - y0) - area > PLAIN_CM2
    except Exception:
        return None


def _short(names):
    """'offcut-13Dec-no1, no2, no5': a run of NM Sheet Stock names with the same start written once."""
    out, pre = [], None
    for n in names:
        mt = re.match(r'^(.*-no)(\d+)$', n)
        if mt and mt.group(1) == pre:
            out.append('no' + mt.group(2))
        else:
            out.append(n)
            pre = mt.group(1) if mt else None
    return ', '.join(out)


def arrange(flats, o, x0, y0, labels=None):
    """Nests the flat copies (moved in place) on sheets, per thickness. flats: [[board, its names...]] (the board's
    box counts); labels: the boards' names for the notes (the copies have none). Returns ([(name, sheet body)], notes).
    The packer works in each sheet's own frame: (along the length = the grain, across). A sheet lies as on the machine,
    length front to back (Y), width left to right (X): the packed sheet is turned a quarter about Z as a whole (a turn,
    never a mirror: face up stays up, names read right), so packer (u, v) -> X = W - v, Y = u from the sheet's
    front-left corner, the same as on your own start sheet lying that way. Sheets go on to +X, thicknesses to +Y.
    o['corner'] (CORNERS): where the filling starts. Front-right is the above; the others put each board's box at the
    mirror spot of the sheet (front <-> back, right <-> left) with the board itself turned the same way as there (its
    box moves, the board is never mirrored). On your own sheet the packer's frame is flipped before packing (its
    cut-away parts with it), so the start end and side are the chosen ones whichever way the sheet lies.
    A board with finger joints packs as its box + 2 dd both ways and lies dd in from where the packer put it,
    dd = finger gap - spacing (0 when the spacing is already that much): the finger gap (finger_gap(), from Lay Flat's
    bit) or more to every neighbour, a cut
    edge or the margin, while plain boards keep the spacing between them.
    Your pieces: o['stocks'] (sheet_shape each; o['stock'] = the one start sheet of flats made before 13 Dec 2026)
    are filled first, each with the boards within STOCK_TOL of its thickness, o['pmargin'] (None: the sheet margin)
    from their edges. o['only']: no new sheets, boards that fit nowhere are named in a 'Not placed' note.
    o['named']: your pieces have names of their own (NM Sheet Setup labels them so), the new sheets count from 1."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    Z = adsk.core.Vector3D.create(0, 0, 1)
    quarter = adsk.core.Matrix3D.create()
    quarter.setToRotation(math.pi / 2, Z, adsk.core.Point3D.create(0, 0, 0))
    gap, m, SL, SW = o['gap'], o['margin'], o['sl'], o['sw']
    corner = o.get('corner') or 0
    back, left_ = corner in (2, 3), corner in (1, 3)    # start at the back (high Y) / on the left (low X)
    sts = [s for s in (o.get('stocks') or [o.get('stock')]) if s]      # your pieces, in their order
    one = len(sts) == 1                     # one start sheet: worded and numbered as before
    pm = m if o.get('pmargin') is None else o['pmargin']      # edge margin on your pieces
    only = bool(o.get('only'))
    named = bool(o.get('named')) and not (one and sts[0]['name'].startswith(STOCK_COMP))
    groups = {}
    for i, grp in enumerate(flats):
        bb = grp[0].boundingBox
        t = bb.maxPoint.z - bb.minPoint.z
        groups.setdefault(round(t * 10, 1), []).append((i, bb.maxPoint.x - bb.minPoint.x, bb.maxPoint.y - bb.minPoint.y))
    pool = [[L, W, T, False] for L, W, T in o['offcuts']]
    usable = lambda L, W: (L - 2 * m + gap, W - 2 * m + gap)
    bw, bh, bx, by, bt = (o.get(k) or 0.0 for k in BLOCK_KEYS)
    blk = (bx, by, bw, bh) if bw > EPS and bh > EPS else None     # cm, from the sheet's lower left corner
    sheet = usable(SL, SW) if SL > 2 * m and SW > 2 * m and not only else None
    sheets, notes, y = [], [], y0
    bud = _Budget(FIT_LIVE if o.get('fit') == 'live' else FIT_STEPS)     # the harder search's work for this run
    live = o['_live'] = []                  # per thickness, for the dialog's "With these settings" line
    dd = {}                                 # board index -> extra room on each side (cm), finger boards only
    nm_ = lambda i: (labels[i] if labels and i < len(labels) and labels[i] else 'board %d' % (i + 1))
    fgap = finger_gap(bit_of(o))            # cm round a finger board (20 mm with a 1/4" bit)
    if gap < fgap - EPS:
        fg = [has_fingers(grp[0]) for grp in flats]
        dd = {i: fgap - gap for i, f in enumerate(fg) if f}
        unread = [i for i, f in enumerate(fg) if f is None]
        if unread:
            notes.append('Could not read the outline of %s: %s the normal spacing; if %s finger joints, give %s %s mm '
                         'round by hand (or raise the spacing)' % (
                             ', '.join(nm_(i) for i in unread), 'it keeps' if len(unread) == 1 else 'they keep',
                             'it has' if len(unread) == 1 else 'they have', 'it' if len(unread) == 1 else 'them',
                             _mm(fgap)))
    order = sorted(groups, reverse=True)
    blk_t = (order[0] if bt <= EPS else min(order, key=lambda g: abs(g / 10 - bt))) if blk and order else None
    if blk_t is not None and bt > EPS and abs(blk_t / 10 - bt) > 0.03:
        notes.append('Blocked area: no boards %s mm thick, so it is not used.' % _mm(bt))
        blk_t = None
    st_of = {}                              # thickness group -> your pieces for it
    if sts and order:
        unused = []
        for st in sts:
            near = [g for g in order if abs(g / 10 - st['t']) <= STOCK_TOL + EPS]
            if near:
                st_of.setdefault(min(near, key=lambda g: abs(g / 10 - st['t'])), []).append(st)
                if st['box'][2] > x0 - EPS and st['box'][3] > y0 - EPS:
                    x0 = max(x0, st['box'][2] + SHEET_GAP)     # the other sheets after it, not over it
            else:
                unused.append(st)
        ts = ', '.join(_mm(g / 10) for g in order)
        if unused and one:
            notes.append('Your sheet "%s" is %s mm thick and no board is (%s mm): it is not used.' % (
                sts[0]['name'], _mm(sts[0]['t']), ts))
        elif unused:
            notes.append('Your pieces %s: no board is that thick (the boards are %s mm), not used.' % (
                ', '.join('%s (%s mm)' % (s['name'], _mm(s['t'])) for s in unused), ts))
    for tmm in order:
        t = tmm / 10
        parts = [(i, w + gap + 2 * dd[i], h + gap + 2 * dd[i]) if i in dd else (i, w + gap, h + gap)
                 for i, w, h in groups[tmm]]
        # finger room only between boards (13 Dec 2026): against an edge the margin keeps the notch waste joined.
        # Every bin is D wider on each side and its frame starts D before the margin; a finger board's room may
        # reach into that band, a plain board keeps D from the bin's edges (inset): both keep the margin to the edge
        D = fgap - gap if any(i in dd for i, _, _ in groups[tmm]) else 0.0
        wide = lambda u: (u[0] + 2 * D, u[1] + 2 * D)
        ins = {i: D for i, _, _ in groups[tmm] if i not in dd} if D else None
        offs = [(k,) + wide(usable(c[0], c[1])) for k, c in enumerate(pool)
                if not c[3] and (c[2] is None or abs(c[2] - t) < 0.03) and c[0] > 2 * m and c[1] > 2 * m]
        sheet_t = wide(sheet) if sheet else None
        firsts, small = [], []              # your pieces of this thickness, each its own first bin
        pcs = []                            # all of them with their frame flips (the tip may use a small one)
        for st in st_of.get(tmm, []):
            # your sheet's frame (its length along u) flipped so it starts at the chosen corner: u / v pointing away
            # from that corner, into the sheet (ix: +1 = from the left, iy: +1 = from the front)
            ix, iy = (1 if left_ else -1), (-1 if back else 1)
            cu, su = math.cos(st['ang']), math.sin(st['ang'])
            fu, fv = cu * ix + su * iy < 0, -su * ix + cu * iy < 0
            pcs.append((st, fu, fv))
            if st['L'] <= 2 * pm or st['W'] <= 2 * pm:
                small.append(st['name'])
                continue
            firsts.append(piece_bin(st, fu, fv, pm, gap, D))
        if small:
            notes.append('%s: smaller than %s mm edge margins, not used.' % (
                ('Your sheet "%s"' if one else 'Your pieces %s') % _short(small), _mm(pm)))
        caps = [sheet_t] if sheet else [(f.L, f.W) for f in firsts] + [c[1:] for c in offs]
        if caps and dd:                     # never too big for a sheet only because of the extra room: plain spacing
            fits = lambda pw, ph: any((pw <= L_ + EPS and ph <= W_ + EPS) or (
                o['rotate'] and ph <= L_ + EPS and pw <= W_ + EPS) for L_, W_ in caps)
            big = 0
            for k, (i, w, h) in enumerate(groups[tmm]):
                if i in dd and not fits(parts[k][1], parts[k][2]) and fits(w + gap, h + gap):
                    parts[k] = (i, w + gap, h + gap)
                    del dd[i]
                    big += 1
            if big:
                notes.append('%s mm: %d board%s with finger joints too big for %s mm round %s on the sheet: the normal '
                             'spacing' % (_mm(t), big, '' if big == 1 else 's', _mm(fgap), 'it' if big == 1 else 'them'))
        # in packing terms a board at p lies at margin + p and needs the spacing after it: the used area
        # starts one margin earlier and reaches one spacing further
        pb = (blk[0] - m + D, blk[1] - m + D, blk[2] + gap, blk[3] + gap) if tmm == blk_t and sheet else None
        bins, left = pack(parts, offs, sheet_t, o['rotate'], pb, firsts or None, ins)
        sizes = {i: (w, h) for i, w, h in groups[tmm]}
        if firsts and (left or any(b.key != 'mine' for b in bins)):     # try harder on your pieces
            pp = {p[0]: p for p in parts}
            rp = lambda ids: pack([pp[i] for i in ids], offs, sheet_t, o['rotate'], pb, None, ins)
            sub = _Budget(int(bud.left * 0.6), end=bud.end) if only else _Budget(bud.left, end=bud.end)   # the rest: tip
            n0 = sub.left
            bins, left, better = harder(firsts, bins, left, sizes, dd, D, gap, o['rotate'], sub, only, rp)
            bud.left -= n0 - max(sub.left, 0)
            bud.cut = bud.cut or sub.cut
            if better and nm and o.get('fit') != 'live':
                nm.log('lay flat: tried harder on your pieces, %s mm: %d left over now' % (_mm(t), len(left)))
        tip = ''
        if only and left and firsts:            # what would make them all fit
            tip = fit_tip(pcs, bins, left, sizes, flats, dd, gap, pm, o, bud)
        me, mp = m - D, pm - D                  # where the packer's frame starts on a sheet / on your piece
        x, rowh, n_off, used, total = x0, 0.0, 0, 0.0, 0.0
        mine = [b for b in bins if b.key == 'mine']
        n_full = 1 if mine and not named else 0     # one start sheet of old is sheet 1, the new ones go on from 2
        for b in bins:
            if b.key == 'mine':
                st, fu, fv = b.meta
                for pid, px, py, r in b.placed:     # laid out in your sheet's frame, then put on it
                    tb = flats[pid]
                    if pid in dd:                   # a finger board: in the middle of its bigger room
                        px, py = px + dd[pid], py + dd[pid]
                    if r:
                        rot = adsk.core.Matrix3D.create()
                        rot.setToRotation(math.pi / 2, Z, adsk.core.Point3D.create(0, 0, 0))
                        _turn(tb, rot)
                    bb = tb[0].boundingBox
                    du, dv = bb.maxPoint.x - bb.minPoint.x, bb.maxPoint.y - bb.minPoint.y
                    used += du * dv
                    pu = st['L'] - mp - px - du if fu else mp + px     # flipped frame back to the sheet's own
                    pv = st['W'] - mp - py - dv if fv else mp + py
                    _move(tb, pu - bb.minPoint.x, pv - bb.minPoint.y, st['z0'] - bb.minPoint.z)
                    if st['ang']:
                        rot = adsk.core.Matrix3D.create()
                        rot.setToRotation(st['ang'], Z, adsk.core.Point3D.create(0, 0, 0))
                        _turn(tb, rot)
                    _move(tb, st['ox'], st['oy'], 0.0)
                total += st['free']
                continue
            if b.key == 'sheet':
                L, W = SL, SW
                n_full += 1
                name = 'Sheet %d - %s mm' % (n_full, _mm(t))
            else:
                L, W = pool[b.key][0], pool[b.key][1]
                pool[b.key][3] = True
                n_off += 1
                name = 'Leftover %s x %s - %s mm' % (_mm(L), _mm(W), _mm(t))
            for pid, px, py, r in b.placed:
                tb = flats[pid]
                if pid in dd:                       # a finger board: in the middle of its bigger room
                    px, py = px + dd[pid], py + dd[pid]
                if r:
                    rot = adsk.core.Matrix3D.create()
                    rot.setToRotation(math.pi / 2, Z, adsk.core.Point3D.create(0, 0, 0))
                    _turn(tb, rot)
                _turn(tb, quarter)              # its length (or, turned, its width) now along Y
                bb = tb[0].boundingBox
                dx, dy = bb.maxPoint.x - bb.minPoint.x, bb.maxPoint.y - bb.minPoint.y
                used += dx * dy
                bx_ = x + me + py if left_ else x + W - me - py - dx  # across: from the chosen side
                by_ = y + L - me - px - dy if back else y + me + px   # along: from the chosen end
                _move(tb, bx_ - bb.minPoint.x, by_ - bb.minPoint.y, -bb.minPoint.z)
            box = adsk.core.OrientedBoundingBox3D.create(adsk.core.Point3D.create(x + W / 2, y + L / 2, t / 2),
                                                         adsk.core.Vector3D.create(1, 0, 0),
                                                         adsk.core.Vector3D.create(0, 1, 0), W, L, t)
            body = tbm.createBox(box)
            if getattr(b, 'blocked', False):    # the used part comes off the sheet (the CAM stock)
                u0, v0, du, dv = blk            # along / across the sheet in the packer, turned like the boards
                bx0, by0, bw0, bh0 = (v0 if left_ else W - v0 - dv), (L - u0 - du if back else u0), dv, du
                cut = adsk.core.OrientedBoundingBox3D.create(
                    adsk.core.Point3D.create(x + bx0 + bw0 / 2, y + by0 + bh0 / 2, t / 2),
                    adsk.core.Vector3D.create(1, 0, 0), adsk.core.Vector3D.create(0, 1, 0), bw0, bh0, t + 0.2)
                tbm.booleanOperation(body, tbm.createBox(cut), adsk.fusion.BooleanTypes.DifferenceBooleanType)
                name += ' (used part cut away)'
            sheets.append((name, body))
            total += L * W
            x += W + SHEET_GAP
            rowh = max(rowh, L)
        for pid in left:                        # too big for any sheet: side by side after the sheets, long side along Y
            tb = flats[pid]
            _turn(tb, quarter)
            bb = tb[0].boundingBox
            _move(tb, x - bb.minPoint.x, y - bb.minPoint.y, -bb.minPoint.z)
            x += bb.maxPoint.x - bb.minPoint.x + gap
            rowh = max(rowh, bb.maxPoint.y - bb.minPoint.y)
        n_new = sum(1 for b in bins if b.key == 'sheet')
        ix = {id(s): k for k, s in enumerate(sts)}
        ours = [b.meta[0]['name'] for b in sorted(mine, key=lambda b: ix.get(id(b.meta[0]), 0))]   # in your order
        if not mine:
            yours = ''
        elif one:
            yours = 'your sheet "%s"' % ours[0]
        elif len(ours) == 1:
            yours = 'your piece %s' % ours[0]
        else:
            yours = '%d of your pieces (%s)' % (len(ours), _short(ours))
        what = ', '.join(s for s in (yours,
                                      '%d %ssheet%s' % (n_new, 'new ' if mine else '', '' if n_new == 1 else 's')
                                      if n_new else '',
                                      '%d leftover%s' % (n_off, '' if n_off == 1 else 's') if n_off else '') if s)
        notes.append('%s mm: %s board%s on %s%s%s' % (
            _mm(t), '%d of %d' % (len(parts) - len(left), len(parts)) if only and left else len(parts),
            '' if len(parts) == 1 else 's', what or 'no sheet',
            ', %d %% used' % round(100 * used / total) if total else '',
            ('; %d not placed (next to it)' if only else '; %d too big for the sheet (next to it)') % len(left)
            if left else ''))
        if firsts and not mine:
            notes.append('Your sheet "%s": no board fits in what is left of it.' % sts[0]['name'] if one else
                         'Your pieces %s: no board fits in what is left of them.' % _short(
                             [f.meta[0]['name'] for f in firsts]))
        if only and left:                       # which boards, and why
            size = {i: (w, h) for i, w, h in groups[tmm]}
            room = {p[0]: p[1:] for p in parts}
            fresh = firsts + [_Bin(k, L_, W_) for k, L_, W_ in offs]
            why = {}                            # (size, reason) -> boards: the same size and reason said once
            for pid in left:
                w, h = size[pid]
                if not fresh:
                    r = 'none of your pieces is %s mm thick' % _mm(t)
                elif any(f.find(room[pid][0], room[pid][1], o['rotate'], 0, ins.get(pid, 0.0) if ins else 0.0)
                         for f in fresh):
                    r = 'no room left on your pieces'
                else:
                    r = 'too big for your %s mm pieces (%s mm edge margin, %s mm spacing)' % (_mm(t), _mm(pm), _mm(gap))
                why.setdefault(('%s x %s mm' % (_mm(max(w, h)), _mm(min(w, h))), r), []).append(nm_(pid))
            notes.append('Not placed (only your pieces), %s mm: %s%s' % (_mm(t), '; '.join(
                '%s (%s): %s' % (', '.join(ns), sz, r) for (sz, r), ns in why.items()), ('. ' + tip) if tip else ''))
        live.append({'t': t, 'n': len(parts) - len(left), 'of': len(parts), 'where': what or 'no sheet',
                     'pct': round(100 * used / total) if total else None, 'left': [nm_(i) for i in left],
                     'only': only, 'tip': tip})
        nf = sum(1 for i, _, _ in groups[tmm] if i in dd and i not in left)    # beside the sheets: plain spacing
        if nf:
            notes.append('%s mm: %d board%s with finger joints got at least %s mm round %s, so the notch waste stays '
                         'attached' % (_mm(t), nf, '' if nf == 1 else 's', _mm(fgap), 'it' if nf == 1 else 'them'))
        y += rowh + ROW_GAP
    o['_cut'] = bud.cut                     # the steps ran out: a longer search (OK) might do better
    return sheets, notes


# ------------------------------------------------------------------------------------------------ laying flat
def lay(bodies, gap, dx=0.0, nest=None):
    """Flat copies (TemporaryBRep bodies, world coordinates) of the bodies, in the same order, plus the sheets
    ([(name, body)]) and notes when nested. An engraved name (wire body) gets its board's turns and moves, and that
    board lies with the name's face up."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    names = pair_names(bodies)
    union, per = None, {}
    for b in bodies:
        k = b.assemblyContext.fullPathName if b.assemblyContext else ''
        for key in ('*', k):
            if key not in per:
                per[key] = [b.boundingBox.copy(), 0]
            else:
                per[key][0].combine(b.boundingBox)
            if b.isSolid:
                per[key][1] += 1
    union = per['*'][0]
    Z = adsk.core.Vector3D.create(0, 0, 1)
    X = adsk.core.Vector3D.create(1, 0, 0)
    origin = adsk.core.Point3D.create(0, 0, 0)
    x0, cursor = union.maxPoint.x + 10.0 + dx, union.minPoint.y      # dx: shift sideways (bank of drawers)
    out = [tbm.copy(b) for b in bodies]
    groups, labels = [], []
    for i, b in enumerate(bodies):
        if i in names:
            continue                                # goes with its board
        k = b.assemblyContext.fullPathName if b.assemblyContext else ''
        mine = [j for j, bi in sorted(names.items()) if bi == i]
        grp = [out[i]] + [out[j] for j in mine]
        face = _big_face(b) if b.isSolid else None
        if face is not None:
            n = face.geometry.normal.copy()
            n.normalize()
            # inside = toward the middle of its own component's boards (a drawer picked with its cabinet), or of
            # all boards when that middle lies in the board's own plane (two doors side by side)
            to = _vec(_centre(b.boundingBox), _centre(union)).dotProduct(n)
            if per[k][1] > 1:
                own = _vec(_centre(b.boundingBox), _centre(per[k][0])).dotProduct(n)
                if abs(own) > 0.05:
                    to = own
            side = _vec(_centre(b.boundingBox), _centre(bodies[mine[0]].boundingBox)).dotProduct(n) if mine else None
            if up_flip(to, _face_up(b), side):
                n.scaleBy(-1)                       # n now points at the face that goes up
            m = adsk.core.Matrix3D.create()
            if n.dotProduct(Z) < -0.999999:
                m.setToRotation(math.pi, X, origin)
            elif n.dotProduct(Z) < 0.999999:
                m.setToRotateTo(n, Z)
            _turn(grp, m)
            pts = []                                  # turn about Z: smallest outline, long side along X
            for v in b.vertices:
                q = v.geometry.copy()
                q.transformBy(m)
                pts.append((q.x, q.y))
            best = None
            for e in face.edges:
                if not isinstance(e.geometry, adsk.core.Line3D):
                    continue
                d = _vec(e.startVertex.geometry, e.endVertex.geometry)
                d.transformBy(m)
                ang = math.atan2(d.y, d.x)
                c, s_ = math.cos(-ang), math.sin(-ang)
                xs = [c * x - s_ * y for x, y in pts]
                ys = [s_ * x + c * y for x, y in pts]
                ex, ey = max(xs) - min(xs), max(ys) - min(ys)
                if ey > ex + 1e-6:
                    ang += math.pi / 2
                    ex, ey = ey, ex
                if best is None or ex * ey < best[0] - 1e-6:
                    best = (ex * ey, ang)
            if best:
                r = adsk.core.Matrix3D.create()
                r.setToRotation(-best[1], Z, origin)
                _turn(grp, r)
        bb = grp[0].boundingBox
        _move(grp, x0 - bb.minPoint.x, cursor - bb.minPoint.y, -bb.minPoint.z)
        cursor += bb.maxPoint.y - bb.minPoint.y + gap
        groups.append(grp)
        labels.append(b.name)
    labels = board_labels([b for i, b in enumerate(bodies) if i not in names], labels)
    if nest:
        sheets, notes = arrange(groups, nest, x0, union.minPoint.y, labels)
        return out, sheets, notes
    return out, [], []


def board_labels(bodies, labels):
    """Names for the notes: a name more boards have (linked copies: Left, Right ... in each box) gets its
    component's occurrence in front ("Little box:2 Left")."""
    seen = {}
    for n in labels:
        seen[n] = seen.get(n, 0) + 1
    out = []
    for b, n in zip(bodies, labels):
        ctx = None
        try:
            ctx = b.assemblyContext.name if b.assemblyContext else None
        except Exception:
            pass
        out.append('%s %s' % (ctx, n) if seen[n] > 1 and ctx else n)
    return out


def sources(cf):
    deps = sorted((d for d in cf.dependencies if d.id.startswith('b')), key=lambda d: int(d.id[1:]))
    return [d.entity for d in deps]


MAX_WATCH = 64
LAST_UNWATCHED = []                     # the parameters the last watch() could not watch (over MAX_WATCH)


def roots(des, names):
    """Parameters that are only expressions of other parameters (d12 = drawer_w - 2 * drawer_t) are replaced by the
    parameters they come from, down to the ones holding a value: far fewer to watch, and a change still reaches us."""
    allp = des.allParameters
    out, seen = [], set()

    def walk(p, depth):
        if p is None or p.name in seen:
            return
        seen.add(p.name)
        try:
            deps = list(p.dependencyParameters) if depth < 30 else []
        except Exception:
            deps = []
        if not deps:
            out.append((p.name, p.unit))
        for q in deps:
            walk(q, depth + 1)
    for n, u in names:
        p = allp.itemByName(n)
        if p is None:
            if n not in seen:
                seen.add(n)
                out.append((n, u))
        else:
            walk(p, 0)
    return out


def watch(cfi, bodies):
    """Fusion does not recompute us when a body we depend on changes, only for changed sketches and our own
    parameters. So: the boards' sketches become dependencies, and every parameter that shapes a board (the ones
    of the features that made it, and the NM Joint / NM Box settings that cut it) gets a hidden watch parameter."""
    des = nm.design()
    seen_sk, names, ns = set(), [], 0
    for bi, body in enumerate(bodies):
        ctx = body.assemblyContext
        try:
            sketches, params = nm.upstream(body)
        except Exception as e:
            nm.log('flat: upstream of %s failed: %s' % (body.name, e))
            sketches, params = [], []
        for sk in sketches:
            if sk.entityToken in seen_sk:
                continue
            seen_sk.add(sk.entityToken)
            try:
                if cfi.addDependency('sk%d' % ns, sk.createForAssemblyContext(ctx) if ctx and not sk.assemblyContext else sk):
                    ns += 1
            except Exception as e:
                nm.log('flat: sketch dependency %s skipped: %s' % (sk.name, e))
        names += [(p.name, p.unit) for p in params]
        native = body.nativeObject if ctx else body
        for cf in native.parentComponent.features.customFeatures:     # NM Joint / NM Box that cut this board
            try:
                if cf.definition.id != nm.FEAT_ID:
                    continue
                toks = json.loads(cf.customNamedValues.value('boards'))
                if native.entityToken not in toks and not any(nm.same_body(native, t) for t in toks):
                    continue
            except Exception:
                continue
            names += [(cf.parameters.item(i).name, cf.parameters.item(i).unit) for i in range(cf.parameters.count)]
    names = watch_order(des, roots(des, names))
    nw, done, dropped = 0, set(), []
    for n, u in names:
        if n in done or not n:
            continue
        done.add(n)
        if nw >= MAX_WATCH:
            dropped.append(n)               # 22 Dec 2026: every one named (was: the first, then a silent break)
            continue
        try:
            cfi.addCustomParameter('w%d' % nw, 'watch %s' % n, VI(n), u, False)
            nw += 1
        except Exception as e:
            nm.log('flat: watch %s skipped: %s' % (n, e))
    del LAST_UNWATCHED[:]
    LAST_UNWATCHED.extend(dropped)
    if dropped:
        nm.log('flat: more than %d parameters to watch, %d not watched (a change to them does not update the flat '
               'copies): %s' % (MAX_WATCH, len(dropped), ', '.join(dropped)))
    return nw


def watch_order(des, names):
    """The watch candidates with your user parameters first (22 Dec 2026), the rest in their own order: when there are
    more than MAX_WATCH, the ones dropped are model / joint parameters, not the sizes you type in Change Parameters
    (drawer_w, nmj_gap ...), which drive every board. Same set, same limit: only which ones fall off changes."""
    try:
        up = des.userParameters
        mine = []
        for n, u in names:
            try:
                mine.append(up.itemByName(n) is not None)
            except Exception:
                mine.append(False)
    except Exception:
        return list(names)
    return [nu for nu, m in zip(names, mine) if m] + [nu for nu, m in zip(names, mine) if not m]


def store_unwatched(cf, dropped):
    """Writes how many (and which) parameters the flat feature could not watch onto it (attributes 'unwatched' and
    'unwatched_names', group ATTR), so NM Sheet Setup's pre-flight check can refuse to post from a flat that may
    not follow its boards. Never stops Lay Flat."""
    try:
        for k, v in (('unwatched', str(len(dropped))), ('unwatched_names', json.dumps(list(dropped)))):
            a = cf.attributes.itemByName(ATTR, k)
            if a:
                a.value = v
            else:
                cf.attributes.add(ATTR, k, v)
    except Exception:
        nm.log('flat: unwatched count not stored on %s:\n%s' % (cf.name, traceback.format_exc()))


def unwatched(cf):
    """The number of parameters the flat feature does not watch (store_unwatched); None for a flat made before
    22 Dec 2026 (not recorded)."""
    try:
        a = cf.attributes.itemByName(ATTR, 'unwatched')
        return int(a.value) if a else None
    except Exception:
        return None


def nest_options(cf):
    """The nesting settings of a flat feature, None = in a row (also every flat made before 0.8.0)."""
    try:
        o = json.loads(cf.customNamedValues.value('nest'))
    except Exception:
        return None
    if not o.get('layout'):
        return None
    P = lambda k: nm.fparam(cf, k)
    out = {'gap': P('gap').value, 'margin': P('margin').value, 'sl': P('sl').value, 'sw': P('sw').value,
           'rotate': bool(o.get('rotate')), 'offcuts': parse_offcuts(o.get('offcuts', '')),
           'corner': coerce({'corner': o.get('corner', 0)})['corner'],
           'only': bool(o.get('only')), 'named': 'stock_names' in o, 'pmargin': None,
           'bit': coerce({'bit': o.get('bit', DEFAULTS['bit'])})['bit']}
    if o.get('pmargin'):                        # flats made before 13 Dec 2026: the sheet margin on your sheet too
        try:
            out['pmargin'] = nm.design().unitsManager.evaluateExpression(str(o['pmargin']), 'mm')
        except Exception:
            nm.log('flat %s: edge margin on your pieces "%s" not read, the sheet margin used' % (cf.name, o['pmargin']))
    for k in BLOCK_KEYS:                        # "Sheet 1 used" parameters: only on flats made with 0.10 / 0.11
        p = P(k)
        out[k] = p.value if p is not None else 0.0
    return out


def stock_id(k):
    """Dependency id of your k-th piece (0 = 'stock', as flats with one start sheet have it; then 'stock2' ...)."""
    return 'stock' if k == 0 else 'stock%d' % (k + 1)


def stock_bodies(cf):
    """The flat's pieces in order ([] for none): their dependencies 'stock', 'stock2', ...; a lost one is None."""
    deps = {}
    for d in cf.dependencies:
        try:
            if d.id == 'stock' or re.match(r'^stock\d+$', d.id):
                deps[d.id] = d.entity
        except Exception:
            continue
    out, k = [], 0
    while stock_id(k) in deps:
        out.append(deps[stock_id(k)])
        k += 1
    return out


def stock_body(cf):
    """The flat's (first) start sheet, or None."""
    bs = stock_bodies(cf)
    return bs[0] if bs else None


def stocks_of(cf):
    """(the flat's pieces as sheet_shape, in order, [] when none; warnings)."""
    try:
        o = json.loads(cf.customNamedValues.value('nest'))
        if not o.get('stock'):
            return [], []
    except Exception:
        return [], []
    names = o.get('stock_names') or [o.get('stock_name') or 'start sheet']
    bodies = stock_bodies(cf)
    out, warn = [], []
    for k in range(max(len(bodies), 1)):
        body = bodies[k] if k < len(bodies) else None
        nm_ = names[k] if k < len(names) else 'piece %d' % (k + 1)
        if body is None:
            warn.append('The start sheet is gone: the boards are nested on new sheets.' if len(names) <= 1 else
                        'Your piece "%s" is gone: the boards go on your other pieces.' % nm_)
            continue
        try:
            out.append(sheet_shape(body))
        except ValueError as e:
            warn.append('%s %s' % (e, 'The boards are nested on new sheets.' if len(names) <= 1 else
                                   'It is left out.'))
    return out, warn


def stock_of(cf):
    """(the flat's first start sheet as sheet_shape, or None; a warning, or None): as before 13 Dec 2026."""
    out, warn = stocks_of(cf)
    return (out[0] if out else None), (warn[0] if warn else None)


GLASS = 'NM Sheet glass (blue)'         # the sheets' look: Fusion's clear glass with a touch of blue, kept in the document
GLASS_TINT = (196, 222, 240)             # pale blue, like the edge of real window glass
GLASS_OPACITY, PLAIN_OPACITY = 0.45, 0.12  # glass is see-through by itself; without it only the opacity does it


def _glass():
    """The document's 'NM Sheet glass' appearance, copied once from Fusion's appearance library (a clear glass).
    None when no library glass is found (then the sheets just get a low opacity)."""
    des = nm.design()
    try:
        a = des.appearances.itemByName(GLASS)
        if a:
            return a
        best = None
        for lib in nm.app.materialLibraries:
            if 'appearance' not in (lib.name or '').lower():
                continue
            aps = lib.appearances
            for i in range(aps.count):
                n = (aps.item(i).name or '').lower()
                if 'glass' in n and ('clear' in n or best is None):
                    best = aps.item(i)
                    if 'clear' in n:
                        break
            if best:
                break
        if not best:
            return None
        a = des.appearances.addByCopy(best, GLASS)
        _tint(a)
        return a
    except Exception as e:
        nm.log('flat: glass appearance skipped: %s' % e)
        return None


def _tint(a):
    """Gives the glass copy its blue: every colour property of the appearance (logged, to see what Fusion has)."""
    props = a.appearanceProperties
    for i in range(props.count):
        p = props.item(i)
        try:
            if p.objectType == adsk.core.ColorProperty.classType() and not getattr(p, 'isReadOnly', False):
                p.value = adsk.core.Color.create(GLASS_TINT[0], GLASS_TINT[1], GLASS_TINT[2], 0)
                nm.log('flat: glass tint set on %s (%s)' % (p.id, p.name))
        except Exception as e:
            nm.log('flat: glass tint %s skipped: %s' % (getattr(p, 'id', '?'), e))


def _style_sheets(bodies, show=None):
    """The sheet bodies look like glass, so the boards on them and their names show through (CAM stock as before).
    show: True / False turns their light bulb on / off (untick to hide: a sheet and the boards in the same space
    flicker in camo stripes in Fusion), None leaves it as it is."""
    g = _glass() if bodies else None
    for b in bodies:
        try:
            if g and b.appearance != g:
                b.appearance = g
            b.opacity = GLASS_OPACITY if g else PLAIN_OPACITY
        except Exception:
            pass
        _bulb(b, show)


def _bulb(b, show):
    """Light bulb of a sheet body (also your own start sheet); None = leave it."""
    if b is None or show is None:
        return
    try:
        if b.isValid and b.isLightBulbOn != bool(show):
            b.isLightBulbOn = bool(show)
    except Exception as e:
        nm.log('flat: sheet light bulb skipped: %s' % e)


def _shows(cf):
    """Whether this flat's sheets are shown: the dialog's "Show sheets" (flats made before it: shown, as they were)."""
    try:
        return bool(json.loads(cf.customNamedValues.value('nest')).get('showsheets', True))
    except Exception:
        return True


def _store_notes(cf, notes):
    cf.customNamedValues.addOrSetValue('notes', json.dumps(notes))
    for n in notes:
        nm.log('  ' + n)


def name_copies(copies, bodies, wires_only=False):
    """Names the flat copies after the bodies they copy. Fusion numbers a name that is already in the component
    ("Left (1)" for the second drawer's Left), so each name / tick / slide line wire is named from the name its
    board's copy really got ("Left (1) name", "Left (1) tick 1", "Left (1) slide line"), paired as lay() pairs them.
    Named one by one, a drawer without a name (no room, engraving off) put the next drawer's name on this board.
    wires_only: the boards keep their names (a recompute)."""
    import nm_engrave as ne
    pairs = pair_names(bodies)
    if not wires_only:
        try:                                    # 21 Dec 2026: "Front [middle]" instead of Fusion's "Front (1)"
            import nm_names
            labels = nm_names.copy_names(bodies, pairs)
        except Exception:
            labels = {}
        for i, (c, b) in enumerate(zip(copies, bodies)):
            if i not in pairs:
                try:
                    c.name = labels.get(i, b.name)   # the boards first: their numbers are known before the wires
                except Exception:
                    c.name = b.name
    for i, j in sorted(pairs.items()):
        sfx = ne.wire_suffix(bodies[i].name)
        want = copies[j].name + sfx if sfx else bodies[i].name
        if copies[i].name != want:
            copies[i].name = want


LAST_NOTES = []                         # the notes of the last make_flat (MakeExecute shows boards not placed)


def make_flat(bodies, name, gap='20 mm', dx=None, o=None, stock=None):
    """bodies: BRepBodies (proxies in the root context when they live in a component). o: the dialog settings
    (layout, sheet, ...); None = in a row with this gap. stock: your own pieces to fill first when nested: a body or
    a list of bodies (dependencies 'stock', 'stock2', ...)."""
    global LAST_NOTES
    o = dict(DEFAULTS, **(o or {'gap': gap}))
    des = nm.design()
    um = des.unitsManager
    root = des.rootComponent
    occ = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    comp = occ.component
    comp.name = 'Flat ' + name
    feats = comp.features
    cfi = feats.customFeatures.createInput(definition)
    cfi.addCustomParameter('gap', 'Spacing', VI(o['gap']), 'mm', True)
    if dx:
        cfi.addCustomParameter('dx', 'Shift sideways', VI(dx), 'mm', True)
    cfi.addCustomParameter('margin', 'Sheet edge margin', VI(o['margin']), 'mm', True)
    cfi.addCustomParameter('sl', 'Sheet length (front to back, Y)', VI(o['sl']), 'mm', True)
    cfi.addCustomParameter('sw', 'Sheet width (left to right, X)', VI(o['sw']), 'mm', True)
    cfi.addCustomParameter('rev', 'settings changed', VI('0'), '', False)   # bumped by the edit: recompute
    for i, b in enumerate(bodies):
        if not cfi.addDependency('b%d' % i, b):
            raise RuntimeError('could not follow body %s' % b.name)
    stocks = [] if not (stock and o['layout']) else list(stock) if isinstance(stock, (list, tuple)) else [stock]
    for k, s in enumerate(stocks):
        if not cfi.addDependency(stock_id(k), s):
            raise RuntimeError('could not follow your piece %s' % s.name)
    nw = watch(cfi, bodies + stocks)     # cutting more off a piece re-nests too
    ev = lambda e: um.evaluateExpression(e, 'mm')
    nest = None
    if o['layout']:
        nest = {'gap': ev(o['gap']), 'margin': ev(o['margin']), 'sl': ev(o['sl']), 'sw': ev(o['sw']),
                'rotate': bool(o['rotate']), 'offcuts': parse_offcuts(o['offcuts']), 'corner': int(o['corner']),
                'only': bool(o['only']), 'named': True, 'pmargin': ev(o['pmargin']) if stocks else None,
                'stocks': [sheet_shape(s) for s in stocks], 'bit': int(o.get('bit', DEFAULTS['bit']))}
    flats, sheets, notes = lay(bodies, ev(o['gap']), ev(dx) if dx else 0.0, nest)
    bf = feats.baseFeatures.add()
    bf.startEdit()
    for tb in flats:
        comp.bRepBodies.add(tb, bf)
    for _, tb in sheets:
        comp.bRepBodies.add(tb, bf)
    bf.finishEdit()
    bf.name = 'Flat boards'
    name_copies([bf.bodies.item(i) for i in range(len(bodies))], bodies)
    for j, (sn, _) in enumerate(sheets):
        bf.bodies.item(len(bodies) + j).name = sn
    show = bool(o.get('showsheets'))
    _style_sheets([bf.bodies.item(len(bodies) + j) for j in range(len(sheets))], show)
    for s in stocks:
        _bulb(s, show)
    cfi.setStartAndEndFeatures(bf, bf)
    cf = feats.customFeatures.add(cfi)
    cf.name = 'NM Flat ' + name
    cv = cf.customNamedValues
    cv.addOrSetValue('names', json.dumps([b.name for b in bodies]))
    cv.addOrSetValue('nest', json.dumps(dict({k: o[k] for k in NEST_KEYS}, stock=bool(stocks),
                                             stock_name=stocks[0].name if stocks else '',
                                             stock_names=[s.name for s in stocks])))
    cv.addOrSetValue('vis', str(show))
    store_unwatched(cf, list(LAST_UNWATCHED))
    nm.log('flat %s: %d boards, %d watched parameters%s%s' % (name, len(bodies), nw, ', nested' if nest else '',
                                                             ', starts on %s' % ', '.join(s.name for s in stocks)
                                                             if stocks else ''))
    _store_notes(cf, notes)
    LAST_NOTES = notes
    return occ


class Compute(adsk.fusion.CustomFeatureEventHandler):
    def notify(self, args):
        try:
            args = adsk.fusion.CustomFeatureEventArgs.cast(args)
            cf = args.customFeature
            st = args.computeStatus.statusMessages
            bodies = sources(cf)
            if any(b is None for b in bodies):
                nm.log('%s: a board this flat copy follows is gone; its copy is kept as it was' % cf.name)
                st.addWarning('FEATURE_REFERENCE_LOST', '')      # Fusion shows only its own IDs: 'Reference is lost'
                return
            if nm.fparam(cf, 'rev') is not None:
                try:
                    stored = cf.customNamedValues.value('nest')
                except Exception:
                    stored = ''
                if not stored:
                    return                          # being added: its settings are stored right after
            bf = next(adsk.fusion.BaseFeature.cast(f) for f in cf.features if adsk.fusion.BaseFeature.cast(f))
            sh = nm.fparam(cf, 'dx')        # only on bank flats (itemById raises when missing)
            nest = nest_options(cf)
            if nest:
                nest['stocks'], warns = stocks_of(cf)
                stock_warn = list(warns)
            flats, sheets, notes = lay(bodies, cf.parameters.itemById('gap').value, sh.value if sh else 0.0, nest)
            stock_warn = (stock_warn if nest else []) + [n_ for n_ in notes
                                                         if n_.startswith(('Your sheet', 'Your piece', 'Not placed'))]
            unw = unwatched(cf) or 0                # 22 Dec 2026: parameters over the watch limit -> warning too
            if unw:
                nm.log('%s: %d parameters not watched (over %d): a change to them does not update these copies; '
                       're-run Lay Flat or split it' % (cf.name, unw, MAX_WATCH))
            if stock_warn or unw:                   # one predefined warning; the text in the log and the dialog notes
                for w in stock_warn:
                    nm.log('%s: %s' % (cf.name, w))
                st.addWarning('API_COMPUTE_WARNING', '')
            n = len(flats)
            bf.startEdit()
            try:
                olds = [bf.bodies.item(i) for i in range(bf.bodies.count)]
                if len(olds) < n:
                    nm.log('flat compute %s: %d copies for %d boards, skipped' % (cf.name, len(olds), n))
                    return                           # first compute while the feature is being added
                for old, tb in zip(olds, flats):
                    bf.updateBody(old, tb)
                copies = olds[:n]
                olds = olds[n:]                      # the sheets: as many as the nesting needs now
                new, added = [], []
                for j, (sn, tb) in enumerate(sheets):
                    if j < len(olds):
                        bf.updateBody(olds[j], tb)
                        new.append(olds[j])
                    else:
                        new.append(cf.parentComponent.bRepBodies.add(tb, bf))
                        added.append(new[-1])
                for old in olds[len(sheets):]:
                    old.deleteMe()
            finally:
                bf.finishEdit()
            for b, (sn, _) in zip(new, sheets):
                try:
                    if b and b.isValid and b.name != sn:
                        b.name = sn
                except Exception:
                    pass
            try:                                # older flats: wire names put back in step with their board copies
                if all(c and c.isValid for c in copies):
                    name_copies(copies, bodies, wires_only=True)
            except Exception:
                nm.log('flat compute %s: wire names not checked:\n%s' % (cf.name, traceback.format_exc()))
            show = _shows(cf)
            try:
                changed = cf.customNamedValues.value('vis') != str(show)
            except Exception:
                changed = True
            if changed:                         # "Show sheets" changed in the dialog: all sheets (+ yours) follow
                _style_sheets([b for b in new if b], show)
                for b in stock_bodies(cf):
                    _bulb(b, show)
                cf.customNamedValues.addOrSetValue('vis', str(show))
            else:                               # your own light bulb clicks stay; only new sheets get the setting
                _style_sheets([b for b in new if b])
                for b in added:
                    _bulb(b, show)
            try:
                had = json.loads(cf.customNamedValues.value('notes') or '[]')
            except Exception:
                had = None
            if notes != had:                    # also clears the sheet notes after a switch back to "In a row"
                _store_notes(cf, notes)
            nm.log('compute %s: %d boards%s' % (cf.name, n, ', %d sheets' % len(sheets) if sheets else ''))
        except Exception:
            nm.log('flat compute failed:\n' + traceback.format_exc())
            try:
                args.computeStatus.statusMessages.addError('Feature_Compute_Error', '')   # 'Compute Failed'; text in the log
            except Exception:
                pass


# ----------------------------------------------------------------------------------------------- dialog
_RANGE = {'layout': len(LAYOUTS), 'sheet': len(SHEETS), 'bit': len(BITS), 'corner': len(CORNERS)}     # list indexes and their sizes


def coerce(o):
    """DEFAULTS filled in with o, each value turned into the type DEFAULTS has (a hand-edited or old settings file
    with a number where an expression is expected made the dialog fail on every open). Unusable -> the default."""
    out = dict(DEFAULTS)
    for k, v in (o or {}).items():
        d = DEFAULTS.get(k)
        if d is None:
            out[k] = v
        elif isinstance(d, bool):
            if isinstance(v, (bool, int, float)) and not (isinstance(v, float) and v != v):
                out[k] = bool(v)
        elif isinstance(d, int):
            try:
                i = int(v) if not isinstance(v, bool) else None
            except Exception:
                i = None
            if i is not None and 0 <= i < _RANGE.get(k, i + 1):
                out[k] = i
        elif isinstance(d, str):
            if isinstance(v, str) and (v.strip() or k == 'offcuts'):
                out[k] = v
    return out


def load_last():
    try:
        with open(LAST_FILE) as f:
            o = json.load(f)
        return coerce(o if isinstance(o, dict) else {})
    except Exception:
        return dict(DEFAULTS)


def save_last(o):
    try:
        with open(LAST_FILE, 'w') as f:
            json.dump(o, f)
    except Exception:
        pass


TIPS = {
    'showsheets': ('Show the sheet bodies (and your start sheet). A sheet and the boards fill the same space, which '
                   'Fusion shows as camo stripes; untick to hide them. Hidden sheets are still the CAM stock in NM Sheet Setup. '
                   'Or click the light bulb of a sheet in the browser.'),
    'layout': 'In a row: the boards one after the other, next to the model.\n'
              'Nested on sheets: packed on sheets per thickness (your start sheet first, then leftovers, then new '
              'sheets), each new sheet a see-through body you can use as CAM stock (Setup > Stock > From solid). '
              'The sheets lie as on the machine: width left to right (X), length front to back (Y), next to the '
              'model.',
    'gap': 'Space between the boards. Nested: set by the bit (its diameter + %g mm); type a value for your own '
           'minimum distance. Boards with finger joints get at least %g mm around them (2 x the bit + %g mm with a '
           'bigger bit) so the notch waste stays attached.' % (BIT_EXTRA, FINGER_GAP * 10, FINGER_WEB * 10),
    'bit': 'The bit that cuts the boards out: the spacing becomes its diameter + %g mm, so it fits between '
           'neighbours. Minimum distance: type the spacing yourself.' % BIT_EXTRA,
    'stock': 'Optional: your own pieces to fill first (make them with NM Sheet Stock, or pick any flat solids '
             'lying big face up). Pick the pieces one by one, or their component ("Sheet stock ...") for all of '
             'them. Draw what is already used on a piece yourself, e.g. sketch a rectangle on it and Extrude > Cut '
             'it away; corners, notches and holes all count. Each piece takes the boards of its thickness, in what '
             'is left, the edge margin on your pieces away from every edge (also the cut-away ones), and they land '
             'on your pieces in the model; the fewest pieces are used, the rest stay whole. Cut more off a piece '
             'later and the boards move. More boards than fit: new sheets as usual (or tick Only my pieces).',
    'usestock': 'Fill your own pieces first (the ones picked when this Lay Flat was made). Off: new sheets only. '
                'To start on other pieces, make a new Lay Flat.',
    'only': 'No new sheets: the boards go on your own pieces (and the leftovers listed below) only. When boards are '
            'left over, Lay Flat searches harder (every order and turn). Boards that still do not fit are put beside '
            'them and named in the note, with the reason (too big, or no room left) and the smallest single change '
            'that fits them all (edge margin, spacing or turning).',
    'pmargin': 'Kept free between the edges of your own pieces and the boards (and round what you cut away from '
               'them). Smaller than the sheet edge margin, so narrow pieces (a 4 in strip) still take boards; hold '
               'them with tape or brads. The bit cuts outside the boards: the strip left is this minus the bit '
               'diameter.',
    'sheet': 'Size of the new sheets. Length runs front to back (Y), width left to right (X), as on the machine '
             '(XY0 = the sheet\'s front-left corner); the boards keep their long side (the grain) along the length.',
    'sl': 'Sheet length: front to back, along Y (the grain).', 'sw': 'Sheet width: left to right, along X.',
    'margin': 'Kept free between the sheet edge and the boards (rough edges, clamps, screws). The bit cuts outside '
              'the boards, so the strip left to clamp is this minus the bit diameter (20 mm - 1/4" = about 13.6 mm). '
              'On your own start sheet the edges of what you cut away get it too.',
    'corner': ('Where the boards start on every sheet. They go in rows across the whole width, starting at the '
               'front (or the back), each row from the right (or the left) side, so what is left over is one clean '
               'strip across the far end. Front = low Y = the ViewCube FRONT = the edge nearest you at the machine. '
               'Parts cut away from your start sheet are kept free; the rows go round them.'),
    'rotate': 'Allow turning boards 90 degrees on the sheet. Fits more, but the grain then runs across those boards.',
    'names': ('Every board without an engraved name gets one (its name, or "<component> <board>" when two components '
              'have a board of that name), on the face that goes up, at least 3 mm from every edge and cut-out, like NM '
              'Drawer\'s names. Boards with no room are named in a message. The names are added to the boards\' '
              'components (a "Part names (Lay Flat)" item each), so they move with their board.'),
    'nameh': 'Height of the engraved letters (NM Drawer uses 6.35 mm = 1/4 in).',
    'offcuts': 'Leftover pieces you have, used before new sheets: length x width, or length x width x thickness '
               '(length front to back, along the grain), '
               'separated by ; (e.g. 600 x 900; 450 x 1200 x 18). Plain numbers are mm; 24 in x 30 in works too. '
               'Without a thickness a piece can take boards of any thickness (once).',
}


def add_inputs(inputs, o, pick=True, stock_name=None, n_stock=1):
    if pick:
        s = inputs.addSelectionInput('bodies', 'Bodies / components / boards',
                                  'Pick bodies, boards or whole components to lay flat')
        s.addSelectionFilter('Bodies')
        s.addSelectionFilter('Occurrences')
        s.setSelectionLimits(1, 0)
        s.tooltip = 'Pick boards, or components (a cabinet, a drawer) for all their visible boards.'
    dd = inputs.addDropDownCommandInput('layout', 'Layout', adsk.core.DropDownStyles.TextListDropDownStyle)
    for i, x in enumerate(LAYOUTS):
        dd.listItems.add(x, i == int(o['layout']))
    if pick:
        s = inputs.addSelectionInput('stock', 'Start on my pieces', 'Pick your own pieces (or their component) to '
                                     'fill first (optional)')
        s.addSelectionFilter('SolidBodies')
        s.addSelectionFilter('Occurrences')
        s.setSelectionLimits(0, 0)
    elif stock_name:
        inputs.addBoolValueInput('usestock', 'Start on "%s"' % stock_name if n_stock <= 1 else
                                 'Start on my %d pieces' % n_stock, True, '', bool(o.get('stock')))
    inputs.addBoolValueInput('only', 'Only my pieces (no new sheets)', True, '', bool(o.get('only')))
    inputs.addValueInput('pmargin', 'Edge margin on my pieces', 'mm', VI(o.get('pmargin') or DEFAULTS['pmargin']))
    dd = inputs.addDropDownCommandInput('bit', 'Bit', adsk.core.DropDownStyles.TextListDropDownStyle)
    for i, x in enumerate(BITS):
        dd.listItems.add(x[0], i == int(o.get('bit', 1)))
    inputs.addValueInput('gap', 'Spacing', 'mm', VI(o['gap']))
    dd = inputs.addDropDownCommandInput('sheet', 'New sheets', adsk.core.DropDownStyles.TextListDropDownStyle)
    for i, x in enumerate(SHEETS):
        dd.listItems.add(x[0], i == int(o['sheet']))
    inputs.addValueInput('sl', 'Length (front to back, Y)', 'mm', VI(o['sl']))
    inputs.addValueInput('sw', 'Width (left to right, X)', 'mm', VI(o['sw']))
    inputs.addValueInput('margin', 'Edge margin', 'mm', VI(o['margin']))
    dd = inputs.addDropDownCommandInput('corner', 'Fill from', adsk.core.DropDownStyles.TextListDropDownStyle)
    for i, x in enumerate(CORNERS):
        dd.listItems.add(x, i == int(o.get('corner', 0)))
    inputs.addBoolValueInput('rotate', 'Turn boards 90°', True, '', bool(o['rotate']))
    inputs.addStringValueInput('offcuts', 'Leftovers first', o['offcuts'])
    inputs.addBoolValueInput('showsheets', 'Show sheets', True, '', bool(o.get('showsheets')))
    if pick:                                    # 21 Dec 2026: names are added when the flat is made, not on Edit
        inputs.addBoolValueInput('names', 'Name every board', True, '', bool(o.get('names')))
        inputs.addValueInput('nameh', 'Name height', 'mm', VI(o.get('nameh') or DEFAULTS['nameh']))
    for k, tip in TIPS.items():
        it = inputs.itemById(k)
        if it:
            it.tooltip = tip
    show(inputs)


def show(inputs):
    nest = inputs.itemById('layout').selectedItem.index == 1
    custom = inputs.itemById('sheet').selectedItem.index == CUSTOM
    for k in ('bit', 'sheet', 'margin', 'corner', 'rotate', 'offcuts', 'stock', 'usestock', 'showsheets', 'only'):
        it = inputs.itemById(k)
        if it:
            _vis(it, nest)
    st, us, on = inputs.itemById('stock'), inputs.itemById('usestock'), inputs.itemById('only')
    mine = bool(st.selectionCount) if st else bool(us and us.value)      # your pieces in use
    _vis(inputs.itemById('pmargin'), nest and mine)
    lv = inputs.itemById('live')
    if lv:
        _vis(lv, nest)
    nt, nh = inputs.itemById('names'), inputs.itemById('nameh')
    if nt and nh:
        _vis(nh, nt.value)
    new = nest and not (on and on.value)        # Only my pieces: no new sheets, their size does not matter
    _vis(inputs.itemById('sheet'), new)
    for k in ('sl', 'sw'):
        _vis(inputs.itemById(k), new and custom)


def read(inputs):
    it = inputs.itemById
    o = {'gap': it('gap').expression, 'layout': it('layout').selectedItem.index,
            'sheet': it('sheet').selectedItem.index, 'sl': it('sl').expression, 'sw': it('sw').expression,
            'margin': it('margin').expression, 'rotate': it('rotate').value, 'offcuts': it('offcuts').value.strip(),
            'bit': it('bit').selectedItem.index, 'showsheets': it('showsheets').value,
            'corner': it('corner').selectedItem.index, 'only': it('only').value, 'pmargin': it('pmargin').expression}
    if it('names') and it('nameh'):             # Name every board (new Lay Flat only, 21 Dec 2026)
        o['names'], o['nameh'] = it('names').value, it('nameh').expression
    return o


def _skip(o):
    """Lay Flat copies (also in a renamed Flat component) and sheet stock are never boards."""
    import nm_engrave as ne
    return ne.in_flat(o) or any(p.startswith(STOCK_COMP) for p in o.fullPathName.split('+'))


def picked_bodies(entities, skip=None):
    """Bodies (root-context proxies) of the picked boards and components; hidden boards, flat copies, sheet stock and
    your pieces (skip: a body or a list) left out. A body picked by itself in a Sheet stock component is no board
    either."""
    root = nm.design().rootComponent
    key = lambda b: (b.assemblyContext.fullPathName if b.assemblyContext else '', b.name)
    skip = [] if skip is None else list(skip) if isinstance(skip, (list, tuple)) else [skip]
    out, seen = [], set(key(b) for b in skip)
    occs = [o for o in root.allOccurrences if o.isVisible and not _skip(o)]
    for e in entities:
        if isinstance(e, adsk.fusion.BRepBody):
            k = key(e)
            if e.assemblyContext and any(p.startswith(STOCK_COMP) for p in k[0].split('+')):
                continue
            if k not in seen:
                seen.add(k)
                out.append(e)
        elif isinstance(e, adsk.fusion.Occurrence):
            for o in occs:
                if o.fullPathName == e.fullPathName or o.fullPathName.startswith(e.fullPathName + '+'):
                    for b in o.component.bRepBodies:
                        p = b.createForAssemblyContext(o)
                        k = (o.fullPathName, b.name)
                        if p.isVisible and k not in seen:
                            seen.add(k)
                            out.append(p)
    return out


def picked_pieces(entities):
    """Your pieces (root-context bodies) from "Start on my pieces", in order: a body as picked; a component = the
    visible solid bodies in it and in the components inside it, in browser order (NM Sheet Stock: no1, no2 ...)."""
    root = nm.design().rootComponent
    key = lambda b: (b.assemblyContext.fullPathName if b.assemblyContext else '', b.name)
    out, seen = [], set()

    def add(b):
        k = key(b)
        if b.isSolid and k not in seen:
            seen.add(k)
            out.append(b)
    for e in entities:
        if isinstance(e, adsk.fusion.BRepBody):
            add(e)
        elif isinstance(e, adsk.fusion.Occurrence):
            got = []
            for o in root.allOccurrences:
                if o.isVisible and (o.fullPathName == e.fullPathName or o.fullPathName.startswith(e.fullPathName + '+')):
                    for b in o.component.bRepBodies:
                        p = b.createForAssemblyContext(o)
                        if p.isVisible:
                            got.append(p)
            for p in sorted(got, key=lambda b: _natural(b.name)):     # no1, no2 ... no10
                add(p)
    return out


def _natural(name):
    """Sort key with numbers as numbers: 'x-no2' before 'x-no10'."""
    return [(0, int(t), '') if t.isdigit() else (1, 0, t) for t in re.split(r'(\d+)', name or '')]


def pieces_problem(stocks, bodies):
    """Why your picked pieces cannot take these boards, or None. One piece: as before (stock_problem). Several: a
    piece that cannot be read stops it; pieces of another thickness are only left out (the note says so)."""
    if len(stocks) == 1:
        return stock_problem(stocks[0], bodies)
    shapes = []
    for s in stocks:
        try:
            shapes.append(sheet_shape(s))
        except ValueError as e:
            return str(e)
    ts = sorted(set(round(t * 10, 1) for t in (board_thick(b) for b in bodies) if t))
    ok = [p for p in shapes if not ts or any(abs(t / 10 - p['t']) <= STOCK_TOL + EPS for t in ts)]
    if not ok:
        return ('None of your pieces is as thick as the boards (the boards are %s mm, your pieces %s mm). Pick pieces '
                'of the boards\' thickness, or none.' % (', '.join(_mm(t / 10) for t in ts),
                                                        ', '.join(sorted(set(_mm(p['t']) for p in shapes)))))
    if all(p['free'] <= EPS for p in ok):
        return 'Nothing is left of your pieces.'
    return None


def stock_problem(stock, bodies):
    """Why the picked start sheet cannot take these boards, or None."""
    try:
        shp = sheet_shape(stock)
    except ValueError as e:
        return str(e)
    ts = sorted(set(round(t * 10, 1) for t in (board_thick(b) for b in bodies) if t))
    if ts and not any(abs(t / 10 - shp['t']) <= STOCK_TOL + EPS for t in ts):
        return ('The start sheet "%s" is %s mm thick, but the boards are %s mm. Pick a sheet of the boards\' '
                'thickness, or none.' % (stock.name, _mm(shp['t']), ', '.join(_mm(t / 10) for t in ts)))
    if shp['free'] <= EPS:
        return 'Nothing is left of the start sheet "%s".' % stock.name
    return None


def problems(o):
    um = nm.design().unitsManager
    ev = lambda e: um.evaluateExpression(e, 'mm')
    bad = []
    try:
        if ev(o['gap']) < 0:
            bad.append('Spacing cannot be below 0.')
        if o['layout']:
            if ev(o['margin']) < 0:
                bad.append('Edge margin cannot be below 0.')
            if ev(o.get('pmargin') or DEFAULTS['pmargin']) < 0:
                bad.append('Edge margin on my pieces cannot be below 0.')
            if min(ev(o['sl']), ev(o['sw'])) <= 2 * ev(o['margin']):
                bad.append('The sheet is smaller than its edge margins.')
            parse_offcuts(o['offcuts'])
    except ValueError as e:
        bad.append(str(e))
    except Exception:
        bad.append('A size could not be read.')
    return bad


class Changed(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        try:
            inputs = args.input.parentCommand.commandInputs
            iid = args.input.id
            g, bit = inputs.itemById('gap'), inputs.itemById('bit')
            b = bit.selectedItem.index
            if iid == 'layout':                  # the bit's spacing when nesting / back to the row spacing
                nest = args.input.selectedItem.index == 1
                if nest and b != BIT_FREE and g.expression == DEFAULTS['gap']:
                    g.expression = bit_gap(b)
                elif not nest and b != BIT_FREE and g.expression == bit_gap(b):
                    g.expression = DEFAULTS['gap']
            if iid == 'bit' and b != BIT_FREE:
                g.expression = bit_gap(b)
            if iid == 'gap' and b != BIT_FREE and g.expression != bit_gap(b) and inputs.itemById('layout').selectedItem.index == 1:
                bit.listItems.item(BIT_FREE).isSelected = True       # typed its own distance
            if iid == 'sheet':
                i = args.input.selectedItem.index
                if i != CUSTOM:
                    inputs.itemById('sl').expression = SHEETS[i][1]
                    inputs.itemById('sw').expression = SHEETS[i][2]
            show(inputs)
            _live['typing'] = args.input.objectType in (adsk.core.ValueCommandInput.classType(),
                                                        adsk.core.StringValueCommandInput.classType())
        except Exception:
            nm.log('lay flat dialog:\n' + traceback.format_exc())


class Validate(adsk.core.ValidateInputsEventHandler):
    def notify(self, args):
        try:
            inputs = args.inputs
            if inputs.itemById('layout') is None:
                return
            bad = problems(read(inputs))
            args.areInputsValid = not bad
            live_soon(inputs, bad)
        except Exception:
            pass


# ----------------------------------------------------------------------------------------------- "With these settings"
# A line in the Lay Flat dialogs (new and Edit) with what OK would give: the same lay() + arrange() on the boards as
# they are now (temporary copies, the model is not changed), the harder search with FIT_LIVE steps. Worked out when
# a setting changes; while typing in a size box only QUIET seconds after the last key (each new text redraws the
# dialog and moves the typing cursor), as NM Small Box does.
LIVE_EVENT = 'nmjLayFlatLive'
QUIET = 1.0
_live = {}                                  # cf (Edit) or None, inputs, last key, timer, typing, ok (event works)


def live_line(o):
    """The line from what arrange() left in o ('_live', '_cut'): '6 of 6 boards on your piece x-no1, 52 % used',
    'Lid not placed - fits with Edge margin on my pieces 10 mm'. One line per thickness when there are more."""
    recs = o.get('_live') or []
    lines = []
    for r in recs:
        pre = '%s mm: ' % _mm(r['t']) if len(recs) > 1 else ''
        if not r['left']:
            lines.append('%s%d of %d boards on %s%s' % (pre, r['n'], r['of'], r['where'],
                                                         ', %d %% used' % r['pct'] if r['pct'] is not None else ''))
            continue
        names = ', '.join(r['left'][:3]) + (' and %d more' % (len(r['left']) - 3) if len(r['left']) > 3 else '')
        if not r['only']:
            lines.append('%s%s too big for the sheet' % (pre, names))
            continue
        tip = r.get('tip') or ''
        if ' fit with ' in tip:
            how = ' \u2014 fits with ' + tip.split(' fit with ', 1)[1].rstrip('.')
        elif tip:
            how = ' \u2014 no single change found that fits'
        else:
            how = ''
        lines.append('%s%s not placed (%d of %d on %s)%s' % (pre, names, r['n'], r['of'], r['where'], how))
    if o.get('_cut') and any(r['left'] or 'sheet' in r['where'] for r in recs):
        lines.append('OK tries harder.')
    return '<br>'.join(lines)


def _live_key(inputs):
    """What the line depends on: the settings and the picks (same key: no new work)."""
    o = read(inputs)
    picks = []
    for k in ('bodies', 'stock'):
        it = inputs.itemById(k)
        if it:
            picks.append([getattr(it.selection(i).entity, 'entityToken', '') for i in range(it.selectionCount)])
    us = inputs.itemById('usestock')
    return json.dumps([o, picks, bool(us.value) if us else None], sort_keys=True, default=str)


def live_soon(inputs, bad=None):
    """Validate: the line at once, or (typing, the event works) QUIET seconds after the last key."""
    lv = inputs.itemById('live')
    if lv is None or not lv.isVisible:
        return
    if bad:
        _text(lv, 'Fix the settings first: ' + bad[0])
        _live['key'] = None
        return
    try:
        key = _live_key(inputs)
    except Exception:
        key = None
    if key is not None and key == _live.get('key'):
        return
    _live['inputs'] = inputs
    t = _live.pop('timer', None)
    if t:
        t.cancel()
    if _live.get('typing') and _live.get('ok'):
        import threading

        def fire():
            try:
                nm.app.fireCustomEvent(LIVE_EVENT, '')
            except Exception:
                _live['ok'] = False
        t = threading.Timer(QUIET, fire)
        t.daemon = True
        _live['timer'] = t
        t.start()
        return
    live_now(inputs, key)


def live_now(inputs, key=None):
    lv = inputs.itemById('live')
    if lv is None:
        return
    t0 = time.perf_counter()
    try:
        txt = live_text(inputs)
    except Exception:
        nm.log('lay flat live line:\n' + traceback.format_exc())
        txt = 'Could not work it out now (OK still works).'
    _live['key'] = key
    _text(lv, txt)
    dt = time.perf_counter() - t0
    if dt > 0.5:
        nm.log('lay flat live line took %.2f s' % dt)


def live_text(inputs):
    """The settings in the dialog nested on the boards as they are now: the line (or why there is none)."""
    o = read(inputs)
    if not o['layout']:
        return ''
    um = nm.design().unitsManager
    ev = lambda e: um.evaluateExpression(e, 'mm')
    cf = _live.get('cf')
    shapes, warn, dx, extra = [], [], 0.0, {}
    if cf is not None:                          # Edit: the boards and pieces this Lay Flat follows
        bodies = sources(cf)
        if not bodies or any(b is None for b in bodies):
            return 'A board this Lay Flat follows is gone.'
        sh = nm.fparam(cf, 'dx')
        dx = sh.value if sh else 0.0
        us = inputs.itemById('usestock')
        if us is not None and us.value:
            for b in stock_bodies(cf):
                if b is None:
                    continue
                try:
                    shapes.append(sheet_shape(b))
                except ValueError as e:
                    warn.append(str(e))
        for k in BLOCK_KEYS:
            p = nm.fparam(cf, k)
            extra[k] = p.value if p is not None else 0.0
        try:
            extra['named'] = 'stock_names' in json.loads(cf.customNamedValues.value('nest'))
        except Exception:
            extra['named'] = True
    else:                                       # new: what is picked
        ss, sel = inputs.itemById('stock'), inputs.itemById('bodies')
        stocks = picked_pieces([ss.selection(i).entity for i in range(ss.selectionCount)]) if ss else []
        bodies = picked_bodies([sel.selection(i).entity for i in range(sel.selectionCount)], stocks) if sel else []
        if not bodies:
            return 'Pick the boards to see where they go.'
        for b in stocks:
            try:
                shapes.append(sheet_shape(b))
            except ValueError as e:
                warn.append(str(e))
        extra['named'] = True
    if o['only'] and not shapes and not o['offcuts']:
        return 'Only my pieces is ticked, but no pieces are in use.'
    nest = dict(extra, gap=ev(o['gap']), margin=ev(o['margin']), sl=ev(o['sl']), sw=ev(o['sw']),
                rotate=bool(o['rotate']), offcuts=parse_offcuts(o['offcuts']), corner=int(o['corner']),
                only=bool(o['only']), pmargin=ev(o['pmargin']) if shapes else None, stocks=shapes,
                bit=int(o['bit']), fit='live')
    lay(bodies, nest['gap'], dx, nest)
    return '<br>'.join(warn + [live_line(nest)])


class LiveLater(adsk.core.CustomEventHandler):
    def notify(self, args):
        try:
            inputs = _live.get('inputs')
            if inputs is not None:
                live_now(inputs, _live_key(inputs))
        except Exception:
            pass                                # the dialog is gone


# ----------------------------------------------------------------------------------------------- commands
def _live_start(inputs, cf):
    """The "With these settings" line (worked out by the first Validate, when the dialog opens)."""
    t = _live.pop('timer', None)
    if t:
        t.cancel()
    for k in ('inputs', 'key', 'typing'):
        _live.pop(k, None)
    _live['cf'] = cf
    lv = inputs.addTextBoxCommandInput('live', 'With these settings', '', 3, True)
    lv.tooltip = ('What OK gives with the settings as they are now: the same nesting on the boards as they are now '
                  '(nothing in the model changes until OK). It follows every change; while you type a size, a moment '
                  'after the last key.')
    show(inputs)


class MakeCreated(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False      # starting another command = Cancel, not OK (an auto-OK mid-build crashed Fusion)
            cmd.setDialogInitialSize(380, 420)
            add_inputs(cmd.commandInputs, load_last())
            _live_start(cmd.commandInputs, None)
            for ev, h in ((cmd.execute, MakeExecute()), (cmd.inputChanged, Changed()), (cmd.validateInputs, Validate())):
                ev.add(h)
                nm.handlers.append(h)
        except Exception:
            nm.ui.messageBox('NM Lay Flat failed:\n' + traceback.format_exc())


class MakeExecute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            inputs = args.command.commandInputs
            o = read(inputs)
            bad = problems(o)
            if bad:
                nm.ui.messageBox('\n'.join(bad), 'NM Lay Flat')
                return
            save_last(o)
            ss = inputs.itemById('stock')
            stocks = picked_pieces([ss.selection(i).entity for i in range(ss.selectionCount)]) \
                if o['layout'] and ss else []
            sel = inputs.itemById('bodies')
            bodies = picked_bodies([sel.selection(i).entity for i in range(sel.selectionCount)], stocks)
            if not bodies:
                nm.ui.messageBox('No visible boards in what was picked.', 'NM Lay Flat')
                return
            if o['layout'] and o['only'] and not stocks and not o['offcuts']:
                nm.ui.messageBox('"Only my pieces" is ticked, but no pieces are picked in "Start on my pieces" (and no '
                                 'leftovers are listed). Pick your pieces, or untick it.', 'NM Lay Flat')
                return
            if stocks:
                why = pieces_problem(stocks, bodies)
                if why:
                    nm.ui.messageBox(why, 'NM Lay Flat')
                    return
            name = bodies[0].assemblyContext.component.name if bodies[0].assemblyContext else bodies[0].parentComponent.name
            name_lines = []
            if o.get('names'):                      # Name every board (21 Dec 2026): wires on the boards first, so
                try:                                # the flat copies them with their boards (and on every recompute)
                    import nm_names
                    h = nm.design().unitsManager.evaluateExpression(o.get('nameh') or DEFAULTS['nameh'], 'mm') * 10
                    if h < 1.0:
                        nm.ui.messageBox('Name height %s is too small (1 mm at least). No names added; the Lay Flat '
                                         'is made without them.' % o.get('nameh'), 'NM Lay Flat')
                    else:
                        bodies, name_lines = nm_names.add_names(bodies, h, nm.log)
                except Exception:
                    nm.log('lay flat: names not added:\n' + traceback.format_exc())
                    name_lines = ['Names were not added (error, see the log): the Lay Flat is made without them.']
            make_flat(bodies, name, o=o, stock=stocks or None)
            left = [n for n in LAST_NOTES if n.startswith('Not placed')]
            if left:                                # Only my pieces: say at once which boards did not fit
                nm.ui.messageBox('\n\n'.join(left) + '\n\nThey lie beside your pieces. Double-click the NM Flat '
                                 'feature to change the settings.', 'NM Lay Flat')
            if any(not ln.startswith('Names: ') for ln in name_lines):     # a board without room: say which
                nm.ui.messageBox('\n'.join(name_lines), 'NM Lay Flat: names')
        except Exception:
            nm.log('lay flat failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Lay Flat failed:\n' + traceback.format_exc())


class EditCreated(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cf = adsk.fusion.CustomFeature.cast(nm.ui.activeSelections.item(0).entity)
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False      # starting another command = Cancel, not OK (an auto-OK mid-build crashed Fusion)
            inputs = cmd.commandInputs
            if nm.fparam(cf, 'rev') is None:     # made before 0.8.0: spacing only
                inputs.addValueInput('gap', 'Spacing', 'mm', VI(cf.parameters.itemById('gap').expression))
                inputs.addTextBoxCommandInput('note', '', 'Made with an older version: only the spacing can be '
                                              'changed here. Make a new Lay Flat to nest it on sheets.', 3, True)
            else:
                try:
                    o = json.loads(cf.customNamedValues.value('nest'))
                except Exception:
                    o = {}
                o = o if isinstance(o, dict) else {}
                had_pm = bool(o.get('pmargin'))
                o = coerce(dict({'showsheets': True}, **o))   # older flats: shown
                for k in ('gap', 'margin', 'sl', 'sw'):
                    o[k] = cf.parameters.itemById(k).expression
                if not had_pm:                      # made before 13 Dec 2026: the sheet margin was used on your sheet
                    o['pmargin'] = o['margin']
                sbs = stock_bodies(cf)
                names = o.get('stock_names') or ([o.get('stock_name')] if o.get('stock_name') else [])
                sname = (sbs[0].name if sbs and sbs[0] else '') or (names[0] if names else '')
                cmd.setDialogInitialSize(380, 460)
                add_inputs(inputs, o, pick=False, stock_name=sname, n_stock=max(len(sbs), len(names), 1))
                try:
                    notes = json.loads(cf.customNamedValues.value('notes'))
                except Exception:
                    notes = []
                bw = nm.fparam(cf, 'bw')
                if bw is not None and bw.value > EPS:       # "Sheet 1 used" of 0.10 / 0.11: still nested around
                    notes = notes + ['Sheet 1 has a used part (older setting): move or resize it in Change '
                                     'Parameters (this feature: bw, bh, bx, by, bt), or set bw to 0.']
                if notes:
                    inputs.addTextBoxCommandInput('note', 'Now', '<br>'.join(notes), max(2, len(notes) + 1), True)
                _live_start(inputs, cf)
                for ev, h in ((cmd.inputChanged, Changed()), (cmd.validateInputs, Validate())):
                    ev.add(h)
                    nm.handlers.append(h)
            h = EditExecute(cf)
            cmd.execute.add(h)
            nm.handlers.append(h)
        except Exception:
            nm.ui.messageBox('NM Lay Flat edit failed:\n' + traceback.format_exc())


class EditExecute(adsk.core.CommandEventHandler):
    def __init__(self, cf):
        super().__init__()
        self.cf = cf

    def notify(self, args):
        try:
            inputs = args.command.commandInputs
            cf = self.cf
            if inputs.itemById('layout') is None:
                cf.parameters.itemById('gap').expression = inputs.itemById('gap').expression
                return
            o = read(inputs)
            bad = problems(o)
            if bad:
                nm.ui.messageBox('\n'.join(bad), 'NM Lay Flat')
                return
            try:
                had = json.loads(cf.customNamedValues.value('nest'))
            except Exception:
                had = {}
            had = had if isinstance(had, dict) else {}
            us = inputs.itemById('usestock')
            keep = {'stock': bool(us.value) if us else bool(had.get('stock')), 'stock_name': had.get('stock_name', '')}
            if 'stock_names' in had:            # made since 13 Dec 2026 (your pieces keep their own names)
                keep['stock_names'] = had['stock_names']
            cf.customNamedValues.addOrSetValue('nest', json.dumps(dict({k: o[k] for k in NEST_KEYS}, **keep)))
            for k in ('gap', 'margin', 'sl', 'sw'):     # the old bw ... parameters stay as they are
                p = cf.parameters.itemById(k)
                if p.expression != o[k]:
                    p.expression = o[k]
            rev = cf.parameters.itemById('rev')
            rev.expression = str(int(round(rev.value)) + 1)      # always recompute (layout, turning, leftovers, a new cut)
            nm.log('edit flat %s: %s' % (cf.name, LAYOUTS[int(o['layout'])]))
        except Exception:
            nm.log('lay flat edit failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Lay Flat edit failed:\n' + traceback.format_exc())


# ----------------------------------------------------------------------------------------------- NM Sheet Stock
# Your pieces (sheets you have, often what is left of earlier work): a name, how many, and a row per piece with its
# length / width / thickness. They become "<name>-no1", "<name>-no2" ...: each a body in a component of that name, in
# one component "Sheet stock <name>", in a row behind the model. Each piece's component origin is its front-left-bottom
# corner (XY0 in NM Sheet Setup); its sizes are sketch dimensions and the extrude distance (Change Parameters).
# Edit afterwards (15 Dec 2026): a timeline item "NM Sheet Stock <name>" (custom feature STOCK_FEAT holding an empty
# base feature, in the Sheet stock component, like NM Drawer's edit item: a custom feature cannot group the pieces'
# own sketches / extrudes, they live in other components) holds the rows. Double-click it, right-click a piece >
# Edit NM Sheet Stock, or select the stock / a piece and click NM Sheet Stock: the same table, read back from the
# sketch dimensions and extrudes. OK changes sizes in place (modifyParameters), adds pieces after the others,
# deletes pieces no Lay Flat starts on, renames when no Lay Flat starts on them (apply_stock_edit / plan_stock_edit).
MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
UNIT_CM = {'mm': 0.1, 'cm': 1.0, 'm': 100.0, 'in': 2.54, 'inch': 2.54, '"': 2.54, 'ft': 30.48, "'": 30.48}
QUICK_PICK = 'Type the sizes in the table'


def date_tag(d=None):
    """'13Dec' for 13 December (today when d is None)."""
    d = d or datetime.date.today()
    return '%d%s' % (d.day, MONTHS[d.month - 1])


def default_name(d=None):
    return 'stock-' + date_tag(d)


def refresh_name(name, tag, today):
    """The remembered name with its date brought to today: 'offcut-12Dec' -> 'offcut-13Dec' (the date it was saved
    on, tag, replaced by today's). Another name stays as it is."""
    if tag and today and tag != today and name.endswith(tag):
        return name[:-len(tag)] + today
    return name


def clean_name(name):
    """The name as typed, without the characters a file or setup name cannot have; spaces become dashes."""
    t = re.sub(r'[\\/:*?"<>|()\[\]]+', '', name or '').strip()
    return re.sub(r'\s+', '-', t).strip('-')


def piece_names(name, n, taken=()):
    """['<name>-no1', ... n of them], numbered on after the ones already in the design (taken)."""
    hi = 0
    for t in taken:
        mt = re.match(r'^(.*)-no(\d+)$', t or '')
        if mt and mt.group(1) == name:
            hi = max(hi, int(mt.group(2)))
    return ['%s-no%d' % (name, hi + k + 1) for k in range(n)]


def size_cm(text, um=None):
    """A size as typed -> cm. With Fusion's unitsManager (um) any expression it reads ('16.5 in', '406 mm',
    '16 in + 1/2 in'); plain numbers are mm. Without it (offline): a number with mm / cm / m / in / " / ft or none.
    Raises ValueError."""
    t = (text or '').strip()
    if not t:
        raise ValueError('empty')
    if um is not None:
        try:
            return um.evaluateExpression(t, 'mm')
        except Exception:
            raise ValueError(t)
    mt = re.match(r'^([0-9]*\.?[0-9]+)\s*(mm|cm|m|inch|in|"|ft|\')?$', t)
    if not mt:
        raise ValueError(t)
    return float(mt.group(1)) * UNIT_CM[mt.group(2) or 'mm']


def with_unit(expr):
    """'406' -> '406 mm': a plain number is mm here, but a sketch dimension or extrude would read it in the
    document's unit (inch in an inch document). Anything else stays as typed."""
    t = (expr or '').strip()
    return t + ' mm' if re.match(r'^[0-9]*\.?[0-9]+$', t) else t


def resize_rows(rows, n, blank=('96 in', '48 in', '12 mm')):
    """The rows made n long (1..PIECE_MAX): new rows copy the last one, extra rows go from the end."""
    n = max(1, min(PIECE_MAX, int(n)))
    rows = [list(r) for r in rows] or [list(blank)]
    while len(rows) < n:
        rows.append(list(rows[-1]))
    return rows[:n]


def rows_add(rows):
    """A new row (a copy of the last) at the end: (rows, its index)."""
    rows = resize_rows(rows, len(rows) + 1) if len(rows) < PIECE_MAX else [list(r) for r in rows]
    return rows, len(rows) - 1


def rows_copy(rows, sel=None):
    """The selected row (sel, or the last when None) copied right after it: (rows, the copy's index)."""
    rows = [list(r) for r in rows]
    if not rows or len(rows) >= PIECE_MAX:
        return rows, (len(rows) - 1 if rows else None)
    i = sel if sel is not None and 0 <= sel < len(rows) else len(rows) - 1
    rows.insert(i + 1, list(rows[i]))
    return rows, i + 1


def rows_delete(rows, sel=None):
    """The selected row (or the last) taken out; one row always stays: (rows, the row selected after it)."""
    rows = [list(r) for r in rows]
    if len(rows) <= 1:
        return rows, 0
    i = sel if sel is not None and 0 <= sel < len(rows) else len(rows) - 1
    del rows[i]
    return rows, min(i, len(rows) - 1)


def read_rows(rows, ev):
    """rows [[length, width, thickness] as typed] -> ([(L, W, T) cm], problems). ev: text -> cm (raises)."""
    sizes, bad = [], []
    what = ('length', 'width', 'thickness')
    for k, r in enumerate(rows):
        v = []
        for j, x in enumerate(r):
            try:
                v.append(ev(x))
            except Exception:
                bad.append('Piece %d: the %s "%s" could not be read.' % (k + 1, what[j], x))
                v = None
                break
        if v is None:
            continue
        if min(v) <= 0:
            bad.append('Piece %d: the sizes must be above 0.' % (k + 1))
        elif v[2] >= min(v[0], v[1]):
            bad.append('Piece %d: the thickness must be less than the width and the length.' % (k + 1))
        else:
            sizes.append(tuple(v))
    return sizes, bad


def stock_summary(sizes):
    """'10 pieces: 2 x 419.1 x 419.1 mm, 8 x 406.4 x 101.6 mm, all 12 mm' (length x width, in table order)."""
    if not sizes:
        return 'No pieces.'
    ts = sorted(set(_mm(t) for _, _, t in sizes), key=float)
    same = len(ts) == 1
    kinds = []
    for L, W, t in sizes:
        k = (_mm(L), _mm(W)) if same else (_mm(L), _mm(W), _mm(t))
        for e in kinds:
            if e[0] == k:
                e[1] += 1
                break
        else:
            kinds.append([k, 1])
    head = '%d piece%s: ' % (len(sizes), '' if len(sizes) == 1 else 's')
    body = ', '.join(('%d x %s mm' % (c, ' x '.join(k))) if len(sizes) > 1 else '%s mm' % ' x '.join(k)
                     for k, c in kinds)
    tail = ((', all %s mm' if len(sizes) > 1 else ', %s mm') % ts[0]) if same else ''
    return head + body + tail


def row_layout(sizes, x0, y0, gap=PIECE_GAP):
    """Where each piece's front-left corner goes: in a row along X from (x0, y0), gap between them (cm)."""
    out, x = [], x0
    for L, W, _ in sizes:
        out.append((x, y0))
        x += W + gap
    return out


# --- editing a Sheet stock afterwards (15 Dec 2026): the parts without Fusion, so they can be tested offline
def stock_base(comp_name):
    """'Sheet stock offcut-13Dec' -> 'offcut-13Dec' (a ' (2)' Fusion added for a used name dropped); '' for the
    one-sheet 'Sheet stock' (older kind) or another name."""
    t = re.sub(r'\s+\(\d+\)$', '', (comp_name or '').strip())
    if not t.startswith(STOCK_COMP + ' '):
        return ''
    return t[len(STOCK_COMP) + 1:].strip()


def piece_label(base, name):
    """What the table's No. column shows for a piece: 'no3' for '<base>-no3', else the whole name."""
    if base and name and name.startswith(base + '-no') and name[len(base) + 3:].isdigit():
        return name[len(base) + 1:]
    return name


def renamed(name, old, new):
    """'<old>-noN' -> '<new>-noN'; any other name stays."""
    if old and name and name.startswith(old + '-no') and name[len(old) + 3:].isdigit():
        return new + name[len(old):]
    return name


def _same_size(a, b, ev):
    """Two size expressions give the same size ('16.5 in' and '419.1 mm'): (same, b could be read)."""
    if (a or '').strip() == (b or '').strip():
        return True
    try:
        return abs(ev(a) - ev(b)) < SIZE_TOL
    except Exception:
        return False


def _flat_list(names):
    return ', '.join('"%s"' % n for n in sorted(set(names)))


def plan_stock_edit(old, rows, base_old, base_new, used, others, ev, single=False):
    """What OK in the edit dialog will do. old: the stock's pieces now, [{'key', 'rows': [L, W, T], 'dims': bool}]
    (key = the piece's component name; dims False = its sketch has no size dimensions). rows: the table,
    [[L, W, T, key]] (key '' = a new row). used: {key: [names of the Lay Flats that start on that piece]}.
    others: names already taken in the design outside this stock (pieces, components). ev: expression -> cm.
    single: the one-sheet "Sheet stock" of before 13 Dec 2026 (no piece components: sizes only).
    Returns {'resize': [(key, column 0..2, expression)], 'add': [[L, W, T]], 'add_names': [...], 'delete': [keys],
    'rename': bool, 'base': the name the pieces have after OK, 'names': {key: name after OK}, 'errors': [...],
    'notes': [...]}."""
    by = {p['key']: p for p in old}
    seen, kept, add = set(), [], []
    for r in rows:
        k = r[3] if len(r) > 3 else ''
        if k and k in by and k not in seen:
            seen.add(k)
            kept.append((k, r))
        else:
            add.append([r[0], r[1], r[2]])
    delete = [p['key'] for p in old if p['key'] not in seen]
    errors, notes = [], []
    lab = lambda k: piece_label(base_old, k)
    flats = sorted(set(f for k in by for f in used.get(k, [])))
    if single and (add or delete or base_new != base_old):
        errors.append('This is a one-sheet Sheet stock (older kind): only its sizes can be changed here. '
                      'Make a new NM Sheet Stock for more pieces.')
    for k in delete:
        if used.get(k):
            errors.append('Piece %s cannot be deleted: Lay Flat %s starts on it. Delete that Lay Flat first, or '
                          'keep the row.' % (lab(k), _flat_list(used[k])))
    resize, what = [], ('length', 'width', 'thickness')
    for k, r in kept:
        for c in range(3):
            if not _same_size(by[k]['rows'][c], r[c], ev):
                if c < 2 and not by[k].get('dims', True):
                    errors.append('Piece %s: its sketch has no %s dimension, so its size cannot be changed here. '
                                  'Change it in the sketch "Sheet outline".' % (lab(k), what[c]))
                    continue
                resize.append((k, c, r[c]))
    rename = bool(base_new) and base_new != base_old and not single
    if rename and flats:
        notes.append('The name stays "%s": Lay Flat %s starts on these pieces (and NM Sheet Setup names its '
                     'setups after them).' % (base_old, _flat_list(flats)))
        rename = False
    if rename and not base_old:
        rename = False
    names = {k: (renamed(k, base_old, base_new) if rename else k) for k, _ in kept}
    if rename:
        clash = sorted(n for n in names.values() if n in others)
        if clash or ('%s %s' % (STOCK_COMP, base_new)) in others:
            errors.append('The name "%s" is already used in this design (%s): pick another name.' % (
                base_new, clash[0] if clash else '%s %s' % (STOCK_COMP, base_new)))
    base = base_new if rename else base_old
    add_names = piece_names(base, len(add), set(others) | set(names.values())) if add else []
    resized = set(k for k, _, _ in resize)
    moved = sorted(set(f for k in resized for f in used.get(k, [])))
    if moved and not errors:
        notes.append('Lay Flat %s nests again on the new sizes.' % _flat_list(moved))
    return {'resize': resize, 'add': add, 'add_names': add_names, 'delete': delete, 'rename': rename, 'base': base,
            'names': names, 'errors': errors, 'notes': notes}


def edit_summary(plan, base_old=''):
    """One line: what OK changes ('No changes yet.' when nothing)."""
    lab = lambda k: piece_label(base_old, k)
    parts = []
    resized = []
    for k, _, _ in plan['resize']:
        if k not in resized:
            resized.append(k)
    if resized:
        parts.append('new size for %s' % ', '.join(lab(k) for k in resized))
    if plan['add_names']:
        ns = plan['add_names']
        parts.append('adds %s' % (ns[0] if len(ns) == 1 else '%s ... %s' % (ns[0], ns[-1].rsplit('-', 1)[-1])))
    if plan['delete']:
        parts.append('deletes %s' % ', '.join(lab(k) for k in plan['delete']))
    if plan['rename']:
        parts.append('renames to "%s"' % plan['base'])
    return ('OK: ' + '; '.join(parts) + '.') if parts else 'No changes yet.'


def free_spot(pieces, sizes_now, gap=PIECE_GAP):
    """Where a new piece goes (cm, in the Sheet stock's own space): to the right of the pieces kept, in their row.
    pieces: [(x, y)] of the kept pieces' front-left corners; sizes_now: their widths (X) after the edit."""
    if not pieces:
        return 0.0, 0.0
    return max(x + w for (x, _), w in zip(pieces, sizes_now)) + gap, min(y for _, y in pieces)


def load_stock_last():
    """{'name', 'rows'} as NM Sheet Stock last made them (the name's date brought to today), else None."""
    try:
        with open(STOCK_LAST) as f:
            d = json.load(f)
        rows = [[str(x) for x in r][:3] for r in d.get('rows', []) if isinstance(r, list) and len(r) >= 3]
        if not rows:
            return None
        name = clean_name(str(d.get('name') or '')) or default_name()
        return {'name': refresh_name(name, d.get('tag'), date_tag()), 'rows': rows[:PIECE_MAX]}
    except Exception:
        return None


def save_stock_last(name, rows):
    try:
        with open(STOCK_LAST, 'w') as f:
            json.dump({'name': name, 'rows': rows, 'tag': date_tag()}, f)
    except Exception:
        pass


def taken_names():
    """Names of the bodies already in Sheet stock components (for numbering new pieces on)."""
    out = set()
    try:
        for o in nm.design().rootComponent.allOccurrences:
            if any(p.startswith(STOCK_COMP) for p in o.fullPathName.split('+')):
                out.update(b.name for b in o.component.bRepBodies)
    except Exception as e:
        nm.log('sheet stock: names not read (%s)' % e)
    return out


def _name_comp(comp, want):
    """Names a component; if Fusion refuses the name (already used) it gets ' (2)', ' (3)' ..."""
    for k in range(1, 50):
        try:
            comp.name = want if k == 1 else '%s (%d)' % (want, k)
            return
        except Exception:
            continue


def _sheet_body(comp, sl, sw, th, L, W):
    """A sheet in comp: a rectangle from the origin (width along X, length along Y, its sizes as dimensions)
    extruded by th. Returns the body (native, in comp)."""
    sk = comp.sketches.add(comp.xYConstructionPlane)
    sk.name = 'Sheet outline'
    P = adsk.core.Point3D.create
    lines = sk.sketchCurves.sketchLines.addTwoPointRectangle(P(0, 0, 0), P(W, L, 0))     # width along X, length along Y
    try:                                        # fixed at the origin, sizes as dimensions (nice to have)
        for i in range(lines.count):
            q = lines.item(i).startSketchPoint
            if q.geometry.distanceTo(P(0, 0, 0)) < 1e-6:
                sk.geometricConstraints.addCoincident(q, sk.originPoint)
                break
        DO = adsk.fusion.DimensionOrientations
        for i in range(lines.count):
            ln = lines.item(i)
            a, b = ln.startSketchPoint.geometry, ln.endSketchPoint.geometry
            if abs(a.y) < 1e-6 and abs(b.y) < 1e-6:          # the front edge: the width
                d = sk.sketchDimensions.addDistanceDimension(ln.startSketchPoint, ln.endSketchPoint,
                                                             DO.HorizontalDimensionOrientation, P(W / 2, -5, 0))
                d.parameter.expression = sw
            elif abs(a.x) < 1e-6 and abs(b.x) < 1e-6:        # the left edge: the length
                d = sk.sketchDimensions.addDistanceDimension(ln.startSketchPoint, ln.endSketchPoint,
                                                             DO.VerticalDimensionOrientation, P(-5, L / 2, 0))
                d.parameter.expression = sl
    except Exception as e:
        nm.log('sheet stock: dimensions skipped: %s' % e)
    ext = comp.features.extrudeFeatures.addSimple(sk.profiles.item(0), VI(th),
                                                  adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
    ext.name = 'Sheet'
    return ext.bodies.item(0)


def _behind():
    """(x, y) where new stock starts: behind everything already there (seen from the top), at the origin in an
    empty design."""
    try:
        bb = nm.design().rootComponent.boundingBox
        if bb and bb.maxPoint.x > bb.minPoint.x and bb.maxPoint.y > bb.minPoint.y:
            return bb.minPoint.x, bb.maxPoint.y + STOCK_CLEAR
    except Exception as e:
        nm.log('sheet stock: placed at the origin (%s)' % e)
    return 0.0, 0.0


def make_stock(sl, sw, th):
    """One sheet (as before 13 Dec 2026): a new component "Sheet stock" with one sheet body behind the model, its
    origin the sheet's front-left-bottom corner. Returns the body."""
    um = nm.design().unitsManager
    L, W, t = (um.evaluateExpression(e, 'mm') for e in (sl, sw, th))
    x, y = _behind()
    m = adsk.core.Matrix3D.create()
    m.translation = adsk.core.Vector3D.create(x, y, 0)
    occ = nm.design().rootComponent.occurrences.addNewComponent(m)
    _name_comp(occ.component, STOCK_COMP)
    body = _sheet_body(occ.component, sl, sw, th, L, W)
    body.name = 'Sheet stock %s mm' % _mm(t)
    _style_sheets([body])
    nm.log('sheet stock: %s x %s x %s mm' % (_mm(L), _mm(W), _mm(t)))
    return body


def make_pieces(name, rows, names=None, item=True):
    """Your pieces in one go. rows: [(length front to back (Y), width left to right (X), thickness)] as expressions
    ('16.5 in', '406 mm'; plain numbers mm). A component "Sheet stock <name>" behind the model holds one component
    per piece, "<name>-noN" (numbered on after pieces of that name already there), each with one body of the same
    name, its origin = the piece's front-left-bottom corner; in a row along X in table order, PIECE_GAP apart.
    item: also the timeline item "NM Sheet Stock <name>" (15 Dec 2026; double-click it to edit the stock).
    Returns the bodies (root-context proxies), in order."""
    des = nm.design()
    um = des.unitsManager
    rows = [[with_unit(e) for e in r] for r in rows]
    sizes = [tuple(um.evaluateExpression(e, 'mm') for e in r) for r in rows]
    names = names or piece_names(name, len(rows), taken_names())
    x0, y0 = _behind()
    parent = des.rootComponent.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    _name_comp(parent.component, '%s %s' % (STOCK_COMP, name))
    natives, out = [], []
    for r, s, pn, (x, y) in zip(rows, sizes, names, row_layout(sizes, x0, y0)):
        body, proxy = _add_piece(parent, r, s, pn, x, y)
        natives.append(body)
        out.append(proxy)
    _style_sheets(natives)
    nm.log('sheet stock %s: %s' % (name, stock_summary(sizes)))
    if item:                                    # the timeline item: double-click it to edit this stock
        try:
            stock_record(parent.component, name, [[list(r), pn] for r, pn in zip(rows, names)])
        except Exception:
            nm.log('sheet stock %s: edit item not made:\n%s' % (name, traceback.format_exc()))
    return out


def _add_piece(parent, r, s, pn, x, y):
    """One piece in the Sheet stock occurrence parent: a component pn at (x, y) (in parent's space) with a sheet body
    of the sizes r (expressions) / s (cm). Returns (native body, root-context proxy)."""
    (sl, sw, th), (L, W, t) = r, s
    m = adsk.core.Matrix3D.create()
    m.translation = adsk.core.Vector3D.create(x, y, 0)
    occ = parent.component.occurrences.addNewComponent(m)
    _name_comp(occ.component, pn)
    body = _sheet_body(occ.component, sl, sw, th, L, W)
    body.name = pn
    try:                                    # its length (the grain) runs along its own Y: Lay Flat reads it
        body.attributes.add(ATTR, 'grain', 'Y')     # on a square piece, where the outline cannot tell
    except Exception as e:
        nm.log('sheet stock: grain mark skipped on %s: %s' % (pn, e))
    try:
        return body, body.createForAssemblyContext(occ.createForAssemblyContext(parent))
    except Exception:
        return body, body


def stock_item(comp):
    """The "NM Sheet Stock <name>" timeline item in a Sheet stock component, or None (stocks made before 15 Dec 2026)."""
    try:
        for cf in comp.features.customFeatures:
            try:
                if cf.definition.id == STOCK_FEAT:
                    return cf
            except Exception:
                continue
    except Exception:
        pass
    return None


def stock_record(comp, name, pieces):
    """Writes the stock's rows into its timeline item (made when missing: an empty base feature in a custom feature,
    as NM Drawer's edit item). pieces: [[[L, W, T] expressions, piece name]]. Returns the item."""
    cf = stock_item(comp)
    if cf is None:
        if stock_definition is None:
            raise RuntimeError('the NM Sheet Stock item type is not registered')
        feats = comp.features
        cfi = feats.customFeatures.createInput(stock_definition)
        bf = feats.baseFeatures.add()
        bf.startEdit()
        bf.finishEdit()
        bf.name = 'Settings'
        cfi.setStartAndEndFeatures(bf, bf)
        cf = feats.customFeatures.add(cfi)
    want = 'NM Sheet Stock %s' % name
    if cf.name != want:
        cf.name = want
    cv = cf.customNamedValues
    cv.addOrSetValue('name', name)
    cv.addOrSetValue('pieces', json.dumps([{'name': n, 'rows': list(r)} for r, n in pieces]))
    cv.addOrSetValue('v', '1')
    return cf


def _stock_occ(x):
    """x if it is (an occurrence of) a Sheet stock component, else None."""
    try:
        return x if x.component.name.startswith(STOCK_COMP) else None
    except Exception:
        return None


def _parent_occ(o):
    """The occurrence holding occurrence o (None at the root): through the proxy path, or for a native occurrence
    its component's first occurrence."""
    try:
        if o.assemblyContext:
            return o.assemblyContext
        root = nm.design().rootComponent
        src = o.sourceComponent
        if src and src != root:
            occs = root.allOccurrencesByComponent(src)
            return occs.item(0) if occs.count else None
    except Exception:
        pass
    return None


def stock_parent(e):
    """The Sheet stock occurrence that e (its timeline item, the stock itself, a piece occurrence or body) belongs to,
    or None."""
    root = nm.design().rootComponent
    occ = None
    try:
        cf = adsk.fusion.CustomFeature.cast(e)
        if cf:
            if cf.definition.id != STOCK_FEAT:
                return None
            occs = root.allOccurrencesByComponent(cf.parentComponent)
            return occs.item(0) if occs.count else None
        b = adsk.fusion.BRepBody.cast(e)
        if b:
            if b.assemblyContext:
                occ = b.assemblyContext
            else:
                comp = b.parentComponent
                if comp == root:
                    return None
                occs = root.allOccurrencesByComponent(comp)
                occ = occs.item(0) if occs.count else None
        else:
            occ = adsk.fusion.Occurrence.cast(e)
    except Exception:
        return None
    for _ in range(20):
        if occ is None:
            return None
        if _stock_occ(occ):
            return occ
        occ = _parent_occ(occ)
    return None


def in_stock(e):
    """Quick test for the right-click menu: e is a Sheet stock (or a piece, its body, or its timeline item)."""
    try:
        cf = adsk.fusion.CustomFeature.cast(e)
        if cf:
            return cf.definition.id == STOCK_FEAT
        b = adsk.fusion.BRepBody.cast(e)
        o = b.assemblyContext if b else adsk.fusion.Occurrence.cast(e)
        if o:
            return any(p.startswith(STOCK_COMP) for p in o.fullPathName.split('+'))
        return bool(b) and b.parentComponent.name.startswith(STOCK_COMP)
    except Exception:
        return False


def _piece_read(comp, occ):
    """A piece as the edit needs it: its sizes as expressions read back from the sketch dimensions and the extrude
    (so a change made by hand shows up), the parameters to change them, where it lies."""
    um = nm.design().unitsManager
    body = next((b for b in comp.bRepBodies if b.isSolid), None)
    sk = comp.sketches.itemByName('Sheet outline') or (comp.sketches.item(0) if comp.sketches.count else None)
    ext = None
    for f in comp.features.extrudeFeatures:
        if f.name == 'Sheet':
            ext = f
            break
    if ext is None and comp.features.extrudeFeatures.count:
        ext = comp.features.extrudeFeatures.item(0)
    dl = dw = dt = None
    if sk:
        DO = adsk.fusion.DimensionOrientations
        for i in range(sk.sketchDimensions.count):
            d = adsk.fusion.SketchLinearDimension.cast(sk.sketchDimensions.item(i))
            if not d:
                continue
            try:
                if d.orientation == DO.HorizontalDimensionOrientation and dw is None:
                    dw = d.parameter
                elif d.orientation == DO.VerticalDimensionOrientation and dl is None:
                    dl = d.parameter
            except Exception:
                continue
    if ext:
        try:
            dt = adsk.fusion.DistanceExtentDefinition.cast(ext.extentOne).distance
        except Exception:
            dt = None
    bb = body.boundingBox if body else None
    box = ((bb.maxPoint.y - bb.minPoint.y), (bb.maxPoint.x - bb.minPoint.x), (bb.maxPoint.z - bb.minPoint.z)) \
        if bb else (0.0, 0.0, 0.0)
    rows, vals = [], []
    for p, v in zip((dl, dw, dt), box):
        rows.append(p.expression if p else '%s mm' % _mm(v))
        vals.append(p.value if p else v)
    x = y = 0.0
    if occ is not None:
        try:
            t = occ.transform2.translation
            x, y = t.x, t.y
        except Exception:
            pass
    try:
        x0, y0 = bb.minPoint.x, bb.minPoint.y           # the body's own corner (normally at its origin)
    except Exception:
        x0 = y0 = 0.0
    return {'key': comp.name, 'name': body.name if body else comp.name, 'occ': occ, 'comp': comp, 'body': body,
            'params': [dl, dw, dt], 'dims': bool(dl and dw), 'rows': rows, 'vals': vals,
            'x': x + x0, 'y': y + y0}


def read_stock(parent):
    """A Sheet stock occurrence -> {'occ', 'comp', 'base', 'single', 'item', 'pieces'}: pieces in name order
    (no1, no2 ... no10). A stock made before 15 Dec 2026 has no item: everything is read from its components."""
    comp = parent.component
    item = stock_item(comp)
    base = ''
    if item:
        try:
            base = item.customNamedValues.value('name') or ''
        except Exception:
            base = ''
    base = base or stock_base(comp.name)
    kids = [comp.occurrences.item(i) for i in range(comp.occurrences.count)]
    single = not kids and any(b.isSolid for b in comp.bRepBodies)
    if single:                                  # NM Lay Flat's one start sheet of before 13 Dec 2026
        pieces = [_piece_read(comp, None)]
        pieces[0]['key'] = pieces[0]['name']
        base = clean_name(comp.name)
    else:
        pieces = sorted((_piece_read(o.component, o) for o in kids), key=lambda p: _natural(p['key']))
    return {'occ': parent, 'comp': comp, 'base': base, 'single': single, 'item': item, 'pieces': pieces}


def flats_using(pieces):
    """{piece key: [names of the Lay Flats that start on it]} (their dependencies 'stock', 'stock2' ...)."""
    keys = {}
    for p in pieces:
        if p['body'] is not None:
            keys[(p['comp'].name, p['body'].name)] = p['key']
    out = {}
    for comp in nm.design().allComponents:
        for cf in comp.features.customFeatures:
            try:
                if cf.definition.id != FLAT_ID:
                    continue
                bodies = stock_bodies(cf)
            except Exception:
                continue
            for b in bodies:
                try:
                    nat = b.nativeObject or b
                    k = keys.get((nat.parentComponent.name, nat.name))
                except Exception:
                    k = None
                if k and cf.name not in out.setdefault(k, []):
                    out[k].append(cf.name)
    return out


def taken_elsewhere(st):
    """Names in the design outside this stock: piece names (numbering) and component names (renaming)."""
    own = set(p['key'] for p in st['pieces']) | set(p['name'] for p in st['pieces']) | {st['comp'].name}
    names = set(taken_names())
    try:
        names |= set(c.name for c in nm.design().allComponents)
    except Exception:
        pass
    return names - own


def overlap_notes(st, plan, ev):
    """Pieces that would lie on top of each other (seen from the top) after a size change: a note to move one."""
    boxes = []
    for p in st['pieces']:
        if p['key'] in plan['delete']:
            continue
        L, W = p['vals'][0], p['vals'][1]
        for k, c, e in plan['resize']:
            if k == p['key'] and c < 2:
                try:
                    if c == 0:
                        L = ev(e)
                    else:
                        W = ev(e)
                except Exception:
                    pass
        boxes.append((piece_label(st['base'], p['key']), p['x'], p['y'], W, L))
    out = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i], boxes[j]
            if a[1] < b[1] + b[3] - EPS and b[1] < a[1] + a[3] - EPS and a[2] < b[2] + b[4] - EPS and \
                    b[2] < a[2] + a[4] - EPS:
                out.append('Piece %s then lies on %s: move one of them afterwards (Move/Copy).' % (a[0], b[0]))
    return out


def apply_stock_edit(parent, name, rows):
    """OK in the edit dialog: the stock in occurrence parent made to match rows ([[L, W, T, key]], key '' = new).
    Sizes change in place (the sketch dimensions and the extrude distance: same bodies, same components, so a Lay
    Flat on them keeps its reference and nests again); new rows become new pieces after the others; deleted rows
    delete their piece; a new name renames the stock and its pieces. Nothing is changed when the plan has errors
    (a piece a Lay Flat starts on cannot be deleted). Returns the plan."""
    des = nm.design()
    um = des.unitsManager
    ev = lambda x: size_cm(x, um)
    st = read_stock(parent)
    rows = [[with_unit(x) for x in r[:3]] + list(r[3:4] or ['']) for r in rows]
    sizes, bad = read_rows([r[:3] for r in rows], ev)
    if bad:
        raise ValueError('\n'.join(bad))
    used = flats_using(st['pieces'])
    plan = plan_stock_edit(st['pieces'], rows, st['base'], clean_name(name) or st['base'], used,
                           taken_elsewhere(st), ev, st['single'])
    if plan['errors']:
        return plan
    tl = des.timeline
    if des.designType == adsk.fusion.DesignTypes.ParametricDesignType and tl.markerPosition < tl.count:
        tl.moveToEnd()                          # new pieces go at the end, after what uses the old ones
    by = {p['key']: p for p in st['pieces']}
    params, values = [], []
    for k, c, e in plan['resize']:
        p = by[k]['params'][c]
        if p is None:
            raise RuntimeError('piece %s: no parameter for its %s' % (k, ('length', 'width', 'thickness')[c]))
        params.append(p)
        values.append(adsk.core.ValueInput.createByString(e))
    if params:
        try:                                    # one recompute for all of them
            des.modifyParameters(params, values)
        except Exception:
            for p, e in zip(params, [e for _, _, e in plan['resize']]):
                p.expression = e
    for k in plan['delete']:
        o = by[k]['occ']
        if o is not None:
            o.deleteMe()
    if plan['rename']:
        _name_comp(st['comp'], '%s %s' % (STOCK_COMP, plan['base']))
        for k, new in plan['names'].items():
            p = by[k]
            if new != k:
                _name_comp(p['comp'], new)
                if p['body'] is not None and p['body'].name == k:
                    p['body'].name = new
    kept = [by[k] for k in plan['names']]
    if plan['add']:
        widths = []
        for p in kept:
            w = p['vals'][1]
            for k, c, e in plan['resize']:
                if k == p['key'] and c == 1:
                    w = ev(e)
            widths.append(w)
        x0, y0 = free_spot([(p['x'], p['y']) for p in kept], widths)
        if not kept and st['pieces']:
            x0, y0 = st['pieces'][0]['x'], st['pieces'][0]['y']
        add_sizes = [tuple(ev(e) for e in r) for r in plan['add']]
        natives = []
        for r, s, pn, (x, y) in zip(plan['add'], add_sizes, plan['add_names'], row_layout(add_sizes, x0, y0)):
            natives.append(_add_piece(parent, r, s, pn, x, y)[0])
        _style_sheets(natives)
    if not st['single']:
        try:                                    # the rows as they are now (old stocks get their item here)
            now = read_stock(parent)
            stock_record(st['comp'], plan['base'], [[p['rows'], p['key']] for p in now['pieces']])
        except Exception:
            nm.log('sheet stock edit: rows not stored:\n' + traceback.format_exc())
    nm.log('sheet stock edit %s: %s' % (plan['base'], edit_summary(plan, st['base'])))
    return plan


def _picked_thick():
    """The thickness most of the selected boards have (selected before NM Sheet Stock), or None."""
    ts = []
    try:
        for i in range(nm.ui.activeSelections.count):
            e = nm.ui.activeSelections.item(i).entity
            if isinstance(e, adsk.fusion.BRepBody) and e.isSolid:
                t = board_thick(e)
                if t:
                    ts.append(round(t * 10, 1))
    except Exception:
        return None
    return max(set(ts), key=ts.count) / 10 if ts else None


# the dialog: Name, Number of pieces, Standard size, the table (row 0 = the heading), the summary
_SEQ = [0]                                      # table input ids are never used twice (a deleted row's ids stay taken)
_EDIT = {}                                      # the dialog edits a stock: its occurrence, pieces, labels (else empty)
STOCK_TIPS = {
    'sname': 'The pieces are called <name>-no1, <name>-no2 ... (bodies, components, and so the CAM setups and '
             'G-code files of NM Sheet Setup). If pieces of this name are already in the design, the numbers go on.',
    'count': 'How many pieces. More rows copy the last row; fewer take rows off the end.',
    'quick': 'Puts a standard sheet size in the selected row (or the last row).',
    'pieces': 'One row per piece. Length runs front to back (Y, along the grain), width left to right (X), as on '
              'the machine. Type inches or mm: 16.5 in, 406 mm; a plain number is mm. Add / Copy / Delete work on '
              'the selected row (none selected: the last row).',
}


def _ev_um():
    um = nm.design().unitsManager
    return lambda x: size_cm(x, um)


def _table_rows(table):
    """[[length, width, thickness] expressions] from the table (row 0 is the heading). Editing a stock: each row
    also has its piece's key (its component name; '' = a new row), from the No. column."""
    out = []
    keys = _EDIT.get('keys')
    for r in range(1, table.rowCount):
        row = [table.getInputAtPosition(r, c).expression for c in (1, 2, 3)]
        if keys is not None:
            row.append(keys.get(table.getInputAtPosition(r, 0).value, ''))
        out.append(row)
    return out


def _row_label(i, r):
    """The No. column: the row number; editing a stock: the piece ('no3') or 'new'."""
    if len(r) > 3:
        return _EDIT.get('labels', {}).get(r[3], 'new') if r[3] else 'new'
    return str(i + 1)


def _fresh(new, old, iid, at):
    """Editing a stock: rows that Add / Copy / Number of pieces just made are new pieces (the copy of a row is not
    that row's piece)."""
    if not _EDIT:
        return new
    new = [list(r) for r in new]
    if iid in ('padd', 'pcopy') and at is not None and len(new) > len(old):
        new[at] = new[at][:3] + ['']
    elif iid == 'count':
        for i in range(len(old), len(new)):
            new[i] = new[i][:3] + ['']
    return new


def _add_row(table, r):
    """A table row: No. (read only) | Length | Width | Thickness."""
    ti = table.commandInputs
    k = _SEQ[0] = _SEQ[0] + 1
    row = table.rowCount
    no = ti.addStringValueInput('pno%d' % k, 'No.', str(row))
    no.isReadOnly = True
    table.addCommandInput(no, row, 0)
    for c, (pre, lab) in enumerate((('pl', 'Length'), ('pw', 'Width'), ('pt', 'Thickness')), 1):
        try:
            v = ti.addValueInput('%s%d' % (pre, k), lab, 'mm', VI(r[c - 1]))
        except Exception:
            v = ti.addValueInput('%s%d' % (pre, k), lab, 'mm', VI('0 mm'))
        table.addCommandInput(v, row, c)


def _write_rows(table, rows, sel=None):
    """The table made to show rows (rows added / taken off at the end, then every value set), sel selected."""
    while table.rowCount - 1 > len(rows):
        table.deleteRow(table.rowCount - 1)
    while table.rowCount - 1 < len(rows):
        _add_row(table, rows[table.rowCount - 1])
    for i, r in enumerate(rows):
        no = table.getInputAtPosition(i + 1, 0)
        lab = _row_label(i, r)
        if no.value != lab:
            no.value = lab
        for c in (1, 2, 3):
            v = table.getInputAtPosition(i + 1, c)
            if v.expression != r[c - 1]:
                v.expression = r[c - 1]
    if sel is not None:
        try:
            table.selectedRow = sel + 1
        except Exception:
            pass


def _stock_state(inputs):
    """(name, rows, sizes, problems) as the dialog has them now."""
    name = clean_name(inputs.itemById('sname').value)
    rows = [[with_unit(x) for x in r[:3]] + list(r[3:]) for r in _table_rows(inputs.itemById('pieces'))]
    ev = _ev_um()
    sizes, bad = read_rows([r[:3] for r in rows], ev)
    if not name:
        bad.insert(0, 'Type a name for the pieces.')
    if _EDIT and not bad:                       # editing: what OK will do, and what it refuses
        st = _EDIT['stock']
        plan = plan_stock_edit(st['pieces'], rows, st['base'], name, _EDIT['used'], _EDIT['others'], ev,
                               st['single'])
        plan['notes'] += overlap_notes(st, plan, ev)
        _EDIT['plan'] = plan
        bad += plan['errors']
    return name, rows, sizes, bad


def _stock_info(inputs):
    """The live line under the table: what will be made, and the names (or what is wrong)."""
    name, rows, sizes, bad = _stock_state(inputs)
    if bad:
        html = '<b>To fix:</b><br>' + '<br>'.join(bad[:4]) + ('<br>...' if len(bad) > 4 else '')
    elif _EDIT:
        plan = _EDIT['plan']
        html = '<b>%s</b><br>%s' % (stock_summary(sizes), edit_summary(plan, _EDIT['stock']['base']))
        if plan['notes']:
            html += '<br>' + '<br>'.join(plan['notes'][:3])
    else:
        ns = piece_names(name, len(rows), taken_names())
        html = '<b>%s</b><br>Names: %s' % (stock_summary(sizes), ns[0] if len(ns) == 1 else '%s ... %s' % (
            ns[0], ns[-1].rsplit('-', 1)[-1]))
        if not ns[0].endswith('-no1'):
            html += ' (the lower numbers are already in the design)'
    _text(inputs.itemById('sinfo'), html)
    return bad


def _selected_stock():
    """The Sheet stock occurrence of what is selected (its timeline item, the stock, a piece or its body), or None."""
    try:
        for i in range(nm.ui.activeSelections.count):
            occ = stock_parent(nm.ui.activeSelections.item(i).entity)
            if occ is not None:
                return occ
    except Exception:
        nm.log('sheet stock: selection not read:\n' + traceback.format_exc())
    return None


def _start_edit(parent):
    """The dialog's edit state for the Sheet stock occurrence parent. Returns (name, rows with keys)."""
    st = read_stock(parent)
    labels, keys = {}, {}
    for p in st['pieces']:
        lab = piece_label(st['base'], p['key'])
        if lab in keys or lab == 'new':
            lab = p['key']
        labels[p['key']], keys[lab] = lab, p['key']
    _EDIT.clear()
    _EDIT.update({'parent': parent, 'stock': st, 'labels': labels, 'keys': keys, 'used': flats_using(st['pieces']),
                  'others': taken_elsewhere(st), 'plan': None})
    return st['base'], [p['rows'] + [p['key']] for p in st['pieces']]


class StockCreated(adsk.core.CommandCreatedEventHandler):
    """NM Sheet Stock (edit=False): new pieces; with a Sheet stock selected it edits that stock instead.
    Edit NM Sheet Stock (edit=True: double-click the timeline item, or the right-click menu): edits it."""
    def __init__(self, edit=False):
        super().__init__()
        self.edit = edit

    def notify(self, args):
        try:
            _EDIT.clear()
            cmd = args.command
            cmd.isExecutedWhenPreEmpted = False
            cmd.setDialogInitialSize(460, 520)
            inputs = cmd.commandInputs
            parent = _selected_stock()
            if self.edit and parent is None:
                nm.ui.messageBox('Select a Sheet stock (or one of its pieces) first.', STOCK_EDIT_NAME)
                return
            if parent is not None:
                name, rows = _start_edit(parent)
                if not self.edit:               # NM Sheet Stock clicked with a stock selected: its title says Edit
                    try:
                        cmd.parentCommandDefinition.name = STOCK_EDIT_NAME
                    except Exception:
                        pass
                h = StockDestroy(not self.edit)
                cmd.destroy.add(h)
                nm.handlers.append(h)
            else:
                last = load_stock_last()
                t = _picked_thick()
                th = '%s mm' % _mm(t) if t else '12 mm'
                if last:
                    name, rows = last['name'], last['rows']
                    if t:                               # boards picked first: the pieces get their thickness
                        rows = [[r[0], r[1], th] for r in rows]
                else:
                    o = load_last()                     # first time: one sheet of the Lay Flat sheet size
                    name, rows = default_name(), [[o['sl'], o['sw'], th]]
            if _EDIT:
                st = _EDIT['stock']
                inputs.addTextBoxCommandInput('editing', '', '<b>Editing %s</b> (%d piece%s). Change a size, Add or '
                                              'Copy a row for a new piece, Delete a row to delete its piece.' % (
                                                  st['comp'].name, len(st['pieces']),
                                                  '' if len(st['pieces']) == 1 else 's'), 2, True)
            inputs.addStringValueInput('sname', 'Name', name)
            inputs.addIntegerSpinnerCommandInput('count', 'Number of pieces', 1, PIECE_MAX, 1, len(rows))
            dd = inputs.addDropDownCommandInput('quick', 'Standard size', adsk.core.DropDownStyles.TextListDropDownStyle)
            dd.listItems.add(QUICK_PICK, True)
            for x in SHEETS[:CUSTOM]:
                dd.listItems.add(x[0], False)
            table = inputs.addTableCommandInput('pieces', 'Pieces', 4, '2:5:5:4')
            table.maximumVisibleRows = 10
            table.minimumVisibleRows = 3
            ti = table.commandInputs
            for c, h in enumerate(('No.', 'Length (Y)', 'Width (X)', 'Thick')):
                hd = ti.addStringValueInput('phead%d' % c, h, h)
                hd.isReadOnly = True
                table.addCommandInput(hd, 0, c)
            for bid, lab in (('padd', 'Add'), ('pcopy', 'Copy'), ('pdel', 'Delete')):
                table.addToolbarCommandInput(ti.addBoolValueInput(bid, lab, False, '', False))
            _write_rows(table, rows)
            inputs.addTextBoxCommandInput('sinfo', '', '', 4 if _EDIT else 3, True)
            if _EDIT:
                inputs.addTextBoxCommandInput('note', '', 'Sizes change in place: a Lay Flat on these pieces keeps '
                                              'them and nests again. A piece a Lay Flat starts on cannot be '
                                              'deleted. New pieces go after the others.', 3, True)
                if _EDIT['stock']['single']:
                    inputs.itemById('sname').isReadOnly = True
            else:
                inputs.addTextBoxCommandInput('note', '', 'Each piece becomes a body behind the model, lying as on the '
                                              'machine (XY0 = its front-left corner). Pick them (or their component) '
                                              'as "Start on my pieces" in NM Lay Flat. Draw what is already used on a '
                                              'piece (sketch on its top, Extrude > Cut) before you run Lay Flat.', 3, True)
            for k, tip in STOCK_TIPS.items():
                inputs.itemById(k).tooltip = tip
            _stock_info(inputs)
            for ev, h in ((cmd.execute, StockExecute()), (cmd.inputChanged, StockChanged()),
                          (cmd.validateInputs, StockValidate())):
                ev.add(h)
                nm.handlers.append(h)
        except Exception:
            nm.ui.messageBox('NM Sheet Stock failed:\n' + traceback.format_exc())


class StockChanged(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        try:
            inputs = args.input.parentCommand.commandInputs
            iid = args.input.id
            table, count = inputs.itemById('pieces'), inputs.itemById('count')
            rows = _table_rows(table)
            sel = table.selectedRow - 1 if table.selectedRow > 0 else None
            new = None
            if iid == 'count' and count.value != len(rows):
                new, at = resize_rows(rows, count.value), None
            elif iid == 'padd':
                new, at = rows_add(rows)
            elif iid == 'pcopy':
                new, at = rows_copy(rows, sel)
            elif iid == 'pdel':
                new, at = rows_delete(rows, sel)
            elif iid == 'quick':
                i = args.input.selectedItem.index
                if i > 0:
                    k = sel if sel is not None else len(rows) - 1
                    new, at = [list(r) for r in rows], k
                    new[k][0], new[k][1] = SHEETS[i - 1][1], SHEETS[i - 1][2]
                    args.input.listItems.item(0).isSelected = True     # ready for the next row
            if new is not None:
                new = _fresh(new, rows, iid, at)
                _write_rows(table, new, at)
                if count.value != len(new):
                    count.value = len(new)
            _stock_info(inputs)
        except Exception:
            nm.log('sheet stock dialog:\n' + traceback.format_exc())


class StockValidate(adsk.core.ValidateInputsEventHandler):
    def notify(self, args):
        try:
            if args.inputs.itemById('pieces') is None:
                return
            args.areInputsValid = not _stock_state(args.inputs)[3]
        except Exception:
            pass


class StockExecute(adsk.core.CommandEventHandler):
    def notify(self, args):
        try:
            inputs = args.command.commandInputs
            name, rows, sizes, bad = _stock_state(inputs)
            if bad:
                nm.ui.messageBox('\n'.join(bad), STOCK_EDIT_NAME if _EDIT else 'NM Sheet Stock')
                return
            if _EDIT:
                plan = apply_stock_edit(_EDIT['parent'], name, rows)
                if plan['errors']:              # the design changed while the dialog was open
                    nm.ui.messageBox('\n'.join(plan['errors']), STOCK_EDIT_NAME)
                return
            save_stock_last(name, rows)
            make_pieces(name, rows)
        except Exception:
            nm.log('sheet stock failed:\n' + traceback.format_exc())
            nm.ui.messageBox('NM Sheet Stock failed:\n' + traceback.format_exc())


class StockDestroy(adsk.core.CommandEventHandler):
    """The edit dialog closed: the edit state goes, NM Sheet Stock gets its own name back."""
    def __init__(self, rename_back):
        super().__init__()
        self.rename_back = rename_back

    def notify(self, args):
        _EDIT.clear()
        if self.rename_back:
            try:
                args.command.parentCommandDefinition.name = 'NM Sheet Stock'
            except Exception:
                pass


class StockCompute(adsk.fusion.CustomFeatureEventHandler):
    def notify(self, args):
        pass                                    # nothing to compute: the item only holds the stock's rows


class StockMenu(adsk.core.MarkingMenuEventHandler):
    """Right-click on a Sheet stock, a piece or its body: "Edit NM Sheet Stock" in the menu."""
    def notify(self, args):
        try:
            want = False
            for e in args.selectedEntities:
                if in_stock(e):
                    want = True
                    break
            ctl = args.linearMarkingMenu.controls
            have = ctl.itemById(STOCK_EDIT_ID)
            if want and not have:
                d = nm.ui.commandDefinitions.itemById(STOCK_EDIT_ID)
                if d:
                    ctl.addSeparator()
                    ctl.addCommand(d)
            elif have:
                have.isVisible = want
        except Exception:
            nm.log('sheet stock menu:\n' + traceback.format_exc())


def register(mod):
    global nm, definition
    nm = mod
    unregister(mod)                             # a button left on a deleted definition would be dead
    defs = nm.ui.commandDefinitions
    c = defs.addButtonDefinition(CMD_ID, 'NM Lay Flat',
                                 'A copy of the picked boards laid flat (inside face up) in a new component, for CAM: '
                                 'in a row (longest edge along X), or nested on sheets lying as on the machine '
                                 '(width along X, length and grain front to back along Y; your own pieces and '
                                 'leftover pieces first). It follows size changes of the boards.',
                                 os.path.join(HERE, 'resources', 'create'))
    h = MakeCreated()
    c.commandCreated.add(h)
    nm.handlers.append(h)
    sc = defs.addButtonDefinition(STOCK_ID, 'NM Sheet Stock',
                                  'Your own pieces of sheet in one go: a name, how many, and the length / width / '
                                  'thickness of each (inches or mm; Copy repeats a row). They become <name>-no1, '
                                  '-no2 ... behind the model (width along X, length along Y). Cut away what is '
                                  'already used, then pick them in NM Lay Flat as "Start on my pieces": the boards '
                                  'are nested on them first.',
                                  os.path.join(HERE, 'resources', 'create'))
    h = StockCreated()
    sc.commandCreated.add(h)
    nm.handlers.append(h)
    se = defs.addButtonDefinition(STOCK_EDIT_ID, STOCK_EDIT_NAME,
                                  'Change the pieces of this Sheet stock: sizes (changed in place, a Lay Flat on them '
                                  'follows), new pieces, delete pieces no Lay Flat starts on, the name.',
                                  os.path.join(HERE, 'resources', 'edit'))
    h = StockCreated(edit=True)
    se.commandCreated.add(h)
    nm.handlers.append(h)
    global stock_definition
    stock_definition = adsk.fusion.CustomFeatureDefinition.create(STOCK_FEAT, 'NM Sheet Stock',
                                                                  os.path.join(HERE, 'resources', 'create'))
    stock_definition.editCommandId = STOCK_EDIT_ID
    h = StockCompute()
    stock_definition.customFeatureCompute.add(h)
    nm.handlers.append(h)
    try:                                        # right-click a Sheet stock or a piece: Edit NM Sheet Stock
        h = StockMenu()
        nm.ui.markingMenuDisplaying.add(h)
        nm.handlers.append(h)
        _menu.append(h)
    except Exception:
        nm.log('sheet stock: right-click menu not added:\n' + traceback.format_exc())
    e = defs.addButtonDefinition(EDIT_ID, 'Edit NM Lay Flat', '', os.path.join(HERE, 'resources', 'edit'))
    h = EditCreated()
    e.commandCreated.add(h)
    nm.handlers.append(h)
    definition = adsk.fusion.CustomFeatureDefinition.create(FLAT_ID, 'NM Lay Flat', os.path.join(HERE, 'resources', 'joint'))
    definition.editCommandId = EDIT_ID
    h = Compute()
    definition.customFeatureCompute.add(h)
    nm.handlers.append(h)
    panel = nm.ui.allToolbarPanels.itemById(PANEL_ID)
    if panel:
        panel.controls.addCommand(c, 'nmjDrawer', True) if panel.controls.itemById('nmjDrawer') else panel.controls.addCommand(c)
        panel.controls.addCommand(sc, CMD_ID, True)
    try:                                        # the live line after typing stops (no event: it follows every key)
        try:
            nm.app.unregisterCustomEvent(LIVE_EVENT)
        except Exception:
            pass
        ev = nm.app.registerCustomEvent(LIVE_EVENT)
        h = LiveLater()
        ev.add(h)
        nm.handlers.append(h)
        _live['ok'] = True
    except Exception:
        nm.log('lay flat live line event:\n' + traceback.format_exc())


def unregister(mod):
    ui = mod.ui
    panel = ui.allToolbarPanels.itemById(PANEL_ID)
    for cid in (STOCK_ID, CMD_ID):
        if panel and panel.controls.itemById(cid):
            panel.controls.itemById(cid).deleteMe()
    while _menu:                                # the right-click menu handler
        try:
            ui.markingMenuDisplaying.remove(_menu.pop())
        except Exception:
            pass
    for cid in (CMD_ID, STOCK_ID, EDIT_ID, STOCK_EDIT_ID):
        d = ui.commandDefinitions.itemById(cid)
        if d:
            d.deleteMe()
    try:
        t = _live.pop('timer', None)
        if t:
            t.cancel()
        if _live.pop('ok', None):
            mod.app.unregisterCustomEvent(LIVE_EVENT)
    except Exception:
        pass
