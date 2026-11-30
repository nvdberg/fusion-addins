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
import argparse, copy, json, math
from collections import defaultdict
import numpy as np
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


def inside(segs, nf, step, kmax=40):
    """A few points inside a flat face (outline given as segments, holes allowed): grid points that pass the even-odd test."""
    U, W = frame(nf); o = segs[0, 0]
    a = (segs[:, 0] - o) @ np.array([U, W]).T; b = (segs[:, 1] - o) @ np.array([U, W]).T
    lo = np.minimum(a, b).min(0); hi = np.maximum(a, b).max(0)
    kx = int(min(kmax, max(3, math.ceil((hi[0] - lo[0]) / step)))); ky = int(min(kmax, max(3, math.ceil((hi[1] - lo[1]) / step))))
    gx = lo[0] + (np.arange(kx) + 0.5) / kx * (hi[0] - lo[0]); gy = lo[1] + (np.arange(ky) + 0.37) / ky * (hi[1] - lo[1])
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


def fit(B, P):
    fit.bad = []                                           # faces the best surface could not follow (for a retry without them)
    """Fit one bicubic B-spline height field through the corners of the faces P.  Returns (face dict, note)."""
    ar = np.array([max(float(B.F[f].get('area', 0.0)), 1e-9) for f in P])
    n = (B.N[P] * ar[:, None]).sum(0); n /= np.linalg.norm(n)
    U, W = frame(n)
    if float(np.cross(U, W) @ n) < 0:
        W = -W
    vs = sorted({v for f in P for v in B.fv(f)})
    X = B.V[vs]; o = X.mean(0)
    x, y, h = (X - o) @ U, (X - o) @ W, (X - o) @ n
    # check points on the flat faces: face centre and the middle of every straight edge
    # points on the flat faces: the middle of every straight edge and a grid inside each face.  One set steers the fit,
    # a second, finer and shifted set only tests it (the surface must not ripple where no corner holds it)
    C = B.b.get('C', {}); chk = []; tst = []; own = []
    sp0 = max(float(np.ptp(x)), float(np.ptp(y)), 1e-6) / 80.0
    for f in P:
        segs = []
        for L in B.F[f]['loops']:
            for e, _ in L:
                segs.append(B.V[list(B.E[e])])
                if not C.get(str(e)):
                    chk.append(segs[-1].mean(0)); tst.append(0.75 * segs[-1][0] + 0.25 * segs[-1][1]); tst.append(0.25 * segs[-1][0] + 0.75 * segs[-1][1])
        segs = np.array(segs)
        chk += inside(segs, B.N[f], sp0); tst += inside(segs, B.N[f], sp0 * 0.61, 60)
        own += [f] * (len(tst) - len(own))
    chk = np.array(chk); cx, cy, ch = (chk - o) @ U, (chk - o) @ W, (chk - o) @ n
    tst = np.array(tst); tx, ty, th = (tst - o) @ U, (tst - o) @ W, (tst - o) @ n
    ex, ey = float(np.ptp(x)), float(np.ptp(y)); m = 0.02 * max(ex, ey) + 0.01
    x0, x1, y0, y1 = x.min() - m, x.max() + m, y.min() - m, y.max() + m
    hstep = max(x1 - x0, y1 - y0) / 3.0; best = None
    while True:
        nu = max(1, int(math.ceil((x1 - x0) / hstep))); nv = max(1, int(math.ceil((y1 - y0) / hstep)))
        if (nu + 3) * (nv + 3) > MAXCP:
            break
        ku, kv = knots(x0, x1, nu), knots(y0, y1, nv)
        A = tensor(x, y, ku, kv); R = rough(nu + 3, nv + 3)
        lam = LAM * math.sqrt(len(x) / max(R.shape[0], 1))
        A2 = tensor(cx, cy, ku, kv)                            # points on the flats hold the net where no corner does
        c = spsolve((A.T @ A + (WF * WF) * (A2.T @ A2) + (lam * lam) * (R.T @ R)).tocsc(), A.T @ h + (WF * WF) * (A2.T @ ch))
        ev = float(np.abs(A @ c - h).max())
        rt = np.abs(tensor(tx, ty, ku, kv) @ c - th)
        ef = max(float(np.abs(A2 @ c - ch).max()), float(rt.max()))
        if best is None or ev < best[0]:
            best = (ev, ef, nu, nv, ku, kv, c); fit.bad = sorted({own[i] for i in np.nonzero(rt > FTOL)[0]})
        if ev <= VTOL:
            break
        hstep /= 1.5
    ev, ef, nu, nv, ku, kv, c = best
    if ev > VTOL:
        return None, 'no smooth face passes its %d mesh corners (best %.3f mm off)' % (len(vs), ev)
    if ef > FTOL:
        return None, 'a smooth face would leave the flat faces by %.3f mm (a real crease?)' % ef
    gu = np.array([ku[i + 1:i + 4].mean() for i in range(nu + 3)]); gv = np.array([kv[j + 1:j + 4].mean() for j in range(nv + 3)])
    c = c.reshape(nu + 3, nv + 3)
    cp = [(o + gu[i] * U + gv[j] * W + c[i, j] * n).round(7).tolist() for i in range(nu + 3) for j in range(nv + 3)]
    face = {'o': o.round(6).tolist(), 'n': n.round(9).tolist(), 'loops': outline(B, P), 'area': float(ar.sum()),
            'nurbs': {'nu': nu + 3, 'nv': nv + 3, 'cp': cp,
                      'ku': ((ku - x0) / (x1 - x0)).round(12).tolist(), 'kv': ((kv - y0) / (y1 - y0)).round(12).tolist()}}
    return face, '%d flat faces -> 1 smooth face (%d x %d net, corners within %.4f mm, flats within %.3f mm)' % (len(P), nu + 3, nv + 3, ev, ef)


PEPS = 0.01                                # mm: a corner this close to a border's plane counts as on it
PFRAC = 0.6                                # a border is "straight" when this share of its length lies on one plane
PDEV = 0.03                                # mm: only borders that leave their plane by more than this are re-cut


def _poly_area(P):
    c = P.mean(0); return 0.5 * float(np.linalg.norm(sum(np.cross(P[k] - c, P[(k + 1) % len(P)] - c) for k in range(len(P)))))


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
        near = [k for k in range(len(bord)) if par[k] and np.linalg.norm(np.cross(seg[k].mean(0) - p0, a)) < PEPS]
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
                trial = copy.deepcopy(b); ef2 = efmap(trial)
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


def run_body(b, straight=True):
    B = Body(b); log = []; gone = set(); new = []
    G, soft = areas(B)
    plist = [patches(B, g, soft) for g in G]
    if straight:                                              # borders between two patches: straight, not a staircase
        plist = [absorb(B, ps, log) for ps in plist]
        b2 = straighten(b, plist, log)
        if b2 is not b:
            b = b2; B = Body(b); soft = areas(B)[1]
    for ps in plist:
        todo = [(P, 0) for P in ps]
        while todo:
            P, depth = todo.pop()
            if len(P) < MINF:
                continue
            try:
                face, note = fit(B, P); bad = set(fit.bad)
            except Exception as ex:
                face, note, bad = None, '%s: %s' % (type(ex).__name__, ex), set()
            if face is None:
                # a flat running into the blend: leave out the faces the surface cannot follow and try the rest again
                if bad and depth < 4 and len(bad) < len(P):
                    rest = [c for c in connected([f for f in P if f not in bad], soft) if len(c) >= MINF]
                    if rest:
                        todo += [(sorted(c), depth + 1) for c in rest]; continue
                log.append('blend of %d faces: %s, kept faceted' % (len(P), note)); continue
            gone.update(P); new.append(face); log.append('blend: ' + note)
    if new:
        b['F'] = [f for i, f in enumerate(b['F']) if i not in gone] + new
        compact(b)
    return b, log


def run(J):
    rep = []
    for bi, b in enumerate(J['bodies']):
        keep = copy.deepcopy(b)
        try:
            nb_, log = run_body(copy.deepcopy(keep))
            bad = sum('kept faceted' in l for l in log)
            if bad or any(l.startswith('border not') for l in log):   # straightened borders must not cost a smooth face
                nb2, log2 = run_body(copy.deepcopy(keep), False)
                if sum('kept faceted' in l for l in log2) < bad:
                    nb_, log = nb2, log2
                log = [l for l in log if not l.startswith('border not')]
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
