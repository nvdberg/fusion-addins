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

    def merge(self, ang=3.0, flat=0.05, keep=()):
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
        self.R, self.nreg = R, len(lab)
        return n0

    def planes(self, corner_pos=None, loops=None):
        """Least-squares plane per region (on all its vertices, or on its corner positions)."""
        P = []
        for r in range(self.nreg):
            fs = np.where(self.R == r)[0]
            if corner_pos is not None:
                vids = sorted({v for L in loops[r] for v in L})
                pts = np.array([corner_pos[v] for v in vids])
            else:
                pts = self.V0[np.unique(self.F[fs])]
            nn = (self.N[fs] * self.area2[fs, None]).sum(0); nn /= np.linalg.norm(nn)
            c = pts.mean(0)
            if len(pts) >= 3:
                w, U = np.linalg.eigh(np.cov((pts - c).T) if len(pts) > 3 else (pts - c).T @ (pts - c))
                n = U[:, 0]
                if w[1] < 1e-12:                            # collinear points: keep the facet normal
                    n = nn
                if n @ nn < 0:
                    n = -n
            else:
                n = nn
            P.append((c, n))
        return P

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
        pos = {v: self.V0[v].copy() for v in self.C}
        P = self.planes()
        for it in range(iters):
            for v in self.C:
                rs = list(self.inc[v])
                A = np.array([P[r][1] for r in rs]); d = np.array([P[r][1] @ P[r][0] for r in rs])
                lam = 1e-6
                p = np.linalg.solve(A.T @ A + lam * np.eye(3), A.T @ d + lam * self.V0[v])
                if np.linalg.norm(p - self.V0[v]) > max_shift:
                    p = self.V0[v].copy()
                pos[v] = p
            P = self.planes(pos, loopsC)
        res = max((abs((pos[v] - P[r][0]) @ P[r][1]) for v in self.C for r in self.inc[v]), default=0)
        shift = max((np.linalg.norm(pos[v] - self.V0[v]) for v in self.C), default=0)
        self.pos, self.P, self.loopsC = pos, P, loopsC
        return res, shift

    def topology(self):
        vid = {}; Vout = []
        for v in sorted(self.C):
            vid[v] = len(Vout); Vout.append([round(float(x), 6) for x in self.pos[v]])
        E = []; ekey = {}
        Fout = []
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
            def parea(L):
                pts = np.array([self.pos[v] for v in L if v in self.C])
                return np.cross(pts, np.roll(pts, -1, 0)).sum(0) @ nrm / 2
            areas = [parea(L) for L in self.loops[r]]
            order = np.argsort(-np.array(areas))
            Fout.append({'o': [round(float(x), 6) for x in c], 'n': [round(float(x), 9) for x in nrm],
                         'loops': [Ls[i] for i in order], 'area': float(max(areas))})
        return {'V': Vout, 'E': E, 'F': Fout}


def check(body):
    """Edge use + volume of the planar polyhedron (divergence theorem)."""
    V = np.array(body['V']); use = defaultdict(int); vol = 0.0
    for f in body['F']:
        n = np.array(f['n'])
        for L in f['loops']:
            pts = []
            for e, opp in L:
                a, b = body['E'][e]
                if opp:
                    a, b = b, a
                pts.append(V[a]); use[(e, opp)] += 1
            pts = np.array(pts)
            vol += (np.cross(pts, np.roll(pts, -1, 0)).sum(0) @ n / 2) * (pts[0] @ n) / 3
    bad = sum(1 for e in range(len(body['E'])) if use[(e, False)] != 1 or use[(e, True)] != 1)
    return vol, bad


def run(mesh, ang=0.5, flat=0.005, min_vol=0.0, merge_ang=3.0, merge_flat=0.0):
    m = load_any(mesh)
    out = {'bodies': [], 'report': []}
    for si, fs in enumerate(shells(m)):
        sub = m.submesh([fs], append=True, repair=False)
        sub.merge_vertices(digits_vertex=5)
        if not sub.is_watertight:
            out['report'].append({'shell': si, 'skip': 'not watertight', 'tris': len(fs)}); continue
        if sub.volume < 0:
            sub.invert()
        if abs(sub.volume) <= min_vol:
            out['report'].append({'shell': si, 'skip': 'volume %.3f' % sub.volume}); continue
        S = Shell(np.asarray(sub.vertices, float), np.asarray(sub.faces, int), ang, flat)
        S.regions(); fused = 0
        if merge_flat > 0:
            import os
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import mts_cyl
            S.boundary_loops(); S.corners(); S.snap(); B = mts_cyl.Body(S.topology())   # face index = region
            keep = {f for g in B.strips(log=[]) for f in g['faces']}
            ef = B.efaces.values() if hasattr(B.efaces, 'values') else B.efaces
            caps = {f for fs_ in ef if set(fs_) & keep for f in fs_}                     # faces that border an arc
            fused = S.merge(merge_ang, merge_flat, keep | caps)
        S.boundary_loops(); S.corners(); res, shift = S.snap(max_shift=max(0.05, merge_flat))
        b = S.topology(); vol, bad = check(b)
        b['name'] = 'shell %d' % si
        out['bodies'].append(b)
        out['report'].append({'shell': si, 'tris': len(fs), 'faces': len(b['F']), 'edges': len(b['E']), 'verts': len(b['V']),
                              'mesh_vol': round(float(sub.volume), 3), 'brep_vol': round(float(vol), 3), 'bad_edges': bad,
                              'plane_res_mm': float('%.2g' % res), 'max_shift_mm': float('%.2g' % shift), 'fused': fused})
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('mesh'); ap.add_argument('-o', required=True)
    ap.add_argument('--ang', type=float, default=0.5); ap.add_argument('--flat', type=float, default=0.005)
    ap.add_argument('--fuse', type=float, default=0.0, help='fuse near-flat faces within this many mm of one plane (0 = off)')
    ap.add_argument('--fuse-ang', type=float, default=3.0)
    a = ap.parse_args()
    o = run(a.mesh, a.ang, a.flat, merge_ang=a.fuse_ang, merge_flat=a.fuse)
    json.dump(o, open(a.o, 'w'))
    for r in o['report']:
        print(r)
