#!/usr/bin/env python
"""Sculpted mesh of any size -> net of curved triangle patches (cubic) that closes into a solid, sharp lines kept.

  python mts_curved.py mesh.(bin|stl) -o patches.json [--tris 0 = as many as needed] [--max 50000]

1. overlapping shells joined, needles and tiny edges removed, long edges split      closed / clean / even
2. areas between the sharp lines (a tiny rounding counts as a sharp line)           segment / tidy / crisp
3. reduction to the patch budget that keeps those lines and their shape             reduce / tiny / caps
4. surface directions and rim tangents from the ORIGINAL mesh                       prep
5. better triangles (flips, small moves) judged on the curved corners               flips / move
6. truly flat places become one flat face each                                      flats / flat_net / outlines
7. one cubic curve per edge, shared by its two faces; fans of edges turned apart    curves / spread
8. no patch may fold: the edges of a folded patch go step by step back to straight  safe

Writes {V: corners, E: [corner, corner] per edge, Q: 4 control points per edge,
        mid: 4 inner control points per patch ([1][1] [1][2] [2][1] [2][2] of the 4 x 4 net whose row 0 is corner A),
        sides: [edge, reversed] x 3 per patch (A to B, B to C, C to A), shell: shell per patch,
        planes: [{n, p, loops: [[[edge, reversed], ...], ...], shell}], home: outer shell each shell belongs to, report}.
Corners and edges inside a flat face are no longer used by any face. All numbers in mm."""
import heapq, json, os, sys, time
from math import factorial as f_
import numpy as np
from numba import njit, prange
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# -------------------- closest point on a mesh

@njit(cache=True)
def _cp(px, py, pz, A, B, C):
    """closest point on a triangle (Ericson)"""
    abx, aby, abz = B[0]-A[0], B[1]-A[1], B[2]-A[2]; acx, acy, acz = C[0]-A[0], C[1]-A[1], C[2]-A[2]
    apx, apy, apz = px-A[0], py-A[1], pz-A[2]
    d1 = abx*apx+aby*apy+abz*apz; d2 = acx*apx+acy*apy+acz*apz
    if d1 <= 0 and d2 <= 0: return A[0], A[1], A[2]
    bpx, bpy, bpz = px-B[0], py-B[1], pz-B[2]
    d3 = abx*bpx+aby*bpy+abz*bpz; d4 = acx*bpx+acy*bpy+acz*bpz
    if d3 >= 0 and d4 <= d3: return B[0], B[1], B[2]
    vc = d1*d4-d3*d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        v = d1/(d1-d3+1e-300); return A[0]+v*abx, A[1]+v*aby, A[2]+v*abz
    cpx, cpy, cpz = px-C[0], py-C[1], pz-C[2]
    d5 = abx*cpx+aby*cpy+abz*cpz; d6 = acx*cpx+acy*cpy+acz*cpz
    if d6 >= 0 and d5 <= d6: return C[0], C[1], C[2]
    vb = d5*d2-d1*d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        w = d2/(d2-d6+1e-300); return A[0]+w*acx, A[1]+w*acy, A[2]+w*acz
    va = d3*d6-d5*d4
    if va <= 0 and (d4-d3) >= 0 and (d5-d6) >= 0:
        w = (d4-d3)/((d4-d3)+(d5-d6)+1e-300); return B[0]+w*(C[0]-B[0]), B[1]+w*(C[1]-B[1]), B[2]+w*(C[2]-B[2])
    s = va+vb+vc
    if abs(s) < 1e-300: return A[0], A[1], A[2]
    v = vb/s; w = vc/s
    return A[0]+abx*v+acx*w, A[1]+aby*v+acy*w, A[2]+abz*v+acz*w

@njit(cache=True)
def _build(V, F, lo, h, nx, ny, nz):
    n = nx*ny*nz; cnt = np.zeros(n+1, np.int64); lst = np.empty(0, np.int32)
    for pas in range(2):
        for f in range(len(F)):
            i0 = [0, 0, 0]; i1 = [0, 0, 0]
            for d in range(3):
                a = min(V[F[f, 0], d], V[F[f, 1], d], V[F[f, 2], d]); b = max(V[F[f, 0], d], V[F[f, 1], d], V[F[f, 2], d])
                i0[d] = int((a-lo[d])/h); i1[d] = int((b-lo[d])/h)
            for x in range(i0[0], i1[0]+1):
                for y in range(i0[1], i1[1]+1):
                    for z in range(i0[2], i1[2]+1):
                        k = (x*ny+y)*nz+z
                        if pas == 0: cnt[k+1] += 1
                        else:
                            lst[cnt[k]] = f; cnt[k] += 1
        if pas == 0:
            for k in range(n): cnt[k+1] += cnt[k]
            lst = np.empty(cnt[n], np.int32)
    for k in range(n, 0, -1): cnt[k] = cnt[k-1]
    cnt[0] = 0
    return cnt, lst

@njit(cache=True, parallel=True)
def _query(X, V, F, N, st, lst, lo, h, nx, ny, nz, XN, cosmin, out, dd, tri):
    for i in prange(len(X)):
        px, py, pz = X[i, 0], X[i, 1], X[i, 2]
        cx = min(max(int((px-lo[0])/h), 0), nx-1); cy = min(max(int((py-lo[1])/h), 0), ny-1); cz = min(max(int((pz-lo[2])/h), 0), nz-1)
        best = 1e300; bt = -1; bx = by = bz = 0.0; r = 0; rmax = max(nx, ny, nz)
        while r <= rmax:
            for x in range(max(cx-r, 0), min(cx+r, nx-1)+1):
                for y in range(max(cy-r, 0), min(cy+r, ny-1)+1):
                    edge = abs(x-cx) == r or abs(y-cy) == r
                    zs = 1 if edge or r == 0 else 2*r
                    z = cz-r
                    while z <= cz+r:
                        if 0 <= z < nz:
                            k = (x*ny+y)*nz+z
                            for j in range(st[k], st[k+1]):
                                f = lst[j]
                                if cosmin > -1 and N[f, 0]*XN[i, 0]+N[f, 1]*XN[i, 1]+N[f, 2]*XN[i, 2] < cosmin: continue
                                qx, qy, qz = _cp(px, py, pz, V[F[f, 0]], V[F[f, 1]], V[F[f, 2]])
                                d = (qx-px)**2+(qy-py)**2+(qz-pz)**2
                                if d < best: best = d; bt = f; bx = qx; by = qy; bz = qz
                        z += zs
            # distance from the point to the edge of the searched block
            m = 1e300
            for d in range(3):
                p = X[i, d]-lo[d]; c = (cx, cy, cz)[d]
                m = min(m, p-(c-r)*h, (c+r+1)*h-p)
            if bt >= 0 and m > 0 and best <= m*m: break
            r += 1
            if cosmin > -1 and r*h > 8*h and bt >= 0: break
            if cosmin > -1 and r > 10: break
        out[i, 0] = bx; out[i, 1] = by; out[i, 2] = bz; dd[i] = best**0.5; tri[i] = bt

class Near:
    def __init__(self, V, F):
        self.V = np.ascontiguousarray(V, float); self.F = np.ascontiguousarray(F, np.int64)
        P = self.V[self.F]; n = np.cross(P[:, 1]-P[:, 0], P[:, 2]-P[:, 0]); self.N = n/(np.linalg.norm(n, axis=1, keepdims=True)+1e-300)
        ext = self.V.max(0)-self.V.min(0); e = np.median(np.linalg.norm(P[:, 1]-P[:, 0], axis=1))
        self.h = max(2*e, (np.prod(ext+1e-9)/4e6)**(1/3)); self.lo = self.V.min(0)-1e-6*ext.max()-1e-9
        self.n = [int(x/self.h)+1 for x in (self.V.max(0)-self.lo+1e-9)]
        self.st, self.lst = _build(self.V, self.F, self.lo, self.h, *self.n)
    def __call__(self, X, XN=None, cosmin=-2.0):
        X = np.ascontiguousarray(X, float); o = np.zeros_like(X); d = np.zeros(len(X)); t = np.zeros(len(X), np.int64)
        _query(X, self.V, self.F, self.N, self.st, self.lst, self.lo, self.h, *self.n, X if XN is None else np.ascontiguousarray(XN, float), cosmin, o, d, t)
        return o, d, t

# -------------------- triangle nets

def unit(a):
    return a / (np.linalg.norm(a, axis=-1, keepdims=True) + 1e-300)

def fnorm(V, F):
    return unit(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]))

def edges(F):
    """unique edges (a<b) with their two faces: E (n,2), EF (n,2), FE (f,3) edge k = corner k -> k+1"""
    h = np.stack([F, np.roll(F, -1, 1)], 2).reshape(-1, 2); s = np.sort(h, 1)
    u, inv, c = np.unique(s[:, 0].astype(np.int64) * (F.max() + 1) + s[:, 1], return_inverse=True, return_counts=True)
    if (c != 2).any(): raise SystemExit('net: mesh is not closed')
    o = np.argsort(inv.ravel(), kind='stable').reshape(-1, 2)
    E = s[o[:, 0]]; EF = o // 3
    return E, EF, inv.reshape(-1, 3)

def apex(F, f, a, b):
    T = F[f]; k = np.argmax((T != a[:, None]) & (T != b[:, None]), 1); return T[np.arange(len(f)), k]

def delaunay(V, F, cr, near, passes=10):
    """Delaunay flips inside smooth areas"""
    F = np.array(F); tot = 0
    for _ in range(passes):
        E, EF, FE = edges(F); n = fnorm(V, F); a, b = E[:, 0], E[:, 1]; f, g = EF[:, 0], EF[:, 1]
        c, d = apex(F, f, a, b), apex(F, g, a, b)
        def ang(p, q, r):
            u, w = V[q] - V[p], V[r] - V[p]; return np.arctan2(np.linalg.norm(np.cross(u, w), axis=1), (u * w).sum(1))
        s = ang(c, a, b) + ang(d, a, b); want = np.where((s > np.pi + 0.05) & ((n[f] * n[g]).sum(1) > 0.6))[0]
        have = set(map(tuple, E.tolist())); val = np.bincount(F.ravel(), minlength=len(V))
        busy = set(); k = 0
        for i in want[np.argsort(-s[want])]:
            e = (int(a[i]), int(b[i]))
            if e in cr: continue
            fi, gi, ci, di = int(f[i]), int(g[i]), int(c[i]), int(d[i])
            if fi in busy or gi in busy or (min(ci, di), max(ci, di)) in have or min(val[e[0]], val[e[1]]) <= 4: continue
            T = F[fi].tolist(); j = T.index(ci); x, y = T[(j + 1) % 3], T[(j + 2) % 3]           # c, x, y ; other side y, x, d
            n1 = np.cross(V[x] - V[ci], V[di] - V[ci]); n2 = np.cross(V[di] - V[ci], V[y] - V[ci]); m = n[fi] + n[gi]
            l1, l2 = np.linalg.norm(n1), np.linalg.norm(n2); lm = np.linalg.norm(m)
            if l1 < 1e-9 or l2 < 1e-9 or n1 @ m < 0.8 * l1 * lm or n2 @ m < 0.8 * l2 * lm: continue
            F[fi] = (ci, x, di); F[gi] = (ci, di, y); have.add((min(ci, di), max(ci, di))); have.discard(e); val[x] -= 1; val[y] -= 1; val[ci] += 1; val[di] += 1
            busy.update((fi, gi)); k += 1
        tot += k
        if k < 5: break
    return F, tot

def vkind(nv, cr):
    nb = [[] for _ in range(nv)]
    for a, b in cr: nb[a].append(b); nb[b].append(a)
    return nb

def slide(V, polyE, cr, near, N, rounds=3, lam=0.6):
    """Move vertices sideways towards the middle of their neighbours, staying on the original surface.
    Crease vertices slide along their crease, corners and crease ends stay."""
    nv = len(V); cn = vkind(nv, cr); deg = np.array([len(x) for x in cn])
    c2 = np.where(deg == 2)[0]; A = np.array([cn[i] for i in c2]).reshape(-1, 2)
    a, b = polyE[:, 0], polyE[:, 1]; cnt = np.bincount(polyE.ravel(), minlength=nv).astype(float)[:, None]
    for _ in range(rounds):
        S_ = np.zeros_like(V); np.add.at(S_, a, V[b]); np.add.at(S_, b, V[a]); D = S_ / cnt - V
        n = N(V); D -= (D * n).sum(1, keepdims=True) * n
        if len(c2):
            t = V[A[:, 1]] - V[A[:, 0]]; l = np.linalg.norm(t, axis=1, keepdims=True) + 1e-300; t = t / l
            m = (V[A[:, 0]] + V[A[:, 1]]) / 2 - V[c2]; D[c2] = (m * t).sum(1, keepdims=True) * t
        D[(deg != 2) & (deg > 0)] = 0
        X = V + lam * D; c, dd, tri = near(X, n, 0.2); ok = (tri >= 0) & (deg == 0)
        X[ok] = c[ok]
        if len(c2):
            c, dd, tri = near(X[c2]); X[c2] = c
        V = X
    return V

# -------------------- areas between sharp lines

@njit(cache=True)
def _flood(lab, FN, D, ok):
    """labels grow into the unlabelled triangles, nearest first (D = step length per corner-edge)"""
    heap = [(0.0, 0, 0)]; heap.pop(); n = len(lab)
    for f in range(n):
        if lab[f] >= 0:
            for j in range(3):
                g = FN[f, j]
                if lab[g] < 0: heap.append((D[f, j], f, g))
    heapq.heapify(heap)
    while len(heap):
        c, f, g = heapq.heappop(heap)
        if lab[g] >= 0: continue
        lab[g] = lab[f]
        for j in range(3):
            x = FN[g, j]
            if lab[x] < 0: heapq.heappush(heap, (c+D[g, j], g, x))

def neigh(F, EF, FE):
    r = np.arange(len(F)); return np.stack([np.where(EF[FE[:, j], 0] == r, EF[FE[:, j], 1], EF[FE[:, j], 0]) for j in range(3)], 1)

def turn(V, F, near, r, X=None, n=None, dirs=4):
    """largest turn (degrees) of the surface normal from one side of each triangle's centre to the other, at distance r"""
    n = fnorm(V, F) if n is None else n; X = V[F].mean(1) if X is None else X
    a = unit(np.cross(n, np.where(np.abs(n[:, [2]]) < 0.8, [[0., 0, 1]], [[1., 0, 0]]))); b = np.cross(n, a); T = np.zeros(len(X))
    for k in range(dirs):
        t = np.pi*k/dirs; d = np.cos(t)*a+np.sin(t)*b; m = []
        for s in (1, -1):
            _, _, i = near(X+s*r*d, n, -0.2); m.append(np.where((i >= 0)[:, None], near.N[np.maximum(i, 0)], n))
        T = np.maximum(T, np.degrees(np.arccos(np.clip((m[0]*m[1]).sum(1), -1, 1))))
    return T

def segment(V, F, near, r, amin, rim=45.0, link=40.0):
    E, EF, FE = edges(F); n = fnorm(V, F); J = np.degrees(np.arccos(np.clip((n[EF[:, 0]]*n[EF[:, 1]]).sum(1), -1, 1)))
    P = V[F]; A = np.linalg.norm(np.cross(P[:, 1]-P[:, 0], P[:, 2]-P[:, 0]), axis=1)/2; T = turn(V, F, near, r, n=n)
    free = T < rim; ok = (J < link) & free[EF].all(1); e = EF[ok]
    k, lab = connected_components(coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(len(F),)*2), directed=False)
    ar = np.bincount(lab, A, k); seed = (ar > amin) & (np.bincount(lab, free, k) > 0); new = np.full(k, -1); new[seed] = np.arange(seed.sum()); lab = new[lab]; lab[~free] = -1
    FN = neigh(F, EF, FE); C = P.mean(1); M = (V[E[:, 0]]+V[E[:, 1]])/2
    D = np.stack([np.linalg.norm(C-M[FE[:, j]], axis=1)+np.linalg.norm(C[FN[:, j]]-M[FE[:, j]], axis=1) for j in range(3)], 1)
    _flood(lab, FN, D, free)
    return lab, T, (E, EF, FE), int(seed.sum())

def tidy(V, F, lab, info, rounds=20):
    """shorter borders"""
    E, EF, FE = info; FN = neigh(F, EF, FE); L = np.linalg.norm(V[E[:, 1]]-V[E[:, 0]], axis=1); CE = L[FE]
    for _ in range(rounds):
        NB = lab[FN]; best = lab.copy(); gain = np.zeros(len(F)); c0 = (CE*(NB != lab[:, None])).sum(1)
        for j in range(3):
            c = (CE*(NB != NB[:, [j]])).sum(1); g = c0-c; m = (NB[:, j] != lab) & (g > gain+1e-12); best[m] = NB[m, j]; gain[m] = g[m]
        m = gain > 1e-9
        if not m.any(): break
        pr = gain+1e-9*np.arange(len(F)); m &= ~(((pr[FN] > pr[:, None]) & (gain[FN] > 1e-9)).any(1)); lab = np.where(m, best, lab)
    return lab

# -------------------- points on the sharp lines

def chains(c):
    """c (k,2) edges -> list of (vertex list, closed)"""
    nb = {}
    for a, b in c.tolist(): nb.setdefault(a, []).append(b); nb.setdefault(b, []).append(a)
    used = set(); out = []
    def walk(v, w):
        L = [v, w]; used.add((v, w)); used.add((w, v))
        while len(nb[L[-1]]) == 2 and L[-1] != v:
            x = nb[L[-1]]; y = x[0] if x[1] == L[-2] else x[1]; used.add((L[-1], y)); used.add((y, L[-1])); L.append(y)
        return L
    for v in nb:
        if len(nb[v]) != 2:
            for w in nb[v]:
                if (v, w) not in used: L = walk(v, w); out.append((L, False)) if L[0] != L[-1] else out.append((L, False))
    for v in nb:
        for w in nb[v]:
            if (v, w) not in used: out.append((walk(v, w), True))
    return out

def smooth_line(P, closed, r, h):
    """points every h mm along the line, smoothed over about r mm: X, arc position s, total length"""
    d = np.linalg.norm(np.diff(P, axis=0), axis=1); s = np.concatenate([[0], np.cumsum(d)]); L = s[-1]; n = max(8, int(np.ceil(L/h)))
    t = np.linspace(0, L, n+1); X = np.stack([np.interp(t, s, P[:, k]) for k in range(3)], 1)
    k = max(1, min(int(round((r/(L/n+1e-300))**2)), n*n))
    for _ in range(k):
        Y = X.copy()
        if closed: Z = X[:-1]; Z = 0.5*Z+0.25*(np.roll(Z, 1, 0)+np.roll(Z, -1, 0)); Y[:-1] = Z; Y[-1] = Z[0]
        else: Y[1:-1] = 0.5*X[1:-1]+0.25*(X[:-2]+X[2:])
        X = Y
    return X, t, L, s

def points(V, c, r, deg, lmax, lmin):
    """vertices of the sharp lines that stay: spread evenly over the turn (deg per step) and the length (lmax per step)"""
    keep = np.zeros(len(V), bool); n_ = []
    for ch, closed in chains(c):
        P = V[ch]; X, t, L, s = smooth_line(P, closed, r, r/3); D = np.diff(X, axis=0); D /= np.linalg.norm(D, axis=1)[:, None]+1e-300
        if closed: a = np.degrees(np.arccos(np.clip((D*np.roll(D, -1, 0)).sum(1), -1, 1)))
        else: a = np.concatenate([np.degrees(np.arccos(np.clip((D[:-1]*D[1:]).sum(1), -1, 1))), [0]])
        w = np.concatenate([[0], np.cumsum(np.minimum(np.maximum(a/deg, (t[1]-t[0])/lmax), (t[1]-t[0])/lmin))]); n = int(np.ceil(w[-1]-0.3)); n = max(n, 3 if closed else 1); n = min(n, len(ch)-1); n_.append(n)
        ws = np.interp(s, t, w)/w[-1]*n; ch = np.array(ch)
        off = 0.0
        for i in range(n+(0 if closed else 1)):
            j = int(np.argmin(np.abs(ws-i))); keep[ch[j]] = True
    return keep, n_

# -------------------- reduction

@njit(cache=True)
def opposite(F):
    """twin corner of corner 3f+k (edge F[f,k] -> F[f,k+1]); -1 when missing / double"""
    n = F.shape[0]; nv = 0
    for f in range(n):
        for k in range(3): nv = max(nv, F[f, k]+1)
    cnt = np.zeros(nv+1, np.int64)
    for f in range(n):
        for k in range(3): cnt[F[f, k]+1] += 1
    for v in range(nv): cnt[v+1] += cnt[v]
    pos = cnt[:-1].copy(); lst = np.empty(3*n, np.int64)
    for f in range(n):
        for k in range(3): v = F[f, k]; lst[pos[v]] = 3*f+k; pos[v] += 1
    opp = -np.ones(3*n, np.int64); bad = 0
    for f in range(n):
        for k in range(3):
            a, b = F[f, k], F[f, (k+1) % 3]; m = 0
            for j in range(cnt[b], cnt[b+1]):
                h = lst[j]; g = h//3
                if F[g, (h % 3+1) % 3] == a: m += 1; opp[3*f+k] = h
            if m != 1: bad += 1
    return opp, bad

@njit(cache=True)
def _prev(h): return h-1 if h % 3 else h+2
@njit(cache=True)
def _next(h): return h+1 if h % 3 < 2 else h-2

@njit(cache=True)
def _qval(Q, x, y, z):
    return (Q[0]*x*x+2*Q[1]*x*y+2*Q[2]*x*z+2*Q[3]*x+Q[4]*y*y+2*Q[5]*y*z+2*Q[6]*y+Q[7]*z*z+2*Q[8]*z+Q[9])

@njit(cache=True)
def _qplane(Q, nx, ny, nz, d, w):
    Q[0] += w*nx*nx; Q[1] += w*nx*ny; Q[2] += w*nx*nz; Q[3] += w*nx*d; Q[4] += w*ny*ny; Q[5] += w*ny*nz; Q[6] += w*ny*d
    Q[7] += w*nz*nz; Q[8] += w*nz*d; Q[9] += w*d*d

@njit(cache=True)
def _opt(Q, ax, ay, az, eps):
    """minimum of the quadric, pulled a little towards (ax, ay, az)"""
    a, b, c, e, f, i = Q[0]+eps, Q[1], Q[2], Q[4]+eps, Q[5], Q[7]+eps
    rx, ry, rz = -Q[3]+eps*ax, -Q[6]+eps*ay, -Q[8]+eps*az
    A = e*i-f*f; B = c*f-b*i; C = b*f-c*e; D = a*A+b*B+c*C
    if abs(D) < 1e-30: return ax, ay, az
    E = a*i-c*c; G = b*c-a*f; H = a*e-b*b
    return (A*rx+B*ry+C*rz)/D, (B*rx+E*ry+G*rz)/D, (C*rx+G*ry+H*rz)/D

@njit(cache=True)
def _place(h, F, V, Q, cd, crease, eps, lam):
    """(cost, x, y, z, keep): keep 0 = edge may not go, 1 = allowed"""
    f, k = h//3, h % 3; a, b = F[f, k], F[f, (k+1) % 3]; q = Q[a]+Q[b]
    L = (V[a, 0]-V[b, 0])**2+(V[a, 1]-V[b, 1])**2+(V[a, 2]-V[b, 2])**2
    if cd[a] and cd[b]:
        if not crease[h] or (cd[a] != 2 and cd[b] != 2): return -1.0, 0.0, 0.0, 0.0
    if (cd[a] and not cd[b]) or (cd[a] > 2) or (cd[a] and cd[a] != 2): x, y, z = V[a, 0], V[a, 1], V[a, 2]
    elif (cd[b] and not cd[a]) or (cd[b] and cd[b] != 2): x, y, z = V[b, 0], V[b, 1], V[b, 2]
    elif cd[a] and cd[b]:                                       # along a sharp line: one of its own points
        if _qval(q, V[a, 0], V[a, 1], V[a, 2]) <= _qval(q, V[b, 0], V[b, 1], V[b, 2]): x, y, z = V[a, 0], V[a, 1], V[a, 2]
        else: x, y, z = V[b, 0], V[b, 1], V[b, 2]
    else: x, y, z = _opt(q, (V[a, 0]+V[b, 0])/2, (V[a, 1]+V[b, 1])/2, (V[a, 2]+V[b, 2])/2, eps)
    d = max((x-V[a, 0])**2+(y-V[a, 1])**2+(z-V[a, 2])**2, (x-V[b, 0])**2+(y-V[b, 1])**2+(z-V[b, 2])**2)
    if d > 1.5*L: x, y, z = (V[a, 0]+V[b, 0])/2, (V[a, 1]+V[b, 1])/2, (V[a, 2]+V[b, 2])/2
    return max(_qval(q, x, y, z), 0.0)+lam*L*L, x, y, z

@njit(cache=True)
def _shape(x, y, z, px, py, pz, qx, qy, qz):
    ax, ay, az = px-x, py-y, pz-z; bx, by, bz = qx-x, qy-y, qz-z
    nx, ny, nz = ay*bz-az*by, az*bx-ax*bz, ax*by-ay*bx; l = (nx*nx+ny*ny+nz*nz)**0.5
    s = ax*ax+ay*ay+az*az+bx*bx+by*by+bz*bz+(px-qx)**2+(py-qy)**2+(pz-qz)**2
    return nx, ny, nz, l, 3.4641016*l/(s+1e-300)

@njit(cache=True)
def reduce(V, F, lab, target, maxerr, lam, wc, cosn, qmin, keep):
    """V, F, lab (face labels) -> reduced V, F, lab. wc = weight of the crease planes."""
    nf = F.shape[0]; nv = V.shape[0]; V = V.copy(); F = F.copy(); keep = keep.copy()
    opp, bad = opposite(F)
    if bad: return V, F, lab, -bad, 0.0
    Q = np.zeros((nv, 10)); crease = np.zeros(3*nf, np.bool_); cd = np.zeros(nv, np.int64); vh = -np.ones(nv, np.int64)
    for f in range(nf):
        a, b, c = F[f, 0], F[f, 1], F[f, 2]
        nx, ny, nz, l, _ = _shape(V[a, 0], V[a, 1], V[a, 2], V[b, 0], V[b, 1], V[b, 2], V[c, 0], V[c, 1], V[c, 2])
        if l > 0:
            nx /= l; ny /= l; nz /= l; d = -(nx*V[a, 0]+ny*V[a, 1]+nz*V[a, 2])
            for v in (a, b, c): _qplane(Q[v], nx, ny, nz, d, l/6)
        for k in range(3):
            h = 3*f+k; vh[F[f, k]] = h
            if lab[opp[h]//3] != lab[f]:
                crease[h] = True; p, q = F[f, k], F[f, (k+1) % 3]; cd[p] += 1     # each crease edge counts once per end (one half-edge starts at each)
                if l > 0:
                    ex, ey, ez = V[q, 0]-V[p, 0], V[q, 1]-V[p, 1], V[q, 2]-V[p, 2]
                    mx, my, mz = ey*nz-ez*ny, ez*nx-ex*nz, ex*ny-ey*nx; ll = (mx*mx+my*my+mz*mz)**0.5
                    if ll > 0:
                        mx /= ll; my /= ll; mz /= ll; d = -(mx*V[p, 0]+my*V[p, 1]+mz*V[p, 2])
                        _qplane(Q[p], mx, my, mz, d, wc*ll*ll); _qplane(Q[q], mx, my, mz, d, wc*ll*ll)
    eps = 1e-3*lam if lam > 0 else 1e-9
    ver = np.zeros(nv, np.int64); dead = np.zeros(nf, np.bool_); mark = np.zeros(nv, np.int64); stamp = 0
    heap = [(0.0, 0, 0, 0)]; heap.pop()
    for h in range(3*nf):
        if h < opp[h]:
            c, x, y, z = _place(h, F, V, Q, cd, crease, eps, lam)
            if c >= 0: heap.append((c, h, 0, 0))
    heapq.heapify(heap); alive = nf; last = 0.0
    while alive > target and len(heap):
        cost, h, va, vb = heapq.heappop(heap)
        if dead[h//3]: continue
        a, b = F[h//3, h % 3], F[h//3, (h % 3+1) % 3]
        if ver[a] != va or ver[b] != vb: continue
        if cost > maxerr: break
        c0, x, y, z = _place(h, F, V, Q, cd, crease, eps, lam)
        if c0 < 0: continue
        o = opp[h]; f, g = h//3, o//3; c, d = F[f, (h % 3+2) % 3], F[g, (o % 3+2) % 3]
        # single-triangle areas and ears stay
        if crease[h] and ((crease[_next(h)] and crease[_prev(h)]) or (crease[_next(o)] and crease[_prev(o)])): continue
        # sharp line: the new edge may not cut off too much of the original line
        ha = -1; hb = -1; atb = True
        if crease[h]:
            i = opp[_prev(h)]
            while i != h:
                if crease[i]: ha = i
                i = opp[_prev(i)]
            i = opp[_prev(o)]
            while i != o:
                if crease[i]: hb = i
                i = opp[_prev(i)]
            good = False; bx = 1e300
            for s in range(2):                                  # 0: point of b stays, 1: point of a stays
                if s == 0: hh, v, vk, kp = ha, b, cd[a], keep[a]
                else: hh, v, vk, kp = hb, a, cd[b], keep[b]
                if hh < 0 or vk != 2 or kp: continue
                e = _qval(Q[a]+Q[b], V[v, 0], V[v, 1], V[v, 2])
                if e < bx: bx = e; good = True; atb = s == 0; x, y, z = V[v, 0], V[v, 1], V[v, 2]
            if not good: continue
        # link condition
        stamp += 1; i = h; na = 0
        while True:                                             # neighbours of a
            mark[F[i//3, (i % 3+1) % 3]] = stamp; na += 1
            i = opp[_prev(i)]
            if i == h: break
        i = o; nb = 0; com = 0
        while True:
            w = F[i//3, (i % 3+1) % 3]
            if mark[w] == stamp: com += 1
            nb += 1; i = opp[_prev(i)]
            if i == o: break
        if com != 2 or na+nb-4 < 3: continue
        # valence of c and d must stay above 3
        ok = True
        for s in (_prev(h), _prev(o)):
            i = s; n = 0
            while True:
                n += 1; i = opp[_prev(i)]
                if i == s or n > 4: break
            if n <= 3: ok = False
        if not ok: continue
        if na+nb-4 > 12: continue
        # no triangle may flip or become a needle
        for s in (h, o):
            i = opp[_prev(s)]
            while True:
                if i == s: break
                ff = i//3
                if ff != f and ff != g:
                    v0 = F[ff, i % 3]; p, q = F[ff, (i % 3+1) % 3], F[ff, (i % 3+2) % 3]
                    ox, oy, oz, ol, os_ = _shape(V[v0, 0], V[v0, 1], V[v0, 2], V[p, 0], V[p, 1], V[p, 2], V[q, 0], V[q, 1], V[q, 2])
                    nx, ny, nz, l, sh = _shape(x, y, z, V[p, 0], V[p, 1], V[p, 2], V[q, 0], V[q, 1], V[q, 2])
                    if l <= 0 or (ol > 0 and ox*nx+oy*ny+oz*nz < cosn*l*ol) or sh < min(qmin, 0.8*os_): ok = False; break
                i = opp[_prev(i)]
            if not ok: break
        if not ok:
            continue
        if crease[h] and not atb: keep[b] = keep[a]
        # collapse: keep b, drop a
        i = opp[_prev(h)]
        while i != h:
            F[i//3, i % 3] = b; i = opp[_prev(i)]
        V[b, 0] = x; V[b, 1] = y; V[b, 2] = z
        for j in range(10): Q[b, j] += Q[a, j]
        if crease[h]: ncd = cd[a]+cd[b]-2
        else: ncd = cd[a]+cd[b]
        for s in (h, o):
            n1, p1 = opp[_next(s)], opp[_prev(s)]; cr = crease[n1] or crease[p1]
            if crease[n1] and crease[p1]: ncd -= 1; w = F[s//3, (s % 3+2) % 3]; cd[w] -= 1
            opp[n1] = p1; opp[p1] = n1; crease[n1] = cr; crease[p1] = cr
            # n1 : c->b side outside ... starts at c or b
            vh[F[n1//3, n1 % 3]] = n1; vh[F[p1//3, p1 % 3]] = p1
        cd[b] = ncd; dead[f] = True; dead[g] = True; alive -= 2; ver[b] += 1; last = cost
        s = vh[b]; i = s
        while True:
            w = F[i//3, (i % 3+1) % 3]
            e = i
            c1, x1, y1, z1 = _place(e, F, V, Q, cd, crease, eps, lam)
            if c1 >= 0: heapq.heappush(heap, (c1, e, ver[b], ver[w]))
            i = opp[_prev(i)]
            if i == s: break
    used = -np.ones(nv, np.int64); m = 0; keep = np.where(~dead)[0]
    F2 = np.empty((len(keep), 3), np.int64)
    for j in range(len(keep)):
        for k in range(3):
            v = F[keep[j], k]
            if used[v] < 0: used[v] = m; m += 1
            F2[j, k] = used[v]
    V2 = np.empty((m, 3))
    for v in range(nv):
        if used[v] >= 0: V2[used[v]] = V[v]
    return V2, F2, lab[keep], alive, last

# -------------------- flips

@njit(cache=True)
def _dir(V, vt, kind, v, w, cr, out):
    dx, dy, dz = V[w, 0]-V[v, 0], V[w, 1]-V[v, 1], V[w, 2]-V[v, 2]
    if cr and kind[v] == 1:
        s = 1.0 if vt[v, 0]*dx+vt[v, 1]*dy+vt[v, 2]*dz >= 0 else -1.0
        dx, dy, dz = s*vt[v, 0], s*vt[v, 1], s*vt[v, 2]
    out[0] = dx; out[1] = dy; out[2] = dz

@njit(cache=True)
def _corner(V, Sn, vt, kind, v, s, w1, c1, w2, c2, d1, d2):
    """angle in degrees at v from v->w1 to v->w2 round the surface normal, folded so that both 0 and 180 are bad"""
    _dir(V, vt, kind, v, w1, c1, d1); _dir(V, vt, kind, v, w2, c2, d2)
    nx, ny, nz = Sn[s, 0], Sn[s, 1], Sn[s, 2]
    a = d1[0]*nx+d1[1]*ny+d1[2]*nz; b = d2[0]*nx+d2[1]*ny+d2[2]*nz
    l1 = (d1[0]**2+d1[1]**2+d1[2]**2)**0.5; l2 = (d2[0]**2+d2[1]**2+d2[2]**2)**0.5
    if abs(a) > 0.85*l1 or abs(b) > 0.85*l2: return -90.0
    x1, y1, z1 = d1[0]-a*nx, d1[1]-a*ny, d1[2]-a*nz; x2, y2, z2 = d2[0]-b*nx, d2[1]-b*ny, d2[2]-b*nz
    cx, cy, cz = y1*z2-z1*y2, z1*x2-x1*z2, x1*y2-y1*x2
    g = np.degrees(np.arctan2(cx*nx+cy*ny+cz*nz, x1*x2+y1*y2+z1*z2))
    return g if g < 90 else 180-g

@njit(cache=True)
def score(V, Sn, vt, kind, a, b, c, sa, sb, sc, ab, bc, ca, d1, d2):
    x = _corner(V, Sn, vt, kind, a, sa, b, ab, c, ca, d1, d2)
    y = _corner(V, Sn, vt, kind, b, sb, c, bc, a, ab, d1, d2)
    z = _corner(V, Sn, vt, kind, c, sc, a, ca, b, bc, d1, d2)
    return min(x, y, z)

@njit(cache=True)
def scores(V, F, sec, crease, Sn, vt, kind):
    d1 = np.empty(3); d2 = np.empty(3); r = np.empty(len(F))
    for f in range(len(F)): r[f] = score(V, Sn, vt, kind, F[f, 0], F[f, 1], F[f, 2], sec[f, 0], sec[f, 1], sec[f, 2], crease[3*f], crease[3*f+1], crease[3*f+2], d1, d2)
    return r

@njit(cache=True)
def flips(V, F, sec, crease, Sn, vt, kind, passes, gain):
    F = F.copy(); sec = sec.copy(); crease = crease.copy(); opp, bad = opposite(F); n = 0; d1 = np.empty(3); d2 = np.empty(3)
    sc = scores(V, F, sec, crease, Sn, vt, kind)
    for p in range(passes):
        m = 0
        for h in range(3*len(F)):
            o = opp[h]
            if o < h or crease[h]: continue
            f, g = h//3, o//3; a, b = F[f, h % 3], F[f, (h % 3+1) % 3]; c, d = F[f, (h % 3+2) % 3], F[g, (o % 3+2) % 3]
            if c == d: continue
            old = min(sc[f], sc[g])
            if old > 50: continue
            hn, hp, on, op = _next(h), _prev(h), _next(o), _prev(o)      # hn: b->c  hp: c->a  on: a->d  op: d->b
            sa, sb, s_c, sd = sec[f, h % 3], sec[f, hn % 3], sec[f, hp % 3], sec[g, op % 3]
            x = score(V, Sn, vt, kind, c, d, b, s_c, sd, sb, False, crease[op], crease[hn], d1, d2)
            if x <= old+gain: continue
            y = score(V, Sn, vt, kind, d, c, a, sd, s_c, sa, False, crease[hp], crease[on], d1, d2)
            if y <= old+gain: continue
            # c-d may not be an edge already
            i = hp; ex = False
            while True:
                if F[i//3, (i % 3+1) % 3] == d: ex = True; break
                i = opp[_prev(i)]
                if i == hp: break
            if ex: continue
            # valence of a and b stays at least 3
            k = 0; i = h
            while True:
                k += 1; i = opp[_prev(i)]
                if i == h: break
            if k <= 3: continue
            k = 0; i = o
            while True:
                k += 1; i = opp[_prev(i)]
                if i == o: break
            if k <= 3: continue
            e1, e2, e3, e4 = opp[op], opp[hn], opp[hp], opp[on]; c1, c2, c3, c4 = crease[op], crease[hn], crease[hp], crease[on]
            F[f, 0], F[f, 1], F[f, 2] = c, d, b; sec[f, 0], sec[f, 1], sec[f, 2] = s_c, sd, sb
            F[g, 0], F[g, 1], F[g, 2] = d, c, a; sec[g, 0], sec[g, 1], sec[g, 2] = sd, s_c, sa
            opp[3*f] = 3*g; opp[3*g] = 3*f; crease[3*f] = False; crease[3*g] = False
            opp[3*f+1] = e1; opp[e1] = 3*f+1; crease[3*f+1] = c1; opp[3*f+2] = e2; opp[e2] = 3*f+2; crease[3*f+2] = c2
            opp[3*g+1] = e3; opp[e3] = 3*g+1; crease[3*g+1] = c3; opp[3*g+2] = e4; opp[e4] = 3*g+2; crease[3*g+2] = c4
            sc[f] = x; sc[g] = y; m += 1
        n += m
        if not m: break
    return F, sec, crease, n, sc

# -------------------- moves

@njit(cache=True)
def move(V, F, sec, crease, Sn, vt, kind, cd, good, rounds, steps, rimmax):
    """V is changed in place; returns the number of moves"""
    nv = len(V); opp, bad = opposite(F); vh = -np.ones(nv, np.int64); d1 = np.empty(3); d2 = np.empty(3); n = 0
    for f in range(len(F)):
        for k in range(3): vh[F[f, k]] = 3*f+k
    for r in range(rounds):
        m = 0
        for v in range(nv):
            if vh[v] < 0 or kind[v] == 2: continue
            rim = cd[v] > 0
            if rim and (kind[v] != 1 or rimmax <= 0): continue
            # worst score and size of the ring
            def_ = 1e9; cx = cy = cz = 0.0; size = 1e300; k = 0; i = vh[v]
            while True:
                f = i//3
                x = score(V, Sn, vt, kind, F[f, 0], F[f, 1], F[f, 2], sec[f, 0], sec[f, 1], sec[f, 2], crease[3*f], crease[3*f+1], crease[3*f+2], d1, d2)
                def_ = min(def_, x); w = F[f, (i % 3+1) % 3]; cx += V[w, 0]; cy += V[w, 1]; cz += V[w, 2]; k += 1
                l = ((V[w, 0]-V[v, 0])**2+(V[w, 1]-V[v, 1])**2+(V[w, 2]-V[v, 2])**2)**0.5; size = min(size, l)
                i = opp[_prev(i)]
                if i == vh[v]: break
            if def_ >= good: continue
            ox, oy, oz = V[v, 0], V[v, 1], V[v, 2]; best = def_+0.5; bx, by, bz = ox, oy, oz; moved = False
            s = sec[vh[v]//3, vh[v] % 3]; nx, ny, nz = Sn[s, 0], Sn[s, 1], Sn[s, 2]
            if rim: t1 = (vt[v, 0], vt[v, 1], vt[v, 2]); nc = 2
            else:
                gx, gy, gz = cx/k-ox, cy/k-oy, cz/k-oz; g = gx*nx+gy*ny+gz*nz; gx -= g*nx; gy -= g*ny; gz -= g*nz
                ax, ay, az = (1.0, 0.0, 0.0) if abs(nx) < 0.6 else (0.0, 1.0, 0.0)
                ux, uy, uz = ny*az-nz*ay, nz*ax-nx*az, nx*ay-ny*ax; l = (ux*ux+uy*uy+uz*uz)**0.5; ux /= l; uy /= l; uz /= l
                wx, wy, wz = ny*uz-nz*uy, nz*ux-nx*uz, nx*uy-ny*ux; nc = 10
                size = max(size, 0.5*(gx*gx+gy*gy+gz*gz)**0.5)
            for st in range(steps):
                h = size*0.4/(2**st)
                if rim: h = min(h, rimmax/(2**st))
                for c in range(nc):
                    if rim: q = h if c == 0 else -h; V[v, 0] = ox+q*t1[0]; V[v, 1] = oy+q*t1[1]; V[v, 2] = oz+q*t1[2]
                    elif c >= 8:
                        q = 1.0 if c == 8 else 0.5; V[v, 0] = ox+q*gx/(2**st); V[v, 1] = oy+q*gy/(2**st); V[v, 2] = oz+q*gz/(2**st)
                    else:
                        a = 0.785398*c; p, q = h*np.cos(a), h*np.sin(a); V[v, 0] = ox+p*ux+q*wx; V[v, 1] = oy+p*uy+q*wy; V[v, 2] = oz+p*uz+q*wz
                    x = 1e9; i = vh[v]
                    while True:
                        f = i//3
                        y = score(V, Sn, vt, kind, F[f, 0], F[f, 1], F[f, 2], sec[f, 0], sec[f, 1], sec[f, 2], crease[3*f], crease[3*f+1], crease[3*f+2], d1, d2)
                        x = min(x, y)
                        if x <= best: break
                        i = opp[_prev(i)]
                        if i == vh[v]: break
                    if x > best: best = x; bx, by, bz = V[v, 0], V[v, 1], V[v, 2]; moved = True
                if moved: break
            V[v, 0] = bx; V[v, 1] = by; V[v, 2] = bz
            if moved: m += 1
        n += m
        if not m: break
    return n

# -------------------- curved patches

def corner_normals(V, F, E, EF, ok):
    """normal per face corner, averaged over the faces reached over ok edges"""
    n = fnorm(V, F); P = V[F]
    A = np.stack([np.arctan2(np.linalg.norm(np.cross(P[:, (k+1) % 3]-P[:, k], P[:, (k+2) % 3]-P[:, k]), axis=1), ((P[:, (k+1) % 3]-P[:, k])*(P[:, (k+2) % 3]-P[:, k])).sum(1)) for k in range(3)], 1)
    s = sectors(F, E, EF, ok); S_ = np.zeros((s.max()+1, 3)); np.add.at(S_, s.ravel(), (n[:, None]*A[:, :, None]).reshape(-1, 3))
    return unit(S_)[s]                                          # (f, 3, 3)

def sectors(F, E, EF, smooth):
    """number per corner: corners round one vertex that are connected over smooth edges share it"""
    f, g = EF[smooth, 0], EF[smooth, 1]; r = []; c = []
    for k in (0, 1):
        v = E[smooth, k]; r.append(3*f+np.argmax(F[f] == v[:, None], 1)); c.append(3*g+np.argmax(F[g] == v[:, None], 1))
    r = np.concatenate(r); c = np.concatenate(c)
    return connected_components(coo_matrix((np.ones(len(r)), (r, c)), shape=(3*len(F),)*2), directed=False)[1].reshape(-1, 3)

def bary(X, A, B, C):
    v0, v1, v2 = B-A, C-A, X-A; a, b, c = (v0*v0).sum(1), (v0*v1).sum(1), (v1*v1).sum(1); d, e = (v2*v0).sum(1), (v2*v1).sum(1)
    D = a*c-b*b+1e-300; v = (c*d-b*e)/D; w = (a*e-b*d)/D; return np.clip(np.stack([1-v-w, v, w], 1), 0, 1)

class Orig:
    """the fine mesh: points, normals away from the sharp lines, and the sharp lines themselves"""
    def __init__(self, V, F, near, lab, info, free, Near, link=40.0, R=0.4):
        E, EF, FE = info; n = fnorm(V, F); self.V, self.F, self.near = V, F, near
        ok = (n[EF[:, 0]]*n[EF[:, 1]]).sum(1) > np.cos(np.radians(link)); ok &= free[EF].all(1) & (lab[EF[:, 0]] == lab[EF[:, 1]])
        self.ff = np.where(free)[0]; self.cn = corner_normals(V, F, E, EF, ok)[self.ff]; self.nf = Near(V, F[self.ff])
        c = E[lab[EF[:, 0]] != lab[EF[:, 1]]]; self.cv = np.unique(c); self.lines(c); self.samples(lab, R)
    def samples(self, lab, R):
        """points spread over the faces away from the sharp lines, one tree that keeps the areas apart"""
        V, F, ff = self.V, self.F, self.ff; P = V[F[ff]]; ar = np.linalg.norm(np.cross(P[:, 1]-P[:, 0], P[:, 2]-P[:, 0]), axis=1)/2; mx = np.sqrt(((P-np.roll(P, 1, 1))**2).sum(2).max(1))
        k = np.clip(np.ceil(mx/(0.5*R)), 1, 12).astype(int); X, Y, A, L = [], [], [], []
        for n in np.unique(k):
            g = np.where(k == n)[0]; W = [((i+1/3)/n, (j+1/3)/n) for i in range(n) for j in range(n-i)]+[((i+2/3)/n, (j+2/3)/n) for i in range(n-1) for j in range(n-1-i)]
            for u, w in W:
                b = np.array([1-u-w, u, w]); X.append((P[g]*b[None, :, None]).sum(1)); Y.append(unit((self.cn[g]*b[None, :, None]).sum(1))); A.append(ar[g]/len(W)); L.append(lab[ff[g]])
        self.sx, self.sn, self.sa, sl = np.concatenate(X), np.concatenate(Y), np.concatenate(A), np.concatenate(L); self.R = R
        self.st = cKDTree(np.column_stack([self.sx, sl*1000.0]))
    def local(self, X, lab, k=64):
        """normal and height (along it) of the smooth surface of area lab at X"""
        R = self.R; d, i = self.st.query(np.column_stack([X, lab*1000.0]), k=k); ok = d[:, 0] < 4*R
        r = np.maximum(d[:, :1]*1.5, R); w = self.sa[i]*np.clip(1-(d/r)**2, 0, 1)**2; n = self.sn[i]; p = self.sx[i]
        ok &= w.sum(1) > 0; w0 = w*np.exp(-((d-d[:, :1])/(0.35*R))**2); m = unit((n*w0[:, :, None]).sum(1))
        for _ in range(2): w1 = w*((n*m[:, None]).sum(2) > 0.4); m = unit((n*w1[:, :, None]).sum(1))
        h = ((p-X[:, None])*(n+m[:, None])).sum(2)/2; return m, (h*w1).sum(1)/(w1.sum(1)+1e-300), ok & (w1.sum(1) > 0)
    def lines(self, c, w=0.35):
        """tangent and turn of the sharp lines at their points, over a window of w mm to each side"""
        V = self.V; nb = {}
        for a, b in c.tolist(): nb.setdefault(a, []).append(b); nb.setdefault(b, []).append(a)
        self.nb = nb; T = {}
        for v, L in nb.items():
            if len(L) != 2: T[v] = None; continue
            D = []
            for x in L:
                p, q, l = v, x, np.linalg.norm(V[x]-V[v]); D0 = None
                while True:
                    M = nb[q]
                    if l >= w or len(M) != 2: break
                    r = M[0] if M[1] == p else M[1]
                    if r == v: break
                    l += np.linalg.norm(V[r]-V[q]); p, q = q, r
                D.append(V[q]-V[v])
            T[v] = D
        self.ct = {}
        for v, D in T.items():
            if D is None: continue
            l0, l1 = (np.linalg.norm(x) for x in D)
            if l0 < 1e-9 or l1 < 1e-9: continue
            t = -D[0]/l0**2+D[1]/l1**2; m = np.linalg.norm(t)
            if m < 1e-12: continue
            tu = np.degrees(np.arccos(np.clip(-(D[0]@D[1])/l0/l1, -1, 1))); self.ct[v] = (t/m, tu)
        self.cvl = np.array(sorted(nb), int); self.tree = cKDTree(V[self.cvl])
    def online(self, X):
        """nearest place on the sharp lines and the line vertex next to it"""
        d, I = self.tree.query(X, k=3); Y = np.empty_like(X); J = np.empty(len(X), int); V = self.V
        for m in range(len(X)):
            best = 1e300
            for i in I[m]:
                v = self.cvl[i]
                for w in self.nb[v]:
                    e = V[w]-V[v]; t = min(max(((X[m]-V[v])@e)/(e@e+1e-300), 0.0), 1.0); y = V[v]+t*e; q = ((X[m]-y)**2).sum()
                    if q < best: best = q; Y[m] = y; J[m] = v if t < 0.5 else w
        return Y, J
    def point(self, X, XN=None, cosmin=-2.0): return self.near(X, XN, cosmin)
    def normal(self, X, XN, cosmin=0.3):
        c, d, t = self.nf(X, XN, cosmin); tt = np.maximum(t, 0); P = self.V[self.F[self.ff[tt]]]
        w = bary(c, P[:, 0], P[:, 1], P[:, 2]); n = unit((self.cn[tt]*w[:, :, None]).sum(1)); return np.where((t >= 0)[:, None], n, XN), t >= 0, np.where((t >= 0)[:, None], c, X)

def svof(F, sec, ns):
    sv = np.zeros(ns, int); sv[sec.ravel()] = F.ravel(); return sv

def cone(F, fn, sec, Sn, lim):
    """sector normals that stay within lim degrees of the triangles round the vertex (as far as possible)"""
    cl = np.cos(np.radians(lim)); ns = len(Sn); Sn = Sn.copy(); s = sec.ravel(); f = np.repeat(np.arange(len(F)), 3); c = (Sn[s]*fn[f]).sum(1); lo = np.full(ns, 2.0); np.minimum.at(lo, s, c); bad = lo < cl; n0 = bad.sum()
    k = bad[s]; s, f = s[k], f[k]; M = np.zeros((ns, 3)); np.add.at(M, s, fn[f]); M = unit(M)
    for it in range(60):                                        # middle of the smallest cone
        c = (M[s]*fn[f]).sum(1); lo = np.full(ns, 2.0); np.minimum.at(lo, s, c); w = c <= lo[s]+1e-9; st = np.zeros((ns, 3)); np.add.at(st, s[w], fn[f[w]]); M = unit(M+unit(st)*0.5/(it+1.5))
    best = np.full(ns, 2.0); np.minimum.at(best, s, (M[s]*fn[f]).sum(1)); b = np.where(bad)[0]
    for t in np.linspace(0.1, 1, 10):                           # as little away from the wanted normal as needed
        q = unit(Sn[b]*(1-t)+M[b]*t); T = Sn.copy(); T[b] = q; lo = np.full(ns, 2.0); np.minimum.at(lo, s, (T[s]*fn[f]).sum(1)); g = b[(lo[b] >= np.minimum(cl, best[b]-1e-6))]; Sn[g] = T[g]; b = np.setdiff1d(b, g)
    Sn[b] = M[b]; return Sn, n0, int((best[bad] < 0.05).sum())

def shape(V, F):
    """1 = equal sides, 0 = needle; and the normal"""
    P = V[F]; n = np.cross(P[:, 1]-P[:, 0], P[:, 2]-P[:, 0]); l = np.linalg.norm(n, axis=1); return 2*3**.5*l/(((P-np.roll(P, 1, 1))**2).sum((1, 2))+1e-300), n/(l[:, None]+1e-300)

def undo(V, V0, F, q0, n0):
    """vertices whose move squashed or turned a triangle go back to V0"""
    back = np.zeros(len(V), bool)
    for _ in range(12):
        q, n = shape(V, F); bad = ((q < 0.1) & (q < 0.4*q0)) | (((n*n0).sum(1) < 0.1) & (q0 > 0.05)); w = np.zeros(len(V), bool); w[F[bad]] = True; w &= ~back
        if not w.any(): break
        V[w] = V0[w]; back |= w
    return V

def prep(V, F, lab, orig, size, lim=65.0):
    """vertices on the original, sharp-line tangents, sectors and their normals (from the place and the area only)"""
    nf = len(F); E, EF, FE = edges(F); nv = len(V); isc = lab[EF[:, 0]] != lab[EF[:, 1]]
    fn = fnorm(V, F); sec = sectors(F, E, EF, ~isc); ns = sec.max()+1; P = V[F]
    cd = np.bincount(E[isc].ravel(), minlength=nv); sv = svof(F, sec, ns); sl = np.zeros(ns, int); sl[sec.ravel()] = np.repeat(lab, 3)
    V0 = V; q0, n0 = shape(V, F); c, d, t = orig.point(V); V = np.where((cd == 0)[:, None], c, V); vt = np.zeros((nv, 3)); kind = np.zeros(nv, int)           # 1 = runs through, 2 = corner
    on = np.where(cd > 0)[0]; kind[cd > 0] = 2; X, j = orig.online(V[on])
    for v, x, j in zip(on, X, j):
        V[v] = x
        if cd[v] == 2 and j in orig.ct and orig.ct[j][1] < 75: vt[v] = orig.ct[j][0]; kind[v] = 1
    V = undo(V, V0, F, q0, n0); Ss = np.zeros((ns, 3)); P = V[F]; fn = fnorm(V, F)
    for k in range(3):
        u, w = P[:, (k+1) % 3]-P[:, k], P[:, (k+2) % 3]-P[:, k]; ang = np.arctan2(np.linalg.norm(np.cross(u, w), axis=1), (u*w).sum(1)); np.add.at(Ss, sec[:, k], fn*ang[:, None])
    Ss = unit(Ss); Sn, Sd, ok = orig.local(V[sv], sl); Sn[~ok] = Ss[~ok]
    # sharp-line vertices: where the two sides would meet without the rounding
    ns_ = np.bincount(sv, minlength=nv); o = np.argsort(sv, kind='stable'); first = np.searchsorted(sv[o], np.arange(nv)); v = np.where((cd == 2) & (ns_ == 2))[0]; a, b = o[first[v]], o[first[v]+1]
    c = (Sn[a]*Sn[b]).sum(1); g = (c > -0.6) & (c < 0.9) & ok[a] & ok[b]; v, a, b, c = v[g], a[g], b[g], c[g]
    x = (Sd[a]-c*Sd[b])/(1-c*c); y = (Sd[b]-c*Sd[a])/(1-c*c); d = x[:, None]*Sn[a]+y[:, None]*Sn[b]; m = np.linalg.norm(d, axis=1); V1 = V.copy(); q1, n1 = shape(V, F); V[v] += d*np.minimum(1, size/(m+1e-300))[:, None]; V = undo(V, V1, F, q1, n1)
    Sn, k0, k1 = cone(F, fnorm(V, F), sec, Sn, lim)
    c = (Sn[a]*Sn[b]).sum(1); t = np.cross(Sn[a], Sn[b]); m = np.linalg.norm(t, axis=1); t = unit(t); t *= np.sign((t*vt[v]).sum(1)+1e-300)[:, None]; g = (kind[v] == 1) & ((t*vt[v]).sum(1) > 0.7) & (m > 0.3); vt[v[g]] = t[g]
    thr = kind[sv] == 1; q = Sn-(Sn*vt[sv]).sum(1, keepdims=True)*vt[sv]; q = unit(q); g = thr & ((q*Sn).sum(1) > 0.5); Sn[g] = q[g]
    return V, sec, Sn, vt, kind, isc[FE].ravel(), cd, (k0, k1)

def curves(V, F, lab, sec, Sn, vt, kind):
    """one cubic curve per edge"""
    E, EF, FE = edges(F); isc = lab[EF[:, 0]] != lab[EF[:, 1]]
    ch = V[E[:, 1]]-V[E[:, 0]]; L = np.linalg.norm(ch, axis=1); T = np.zeros((len(E), 2, 3))
    def secof(e, s):
        """sector numbers on both sides of edge e at end s"""
        return [sec[f, np.argmax(F[f] == E[e, s][:, None], 1)] for f in (EF[e, 0], EF[e, 1])]
    cu = ch/(L[:, None]+1e-300)
    for s in (0, 1):
        sg = 1.0 if s == 0 else -1.0; a, b = secof(np.arange(len(E)), np.full(len(E), s)); n = Sn[a]
        t = cu-(cu*n).sum(1, keepdims=True)*n; t = unit(t)
        tv = vt[E[:, s]]; tv = tv*np.sign((tv*cu).sum(1, keepdims=True)+1e-300)
        m = isc & (kind[E[:, s]] == 1); t[m] = tv[m]
        m = isc & (kind[E[:, s]] == 2); x = np.cross(Sn[a], Sn[b]); lx = np.linalg.norm(x, axis=1); x = unit(x); x *= np.sign((x*cu).sum(1, keepdims=True)+1e-300)
        g = m & (lx > 0.35) & ((x*cu).sum(1) > 0.8); t[m] = cu[m]; t[g] = x[g]
        cos = np.clip((t*cu).sum(1), 0.3, 1); h = L*(2/3)/(1+cos); T[:, s] = sg*t*h[:, None]
    Q = np.stack([V[E[:, 0]], V[E[:, 0]]+T[:, 0], V[E[:, 1]]+T[:, 1], V[E[:, 1]]], 1)      # edge curves
    return E, EF, FE, isc, Q

def centre(V, F, E, FE, Q):
    """b111 per triangle"""
    k = np.arange(3)
    fw = E[FE, 0] == F                                          # edge k runs from corner k
    A = np.where(fw[:, :, None], Q[FE, 1], Q[FE, 2]); B = np.where(fw[:, :, None], Q[FE, 2], Q[FE, 1])     # A near corner k, B near corner k+1
    EE = (A+B).sum(1)/6; VV = V[F].mean(1); mid = EE+(EE-VV)/2
    return A, B, mid

def tensor(V, F, A, B, mid):
    """b[f][row][col] 4x4 bicubic, row 0 collapsed in corner 0. A[f,k] near corner k on edge k (k->k+1), B near corner k+1"""
    P = np.zeros((len(F), 4, 4, 3)); P[:, 0] = V[F[:, 0]][:, None]
    a, c = A[:, 0], B[:, 2]; P[:, 1] = np.stack([a, (2*a+c)/3, (a+2*c)/3, c], 1)
    a, c = B[:, 0], A[:, 2]; P[:, 2] = np.stack([a, (a+2*mid)/3, (2*mid+c)/3, c], 1)
    P[:, 3] = np.stack([V[F[:, 1]], A[:, 1], B[:, 1], V[F[:, 2]]], 1)
    return P

def ev(V, F, A, B, mid, n=6):
    """points and normals on a barycentric grid; also the grid triangles"""
    I = [(i, j) for i in range(n+1) for j in range(n+1-i)]; W = np.array([((n-i-j)/n, i/n, j/n) for i, j in I]); u, v, w = W.T
    b = {(3, 0, 0): V[F[:, 0]], (0, 3, 0): V[F[:, 1]], (0, 0, 3): V[F[:, 2]], (2, 1, 0): A[:, 0], (1, 2, 0): B[:, 0], (0, 2, 1): A[:, 1], (0, 1, 2): B[:, 1], (1, 0, 2): A[:, 2], (2, 0, 1): B[:, 2], (1, 1, 1): mid}
    X = np.zeros((len(F), len(W), 3)); Du = np.zeros_like(X); Dv = np.zeros_like(X)
    for (i, j, k), p in b.items():
        X += (6/f_(i)/f_(j)/f_(k)*u**i*v**j*w**k)[None, :, None]*p[:, None]
    def dp(a, b_):                                              # derivative in direction (corner b - corner a)
        D = np.zeros_like(X)
        for i in range(3):
            for j in range(3-i):
                k = 2-i-j; c = 2/f_(i)/f_(j)/f_(k)*u**i*v**j*w**k; x = [i, j, k]; y = [i, j, k]; x[b_] += 1; y[a] += 1
                D += 3*c[None, :, None]*(b[tuple(x)]-b[tuple(y)])[:, None]
        return D
    Nn = np.cross(dp(0, 1), dp(0, 2))
    ix = {p: m for m, p in enumerate(I)}; tri = []
    for i in range(n):
        for j in range(n-i):
            tri.append((ix[i, j], ix[i+1, j], ix[i, j+1]))
            if i+j < n-1: tri.append((ix[i+1, j], ix[i+1, j+1], ix[i, j+1]))
    return X, Nn, np.array(tri)

def report(V, F, E, EF, FE, A, B, mid, orig, isc, n=5):
    """distance to the original (mean, 90 / 99 / 100 %), volume, folded patches, kinks over the smooth edges"""
    X, Nn, tri = ev(V, F, A, B, mid, n); d = orig.point(X.reshape(-1, 3))[1]; T = X[:, tri].reshape(-1, 3, 3)
    fold = int(((unit(Nn)*fnorm(V, F)[:, None]).sum(2).min(1) < 0.05).sum()); km = np.zeros((len(F), 3, 3))
    for k in range(3):                                          # tangent along the edge and across it, at the middle of edge k (corners p -> q, o opposite)
        p, q, o = k, (k+1) % 3, (k+2) % 3; vp, vq, a, b = V[F[:, p]], V[F[:, q]], A[:, k], B[:, k]
        du = vq+b-a-vp; m1 = (B[:, o]+2*mid+A[:, q])/4; km[:, k] = unit(np.cross(du, m1-(vp+3*a+3*b+vq)/8))
    i = np.arange(len(E))[:, None]; kf, kg = np.argmax(FE[EF[:, 0]] == i, 1), np.argmax(FE[EF[:, 1]] == i, 1)
    kink = np.degrees(np.arccos(np.clip((km[EF[:, 0], kf]*km[EF[:, 1], kg]).sum(1), -1, 1)))[~isc]
    return {'vol': float(np.einsum('ij,ij->i', T[:, 0], np.cross(T[:, 1], T[:, 2])).sum()/6), 'dev': [float(d.mean())]+np.percentile(d, [90, 99, 100]).tolist(), 'fold': fold, 'kink': np.percentile(kink, [50, 90, 99, 100]).round(2).tolist() if len(kink) else [0.0]*4}

# -------------------- fans

@njit(cache=True)
def _wrap(x):
    while x <= -np.pi: x += 2*np.pi
    while x > np.pi: x -= 2*np.pi
    return x

@njit(cache=True)
def spread(V, F, sec, FE, E, isc, Sn, Q, lo_deg, hi_deg):
    Q = Q.copy(); opp, bad = opposite(F); ns = 0
    for f in range(len(F)):
        for k in range(3): ns = max(ns, sec[f, k]+1)
    start = -np.ones(ns, np.int64); done = 0; stuck = 0
    for f in range(len(F)):
        for k in range(3):
            s = sec[f, k]
            if isc[FE[f, k]] or start[s] < 0: start[s] = 3*f+k
    lo0, hi0 = np.radians(lo_deg), np.radians(hi_deg)
    H = np.empty(256, np.int64); th = np.empty(257); g = np.empty(256); n0 = np.empty(3); a = np.empty(3); b = np.empty(3)
    for s in range(ns):
        h = start[s]
        if h < 0: continue
        m = 0; S3 = 0.0; v = F[h//3, h % 3]; closed = False
        while m < 255:
            H[m] = h; m += 1; f, k = h//3, h % 3; p, q = F[f, (k+1) % 3], F[f, (k+2) % 3]
            ux, uy, uz = V[p, 0]-V[v, 0], V[p, 1]-V[v, 1], V[p, 2]-V[v, 2]; wx, wy, wz = V[q, 0]-V[v, 0], V[q, 1]-V[v, 1], V[q, 2]-V[v, 2]
            cx, cy, cz = uy*wz-uz*wy, uz*wx-ux*wz, ux*wy-uy*wx; S3 += np.arctan2((cx*cx+cy*cy+cz*cz)**0.5, ux*wx+uy*wy+uz*wz)
            if isc[FE[f, (k+2) % 3]]: break
            h = opp[_prev(h)]
            if h == start[s]: closed = True; break
        for j in range(3): n0[j] = Sn[s, j]
        if abs(n0[2]) < 0.8: a[0], a[1], a[2] = -n0[1], n0[0], 0.0
        else: a[0], a[1], a[2] = 0.0, -n0[2], n0[1]
        l = (a[0]**2+a[1]**2+a[2]**2)**0.5; a /= l
        b[0] = n0[1]*a[2]-n0[2]*a[1]; b[1] = n0[2]*a[0]-n0[0]*a[2]; b[2] = n0[0]*a[1]-n0[1]*a[0]
        ne = m if closed else m+1
        for i in range(ne):
            if i < m: f, k = H[i]//3, H[i] % 3; e = FE[f, k]
            else: f, k = H[m-1]//3, H[m-1] % 3; e = FE[f, (k+2) % 3]
            j = 1 if E[e, 0] == v else 2; dx, dy, dz = Q[e, j, 0]-V[v, 0], Q[e, j, 1]-V[v, 1], Q[e, j, 2]-V[v, 2]
            th[i] = np.arctan2(dx*b[0]+dy*b[1]+dz*b[2], dx*a[0]+dy*a[1]+dz*a[2])
        if closed: th[m] = th[0]; total = 2*np.pi
        else:
            x = th[m]-th[0]; total = x+2*np.pi*np.round((S3-x)/(2*np.pi))
            if total <= 0: total += 2*np.pi
        sm = 0.0; mi = 0
        for i in range(m):
            g[i] = _wrap(th[i+1]-th[i]); sm += g[i]
            if g[i] < g[mi]: mi = i
        while sm < total-np.pi:
            g[mi] += 2*np.pi; sm += 2*np.pi; mi = 0
            for i in range(m):
                if g[i] < g[mi]: mi = i
        lo = min(lo0, 0.6*total/m); hi = max(hi0, 1.2*total/m); need = False
        for i in range(m):
            if g[i] < lo-1e-9 or g[i] > hi+1e-9: need = True
        if not need: continue
        if m == 1 and not closed: stuck += 1; continue
        sm = 0.0; up = 0.0; dn = 0.0
        for i in range(m):
            g[i] = min(max(g[i], lo), hi); sm += g[i]; up += hi-g[i]; dn += g[i]-lo
        ex = total-sm
        for i in range(m):
            if ex > 0: g[i] += ex*(hi-g[i])/(up+1e-300)
            else: g[i] += ex*(g[i]-lo)/(dn+1e-300)
        x = th[0]; off = 0.0
        if closed:
            sn_ = 0.0; cs_ = 0.0; y = x
            for i in range(m):
                sn_ += np.sin(th[i]-y); cs_ += np.cos(th[i]-y); y += g[i]
            off = np.arctan2(sn_, cs_)
        y = x+off; done += 1
        for i in range(ne):
            if closed or (i > 0 and i < m):
                f, k = H[i]//3, H[i] % 3; e = FE[f, k]; j = 1 if E[e, 0] == v else 2; w = E[e, 1] if j == 1 else E[e, 0]
                if abs(_wrap(y-th[i])) > 1e-6:
                    c, d = np.cos(y), np.sin(y); tx, ty, tz = c*a[0]+d*b[0], c*a[1]+d*b[1], c*a[2]+d*b[2]
                    ex_, ey, ez = V[w, 0]-V[v, 0], V[w, 1]-V[v, 1], V[w, 2]-V[v, 2]; L = (ex_*ex_+ey*ey+ez*ez)**0.5
                    co = (tx*ex_+ty*ey+tz*ez)/(L+1e-300); hl = L*(2.0/3.0)/(1+max(co, 0.3))
                    if co < 0.3: hl *= max(0.3, 0.6+co)
                    Q[e, j, 0] = V[v, 0]+tx*hl; Q[e, j, 1] = V[v, 1]+ty*hl; Q[e, j, 2] = V[v, 2]+tz*hl
            y += g[i] if i < m else 0.0
    return Q, done, stuck

# -------------------- no folds

def corners(V, F, A, B, fn):
    """sine of the angle between the two edge curves at each corner, and between the straight edges"""
    k = np.arange(3); p = k-1; P = V[F]
    def sine(a, b): return (np.cross(a, b)*fn[:, None]).sum(2)/(np.linalg.norm(a, axis=2)*np.linalg.norm(b, axis=2)+1e-300)
    return sine(A-P, B[:, p]-P), sine(P[:, (k+1) % 3]-P, P[:, p]-P)

def folds(V, F, fn, E, FE, Q, f, lim=0.05, n=5):
    """triangles that fold, and the corners where the edge curves run straight on"""
    A, B, mid = centre(V, F[f], E, FE[f], Q); s, s0 = corners(V, F[f], A, B, fn[f])
    X, Nn, tri = ev(V, F[f], A, B, mid, n); return (unit(Nn)*fn[f][:, None]).sum(2).min(1) < lim, s < np.minimum(0.06, 0.5*s0)

def safe(V, F, E, EF, FE, isc, Q, lim=0.05, steps=(1.0, .75, .5, .25, 0.0), rounds=60):
    """where a patch folds its edges get straighter step by step, the smooth ones first"""
    fn = fnorm(V, F); ch = V[E[:, 1]]-V[E[:, 0]]; S = np.stack([V[E[:, 0]], V[E[:, 0]]+ch/3, V[E[:, 1]]-ch/3, V[E[:, 1]]], 1)
    lv = np.zeros(len(E), int); Q0, Q = Q, Q.copy(); top = len(steps)-1; st = np.array(steps); f = np.arange(len(F)); bad = np.zeros(len(F), bool); cb = np.zeros((len(F), 3), bool); hist = []; n = 5
    for it in range(rounds):
        bad[f], cb[f] = folds(V, F, fn, E, FE, Q, f, lim, n); b = np.where(bad | cb.any(1))[0]; hist.append(len(b))
        if not len(b) and n == 5: n = 10; f = np.arange(len(F)); continue                          # once more, closer
        if not len(b): break
        e = FE[b]; at = cb[b] | np.roll(cb[b], -1, 1) | bad[b][:, None]; on = at & (lv[e] < top); inn = on & ~isc[e]; use = inn.any(1); pick = np.where(use[:, None], inn, on)
        if not pick.any():
            if n == 5: n = 10; f = np.arange(len(F)); continue
            break
        x = np.unique(e[pick]); lv[x] += 1; w = st[lv[x]][:, None, None]; Q[x] = Q0[x]*w+S[x]*(1-w); f = np.unique(EF[x].ravel())
    return Q, hist, lv

# -------------------- all together

def weld(V, F):
    """shared corners; None when an edge does not have exactly two triangles"""
    V, inv = np.unique(np.asarray(V, float), axis=0, return_inverse=True); F = inv.ravel()[np.asarray(F, np.int64)]
    F = F[(F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 2] != F[:, 0])]
    h = np.stack([F, np.roll(F, -1, 1)], 2).reshape(-1, 2); n = len(V); a = np.sort(h[:, 0]*n+h[:, 1]); b = np.sort(h[:, 1]*n+h[:, 0])
    return (V, F) if len(F) and (np.diff(a) > 0).all() and (a == b).all() else None

def plain(g):
    """(V, F) of a manifold3d mesh: as it is, or welded; None when an edge does not have two triangles"""
    V, F = g.vert_properties[:, :3].astype(float), g.tri_verts.astype(np.int64)
    u, F2 = np.unique(F, return_inverse=True); h = np.stack([F2.reshape(F.shape), np.roll(F2.reshape(F.shape), -1, 1)], 2).reshape(-1, 2); n = len(u); a = np.sort(h[:, 0]*n+h[:, 1]); b = np.sort(h[:, 1]*n+h[:, 0])
    return (V[u], F2.reshape(F.shape)) if len(F) and (np.diff(a) > 0).all() and (a == b).all() else weld(V, F)

def volume(V, F):
    P = V[F]; return float(np.einsum('ij,ij->i', P[:, 0], np.cross(P[:, 1], P[:, 2])).sum())/6

def shells(F):
    """shell number per triangle"""
    n = F.max()+1; return connected_components(coo_matrix((np.ones(2*len(F)), (F[:, :2].T.ravel(), F[:, 1:].T.ravel())), shape=(n, n)), directed=False)[1][F[:, 0]]

def inside(X, V, F):
    """is point X inside the closed shell?"""
    P = V[F]-X; l = np.linalg.norm(P, axis=2); a, b, c = P[:, 0], P[:, 1], P[:, 2]
    w = 2*np.arctan2(np.einsum('ij,ij->i', a, np.cross(b, c)), l.prod(1)+(a*b).sum(1)*l[:, 2]+(b*c).sum(1)*l[:, 0]+(c*a).sum(1)*l[:, 1])
    return abs(w.sum()) > 2*np.pi

def closed(m):
    """(V, F, how) of a closed mesh without overlapping shells: the mesh itself, the union of its shells, or a new skin round it"""
    w = weld(m.vertices, m.faces); how = 'mesh'
    if w is not None:
        V, F = w; sh = np.unique(shells(F), return_inverse=True)[1].ravel(); k = sh.max()+1
        lo, hi = (np.array([f(V[np.unique(F[sh == i])], 0) for i in range(k)]) for f in (np.min, np.max))
        if k > 1 and any(((lo[i] < hi[i+1:]) & (lo[i+1:] < hi[i])).all(1).any() for i in range(k-1)):
            how = 'union of %d shells' % k
            try:
                import manifold3d as M3
                x = [M3.Manifold(M3.Mesh64(V, F[sh == i].astype(np.uint64))) for i in range(k)]
                pos = [q for q in x if q.volume() > 0]; neg = [q for i, q in enumerate(x) if q.volume() <= 0 and q.num_tri()]
                w = None
                if len(pos)+len(neg) == k and all(q.status() == M3.Error.NoError for q in x) and not neg:
                    q = M3.Manifold.batch_boolean(pos, M3.OpType.Add).to_mesh64(); w = plain(q)
            except Exception as ex:
                print('union failed: %s' % ex); w = None
    if w is None:
        import mts_smooth
        g = mts_smooth.rebuild(m, max(np.linalg.norm(m.extents)/350, 0.05)); w = weld(g.vertices, g.faces); how = 'new skin'
    return w[0], w[1], how

def clean(V, F, tol):
    """without needles and tiny edges (nothing moves more than tol)"""
    import manifold3d as M3
    q = M3.Manifold(M3.Mesh64(V, F.astype(np.uint64)))
    if q.status() != M3.Error.NoError: return V, F
    w = plain(q.simplify(tol).to_mesh64()); return w if w is not None else (V, F)

def even(V, F, length, most):
    """long edges split"""
    import manifold3d as M3
    q = M3.Manifold(M3.Mesh64(V, F.astype(np.uint64)))
    if q.status() != M3.Error.NoError: return V, F
    g = q.refine_to_length(length)
    if g.num_tri() > most: return V, F
    w = plain(g.to_mesh64()); return w if w is not None else (V, F)

def crisp(V, F, tol):
    """areas of a mesh with exact sharp edges (nearly nothing between soft and sharp); None for other meshes"""
    info = E, EF, FE = edges(F); n = fnorm(V, F); J = np.degrees(np.arccos(np.clip((n[EF[:, 0]]*n[EF[:, 1]]).sum(1), -1, 1))); L = np.linalg.norm(V[E[:, 0]]-V[E[:, 1]], axis=1)
    P = V[F]; a = np.linalg.norm(np.cross(P[:, 1]-P[:, 0], P[:, 2]-P[:, 0]), axis=1); ok = a > tol*np.linalg.norm(P-np.roll(P, 1, 1), axis=2).max(1); e = ok[EF].all(1)
    if L[e & (J >= 20) & (J < 45)].sum() > 0.25*L[e & (J >= 45)].sum(): return None
    g = EF[e & (J < 35)]; k, lab = connected_components(coo_matrix((np.ones(len(g)), (g[:, 0], g[:, 1])), shape=(len(F),)*2), directed=False)
    lab[~ok] = -1; FN = neigh(F, EF, FE); D = 1-L[FE]/(L.max()*1.01); _flood(lab, FN, D, ok); lab[lab < 0] = 0
    return lab, np.where(ok, 0.0, 90.0), info

def tiny(V, F, lab, tol, passes=20):
    """edges shorter than tol go (the net stays closed, areas stay apart)"""
    V = V.copy(); n_ = 0
    for _ in range(passes):
        E, EF, FE = edges(F); L = np.linalg.norm(V[E[:, 0]]-V[E[:, 1]], axis=1); c = np.where(L < tol)[0]
        if not len(c): break
        bo = lab[EF[:, 0]] != lab[EF[:, 1]]; cd = np.bincount(E[bo].ravel(), minlength=len(V)); cls = np.where(cd == 0, 0, np.where(cd == 2, 1, 2))
        u = np.unique(E[c]); on = np.isin(F, u).any(1); fs = {}                                    # faces round the vertices near tiny edges
        for f in np.where(on)[0]:
            for v in F[f]: fs.setdefault(int(v), []).append(int(f))
        done = set(); dead = []; to = np.arange(len(V)); q0, n0 = shape(V, F)
        for e in c[np.argsort(L[c])]:
            a, b = int(E[e, 0]), int(E[e, 1])
            if cls[a] < cls[b]: a, b = b, a                                                         # b goes to a
            if (cls[b] == 1 and not bo[e]) or (cls[b] == 2 and not bo[e]): continue
            A, B = fs[a], fs[b]; ra, rb = set(F[A].ravel().tolist()), set(F[B].ravel().tolist())
            if done & (ra | rb): continue
            if len((ra & rb)-{a, b}) != 2: continue
            x = V[a] if cls[a] > cls[b] else (V[a]+V[b])/2; ok = True
            for f, o in [(f, a) for f in A]+[(f, b) for f in B]:
                t = F[f]
                if (t == a).any() and (t == b).any(): continue
                P = V[t].copy(); P[t == o] = x; n = np.cross(P[1]-P[0], P[2]-P[0]); m = np.linalg.norm(n)
                if q0[f] > 0.02 and (n@n0[f]) < 0.2*m: ok = False; break
            if not ok: continue
            V[a] = x; to[b] = a; dead += [f for f in A if (F[f] == b).any()]; done |= ra | rb; n_ += 1
        if not dead: break
        k = np.ones(len(F), bool); k[dead] = False; F = to[F[k]]; lab = lab[k]
    u, g = np.unique(F, return_inverse=True); return V[u], g.reshape(F.shape), lab, n_

def caps(V, F, lab, lim=0.06, passes=12):
    """flat triangles (a corner on the opposite side) go by turning that side; only inside an area"""
    F = F.copy(); n_ = 0
    for _ in range(passes):
        E, EF, FE = edges(F); q, n = shape(V, F); c = np.where(q < lim)[0]; have = set((E[:, 0]*len(V)+E[:, 1]).tolist()); done = set(); k0 = n_
        for f in c[np.argsort(q[c])]:
            t = F[f]; l = np.linalg.norm(V[t]-V[np.roll(t, -1)], axis=1); k = int(np.argmax(l)); e = FE[f, k]; a, b, o = int(t[k]), int(t[(k+1) % 3]), int(t[(k+2) % 3])
            g = int(EF[e, 0] if EF[e, 0] != f else EF[e, 1])
            if lab[f] != lab[g] or f in done or g in done: continue
            p = int(F[g].sum()-a-b)
            if min(o, p)*len(V)+max(o, p) in have: continue
            T = np.array([[a, p, o], [p, b, o]]); q1, n1 = shape(V, T)
            if min(q1) < 1.5*min(q[f], q[g]) or (n1@n[g]).min() < 0.5: continue
            F[f], F[g] = T; have.add(min(o, p)*len(V)+max(o, p)); n_ += 1
            for x in (f, g): done.update([x]+[int(EF[y, 0] if EF[y, 0] != x else EF[y, 1]) for y in FE[x]])
        if n_ == k0: break
    return F, n_

def flats(V, F, info, tol, amin, deg=0.6, most=400):
    """flat places of the fine mesh: plane number per triangle (-1), planes (normal, distance)"""
    E, EF, FE = info; P = V[F]; n = fnorm(V, F); a = np.linalg.norm(np.cross(P[:, 1]-P[:, 0], P[:, 2]-P[:, 0]), axis=1)/2; id_ = np.full(len(F), -1); out = []
    j = (n[EF[:, 0]]*n[EF[:, 1]]).sum(1) > np.cos(np.radians(deg)); e = EF[j]; nf = len(F)
    k, c = connected_components(coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(nf, nf)), directed=False); ca = np.bincount(c, a, k); todo = [int(x) for x in np.argsort(-ca) if ca[x] > amin]
    ot = np.argsort(c, kind='stable'); st = np.searchsorted(c[ot], np.arange(k+1)); ce = c[e[:, 0]]; oe = np.argsort(ce, kind='stable'); se = np.searchsorted(ce[oe], np.arange(k+1)); loc = np.full(nf, -1)
    for x in todo:
        T = ot[st[x]:st[x+1]]; ee = e[oe[se[x]:se[x+1]]]
        for _ in range(20):
            if a[T].sum() < amin or len(out) >= most: break
            s = T[np.argmax(a[T])]; m = n[s]; d = m@P[s].mean(0); ok = None
            for rnd in range(3):
                w = T[(n[T]@m > np.cos(np.radians(1.5*deg))) & (np.abs(P[T]@m-d).max(1) < tol)]; loc[w] = np.arange(len(w)); e2 = loc[ee]; i = loc[s]; loc[w] = -1; e2 = e2[(e2 >= 0).all(1)]
                if i < 0: break
                _, l = connected_components(coo_matrix((np.ones(len(e2)), (e2[:, 0], e2[:, 1])), shape=(len(w), len(w))), directed=False); w = w[l == l[i]]; ok = w
                m = unit((n[w]*a[w, None]).sum(0)); d = (P[w].mean(1)@m*a[w]).sum()/a[w].sum()
            if ok is None or not len(ok): ok = np.array([s]); bad = True
            else: bad = False
            T = T[~np.isin(T, ok)]; loc[T] = 1; ee = ee[(loc[ee] == 1).all(1)]; loc[T] = -1
            if not bad and a[ok].sum() > amin and np.abs(P[ok]@m-d).max() < tol: id_[ok] = len(out); out.append((m, float(d)))
    return id_, out

def flat_net(V, F, lab, sec, Sn, vt, orig, id_, pl, tol, ban=None):
    """plane number per triangle of the net; vertices and normals there exactly on the plane"""
    if not pl: return V, Sn, vt, np.full(len(F), -1), {'N': np.zeros((0, 3)), 'D': np.zeros(0)}
    N, D = np.array([p[0] for p in pl]), np.array([p[1] for p in pl]); P = V[F]; fn = fnorm(V, F); t = orig.point(P.mean(1))[2]; g = np.where(t >= 0, id_[np.maximum(t, 0)], -1)
    q = np.where(g[:, None] >= 0, np.abs((P*N[g][:, None]).sum(2)-D[g][:, None]), 0); sh, _ = shape(V, F); g[(q.max(1) > 1.5*tol) | (((fn*N[g]).sum(1) < 0.998) & (sh > 0.05)) | ((Sn[sec]*N[g][:, None]).sum(2).min(1) < 0.98)] = -1
    E, EF, FE = edges(F); ar = np.linalg.norm(np.cross(P[:, 1]-P[:, 0], P[:, 2]-P[:, 0]), axis=1); w = np.where((g < 0) & (sh < 0.05))[0]; G = np.where(EF[FE[w], 0] == w[:, None], EF[FE[w], 1], EF[FE[w], 0])
    for _ in range(200):                                        # needles join the flat place they lie in
        done = 0
        for f, h in zip(w, G):
            if g[f] < 0:
                for x in h:
                    if g[x] >= 0 and lab[x] == lab[f] and np.abs(P[f]@N[g[x]]-D[g[x]]).max() < 1.5*tol: g[f] = g[x]; done += 1; break
        if not done: break
    if ban is not None: g[ban] = -1
    for _ in range(50):                                         # one plane per sector, one loop through a border vertex, no single triangles
        g0 = g.copy(); pa = np.bincount(g[g >= 0], ar[g >= 0], len(pl)); best = np.full(sec.max()+1, -1)
        for f in np.where(g >= 0)[0][np.argsort(pa[g[g >= 0]])]: best[sec[f]] = g[f]
        g[(g >= 0) & (best[sec] != g[:, None]).any(1)] = -1
        in_ = (g[EF[:, 0]] == g[EF[:, 1]]) & (g[EF[:, 0]] >= 0) & (lab[EF[:, 0]] == lab[EF[:, 1]]); e = EF[in_]; k, c = connected_components(coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(len(F),)*2), directed=False)
        b = np.where(~in_)[0]; H = np.concatenate([np.stack([c[EF[b, s]], E[b, z]], 1) for s in (0, 1) for z in (0, 1)]); H = H[np.concatenate([g[EF[b, s]] >= 0 for s in (0, 1) for z in (0, 1)])]
        u, cnt = np.unique(H, axis=0, return_counts=True); bad = u[cnt > 2]; key = set(map(tuple, bad.tolist())) if len(bad) else set()
        if key:
            for f in np.where(g >= 0)[0]:
                if any((c[f], v) in key for v in F[f]): g[f] = -1
        one = np.bincount(c, minlength=k)[c] < 2; g[one] = -1
        if (g == g0).all(): break
    on = {}
    for f in np.where(g >= 0)[0]:
        for v in F[f]: on.setdefault(int(v), set()).add(int(g[f]))
    V, Sn, vt = V.copy(), Sn.copy(), vt.copy()
    for v, L in on.items():
        L = list(L); A = N[L]; V[v] += np.linalg.lstsq(A, D[L]-A@V[v], rcond=0.05)[0]
        if len(L) == 1: x = vt[v]-(vt[v]@A[0])*A[0]
        else: x = np.cross(A[0], A[1]); x = x*np.sign(x@vt[v]+1e-300) if np.linalg.norm(x) > 0.1 else vt[v]
        if np.linalg.norm(vt[v]) > 0.5 and np.linalg.norm(x) > 0.1: vt[v] = x/np.linalg.norm(x)
    for f in np.where(g >= 0)[0]: Sn[sec[f]] = N[g[f]]
    return V, Sn, vt, g, {'N': N, 'D': D}

def absorb(V, F, lab, g, pl, tol, lim=0.05):
    """needles of another area lying in a flat place: they join its area"""
    if not pl: return lab, 0
    E, EF, FE = edges(F); sh, _ = shape(V, F); P = V[F]; lab = lab.copy(); g = g.copy(); n = 0; w = np.where((g < 0) & (sh < lim))[0]; G = np.where(EF[FE[w], 0] == w[:, None], EF[FE[w], 1], EF[FE[w], 0])
    while True:
        done = 0
        for f, q in zip(w, G):
            if g[f] >= 0: continue
            for h in q:
                if g[h] >= 0 and np.abs(P[f]@pl[g[h]][0]-pl[g[h]][1]).max() < 1.5*tol: done += lab[f] != lab[h]; g[f] = g[h]; lab[f] = lab[h]; break
        n += done
        if not done: return lab, n

def flat_curves(Q, E, EF, g, pl):
    """edge curves of flat faces exactly in the plane"""
    if not len(pl['D']): return Q
    Q = Q.copy()
    for e in np.where((g[EF] >= 0).any(1))[0]:
        L = list({int(x) for x in g[EF[e]] if x >= 0}); A = pl['N'][L]
        for i in (1, 2): Q[e, i] += np.linalg.lstsq(A, pl['D'][L]-A@Q[e, i], rcond=0.05)[0]
    return Q

def flat_faces(F, lab, E, EF, FE, g):
    """per flat face: plane number, triangle, loops of (edge, reversed)"""
    in_ = (g[EF[:, 0]] == g[EF[:, 1]]) & (g[EF[:, 0]] >= 0) & (lab[EF[:, 0]] == lab[EF[:, 1]]); e = EF[in_]; k, c = connected_components(coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(len(F),)*2), directed=False)
    nx = {}
    for f in np.where(g >= 0)[0]:
        for j in range(3):
            x = int(FE[f, j])
            if not in_[x]: a, b = int(F[f, j]), int(F[f, (j+1) % 3]); nx[(int(c[f]), a)] = (b, x, int(E[x, 0] != a))
    out = {}
    while nx:
        (k0, a0) = next(iter(nx)); a = a0; L = []
        while (k0, a) in nx: b, x, r = nx.pop((k0, a)); L.append((x, r)); a = b
        out.setdefault(k0, []).append(L)
    return [(int(g[f]), np.where(c == c[f])[0], out[int(c[f])]) for f in {int(c[f]): f for f in np.where(g >= 0)[0]}.values()]

def crossings(A, B):
    """pairs of 2D pieces that cross"""
    h = np.linalg.norm(B-A, axis=1).max(); p = cKDTree((A+B)/2).query_pairs(h*1.001, output_type='ndarray'); i, j = p[:, 0], p[:, 1]
    def o(a, b, c): return (b[:, 0]-a[:, 0])*(c[:, 1]-a[:, 1])-(b[:, 1]-a[:, 1])*(c[:, 0]-a[:, 0])
    x = (o(A[i], B[i], A[j])*o(A[i], B[i], B[j]) < 0) & (o(A[j], B[j], A[i])*o(A[j], B[j], B[i]) < 0); return np.unique(p[x])

def outlines(fl, V, F, E, Q, pl, off, whole=False):
    """flat triangles that may not be merged: at crossing outlines or edges more than off from the plane, or a whole face whose outline is wrong"""
    ban = []
    for i, tr, loops in fl:
        n = pl['N'][i]; a = unit(np.cross(n, np.eye(3)[np.argmin(np.abs(n))])); b = np.cross(n, a); e = np.array([x for L in loops for x in L]); q = Q[e[:, 0]]; d = np.abs(q@n-pl['D'][i]).max(1); q = np.where(e[:, 1, None, None] == 1, q[:, ::-1], q)@np.stack([a, b], 1)
        l = np.linalg.norm(np.diff(q, axis=1), axis=2).sum(1); m = np.maximum(4, np.ceil(l/(l.sum()/1500))).astype(int); ed = np.repeat(np.arange(len(e)), m); t0 = (np.arange(len(ed))-np.repeat(np.cumsum(m)-m, m)); M = m[ed]
        def at(t): return ((1-t)**3)[:, None]*q[ed, 0]+(3*t*(1-t)**2)[:, None]*q[ed, 1]+(3*t*t*(1-t))[:, None]*q[ed, 2]+(t**3)[:, None]*q[ed, 3]
        A, B = at(t0/M), at((t0+1)/M); x = np.union1d(ed[crossings(A, B)], np.where(d > off)[0]).astype(int); k = np.repeat(np.arange(len(loops)), [len(L) for L in loops])[ed]; ar = np.bincount(k, (A[:, 0]*B[:, 1]-A[:, 1]*B[:, 0])/2)
        if (len(x) and whole) or (not len(x) and (ar > 0).sum() != 1): ban.append(tr)
        elif len(x): ban.append(tr[np.isin(F[tr], E[e[x, 0]]).any(1)])
    return np.concatenate(ban) if ban else np.zeros(0, int)

def vertex_normals(F):
    def f(V):
        n = np.zeros_like(V); c = np.cross(V[F[:, 1]]-V[F[:, 0]], V[F[:, 2]]-V[F[:, 0]])
        for i in range(3): np.add.at(n, F[:, i], c)
        return unit(n)
    return f

def run(m, tris=0, cap=50000, say=lambda *a: None, deg=45.0, lim=60.0, lo=20.0, hi=160.0):
    t0 = time.time(); tm = {}
    def lap(s): tm[s] = round(time.time()-t0-sum(tm.values()), 2)
    V, F, how = closed(m); V0, F0 = V, F; diag = np.linalg.norm(V.max(0)-V.min(0)); vol0 = volume(V, F); V, F = clean(V, F, diag/1e5); lap('closed')
    # window r for "sharp": in proportion to the mesh edges (the ones at the sharp places when they are finer), at least an eighth of the finest patch; worked in a scale where it is 0.2
    P = V[F]; area = np.linalg.norm(np.cross(P[:, 1]-P[:, 0], P[:, 2]-P[:, 0]), axis=1).sum()/2; E, EF, _ = edges(F); n = fnorm(V, F); j = (n[EF[:, 0]]*n[EF[:, 1]]).sum(1) < np.cos(np.radians(25))
    r = 0.565*(2.31*area/len(F0))**0.5; L = np.linalg.norm(V[E[j, 0]]-V[E[j, 1]], axis=1); r = min(r, 1.4*np.median(L)) if len(L) > 50 else r
    r = max(r, 0.13*(2.31*area/cap)**0.5, diag/3000); V, F = even(V, F, 8*r, 2500000); cp = crisp(V, F, diag/1e5); lap('even'); mid0 = (V.max(0)+V.min(0))/2; s = 0.2/r; V = (V-mid0)*s
    say('looking for sharp lines', 10); near = Near(V, F)
    if cp: lab, T, info = cp
    else: lab, T, info, k = segment(V, F, near, 0.2, 1.5); lab = tidy(V, F, lab, info)
    lab = lab.astype(np.int64); free = T < 30.0
    E, EF, FE = info; sh = np.unique(shells(F), return_inverse=True)[1].ravel(); nsh = int(sh.max()+1)
    lab = np.where(lab < 0, lab.max()+1+sh, lab); lab = np.unique(lab, return_inverse=True)[1].ravel().astype(np.int64); la = np.zeros(lab.max()+1, int); la[lab] = sh; lap('areas')
    c = E[lab[EF[:, 0]] != lab[EF[:, 1]]]; keep = points(V, c, 0.2, deg, 2.5, 0.35)[0] if len(c) else np.zeros(len(V), bool); lap('lines')
    say('reading the shape', 25); orig = Orig(V, F, near, lab, info, free, Near); lap('orig'); ft = s*diag/2e4; pid, planes = flats(V, F, info, ft, (s*diag/100)**2); lap('flats')
    n = tris or int(min(cap, max(3000, 2.7*keep.sum()))); goal = s*diag/1200; log = []; n = cap if n > 0.75*cap else n
    while True:
        say('fitting %d curved patches' % n, 40); V2, F2, l2, got, err = reduce(V, F, lab, n, 1e9, 1e-3, 0.2, 0.2, 0.25, keep); V2, F2, l2, nt = tiny(V2, F2.astype(np.int64), l2, s*diag/2e4); F2, nc = caps(V2, F2, l2); lap('reduce %d' % n)
        for _ in range(2):
            E2, EF2, _ = edges(F2); b = l2[EF2[:, 0]] != l2[EF2[:, 1]]; cr = {(int(x), int(y)) for x, y in E2[b]}
            F2, _ = delaunay(V2, F2, cr, near, 4); V2 = slide(V2, edges(F2)[0], cr, near, vertex_normals(F2), 2)
        F3, V3 = F2.astype(np.int64), V2.copy(); lap('tidy %d' % n)
        for it in range(3):
            V3, sec, Sn, vt, kind, cre, cd, cn = prep(V3, F3, l2, orig, 0.25, lim)
            if it == 2: break
            for _ in range(4):
                F3, sec, cre, nf, sc = flips(V3, F3, sec, cre, Sn, vt, kind, 10, 1.0); move(V3, F3, sec, cre, Sn, vt, kind, cd, 25.0, 5, 3, 0.0)
        ban = np.zeros(len(F3), bool); V4, sec4, Sn4, vt4 = V3, sec, Sn, vt
        for _ in range(4):
            g, pl = flat_net(V4, F3, l2, sec4, Sn4, vt4, orig, pid, planes, ft)[3:]; l2, na = absorb(V4, F3, l2, g, planes, ft)
            if not na: break
            V4, sec4, Sn4, vt4, kind, cre, cd, cn = prep(V4, F3, l2, orig, 0.25, lim)
        for it in range(8):
            V3, Sn, vt, g, pl = flat_net(V4, F3, l2, sec4, Sn4, vt4, orig, pid, planes, ft, ban); E2, EF2, FE2, isc, Q = curves(V3, F3, l2, sec4, Sn, vt, kind); Q, nd, st = spread(V3, F3, sec4, FE2, E2, isc, Sn, Q, lo, hi)
            Q = flat_curves(Q, E2, EF2, g, pl); b = outlines(flat_faces(F3, l2, E2, EF2, FE2, g), V3, F3, E2, Q, pl, s*8e-6, it > 0)
            if not len(b):
                Q1, hist, lv = safe(V3, F3, E2, EF2, FE2, isc, Q); fl = flat_faces(F3, l2, E2, EF2, FE2, g); b = outlines(fl, V3, F3, E2, Q1, pl, s*8e-6, it > 0)
                if not len(b): Q = Q1; break
            ban[b] = True
            if it >= 6: ban[:] = True
        A, B, mid = centre(V3, F3, E2, FE2, Q); R0 = {'flat_undone': int(ban.sum())}; lap('fit %d' % n)
        rep = report(V3, F3, E2, EF2, FE2, A, B, mid, orig, isc); lap('check %d' % n); log.append((len(F3), round(rep['dev'][2]/s, 4)))
        if tris or n >= cap or rep['dev'][2] <= goal: break
        n = int(min(cap, max(n, got)*min(max((rep["dev"][2]/goal)**0.8, 1.5), 6))); n = cap if n > 0.75*cap else n
    PT = tensor(V3, F3, A, B, mid)/s+mid0; V3 = V3/s+mid0; V = V/s+mid0; sh2 = la[l2]; vs = [volume(V3, F3[sh2 == i]) for i in range(nsh)]
    home = list(range(nsh))                                     # a hollow inside a shell belongs to that shell
    for i in range(nsh):
        if vs[i] < 0:
            x = V3[F3[sh2 == i][0, 0]]; q = [j for j in range(nsh) if vs[j] > 0 and inside(x, V3, F3[sh2 == j])]; home[i] = min(q, key=lambda j: vs[j]) if q else i
    R = {'patches': len(F3), 'tris_in': len(m.faces), 'tris_even': len(F), 'source': how, 'crisp': bool(cp), 'areas': int(lab.max()+1), 'shells': nsh, 'window_mm': round(float(r), 4), 'folded_patches': rep['fold'], 'folds_before': hist[0], 'straightened_edges': int((lv > 0).sum()), 'tried': log,
         'dev_mean_mm': round(rep['dev'][0]/s, 4), 'dev_p90_mm': round(rep['dev'][1]/s, 4), 'dev_p99_mm': round(rep['dev'][2]/s, 4), 'dev_max_mm': round(rep['dev'][3]/s, 4), 'kink_p50_deg': rep['kink'][0], 'kink_p90_deg': rep['kink'][1], 'kink_p99_deg': rep['kink'][2], 'kink_max_deg': rep['kink'][3],
         'mesh_vol_mm3': round(vol0, 3), 'vol_pct_vs_mesh': round(100*(rep['vol']/s**3/vol0-1), 4), 'sharp_edges': int(isc.sum()), 'tiny_removed': nt, 'caps_turned': nc, 'secs': tm, 'total_secs': round(time.time()-t0, 1)}
    R.update(R0); p = np.where(g < 0)[0]; R['flat_faces'] = len(fl); R['faces'] = len(fl)+len(p); sn = [[int(x), int(E2[x, 0] != F3[f, k])] for f in p for k, x in enumerate(FE2[f])]
    pf = [{'n': pl['N'][i].round(9).tolist(), 'p': (pl['N'][i]*pl['D'][i]/s+mid0).round(6).tolist(), 'loops': L, 'shell': int(sh2[f[0]])} for i, f, L in fl]
    return {'V': V3.round(6).tolist(), 'E': E2.tolist(), 'Q': (Q/s+mid0).round(6).tolist(), 'mid': PT[p][:, 1:3, 1:3].reshape(-1, 4, 3).round(6).tolist(), 'sides': np.array(sn).reshape(-1, 3, 2).tolist(), 'shell': sh2[p].tolist(), 'planes': pf, 'home': home, 'report': R}

if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(); ap.add_argument('mesh'); ap.add_argument('-o', required=True); ap.add_argument('--sat'); ap.add_argument('--tris', type=int, default=0); ap.add_argument('--max', type=int, default=50000); a = ap.parse_args()
    from mts_facets import load_any
    from mts_all import guard
    guard(); o = run(load_any(a.mesh), a.tris, a.max, lambda t, p: print('say %d %s' % (p, t), flush=True))
    if a.sat:
        import mts_sat
        print('say 98 writing the solid', flush=True); t = time.time(); mts_sat.write_net(o, a.sat); o['report']['secs']['sat'] = round(time.time()-t, 2)
    with open(a.o, 'w') as fh: fh.write(json.dumps(o))
    print(json.dumps(o['report']))
