"""
Is the outline of a new round face sound?  (no CAD kernel needed)

A fillet (torus) or ball face is described by its surface and a closed loop of edges.  If that loop folds over
itself, or encloses far more / less surface than the facets it replaces, Fusion builds a face it cannot use
(camera mount 2026-11-29: a 0.1 mm wide, 6 mm long tail made the outline cross itself; Fusion made a face of the
whole ring and the solid gained 3 % volume).  outline(b, f) walks the loop in the surface's own two angles
(phi about the axis, th round the tube) and returns (ok, reason, area in mm2).
"""
import math
import numpy as np
from scipy.interpolate import BSpline

NS = 9                                     # points per edge
CLEAR = 0.01                               # mm: a crossing counts when the outline passes this far through itself


def _frame(a):
    a = np.asarray(a, float); t = np.eye(3)[int(np.argmin(np.abs(a)))]; u = np.cross(a, t); u /= np.linalg.norm(u)
    return u, np.cross(a, u)


def edge_points(b, e, n=NS):
    """n points along edge e of body dict b, from its first to its last corner."""
    i, j = b['E'][e]; A = np.array(b['V'][i], float); B = np.array(b['V'][j], float); m = b.get('C', {}).get(str(e))
    t = np.linspace(0.0, 1.0, n)
    if isinstance(m, dict) and 'spl' in m:
        s = m['spl']; kn = np.array(s['kn'], float); d = int(s['deg'])
        return BSpline(kn, np.array(s['cp'], float), d)(kn[d] + t * (kn[-d - 1] - kn[d]))
    if isinstance(m, dict) and 'ell' in m:
        c, nn, M, R, r, t0, t1 = m['ell']; c = np.array(c, float); M = np.array(M, float); M /= np.linalg.norm(M)
        w = np.cross(np.array(nn, float), M); w /= np.linalg.norm(w); s = t0 + t * (t1 - t0)
        P = c + R * np.outer(np.cos(s), M) + r * np.outer(np.sin(s), w)
        return P if np.linalg.norm(P[0] - A) <= np.linalg.norm(P[-1] - A) else P[::-1]
    if m:                                  # circular arc through A, m, B
        Mp = np.array(m, float); u1 = Mp - A; u2 = B - A; w = np.cross(u1, u2); ww = float(w @ w)
        if ww > 1e-18:
            c = A + (float(u1 @ u1) * np.cross(u2, w) + float(u2 @ u2) * np.cross(w, u1)) / (2 * ww)
            x = A - c; R = np.linalg.norm(x); x /= R; z = w / math.sqrt(ww); y = np.cross(z, x)
            ang = lambda q: math.atan2(float((q - c) @ y), float((q - c) @ x)) % (2 * math.pi)
            return c + R * (np.outer(np.cos(t * ang(B)), x) + np.outer(np.sin(t * ang(B)), y))
    return A + np.outer(t, B - A)


def _cross_self(Q):
    """True if the closed polygon Q (n x 2) crosses itself (touching neighbours do not count)."""
    n = len(Q); A = Q; B = np.roll(Q, -1, 0); d = B - A
    def side(P):                                                   # side[i, j]: point j relative to segment i
        return d[:, None, 0] * (P[None, :, 1] - A[:, None, 1]) - d[:, None, 1] * (P[None, :, 0] - A[:, None, 0])
    sa, sb = side(A), side(B); ln = np.linalg.norm(d, axis=1)[:, None] * CLEAR
    far = (np.abs(sa) > ln) & (np.abs(sb) > ln)                    # both ends clearly off the other segment's line:
    X = (sa * sb < 0) & far; X = X & X.T                           # a zero-width whisker (out and back) is not a fold
    i = np.arange(n); near = (np.abs(i[:, None] - i[None, :]) <= 1) | (np.abs(i[:, None] - i[None, :]) >= n - 1)
    return bool((X & ~near).any())


def outline(b, f, area=None, lo=0.6, hi=1.6):
    """(ok, reason, area) for torus / sphere face f.  area: the summed area of the facets it replaces (mm2)."""
    k = f.get('torus') or f.get('sphere')
    if not k or len(f['loops']) != 1:
        return True, '', None
    o = np.array(k['o'], float); a = np.array(k.get('a', [0, 0, 1.0]), float); R = float(k.get('R', 0.0)); r = float(k['r'])
    u, v = _frame(a); pts = []
    for e, rev in f['loops'][0]:
        P = edge_points(b, e); pts.append((P[::-1] if rev else P)[:-1])
    P = np.vstack(pts); d = P - o; x = d @ u; y = d @ v; rho = np.hypot(x, y)
    if R == 0 and rho.min() < 1e-6:
        return True, '', None
    phi = np.arctan2(y, x); th = np.arctan2(d @ a, rho - R)
    wr = lambda q: (q + math.pi) % (2 * math.pi) - math.pi
    dp = wr(np.diff(np.r_[phi, phi[0]])); dt = wr(np.diff(np.r_[th, th[0]]))
    if abs(dp.sum()) > 1.0 or abs(dt.sum()) > 1.0:                 # goes right round the ring or the tube: not judged here
        return True, '', None
    ph = phi[0] + np.r_[0.0, np.cumsum(dp)[:-1]]; t = th[0] + np.r_[0.0, np.cumsum(dt)[:-1]]
    Q = np.c_[ph * max(R, r), t * r]
    if _cross_self(Q):
        return False, 'outline crosses itself', None
    g = r * (R * t + r * np.sin(t)); gm = 0.5 * (g + np.roll(g, -1)); ar = abs(float((gm * dp).sum()))
    if area and not (lo < ar / area < hi):
        return False, 'outline encloses %.2f mm2, the facets are %.2f mm2' % (ar, area), ar
    return True, '', ar


def facet_area(V, E, F, G):
    """Summed area of the flat facets G (indices into F)."""
    tot = 0.0
    for fi in G:
        L = F[fi]['loops'][0]; p = np.array([V[E[e][1] if rev else E[e][0]] for e, rev in L], float)
        tot += 0.5 * np.linalg.norm(np.cross(p, np.roll(p, -1, 0)).sum(0))
    return tot


# --- outlines that cross themselves -------------------------------------------------------------------------------
# A ring of facets that becomes a true arc reaches a little further out (or in) than the facets did.  Where another
# edge of the same face is very close, the two cross and the face is bad (x-carriage 2026-12-01: an arc r 7.675 dips
# to 4.325 where the wall it must stay above ends at 4.441).  Every step asks worse() before it keeps a new shape.
KINDS = ('cyl', 'cone', 'sphere', 'torus', 'nurbs')
CHORD = 5e-4                               # mm: chord error of the sampled curves
CROSS = 5e-3                               # mm: a crossing narrower than this does no harm
NEAR = 2.5e-2                              # mm: the same beside the corner two edges share (they leave it side by side)
SMALL = 1.0                                # mm2: on a face this small (a sliver the smooth step often takes in later) ...
BIG = 0.04                                 # mm: ... only a crossing wider than this counts


def _count(b, e):
    """How many points an edge needs to be followed within CHORD."""
    m = b.get('C', {}).get(str(e))
    if not m:
        return 2
    if isinstance(m, dict) and 'spl' in m:
        return max(25, 8 * len(m['spl']['cp']) + 1)
    if isinstance(m, dict):
        _, _, _, R, r, t0, t1 = m['ell']; R = max(R, r); sw = abs(t1 - t0)
    else:
        A, B = (np.array(b['V'][k], float) for k in b['E'][e]); u1 = np.array(m, float) - A; u2 = B - A; w = np.cross(u1, u2); ww = float(w @ w)
        if ww < 1e-18:
            return 2
        R = max(float(np.linalg.norm(((u1 @ u1) * np.cross(u2, w) + (u2 @ u2) * np.cross(w, u1)) / (2 * ww))), 1e-6)
        sw = 4 * math.asin(min(1.0, float(np.linalg.norm(u1)) / 2 / R))
    return int(min(257, max(9, math.ceil(sw / (2 * math.acos(max(0.5, 1 - CHORD / max(R, 2 * CHORD))))) + 1)))


def _flatten(f, P):
    """Points on face f laid out flat, and the scale of the directions that run round (None: none does)."""
    k = next((x for x in KINDS if x in f), None)
    if k in (None, 'nurbs'):
        n = np.array(f['n'], float); u, v = _frame(n / np.linalg.norm(n)); d = P - np.array(f['o'], float)
        return np.c_[d @ u, d @ v], None
    s = f[k]; d = P - np.array(s['o'], float)
    if k == 'sphere':
        q = d / np.maximum(np.linalg.norm(d, axis=1), 1e-12)[:, None]; c = q.mean(0); c /= max(np.linalg.norm(c), 1e-12)
        u, v = _frame(c); w = 1 / np.maximum(1 + q @ c, 1e-3)
        return 2 * s['r'] * np.c_[(q @ u) * w, (q @ v) * w], None
    a = np.array(s['a'], float); a /= np.linalg.norm(a); u, v = _frame(a); x, y, z = d @ u, d @ v, d @ a; rho = np.hypot(x, y); ph = np.arctan2(y, x)
    if k == 'cyl':
        return np.c_[ph, z], (s['r'], None)
    if k == 'cone':
        return np.c_[ph, z / max(math.cos(s['half']), 0.1)], (max(float(rho.mean()), 1e-3), None)
    return np.c_[ph, np.arctan2(z, rho - s['R'])], (max(s['R'], s['r']), s['r'])


def _off(P, Q):
    """Distance of every point of P to the polyline Q."""
    a = Q[:-1]; d = Q[1:] - a; L2 = np.maximum((d * d).sum(1), 1e-18); w = P[:, None] - a[None]
    t = np.clip((w * d).sum(2) / L2, 0, 1)
    return np.sqrt(((w - t[:, :, None] * d) ** 2).sum(2).min(1))


def _lens(PA, PB, pts):
    """How far polyline PA runs past PB, which it meets at pts."""
    par = np.r_[0, np.cumsum(np.linalg.norm(np.diff(PA, axis=0), axis=1))]; dd = _off(PA, PB)
    cut = sorted(float(par[int(np.linalg.norm(PA - q, axis=1).argmin())]) for q in pts)
    if len(cut) >= 2:                                          # the lens between two crossings (or a crossing and the shared corner)
        return max(float(dd[(par >= c0) & (par <= c1)].max(initial=0)) for c0, c1 in zip(cut, cut[1:]))
    return min(float(dd[par <= cut[0]].max(initial=0)), float(dd[par >= cut[0]].max(initial=0)))


def crossings(b, faces=None, tol=CROSS, small=0.0, near=None):
    """Edges of a face that cross: list of (face, edge, edge, width of the overlap in mm).  Faces under `small` mm2 do not count;
    near: tol for two edges that share a corner."""
    cache = {}; out = []; C = b.get('C', {}); V = np.array(b['V'], float); E = b['E']
    for fi in (range(len(b['F'])) if faces is None else faces):
        f = b['F'][fi]
        sm = (f.get('area') or 1e9) < small
        if not any(len(L) > 3 or any(C.get(str(e)) for e, _ in L) for L in f['loops']):
            continue
        pts = []; lens = []; ids = []
        for L in f['loops']:
            for e, o in L:
                if e not in cache:
                    cache[e] = np.asarray(edge_points(b, e, _count(b, e)), float) if C.get(str(e)) else V[E[e]]
                P = cache[e]; pts.append(P[::-1] if o else P); lens.append(len(P)); ids.append(e)
        Q, per = _flatten(f, np.vstack(pts)); pos = 0; k = 0; seg = []
        for L in f['loops']:
            n = lens[k:k + len(L)]; m = sum(n); q = Q[pos:pos + m].copy(); pos += m; k += len(L)
            if per:
                q[:, 0] = np.unwrap(q[:, 0]) * per[0]
                if per[1] is not None:
                    q[:, 1] = np.unwrap(q[:, 1]) * per[1]
            p = 0
            for x in n:
                seg.append(q[p:p + x]); p += x
        S = np.vstack([np.c_[r[:-1], r[1:]] for r in seg]); idx = np.repeat(np.arange(len(seg)), [len(r) - 1 for r in seg])
        lo, hi = np.minimum(S[:, :2], S[:, 2:]), np.maximum(S[:, :2], S[:, 2:])
        sh = [(0.0, 0.0)]
        if per:
            ty = [0.0] if per[1] is None else [-2 * math.pi * per[1], 0.0, 2 * math.pi * per[1]]
            sh = [(x * 2 * math.pi * per[0], y) for x in (-1, 0, 1) for y in ty]
        for s in sh:
            s = np.array(s); hit = {}
            if (lo.min(0) + s > hi.max(0)).any() or (hi.max(0) + s < lo.min(0)).any():
                continue
            for i in range(0, len(S), 512):
                ov = ((lo[i:i + 512, None] <= hi[None] + s) & (hi[i:i + 512, None] >= lo[None] + s)).all(2)
                I, J = np.nonzero(ov); I = I + i; ok = idx[I] < idx[J] if not s.any() else idx[I] != idx[J]; I, J = I[ok], J[ok]
                if not len(I):
                    continue
                a0, d = S[I, :2], S[I, 2:] - S[I, :2]; w = S[J, :2] + s - a0; g = S[J, 2:] - S[J, :2]; den = d[:, 0] * g[:, 1] - d[:, 1] * g[:, 0]
                with np.errstate(all='ignore'):
                    x = (w[:, 0] * g[:, 1] - w[:, 1] * g[:, 0]) / den; t = (w[:, 0] * d[:, 1] - w[:, 1] * d[:, 0]) / den
                z = (np.abs(den) > 1e-14) & (x >= 0) & (x <= 1) & (t >= 0) & (t <= 1)
                for q, ii, jj in zip((a0 + x[:, None] * d)[z], I[z], J[z]):
                    hit.setdefault((idx[ii], idx[jj]), []).append(q)
            for (i, j), qs in hit.items():
                PA, PB = seg[i], seg[j] + s
                co = [p for p in (PA[0], PA[-1]) if min(np.linalg.norm(p - PB[0]), np.linalg.norm(p - PB[-1])) < 1e-4]
                qs = [q for q in qs if all(np.linalg.norm(q - p) > tol for p in co)]
                if not qs:
                    continue
                wd = min(_lens(PA, PB, qs + co), _lens(PB, PA, qs + co))
                if wd > max(near if co and near is not None else tol, BIG if sm else 0.0):
                    out.append((fi, ids[i], ids[j], wd))
    return out


def around(b, faces):
    """The given faces and all that share a corner with them."""
    E = b['E']; vs = {v for f in faces for L in b['F'][f]['loops'] for e, _ in L for v in E[e]}
    return [i for i, f in enumerate(b['F']) if any(E[e][0] in vs or E[e][1] in vs for L in f['loops'] for e, _ in L)]


def worse(old, gone, new, made, tol=CROSS, small=SMALL, at=None):
    """Why the faces `made` of body `new` are worse than the faces `gone` of `old` they replace ('' = they are not).
    at: list that takes the end points of the edges that cross."""
    X = crossings(new, around(new, made), tol, small, NEAR)
    if not X:
        return ''
    Y = crossings(old, around(old, gone), tol, small, NEAR)
    if sum(x[3] for x in X) <= sum(y[3] for y in Y) + tol:
        return ''
    if at is not None:
        at += [new['V'][v] for x in X for e in x[1:3] for v in new['E'][e]]
    return 'the outline of a face would cross itself by %.3f mm' % max(x[3] for x in X)
