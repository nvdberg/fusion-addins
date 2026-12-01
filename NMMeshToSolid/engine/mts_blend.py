#!/usr/bin/env python
"""mts_blend.py: leftover facet areas -> fitted free-form faces.  Last engine step (after mts_torus.py).

What is left faceted after the cylinder / cone / fillet steps are blends that are no exact shape: variable fillets,
lofted transitions, sculpted areas.  Here every such area (small flat faces that meet at under ~20 degrees) becomes
ONE smooth bicubic B-spline face fitted through the mesh corners of the area.  The outline of the area is not touched:
the new face keeps the edges the neighbours already use, so nothing next to it moves.

Rules (never make things worse):
  - an area is cut into patches that can be seen from one side (normals within CONE of the patch direction);
  - the fitted face must pass every mesh corner within VTOL and stay within FTOL of the flat faces it replaces,
    otherwise the patch stays faceted (a real crease between two flats fails this test and is left alone);
  - on any error the body is passed through unchanged.

Face written:  {'nurbs': {'nu', 'nv', 'ku', 'kv', 'cp'}, 'o', 'n', 'loops', 'area'}   cp is u-major, mm, degree 3 x 3.
"""
import pickle
import argparse, copy, json, math
from collections import defaultdict
import numpy as np
import mts_check
import mts_border
import mts_fast
import scipy.sparse as sp
from scipy.interpolate import BSpline
from scipy.sparse.linalg import spsolve
from mts_torus import Body, frame

SOFT = 0.94                                # cos of the largest angle between two faces of one blend area (~20 deg)
CONE = math.cos(math.radians(50.0))        # a patch holds faces within this angle of its direction
VTOL = 0.01                                # mm: fitted face to mesh corner
FTOL = 0.08                                # mm: fitted face to the flat faces it replaces (fuse 0.05 + margin)
SAG = 0.05                                 # mm: width x turn / 8 above this -> a design flat, not a facet
WF = 0.15                                  # weight of the points on the flats in the fit (corners = 1)
MINF = 3                                   # fewer faces than this is not a blend
CTOL = 0.015                               # mm: fitted face to the curved parts of its outline
MAXCP = 6000                               # control points per face
LAM = 3e-3                                 # smoothing weight (fills the parts of the net that carry no data)


def width(B, f):
    """Rough width of a flat face: 2 x area / outline length."""
    per = sum(float(np.linalg.norm(B.V[B.E[e][0]] - B.V[B.E[e][1]])) for L in B.F[f]['loops'] for e, _ in L)
    return 2.0 * float(B.F[f].get('area', 0.0)) / max(per, 1e-9)


def areas(B):
    """Blend areas: connected sets of flat faces joined at under ~20 degrees (not coplanar)."""
    par = {}

    def root(x):
        while par.setdefault(x, x) != x:
            par[x] = par[par[x]]; x = par[x]
        return x
    soft = defaultdict(set); pairs = []; turn = defaultdict(float)
    for e, v in B.ef.items():
        if len(v) == 2 and v[0] != v[1] and B.plane(v[0]) and B.plane(v[1]) and 'nurbs' not in B.F[v[0]] and 'nurbs' not in B.F[v[1]]:
            d = float(B.N[v[0]] @ B.N[v[1]])
            if SOFT < d < 0.99999:
                th = math.acos(min(1.0, d)); pairs.append(v)
                turn[v[0]] = max(turn[v[0]], th); turn[v[1]] = max(turn[v[1]], th)
    # a facet of a curved surface is narrow for the angle it turns; a wide face that turns a real angle is a design flat
    facet = {f: width(B, f) * th / 8.0 <= SAG for f, th in turn.items()}
    for a, b in pairs:
        if facet[a] and facet[b]:
            par[root(a)] = root(b); soft[a].add(b); soft[b].add(a)
    G = defaultdict(list)
    for x in list(par):
        G[root(x)].append(x)
    return [sorted(g) for g in G.values() if len(g) >= 3], soft


def patches(B, G, soft):
    """Cut one area into patches whose faces all look roughly the same way (so each is a height field)."""
    left = set(G); out = []
    ar = {f: float(B.F[f].get('area', 0.0)) for f in G}
    while left:
        s = max(left, key=lambda f: ar[f]); n0 = B.N[s]
        P = [s]; left.discard(s); q = [s]
        while q:
            f = q.pop()
            for o in soft[f]:
                if o in left and float(B.N[o] @ n0) >= CONE:
                    left.discard(o); P.append(o); q.append(o)
        # second pass with the patch's own mean direction keeps it one-sided
        n = sum(B.N[f] * max(ar[f], 1e-9) for f in P); n /= np.linalg.norm(n)
        bad = [f for f in P if float(B.N[f] @ n) < 0.5]
        if bad:
            P = [f for f in P if f not in bad]; left.update(bad)
            P = connected(P, soft)
            for extra in P[1:]:
                left.update(extra)
            P = P[0] if P else []
        if P:
            out.append(sorted(P))
    return out


def connected(P, soft):
    S = set(P); comps = []
    while S:
        s = S.pop(); c = [s]; q = [s]
        while q:
            f = q.pop()
            for o in soft[f]:
                if o in S:
                    S.discard(o); c.append(o); q.append(o)
        comps.append(c)
    return sorted(comps, key=len, reverse=True)


def outline(B, P):
    """Boundary loops of the union of the faces P, as lists of [edge, opposite]."""
    S = set(P); co = []
    for f in P:
        for L in B.F[f]['loops']:
            for e, o in L:
                others = [x for x in B.ef[e] if x != f]
                if len(B.ef[e]) == 2 and others and others[0] in S:
                    continue                                   # inside the patch
                if len(B.ef[e]) == 2 and not others:           # both sides of the edge are this same face: a slit
                    raise ValueError('slit edge')
                co.append((e, bool(o)))
    out = defaultdict(list)
    for e, o in co:
        i, j = B.E[e]
        out[j if o else i].append((e, o))
    loops = []; n = len(co)
    while any(out.values()):
        v0 = next(v for v, l in out.items() if l)
        L = []; v = v0
        while True:
            if not out[v]:
                raise ValueError('open outline')
            e, o = out[v].pop(); L.append([e, o])
            i, j = B.E[e]; v = i if o else j
            if v == v0:
                break
        loops.append(L)
    if sum(len(L) for L in loops) != n:
        raise ValueError('outline does not close')
    return loops


def tensor(x, y, ku, kv):
    """Sparse design matrix of the bicubic B-spline basis at the points (x, y); column = i * nv + j."""
    Bu = BSpline.design_matrix(x, ku, 3).tocsr(); Bv = BSpline.design_matrix(y, kv, 3).tocsr()
    m = len(x); nv = Bv.shape[1]
    iu = Bu.indices.reshape(m, 4); du = Bu.data.reshape(m, 4)
    iv = Bv.indices.reshape(m, 4); dv = Bv.data.reshape(m, 4)
    cols = (iu[:, :, None] * nv + iv[:, None, :]).reshape(m, 16)
    vals = (du[:, :, None] * dv[:, None, :]).reshape(m, 16)
    rows = np.repeat(np.arange(m), 16)
    return sp.csr_matrix((vals.ravel(), (rows, cols.ravel())), shape=(m, Bu.shape[1] * nv))


def knots(lo, hi, n):
    return np.concatenate([[lo] * 3, np.linspace(lo, hi, n + 1), [hi] * 3])


def rough(nu, nv):
    """Second differences of the control net (u, v and twist): the smoothing term."""
    idx = np.arange(nu * nv).reshape(nu, nv); R = []
    def rows(a, b, c, w=(1.0, -2.0, 1.0)):
        k = a.size
        return sp.csr_matrix((np.concatenate([np.full(k, w[0]), np.full(k, w[1]), np.full(k, w[2])]),
                              (np.tile(np.arange(k), 3), np.concatenate([a.ravel(), b.ravel(), c.ravel()]))), shape=(k, nu * nv))
    if nu >= 3:
        R.append(rows(idx[:-2], idx[1:-1], idx[2:]))
    if nv >= 3:
        R.append(rows(idx[:, :-2], idx[:, 1:-1], idx[:, 2:]))
    a, b, c, d = idx[:-1, :-1], idx[1:, :-1], idx[:-1, 1:], idx[1:, 1:]
    k = a.size
    R.append(sp.csr_matrix((np.concatenate([np.full(k, 1.0), np.full(k, -1.0), np.full(k, -1.0), np.full(k, 1.0)]),
                            (np.tile(np.arange(k), 4), np.concatenate([a.ravel(), b.ravel(), c.ravel(), d.ravel()]))), shape=(k, nu * nv)))
    return sp.vstack(R).tocsr()


_INSIDE = {}


def _cx(a, b):
    """Cross product of two single vectors (np.cross is slow for these)."""
    return np.array((a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]))


def _copy(b):
    """Deep copy of a body (pickle is several times faster than copy.deepcopy on these nested lists)."""
    try:
        return pickle.loads(pickle.dumps(b, -1))
    except Exception:
        return copy.deepcopy(b)


def inside(segs, nf, step, kmax=40):
    """A few points inside a flat face (cached: the same face is asked for again and again)."""
    k = (segs.tobytes(), np.asarray(nf, float).tobytes(), float(step), kmax)
    r = _INSIDE.get(k)
    if r is None:
        if len(_INSIDE) > 200000:
            _INSIDE.clear()
        r = _INSIDE[k] = _inside(segs, nf, step, kmax)
    return list(r)


def _inside(segs, nf, step, kmax=40):
    """A few points inside a flat face (outline given as segments, holes allowed): grid points that pass the even-odd test."""
    U, W = frame(nf); o = segs[0, 0]
    a = (segs[:, 0] - o) @ np.array([U, W]).T; b = (segs[:, 1] - o) @ np.array([U, W]).T
    lo = np.minimum(a, b).min(0); hi = np.maximum(a, b).max(0)
    kx = int(min(kmax, max(3, math.ceil((hi[0] - lo[0]) / step)))); ky = int(min(kmax, max(3, math.ceil((hi[1] - lo[1]) / step))))
    gx = lo[0] + (np.arange(kx) + 0.5) / kx * (hi[0] - lo[0]); gy = lo[1] + (np.arange(ky) + 0.37) / ky * (hi[1] - lo[1])
    if mts_fast.HAVE:
        return [o + xq * U + yq * W for xq, yq in mts_fast.inside_grid(np.ascontiguousarray(a), np.ascontiguousarray(b), gx, gy)]
    out = []
    for yq in gy:
        s = (a[:, 1] > yq) != (b[:, 1] > yq)
        if not s.any():
            continue
        xc = a[s, 0] + (yq - a[s, 1]) / (b[s, 1] - a[s, 1]) * (b[s, 0] - a[s, 0])
        for xq in gx:
            if int((xc > xq).sum()) % 2 == 1 and np.abs(xc - xq).min() > 1e-6:
                out.append(o + xq * U + yq * W)
    return out


def segments(B, f):
    """Outline of face f: (segments m x 2 x 3 with curved edges as 8 chords, 'edge is straight' flags).  Kept per body."""
    memo = B.__dict__.setdefault('_segs', {})
    r = memo.get(f)
    if r is None:
        C = B.b.get('C', {}); out = []; st = []
        for L in B.F[f]['loops']:
            for e, _ in L:
                if C.get(str(e)):
                    p = mts_check.edge_points(B.b, e, 9); out += [p[k:k + 2] for k in range(8)]; st += [False] * 8
                else:
                    out.append(B.V[list(B.E[e])]); st.append(True)
        r = memo[f] = (np.ascontiguousarray(np.array(out, float)), np.array(st, bool))
    return r


_FITS = {}


def _ladder(x, y, h, w2, hard, ctol, x0, x1, y0, y1, nlam):
    """Finer and finer nets until the surface passes the points marked hard (1 corner, 2 point on a curved border).
    Returns (worst corner, worst border point, nu, nv, ku, kv, control heights) of the best net."""
    hstep = max(x1 - x0, y1 - y0) / 3.0; best = None
    k1 = hard == 1; k2 = hard == 2; hk = hard > 0; xh, yh, hh = x[hk], y[hk], h[hk]; h1, h2 = k1[hk], k2[hk]
    while True:
        nu = max(1, int(math.ceil((x1 - x0) / hstep))); nv = max(1, int(math.ceil((y1 - y0) / hstep)))
        if (nu + 3) * (nv + 3) > MAXCP:
            break
        ku, kv = knots(x0, x1, nu), knots(y0, y1, nv); NU, NV = nu + 3, nv + 3
        nr = max(NU - 2, 0) * NV + NU * max(NV - 2, 0) + (NU - 1) * (NV - 1)
        lam = LAM * math.sqrt(nlam / max(nr, 1))
        if mts_fast.HAVE:
            n = NU * NV; bw = 3 * NV + 3; ab = np.zeros((bw + 1, n), order='F'); c = np.zeros(n)
            mts_fast.bl_normal(ab, c, x, y, h, w2, ku, kv, nu, nv); mts_fast.bl_rough(ab, NU, NV, lam * lam)
            if not mts_fast.bl_chol(ab, c, n, bw):
                break
            d = np.abs(mts_fast.bl_eval(c, xh, yh, ku, kv, nu, nv) - hh)
        else:
            A = tensor(x, y, ku, kv); R = rough(NU, NV); D = sp.diags(w2)
            c = spsolve((A.T @ D @ A + (lam * lam) * (R.T @ R)).tocsc(), A.T @ (w2 * h))
            d = np.abs(tensor(xh, yh, ku, kv) @ c - hh)
        ev = float(d[h1].max()); eb = float(d[h2].max()) if h2.any() else 0.0
        sc = max(ev, eb * VTOL / ctol)
        if best is None or sc < best[0]:
            best = (sc, ev, eb, nu, nv, ku, kv, c)
        if sc <= VTOL:
            break
        hstep /= 1.5
    return best[1:] if best else None


def fit(B, P):
    """Fit one bicubic B-spline height field through the corners of the faces P (and the curved parts of their outline).
    Returns (face dict or None, note, faces the best surface could not follow)."""
    ar = np.array([max(float(B.F[f].get('area', 0.0)), 1e-9) for f in P])
    sg = [segments(B, f) for f in P]; S = np.concatenate([g[0] for g in sg]); st = np.concatenate([g[1] for g in sg])
    key = (S.tobytes(), st.tobytes(), B.N[P].tobytes(), ar.tobytes())
    r = _FITS.get(key)
    if r is None:
        r = _FITS[key] = _fit(B, P, ar, sg, S, st)
        if len(_FITS) > 20000:
            _FITS.clear()
    face, note, bad = r
    if face is not None:
        face = dict(face, loops=outline(B, P))
    return face, note, {P[i] for i in bad}


def _fit(B, P, ar, sg, S, st):
    n = (B.N[P] * ar[:, None]).sum(0); n /= np.linalg.norm(n)
    U, W = frame(n)
    if float(_cx(U, W) @ n) < 0:
        W = -W
    vs = sorted({v for f in P for v in B.fv(f)})
    X = B.V[vs]; o = X.mean(0)
    # points on the curved edges of the patch's own outline: the surface must reach out to them and pass through them
    S_ = set(P); C = B.b.get('C', {})
    cv = [mts_check.edge_points(B.b, e, 9)[1:-1] for e in sorted({e for f in P for L in B.F[f]['loops'] for e, _ in L if C.get(str(e))})
          if sum(g in S_ for g in B.ef[e]) == 1]
    cv = np.concatenate(cv) if cv else np.zeros((0, 3))
    H = np.concatenate([X, cv])
    x, y = (H - o) @ U, (H - o) @ W
    if np.ptp(x) < np.ptp(y):                                  # the shorter way round makes the narrower band: much faster
        U, W = W, -U; x, y = (H - o) @ U, (H - o) @ W
    # points on the flat faces: the middle of every straight edge and a grid inside each face.  One set steers the fit,
    # a second, finer and shifted set only tests it (the surface must not ripple where no corner holds it)
    ext = max(float(np.ptp(x)), float(np.ptp(y)), 1e-6); sp0 = ext / 80.0
    ptr = np.r_[0, np.cumsum([len(g[0]) for g in sg])].astype(np.int64); sf = np.repeat(np.arange(len(P)), np.diff(ptr))
    if mts_fast.HAVE:
        NN = np.ascontiguousarray(B.N[P]); g1, _ = mts_fast.inside_many(S, ptr, NN, sp0, 40); g2, w2_ = mts_fast.inside_many(S, ptr, NN, sp0 * 0.61, 60)
    else:
        g1 = [inside(g[0], B.N[f], sp0) for g, f in zip(sg, P)]; g2 = [inside(g[0], B.N[f], sp0 * 0.61, 60) for g, f in zip(sg, P)]
        w2_ = np.repeat(np.arange(len(P)), [len(q) for q in g2]); g1 = np.array([p for q in g1 for p in q]).reshape(-1, 3); g2 = np.array([p for q in g2 for p in q]).reshape(-1, 3)
    T = S[st]; chk = np.concatenate([T.mean(1), g1])
    tst = np.concatenate([0.75 * T[:, 0] + 0.25 * T[:, 1], 0.25 * T[:, 0] + 0.75 * T[:, 1], g2]); own = np.concatenate([sf[st], sf[st], w2_])
    D = np.concatenate([H, chk]) - o; px, py, ph = D @ U, D @ W, D @ n
    w2 = np.ones(len(D)); w2[len(H):] = WF * WF; hard = np.zeros(len(D), np.int8); hard[:len(X)] = 1; hard[len(X):len(H)] = 2
    m = 0.02 * ext + 0.01
    x0, x1, y0, y1 = x.min() - m, x.max() + m, y.min() - m, y.max() + m
    best = _ladder(px, py, ph, w2, hard, CTOL, x0, x1, y0, y1, len(X))
    if best is None:
        return None, 'no net could be solved', []
    ev, eb, nu, nv, ku, kv, c = best
    ce = lambda Q: np.abs((mts_fast.bl_eval(c, (Q - o) @ U, (Q - o) @ W, ku, kv, nu, nv) if mts_fast.HAVE else tensor((Q - o) @ U, (Q - o) @ W, ku, kv) @ c) - (Q - o) @ n)
    rt = ce(tst); ef = max(float(ce(chk).max()), float(rt.max())); bad = sorted({int(own[i]) for i in np.nonzero(rt > FTOL)[0]})
    if ev > VTOL:
        return None, 'no smooth face passes its %d mesh corners (best %.3f mm off)' % (len(vs), ev), bad
    if eb > FTOL:
        return None, 'a smooth face would leave its curved outline by %.3f mm' % eb, bad
    if ef > FTOL:
        return None, 'a smooth face would leave the flat faces by %.3f mm (a real crease?)' % ef, bad
    gu = np.array([ku[i + 1:i + 4].mean() for i in range(nu + 3)]); gv = np.array([kv[j + 1:j + 4].mean() for j in range(nv + 3)])
    c = c.reshape(nu + 3, nv + 3)
    cp = (o + gu[:, None, None] * U + gv[None, :, None] * W + c[:, :, None] * n).round(7).reshape(-1, 3).tolist()
    face = {'o': o.round(6).tolist(), 'n': n.round(9).tolist(), 'loops': [], 'area': float(ar.sum()),
            'nurbs': {'nu': nu + 3, 'nv': nv + 3, 'cp': cp,
                      'ku': ((ku - x0) / (x1 - x0)).round(12).tolist(), 'kv': ((kv - y0) / (y1 - y0)).round(12).tolist()}}
    return face, '%d flat faces -> 1 smooth face (%d x %d net, corners within %.4f mm, flats within %.3f mm%s)' % (
        len(P), nu + 3, nv + 3, ev, ef, ', curved outline within %.3f mm' % eb if len(cv) else ''), []


PEPS = 0.01                                # mm: a corner this close to a border's plane counts as on it
PFRAC = 0.6                                # a border is "straight" when this share of its length lies on one plane
PDEV = 0.03                                # mm: only borders that leave their plane by more than this are re-cut


def _poly_area(P):
    c = P.mean(0); return 0.5 * float(np.linalg.norm(sum(_cx(P[k] - c, P[(k + 1) % len(P)] - c) for k in range(len(P)))))


def cut_pair(b, A, B_, ef):
    """Border between patches A and B_ of one blend area: where it runs on one plane for most of its length but
    staircases along facet edges for the rest (it can only follow existing edges), cut the facets in the stair zone
    along that plane, so the border runs straight.  Returns (A', B', note) with b changed in place, or None (b untouched
    unless a cut was started: the caller works on a copy)."""
    V = [np.array(v, float) for v in b['V']]; E = b['E']; F = b['F']; C = b.get('C', {})
    SA, SB = set(A), set(B_)
    lv = lambda f: [E[e][1] if o else E[e][0] for e, o in F[f]['loops'][0]]
    bord = [e for e, fs in ef.items() if len(fs) == 2 and ((fs[0] in SA and fs[1] in SB) or (fs[0] in SB and fs[1] in SA))]
    if len(bord) < 3:
        return None
    seg = np.array([[V[E[e][0]], V[E[e][1]]] for e in bord]); d = seg[:, 1] - seg[:, 0]; L = np.linalg.norm(d, axis=1)
    bv = sorted({v for e in bord for v in E[e]}); P = np.array([V[v] for v in bv]); cand = []
    # candidate 1: a straight border -> the plane through its line and the surface normal there
    w, U = np.linalg.eigh((d[:, :, None] * d[:, None, :] / np.maximum(L, 1e-12)[:, None, None]).sum(0)); a = U[:, 2]
    par = np.abs(d @ a) > 0.999 * L
    if par.any():
        k0 = int(np.argmax(np.where(par, L, 0.0))); p0 = seg[k0].mean(0)
        near = [k for k in range(len(bord)) if par[k] and np.linalg.norm(_cx(seg[k].mean(0) - p0, a)) < PEPS]
        m0 = np.cross(a, sum(np.array(F[f]['n'], float) * L[k] for k in near for f in ef[bord[k]]))
        if np.linalg.norm(m0) > 1e-9:
            cand.append((p0, m0 / np.linalg.norm(m0)))
    # candidate 2: a flat (not straight) border -> the plane it lies on
    keep = np.ones(len(P), bool)
    for _ in range(6):
        c = P[keep].mean(0); w, U = np.linalg.eigh(np.cov((P[keep] - c).T)); r = np.abs((P - c) @ U[:, 0])
        keep = r <= max(PEPS, np.quantile(r, 0.6))
    if keep.sum() >= 4 and w[1] > 0.2 ** 2:
        cand.append((c, U[:, 0]))
    cen = lambda f: np.mean([V[v] for v in lv(f)], axis=0)
    for p, m in cand:
        s = {}
        def sd(v):
            if v not in s:
                s[v] = float((V[v] - p) @ m)
            return s[v]
        on = np.array([abs(sd(E[e][0])) <= PEPS and abs(sd(E[e][1])) <= PEPS for e in bord])
        dev = [v for v in bv if abs(sd(v)) > PEPS]
        if not dev or L[on].sum() < PFRAC * L.sum():
            continue
        smax = max(abs(sd(v)) for v in dev)
        if smax < PDEV or smax > min(2.0, 0.15 * L.sum()):       # nothing to do / not a staircase but a real turn
            continue
        sa = [float((cen(f) - p) @ m) for k in range(len(bord)) if on[k] for f in ef[bord[k]] if f in SA]
        sb = [float((cen(f) - p) @ m) for k in range(len(bord)) if on[k] for f in ef[bord[k]] if f in SB]
        if sa and sb and (all(x > 0 for x in sa) and all(x < 0 for x in sb) or all(x < 0 for x in sa) and all(x > 0 for x in sb)):
            break
    else:
        return None
    sgA = 1.0 if sa[0] > 0 else -1.0
    # the stair zone: facets on the wrong side of the plane, reached from the border's off-plane edges
    def wrong(f):
        if len(F[f]['loops']) != 1:
            return False
        x = [sd(v) * (sgA if f in SA else -sgA) for v in lv(f)]
        return min(x) < -PEPS and min(x) >= -(smax + PEPS)
    st = [f for k, e in enumerate(bord) if not on[k] for f in ef[e] if wrong(f)]; zs = set(st)
    while st:
        f = st.pop()
        for e, _ in F[f]['loops'][0]:
            for g in ef[e]:
                if g not in zs and (g in SA or g in SB) and wrong(g):
                    zs.add(g); st.append(g)
    zone = sorted(zs)
    newA, newB = set(SA), set(SB); nsplit = 0

    def split_edge(e, i, j):
        if C.get(str(e)):
            raise ValueError('curved edge in the cut')
        x = V[i] + (V[j] - V[i]) * (sd(i) / (sd(i) - sd(j)))
        wv = len(V); V.append(x); b['V'].append(x.tolist()); s[wv] = 0.0
        e2 = len(E); a0, a1 = E[e]; E[e] = [a0, wv]; E.append([wv, a1]); ef[e2] = list(ef[e])
        for g in ef[e]:
            for Lp in F[g]['loops']:
                for k, (ee, o) in enumerate(Lp):
                    if ee == e:
                        Lp[k:k + 1] = [[e2, o], [e, o]] if o else [[e, o], [e2, o]]; break

    for f in zone:
        side = [0 if abs(sd(v)) <= PEPS else (1 if sd(v) * sgA > 0 else -1) for v in lv(f)]
        if 1 in side and -1 in side:                           # straddles the plane: cut it
            for e, o in list(F[f]['loops'][0]):
                i, j = E[e]
                if abs(sd(i)) > PEPS and abs(sd(j)) > PEPS and sd(i) * sd(j) < 0:
                    split_edge(e, i, j)
            Lp = F[f]['loops'][0]; vs = lv(f); cut = [k for k, v in enumerate(vs) if abs(sd(v)) <= PEPS]
            if len(cut) != 2 or cut[1] - cut[0] < 2 or cut[0] + len(vs) - cut[1] < 2:
                raise ValueError('face is not cut in two by the plane')
            k1, k2 = cut; en = len(E); E.append([vs[k1], vs[k2]])
            L1 = [list(x) for x in Lp[k1:k2]] + [[en, True]]; L2 = [list(x) for x in Lp[k2:] + Lp[:k1]] + [[en, False]]
            g = len(F); F.append(dict(F[f], loops=[L2])); F[f]['loops'] = [L1]
            for e, _ in L2[:-1]:
                ef[e] = [g if x == f else x for x in ef[e]]
            ef[en] = [f, g]; own = f in newA
            for q in (f, g):
                P = np.array([V[v] for v in lv(q)]); F[q]['area'] = _poly_area(P); F[q]['o'] = P.mean(0).round(6).tolist()
                sq = max((sd(v) * sgA for v in lv(q)), key=abs)
                newA.discard(q); newB.discard(q); (newA if sq > 0 else newB).add(q)
            nsplit += 1
        elif 1 in side or -1 in side:                          # wholly on one side: it belongs to that side's patch
            newA.discard(f); newB.discard(f); (newA if 1 in side else newB).add(f)
    if nsplit == 0 and newA == SA:
        return None
    for S_ in (newA, newB):                                    # each patch must stay one piece
        if len(S_) < MINF:
            raise ValueError('patch too small after the cut')
        st = [next(iter(S_))]; seen = set(st)
        while st:
            f = st.pop()
            for Lp in F[f]['loops']:
                for e, _ in Lp:
                    for g in ef[e]:
                        if g in S_ and g not in seen:
                            seen.add(g); st.append(g)
        if seen != S_:
            raise ValueError('patch falls apart after the cut')
    for e, fs in ef.items():                                   # the whole border now lies on the plane
        if len(fs) == 2 and ((fs[0] in newA and fs[1] in newB) or (fs[0] in newB and fs[1] in newA)):
            if any(abs(sd(v)) > PEPS for v in E[e]):
                raise ValueError('border still off its plane')
    return sorted(newA), sorted(newB), 'border between two smooth faces straightened (was %.2f mm off its line, %d facets cut)' % (smax, nsplit)


def straighten(b, plist, log):
    """Straighten the borders between the patches of each blend area (cut_pair).  Returns the body to go on with."""
    def efmap(b):
        ef = defaultdict(list)
        for fi, f in enumerate(b['F']):
            for Lp in f['loops']:
                for e, _ in Lp:
                    ef[e].append(fi)
        return ef
    ef = efmap(b)
    for ps in plist:
        for i in range(len(ps)):
            for j in range(i + 1, len(ps)):
                if not any(g in set(ps[j]) for f in ps[i] for Lp in b['F'][f]['loops'] for e, _ in Lp for g in ef[e]):
                    continue
                trial = _copy(b); ef2 = efmap(trial)
                try:
                    r = cut_pair(trial, ps[i], ps[j], ef2)
                except Exception as ex:
                    r = None; log.append('border not straightened (%s)' % ex)
                if r:
                    b, ef = trial, ef2; ps[i], ps[j] = r[0], r[1]; log.append('blend: ' + r[2])
    return b


SLIVER = 0.02                              # a patch under this share of its neighbour's area is a sliver


def absorb(B, ps, log):
    """Slivers left over by the patch cut (a few facets between two big patches) join the neighbouring patch they share
    the longest border with, if one smooth face still fits the two together."""
    ar = lambda P: sum(float(B.F[f].get('area', 0.0)) for f in P)
    V = np.asarray(B.V, float); done = True
    while done:
        done = False
        for i in sorted(range(len(ps)), key=lambda i: ar(ps[i])):
            own = {f: j for j, P in enumerate(ps) for f in P}; sh = defaultdict(float)
            for f in ps[i]:
                for Lp in B.F[f]['loops']:
                    for e, _ in Lp:
                        for g in B.ef[e]:
                            if own.get(g, i) != i:
                                sh[own[g]] += float(np.linalg.norm(V[B.E[e][0]] - V[B.E[e][1]]))
            for j in sorted(sh, key=lambda j: -sh[j]):
                if ar(ps[i]) > SLIVER * ar(ps[j]):
                    continue
                try:
                    ok = fit(B, sorted(ps[i] + ps[j]))[0] is not None
                except Exception:
                    ok = False
                if ok:
                    log.append('blend: sliver of %d facets joined to the face next to it' % len(ps[i]))
                    ps[j] = sorted(ps[i] + ps[j]); del ps[i]; done = True; break
            if done:
                break
    return ps


def compact(b):
    """Drop the edges and corners no face uses any more."""
    ue = sorted({e for f in b['F'] for L in f['loops'] for e, _ in L}); em = {e: k for k, e in enumerate(ue)}
    uv = sorted({v for e in ue for v in b['E'][e]}); vm = {v: k for k, v in enumerate(uv)}
    C = b.get('C', {})
    b['C'] = {str(em[int(k)]): v for k, v in C.items() if int(k) in em}
    b['E'] = [[vm[b['E'][e][0]], vm[b['E'][e][1]]] for e in ue]
    b['V'] = [b['V'][v] for v in uv]
    for f in b['F']:
        f['loops'] = [[[em[e], o] for e, o in L] for L in f['loops']]
    return b


IAREA = 1.0                                # mm2: an island on a face smaller than this ...
IOFF = 0.05                                # mm: ... and nowhere further from the face than this is a flaw of the mesh


def _above(f, Q):
    """Distance of the points Q from the surface of face f (None: not a surface this step looks at)."""
    if 'nurbs' in f:
        nb = f['nurbs']; cp = np.array(nb['cp'], float).reshape(nb['nu'], nb['nv'], 3); n = np.array(f['n'], float)
        ku, kv = np.array(nb['ku'], float), np.array(nb['kv'], float)
        if len(ku) != nb['nu'] + 4 or len(kv) != nb['nv'] + 4:
            return None
        p0 = cp[0, 0]; U = cp[-1, 0] - p0; U = U - n * (U @ n); W = cp[0, -1] - p0; W = W - n * (W @ n); lu, lw = float(U @ U), float(W @ W)
        d = Q - p0; x, y = np.clip(d @ U / lu, 0, 1), np.clip(d @ W / lw, 0, 1)
        return np.abs(tensor(x, y, ku, kv) @ ((cp - p0) @ n).ravel() - d @ n)
    if any(k in f for k in mts_check.KINDS):
        return None
    return np.abs((Q - np.array(f['o'], float)) @ np.array(f['n'], float))


def islands(b):
    """A few crumbs of a flawed mesh (slivers pointing any way, under 1 mm2 in all) that lie on a smooth face leave a hole
    in it: the hole and the crumbs go.  Returns how many were dropped."""
    ef = defaultdict(list)
    for i, f in enumerate(b['F']):
        for L in f['loops']:
            for e, _ in L:
                ef[e].append(i)
    gone = set(); cut = 0
    for h, f in enumerate(b['F']):
        if h in gone or 'nurbs' not in f or len(f['loops']) < 2:
            continue
        own = [{e for e, _ in L} for L in f['loops']]; keep = []
        for k, L in enumerate(f['loops']):
            other = set().union(*(own[:k] + own[k + 1:])); G = {g for e in own[k] for g in ef[e] if g != h}; todo = list(G); ok = bool(G)
            while ok and todo:
                g = todo.pop(); q = b['F'][g]
                if len(G) > 60 or g in gone or any(x in q for x in mts_check.KINDS if x != 'nurbs'):
                    ok = False; break
                for e in {e for M in q['loops'] for e, _ in M}:
                    if e in other:
                        ok = False; break
                    for x in ef[e]:
                        if x != h and x not in G:
                            G.add(x); todo.append(x)
            if ok and sum(float(b['F'][g].get('area', 0.0)) for g in G) < IAREA:
                es = {e for g in G for M in b['F'][g]['loops'] for e, _ in M}
                d = _above(f, np.concatenate([mts_check.edge_points(b, e, 5) for e in es]))
                if d is not None and d.max() < IOFF:
                    gone |= G; cut += 1; continue
            keep.append(L)
        f['loops'] = keep
    if gone:
        b['F'] = [f for i, f in enumerate(b['F']) if i not in gone]
        compact(b)
    return cut


SPIKE = 0.5                                # mm: an outline that runs past its corner and back by less than this is tidied
SOFF = 0.01                                # mm: ... when the straight way lies on both faces within this


def _dist(f, Q):
    """Distance of the points Q from the surface of face f (None: unknown)."""
    for k in ('cyl', 'cone'):
        if k in f:
            c = f[k]; d = Q - np.array(c['o'], float); a = np.array(c['a'], float); t = d @ a; rho = np.linalg.norm(d - np.outer(t, a), axis=1)
            return np.abs(rho - c['r']) if k == 'cyl' else np.abs(rho - (c['r'] + t * math.tan(c['half']))) * math.cos(c['half'])
    if 'torus' in f or 'sphere' in f:
        return None
    return _above(f, Q)


def unspike(b):
    """Corners where only two straight edges meet, between the same two faces: an edge that runs a little past its end and
    comes back (zero-width spike) becomes one straight edge, and so do two edges in one line.  Returns how many."""
    E, C, F = b['E'], b.get('C', {}), b['F']; V = [np.array(v, float) for v in b['V']]; n = 0
    while True:
        ef = defaultdict(list)
        for i, f in enumerate(F):
            for k, L in enumerate(f['loops']):
                for e, _ in L:
                    ef[e].append((i, k))
        ve = defaultdict(list)
        for e in ef:
            for v in E[e]:
                ve[v].append(e)
        did = 0; busy = set()
        for v, es in ve.items():
            if len(es) != 2 or es[0] == es[1] or any(str(e) in C for e in es) or busy & set(es):
                continue
            e1, e2 = es
            if len(ef[e1]) != 2 or sorted(ef[e1]) != sorted(ef[e2]) or ef[e1][0][0] == ef[e1][1][0]:
                continue
            p, q = sum(E[e1]) - v, sum(E[e2]) - v; d1, d2 = V[p] - V[v], V[q] - V[v]; l1, l2 = np.linalg.norm(d1), np.linalg.norm(d2)
            if v in (p, q) or min(l1, l2) < 1e-9:
                continue
            cs = float(d1 @ d2) / (l1 * l2); spike = cs > 0.0 and min(l1, l2) < SPIKE; flat = cs < -1 + 1e-9
            if not (spike or flat):
                continue
            pos = []                                          # the two edges follow each other in both outlines
            for i, k in ef[e1]:
                L = F[i]['loops'][k]; ks = [e for e, _ in L]; a, c = ks.index(e1), ks.index(e2); m = len(L)
                if m < 4 or (a - c) % m not in (1, m - 1):
                    break
                pos.append((i, k))
            if len(pos) != 2:
                continue
            if p != q:
                if any(sorted(E[e]) == sorted((p, q)) for i, k in pos for L in F[i]['loops'] for e, _ in L):
                    continue
                Q = V[p] + np.linspace(0, 1, 9)[:, None] * (V[q] - V[p])
                ds = [_dist(F[i], Q) for i, _ in pos]
                if any(d is None or d.max() > SOFF for d in ds):
                    continue
            for i, k in pos:
                L = F[i]['loops'][k]; ks = [e for e, _ in L]; a, c = ks.index(e1), ks.index(e2); m = len(L)
                if (c - a) % m != 1:
                    a, c = c, a                               # a first, c next
                if p == q:
                    F[i]['loops'][k] = [x for j, x in enumerate(L) if j not in (a, c)]
                    continue
                x0 = E[L[a][0]][1 if L[a][1] else 0]          # corner the walk starts from
                new = [e1, x0 != p]
                F[i]['loops'][k] = [new if j == a else x for j, x in enumerate(L) if j != c]
            if p != q:
                E[e1] = [p, q]
            for i, _ in pos:
                for L in F[i]['loops']:
                    busy.update(e for e, _ in L)
            did += 1
        n += did
        if not did:
            break
    if n:
        compact(b)
    return n


def tighter(B, P, soft, deg):
    """The faces P in groups that hang together at under `deg` degrees (cut along the sharper lines inside the patch)."""
    c = math.cos(math.radians(deg)); S = set(P)
    return connected(P, {f: {o for o in soft[f] if o in S and float(B.N[f] @ B.N[o]) >= c} for f in P})


def halves(B, P, soft):
    """The faces P cut in two across their longest direction (half of the area on each side)."""
    X = np.array([B.V[sorted(B.fv(f))].mean(0) for f in P]); ar = np.array([max(float(B.F[f].get('area', 0.0)), 1e-9) for f in P])
    m = (X * ar[:, None]).sum(0) / ar.sum()
    t = (X - m) @ np.linalg.svd((X - m) * np.sqrt(ar)[:, None], full_matrices=False)[2][0]
    o = np.argsort(t); th = t[o[min(int(np.searchsorted(np.cumsum(ar[o]), ar.sum() / 2)), len(P) - 1)]]
    A = [f for f, x in zip(P, t) if x < th]; Z = [f for f, x in zip(P, t) if x >= th]
    return connected(A, soft) + connected(Z, soft) if A and Z else [P]


def fit_area(B, ps, soft, log):
    """Smooth faces for the patches ps of one blend area.  A patch no smooth face fits is taken apart: first without the
    few faces the surface cannot follow, then along the sharper lines inside it, then in halves.  Single faces left over
    and very small pieces are then offered to the smooth face next to them.  Returns ([(faces, face dict, note)], left over)."""
    done = []; left = set()

    def tryfit(P):
        try:
            return fit(B, sorted(P))
        except Exception as ex:
            return None, '%s: %s' % (type(ex).__name__, ex), set()

    def join(P, Q):                                           # only faces that look roughly the same way
        S = sorted(P | Q); n = sum(B.N[f] * max(float(B.F[f].get('area', 0.0)), 1e-9) for f in S)
        n = n / max(float(np.linalg.norm(n)), 1e-12)
        return tryfit(S) if min(float(B.N[f] @ n) for f in S) >= 0.5 else (None, '', set())
    todo = [(P, 0) for P in ps]
    while todo:
        P, depth = todo.pop()
        if len(P) < MINF:
            left.update(P); continue
        face, note, bad = tryfit(P)
        if face is not None:
            done.append([set(P), face, note, depth > 0]); continue
        if bad and depth < 2 and len(bad) <= max(1, 0.06 * len(P)) and len(bad) < len(P):
            left.update(bad); cs = connected([f for f in P if f not in bad], soft)
        elif len(P) < 12 or depth > 7:
            left.update(P); log.append('blend of %d faces: %s, kept faceted' % (len(P), note)); continue
        else:
            for deg in (14, 10, 7):
                cs = tighter(B, P, soft, deg)
                if len(cs) > 1 and len(cs[0]) < 0.92 * len(P):
                    break
            else:
                cs = halves(B, P, soft)
                if len(cs) < 2:
                    left.update(P); log.append('blend of %d faces: %s, kept faceted' % (len(P), note)); continue
        todo += [(sorted(c), depth + 1) for c in cs]
    if not done or (not left and len(done) < 2):
        return [d[:3] for d in done], left
    # leftovers and crumbs: join the smooth face they share the longest border with, if it still fits
    V = np.asarray(B.V, float)

    def border(c, sets):
        sh = defaultdict(float); c = set(c)
        for f in c:
            for L in B.F[f]['loops']:
                for e, _ in L:
                    for g in B.ef[e]:
                        if g not in c:
                            for k, S in sets:
                                if g in S:
                                    sh[k] += float(np.linalg.norm(V[B.E[e][0]] - V[B.E[e][1]]))
        return sorted(sh, key=lambda k: -sh[k])
    tries = 0; moved = True
    while moved and tries < 400:
        moved = False
        small = [c for c in connected(sorted(left), soft)] if left else []
        for c in sorted(small, key=len):
            for k in border(c, [(k, d[0]) for k, d in enumerate(done)])[:3]:
                tries += 1; face, note, _ = join(done[k][0], set(c))
                if face is not None:
                    done[k] = [done[k][0] | set(c), face, note, done[k][3]]; left.difference_update(c); moved = True; break
    moved = True
    while moved and tries < 600:
        moved = False
        for i in sorted(range(len(done)), key=lambda i: len(done[i][0])):
            if len(done[i][0]) > 12 or not done[i][3]:         # only pieces of a patch that had to be taken apart
                continue
            for k in border(done[i][0], [(k, d[0]) for k, d in enumerate(done) if k != i])[:2]:
                tries += 1; face, note, _ = join(done[k][0], done[i][0])
                if face is not None:
                    done[k] = [done[k][0] | done[i][0], face, note, True]; del done[i]; moved = True; break
            if moved:
                break
    return [d[:3] for d in done], left


def run_body(b, straight=True):
    B = Body(b); log = []; gone = set(); new = []; nleft = 0
    G, soft = areas(B)
    plist = [patches(B, g, soft) for g in G]
    if straight:                                              # borders between two patches: straight, not a staircase
        plist = [absorb(B, ps, log) for ps in plist]
        b2 = straighten(b, plist, log)
        if b2 is not b:
            b = b2; B = Body(b); soft = areas(B)[1]
    for ps in plist:
        done, left = fit_area(B, ps, soft, log); nleft += len(left)
        for P, face, note in done:
            gone.update(P); new.append(face); log.append('blend: ' + note)
    if new:
        b['F'] = [f for i, f in enumerate(b['F']) if i not in gone] + new
        compact(b); c = islands(b)
        if c:
            log.append('blend: %d crumb%s of the mesh on a smooth face dropped' % (c, '' if c == 1 else 's'))
    return b, log, nleft


def run(J):
    rep = []
    for bi, b in enumerate(J['bodies']):
        keep = _copy(b)
        try:
            nb_, log, left = run_body(_copy(keep))
            if left or any(l.startswith('border not') for l in log):   # straightened borders must not cost a smooth face
                nb2, log2, left2 = run_body(_copy(keep), False)
                if left2 < 0.8 * left:
                    nb_, log, left = nb2, log2, left2
            log = [l for l in log if not l.startswith('border not')]
            if left:
                log.append('blend: %d small flat faces left as they are' % left)
            if any(f.get('nurbs') for f in nb_['F']):
                try:                                          # its borders: one spline instead of many short straight edges
                    c = _copy(nb_); n, n0, n1, kept = mts_border.join(c)
                    if n:
                        nb_ = compact(c); log.append('border: %d short edges -> %d smooth ones' % (n0, n1))
                except Exception as ex:
                    log.append('border: left as it was (%s: %s)' % (type(ex).__name__, ex))
            try:
                c = _copy(nb_); k = unspike(c)
                if k:
                    nb_ = c; log.append('blend: %d outline spike%s / split line%s made one straight edge' % (k, *('' if k == 1 else 's',) * 2))
            except Exception as ex:
                log.append('outlines left as they were (%s: %s)' % (type(ex).__name__, ex))
        except Exception as ex:                               # never make things worse
            nb_, log = keep, ['blend step failed (%s: %s), body left unchanged' % (type(ex).__name__, ex)]
        J['bodies'][bi] = nb_
        rep += ['%s: %s' % (nb_.get('name', bi), l) for l in log]
    J['blend_report'] = rep
    return J


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('body'); ap.add_argument('-o', required=True)
    a = ap.parse_args(); raw = open(a.body).read()
    try:
        J = run(json.loads(raw)); out = json.dumps(J)
    except Exception as ex:                                   # on any failure the input goes out unchanged
        J = json.loads(raw); J['blend_report'] = ['blend step failed (%s: %s), input passed through' % (type(ex).__name__, ex)]
        out = json.dumps(J)
    open(a.o, 'w').write(out); print('\n'.join(J['blend_report']))
