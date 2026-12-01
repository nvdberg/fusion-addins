#!/usr/bin/env python
"""mts_prim.py: true round shapes straight from the mesh corners (NM Mesh to Solid).

A mesh that was exported from CAD has every corner exactly on the original surface.  So a ball, ring (torus), cone or
cylinder can be recognised exactly: fit the surface to the corners of a few neighbouring facets, grow it over every facet
whose corners lie on it, keep it when it explains enough.  Sculpted meshes drop out quickly: nothing fits.

  find(S)       S = mts_facets.Shell with its strict regions -> [surface dict], label per region (-1: none)
  convert(b)    body dict whose faces carry 'pg' (number in b['prim']) -> every group becomes one true face

Surface dict: {'kind': 'cyl'|'cone'|'sphere'|'torus', 'o', 'a', 'r', 'R', 'half', 'rev'}  (as in the body dicts of the
other steps: a cone has radius r at o and grows along a by tan(half)).
"""
import math
from collections import defaultdict
import numpy as np

import mts_check

TOL = 0.004                                # mm: a corner lies on the surface
FOLD = math.cos(math.radians(32.0))        # facets of one round surface meet at less than this
HALF = math.cos(math.radians(24.0))        # facet to surface at a corner
KINDS = ('cyl', 'cone', 'sphere', 'torus')
COST = {'cyl': 1.0, 'cone': 1.15, 'sphere': 1.25, 'torus': 1.6}


def frame(a):
    """Two directions square to a (as mts_check._frame, without numpy's slow cross product)."""
    x, y, z = float(a[0]), float(a[1]), float(a[2]); ax, ay, az = abs(x), abs(y), abs(z)
    if ax <= ay and ax <= az:
        u = (0.0, z, -y)
    elif ay <= az:
        u = (-z, 0.0, x)
    else:
        u = (y, -x, 0.0)
    L = math.sqrt(u[0] * u[0] + u[1] * u[1] + u[2] * u[2]); u = (u[0] / L, u[1] / L, u[2] / L)
    return np.array(u), np.array((y * u[2] - z * u[1], z * u[0] - x * u[2], x * u[1] - y * u[0]))



class Surf:
    """One surface: x = parameter vector (cyl/cone/torus: o, a, r[, half | R]; sphere: o, r)."""
    __slots__ = ('kind', 'o', 'a', 'r', 'R', 'half')

    def __init__(s, kind, o, a=None, r=0.0, R=0.0, half=0.0):
        s.kind, s.o, s.r, s.R, s.half = kind, np.asarray(o, float), float(r), float(R), float(half)
        s.a = np.array([0, 0, 1.0]) if a is None else np.asarray(a, float) / np.linalg.norm(a)

    def dist(s, P):
        """Signed distance of the points (n,3), outwards from the axis / centre / tube."""
        d = P - s.o
        if s.kind == 'sphere':
            return np.sqrt((d * d).sum(1)) - s.r
        t = d @ s.a; q = d - t[:, None] * s.a; rho = np.sqrt((q * q).sum(1))
        if s.kind == 'cyl':
            return rho - s.r
        if s.kind == 'cone':
            return (rho - s.r) * math.cos(s.half) - t * math.sin(s.half)
        return np.hypot(rho - s.R, t) - s.r

    def normal(s, P):
        d = P - s.o
        if s.kind == 'sphere':
            return d / np.maximum(np.linalg.norm(d, axis=1), 1e-12)[:, None]
        t = d @ s.a; q = d - t[:, None] * s.a; rho = np.maximum(np.linalg.norm(q, axis=1), 1e-12); u = q / rho[:, None]
        if s.kind == 'cyl':
            return u
        if s.kind == 'cone':
            return u * math.cos(s.half) - s.a * math.sin(s.half)
        n = (rho - s.R)[:, None] * u + t[:, None] * s.a
        return n / np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None]

    def ok(s):
        if not (np.isfinite(s.o).all() and np.isfinite(s.a).all() and 0.02 < s.r < 5e3):
            return False
        if s.kind == 'torus':
            return s.R > s.r * 0.02 and s.R < 2e3
        return s.kind != 'cone' or 0.015 < abs(s.half) < 1.55

    def moved(s, x):
        """The surface with its parameters changed by x (local coordinates)."""
        if s.kind == 'sphere':
            return Surf('sphere', s.o + x[:3], None, s.r + x[3])
        u, w = frame(s.a); a = s.a + x[0] * u + x[1] * w; o = s.o + x[2] * u + x[3] * w
        if s.kind == 'cyl':
            return Surf('cyl', o, a, s.r + x[4])
        if s.kind == 'cone':
            return Surf('cone', o, a, s.r + x[4], half=s.half + x[5])
        return Surf('torus', o + x[4] * s.a, a, s.r + x[5], s.R + x[6])

    def jac(s, P):
        """Derivatives of dist to the parameters of moved, one column each."""
        d = P - s.o
        if s.kind == 'sphere':
            L = np.maximum(np.sqrt((d * d).sum(1)), 1e-12)
            return np.column_stack([-d / L[:, None], -np.ones(len(P))])
        u, w = frame(s.a); t = d @ s.a; du, dw = d @ u, d @ w; rho = np.maximum(np.sqrt(du * du + dw * dw), 1e-12)
        cu, cw = du / rho, dw / rho; one = np.ones(len(P))
        if s.kind == 'cyl':
            return np.column_stack([-t * cu, -t * cw, -cu, -cw, -one])
        if s.kind == 'cone':
            c, h = math.cos(s.half), math.sin(s.half)
            return np.column_stack([-c * t * cu - h * du, -c * t * cw - h * dw, -c * cu, -c * cw, -c * one, -(rho - s.r) * h - t * c])
        x = rho - s.R; L = np.maximum(np.hypot(x, t), 1e-12); x, z = x / L, t / L
        return np.column_stack([-x * t * cu + z * du, -x * t * cw + z * dw, -x * cu, -x * cw, -z, -one, -x])

    NP = {'sphere': 4, 'cyl': 5, 'cone': 6, 'torus': 7}

    def refined(s, P, it=4):
        """Gauss-Newton on the corners P; returns (surface, largest distance)."""
        if len(P) > 500:
            P = P[np.linspace(0, len(P) - 1, 500).astype(int)]
        c = P.mean(0)
        if s.kind in ('cyl', 'cone'):                        # pivot beside the points, not far down the axis
            t = float((c - s.o) @ s.a); s = Surf(s.kind, s.o + t * s.a, s.a, s.r + (t * math.tan(s.half) if s.kind == 'cone' else 0.0), half=s.half)
        best = s; d = s.dist(P); e = float(np.abs(d).max())
        for _ in range(it):
            J = s.jac(P)
            try:
                x = np.linalg.lstsq(J, -d, rcond=1e-9)[0]
            except np.linalg.LinAlgError:
                break
            if not np.isfinite(x).all():
                break
            s2 = s.moved(x); d2 = s2.dist(P); e2 = float(np.abs(d2).max())
            if not s2.ok() or not (d2 @ d2) < (d @ d):
                break
            s, d = s2, d2
            done = e2 > 0.999 * e
            best, e = s2, e2
            if done:
                break
        return best, e

    def out(s, rev=False):
        o = s.o; d = {'kind': s.kind, 'o': o.tolist(), 'a': s.a.tolist(), 'r': s.r, 'rev': bool(rev)}
        if s.kind == 'torus':
            d['R'] = s.R
        if s.kind == 'cone':
            d['half'] = s.half
        return d


def load(d):
    return Surf(d['kind'], d['o'], d.get('a'), d['r'], d.get('R', 0.0), d.get('half', 0.0))


def circle(x, y):
    """Least-squares circle through (x, y): (cx, cy, r) or None."""
    mx, my = x.mean(), y.mean(); u, v = x - mx, y - my
    A = np.stack([2 * u, 2 * v, np.ones(len(u))], 1)
    try:
        s = np.linalg.lstsq(A, u * u + v * v, rcond=1e-10)[0]
    except np.linalg.LinAlgError:
        return None
    q = s[2] + s[0] ** 2 + s[1] ** 2
    return (s[0] + mx, s[1] + my, math.sqrt(q)) if q > 0 else None


def sphere_of(P):
    m = P.mean(0); Q = P - m
    A = np.c_[2 * Q, np.ones(len(Q))]
    x, _, rk, sv = np.linalg.lstsq(A, (Q * Q).sum(1), rcond=None)
    if rk < 4 or sv[-1] < 1e-7 * sv[0]:
        return None
    q = x[3] + x[:3] @ x[:3]
    return Surf('sphere', x[:3] + m, None, math.sqrt(q)) if q > 0 else None


def exact_regions(S):
    """Triangles that are coplanar for real (the two halves of one facet), tighter than Shell.regions: label per triangle."""
    V, F, n = S.V0, S.F, len(S.F)
    H = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]); ap = np.r_[F[:, 2], F[:, 0], F[:, 1]]; fo = np.tile(np.arange(n), 3)
    key = np.minimum(H[:, 0], H[:, 1]).astype(np.int64) * len(V) + np.maximum(H[:, 0], H[:, 1])
    o = np.argsort(key, kind='stable'); key = key[o]; i = np.nonzero(key[1:] == key[:-1])[0]
    a, b = fo[o][i], fo[o][i + 1]; pa, pb = ap[o][i], ap[o][i + 1]
    d = np.maximum(np.abs(((V[pb] - V[H[o][i, 0]]) * S.N[a]).sum(1)), np.abs(((V[pa] - V[H[o][i, 0]]) * S.N[b]).sum(1)))
    ok = (d < 3e-4) & ((S.N[a] * S.N[b]).sum(1) > 1 - 1.5e-6) & ~S.degen[a] & ~S.degen[b]
    import scipy.sparse as sp
    from scipy.sparse.csgraph import connected_components
    k, R = connected_components(sp.coo_matrix((np.ones(ok.sum()), (a[ok], b[ok])), shape=(n, n)), directed=False)
    return k, R


class Finder:
    def __init__(f, S, tol=TOL):
        f.S, f.tol = S, tol; V, F = S.V0, S.F; n, R = exact_regions(S); f.n, f.R, f.V = n, R, V
        wt = np.maximum(S.area2, 1e-12); f.area = np.bincount(R, wt, n) / 2
        N = np.stack([np.bincount(R, S.N[:, i] * wt, n) for i in range(3)], 1)
        f.N = N / np.maximum(np.linalg.norm(N, axis=1), 1e-30)[:, None]
        cen = V[F].mean(1)
        f.C = np.stack([np.bincount(R, cen[:, i] * wt, n) for i in range(3)], 1) / np.maximum(2 * f.area, 1e-30)[:, None]
        k = np.unique(np.repeat(R, 3).astype(np.int64) * len(V) + F.ravel())
        f.own, f.vid = (k // len(V)).astype(int), (k % len(V)).astype(int)
        f.ptr = np.searchsorted(f.own, np.arange(n + 1))
        # region neighbours
        H = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]); fo = np.tile(np.arange(len(F)), 3)
        key = np.minimum(H[:, 0], H[:, 1]).astype(np.int64) * len(V) + np.maximum(H[:, 0], H[:, 1])
        o = np.argsort(key, kind='stable'); key, fo = key[o], fo[o]
        i = np.nonzero(key[1:] == key[:-1])[0]
        ra, rb = R[fo[i]], R[fo[i + 1]]; w = ra != rb
        ra, rb, ek = ra[w], rb[w], key[i][w]
        f.ea, f.eb, f.ek = ra, rb, ek
        smooth = (f.N[ra] * f.N[rb]).sum(1) > FOLD
        pq = np.unique(np.stack([np.minimum(ra, rb), np.maximum(ra, rb)], 1)[smooth], axis=0)
        a2 = np.r_[pq[:, 0], pq[:, 1]]; b2 = np.r_[pq[:, 1], pq[:, 0]]; o = np.argsort(a2, kind='stable')
        f.nb = b2[o]; f.np = np.searchsorted(a2[o], np.arange(n + 1))
        f.lab = -np.ones(n, int); f.surf = []; f.no = np.zeros(n, bool)

    def nbs(f, r):
        return f.nb[f.np[r]:f.np[r + 1]]

    def verts(f, rs):
        return np.unique(np.concatenate([f.vid[f.ptr[r]:f.ptr[r + 1]] for r in rs]))

    def flatids(f, rs):
        """All corner numbers of the regions rs and where each region starts."""
        ln = f.ptr[rs + 1] - f.ptr[rs]; st = np.r_[0, np.cumsum(ln)]
        idx = np.repeat(f.ptr[rs] - st[:-1], ln) + np.arange(st[-1])
        return f.vid[idx], st[:-1], np.repeat(np.arange(len(rs)), ln)

    def fits(f, s, rs, tol, half=HALF):
        """Which of the regions rs lie on s: (mask, worst distance, side)."""
        v, st, ow = f.flatids(rs); P = f.V[v]; d = np.abs(s.dist(P)); m = np.maximum.reduceat(d, st)
        c = (s.normal(P) * f.N[rs][ow]).sum(1)
        if s.kind in ('cone', 'torus'):                          # no normal at the tip: the middle of the facet counts there
            d_ = P - s.o; t = d_ @ s.a; w = np.sqrt(np.maximum((d_ * d_).sum(1) - t * t, 0)) < max(1e-3 * s.r, 5 * tol)
            if w.any():
                c[w] = (s.normal(f.C[rs]) * f.N[rs]).sum(1)[ow][w]
        lo, hi = np.minimum.reduceat(c, st), np.maximum.reduceat(c, st)
        return (m < tol) & ((lo > half) | (hi < -half)), m, np.sign(lo + hi)

    def grow(f, s, seed, tol, free=None):
        """Regions connected to seed that lie on s."""
        if free is None:
            free = f.lab < 0
        seed = np.asarray(seed); ok, _, sg = f.fits(s, seed, tol)
        seed = seed[ok]
        if not len(seed):
            return seed, 0
        side = sg[ok][0]; seen = np.zeros(f.n, bool); seen[seed] = True; got = [seed]; fr = seed
        while len(fr):
            ln = f.np[fr + 1] - f.np[fr]; st = np.r_[0, np.cumsum(ln)]
            c = f.nb[np.repeat(f.np[fr] - st[:-1], ln) + np.arange(st[-1])]
            c = np.unique(c); c = c[~seen[c] & free[c]]
            if not len(c):
                break
            seen[c] = True
            ok, _, sg = f.fits(s, c, tol); fr = c[ok & (sg == side)]; got.append(fr)
        return np.concatenate(got), side

    # ---- hypotheses from one seed region

    def chains(f, r):
        """Pairs of smooth neighbours of r on opposite sides."""
        nb = f.nbs(r)
        if len(nb) < 2:
            return []
        c = f.C[nb] - f.C[r]; c /= np.maximum(np.linalg.norm(c, axis=1), 1e-12)[:, None]
        out = []
        for i in range(len(nb)):
            j = int(np.argmin(c @ c[i]))
            if c[i] @ c[j] < -0.3 and i < j or (len(nb) == 2 and i == 0 and j == 1):
                out.append((int(nb[i]), int(nb[j])))
        return out

    def band(f, rs):
        """Cylinder or cone through the facets rs (3 or more of one band)."""
        N = f.N[rs]; m = N.mean(0); U, sv, Wt = np.linalg.svd(N - m)
        if sv[1] < 1e-4 and len(rs) > 2 and sv[1] > 0.05 * sv[0]:
            return None
        if len(rs) == 3:
            a = np.cross(N[1] - N[0], N[2] - N[0])
            if np.linalg.norm(a) < 1e-9:
                return None
            a /= np.linalg.norm(a)
        else:
            a = Wt[2]
        q = float((N @ a).mean())
        P = f.V[f.verts(rs)]
        if abs(q) < 0.012:
            # axis: the direction that is square to the normals
            a = np.linalg.svd(N)[2][2]; u, w = frame(a); c = circle(P @ u, P @ w)
            if c is None:
                return None
            return Surf('cyl', c[0] * u + c[1] * w + (P.mean(0) @ a) * a, a, c[2]), P
        if abs(q) > 0.998:
            return None
        ap = np.linalg.lstsq(N, (N * f.C[rs]).sum(1), rcond=1e-9)[0]   # apex: every facet plane holds it
        if q > 0:
            a = -a                                              # outward normals tilt back to the apex: a points away from it
        t = float(((P - ap) @ a).mean())
        if t < 0:
            a, t = -a, -t
        half = math.asin(min(1.0, abs(q)))
        return Surf('cone', ap + t * a, a, t * math.tan(half), half=half), P

    def pottmann(f, rs):
        """Axis of the surface of revolution through the regions rs (line complex of the facet normals)."""
        p, n = f.C[rs], f.N[rs]; m = p.mean(0); L = max(float(np.abs(p - m).max()), 1e-9); q = (p - m) / L
        A = np.c_[n, np.cross(q, n)]                             # n . cb + (q x n) . c = 0
        M = A.T @ A
        # least squares with |c| = 1: eliminate cb
        B, D, E = M[:3, :3], M[:3, 3:], M[3:, 3:]
        try:
            K = E - D.T @ np.linalg.solve(B + 1e-12 * np.eye(3), D)
        except np.linalg.LinAlgError:
            return None
        w, U = np.linalg.eigh(K); c = U[:, 0]; cb = -np.linalg.solve(B + 1e-12 * np.eye(3), D @ c)
        return m + L * np.cross(c, cb), c

    def torus_of(f, o, a, P):
        d = P - o; t = d @ a; rho = np.linalg.norm(d - t[:, None] * a, axis=1); c = circle(rho, t)
        if c is None:
            return None
        if c[0] < 0.02 * c[2]:                                   # centre on the axis: a ball
            return Surf('sphere', o + c[1] * a, None, c[2]) if abs(c[0]) < 0.02 * c[2] else None
        return Surf('torus', o + c[1] * a, a, c[2], c[0])

    def cone_of(f, o, a, P):
        d = P - o; t = d @ a; rho = np.linalg.norm(d - t[:, None] * a, axis=1)
        A = np.c_[t, np.ones(len(t))]
        k, r0 = np.linalg.lstsq(A, rho, rcond=None)[0]; e = np.abs(A @ (k, r0) - rho).max()
        if e > 0.05 * max(np.ptp(t), np.ptp(rho), 1e-9) + f.tol:
            return None
        tm = float(t.mean()); r = k * tm + r0
        if abs(k) < 0.015:
            return Surf('cyl', o + tm * a, a, r)
        if abs(k) > 50:
            return None
        return Surf('cone', o + tm * a, a if k > 0 else -a, r, half=math.atan(abs(k)))

    def ring(f, r, k=1):
        R = {int(r)}
        for _ in range(k):
            R |= {int(x) for q in R for x in f.nbs(q)}
        return np.array(sorted(R))

    def hypotheses(f, r):
        """Surfaces worth growing from region r: (surface, seed regions)."""
        out = []; tol = f.tol

        def add(s, rs, P=None):
            if s is None or not s.ok():
                return None
            P = f.V[f.verts(rs)] if P is None else P
            if len(P) < Surf.NP[s.kind] + 1:
                return None
            s, e = s.refined(P)
            if e < tol and s.ok():
                out.append((s, rs)); return s
        n1 = f.ring(r, 1)
        if len(n1) < 3:
            return out
        n1 = n1[f.lab[n1] < 0]
        for b, c in f.chains(r):
            if f.lab[b] >= 0 or f.lab[c] >= 0:
                continue
            rs = np.array([b, r, c]); h = f.band(rs)
            if h is None:
                continue
            s = add(h[0], rs, h[1])
            if s is None:
                continue
            oth = [x for x in n1 if x not in rs]                 # the bands on either side: a ring (torus)?
            if len(oth) >= 1:
                o2 = np.unique(np.concatenate([np.r_[rs, oth]]))
                P = f.V[f.verts(o2)]
                add(f.torus_of(s.o, s.a, P), o2, P)
        if len(n1) >= 3:
            P = f.V[f.verts(n1)]
            if len(P) >= 6:
                add(sphere_of(P), n1, P)
        size = 0
        for want in (9, 22):
            n2 = n1; k = 0
            while len(n2) < want and k < 8:
                q = np.unique(np.concatenate([n2] + [f.nbs(x) for x in n2])); q = q[f.lab[q] < 0]; k += 1
                if len(q) == len(n2):
                    break
                n2 = q
            if len(n2) >= 6 and len(n2) > size:
                size = len(n2)
                P = f.V[f.verts(n2)]
                N = f.N[n2]; a = np.linalg.svd(N, full_matrices=False)[2][2]
                if np.abs(N @ a).max() < 0.05:                   # cylinder, whatever way it is triangulated
                    u, w = frame(a); c = circle(P @ u, P @ w)
                    if c is not None:
                        add(Surf('cyl', c[0] * u + c[1] * w + (P.mean(0) @ a) * a, a, c[2]), n2, P)
                x = f.pottmann(n2)
                if x is not None:
                    if add(f.cone_of(x[0], x[1], P), n2, P) is None:
                        add(f.torus_of(x[0], x[1], P), n2, P)
        return out

    def good(f, s, rs, tol):
        """Is this group convincing?  (value, reason)"""
        P = f.V[f.verts(rs)]; N = f.N[rs]
        d = np.abs(s.dist(P)); e = float(d.max())
        c = P.mean(0); w, U = np.linalg.eigh(np.cov((P - c).T) if len(P) > 3 else np.eye(3))
        bend = float(np.ptp((P - c) @ U[:, 0]))                  # how far the corners leave one plane
        n0 = N.mean(0); L = np.linalg.norm(n0); turn = -1.0 if L < 1e-3 else float((N @ (n0 / L)).min())
        e90 = float(np.percentile(d, 90))
        tidy = s.kind != 'cone' and abs(s.r / 0.05 - round(s.r / 0.05)) < 0.06
        if e90 > 4e-4 and (bend < (150 if tidy else 400) * e90 or s.kind == 'torus' and s.R < 0.25 * s.r):
            return 0.0, 'vague'                                  # not exact and hardly bent: many surfaces would do (a tidy radius counts for it)
        if bend < max(20 * e, 0.03):
            return 0.0, 'too flat (bend %.3f, off %.4f)' % (bend, e)
        if turn > math.cos(math.radians(8.0)):
            return 0.0, 'turns too little'
        nP = len(P) - Surf.NP[s.kind]
        if s.kind == 'cyl':
            if len(rs) < 3 or turn > math.cos(math.radians(16)):
                return 0.0, 'short'
        elif s.kind == 'cone':
            if len(rs) < 4 or turn > math.cos(math.radians(16)) and abs(math.cos(s.half)) > 0.3:
                return 0.0, 'short'
        elif s.kind == 'sphere':
            if len(rs) < 6 or nP < 4 or turn > math.cos(math.radians(16)):
                return 0.0, 'short'
            if f.levels(s, rs, P) is False:
                return 0.0, 'uneven'
        else:
            if len(rs) < 8 or nP < 5:
                return 0.0, 'short'
            l = f.levels(s, rs, P)
            if l is False:
                return 0.0, 'uneven'
        return len(rs) / COST[s.kind], ''

    def levels(f, s, rs, P):
        """False when the facets are not what a mesher makes of this ball / ring (a few straight bands that happen to fit)."""
        v, st, ow = f.flatids(rs)
        # sagitta of every facet: how far the surface bulges above the facet
        K = s.dist(f.C[rs]); L = np.maximum.reduceat(np.linalg.norm(f.V[v] - f.C[rs][ow], axis=1), st)
        A = np.minimum.reduceat((s.normal(f.V[v]) * f.N[rs][ow]).sum(1) * np.sign((s.normal(f.C[rs]) * f.N[rs]).sum(1))[ow], st)
        ang = np.degrees(np.arccos(np.clip(A, -1, 1)))           # facet to surface at its corners
        if len(ang) < 12:
            return bool(ang.max() < 2.5 * max(np.median(ang), 1.0))
        hi = float(np.percentile(ang, 90)); md = float(np.median(ang))
        if hi > 4.0 * max(md, 1.0):
            return False
        if s.kind == 'torus':
            d = P - s.o; t = d @ s.a; rho = np.linalg.norm(d - t[:, None] * s.a, axis=1)
            th = np.sort(np.degrees(np.arctan2(t, rho - s.R)))
            lv = th[np.r_[True, np.diff(th) > 0.5]]
            if len(lv) < 4:
                return False
        return True

    def bow(f, s, rs):
        """Angle between each facet and the surface at its corners (degrees, the largest) and the height it bridges (mm)."""
        v, st, ow = f.flatids(rs)
        c = np.abs((s.normal(f.V[v]) * f.N[rs][ow]).sum(1))
        a = np.arccos(np.clip(np.minimum.reduceat(c, st), 0, 1))
        return np.degrees(a), s.r * (1 - np.cos(a)) * (1.0 if s.kind != 'cone' else 1 / max(math.cos(s.half), 0.05))

    def trim(f, s, g):
        """Without the facets that bridge far more of the surface than the others: a flat between two arcs is a flat."""
        if len(g) < 3:
            return g
        a, h = f.bow(s, g); A = f.area[g]
        bad = (a > max(3.0 * float(np.median(a)), 1.0)) & (h > 0.02)
        if bad.all() or not bad.any():
            return g
        bad &= A > (2.0 if s.kind in ('cyl', 'cone') else 8.0) * float(np.percentile(A[~bad], 75))   # (balls and tori: facets differ a lot)
        if s.kind == 'cone' and bad.any():                       # a fan at the tip
            v, st, ow = f.flatids(g); d = f.V[v] - s.o; t = d @ s.a
            rho = np.minimum.reduceat(np.linalg.norm(d - t[:, None] * s.a, axis=1), st); bad &= rho > 0.1 * s.r
        if not bad.any():
            return g
        f.no[g[bad]] = True
        return g[~bad]

    def as_cone(f, s, g):
        """The cone (or cylinder) through the same corners as the ball / ring s, if there is one."""
        P = f.V[f.verts(g)]; N = f.N[g]; w = np.sqrt(f.area[g])[:, None]
        m = (N * w * w).sum(0) / (w * w).sum()
        ax = [f.pottmann(g)]
        if s.kind == 'sphere':                                   # the axis runs through the middle of the ball, all facets tilt alike
            ax.append((s.o, np.linalg.svd((N - m) * w, full_matrices=False)[2][2]))
        else:
            ax.append((s.o, s.a))
        for x in ax:
            c = f.cone_of(x[0], x[1], P) if x is not None else None
            if c is None or not c.ok():
                continue
            c, e = c.refined(P, 12)
            if e < f.tol and c.ok():
                return c
        return None

    def run(f, budget=None):
        """Try seeds until everything is explained or clearly nothing fits."""
        order = np.argsort(-np.minimum(np.diff(f.np), 6) * 1.0, kind='stable')
        tried = np.zeros(f.n, bool); hit = miss = 0
        f.log = []
        cand = [r for r in order if f.np[r + 1] - f.np[r] >= 1]
        # spread the seeds: every 7th first
        cand = [cand[i] for k in range(7) for i in range(k, len(cand), 7)]
        later = []; second = False; i = -1; since = 0
        while True:
            i += 1
            if i == len(cand):
                if second:
                    break
                second = True; cand = [r for r in later if f.lab[r] < 0]; tried[cand] = False; i = -1; mark = miss
                continue
            r = cand[i]
            if f.lab[r] >= 0 or tried[r]:
                continue
            if second and miss - mark > 150:
                break
            tried[r] = True; best = None
            for s, rs in f.hypotheses(r):
                g, side = f.grow(s, rs, f.tol)
                if len(g) < 3:
                    continue
                if len(g) < 3 * len(rs) and float(np.percentile(np.abs(s.dist(f.V[f.verts(g)])), 90)) > 4e-4:
                    continue                                     # no better than the seed itself
                for _ in range(2):
                    s2, e = s.refined(f.V[f.verts(g)])
                    if not s2.ok() or e > f.tol:
                        break
                    g2, side2 = f.grow(s2, rs, f.tol)
                    if len(g2) < len(g):
                        break
                    s, same = s2, len(g2) == len(g); g, side = g2, side2
                    if same:
                        break
                g = f.trim(s, g)
                if len(g) < 3:
                    continue
                v, why = f.good(s, g, f.tol)
                if v > 0 and (best is None or v > best[0]):
                    best = (v, s, g, side)
            if best is not None and best[1].kind in ('sphere', 'torus') and len(best[2]) < 600:
                c = f.as_cone(best[1], best[2])                  # a chamfer ring lies on a ball too: the cone wins
                if c is not None:
                    g, side = f.grow(c, best[2], f.tol); g = f.trim(c, g)
                    if len(g) >= 0.9 * len(best[2]):
                        v, why = f.good(c, g, f.tol)
                        if v > 0:
                            best = (v, c, g, side)
            if best is None:
                miss += 1
                if not second:
                    n = f.nbs(r); tried[n[~tried[n]]] = True; later.extend(n.tolist())
                if budget and miss > budget and hit < 3 * miss:
                    f.log.append('nothing round found in %d tries' % miss); break
                continue
            hit += len(best[2]); v, s, g, side = best
            d = np.abs(s.dist(f.V[f.verts(g)]))
            if np.percentile(d, 80) < 1.5e-4:                    # exact mesh: take only what is on it exactly
                s2, e = s.refined(f.V[f.verts(g)][d < 3e-4])
                if s2.ok():
                    g2, side2 = f.grow(s2, g, 6e-4); g2 = f.trim(s2, g2)
                    if len(g2) > 0.6 * len(g):
                        s, g, side = s2, g2, side2
            if second:
                mark = miss
            f.lab[g] = len(f.surf); f.surf.append([s, side])
        return f

    def polish(f):
        """Refit, hand facets on a border to the surface they fit best."""
        for _ in range(3):
            for k, (s, side) in enumerate(f.surf):
                rs = np.nonzero(f.lab == k)[0]
                if len(rs):
                    s2, e = s.refined(f.V[f.verts(rs)])
                    if s2.ok() and e <= f.tol * 1.5:
                        f.surf[k][0] = s2
            ch = 0
            la, lb = f.lab[f.ea], f.lab[f.eb]
            for x, y in ((f.ea, f.eb), (f.eb, f.ea)):
                w = (f.lab[x] != f.lab[y]) & (f.lab[y] >= 0)
                for r, k in {(int(p), int(q)) for p, q in zip(x[w], f.lab[y[w]])}:
                    if f.lab[r] == k:
                        continue
                    ok, e, sg = f.fits(f.surf[k][0], np.array([r]), f.tol)
                    if not ok[0] or sg[0] != f.surf[k][1]:
                        continue
                    if f.lab[r] < 0:
                        continue
                    e0 = f.fits(f.surf[f.lab[r]][0], np.array([r]), f.tol)[1][0]
                    c = abs(float((f.surf[k][0].normal(f.C[r:r + 1])[0] * f.N[r]).sum()))
                    c0 = abs(float((f.surf[f.lab[r]][0].normal(f.C[r:r + 1])[0] * f.N[r]).sum()))
                    if e[0] + 0.02 * math.acos(min(1, c)) < 0.5 * (e0 + 0.02 * math.acos(min(1, c0))):
                        f.lab[r] = k; ch += 1
            if not ch:
                break
        return f


    def tidy(f):
        """One surface found twice becomes one; a band of a ring / ball that was taken for a cone goes back; crumbs join."""
        for _ in range(4):
            ch = 0
            la, lb = f.lab[f.ea], f.lab[f.eb]; w = (la != lb) & (la >= 0) & (lb >= 0)
            pairs = {(min(int(x), int(y)), max(int(x), int(y))) for x, y in zip(la[w], lb[w])}
            cnt = np.bincount(f.lab[f.lab >= 0], minlength=len(f.surf))
            for x, y in sorted(pairs, key=lambda p: -max(cnt[p[0]], cnt[p[1]])):
                for k, j in ((x, y), (y, x)):                        # can k take j's facets?
                    if cnt[j] == 0 or cnt[k] < cnt[j] or COST[f.surf[k][0].kind] < COST[f.surf[j][0].kind] and cnt[k] < 2 * cnt[j]:
                        continue
                    rs = np.nonzero(f.lab == j)[0]; ok, e, sg = f.fits(f.surf[k][0], rs, f.tol * 1.5)
                    if ok.all() and (sg == f.surf[k][1]).all():
                        f.lab[rs] = k; cnt[k] += cnt[j]; cnt[j] = 0; ch += 1; break
            ch += f.crumbs()
            if not ch:
                break
        return f

    def crumbs(f):
        ch = 0; med = {}
        la, lb = f.lab[f.ea], f.lab[f.eb]
        for x, y in ((f.ea, f.eb), (f.eb, f.ea)):
            w = (f.lab[x] < 0) & (f.lab[y] >= 0)
            for r, k in sorted({(int(p), int(q)) for p, q in zip(x[w], f.lab[y[w]])}):
                if f.lab[r] >= 0 or f.no[r]:
                    continue
                if k not in med:
                    rs = np.nonzero(f.lab == k)[0]; med[k] = float(np.percentile(f.area[rs], 75))
                if f.area[r] > 1.5 * med[k]:
                    continue
                ok, e, sg = f.fits(f.surf[k][0], np.array([r]), f.tol, 0.6 if f.area[r] > 1e-4 else -2.0)
                if ok[0] and (sg[0] == f.surf[k][1] or f.area[r] <= 1e-4):
                    f.lab[r] = k; ch += 1
        return ch


def find(S, tol=TOL, budget=150):
    """Finder with .surf ([surface, side]) and .tri = group per triangle (-1: none)."""
    f = Finder(S, tol).run(budget).tidy().polish().tidy()
    for k, (s, side) in enumerate(f.surf):                       # refitted to the last facet: still convincing?
        rs = np.nonzero(f.lab == k)[0]
        if len(rs) > 2 and f.good(s, rs, tol)[1] == 'vague':
            f.lab[rs] = -1
    f.tri = f.lab[f.R]
    return f


# ---------------------------------------------------------------- groups of facets -> true faces (body dicts)

KINK = math.cos(math.radians(50.0))
MOVE = 0.06                                # mm: a corner may move this far onto the surfaces that meet there
FITS = 0.02                                # mm: border curves and corners lie on both faces within this


class Plane:
    kind = 'plane'

    def __init__(s, o, n):
        s.o, s.n = np.asarray(o, float), np.asarray(n, float) / np.linalg.norm(n)

    def dist(s, P):
        return (P - s.o) @ s.n

    def normal(s, P):
        return np.broadcast_to(s.n, P.shape)


def onto(P, A, B, it=4, mu=0.01):
    """The points P on both surfaces (the mean of the two where they only touch)."""
    for _ in range(it):
        da, db, na, nb = A.dist(P), B.dist(P), A.normal(P), B.normal(P); c = (na * nb).sum(1); m = 1 + mu; det = m * m - c * c
        P = P - ((m * da - c * db) / det)[:, None] * na - ((m * db - c * da) / det)[:, None] * nb
    return P


def axes(A, B):
    out = []
    for X, Y in ((A, B), (B, A)):
        if X.kind in ('cyl', 'cone', 'torus'):
            out.append((X.o, X.a))
        elif X.kind == 'sphere':
            if Y.kind == 'plane':
                out.append((X.o, Y.n))
            elif Y.kind == 'sphere' and np.linalg.norm(X.o - Y.o) > 1e-3 and X is A:
                out.append((X.o, (Y.o - X.o) / np.linalg.norm(Y.o - X.o)))
    return out


def curve(A, B, Q, span=None):
    """Border of the faces A and B along the corners Q: (kind, value, largest distance) with kind 'line' / 'arc' / 'spl'."""
    n = len(Q); P0, P1 = Q[0], Q[-1]; seg = np.linalg.norm(np.diff(Q, axis=0), axis=1); ln = float(seg.sum())
    # points between the corners too
    k = max(2, int(math.ceil(8.0 / (n - 1)))); T = np.arange(k) / k
    D = np.vstack([Q[i] + np.outer(T, Q[i + 1] - Q[i]) for i in range(n - 1)] + [P1[None]]); isv = np.zeros(len(D), bool); isv[::k] = True
    na, nb = A.normal(D), B.normal(D); trans = float(np.linalg.norm(np.cross(na, nb), axis=1).min())
    for o, a in axes(A, B):                                      # a circle round a common axis
        X = onto(Q, A, B) if trans > 0.1 else Q
        d = X - o; z = d @ a; w = d - z[:, None] * a; rho = np.sqrt((w * w).sum(1))
        if np.ptp(rho) > FITS or np.ptp(z) > FITS or rho.min() < 1e-3:
            continue
        zm, rm = float(z.mean()), float(rho.mean()); u, v = frame(a)
        th = np.unwrap(np.arctan2(w @ v, w @ u)); t = np.linspace(th[0], th[-1], 13)
        C = o + zm * a + rm * (np.outer(np.cos(t), u) + np.outer(np.sin(t), v))
        e = max(float(np.abs(A.dist(C)).max()), float(np.abs(B.dist(C)).max()))
        if e > 0.01:
            continue
        if np.linalg.norm(C[6] - (C[0] + C[-1]) / 2) < 2e-4:
            return 'line', None, e
        return 'arc', C[6], e
    ch = P1 - P0; L = float(np.linalg.norm(ch))
    if L > 1e-9:
        u = ch / L; w = Q - P0; off = float(np.linalg.norm(w - np.outer(w @ u, u), axis=1).max())
        if off < 2e-3:
            X = P0 + np.outer(np.linspace(0, 1, 9), ch); e = max(float(np.abs(A.dist(X)).max()), float(np.abs(B.dist(X)).max()))
            if e < (3e-3 if n == 2 else 6e-3):
                return 'line', None, e
    # general: points on both faces, then the spline with the fewest spans
    if trans > 0.1:
        X = onto(D, A, B)
    else:
        from scipy.interpolate import make_interp_spline
        s = np.r_[0, np.cumsum(seg)] / ln; X = D.copy()
        if n > 2:
            q = make_interp_spline(s, Q, k=min(3, n - 1)); X = q(np.concatenate([s[i] + T * (s[i + 1] - s[i]) for i in range(n - 1)] + [[1.0]]))
        Y = onto(X, A, B); far = np.linalg.norm(Y - X, axis=1) > 0.1 * ln / (n - 1); Y[far] = X[far]; Y[isv] = Q; X = Y
    lim = max(0.35 * float(seg.max()), 0.05)
    if np.linalg.norm(X - D, axis=1).max() > lim:
        return None
    X[0], X[-1] = P0, P1
    t = np.r_[0, np.cumsum(np.linalg.norm(np.diff(X, axis=0), axis=1))]; t /= t[-1]
    from scipy.interpolate import BSpline
    best = None
    for m in (1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96):
        if m + 3 > len(X) - 1 and best is not None:
            break
        kn = np.r_[[0.0] * 4, np.quantile(t, np.linspace(0, 1, m + 1)[1:-1]), [1.0] * 4] if m > 1 else np.r_[[0.0] * 4, [1.0] * 4]
        N = BSpline.design_matrix(np.clip(t, 0, 1), kn, 3).toarray(); nc = N.shape[1]
        rhs = X - np.outer(N[:, 0], P0) - np.outer(N[:, -1], P1)
        Dm = np.zeros((nc - 2, nc)); i = np.arange(nc - 2); Dm[i, i] = 1; Dm[i, i + 1] = -2; Dm[i, i + 2] = 1; Dm *= 1e-4
        M = np.vstack([N[:, 1:-1], Dm[:, 1:-1]]); rr = np.vstack([rhs, -np.outer(Dm[:, 0], P0) - np.outer(Dm[:, -1], P1)])
        cp = np.vstack([P0, np.linalg.lstsq(M, rr, rcond=None)[0], P1])
        Y = BSpline(kn, cp, 3)(np.linspace(0, 1, 8 * len(D))); e = max(float(np.abs(A.dist(Y)).max()), float(np.abs(B.dist(Y)).max()))
        off = float(np.linalg.norm(N @ cp - X, axis=1).max())
        if best is None or max(e, off) < best[0]:
            best = (max(e, off), {'spl': {'cp': cp.tolist(), 'kn': kn.tolist(), 'deg': 3}}, e)
        if max(e, off) < 1e-3:
            break
    return ('spl', best[1], best[2]) if best[0] < FITS else None


def convert(b, log=None, drop=()):
    """Every connected group of facets with the same 'pg' becomes one face with that surface."""
    log = [] if log is None else log
    prim = b.get('prim')
    if not prim:
        return b
    V = np.array(b['V'], float); E = np.array(b['E'], int); F = b['F']; nF = len(F); srf = [load(p) for p in prim]
    side = -np.ones((len(E), 2), int)                            # face on either side of an edge
    for i, f in enumerate(F):
        for L in f['loops']:
            for e, o_ in L:
                side[e, 1 if o_ else 0] = i
    if (side < 0).any():
        raise ValueError('open edge')
    pg = np.array([f.get('pg', -1) for f in F])
    import scipy.sparse as sp
    from scipy.sparse.csgraph import connected_components
    s0, s1 = side[:, 0], side[:, 1]; w = (pg[s0] == pg[s1]) & (pg[s0] >= 0)
    nc, comp = connected_components(sp.coo_matrix((np.ones(w.sum()), (s0[w], s1[w])), shape=(nF, nF)), directed=False)
    kind = {}                                                     # component -> surface
    own = [[] for _ in range(nc)]
    for i in range(nF):
        own[comp[i]].append(i)
    fv = [sorted({v for L in f['loops'] for e, _ in L for v in E[e]}) for f in F]
    for c in range(nc):
        fs = own[c]
        if pg[fs[0]] < 0 or len(fs) < 3:
            continue
        s = srf[pg[fs[0]]]; P = V[sorted({v for i in fs for v in fv[i]})]
        if np.abs(s.dist(P)).max() > MOVE:
            log.append('%s of %d facets: its corners are %.3f mm off (changed by the fillet step), left alone' % (s.kind, len(fs), np.abs(s.dist(P)).max())); continue
        kind[c] = s
    for rnd in range(40):
        if not kind:
            return b
        r = _build(b, V, E, F, side, comp, own, kind, prim, pg, log)
        if isinstance(r, dict):
            return r
        for c in r:
            kind.pop(c, None)
    return b


def _build(b, V, E, F, side, comp, own, kind, prim, pg, log):
    """The new body, or the set of components that do not work out."""
    nF = len(F); nc = len(own)
    lab = np.where(np.isin(comp, list(kind)), comp, nc + np.arange(nF))
    la, lb = lab[side[:, 0]], lab[side[:, 1]]; round_ = (la < nc) | (lb < nc); kept = ~(round_ & (la == lb))
    planes = {}

    def surf(l):
        if l < nc:
            return kind[l]
        if l not in planes:
            planes[l] = Plane(F[l - nc]['o'], F[l - nc]['n'])
        return planes[l]
    at = defaultdict(list)
    for e in np.nonzero(kept)[0]:
        at[E[e, 0]].append(int(e)); at[E[e, 1]].append(int(e))
    pair = lambda e: (min(la[e], lb[e]), max(la[e], lb[e]))
    other = lambda e, v: int(E[e, 1] if E[e, 0] == v else E[e, 0])
    corner = set()
    for v, es in at.items():
        if len(es) != 2 or pair(es[0]) != pair(es[1]) or not round_[es[0]]:
            corner.add(v); continue
        d1, d2 = V[v] - V[other(es[0], v)], V[other(es[1], v)] - V[v]
        if d1 @ d2 < KINK * np.linalg.norm(d1) * np.linalg.norm(d2):
            corner.add(v)
    # chains of border edges between two corners
    chains = []; done = np.zeros(len(E), bool)

    def walk(v, e):
        vs = [v]; es = []
        while True:
            done[e] = True; es.append(e); v = other(e, v); vs.append(v)
            if v in corner or v == vs[0]:
                return vs, es
            e = [x for x in at[v] if x != e][0]
    for v in sorted(corner):
        for e in at[v]:
            if not done[e]:
                chains.append(walk(v, e))
    for e in np.nonzero(kept & ~done)[0]:
        if not done[e]:
            vs, es = walk(int(E[e, 0]), int(e)); chains.append((vs, es))
    bad = set(); out = []
    for vs, es in chains:
        if vs[0] != vs[-1]:
            out.append((vs, es)); continue
        if len(es) < 3:
            bad |= {int(x) for x in pair(es[0]) if x < nc}; continue
        d = np.r_[0, np.cumsum(np.linalg.norm(np.diff(V[vs], axis=0), axis=1))]
        i1 = int(np.argmin(np.abs(d - d[-1] / 3))); i1 = min(max(i1, 1), len(es) - 2)
        i2 = int(np.argmin(np.abs(d - 2 * d[-1] / 3))); i2 = min(max(i2, i1 + 1), len(es) - 1)
        for x, y in ((0, i1), (i1, i2), (i2, len(es))):
            out.append((vs[x:y + 1], es[x:y])); corner.add(vs[x])
    if bad:
        log.append('border with fewer than 3 edges'); return bad
    chains = out
    # corners onto all faces that meet there
    inc = defaultdict(set)
    for e in np.nonzero(kept)[0]:
        for v in E[e]:
            inc[int(v)] |= {int(la[e]), int(lb[e])}
    Vn = V.copy()
    for v in corner:
        ls = inc[v]
        if min(ls) >= nc:
            continue
        S = [surf(l) for l in ls]; p = V[v]
        for _ in range(4):
            d = np.array([s.dist(p[None])[0] for s in S]); N = np.array([s.normal(p[None])[0] for s in S])
            if np.abs(d).max() < 1e-6:
                break
            x = -np.linalg.pinv(N, rcond=0.05) @ d
            if np.linalg.norm(p + x - V[v]) > MOVE:
                break
            p = p + x
        d = np.array([abs(float(s.dist(p[None])[0])) for s in S])
        if d.max() > FITS:
            q = {l for l, x in zip(ls, d) if l < nc and x > FITS / 2} or {l for l in ls if l < nc}
            log.append('corner %s: %.3f mm off %s' % (V[v].round(2), d.max(), [surf(l).kind for l in ls])); bad |= q
        Vn[v] = p
    if bad:
        return bad
    # border curves
    newE = []; C = {}; eid = {}; use = {}                          # old edge -> (new edge, same direction)
    vid = {}; nV = []

    def vx(v):
        if v not in vid:
            vid[v] = len(nV); nV.append([round(float(x), 7) for x in Vn[v]])
        return vid[v]
    Cold = b.get('C', {})
    for vs, es in chains:
        i = len(newE); newE.append([vx(vs[0]), vx(vs[-1])])
        for k, e in enumerate(es):
            use[e] = (i, bool(E[e, 0] == vs[k]))
        if not round_[es[0]]:
            m = Cold.get(str(es[0]))
            if m is not None:
                if not use[es[0]][1]:                             # keep the direction the curve was made for
                    newE[-1] = newE[-1][::-1]; use[es[0]] = (i, True)
                C[str(i)] = m
            continue
        l, m = pair(es[0]); A, B = surf(l), surf(m)
        r = curve(A, B, Vn[vs])
        if r is None:
            log.append('border of %s and %s at %s (%d edges, %.2f mm) does not fit' % (A.kind, B.kind, V[vs[0]].round(2), len(es), np.linalg.norm(np.diff(Vn[vs], axis=0), axis=1).sum()))
            bad |= {int(x) for x in (l, m) if x < nc}; continue
        if r[0] == 'arc':
            C[str(i)] = [float(x) for x in r[1]]
        elif r[0] == 'spl':
            C[str(i)] = r[1]
    if bad:
        return bad
    moved = {i: float(np.linalg.norm(Vn[v] - V[v])) for v, i in vid.items()}
    # loops
    def emit(h):
        """New loop from the old half-edges h (closed, in order)."""
        ks = [use[e][0] for e, _ in h]; n = len(h)
        st = next((i for i in range(n) if (E[h[i][0], 1] if h[i][1] else E[h[i][0], 0]) in corner), 0)
        L = []
        for j in range(n):
            e, o_ = h[(st + j) % n]; k, same = use[e]
            if not L or L[-1][0] != k:
                L.append([k, bool(o_) == bool(same)])
        return L
    nxt = {}
    for i, f in enumerate(F):
        for L in f['loops']:
            for j, (e, o_) in enumerate(L):
                q = L[(j + 1) % len(L)]; nxt[(e, bool(o_))] = (q[0], bool(q[1]))
    newF = []
    for i, f in enumerate(F):
        if lab[i] < nc:
            continue
        g = {k: v for k, v in f.items() if k not in ('loops', 'pg')}; g['loops'] = [emit([(e, bool(o_)) for e, o_ in L]) for L in f['loops']]
        newF.append(g)
    for c, s in kind.items():
        todo = {(int(e), bool(o_)) for i in own[c] for L in F[i]['loops'] for e, o_ in L if kept[e]}; loops = []
        while todo:
            h0 = min(todo); h = h0; L = []
            while True:
                todo.discard(h); L.append(h); h = nxt[h]
                while not kept[h[0]]:
                    h = nxt[(h[0], not h[1])]
                if h == h0:
                    break
                if len(L) > 100000:
                    raise ValueError('loop')
            loops.append(emit(L))
        p = prim[pg[own[c][0]]]; A = np.array([F[i].get('area', 0.0) for i in own[c]]); n = (np.array([F[i]['n'] for i in own[c]]) * A[:, None]).sum(0)
        L_ = np.linalg.norm(n); n = n / L_ if L_ > 1e-6 else np.array([0, 0, 1.0])
        g = {'o': [float(x) for x in s.o], 'n': [float(x) for x in n], 'loops': loops, 'area': float(A.sum()), 'rev': bool(p['rev']), 'prim': True}
        d = {'o': [float(x) for x in s.o], 'r': float(s.r)}
        if s.kind != 'sphere':
            d['a'] = [float(x) for x in s.a]
        if s.kind == 'torus':
            d['R'] = float(s.R)
        if s.kind == 'cone':
            d['half'] = float(s.half)
        g[s.kind] = d; g['comp'] = c; newF.append(g)
    cnt = defaultdict(list)
    for g in newF:
        for L in g['loops']:
            for e, o_ in L:
                cnt[e].append(bool(o_))
            for (e, o_), (e2, o2) in zip(L, L[1:] + L[:1]):
                if newE[e][0 if o_ else 1] != newE[e2][1 if o2 else 0]:
                    raise ValueError('loop of %s does not close' % [k for k in KINDS if k in g])
    if sorted(cnt) != list(range(len(newE))) or any(sorted(x) != [False, True] for x in cnt.values()):
        raise ValueError('edges do not pair up')
    r = {k: v for k, v in b.items() if k not in ('V', 'E', 'F', 'C', 'prim')}
    r.update({'V': nV, 'E': newE, 'F': newF, 'C': C})
    # a true arc reaches further than its facets: no outline may cross itself
    X = mts_check.crossings(r, mts_check.around(r, [i for i, g in enumerate(newF) if g.get('prim')]), small=mts_check.SMALL, near=mts_check.NEAR)
    if X:
        at_ = defaultdict(set); ends = defaultdict(set); size = {c: sum(F[i].get('area', 0.0) for i in own[c]) for c in kind}
        for i, g in enumerate(newF):
            if 'comp' in g:
                for L in g['loops']:
                    for e, _ in L:
                        at_[e].add(g['comp'])
                        for v in newE[e]:
                            ends[v].add(g['comp'])
        for fi, e1, e2, w in X:
            if 'comp' not in newF[fi] and all(str(e) not in C and all(moved.get(v, 0.0) < 1e-3 for v in newE[e]) for e in (e1, e2)):
                continue                                      # two edges this step left alone: the mesh itself crosses here
            c = at_[e1] | at_[e2] | ({newF[fi]['comp']} if 'comp' in newF[fi] else set()) or {k for e in (e1, e2) for v in newE[e] for k in ends[v] if moved[v] > 1e-3}
            if c:
                k = min(c, key=lambda k: (size[k], k)); bad.add(k)
                log.append('%s r %.3f: the outline of a face would cross itself by %.3f mm, left as facets' % (kind[k].kind, kind[k].r, w))
        if bad:
            return bad
    for g in newF:
        g.pop('comp', None)
    kc = defaultdict(int)
    for s in kind.values():
        kc[s.kind] += 1
    log.append('%d groups of facets became true faces: %s; %d faces left as facets' % (len(kind), ', '.join('%d %s' % (v, k) for k, v in sorted(kc.items())), nF - sum(len(own[c]) for c in kind)))
    return r


def solved(b, fold=math.cos(math.radians(32.0))):
    """True when no two flat faces meet like the facets of something round."""
    F = b['F']; ef = defaultdict(list)
    for i, f in enumerate(F):
        if not any(k in f for k in KINDS + ('nurbs',)):
            for L in f['loops']:
                for e, _ in L:
                    ef[e].append(i)
    return not any(len(v) == 2 and fold < sum(x * y for x, y in zip(F[v[0]]['n'], F[v[1]]['n'])) < 0.99999 for v in ef.values())


def run(J):
    rep = []
    for i, b in enumerate(J['bodies']):
        log = []
        try:
            J['bodies'][i] = convert(b, log)
        except Exception as ex:
            log.append('true faces step failed (%s: %s), body left unchanged' % (type(ex).__name__, ex))
        rep += ['%s: %s' % (b.get('name', i), l) for l in log]
        c = J['bodies'][i]; c.pop('prim', None)
        if any(f.get('prim') for f in c['F']) and solved(c):
            c['done'] = True
    J['prim_report'] = rep
    return J


if __name__ == '__main__':
    import sys, time
    import mts_facets
    from collections import Counter
    for p in sys.argv[1:]:
        m = mts_facets.load_any(p)
        for si, fs in enumerate(mts_facets.shells(m)):
            sub = m.submesh([fs], append=True, repair=False); sub.merge_vertices(digits_vertex=5)
            if not sub.is_watertight:
                continue
            if sub.volume < 0:
                sub.invert()
            S = mts_facets.Shell(np.asarray(sub.vertices, float), np.asarray(sub.faces, int)); S.regions()
            t = time.time(); f = find(S); t = time.time() - t
            print('%s shell %d: %d regions, %d groups, %.2f s %s' % (p.split('/')[-1], si, f.n, len(f.surf), t, f.log))
            for k, (s, side) in enumerate(f.surf):
                rs = np.nonzero(f.lab == k)[0]
                if len(rs):
                    d = np.abs(s.dist(f.V[f.verts(rs)])); P = f.V[f.verts(rs)]; U = np.linalg.eigh(np.cov((P - P.mean(0)).T))[1]
                print('   bend %.3f e50 %.5f e90 %.5f' % (np.ptp(P @ U[:, 0]), np.median(d), np.percentile(d, 90)), end='')
                print('   %-6s %4d facets %9.2f mm2  r %.4f R %.4f half %.3f o %s a %s  off %.5f' % (s.kind, len(rs), f.area[rs].sum(), s.r, s.R, math.degrees(s.half), s.o.round(3), s.a.round(4), np.abs(s.dist(f.V[f.verts(rs)])).max()))
            un = np.nonzero(f.lab < 0)[0]; big = np.sort(f.area[un])[::-1][:6]
            print('   left: %d regions, biggest %s' % (len(un), big.round(1)))
