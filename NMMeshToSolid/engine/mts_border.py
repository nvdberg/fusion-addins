#!/usr/bin/env python
"""mts_border.py: smooth borders for free-form faces (runs at the end of mts_blend.py).

A fitted free-form face still meets its neighbours along the mesh edges: dozens of short straight edges, zigzagging
where two free-form faces meet.  Each such chain of edges becomes one cubic spline edge (or one straight line) that lies
on both faces.  Fewer and nicer edges, and Fusion builds the body much faster.

Only vertices that belong to exactly two edges, both between the same two faces, disappear; every other corner stays.
A chain is left alone when no spline keeps to both faces, or when the new edge would run into another edge.
"""
import math
import numpy as np
from scipy.interpolate import BSpline

import mts_check
import mts_fast

TTRUE = 0.004                              # mm: spline to face where the two faces really cross
TSOFT = 0.02                               # mm: ... where they meet smoothly (no sharp line to find)
DEV = 0.10                                 # mm: spline to the old border, one side an exact face (plane, cylinder, ...)
DEVN = 0.80                                # mm: ... between two free-form faces (their border is only a mesh zigzag)
CORNER = math.cos(math.radians(40.0))      # a turn of more than this is a corner, not a facet
NINT = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48)
ROUND = ('cyl', 'cone', 'torus', 'sphere')


class Surf:
    """Signed distance and normal of one face of a body dict."""

    def __init__(self, f):
        self.kind = next((k for k in ROUND + ('nurbs',) if f.get(k)), 'plane'); k = f.get(self.kind)
        self.o = np.array(f['o'] if self.kind in ('plane', 'nurbs') else k['o'], float)
        if self.kind == 'plane':
            n = np.array(f['n'], float); self.n = n / np.linalg.norm(n); self.U, self.W = mts_check._frame(self.n)
        elif self.kind == 'nurbs':
            self.nu, self.nv = k['nu'], k['nv']; cp = np.array(k['cp'], float).reshape(self.nu, self.nv, 3)
            n = np.array(f['n'], float); n /= np.linalg.norm(n); flat = lambda d: d - (d @ n) * n
            U = flat(cp[-1, 0] - cp[0, 0]); U /= np.linalg.norm(U); W = flat(cp[0, -1] - cp[0, 0]); W /= np.linalg.norm(W)
            self.n, self.U, self.W = n, U, W; D = cp - self.o
            self.x0, self.x1 = float(D[0, 0] @ U), float(D[-1, 0] @ U); self.y0, self.y1 = float(D[0, 0] @ W), float(D[0, -1] @ W)
            self.ku = self.x0 + np.array(k['ku'], float) * (self.x1 - self.x0); self.kv = self.y0 + np.array(k['kv'], float) * (self.y1 - self.y0)
            self.c = np.ascontiguousarray(D @ n).ravel()
            if not mts_fast.HAVE:
                C = self.c.reshape(self.nu, self.nv); self.C = C
        else:
            a = np.array(k.get('a', [0, 0, 1.0]), float); self.a = a / np.linalg.norm(a); self.r = float(k['r'])
            self.R = float(k.get('R', 0.0)); self.h = float(k.get('half', 0.0))

    def height(self, x, y):
        if mts_fast.HAVE:
            return mts_fast.bl_eval(self.c, np.ascontiguousarray(x), np.ascontiguousarray(y), self.ku, self.kv, self.nu - 3, self.nv - 3)
        A = BSpline.design_matrix(x, self.ku, 3).toarray(); B = BSpline.design_matrix(y, self.kv, 3).toarray()
        return np.einsum('ni,ij,nj->n', A, self.C, B)

    def dist(self, P):
        """(signed distances, unit normals, how far outside the fitted net)."""
        d = P - self.o
        if self.kind == 'plane':
            return d @ self.n, np.broadcast_to(self.n, P.shape), 0.0
        if self.kind == 'nurbs':
            x, y, z = d @ self.U, d @ self.W, d @ self.n
            out = max(0.0, self.x0 - x.min(), x.max() - self.x1, self.y0 - y.min(), y.max() - self.y1)
            e = 1e-5 * max(self.x1 - self.x0, self.y1 - self.y0)
            x = np.clip(x, self.x0 + 2 * e, self.x1 - 2 * e); y = np.clip(y, self.y0 + 2 * e, self.y1 - 2 * e)
            h = self.height(x, y); hx = (self.height(x + e, y) - self.height(x - e, y)) / (2 * e)
            hy = (self.height(x, y + e) - self.height(x, y - e)) / (2 * e); w = 1.0 / np.sqrt(1 + hx * hx + hy * hy)
            return (z - h) * w, (self.n - hx[:, None] * self.U - hy[:, None] * self.W) * w[:, None], out
        if self.kind == 'sphere':
            q = np.linalg.norm(d, axis=1); return q - self.r, d / np.maximum(q, 1e-12)[:, None], 0.0
        z = d @ self.a; v = d - z[:, None] * self.a; rho = np.linalg.norm(v, axis=1); e = v / np.maximum(rho, 1e-12)[:, None]
        if self.kind == 'cyl':
            return rho - self.r, e, 0.0
        if self.kind == 'cone':
            c, s = math.cos(self.h), math.sin(self.h); return (rho - self.r) * c - z * s, e * c - self.a * s, 0.0
        q = np.hypot(rho - self.R, z); m = np.maximum(q, 1e-12)
        return q - self.r, e * ((rho - self.R) / m)[:, None] + self.a * (z / m)[:, None], 0.0

    def flat(self, P):
        d = P - self.o; return np.c_[d @ self.U, d @ self.W]


def settle(P, A, B, it=4, mu=0.02):
    """Move the points P onto both faces (the mean of the two where they do not cross)."""
    for _ in range(it):
        da, na, _o = A.dist(P); db, nb, _o = B.dist(P); c = (na * nb).sum(1); m = 1 + mu
        det = m * m - c * c; la = (m * da - c * db) / det; lb = (m * db - c * da) / det
        P = P - la[:, None] * na - lb[:, None] * nb
    return P


def spline(Q, t, kn):
    """Least-squares cubic through Q (parameters t), first and last point kept."""
    n = len(kn) - 4; A = BSpline.design_matrix(t, kn, 3).toarray(); P0, P1 = Q[0], Q[-1]
    rhs = Q - np.outer(A[:, 0], P0) - np.outer(A[:, -1], P1); M = A[:, 1:-1]
    D = np.zeros((n - 2, n)); i = np.arange(n - 2); D[i, i] = 1; D[i, i + 1] = -2; D[i, i + 2] = 1; D *= 2e-3
    M = np.vstack([M, D[:, 1:-1]]); rhs = np.vstack([rhs, -np.outer(D[:, 0], P0) - np.outer(D[:, -1], P1)])
    X = np.linalg.solve(M.T @ M, M.T @ rhs)
    return np.vstack([P0, X, P1])


def off_poly(S, A, B):
    """Largest distance of the points S to the segments A-B."""
    d = B - A; L = np.maximum((d * d).sum(1), 1e-18); w = S[:, None] - A[None]
    t = np.clip((w * d).sum(2) / L, 0, 1); return float(np.sqrt(((w - t[:, :, None] * d) ** 2).sum(2).min(1)).max())


def hits(P, SA, SB, ends, eps=1e-3):
    """Does the 2D polyline P cross one of the segments SA-SB (touching at the points `ends` is fine)?"""
    if not len(SA):
        return False
    A, B = P[:-1], P[1:]; d = B - A; e = SB - SA; w = SA[None] - A[:, None]
    den = d[:, None, 0] * e[None, :, 1] - d[:, None, 1] * e[None, :, 0]
    with np.errstate(all='ignore'):
        s = (w[..., 0] * e[None, :, 1] - w[..., 1] * e[None, :, 0]) / den; t = (w[..., 0] * d[:, None, 1] - w[..., 1] * d[:, None, 0]) / den
        X = (np.abs(den) > 1e-14) & (s > -1e-9) & (s < 1 + 1e-9) & (t > -1e-9) & (t < 1 + 1e-9)
    if not X.any():
        return False
    i, j = np.nonzero(X); C = A[i] + s[i, j][:, None] * d[i]
    near = np.min([np.linalg.norm(C - q, axis=1) for q in ends], axis=0) < eps
    return bool((~near).any())


class Work:
    def __init__(self, b):
        self.b = b; self.V = [np.array(v, float) for v in b['V']]; self.E = b['E']; self.F = b['F']; self.C = b.setdefault('C', {})
        self.ef = {}
        for i, f in enumerate(self.F):
            for L in f['loops']:
                for e, o in L:
                    self.ef.setdefault(e, []).append(i)
        self.ve = {}
        for e in self.ef:
            for v in self.E[e]:
                self.ve.setdefault(v, set()).add(e)
        self.S = {}; self.poly = {}; self.owner = {}                 # edge -> chain id once replaced
        self.fe = {}                                                # face -> ids of its edges / chains
        for e, fs in self.ef.items():
            for f in fs:
                self.fe.setdefault(f, set()).add(('e', e))

    def surf(self, f):
        if f not in self.S:
            self.S[f] = Surf(self.F[f])
        return self.S[f]

    def pts(self, key):
        if key not in self.poly:
            e = key[1]; self.poly[key] = mts_check.edge_points(self.b, e, 9 if self.C.get(str(e)) else 2)
        return self.poly[key]

    def chains(self):
        """Chains of edges between the same two faces, at least one of them free-form: lists of (edge, reversed)."""
        key = {e: tuple(sorted(fs)) for e, fs in self.ef.items() if len(fs) == 2 and fs[0] != fs[1]}
        nb = {i for i, f in enumerate(self.F) if f.get('nurbs')}; out = []; used = set()
        inner = lambda v, k: len(self.ve[v]) == 2 and all(key.get(x) == k for x in self.ve[v])
        for e0, k in key.items():
            if e0 in used or not (k[0] in nb or k[1] in nb):
                continue
            used.add(e0); ch = [(e0, False)]
            for side in (1, 0):                                     # forwards from the end, backwards from the start
                v = self.E[e0][side]
                while inner(v, k):
                    e = next(x for x in self.ve[v] if x != (ch[-1][0] if side else ch[0][0]))
                    if e in used:
                        break
                    used.add(e); i, j = self.E[e]
                    if side:
                        ch.append((e, i != v)); v = i if i != v else j
                    else:
                        ch.insert(0, (e, j != v)); v = j if j != v else i
            out.append((k, ch))
        return out

    def verts(self, ch):
        return [self.E[e][1] if r else self.E[e][0] for e, r in ch] + [self.E[ch[-1][0]][0] if ch[-1][1] else self.E[ch[-1][0]][1]]


def dense(W, ch, n=7):
    P = []
    for e, r in ch:
        Q = mts_check.edge_points(W.b, e, 9 if W.C.get(str(e)) else n); P.append((Q[::-1] if r else Q)[:-1])
    return np.vstack(P + [W.V[W.verts(ch)[-1]][None]])


def angle_in(W, f, v, d, mine):
    """Angle in face f's plane from the direction d (leaving corner v) to the nearest other edge at v, per other edge."""
    S = W.surf(f); out = []; d2 = np.array([d @ S.U, d @ S.W])
    for key in W.fe[f]:
        if key in mine:
            continue
        P = W.pts(key)
        for Q in (P, P[::-1]):
            if np.linalg.norm(Q[0] - W.V[v]) < 1e-7:
                g = Q[1] - Q[0]; g2 = np.array([g @ S.U, g @ S.W])
                out.append(math.atan2(d2[0] * g2[1] - d2[1] * g2[0], d2 @ g2))
    return out


def fold(W, faces, ch, S, mine):
    """True when the new edge S (points) runs into another edge of one of the faces, or leaves a corner on the wrong side."""
    va = W.verts(ch); P = dense(W, ch, 2)
    for f in faces:
        sf = W.surf(f)
        if sf.kind not in ('plane', 'nurbs'):
            continue
        Q = sf.flat(S); segs = [sf.flat(W.pts(k)) for k in W.fe[f] if k not in mine]
        if segs:
            SA = np.vstack([s[:-1] for s in segs]); SB = np.vstack([s[1:] for s in segs])
            if hits(Q, SA, SB, (Q[0], Q[-1])):
                return True
        for v, d0, d1 in ((va[0], P[1] - P[0], S[1] - S[0]), (va[-1], P[-2] - P[-1], S[-2] - S[-1])):
            for a0, a1 in zip(angle_in(W, f, v, d0, mine), angle_in(W, f, v, d1, mine)):
                c0, c1 = a0 % (2 * math.pi), a1 % (2 * math.pi)    # the corner must not turn inside out
                if abs(c1 - c0) > math.radians(100) or min(c1, 2 * math.pi - c1) < math.radians(2) <= min(c0, 2 * math.pi - c0):
                    return True
    return False


def one(W, faces, ch):
    """A new edge for this chain: ('line'|'spl', data, points) or None."""
    A, B = W.surf(faces[0]), W.surf(faces[1]); va = W.verts(ch)
    P = dense(W, ch); seg = np.linalg.norm(np.diff(P, axis=0), axis=1); L = float(seg.sum())
    if L < 1e-4 or va[0] == va[-1]:
        return None
    t = np.r_[0.0, np.cumsum(seg)]; t /= t[-1]; da, na, _ = A.dist(P); db, nb, _ = B.dist(P)
    own = max(float(np.abs(da).max()), float(np.abs(db).max())); c = float(np.median(np.abs((na * nb).sum(1))))
    free = A.kind == B.kind == 'nurbs'; soft = c > 0.95
    tol = max(TSOFT, min(1.2 * own, 0.06)) if soft else TTRUE
    dev = min(DEVN, 0.15 * L) if free and soft else DEV
    mine = {('e', e) for e, _ in ch}; va0, va1 = W.V[va[0]], W.V[va[-1]]; D = dense(W, ch, 2); ok = None

    def good(S, tl):
        x, _, oa = A.dist(S); y, _, ob = B.dist(S); r = max(float(np.abs(x).max()), float(np.abs(y).max()))
        if r > tl or max(oa, ob) > 0:
            return False
        if off_poly(S, D[:-1], D[1:]) > dev or off_poly(D, S[:-1], S[1:]) > dev:
            return False
        return not fold(W, faces, ch, S, mine)
    ts = np.linspace(0, 1, max(17, min(161, 4 * len(ch) + 1)))
    S = va0 + np.outer(ts, va1 - va0)
    if off_poly(D, S[:1], S[-1:]) < 2e-3 and good(S, max(tol, min(1.2 * own, TSOFT))):
        return 'line', None, S
    nmax = max(1, len(P) // 4)
    for pas in (0, 1):
        if pas and (soft or ok):
            break
        for n in NINT:
            if n > nmax:
                break
            if pas and n not in (8, 16, 32, 48):
                continue
            kn = np.r_[[0.0] * 3, np.linspace(0, 1, n + 1), [1.0] * 3]; Q = P; tq = t
            for k in range(3):
                cp = spline(Q, tq, kn); R = BSpline(kn, cp, 3)(tq); Q = settle(R, A, B); Q[0], Q[-1] = va0, va1
                if float(np.linalg.norm(Q - R, axis=1).max()) > 2 * DEVN:
                    break
            else:
                cp = spline(Q, tq, kn)
                for s in (A, B):
                    if s.kind == 'plane':
                        cp[1:-1] -= np.outer((cp[1:-1] - s.o) @ s.n, s.n)
                S = BSpline(kn, cp, 3)(ts)
                if good(S, tol if not pas else max(TSOFT, min(1.2 * own, 0.06))):
                    return 'spl', {'cp': cp.round(9).tolist(), 'kn': kn.tolist(), 'deg': 3}, S
    return None


def corners(W, ch):
    """Split a chain at real corners (and a closed chain in two)."""
    va = W.verts(ch); P = np.array([W.V[v] for v in va]); d = np.diff(P, axis=0); d = d / np.maximum(np.linalg.norm(d, axis=1), 1e-12)[:, None]
    cut = [k for k in range(1, len(ch)) if float(d[k - 1] @ d[k]) < CORNER and not (W.C.get(str(ch[k - 1][0])) and W.C.get(str(ch[k][0])))]
    cut = [0] + cut + [len(ch)]
    return [ch[a:b_] for a, b_ in zip(cut, cut[1:])]


def join(b, log=None):
    """Replace the chains of body dict b (in place).  Returns (chains joined, edges before, edges after in them, left alone)."""
    W = Work(b); new = []; n0 = n1 = kept = 0
    todo = [(k, ch, 0) for k, ch in W.chains() if len(ch) > 1 or W.C.get(str(ch[0][0])) is None]
    todo.sort(key=lambda x: len(x[1])); todo = todo[::-1]
    while todo:
        k, ch, lev = todo.pop(); va = W.verts(ch)
        if va[0] == va[-1]:                                        # closed: in two
            if len(ch) < 2:
                continue
            h = len(ch) // 2; todo += [(k, ch[:h], lev), (k, ch[h:], lev)]; continue
        if len(ch) < 2:
            continue
        free = all(W.surf(f).kind == 'nurbs' for f in k)
        if not free and lev == 0:
            cs = corners(W, ch)
            if len(cs) > 1:
                todo += [(k, c, 1) for c in cs]; continue
        r = one(W, k, ch)
        if r is None:
            if lev < 2 and len(corners(W, ch)) > 1:
                todo += [(k, c, 2) for c in corners(W, ch)]
            elif lev < 6 and len(ch) >= 4:
                h = len(ch) // 2; todo += [(k, ch[:h], max(lev, 2) + 1), (k, ch[h:], max(lev, 2) + 1)]
            else:
                kept += len(ch)
            continue
        cid = ('c', len(new)); new.append((ch, r)); n0 += len(ch); n1 += 1
        for f in k:
            W.fe[f] -= {('e', e) for e, _ in ch}; W.fe[f].add(cid)
        W.poly[cid] = r[2]
    E, C = b['E'], b['C']; at = {}
    for ch, r in new:
        va = W.verts(ch); ne = len(E); E.append([va[0], va[-1]])
        if r[0] == 'spl':
            C[str(ne)] = {'spl': r[1]}
        for e, _ in ch:
            at[e] = (ne, va[0], ch)
    if not new:
        return 0, 0, 0, kept
    for f in b['F']:
        for li, Lp in enumerate(f['loops']):
            if not any(e in at for e, _ in Lp):
                continue
            s = next((k for k in range(len(Lp)) if at.get(Lp[k][0], (Lp[k][0],))[0] != at.get(Lp[k - 1][0], (Lp[k - 1][0],))[0]), 0)
            Lp = Lp[s:] + Lp[:s]; out = []; k = 0
            while k < len(Lp):
                e, o = Lp[k]
                if e not in at:
                    out.append([e, o]); k += 1; continue
                ne, v0, ch = at[e]; start = E[e][1] if o else E[e][0]; run = Lp[k:k + len(ch)]
                if {x for x, _ in run} != {x for x, _ in ch}:
                    raise ValueError('a chain is not walked in one go')
                out.append([ne, start != v0]); k += len(ch)
            f['loops'][li] = out
    return len(new), n0, n1, kept
