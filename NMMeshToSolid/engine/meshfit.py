"""meshfit: turn a CAD-made triangle mesh (STL/OBJ/3MF) into a plan of TRUE geometry
(lines, arcs, circles, levels) with design-intent sizes, for a parametric rebuild in Fusion.

Version 1 handles 2.5D parts (everything a CNC router makes from a board): walls parallel
to one axis (Z = thickness), flat floors/tops. Faces that are neither are reported.

Key idea (see reports/Mesh to editable solid in Fusion.md): fit to mesh VERTICES only.
A CAD exporter puts vertices on the true surface; points along the flat triangles are inside it.

Run:  ~/.venvs/meshfit/bin/python meshfit.py part.stl [--units mm|inch] [--tol 0.005]
Out:  part.plan.json (for fusion_build.py) and a table on screen.
"""
import argparse, json, math, os, sys
import numpy as np
import trimesh
import curves
from curves import segment as segment_curves, ent_points, poly_dist
from scipy.optimize import least_squares
from scipy.spatial import cKDTree

IN = 25.4
ANG_TOL = math.radians(0.5)          # normal classification
MM_GRIDS = [10, 5, 1, 0.5, 0.1, 0.05, 0.01]
INCH_GRIDS = [IN / d for d in (1, 2, 4, 8, 16, 32, 64)]
INCH_NAMES = {1: '"', 2: '/2"', 4: '/4"', 8: '/8"', 16: '/16"', 32: '/32"', 64: '/64"'}


# ---------------------------------------------------------------- frame
def principal_frame(mesh):
    """Z = normal of the largest flat area, X = largest flat area square to it."""
    n, a = mesh.face_normals, mesh.area_faces
    clusters = []                                   # [dir, area]
    for i in np.argsort(-a):
        for c in clusters:
            if abs(np.dot(c[0], n[i])) > math.cos(ANG_TOL):
                c[1] += a[i]; break
        else:
            clusters.append([n[i].copy(), a[i]])
        if len(clusters) > 400:
            break
    clusters.sort(key=lambda c: -c[1])
    z = clusters[0][0]
    x = None
    for d, _ in clusters[1:]:
        if abs(np.dot(d, z)) < math.sin(ANG_TOL):
            x = d - np.dot(d, z) * z; x /= np.linalg.norm(x); break
    if x is None:                                    # no flat side wall: any perpendicular
        x = np.cross(z, [1, 0, 0] if abs(z[0]) < 0.9 else [0, 1, 0]); x /= np.linalg.norm(x)
    y = np.cross(z, x)
    R = np.vstack([x, y, z])                         # rows = new axes
    v = mesh.vertices @ R.T
    origin = v.min(axis=0)
    return R, origin


# ---------------------------------------------------------------- circle fit
def fit_circle(P):
    """Kasa start, then geometric least squares. Returns centre, r, max |residual|."""
    x, y = P[:, 0], P[:, 1]
    A = np.c_[2 * x, 2 * y, np.ones(len(P))]
    b = x * x + y * y
    cx, cy, c = np.linalg.lstsq(A, b, rcond=None)[0]
    r0 = math.sqrt(max(c + cx * cx + cy * cy, 1e-12))
    f = lambda p: np.hypot(x - p[0], y - p[1]) - p[2]
    sol = least_squares(f, [cx, cy, r0], xtol=1e-15, ftol=1e-15, gtol=1e-15)
    cx, cy, r = sol.x
    return np.array([cx, cy]), abs(r), float(np.max(np.abs(f(sol.x))))


# ---------------------------------------------------------------- loops
def clean_loop(P, eps):
    keep = [P[0]]
    for p in P[1:]:
        if np.linalg.norm(p - keep[-1]) > eps:
            keep.append(p)
    if len(keep) > 1 and np.linalg.norm(keep[0] - keep[-1]) <= eps:
        keep.pop()
    P = np.array(keep)
    changed = True
    while changed and len(P) > 3:                    # drop points on straight runs
        changed = False
        n = len(P)
        for i in range(n):
            a, b = P[i] - P[i - 1], P[(i + 1) % n] - P[i]
            la, lb = np.linalg.norm(a), np.linalg.norm(b)
            if abs(a[0] * b[1] - a[1] * b[0]) / (la * lb) < 1e-6 and np.dot(a, b) > 0:
                P = np.delete(P, i, axis=0); changed = True; break
    return P


def signed_area(P):
    x, y = P[:, 0], P[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def segment_loop(P, max_turn=math.radians(50), len_rel=0.02, turn_tol=math.radians(0.5)):
    """Split a closed polyline (vertices on the true curve) into lines and arcs.
    An arc = run of >= 2 chords with equal length and equal turn (how CAD tessellates)."""
    n = len(P)
    E = np.roll(P, -1, axis=0) - P                   # chord i: P[i] -> P[i+1]
    L = np.linalg.norm(E, axis=1)
    H = np.arctan2(E[:, 1], E[:, 0])
    T = np.array([wrap(H[i] - H[i - 1]) for i in range(n)])   # turn at vertex i

    def same(i, j):                                  # chords i and j=i+1 belong to one arc
        t = T[j % n]
        return (abs(L[i % n] - L[j % n]) <= len_rel * max(L[i % n], L[j % n])
                and 1e-6 < abs(t) <= max_turn)

    def same_run(i, j, t0):
        return same(i, j) and abs(T[j % n] - t0) <= max(turn_tol, 0.03 * abs(t0))

    # full circle?
    if all(same_run(i, i + 1, T[1]) for i in range(n)):
        c, r, res = fit_circle(P)
        return [{"type": "circle", "c": c, "r": r, "res": res, "n": n}]
    # start at a break so runs don't wrap
    start = next(i for i in range(n) if not same_run(i - 1, i, T[i % n]))
    ents, i = [], 0
    while i < n:
        k = (start + i) % n
        j = i
        t0 = T[(k + 1) % n]
        while j + 1 < n and same_run(start + j, start + j + 1, t0):
            j += 1
        if j > i:                                    # chords i..j form an arc
            idx = [(start + m) % n for m in range(i, j + 2)]
            Q = P[idx]
            c, r, res = fit_circle(Q)
            ents.append({"type": "arc", "c": c, "r": r, "res": res, "p0": Q[0], "p1": Q[-1],
                         "ccw": bool(t0 > 0), "n": len(idx) - 1})
            i = j + 1
        else:
            ents.append({"type": "line", "p0": P[k], "p1": P[(k + 1) % n]})
            i += 1
    # merge collinear neighbouring lines (collinear points were removed already, so rare)
    return ents


# ---------------------------------------------------------------- snapping
def snap(v, tol, system):
    """Nicest round value within tol. Coarse mm grids (10..0.5) and inch fractions (1..1/64")
    compete by grid size, the design system wins a tie; fine mm grids (0.1..0.01) come last."""
    coarse = [(g, "mm") for g in MM_GRIDS if g >= 0.5] + [(g, "inch") for g in INCH_GRIDS]
    coarse.sort(key=lambda x: (-x[0], x[1] != system))
    fine = [(g, "mm") for g in MM_GRIDS if g < 0.5]
    for g, sysname in coarse + fine:
        s = round(v / g) * g
        if abs(s - v) <= tol:
            return s, sysname, g
    return v, None, None


def nice_label(v):
    """'6.35 mm = 1/4"' style label."""
    s = f"{v:.3f}".rstrip("0").rstrip(".") + " mm"
    for d in (1, 2, 4, 8, 16, 32, 64):
        k = v / IN * d
        if abs(k - round(k)) < 1e-6 and round(k) != 0:
            k = int(round(k)); w, f = divmod(k, d)
            g = math.gcd(f, d) if f else 1
            frac = (f"{w}-" if w and f else (f"{w}" if w else "")) + (f"{f//g}/{d//g}" if f else "")
            return s + f' = {frac}"'
    return s


def choose_system(values, tol):
    mm = sum(1 for v in values if abs(v) > tol and snap(v, tol, "mm")[1] == "mm" and snap(v, tol, "mm")[2] >= 0.5)
    inch = sum(1 for v in values if abs(v) > tol and snap(v, tol, "inch")[1] == "inch" and snap(v, tol, "inch")[2] >= IN / 32 - 1e-9)
    return ("inch" if inch > mm else "mm"), mm, inch


# ---------------------------------------------------------------- geometry helpers
def line_line(p0, d0, p1, d1):
    A = np.array([d0, -d1]).T
    if abs(np.linalg.det(A)) < 1e-12:
        return None
    t = np.linalg.solve(A, p1 - p0)
    return p0 + t[0] * d0


def snap_entities(ents, tol, system, log):
    """Snap radii (as diameters), centres, axis-aligned line positions; rebuild the corners
    from the snapped curves (line-line intersection, tangent points)."""
    for e in ents:
        if e.get("corner_next"):
            c = e["corner_next"]
            for k in ("d1", "d2"):
                v = snap(c[k], tol, system)[0]; log.append((f"corner chamfer", c[k], v, 0.0)); c[k] = v
        if e["type"] == "conic":
            for step in (0.05, 0.01, 0.001):
                rs = round(e["rho"] / step) * step
                if abs(rs - e["rho"]) < 0.004:
                    log.append(("conic rho", e["rho"], rs, e["res"])); e["rho"] = rs
                    e["pts"] = curves.conic_points(e); break
            continue
        if e["type"] == "spline":
            continue
        if e["type"] in ("arc", "circle"):
            d, s, g = snap(2 * e["r"], max(tol, 3 * e["res"]), system)
            log.append(("diameter" if e["type"] == "circle" else "radius",
                        2 * e["r"] if e["type"] == "circle" else e["r"],
                        d if e["type"] == "circle" else d / 2, e["res"]))
            e["r"] = d / 2
            e["c"] = np.array([snap(c, max(tol, 3 * e["res"]), system)[0] for c in e["c"]])
        else:
            d = e["p1"] - e["p0"]
            e["dir"] = d / np.linalg.norm(d)
            e["pt"] = e["p0"].copy()
            if abs(e["dir"][1]) < 1e-6:              # horizontal
                e["dir"] = np.array([math.copysign(1, e["dir"][0]), 0.0])
                e["pt"][1] = snap(e["pt"][1], tol, system)[0]
            elif abs(e["dir"][0]) < 1e-6:            # vertical
                e["dir"] = np.array([0.0, math.copysign(1, e["dir"][1])])
                e["pt"][0] = snap(e["pt"][0], tol, system)[0]
    if len(ents) == 1:
        return ents
    n = len(ents)
    for i in range(n):                               # junction between ents[i] and ents[i+1]
        a, b = ents[i], ents[(i + 1) % n]
        old = a["p1"]
        if a["type"] in ("conic", "spline") or b["type"] in ("conic", "spline"):
            p = old
            ln = a if a["type"] == "line" else b if b["type"] == "line" else None
            cn = b if ln is a else a
            if ln is not None and cn["type"] == "conic":     # end of the conic onto the snapped line
                p = ln["pt"] + np.dot(old - ln["pt"], ln["dir"]) * ln["dir"]
                if cn is a:
                    a["p1"] = p
                else:
                    b["p0"] = p
                curves.conic_rebuild(cn, keep_rho=True)
        elif a["type"] == "line" and b["type"] == "line":
            p = line_line(a["pt"], a["dir"], b["pt"], b["dir"])
        elif a["type"] == "line" or b["type"] == "line":
            ln, ar = (a, b) if a["type"] == "line" else (b, a)
            foot = ln["pt"] + np.dot(ar["c"] - ln["pt"], ln["dir"]) * ln["dir"]
            dist = np.linalg.norm(ar["c"] - foot)
            if abs(dist - ar["r"]) <= 3 * tol:       # tangent
                p = foot
                a["tan_next"] = True
            else:                                    # intersection nearest the old corner
                h = math.sqrt(max(ar["r"] ** 2 - dist ** 2, 0))
                cands = [foot + h * ln["dir"], foot - h * ln["dir"]]
                p = min(cands, key=lambda q: np.linalg.norm(q - old))
        else:                                        # arc-arc: point on the centre line or intersection
            c0, c1, r0, r1 = a["c"], b["c"], a["r"], b["r"]
            dvec = c1 - c0; dd = np.linalg.norm(dvec)
            if dd < 1e-9:
                p = old
            else:
                u = dvec / dd
                if abs(dd - (r0 + r1)) < 3 * tol or abs(dd - abs(r0 - r1)) < 3 * tol:
                    p = c0 + u * r0 * (1 if abs(dd - (r0 + r1)) < 3 * tol or r0 > r1 else -1)
                    a["tan_next"] = True
                else:
                    x = (dd * dd + r0 * r0 - r1 * r1) / (2 * dd)
                    h = math.sqrt(max(r0 * r0 - x * x, 0)); perp = np.array([-u[1], u[0]])
                    p = min([c0 + x * u + h * perp, c0 + x * u - h * perp], key=lambda q: np.linalg.norm(q - old))
        if p is None:
            p = old
        a["p1"] = p; b["p0"] = p
    return ents


def discretize(ents, seg_len=0.2):
    if len(ents) == 1 and ents[0]["type"] == "circle":
        e = ents[0]
        k = max(64, int(2 * math.pi * e["r"] / seg_len))
        t = np.linspace(0, 2 * math.pi, k, endpoint=False)
        return np.c_[e["c"][0] + e["r"] * np.cos(t), e["c"][1] + e["r"] * np.sin(t)]
    pts = [ent_points(e, seg_len)[:-1] for e in ents]
    return np.vstack(pts)


def point_in_poly(pt, P):
    x, y = pt; inside = False
    xs, ys = P[:, 0], P[:, 1]
    for i in range(len(P)):
        x0, y0, x1, y1 = xs[i - 1], ys[i - 1], xs[i], ys[i]
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
            inside = not inside
    return inside


# ---------------------------------------------------------------- v2: clean section height
def clean_z(V, z0, z1):
    """Middle of the longest Z interval inside the band that holds no vertex at all:
    there the section only crosses straight walls (no chamfers, fillets or side holes)."""
    z = np.unique(np.round(V[(V[:, 2] > z0 + 1e-6) & (V[:, 2] < z1 - 1e-6), 2], 6))
    pts = np.r_[z0, z, z1]
    k = int(np.argmax(np.diff(pts)))
    return float((pts[k] + pts[k + 1]) / 2)


# ---------------------------------------------------------------- v2: edge chamfers / fillets
def ent_dist(e, P):
    """Distance of 2D points to the entity and a 0..1 position along it (nan = beyond the ends)."""
    if e["type"] == "line":
        a, b = e["p0"], e["p1"]; d = b - a; L = np.linalg.norm(d); u = d / L
        t = (P - a) @ u / L
        dist = np.abs((P - a) @ np.array([-u[1], u[0]]))
        return dist, np.where((t >= 0) & (t <= 1), t, np.nan)
    if e["type"] in ("conic", "spline"):
        return poly_dist(e["pts"], P)
    rel = P - e["c"]
    dist = np.abs(np.hypot(rel[:, 0], rel[:, 1]) - e["r"])
    if e["type"] == "circle":
        return dist, (np.arctan2(rel[:, 1], rel[:, 0]) % (2 * math.pi)) / (2 * math.pi)
    a0 = math.atan2(*(e["p0"] - e["c"])[::-1]); a1 = math.atan2(*(e["p1"] - e["c"])[::-1])
    ang = np.arctan2(rel[:, 1], rel[:, 0])
    if e["ccw"]:
        sw = (a1 - a0) % (2 * math.pi); t = ((ang - a0) % (2 * math.pi)) / sw
    else:
        sw = (a0 - a1) % (2 * math.pi); t = ((a0 - ang) % (2 * math.pi)) / sw
    return dist, np.where(t <= 1, t, np.nan)


_SEC = {}


def sec_points(L, z, step=0.1):
    """Section at height z, densified along its segments (exact on flat faces)."""
    key = (id(L), round(z, 6))
    if key not in _SEC:
        s = L.section(plane_origin=[0, 0, z], plane_normal=[0, 0, 1])
        pts = []
        if s is not None:
            for P in s.discrete:
                P = P[:, :2]
                for p, q in zip(P[:-1], P[1:]):
                    k = max(1, int(np.linalg.norm(q - p) / step))
                    pts.append(p + np.outer(np.arange(k) / k, q - p))
        _SEC[key] = np.vstack(pts) if pts else np.zeros((0, 2))
    return _SEC[key]


def edge_treatments(L, E, z0, z1, tol, system, log):
    """For each profile entity: does its wall stop short of the band's bottom/top face?
    Wall = vertical triangles lying on the entity. Gap h -> edge treatment, measured from sections
    at 1/4 and 3/4 of h: inset d(s)/w is 1-s for a chamfer, 1-sqrt(1-(1-s)^2) for a fillet."""
    V = L.vertices; xy = V[:, :2]; z = V[:, 2]
    vert = np.abs(L.face_normals[:, 2]) < math.sin(ANG_TOL)
    for e in E:
        dist, t = ent_dist(e, xy)
        onv = (dist < 2e-3) & ~np.isnan(t)
        wall = vert & onv[L.faces].all(axis=1)
        if not wall.any():
            continue
        wz = z[L.faces[wall]]
        zw0, zw1 = float(wz.min()), float(wz.max())
        for side, zf, hgt in (("bot", z0, zw0 - z0), ("top", z1, z1 - zw1)):
            if hgt < 1e-3:
                continue
            ds = []
            for sfrac in (0.25, 0.75):
                zz = zf + sfrac * hgt if side == "bot" else zf - sfrac * hgt
                P = sec_points(L, zz)
                dd, tt = ent_dist(e, P)
                m = ~np.isnan(tt) & (dd < 2 * hgt + 1)
                if e["type"] != "circle":
                    m &= (tt > 0.15) & (tt < 0.85)
                ds.append(float(np.median(dd[m])) if m.sum() >= 3 else float("nan"))
            d25, d75 = ds
            if not (d25 > 0 and d75 >= 0):
                continue
            ratio = d25 / max(d75, 1e-9)
            if ratio < 5:                            # chamfer: d25 = .75 w, d75 = .25 w
                kind, w = "chamfer", d25 + d75
            else:                                    # fillet: d25 = .3386 r
                kind, w = "fillet", d25 / (1 - math.sqrt(1 - 0.75 ** 2))
            hs = snap(hgt, tol, system)[0]; ws = snap(w, max(tol, 0.01), system)[0]
            if abs(w - hgt) < 0.3 * hgt:
                ws = hs                                  # equal-distance (measurement skews near corners)
            log.append((f"{kind} {side} h", hgt, hs, 0.0))
            if abs(ws - hs) > 1e-9:
                log.append((f"{kind} {side} w", w, ws, 0.0))
            e[side] = {"kind": kind, "h": hs, "w": ws}


# ---------------------------------------------------------------- v2: holes along other axes
def side_cylinders(L, tol, system, log, min_faces=6):
    """Cylinders whose axis is NOT the main Z axis (cross holes, edge fillets along X/Y).
    Smooth creases (1..40 deg) between triangles run parallel to a cylinder's axis:
    cluster the crease directions, grow regions, fit a circle to the vertices along that axis."""
    adj, ang = L.face_adjacency, L.face_adjacency_angles
    Ev = L.face_adjacency_edges
    d = L.vertices[Ev[:, 1]] - L.vertices[Ev[:, 0]]
    d /= np.linalg.norm(d, axis=1)[:, None]
    d *= np.where(d[np.arange(len(d)), np.argmax(np.abs(d), axis=1)] < 0, -1, 1)[:, None]
    smooth = (ang > 1e-3) & (ang < math.radians(40)) & (np.abs(d[:, 2]) < math.cos(math.radians(1)))
    idx = np.where(smooth)[0]
    axes = []
    for i in idx:
        for a in axes:
            if abs(np.dot(a[0], d[i])) > math.cos(math.radians(0.3)):
                a[1].append(i); break
        else:
            axes.append([d[i].copy(), [i]])
    fn = L.face_normals
    out = []
    for A, members in axes:
        if len(members) < min_faces:
            continue
        A = np.mean(d[members], axis=0); A /= np.linalg.norm(A)
        parent = {}
        def find(x):
            while parent.setdefault(x, x) != x:
                parent[x] = parent[parent[x]]; x = parent[x]
            return x
        faces = set()
        for i in members:
            f0, f1 = adj[i]; parent[find(f0)] = find(f1); faces.update((f0, f1))
        perp = np.abs(fn @ A) < math.sin(math.radians(0.5))
        for i in np.where(ang < 1e-3)[0]:            # split strips (diagonal edges)
            f0, f1 = adj[i]
            if f0 in faces and f1 in faces and perp[f0] and perp[f1]:
                parent[find(f0)] = find(f1)
        groups = {}
        for f in faces:
            if perp[f]:
                groups.setdefault(find(f), []).append(f)
        u = np.cross(A, [0, 0, 1]); u = u / np.linalg.norm(u) if np.linalg.norm(u) > 1e-6 else np.cross(A, [1, 0, 0])
        u /= np.linalg.norm(u); v = np.cross(A, u)
        for g in groups.values():
            if len(g) < min_faces:
                continue
            vid = np.unique(L.faces[g])
            P = L.vertices[vid]
            Q = np.c_[P @ u, P @ v]
            c2, r, res = fit_circle(Q)
            if res > 2e-4 * max(1.0, r):
                continue
            ang_ = np.sort(np.arctan2(Q[:, 1] - c2[1], Q[:, 0] - c2[0]))
            gap = np.max(np.diff(np.r_[ang_, ang_[0] + 2 * math.pi]))
            cover = 360 - math.degrees(gap)
            if cover < 30:
                continue
            tt_ = P @ A
            if cover < 180 and (tt_.max() - tt_.min()) < 0.6 * 2 * r:   # corner blend, not a feature
                continue
            cen = L.triangles_center[g]
            axis_pt = c2[0] * u + c2[1] * v
            rad = cen - axis_pt - np.outer((cen - axis_pt) @ A, A)
            concave = float(np.mean(np.sum(rad * fn[g], axis=1))) < 0
            t = P @ A
            t0, t1 = float(t.min()), float(t.max())
            # entry chamfers: vertices of neighbouring faces just beyond the ends, on a 45 deg cone
            ch = {}
            for end, tt, sgn in (("start", t0, -1), ("end", t1, 1)):
                near = np.abs(L.vertices @ A - tt) < 5
                W = L.vertices[near]
                rr = np.linalg.norm(W - axis_pt - np.outer((W - axis_pt) @ A, A), axis=1)
                ta = (W @ A - tt) * sgn
                cone = (ta > 1e-4) & (rr > r + 1e-4) & (np.abs((rr - r) - ta) < 2e-3)
                if cone.any():
                    c = float((rr[cone] - r).max())
                    ch[end] = snap(c, tol, system)[0]
                    log.append((f"hole chamfer", c, ch[end], 0.0))
            ds, _, _ = snap(2 * r, max(tol, 3 * res), system)
            log.append(("side dia", 2 * r, ds, res))
            # axis point in the part frame, snapped
            t0 -= ch.get("start", 0.0); t1 += ch.get("end", 0.0)
            p3 = axis_pt + A * t0
            p3s = np.array([snap(x, max(tol, 3 * res), system)[0] for x in p3])
            Ar = np.round(A, 6)
            for k in range(3):
                if abs(abs(Ar[k]) - 1) < 1e-6:
                    Ar = np.eye(3)[k] * np.sign(Ar[k])
            length = snap(t1 - t0, tol, system)[0]
            out.append({"kind": "side_" + ("hole" if concave else "boss"), "axis": Ar, "start": p3s,
                        "length": length, "d": ds, "cover_deg": round(cover, 1), "res": res,
                        "chamfer": ch, "z0": float(p3s[2]), "z1": float(p3s[2]), "ents": []})
    return out


# ---------------------------------------------------------------- main analysis
def analyse(path, units="mm", tol=0.005, system=None):
    mesh = trimesh.load_mesh(path, process=True)
    mesh.merge_vertices(digits_vertex=5)
    if units == "inch":
        mesh.apply_scale(IN)
    info = {"file": os.path.basename(path), "triangles": int(len(mesh.faces)),
            "watertight": bool(mesh.is_watertight)}
    R, origin = principal_frame(mesh)
    V = mesh.vertices @ R.T - origin
    local = trimesh.Trimesh(V, mesh.faces, process=False)
    nz = local.face_normals[:, 2]
    horiz = np.abs(nz) > math.cos(ANG_TOL)
    vert = np.abs(nz) < math.sin(ANG_TOL)
    other = ~(horiz | vert)
    area = local.area_faces
    info["area_other_pct"] = round(100 * float(area[other].sum() / area.sum()), 3)
    size = V.max(axis=0)

    # levels = heights of flat faces
    zs = np.sort(local.triangles_center[horiz][:, 2])
    levels = []
    for z in zs:
        if not levels or z - levels[-1][-1] > 1e-3:
            levels.append([z])
        else:
            levels[-1].append(z)
    levels = [float(np.mean(l)) for l in levels]
    allz = sorted([0.0, float(size[2])] + levels)
    levels = [allz[0]]
    for z in allz[1:]:                               # float32 noise: merge levels closer than 1e-3
        if z - levels[-1] > 1e-3:
            levels.append(z)
    levels[-1] = float(size[2])

    # xy of vertical edges: section points that are ON the true curve
    eu = local.edges_unique
    d = V[eu[:, 1]] - V[eu[:, 0]]
    vedge = (np.hypot(d[:, 0], d[:, 1]) < 1e-4) & (np.abs(d[:, 2]) > 1e-4)
    tree = cKDTree(V[eu[vedge, 0], :2]) if vedge.any() else None
    wallv = np.zeros(len(V), bool); wallv[eu[vedge].ravel()] = True

    # first pass: raw values to pick mm vs inch
    bands = []
    for z0, z1 in zip(levels[:-1], levels[1:]):
        zc = clean_z(V, z0, z1)
        sec = local.section(plane_origin=[0, 0, zc], plane_normal=[0, 0, 1])
        loops = []
        if sec is not None:
            for P3 in sec.discrete:
                P = P3[:, :2]
                if tree is not None:
                    dist, _ = tree.query(P)
                    P = P[dist < 2e-3]
                P = clean_loop(P, 1e-4)
                if len(P) >= 3:
                    if signed_area(P) < 0:
                        P = P[::-1]
                    loops.append(P)
        bands.append({"z0": z0, "z1": z1, "loops": loops})

    raw_vals = [size[0], size[1]] + levels[1:]
    for b in bands:
        for P in b["loops"]:
            for e in segment_curves(P):
                if e["type"] in ("arc", "circle"):
                    raw_vals.append(2 * e["r"])
    if system is None:
        system, nmm, ninch = choose_system(raw_vals, tol)
    else:
        nmm = ninch = None
    info["system"] = system; info["votes_mm_inch"] = [nmm, ninch]

    log = []
    snapped_levels = []
    for z in levels:
        s = snap(z, tol, system)[0]
        snapped_levels.append(s); log.append(("level Z", z, s, 0.0))
    for b, (z0, z1) in zip(bands, zip(snapped_levels[:-1], snapped_levels[1:])):
        b["z0"], b["z1"] = z0, z1
        b["ents"] = [snap_entities(segment_curves(P), tol, system, log) for P in b["loops"]]
        b["polys"] = [discretize(E) for E in b["ents"]]
        n = len(b["polys"])
        b["depth"] = [sum(point_in_poly(b["polys"][i][0], b["polys"][j]) for j in range(n) if j != i)
                      for i in range(n)]
        for E in b["ents"]:
            edge_treatments(local, E, z0, z1, tol, system, log)

    features = plan_features(bands)
    sides = side_cylinders(local, tol, system, log)
    info["side_cylinders"] = len(sides)
    return mesh, R, origin, info, snapped_levels, bands, features + sides, log


def sig(E):
    out = []
    for e in E:
        if e["type"] == "circle":
            out.append(("c", *np.round(e["c"], 3), round(e["r"], 3)))
        elif e["type"] == "arc":
            out.append(("a", *np.round(e["c"], 3), round(e["r"], 3)))
        elif e["type"] in ("conic", "spline"):
            out.append((e["type"][0], *np.round(e["p0"], 3)))
        else:
            out.append(("l", *np.round(e["p0"], 3)))
    return tuple(sorted(out))


def is_void(pt, band):
    k = sum(point_in_poly(pt, P) for P in band["polys"])
    return k % 2 == 0


def plan_features(bands):
    """Joins for material outlines (even depth), cuts for holes/pockets (odd depth).
    The same loop in consecutive bands becomes one feature; a cut is stretched into
    neighbouring bands where its area is already empty (a counterbored hole -> through hole)."""
    items = []                                       # (kind, sig, ents, poly, bandIdx)
    for bi, b in enumerate(bands):
        for E, P, dpt in zip(b["ents"], b["polys"], b["depth"]):
            items.append(("cut" if dpt % 2 else "join", sig(E), E, P, bi, dpt))
    feats = []
    used = set()
    for idx, (kind, s, E, P, bi, dpt) in enumerate(items):
        if idx in used:
            continue
        lo = hi = bi
        used.add(idx)
        while True:                                  # merge identical loops above
            nxt = [j for j, it in enumerate(items) if j not in used and it[4] == hi + 1 and it[0] == kind and it[1] == s]
            if not nxt:
                break
            used.add(nxt[0]); hi += 1
        if kind == "cut":                            # stretch into empty neighbours
            def empty(bj):
                b = bands[bj]
                if not all(is_void(p, b) for p in P[:: max(1, len(P) // 24)]):
                    return False
                return not any(point_in_poly(Q[0], P) for Q in b["polys"])
            while lo - 1 >= 0 and empty(lo - 1):
                lo -= 1
            while hi + 1 < len(bands) and empty(hi + 1):
                hi += 1
        feats.append({"kind": kind, "depth": dpt, "z0": bands[lo]["z0"], "z1": bands[hi]["z1"], "ents": E})
    # order: joins by depth, cuts after the joins of lower depth
    feats.sort(key=lambda f: (f["depth"], 0 if f["kind"] == "join" else 1, f["z0"]))
    # drop duplicate cuts (stretched copies of the same hole)
    out, seen = [], set()
    for f in feats:
        key = (f["kind"], sig(f["ents"]), round(f["z0"], 4), round(f["z1"], 4))
        if key not in seen:
            seen.add(key); out.append(f)
    return out


# ---------------------------------------------------------------- self-check
def rebuild_check(mesh, R, origin, features):
    """Rebuild the plan with manifold3d (true arcs, fine), then measure:
    mesh vertices -> rebuilt surface (should be ~0 for a CAD mesh)."""
    import manifold3d as m
    body = None
    for f in features:
        if f["kind"].startswith("side_"):
            continue
        P = discretize(f["ents"], seg_len=0.05)
        cs = m.CrossSection([P.tolist()])
        sol = cs.extrude(f["z1"] - f["z0"]).translate((0, 0, f["z0"]))
        if f["kind"] == "join":
            body = sol if body is None else body + sol
        else:
            body = body - sol if body is not None else body
    for f in features:
        if f["kind"].startswith("side_"):
            cyl = m.Manifold.cylinder(f["length"], f["d"] / 2, f["d"] / 2, 256)
            z = np.array([0, 0, 1.0]); A = f["axis"]; ax = np.cross(z, A)
            if np.linalg.norm(ax) > 1e-9:
                ang = math.degrees(math.acos(np.clip(z @ A, -1, 1)))
                Rm = trimesh.transformations.rotation_matrix(math.radians(ang), ax)[:3, :3]
            else:
                Rm = np.eye(3) * (1 if z @ A > 0 else -1)
            M = np.c_[Rm, f["start"]]
            cyl = cyl.transform(M.tolist())
            body = body - cyl if f["kind"] == "side_hole" else body + cyl
    mm_ = body.to_mesh()
    rb = trimesh.Trimesh(np.asarray(mm_.vert_properties)[:, :3], np.asarray(mm_.tri_verts), process=False)
    V = mesh.vertices @ R.T - origin
    _, dist, _ = trimesh.proximity.closest_point(rb, V)
    samples, _ = trimesh.sample.sample_surface_even(rb, 4000, seed=1)
    _, back, _ = trimesh.proximity.closest_point(trimesh.Trimesh(V, mesh.faces, process=False), samples)
    return {"rebuilt_volume": float(body.volume()), "mesh_volume": float(mesh.volume),
            "max_vertex_to_rebuild_mm": float(dist.max()),
            "max_rebuild_to_mesh_mm": float(back.max())}


def to_json(features, info, R, origin, levels):
    def e2j(e):
        d = {"type": e["type"]}
        for k in ("c", "p0", "p1"):
            if k in e:
                d[k] = [round(float(x), 6) for x in e[k]]
        if "r" in e:
            d["r"] = round(float(e["r"]), 6)
        if "ccw" in e:
            d["ccw"] = e["ccw"]
        if e.get("tan_next"):
            d["tangent_to_next"] = True
        if e["type"] == "conic":
            d["apex"] = [round(float(x), 6) for x in e["apex"]]; d["rho"] = round(float(e["rho"]), 6)
        if e["type"] == "spline":
            d["control_points"] = [[round(float(x), 6) for x in p] for p in e["cp"]]; d["degree"] = 3
        if e.get("corner_next"):
            c = e["corner_next"]
            d["corner_chamfer_next"] = {"d1": c["d1"], "d2": c["d2"],
                                        "line": [[round(float(x), 6) for x in c["line"][k]] for k in ("p0", "p1")]}
        if e["type"] != "circle":
            P = ent_points(e, 0.05); cum = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))]
            k = int(np.searchsorted(cum, cum[-1] / 2)); k = min(max(k, 1), len(P) - 1)
            f_ = (cum[-1] / 2 - cum[k - 1]) / max(cum[k] - cum[k - 1], 1e-12)
            d["mid"] = [round(float(x), 6) for x in P[k - 1] + f_ * (P[k] - P[k - 1])]
        for side in ("bot", "top"):
            if side in e:
                d[side] = e[side]
        return d
    def f2j(f):
        if f["kind"].startswith("side_"):
            return {"kind": f["kind"], "axis": [float(x) for x in f["axis"]], "start": [round(float(x), 6) for x in f["start"]],
                    "length": round(f["length"], 6), "d": round(f["d"], 6), "chamfer": f["chamfer"], "cover_deg": f["cover_deg"]}
        return {"kind": f["kind"], "z0": round(f["z0"], 6), "z1": round(f["z1"], 6), "loop": [e2j(e) for e in f["ents"]]}
    return {"info": info, "units": "mm",
            "frame": {"rotation_rows": R.round(9).tolist(), "origin": [float(x) for x in origin],
                      "note": "local = R @ stl_point - origin"},
            "levels": levels,
            "features": [f2j(f) for f in features]}


def describe(f):
    if f["kind"].startswith("side_"):
        ax = "XYZ"[int(np.argmax(np.abs(f["axis"])))]
        ch = ", ".join(f"chamfer {k} {v:g}" for k, v in f["chamfer"].items())
        return (f"D {nice_label(f['d'])} along {ax}, from ({', '.join(f'{x:.3f}' for x in f['start'])}) "
                f"length {f['length']:.3f}, {f['cover_deg']:.0f} deg" + (f", {ch}" if ch else ""))
    E = f["ents"]
    if len(E) == 1 and E[0]["type"] == "circle":
        c = E[0]["c"]
        return f"circle D {nice_label(2*E[0]['r'])} at ({c[0]:.3f}, {c[1]:.3f})"
    P = discretize(E); lo, hi = P.min(0), P.max(0)
    radii = sorted({round(e["r"], 3) for e in E if e["type"] == "arc"})
    kinds = {}
    for e in E:
        kinds[e["type"]] = kinds.get(e["type"], 0) + 1
    rhos = sorted({round(e["rho"], 3) for e in E if e["type"] == "conic"})
    cc = sorted({(e["corner_next"]["d1"], e["corner_next"]["d2"]) for e in E if e.get("corner_next")})
    tr = {}
    for e in E:
        for side in ("bot", "top"):
            if side in e:
                k = f"{side} {e[side]['kind']} {e[side]['h']:g}" + (f"x{e[side]['w']:g}" if abs(e[side]['w'] - e[side]['h']) > 1e-9 else "")
                tr[k] = tr.get(k, 0) + 1
    trs = "; " + ", ".join(f"{k} on {n} edges" for k, n in tr.items()) if tr else ""
    ks = " + ".join(f"{n} {k}" for k, n in kinds.items())
    return (f"{len(E)}-piece outline ({ks}) {hi[0]-lo[0]:.3f} x {hi[1]-lo[1]:.3f} at ({lo[0]:.3f}, {lo[1]:.3f})"
            + (f", arcs R {', '.join(nice_label(r) for r in radii)}" if radii else "")
            + (f", conic rho {', '.join(f'{r:g}' for r in rhos)}" if rhos else "")
            + (f", corner chamfers {', '.join(f'{a:g}' if a == b else f'{a:g}x{b:g}' for a, b in cc)} x{sum(1 for e in E if e.get('corner_next'))}" if cc else "")
            + trs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stl")
    ap.add_argument("--units", default="mm", choices=["mm", "inch"], help="units the file was saved in")
    ap.add_argument("--tol", type=float, default=0.005, help="snap tolerance mm (CAD 0.005, scans 0.1+)")
    ap.add_argument("--system", choices=["mm", "inch"], help="force design units for snapping")
    ap.add_argument("--no-check", action="store_true")
    a = ap.parse_args()
    mesh, R, origin, info, levels, bands, feats, log = analyse(a.stl, a.units, a.tol, a.system)
    print(f"\n{info['file']}: {info['triangles']} triangles, watertight {info['watertight']}, "
          f"design units {info['system']} (votes mm/inch {info['votes_mm_inch']}), "
          f"faces not flat/vertical: {info['area_other_pct']} % of area")
    print("levels Z:", ", ".join(nice_label(z) for z in levels))
    print("\nmeasured -> snapped (fit error)")
    seen = set()
    for what, v, s, res in log:
        key = (what, round(v, 5))
        if key in seen:
            continue
        seen.add(key)
        flag = "" if abs(v - s) <= max(a.tol, 3 * res) else "   <-- NOT snapped"
        print(f"  {what:9s} {v:12.5f} -> {nice_label(s):22s} (fit {res:.1e}){flag}")
    print("\nfeatures (timeline order):")
    for i, f in enumerate(feats, 1):
        zs = "" if f["kind"].startswith("side_") else f"Z {f['z0']:.3f} .. {f['z1']:.3f}: "
        print(f"  {i:2d}. {f['kind']:9s} {zs}{describe(f)}")
    plan = to_json(feats, info, R, origin, levels)
    if not a.no_check:
        chk = rebuild_check(mesh, R, origin, feats)
        plan["check"] = chk
        print(f"\ncheck: mesh vertices -> rebuilt body max {chk['max_vertex_to_rebuild_mm']:.4f} mm; "
              f"rebuilt surface -> mesh max {chk['max_rebuild_to_mesh_mm']:.4f} mm; "
              f"volume mesh {chk['mesh_volume']:.1f} / rebuilt {chk['rebuilt_volume']:.1f} mm3")
    out = os.path.splitext(a.stl)[0] + ".plan.json"
    json.dump(plan, open(out, "w"), indent=1)
    print("plan:", out)


if __name__ == "__main__":
    main()
