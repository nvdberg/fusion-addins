"""Curve fitting for meshfit: circle, conic (Fusion SketchConicCurve: start, end, apex, rho)
and uniform cubic control-point spline. Points are mesh vertices = ON the true curve."""
import math
import numpy as np
from scipy.interpolate import BSpline

EPS = 1e-3          # max distance (mm) a point may be off a fitted curve


def circle_res(P):
    x, y = P[:, 0], P[:, 1]
    A = np.c_[2 * x, 2 * y, np.ones(len(P))]
    cx, cy, c = np.linalg.lstsq(A, x * x + y * y, rcond=None)[0]
    r = math.sqrt(max(c + cx * cx + cy * cy, 1e-12))
    return float(np.max(np.abs(np.hypot(x - cx, y - cy) - r))), (cx, cy, r)


def conic_coef(P):
    m = P.mean(0); s = max(np.ptp(P, 0).max(), 1e-9)
    Q = (P - m) / s
    x, y = Q[:, 0], Q[:, 1]
    D = np.c_[x * x, x * y, y * y, x, y, np.ones(len(Q))]
    _, _, Vt = np.linalg.svd(D)
    return Vt[-1], m, s


def conic_eval(coef, m, s, P):
    Q = (P - m) / s
    x, y = Q[:, 0], Q[:, 1]
    a, b, c, d, e, f = coef
    F = a * x * x + b * x * y + c * y * y + d * x + e * y + f
    gx = 2 * a * x + b * y + d; gy = b * x + 2 * c * y + e
    return F, np.c_[gx, gy] / s, np.hypot(gx, gy)


def conic_res(P):
    coef, m, s = conic_coef(P)
    F, _, g = conic_eval(coef, m, s, P)
    return float(np.max(np.abs(F) / np.maximum(g, 1e-12)) * s), (coef, m, s)


def line_x(p, d, q, e):
    A = np.array([d, -e]).T
    if abs(np.linalg.det(A)) < 1e-12:
        return None
    t = np.linalg.solve(A, q - p)
    return p + t[0] * d


def conic_entity(P):
    """Fusion form: start S, end E, apex A (tangent intersection), rho = shoulder ratio."""
    coef, m, s = conic_coef(P)
    S, E = P[0], P[-1]
    _, G, _ = conic_eval(coef, m, s, np.array([S, E]))
    tS = np.array([-G[0, 1], G[0, 0]]); tE = np.array([-G[1, 1], G[1, 0]])
    A = line_x(S, tS, E, tE)
    if A is None:
        return None
    M = (S + E) / 2
    # shoulder: F(M + t (A - M)) = 0, t in (0, 1)
    ts = np.linspace(0, 1, 2001)[1:-1]
    F, _, _ = conic_eval(coef, m, s, M + np.outer(ts, A - M))
    k = np.where(np.sign(F[:-1]) != np.sign(F[1:]))[0]
    if not len(k):
        return None
    i = k[0]; rho = ts[i] - F[i] * (ts[i + 1] - ts[i]) / (F[i + 1] - F[i])
    ent = {"type": "conic", "p0": S.copy(), "p1": E.copy(), "apex": A, "rho": float(rho),
           "coef": (coef, m, s), "P": P.copy()}
    ent["pts"] = conic_points(ent)
    dist = poly_dist(ent["pts"], P)[0]
    ent["res"] = float(dist.max())
    return ent


def conic_rebuild(e, keep_rho=False):
    """New end points on the same implicit conic: recompute apex (and rho unless keep_rho)."""
    coef, m, s = e["coef"]
    S, E = e["p0"], e["p1"]
    _, G, _ = conic_eval(coef, m, s, np.array([S, E]))
    A = line_x(S, np.array([-G[0, 1], G[0, 0]]), E, np.array([-G[1, 1], G[1, 0]]))
    if A is None:
        return False
    M = (S + E) / 2
    ts = np.linspace(0, 1, 4001)[1:-1]
    F, _, _ = conic_eval(coef, m, s, M + np.outer(ts, A - M))
    k = np.where(np.sign(F[:-1]) != np.sign(F[1:]))[0]
    if not len(k):
        return False
    i = k[0]
    e["apex"] = A
    if not keep_rho:
        e["rho"] = float(ts[i] - F[i] * (ts[i + 1] - ts[i]) / (F[i + 1] - F[i]))
    e["pts"] = conic_points(e)
    e["res"] = float(poly_dist(e["pts"], e["P"])[0].max())
    return True


def ent_points(e, seg_len=0.2):
    if e["type"] == "line":
        return np.array([e["p0"], e["p1"]])
    if e["type"] in ("conic", "spline"):
        return e["pts"]
    a0 = math.atan2(*(e["p0"] - e["c"])[::-1]); a1 = math.atan2(*(e["p1"] - e["c"])[::-1])
    sweep = (a1 - a0) % (2 * math.pi) if e["ccw"] else -((a0 - a1) % (2 * math.pi))
    k = max(8, int(abs(sweep) * e["r"] / seg_len))
    a = a0 + sweep * np.linspace(0, 1, k + 1)
    return e["c"] + e["r"] * np.c_[np.cos(a), np.sin(a)]


def implicit(e):
    if e["type"] == "line":
        d = e["p1"] - e["p0"]; n = np.array([-d[1], d[0]]) / np.linalg.norm(d)
        return lambda x: float(n @ (x - e["p0"]))
    if e["type"] in ("arc", "circle"):
        return lambda x: float(np.linalg.norm(x - e["c"]) - e["r"])
    if e["type"] == "conic":
        coef, m, s = e["coef"]
        def f(x):
            F, _, g = conic_eval(coef, m, s, x[None, :])
            return float(F[0] / max(g[0], 1e-12) * s)
        return f
    return None


def meet(a, b, x0, reach):
    """Intersection of the extensions of entities a and b nearest x0 (Newton on implicit forms)."""
    fa, fb = implicit(a), implicit(b)
    if fa is None or fb is None:
        return None
    x = np.array(x0, float)
    for _ in range(60):
        F = np.array([fa(x), fb(x)]); h = 1e-6
        J = np.array([[(fa(x + [h, 0]) - F[0]) / h, (fa(x + [0, h]) - F[0]) / h],
                      [(fb(x + [h, 0]) - F[1]) / h, (fb(x + [0, h]) - F[1]) / h]])
        if abs(np.linalg.det(J)) < 1e-12:
            return None
        dx = np.linalg.solve(J, -F); x = x + dx
        if np.linalg.norm(dx) < 1e-11:
            break
    if abs(fa(x)) > 1e-7 or abs(fb(x)) > 1e-7 or np.linalg.norm(x - x0) > reach:
        return None
    return x


def corner_chamfers(ents, max_len=15.0):
    """A short straight that turns 20..70 deg off BOTH neighbours = a chamfered corner (Fusion
    Chamfer on the vertical edge). Remove it, extend the neighbours to the sharp corner and mark
    the corner: a['corner_next'] = {'d1', 'd2'} (setbacks along a and b)."""
    changed = True
    while changed and len(ents) > 3:
        changed = False
        n = len(ents)
        for i in range(n):
            L = ents[i]
            if L["type"] != "line" or L.get("corner_chamfer"):
                continue
            ln = np.linalg.norm(L["p1"] - L["p0"])
            if ln > max_len:
                continue
            A, B = ents[i - 1], ents[(i + 1) % n]
            if A["type"] == "spline" or B["type"] == "spline" or A.get("corner_next"):
                continue
            pa, pb = ent_points(A), ent_points(B)
            ta, tb, tl = pa[-1] - pa[-2], pb[1] - pb[0], L["p1"] - L["p0"]
            ang = lambda u, v: math.degrees(math.atan2(u[0] * v[1] - u[1] * v[0], u @ v))
            t1, t2 = ang(ta, tl), ang(tl, tb)
            if not (20 < abs(t1) < 70 and 20 < abs(t2) < 70 and t1 * t2 > 0):
                continue
            X = meet(A, B, (L["p0"] + L["p1"]) / 2, 3 * ln)
            if X is None:
                continue
            d1, d2 = float(np.linalg.norm(X - L["p0"])), float(np.linalg.norm(X - L["p1"]))
            if max(d1, d2) > 3 * min(d1, d2):
                continue
            A["p1"] = X.copy(); B["p0"] = X.copy()
            for e in (A, B):
                if e["type"] == "conic":
                    conic_rebuild(e)
            A["corner_next"] = {"kind": "chamfer", "d1": d1, "d2": d2, "line": L}
            del ents[i]
            changed = True
            break
    return ents


def conic_points(e, n=400):
    w = e["rho"] / (1 - e["rho"])
    t = np.linspace(0, 1, n)[:, None]
    b0, b1, b2 = (1 - t) ** 2, 2 * t * (1 - t) * w, t * t
    return (b0 * e["p0"] + b1 * e["apex"] + b2 * e["p1"]) / (b0 + b1 + b2)


def poly_dist(Pl, X):
    """distance from X to polyline Pl and position 0..1 along it (nan if beyond the ends)."""
    a, b = Pl[:-1], Pl[1:]
    ab = b - a; L2 = np.maximum((ab * ab).sum(1), 1e-18)
    seg = np.sqrt(L2); cum = np.r_[0, np.cumsum(seg)]; tot = cum[-1]
    best = np.full(len(X), np.inf); pos = np.full(len(X), np.nan)
    for i in range(0, len(a), 1):
        t = ((X - a[i]) @ ab[i]) / L2[i]
        tc = np.clip(t, 0, 1)
        d = np.linalg.norm(X - (a[i] + np.outer(tc, ab[i])), axis=1)
        better = d < best
        best[better] = d[better]
        inside = (t >= -1e-9) | (i > 0)
        inside &= (t <= 1 + 1e-9) | (i < len(a) - 1)
        pos[better] = np.where(inside[better], (cum[i] + tc[better] * seg[i]) / tot, np.nan)
    return best, pos


def spline_entity(P, max_cp=30):
    """Uniform clamped cubic B-spline (= Fusion control-point spline), fewest control points
    with all vertices within EPS."""
    from scipy.interpolate import make_lsq_spline
    d = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))]
    u = d / d[-1]
    k = 3
    best = None
    for ncp in range(4, min(max_cp, len(P)) + 1):
        inner = np.linspace(0, 1, ncp - k + 1)[1:-1]
        t = np.r_[[0] * (k + 1), inner, [1] * (k + 1)]
        # pin the ends: weight them heavily
        w = np.ones(len(P)); w[0] = w[-1] = 1e6
        try:
            spl = make_lsq_spline(u, P, t, k=k, w=w)
        except Exception:
            continue
        cp = spl.c
        pts = BSpline(t, cp, k)(np.linspace(0, 1, 600))
        res = poly_dist(pts, P)[0].max()
        best = {"type": "spline", "p0": P[0].copy(), "p1": P[-1].copy(), "cp": cp, "knots": t,
                "pts": pts, "res": float(res)}
        if res < EPS:
            break
    return best


def segment(P, corner=math.radians(25)):
    """Split a closed loop of vertices into line / arc / conic / spline entities (greedy,
    longest primitive first, simplest type on ties)."""
    n = len(P)
    E = np.roll(P, -1, axis=0) - P
    H = np.arctan2(E[:, 1], E[:, 0])
    T = (H - np.roll(H, 1) + math.pi) % (2 * math.pi) - math.pi   # turn at vertex i
    C = np.linalg.norm(E, axis=1)
    eq = C.std() < 0.05 * C.mean()
    if np.all(np.sign(T) == np.sign(T[0])) and (np.all(np.abs(T) < corner) or (eq and n >= 10)):
        res, (cx, cy, r) = circle_res(P)
        if res < EPS:
            return [{"type": "circle", "c": np.array([cx, cy]), "r": r, "res": res, "n": n}]
    start = int(np.argmax(np.abs(T)))
    Q = np.roll(P, -start, axis=0); Tq = np.roll(T, -start)
    Q = np.vstack([Q, Q[:1]])                      # closed: last = first
    ents, i = [], 0
    while i < n:
        best = (i + 1, "line")
        for kind, minpts, fn in (("arc", 4, circle_res), ("conic", 8, conic_res)):
            j = i + minpts - 1
            if j > n:
                continue
            ok = None
            while j <= n:
                tt = Tq[i + 1:j]
                if j - i >= 2 and np.any(np.sign(tt) != np.sign(Tq[i + 1])):
                    break
                if np.any(np.abs(tt) >= corner):
                    # coarse arc: big turns allowed only with equal chords and equal turns
                    ch = np.linalg.norm(np.diff(Q[i:j + 1], axis=0), axis=1)
                    if (kind != "arc" or np.any(np.abs(tt) >= math.radians(50))
                            or ch.std() > 0.03 * ch.mean() or np.ptp(tt) > 0.1 * np.abs(tt).mean()):
                        break
                res, _ = fn(Q[i:j + 1])
                if res >= EPS:
                    break
                ok = j; j += 1
            if ok is not None and ok > best[0]:
                best = (ok, kind)
        # 3-point arc only for equal chords with equal turn (CAD fillet with 2 segments)
        if best[1] == "line" and i + 2 <= n:
            c0, c1 = np.linalg.norm(Q[i + 1] - Q[i]), np.linalg.norm(Q[i + 2] - Q[i + 1])
            if abs(c0 - c1) < 0.02 * max(c0, c1) and 1e-4 < abs(Tq[i + 1]) < corner:
                best = (i + 2, "arc")
        j, kind = best
        R = Q[i:j + 1]
        if kind == "line":
            ents.append({"type": "line", "p0": R[0].copy(), "p1": R[-1].copy()})
        elif kind == "arc":
            res, (cx, cy, r) = circle_res(R)
            tr = (R[1] - R[0]); tn = R[-1] - R[0]
            ents.append({"type": "arc", "c": np.array([cx, cy]), "r": r, "res": res, "p0": R[0].copy(),
                         "p1": R[-1].copy(), "ccw": bool(tr[0] * tn[1] - tr[1] * tn[0] > 0), "n": j - i})
        else:
            e = conic_entity(R)
            if e is None or e["res"] > EPS:
                sp = spline_entity(R)
                if sp is not None and (e is None or sp["res"] < e["res"]):
                    e = sp
            ents.append(e if e is not None else {"type": "line", "p0": R[0].copy(), "p1": R[-1].copy()})
        i = j
    return corner_chamfers(merge_splines(ents))


def merge_splines(ents, min_run=4, smooth=math.radians(20)):
    """Runs of >= min_run short lines that turn gently the same way = a freeform curve."""
    out, i, n = [], 0, len(ents)
    def turn(a, b):
        da = a["p1"] - a["p0"]; db = b["p1"] - b["p0"]
        return math.atan2(da[0] * db[1] - da[1] * db[0], da @ db)
    while i < n:
        j = i
        if ents[i]["type"] == "line":
            while (j + 1 < n and ents[j + 1]["type"] == "line"
                   and 1e-4 < abs(turn(ents[j], ents[j + 1])) < smooth
                   and (j == i or np.sign(turn(ents[j], ents[j + 1])) == np.sign(turn(ents[i], ents[i + 1])))):
                j += 1
        if j - i + 1 >= min_run:
            P = np.array([ents[k]["p0"] for k in range(i, j + 1)] + [ents[j]["p1"]])
            e = spline_entity(P)
            if e is not None and e["res"] < EPS:
                out.append(e); i = j + 1; continue
        out.append(ents[i]); i += 1
    return out
