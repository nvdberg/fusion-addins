"""Faceted mesh -> planar B-rep topology (NM Mesh to Solid, "Facets to Solid").

For low-poly / faceted models (and any mesh whose design intent is flat faces), Fusion's Convert Mesh
gives either one face per triangle (Faceted) or fails (Prismatic).  This merges coplanar triangles into
true planar faces, finds the real corners, snaps every corner exactly onto the intersection of its
planes, collapses collinear runs into single straight edges and writes the topology as JSON for
Fusion's BRepBodyDefinition (mts_core.facets_to_solid draws it).

  python mts_facets.py mesh.(bin|stl|obj) -o facets.json [--ang 0.5] [--flat 0.005] [--fuse 0.05]

JSON (mm, world): {"bodies": [{"V": [[x,y,z]..], "E": [[v0,v1]..],
                    "F": [{"o": [..], "n": [..], "loops": [[[edge, opposed], ..], ..]}]}], "report": {...}}
The first loop of every face is its outer loop.  Face normals point out of the solid.
"""
import sys, json, math, argparse
from collections import defaultdict, deque
import numpy as np
import trimesh


def load_any(path):
    if path.endswith('.bin'):
        from mts_engine import load_bin
        return load_bin(path)
    m = trimesh.load(path, process=False, force='mesh')
    m.merge_vertices(digits_vertex=5)
    return m


def untangle(m):
    """Loose skins removed, and shapes that only touch along a line taken apart there: (mesh, note or None).

    Four triangles on one edge = two pieces of material that meet in a line. Each pair of triangles that bounds the same
    piece of material stays together and gets its own copy of the edge; nothing moves."""
    F = np.asarray(m.faces); V = np.asarray(m.vertices, float); note = []
    ok = (F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 2] != F[:, 0])
    F = F[ok]
    sf = np.sort(F, 1); _, inv, cnt = np.unique(sf, axis=0, return_inverse=True, return_counts=True); inv = inv.ravel()
    if (cnt > 1).any():                                        # the same triangle more than once
        even = np.where((F < np.roll(F, -1, 1)).sum(1) == 2, 1, -1); drop = np.zeros(len(F), bool)
        for k in np.nonzero(cnt > 1)[0]:
            i = np.nonzero(inv == k)[0]; up, dn = i[even[i] > 0], i[even[i] < 0]; n = min(len(up), len(dn))
            drop[up[:n]] = drop[dn[:n]] = True; drop[up[n + 1:]] = drop[dn[n + 1:]] = True
        note.append('%d doubled triangles left out' % drop.sum()); F = F[~drop]
    for _ in range(3):
        u, v = F.ravel(), np.roll(F, -1, 1).ravel(); w = np.roll(F, -2, 1).ravel(); fi = np.repeat(np.arange(len(F)), 3)
        k = np.minimum(u, v).astype(np.int64) * len(V) + np.maximum(u, v); o = np.argsort(k, kind='stable'); ks = k[o]
        st = np.nonzero(np.r_[True, ks[1:] != ks[:-1]])[0]; n = np.diff(np.r_[st, len(ks)])
        if not (n > 2).any():
            break
        link = []; hot = set(); taken = 0                      # link: pairs of half-edges that stay together
        two = st[n == 2]; link.append(np.stack([o[two], o[two + 1]], 1)); L2 = []
        for s0, c in zip(st[n > 2], n[n > 2]):
            h = o[s0:s0 + c]; a, b = int(min(u[h[0]], v[h[0]])), int(max(u[h[0]], v[h[0]])); sg = np.where(u[h] == a, 1, -1)
            if c % 2 or sg.sum():
                continue
            e = V[b] - V[a]; e /= np.linalg.norm(e) + 1e-30; r = V[w[h]] - V[a]; r -= np.outer(r @ e, e)
            x = r[0] / (np.linalg.norm(r[0]) + 1e-30); y = np.cross(e, x)
            q = np.argsort(np.mod(np.arctan2(r @ y, r @ x) + 1e-9, 2 * np.pi)); h, sg = h[q], sg[q]
            if (sg == np.roll(sg, -1)).any():
                continue
            if sg[0] > 0:                                      # a piece of material runs from a -1 triangle on to the next +1
                h = np.roll(h, -1)
            L2 += [(h[i], h[i + 1]) for i in range(0, c, 2)]; hot |= {a, b}; taken += 1
        if not taken:
            break
        link = np.concatenate([link[0], np.array(L2)])
        # corners (3 f + i) at the hot vertices, joined over the kept edges: one copy of the vertex for each fan
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components
        i, j = link[:, 0], link[:, 1]; nx = lambda q: q - q % 3 + (q % 3 + 1) % 3      # half-edge q starts at corner q, ends at nx(q)
        A, B = np.r_[i, nx(i)], np.r_[nx(j), j]; same = F.ravel()[A] == F.ravel()[B]; A, B = A[same], B[same]
        lab = connected_components(coo_matrix((np.ones(len(A)), (A, B)), shape=(3 * len(F),) * 2), directed=False)[1]
        G = F.ravel().copy(); nv = [V]; N = len(V); split = 0
        for q in sorted(hot):
            co = np.nonzero(F.ravel() == q)[0]; ls = list(dict.fromkeys(lab[co]))
            for l in ls[1:]:
                G[co[lab[co] == l]] = N; nv.append(V[q:q + 1]); N += 1; split += 1
        F = G.reshape(-1, 3); V = np.concatenate(nv)
        # an edge whose two ends stay whole: a point in the middle, one for each pair
        u, v = F.ravel(), np.roll(F, -1, 1).ravel(); k = np.minimum(u, v).astype(np.int64) * len(V) + np.maximum(u, v)
        kk, c = np.unique(k, return_counts=True); bad = set(kk[c > 2].tolist()); done_f = set(); add = []; kill = []; nv = [V]; N = len(V)
        for p_, q_ in L2:
            if int(k[p_]) in bad and not {p_ // 3, q_ // 3} & done_f:
                done_f |= {p_ // 3, q_ // 3}
                for q in (p_, q_):
                    f = q // 3; a, b, c_ = F[f][[q % 3, (q + 1) % 3, (q + 2) % 3]]; add += [[a, N, c_], [N, b, c_]]; kill.append(f)
                nv.append(((V[u[p_]] + V[v[p_]]) / 2)[None]); N += 1
        if add:
            F = np.concatenate([np.delete(F, kill, 0), np.array(add)]); V = np.concatenate(nv)
        note.append('%d edges where shapes only touch taken apart' % taken)
    if not note:
        return m, None
    return trimesh.Trimesh(V, F, process=False), '; '.join(note)


def shells(m):
    """Face index arrays, one per edge-connected shell."""
    g = trimesh.graph.connected_components(m.face_adjacency, nodes=np.arange(len(m.faces)), min_len=1)
    return [np.sort(c) for c in g]


class Shell:
    def __init__(self, V, F, ang=0.5, flat=0.005):
        self.V0 = V
        self.F = F
        a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
        cr = np.cross(b - a, c - a)
        self.area2 = np.linalg.norm(cr, axis=1)
        self.N = cr / np.maximum(self.area2, 1e-30)[:, None]
        self.degen = self.area2 < 1e-9
        self.he_face = {}                                   # half-edge (u,v) -> face
        for f, (i, j, k) in enumerate(F):
            for u, v in ((i, j), (j, k), (k, i)):
                self.he_face[(u, v)] = f
        self.cos = math.cos(math.radians(ang))
        self.flat = flat

    def opp(self, u, v):
        return self.he_face.get((v, u))

    def regions(self):
        F, V, N = self.F, self.V0, self.N
        R = -np.ones(len(F), int)
        order = np.argsort(-self.area2)                     # big faces seed first
        nreg = 0
        for s in order:
            if R[s] >= 0 or self.degen[s]:
                continue
            R[s] = nreg
            ns = N[s] * self.area2[s]; p0 = V[F[s]].mean(0); asum = self.area2[s]; cs = p0 * asum
            q = deque([s])
            while q:
                f = q.popleft()
                i, j, k = F[f]
                for u, v in ((i, j), (j, k), (k, i)):
                    g = self.opp(u, v)
                    if g is None or R[g] >= 0 or self.degen[g]:
                        continue
                    n = ns / np.linalg.norm(ns); c = cs / asum
                    if N[g] @ n < self.cos:
                        continue
                    if np.abs((V[F[g]] - c) @ n).max() > self.flat:
                        continue
                    R[g] = nreg; ns = ns + N[g] * self.area2[g]; asum += self.area2[g]; cs = cs + V[F[g]].mean(0) * self.area2[g]
                    q.append(g)
            nreg += 1
        # degenerate slivers: give them a neighbour's region (they have no area, any plane holds them)
        for _ in range(5):
            left = np.where(R < 0)[0]
            if not len(left):
                break
            for f in left:
                i, j, k = F[f]
                best, bl = -1, -1
                for u, v in ((i, j), (j, k), (k, i)):
                    g = self.opp(u, v)
                    if g is not None and R[g] >= 0:
                        L = np.linalg.norm(V[u] - V[v])
                        if L > bl:
                            best, bl = R[g], L
                R[f] = best
        if (R < 0).any():
            raise ValueError('%d faces without a region' % (R < 0).sum())
        self.R, self.nreg = R, nreg
        return R

    def merge(self, ang=3.0, flat=0.05, keep=(), new=None):
        """Fuse neighbouring near-flat regions (a slightly twisted quad, two triangles of one wall) while the fused
        face stays within `flat` mm of one plane.  Only after the strict pass, so real edges and arc facets stay."""
        if flat <= self.flat:
            return 0
        F, V, N, A = self.F, self.V0, self.N, self.area2
        par = list(range(self.nreg))
        def root(r):
            while par[r] != r:
                par[r] = par[par[r]]; r = par[r]
            return r
        vs = defaultdict(set); ns = np.zeros((self.nreg, 3))
        for f in range(len(F)):
            vs[self.R[f]] |= set(F[f].tolist()); ns[self.R[f]] += N[f] * A[f]
        pe = defaultdict(set); nb = defaultdict(set)
        for f in range(len(F)):
            i, j, k = F[f]
            for u, v in ((i, j), (j, k), (k, i)):
                g = self.opp(u, v)
                if g is not None and self.R[g] != self.R[f]:
                    a_, b_ = self.R[f], self.R[g]
                    pe[(min(a_, b_), max(a_, b_))] |= {u, v}; nb[a_].add(b_)
        pairs = set(pe)
        def nrm(r):
            return ns[r] / max(np.linalg.norm(ns[r]), 1e-30)
        def crease(a_, b_):
            """Direction of the straight seam between two regions (None if it is not one line)."""
            P = V[sorted(pe[(min(a_, b_), max(a_, b_))])]
            if len(P) < 2:
                return None
            d = P[np.argmax(np.linalg.norm(P - P[0], axis=1))] - P[0]
            L = np.linalg.norm(d)
            if L < 1e-6:
                return None
            d /= L; Q = P - P[0]
            return d if np.linalg.norm(Q - np.outer(Q @ d, d), axis=1).max() < 0.01 else None
        def chain(a_, b_):
            """b_ -> a_ bends about a line that a_ -> c (or a_ -> b_ -> c) keeps bending about: an arc chain."""
            t = crease(a_, b_)
            if t is None:
                return False
            s0 = np.cross(nrm(b_), nrm(a_)) @ t
            for x, y in ((a_, b_), (b_, a_)):
                for c_ in nb[x]:
                    if c_ == y:
                        continue
                    t2 = crease(x, c_)
                    if t2 is None or abs(t2 @ t) < 0.999:
                        continue
                    s1 = np.cross(nrm(x), nrm(c_)) @ t if x == a_ else np.cross(nrm(c_), nrm(x)) @ t
                    if s1 * s0 > 0 and abs(s1) < 0.5:       # same sense, under 30 deg
                        return True
            return False
        cosm = math.cos(math.radians(ang)); n0 = 0
        for a, b in sorted(pairs, key=lambda p: -(nrm(p[0]) @ nrm(p[1]))):
            ra, rb = root(a), root(b)
            if a in keep or b in keep:                      # arc faces and their caps belong to the cylinder step
                continue
            if ra == rb or nrm(ra) @ nrm(rb) < cosm or (a == ra and b == rb and chain(a, b)):
                continue
            P = V[sorted(vs[ra] | vs[rb])]; c = P.mean(0); n = nrm(ra) * 0 + (ns[ra] + ns[rb])
            n /= np.linalg.norm(n)
            w, U = np.linalg.eigh((P - c).T @ (P - c)); nf = U[:, 0] if U[:, 0] @ n > 0 else -U[:, 0]
            if np.abs((P - c) @ nf).max() > flat / 2:       # fitted plane: corners move at most flat/2 each way
                continue
            par[rb] = ra; vs[ra] |= vs.pop(rb); ns[ra] += ns[rb]; n0 += 1
        lab = {}
        R = np.array([lab.setdefault(root(r), len(lab)) for r in self.R])
        if new is not None:
            new.update({r: lab[root(r)] for r in range(self.nreg)})
        self.R, self.nreg = R, len(lab)
        return n0

    def planes(self, own=None, pts=None):
        """Least-squares plane per region: (centres, normals).  own / pts: region and position of every fitted point
        (default: all vertices of the region), region order."""
        n = self.nreg
        if own is None:
            k = np.unique(np.repeat(self.R, 3).astype(np.int64) * len(self.V0) + self.F.ravel())
            own, pts = k // len(self.V0), self.V0[k % len(self.V0)]
        nn = np.zeros((n, 3)); np.add.at(nn, self.R, self.N * self.area2[:, None])
        nn /= np.maximum(np.linalg.norm(nn, axis=1), 1e-300)[:, None]
        cnt = np.bincount(own, minlength=n); c = np.stack([np.bincount(own, pts[:, i], n) for i in range(3)], 1) / np.maximum(cnt, 1)[:, None]
        d = pts - c[own]; M = np.empty((n, 3, 3))
        for i in range(3):
            for j in range(i + 1):
                M[:, i, j] = M[:, j, i] = np.bincount(own, d[:, i] * d[:, j], n)
        M /= np.where(cnt > 3, np.maximum(cnt - 1, 1), 1)[:, None, None]
        w, U = np.linalg.eigh(M); nv = U[:, :, 0].copy()
        bad = (cnt < 3) | (w[:, 1] < 1e-12)                  # collinear points: keep the facet normal
        nv[bad] = nn[bad]; nv[(nv * nn).sum(1) < 0] *= -1
        return c, nv

    def boundary_loops(self):
        """Per region: list of loops, each a list of vertex ids in walking order (outward-normal CCW)."""
        F, R = self.F, self.R
        bnd = defaultdict(set)                              # region -> boundary half-edges
        for (u, v), f in self.he_face.items():
            g = self.opp(u, v)
            if g is None or R[g] != R[f]:
                bnd[R[f]].add((u, v))
        loops = {}
        for r in range(self.nreg):
            todo = set(bnd[r]); Ls = []
            while todo:
                start = min(todo); he = start; L = []
                for _ in range(100000):
                    todo.discard(he); L.append(he[0])
                    u, v = he
                    # next boundary half-edge leaving v: rotate around v through faces of this region
                    f = self.he_face[he]
                    tri = list(F[f]); k = tri.index(v); nxt = (v, tri[(k + 1) % 3])
                    for _ in range(1000):
                        if nxt in bnd[r]:
                            break
                        g = self.opp(*nxt)                  # face across, same region
                        tri = list(F[g]); k = tri.index(v); nxt = (v, tri[(k + 1) % 3])
                    he = nxt
                    if he == start:
                        break
                Ls.append(L)
            loops[r] = Ls
        self.loops = loops
        self.bnd = bnd
        return loops

    def corners(self):
        V, R = self.V0, self.R
        inc = defaultdict(set)
        for f, tri in enumerate(self.F):
            for v in tri:
                inc[v].add(R[f])
        C = {v for v, s in inc.items() if len(s) >= 3}
        seen = defaultdict(int)
        for r, Ls in self.loops.items():
            for L in Ls:
                n = len(L)
                for i, v in enumerate(L):
                    seen[(r, v)] += 1
                    w, x = L[i - 1], L[(i + 1) % n]
                    q1 = R[self.opp(w, v)] if self.opp(w, v) is not None else -1
                    q2 = R[self.opp(v, x)] if self.opp(v, x) is not None else -1
                    if q1 != q2:
                        C.add(v); continue
                    d1 = V[v] - V[w]; d2 = V[x] - V[v]
                    s = np.linalg.norm(np.cross(d1, d2)) / max(np.linalg.norm(d1) * np.linalg.norm(d2), 1e-30)
                    if s > 2e-4 or d1 @ d2 < 0:
                        C.add(v)
        C |= {v for (r, v), k in seen.items() if k > 1}     # pinch points
        # every loop needs >= 3 corners
        for r, Ls in self.loops.items():
            for L in Ls:
                if sum(v in C for v in L) < 3:
                    C |= set(L)
        self.inc, self.C = inc, C
        return C

    def snap(self, iters=8, max_shift=0.05):
        """Move corners onto the intersection of their planes; refit planes on the corners; repeat."""
        loopsC = {r: [[v for v in L if v in self.C] for L in Ls] for r, Ls in self.loops.items()}
        C = np.array(sorted(self.C)); at = {int(v): i for i, v in enumerate(C)}; V0 = self.V0[C]; pos = V0.copy()
        ci = np.array([i for i, v in enumerate(C) for r in self.inc[v]]); ri = np.array([r for v in C for r in self.inc[v]])
        own = []; pid = []
        for r in range(self.nreg):
            ids = sorted({at[v] for L in loopsC[r] for v in L}); own += [r] * len(ids); pid += ids
        own = np.array(own); pid = np.array(pid); lam = 1e-6; m = len(C)
        o, n = self.planes()
        for it in range(iters):
            A = n[ri]; d = (n * o).sum(1)[ri]; M = np.empty((m, 3, 3)); b = np.empty((m, 3))
            for i in range(3):
                b[:, i] = np.bincount(ci, A[:, i] * d, m)
                for j in range(i + 1):
                    M[:, i, j] = M[:, j, i] = np.bincount(ci, A[:, i] * A[:, j], m)
            M += lam * np.eye(3); b += lam * V0
            p = np.linalg.solve(M, b[:, :, None])[:, :, 0]
            far = np.linalg.norm(p - V0, axis=1) > max_shift
            p[far] = V0[far]; pos = p
            o, n = self.planes(own, pos[pid])
        res = float(np.abs(((pos[ci] - o[ri]) * n[ri]).sum(1)).max()) if len(ci) else 0
        shift = float(np.linalg.norm(pos - V0, axis=1).max()) if m else 0
        self.pos = {int(v): pos[i] for i, v in enumerate(C)}; self.P = list(zip(o, n)); self.loopsC = loopsC
        return res, shift

    def topology(self):
        vid = {}; Vout = []
        for v in sorted(self.C):
            vid[v] = len(Vout); Vout.append([round(float(x), 6) for x in self.pos[v]])
        E = []; ekey = {}
        Fout = []
        # projected area of every loop at once (corners only)
        us = []; st = []
        for r in range(self.nreg):
            for L in self.loops[r]:
                c_ = [v for v in L if v in self.C]; st.append((len(us), len(c_), r)); us += c_
        ar = []
        if us:
            pu = np.array([self.pos[v] for v in us]); nx = np.arange(1, len(us) + 1); own = np.empty(len(us), int)
            for k, (s0, n0, r) in enumerate(st):
                nx[s0 + n0 - 1:s0 + n0] = s0; own[s0:s0 + n0] = k
            A_ = np.zeros((len(st), 3)); np.add.at(A_, own, np.cross(pu, pu[nx]))
            ar = ((A_ * np.array([self.P[r][1] for _, _, r in st])).sum(1) / 2).tolist()
        ia = 0
        for r in range(self.nreg):
            Ls = []
            for L in self.loops[r]:
                n = len(L); idx = [i for i, v in enumerate(L) if v in self.C]
                k0 = idx[0]; L2 = L[k0:] + L[:k0]
                cs = [i for i, v in enumerate(L2) if v in self.C] + [n]
                lp = []
                for a, b in zip(cs[:-1], cs[1:]):
                    chain = tuple(L2[a:b + 1]) if b < n else tuple(L2[a:] + L2[:1])
                    key = chain if chain[0] < chain[-1] or (chain[0] == chain[-1] and chain <= chain[::-1]) else chain[::-1]
                    if key not in ekey:
                        ekey[key] = len(E); E.append([vid[key[0]], vid[key[-1]]])
                    lp.append([ekey[key], key != chain])
                Ls.append(lp)
            # outer loop first: largest projected area
            c, nrm = self.P[r]
            areas = ar[ia:ia + len(Ls)]; ia += len(Ls)
            order = np.argsort(-np.array(areas))
            Fout.append({'o': [round(float(x), 6) for x in c], 'n': [round(float(x), 9) for x in nrm],
                         'loops': [Ls[i] for i in order], 'area': float(max(areas))})
        return {'V': Vout, 'E': E, 'F': Fout}


def check(body):
    """Edge use + volume of the planar polyhedron (divergence theorem)."""
    V = np.array(body['V']); use = defaultdict(int); E = body['E']; us = []; nx = []; own = []; hd = []; Nl = []
    for f in body['F']:
        for L in f['loops']:
            s0 = len(us); k = len(hd); hd.append(s0); Nl.append(f['n'])
            for e, opp in L:
                us.append(E[e][1] if opp else E[e][0]); own.append(k); use[(e, opp)] += 1
            nx += list(range(s0 + 1, len(us))) + [s0]
    A_ = np.zeros((len(hd), 3)); us = np.array(us, int); np.add.at(A_, own, np.cross(V[us], V[us[nx]])); Nl = np.array(Nl, float)
    vol = float(((A_ * Nl).sum(1) / 2 * (V[us[hd]] * Nl).sum(1) / 3).sum())
    bad = sum(1 for e in range(len(body['E'])) if use[(e, False)] != 1 or use[(e, True)] != 1)
    return vol, bad


def inside(p, T):
    """How many times the closed triangles T wind round each point p (0 = outside, 1 = inside)."""
    r = []
    for q in np.atleast_2d(p):
        a, b, c = T[:, 0] - q, T[:, 1] - q, T[:, 2] - q
        la, lb, lc = (np.linalg.norm(x, axis=1) for x in (a, b, c))
        d = la * lb * lc + (a * b).sum(1) * lc + (b * c).sum(1) * la + (c * a).sum(1) * lb
        r.append(np.arctan2((a * np.cross(b, c)).sum(1), d).sum() / (2 * math.pi))
    return np.array(r)


def pockets(S):
    """S = [(triangles turned outwards, volume, was inside out)] -> {shell: shell it is a closed pocket in}: a shell that lies
    completely inside another one and is wound the other way round than that one."""
    out = {}; lo = [x[0].min((0, 1)) for x in S]; hi = [x[0].max((0, 1)) for x in S]
    for i, (T, v, neg) in enumerate(S):
        P = T.reshape(-1, 3); P = P[np.linspace(0, len(P) - 1, 9).astype(int)]
        C = [j for j in range(len(S)) if j != i and S[j][1] > v and (lo[j] <= lo[i]).all() and (hi[j] >= hi[i]).all()
             and (inside(P, S[j][0]) > 0.9).all()]
        if C:
            j = min(C, key=lambda j: S[j][1])                      # the smallest shell round it
            if S[j][2] != neg:
                out[i] = j
    return {i: j for i, j in out.items() if j not in out}          # a pocket in a pocket stays a body of its own


def label(S):
    """Recognise true round shapes (mts_prim) and cut the regions of S along their borders: (group per region or -1, surfaces)."""
    import mts_prim
    import scipy.sparse as sp
    from scipy.sparse.csgraph import connected_components
    f = mts_prim.find(S)
    if not f.surf:
        return None, []
    n = len(S.F); t = f.tri; key = np.where(t >= 0, f.R, f.n + S.R)
    # a triangle without area goes with the neighbour on its longest side
    for _ in range(5):
        ch = 0
        for i in np.nonzero(S.degen & (t < 0))[0]:
            g = max(((float(np.linalg.norm(S.V0[u] - S.V0[v])), S.opp(u, v)) for u, v in zip(S.F[i], np.roll(S.F[i], -1)) if S.opp(u, v) is not None), default=None)
            if g and key[i] != key[g[1]]:
                key[i] = key[g[1]]; ch += 1
        if not ch:
            break
    a, b = [], []
    H = np.concatenate([S.F[:, [0, 1]], S.F[:, [1, 2]], S.F[:, [2, 0]]]); fo = np.tile(np.arange(n), 3)
    k = np.minimum(H[:, 0], H[:, 1]).astype(np.int64) * len(S.V0) + np.maximum(H[:, 0], H[:, 1]); o = np.argsort(k, kind='stable'); k = k[o]
    i = np.nonzero(k[1:] == k[:-1])[0]; a, b = fo[o][i], fo[o][i + 1]; w = key[a] == key[b]
    S.nreg, S.R = connected_components(sp.coo_matrix((np.ones(w.sum()), (a[w], b[w])), shape=(n, n)), directed=False)
    S.R = S.R.astype(int); pg = -np.ones(S.nreg, int); m = t >= 0; pg[S.R[m]] = t[m]
    return pg, [s.out(side < 0) for s, side in f.surf]


def run(mesh, ang=0.5, flat=0.005, min_vol=0.0, merge_ang=3.0, merge_flat=0.0, prim=False):
    m = load_any(mesh)
    out = {'bodies': [], 'report': []}; turned = []; note = None
    c = np.unique(np.sort(m.edges, 1), axis=0, return_counts=True)[1]
    if (c > 2).any():
        m, note = untangle(m)
        if note:
            out['notes'] = [note]
    for si, fs in enumerate(shells(m)):
        sub = m.submesh([fs], append=True, repair=False)
        if note:                                                 # the copies of an edge must stay apart
            sub.remove_unreferenced_vertices()
        else:
            sub.merge_vertices(digits_vertex=5)
        if not sub.is_watertight:
            out['report'].append({'shell': si, 'skip': 'not watertight', 'tris': len(fs)}); continue
        neg = bool(sub.volume < 0)
        if neg:
            sub.invert()
        if abs(sub.volume) <= min_vol:
            out['report'].append({'shell': si, 'skip': 'volume %.3f' % sub.volume}); continue
        turned.append((np.array(sub.triangles, float), float(sub.volume), neg))
        S = Shell(np.asarray(sub.vertices, float), np.asarray(sub.faces, int), ang, flat)
        S.regions(); fused = 0; pg = None; prims = []; mine = set()
        if prim:                                                # true round shapes: their facets stay exactly as they are
            try:
                pg, prims = label(S)
                mine = set() if pg is None else {int(r) for r in np.nonzero(pg >= 0)[0]}
            except Exception as ex:
                pg = None; out.setdefault('notes', []).append('shell %d: no shapes recognised (%s: %s)' % (si, type(ex).__name__, ex))
        if merge_flat > 0:
            import os
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import mts_cyl
            S.boundary_loops(); S.corners(); S.snap(); B = mts_cyl.Body(S.topology()); B.skip = mine    # face index = region
            keep = {f for g in B.strips(log=[]) for f in g['faces']} | mine
            ef = B.efaces.values() if hasattr(B.efaces, 'values') else B.efaces
            caps = {f for fs_ in ef if set(fs_) & keep for f in fs_}                     # faces that border an arc
            import mts_check
            R0, n0, no = S.R, S.nreg, keep | caps
            for _ in range(3):
                old = {}; S.R, S.nreg = R0, n0; fused = S.merge(merge_ang, merge_flat, no, old)
                S.boundary_loops(); S.corners(); res, shift = S.snap(max_shift=max(0.05, merge_flat)); b = S.topology()
                X = {x[0] for x in mts_check.crossings(b, small=mts_check.SMALL)} if old else set()
                X = {r_ for r_, g_ in old.items() if g_ in X} - no
                if not X:                                     # (a fused face whose outline crosses itself stays in pieces)
                    break
                no = no | X
            if pg is not None and old:
                p2 = -np.ones(S.nreg, int)
                for r_, g_ in enumerate(pg):
                    if g_ >= 0:
                        p2[old[r_]] = g_
                pg = p2
        else:
            S.boundary_loops(); S.corners(); res, shift = S.snap(max_shift=max(0.05, merge_flat)); b = S.topology()
        vol, bad = check(b)
        if pg is not None and len(prims):
            for f_, g_ in zip(b['F'], pg):
                if g_ >= 0:
                    f_['pg'] = int(g_)
            b['prim'] = prims
        b['name'] = 'shell %d' % si
        out['bodies'].append(b)
        out['report'].append({'shell': si, 'tris': len(fs), 'faces': len(b['F']), 'edges': len(b['E']), 'verts': len(b['V']),
                              'mesh_vol': round(float(sub.volume), 3), 'brep_vol': round(float(vol), 3), 'bad_edges': bad,
                              'plane_res_mm': float('%.2g' % res), 'max_shift_mm': float('%.2g' % shift), 'fused': fused})
    if len(turned) == len(out['bodies']) and 1 < len(turned) <= 400:
        try:
            R = [x for x in out['report'] if 'skip' not in x]
            for i, j in pockets(turned).items():
                R[i]['pocket_in'] = j                              # body numbers
        except Exception as ex:
            out['report'][0]['pockets'] = 'not checked (%s)' % ex
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('mesh'); ap.add_argument('-o', required=True)
    ap.add_argument('--ang', type=float, default=0.5); ap.add_argument('--flat', type=float, default=0.005)
    ap.add_argument('--fuse', type=float, default=0.0, help='fuse near-flat faces within this many mm of one plane (0 = off)')
    ap.add_argument('--fuse-ang', type=float, default=3.0)
    a = ap.parse_args()
    o = run(a.mesh, a.ang, a.flat, merge_ang=a.fuse_ang, merge_flat=a.fuse)
    open(a.o, 'w').write(json.dumps(o))
    for r in o['report']:
        print(r)
