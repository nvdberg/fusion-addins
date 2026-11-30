"""Smooth mode for organic (sculpted) meshes: triangle mesh -> watertight net of bicubic surface patches.

  python mts_smooth.py mesh.(bin|stl|obj) -o patches.json [--tris 1500] [--fit 4] [--no-cc]

1. reduce the mesh to a triangle budget (mts_reduce)             -> control cage
2. pair triangles into quads, then one Catmull-Clark step         -> all-quad cage, most corners regular (4 quads meet)
3. one bicubic Bezier patch per quad (Loop & Schaefer 2008 masks) -> neighbours share the same edge curve exactly, so
   the net is watertight; it is the exact B-spline surface wherever 4 quads meet, and close to it at the other corners
4. fit: move the cage until the patch corners lie on the ORIGINAL mesh (undoes the shrink of smoothing)

Writes {V: corner points, quads: [[v0..v3]], patches: [4x4x3 control points], report}. Units mm.
Checks printed: distance patches -> original mesh, volume, and the worst kink (deg) between neighbouring patches."""
import argparse, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def clean_slivers(V, F, min_ang=12.0, passes=20):
    """Remove needle / cap triangles from the cage (scans often carry some; reduction keeps them and the surface
    folds there). Needle: collapse its short edge. Cap (one angle near 180): flip its long edge. Closed manifold kept."""
    V = np.array(V, float); F = np.array(F); total = 0
    for _ in range(passes):
        P = V[F]; L = np.linalg.norm(P[:, [1, 2, 0]] - P[:, [2, 0, 1]], axis=2)       # L[k] = edge opposite corner k
        e1 = P[:, [1, 2, 0]] - P; e2 = P[:, [2, 0, 1]] - P
        ang = np.degrees(np.arccos(np.clip((e1 * e2).sum(2) / (np.linalg.norm(e1, axis=2) * np.linalg.norm(e2, axis=2) + 1e-12), -1, 1)))
        bad = np.where(ang.min(1) < min_ang)[0]
        if not len(bad):
            break
        nb = [set() for _ in V]; he = {}
        for f, t_ in enumerate(F):
            for k in range(3):
                a_, b_ = int(t_[k]), int(t_[(k + 1) % 3]); nb[a_].add(b_); nb[b_].add(a_); he[(a_, b_)] = (f, int(t_[(k + 2) % 3]))
        fn = np.cross(e1[:, 0], e2[:, 0]); fn /= np.linalg.norm(fn, axis=1, keepdims=True) + 1e-12
        busy = set(); kill = set(); n = 0
        for f in bad[np.argsort(ang[bad].min(1))]:
            k = int(np.argmin(L[f])); a_, b_ = int(F[f][(k + 1) % 3]), int(F[f][(k + 2) % 3])   # shortest edge
            if busy & (nb[a_] | nb[b_] | {a_, b_}):
                continue
            if L[f].min() < 0.35 * L[f].max():                 # needle: collapse a_-b_ to the midpoint
                if len(nb[a_] & nb[b_]) != 2 or (b_, a_) not in he:
                    continue
                new = (V[a_] + V[b_]) / 2; ok = True
                for v in (a_, b_):                             # no triangle may flip over
                    for w in nb[v]:
                        g = he.get((v, w))
                        if g is None or a_ in F[g[0]] and b_ in F[g[0]]:
                            continue
                        q = [new if x in (a_, b_) else V[x] for x in F[g[0]]]
                        nn = np.cross(q[1] - q[0], q[2] - q[0])
                        if nn @ fn[g[0]] <= 0.2 * np.linalg.norm(nn):
                            ok = False
                if not ok:
                    continue
                kill.update((he[(a_, b_)][0], he[(b_, a_)][0])); V[a_] = new; F[F == b_] = a_; n += 1
            else:                                              # cap: flip the longest edge
                k = int(np.argmax(L[f])); a_, b_, c = int(F[f][(k + 1) % 3]), int(F[f][(k + 2) % 3]), int(F[f][k])
                if (b_, a_) not in he:
                    continue
                g, d = he[(b_, a_)]
                if d in nb[c] or min(len(nb[a_]), len(nb[b_])) <= 3 or g in kill or f in kill:
                    continue
                F[f] = (a_, d, c); F[g] = (d, b_, c); n += 1
            busy |= nb[a_] | nb[b_] | {a_, b_}
        if kill:
            F = F[[i for i in range(len(F)) if i not in kill]]
        total += n
        if n == 0:
            break
    used = np.unique(F); idx = -np.ones(len(V), int); idx[used] = np.arange(len(used))
    return V[used], idx[F], total


def regularize(V, F, passes=12, flat=0.94):
    """Flip edges of nearly flat triangle pairs so that vertices get closer to 6 neighbours (decimation leaves some
    with 9..15, and the surface kinks there). Shape is unchanged where it matters: only pairs within ~20 deg flip."""
    F = np.array(F); total = 0
    for _ in range(passes):
        val = np.bincount(F.ravel(), minlength=len(V))
        fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]); fn /= np.linalg.norm(fn, axis=1, keepdims=True) + 1e-12
        he = {}
        for f, t_ in enumerate(F):
            for k in range(3):
                he[(int(t_[k]), int(t_[(k + 1) % 3]))] = (f, int(t_[(k + 2) % 3]))
        cand = []
        for (a, b), (f, c) in he.items():
            if a < b and (b, a) in he:
                g, d = he[(b, a)]
                if c == d or (c, d) in he or (d, c) in he or fn[f] @ fn[g] < flat or min(val[a], val[b]) <= 4:
                    continue
                gain = 2 * (int(val[a]) + int(val[b]) - int(val[c]) - int(val[d])) - 4   # drop of sum (val-6)^2
                if gain > 0:
                    cand.append((-gain, a, b, c, d, f, g))
        busy = set(); n = 0
        for _, a, b, c, d, f, g in sorted(cand):
            if f in busy or g in busy:
                continue
            n1 = np.cross(V[d] - V[a], V[c] - V[a]); n2 = np.cross(V[b] - V[d], V[c] - V[d])
            l1, l2 = np.linalg.norm(n1), np.linalg.norm(n2)
            if l1 < 1e-9 or l2 < 1e-9 or n1 @ fn[f] < 0.5 * l1 or n2 @ fn[f] < 0.5 * l2:
                continue
            F[f] = (a, d, c); F[g] = (d, b, c); n += 1
            for x in (a, b, c, d):                              # keep flips of one pass apart
                pass
            busy.update((f, g))
            for e in ((a, c), (c, a), (b, c), (c, b), (a, d), (d, a), (b, d), (d, b)):
                if e in he:
                    busy.add(he[e][0])
        total += n
        if n == 0:
            break
    return F, total


def pair(V, F):
    """Greedy triangle pairing by quad quality. Returns polygons (quads + left-over triangles)."""
    import trimesh
    m = trimesh.Trimesh(V, F, process=False)
    adj, sh = m.face_adjacency, m.face_adjacency_edges
    cand = []
    for (f, g), (a, b) in zip(adj, sh):
        tf = [int(x) for x in F[f]]; i = [k for k in range(3) if tf[k] not in (a, b)][0]
        tf = tf[i:] + tf[:i]                                   # apex, then the shared edge
        d = [int(x) for x in F[g] if x not in (a, b)][0]
        q = [tf[0], tf[1], d, tf[2]]; P = V[q]
        n = m.face_normals[f] @ m.face_normals[g]
        if n < 0.5:
            continue
        ang = []
        for k in range(4):
            u, w = P[k - 1] - P[k], P[(k + 1) % 4] - P[k]
            ang.append(np.degrees(np.arccos(np.clip(u @ w / (np.linalg.norm(u) * np.linalg.norm(w) + 1e-12), -1, 1))))
        if max(ang) > 160:
            continue
        cand.append((max(abs(np.array(ang) - 90)) + 60 * (1 - n), f, g, q))
    used = np.zeros(len(F), bool); polys = []
    import networkx as nx
    G = nx.Graph(); G.add_weighted_edges_from((f, g, 1000.0 - s) for s, f, g, q in cand)   # most pairs, best shape
    qq = {(min(f, g), max(f, g)): q for _, f, g, q in cand}
    for f, g in nx.max_weight_matching(G, maxcardinality=True):
        used[f] = used[g] = True; polys.append(qq[(min(f, g), max(f, g))])
    polys += [[int(x) for x in F[f]] for f in np.where(~used)[0]]
    return polys


def no_valence2(polys):
    """A corner shared by only two quads makes them share two edges, which Fusion rejects as a body.
    Split one of those quads back into two triangles (through that corner) until none is left."""
    polys = [list(p) for p in polys]; n = 0
    while True:
        cnt = {}
        for i, p in enumerate(polys):
            for v in p:
                cnt.setdefault(v, []).append(i)
        v2 = [(v, fs) for v, fs in cnt.items() if len(fs) == 2]
        if not v2:
            return polys, n
        done = set()
        for v, fs in v2:
            i = next((i for i in fs if len(polys[i]) == 4 and i not in done), None)
            if i is None or done & set(fs):
                continue
            p = polys[i]; k = p.index(v); p = p[k:] + p[:k]
            polys[i] = [p[0], p[1], p[2]]; polys.append([p[0], p[2], p[3]]); done.update(fs); n += 1
        if not done:
            raise SystemExit('cage has a corner with only two faces that cannot be repaired')


def catmull_clark(V, polys):
    """One Catmull-Clark step on a closed manifold polygon mesh -> all quads."""
    nv = len(V); fp = np.array([V[p].mean(0) for p in polys])
    ef = {}
    for fi, p in enumerate(polys):
        for k in range(len(p)):
            ef.setdefault((min(p[k], p[k - 1]), max(p[k], p[k - 1])), []).append(fi)
    eid = {e: nv + len(polys) + i for i, e in enumerate(ef)}
    ep = np.array([(V[a] + V[b] + fp[fs[0]] + fp[fs[-1]]) / 4 for (a, b), fs in ef.items()])
    Fs = np.zeros((nv, 3)); Rs = np.zeros((nv, 3)); n = np.zeros(nv)
    for fi, p in enumerate(polys):
        for v in p:
            Fs[v] += fp[fi]; n[v] += 1
    for (a, b) in ef:
        mid = (V[a] + V[b]) / 2; Rs[a] += mid; Rs[b] += mid
    n = n[:, None]; nvp = (Fs / n + 2 * Rs / n + (n - 3) * V) / n
    quads = []
    for fi, p in enumerate(polys):
        L = len(p)
        for k in range(L):
            a, b, c = p[k - 1], p[k], p[(k + 1) % L]
            quads.append([b, eid[(min(b, c), max(b, c))], nv + fi, eid[(min(a, b), max(a, b))]])
    return np.vstack([nvp, fp, ep]), np.array(quads)


class Net:
    """Bicubic Bezier patch per quad of a closed all-quad cage (ACC geometry patches)."""
    def __init__(self, Q):
        self.Q = Q = np.asarray(Q); nv = Q.max() + 1
        self.val = np.bincount(Q.ravel(), minlength=nv).astype(float)
        self.he = {}                                            # directed edge (a, b) -> (face, corner of a)
        for f, q in enumerate(Q):
            for k in range(4):
                self.he[(int(q[k]), int(q[(k + 1) % 4]))] = (f, k)
        self.twin = np.array([[self.he[(int(q[(k + 1) % 4]), int(q[k]))] for k in range(4)] for q in Q])  # (F,4,2)

    def patches(self, V):
        Q, n = self.Q, self.val
        I = np.zeros((len(Q), 4, 3))
        for k in range(4):
            v0, v1, v2, v3 = Q[:, k], Q[:, (k + 1) % 4], Q[:, (k + 2) % 4], Q[:, (k + 3) % 4]
            nn = n[v0][:, None]
            I[:, k] = (nn * V[v0] + 2 * V[v1] + 2 * V[v3] + V[v2]) / (nn + 5)
        C = np.zeros((len(V), 3)); np.add.at(C, Q.ravel(), I.reshape(-1, 3)); C /= n[:, None]
        # edge point near corner k on edge k->k+1: mean of this face's interior at k and the twin face's interior at k
        tw = self.twin                                          # twin half-edge starts at vertex k+1 in the other face
        E_out = np.zeros((len(Q), 4, 3)); E_in = np.zeros((len(Q), 4, 3))
        for k in range(4):
            g, j = tw[:, k, 0], tw[:, k, 1]                     # other face; its corner j is our vertex k+1
            E_out[:, k] = (I[:, k] + I[g, (j + 1) % 4]) / 2     # near vertex k
            E_in[:, k] = (I[:, (k + 1) % 4] + I[g, j]) / 2      # near vertex k+1
        P = np.zeros((len(Q), 4, 4, 3))                         # P[f, i(u), j(v)]
        P[:, 0, 0], P[:, 3, 0], P[:, 3, 3], P[:, 0, 3] = C[Q[:, 0]], C[Q[:, 1]], C[Q[:, 2]], C[Q[:, 3]]
        P[:, 1, 0], P[:, 2, 0] = E_out[:, 0], E_in[:, 0]
        P[:, 3, 1], P[:, 3, 2] = E_out[:, 1], E_in[:, 1]
        P[:, 2, 3], P[:, 1, 3] = E_out[:, 2], E_in[:, 2]
        P[:, 0, 2], P[:, 0, 1] = E_out[:, 3], E_in[:, 3]
        P[:, 1, 1], P[:, 2, 1], P[:, 2, 2], P[:, 1, 2] = I[:, 0], I[:, 1], I[:, 2], I[:, 3]
        return P, C


def bern(t):
    t = np.asarray(t, float)
    return np.stack([(1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3], -1)


def dbern(t):
    t = np.asarray(t, float)
    return np.stack([-3 * (1 - t) ** 2, 3 * (1 - t) ** 2 - 6 * t * (1 - t), 6 * t * (1 - t) - 3 * t * t, 3 * t * t], -1)


def ev(P, u, v):
    return np.einsum('i,j,fijk->fk', bern(u), bern(v), P)


def normal(P, u, v):
    du = np.einsum('i,j,fijk->fk', dbern(u), bern(v), P); dv = np.einsum('i,j,fijk->fk', bern(u), dbern(v), P)
    n = np.cross(du, dv); return n / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-12)


def closest(m, X):
    import trimesh
    out = np.zeros_like(X); d = np.zeros(len(X))
    for i in range(0, len(X), 800):
        c, dd, _ = trimesh.proximity.closest_point(m, X[i:i + 800]); out[i:i + 800] = c; d[i:i + 800] = dd
    return out, d


def rebuild(mesh, pitch):
    """Clean base surface: fill the mesh into a voxel grid and wrap a new skin around it (marching cubes).
    Scan defects (zero-area triangles, folded-over flaps) cannot survive this; detail finer than the pitch is lost
    here but the fit step pulls the patches back onto the ORIGINAL mesh afterwards."""
    import trimesh
    from scipy.ndimage import gaussian_filter
    from skimage.measure import marching_cubes
    vg = mesh.voxelized(pitch).fill()
    vol = gaussian_filter(np.pad(vg.matrix.astype(np.float32), 3), 0.8)
    v, f, _, _ = marching_cubes(vol, 0.5)
    v = trimesh.transform_points((v - 3), vg.transform)
    r = trimesh.Trimesh(v, f, process=True)
    r = max(r.split(only_watertight=False), key=lambda s: len(s.faces))
    trimesh.repair.fix_normals(r)
    if r.volume < 0:
        r.invert()
    return r


def creased(P, n=5, lim=75.0):
    """Per patch: biggest turn of the surface normal between neighbouring sample points (degrees). A patch that just
    wraps a rounded rim turns gradually; a patch that folds back on itself (cusp) jumps. True = folded."""
    g = np.linspace(0.04, 0.96, n); N = np.stack([np.stack([normal(P, u, v) for v in g], 1) for u in g], 1)   # F,n,n,3
    a1 = (N[:, 1:] * N[:, :-1]).sum(-1).min((1, 2)); a2 = (N[:, :, 1:] * N[:, :, :-1]).sum(-1).min((1, 2))
    turn = np.degrees(np.arccos(np.clip(np.minimum(a1, a2), -1, 1)))
    return turn > lim, turn


def relax(net, Q, V, rounds=14):
    """Unfold: average the cage points of folded patches with their neighbours until no patch folds."""
    nb = [set() for _ in V]
    for q in Q:
        for k in range(4):
            nb[q[k]].add(q[(k + 1) % 4]); nb[q[(k + 1) % 4]].add(q[k])
    hist = []
    for _ in range(rounds):
        bad = creased(net.patches(V)[0])[0]; hist.append(int(bad.sum()))
        if not bad.any():
            break
        vs = np.unique(Q[bad]); V = V.copy()
        if len(hist) > 1 and hist[-1] >= hist[-2]:              # stuck: also move the ring around them
            vs = np.unique(np.concatenate([vs] + [list(nb[v]) for v in vs]))
        V[vs] = np.array([0.5 * V[v] + 0.5 * V[list(nb[v])].mean(0) for v in vs])
    return V, hist


def run(mesh, tris=1500, fit=4, cc=True, pitch=0.0):
    import trimesh
    from mts_reduce import reduce
    src = rebuild(mesh, pitch) if pitch > 0 else mesh
    r, info = reduce(src, tris)
    if pitch > 0:
        info['rebuilt_pitch_mm'] = pitch; info['rebuilt_tris'] = len(src.faces); info['genus_in_out'] = [
            int(1 - mesh.euler_number / 2), int(1 - src.euler_number / 2)]
    if not r.is_watertight or len(r.split(only_watertight=False)) != 1:
        raise SystemExit('reduced mesh is not one closed shell: ' + json.dumps(info))
    V, F_, nsl = clean_slivers(np.asarray(r.vertices, float), np.asarray(r.faces))
    c_ = trimesh.Trimesh(V, F_, process=False)
    if not c_.is_watertight:
        raise SystemExit('cage is not closed after sliver cleanup')
    info['slivers_fixed'] = nsl; info['cage_min_angle_deg'] = round(float(np.degrees(c_.face_angles.min())), 1)
    F_, nflip = regularize(V, F_); polys, info['valence2_fixed'] = no_valence2(pair(V, F_))
    nq = sum(len(p) == 4 for p in polys)
    if cc or nq != len(polys):
        V, Q = catmull_clark(V, polys)
    else:
        Q = np.array(polys)
    net = Net(Q)
    for _ in range(fit):                                        # pull the patch corners onto the original mesh
        P, C = net.patches(V)
        vn = np.zeros_like(V)                                   # move along the surface normal only: sideways
        for k in range(4):                                      # sliding tangles small patches
            np.add.at(vn, Q[:, k], np.cross(C[Q[:, (k + 1) % 4]] - C[Q[:, k]], C[Q[:, k - 1]] - C[Q[:, k]]))
        vn /= np.linalg.norm(vn, axis=1, keepdims=True) + 1e-12
        D = closest(mesh, C)[0] - C
        V = V + (D * vn).sum(1, keepdims=True) * vn
    V, info['unfold_rounds'] = relax(net, Q, V)
    P, C = net.patches(V)
    g = np.linspace(0, 1, 5); X = np.vstack([ev(P, u, v) for u in g for v in g])
    d = closest(mesh, X)[1]
    # kink across each shared edge, at its midpoint
    kink = np.zeros((len(Q), 4)); uv = [(0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5)]
    N = [normal(P, *uv[k]) for k in range(4)]
    for k in range(4):
        g_, j = net.twin[:, k, 0], net.twin[:, k, 1]
        n2 = np.zeros((len(Q), 3))
        for jj in range(4):
            s = j == jj; n2[s] = N[jj][g_[s]]
        kink[:, k] = np.degrees(np.arccos(np.clip((N[k] * n2).sum(1), -1, 1)))
    # volume from a 4x4 triangulation of every patch
    gg = np.linspace(0, 1, 5); G = np.stack([np.stack([ev(P, u, v) for v in gg], 1) for u in gg], 1)   # F,5,5,3
    a, b, c_, d_ = G[:, :-1, :-1], G[:, 1:, :-1], G[:, 1:, 1:], G[:, :-1, 1:]
    vol = (np.einsum('...k,...k', a, np.cross(b, c_)).sum() + np.einsum('...k,...k', a, np.cross(c_, d_)).sum()) / 6
    Nc = normal(P, .5, .5); fold = np.min([(normal(P, u, v) * Nc).sum(1) for u, v in ((0, 0), (1, 0), (1, 1), (0, 1))], 0)
    cr, turn = creased(P); info['folded_patches'] = int(cr.sum()); info['max_turn_in_patch_deg'] = round(float(turn.max()), 1)
    info['corner_vs_centre_over_90'] = int((fold < 0).sum())
    Xc = ev(P, .5, .5); tid = np.concatenate([trimesh.proximity.closest_point(mesh, Xc[i:i + 800])[2] for i in range(0, len(Xc), 800)])
    info['patches_facing_wrong_way'] = int(((Nc * mesh.face_normals[tid]).sum(1) < 0).sum())   # vs the original mesh
    rep = dict(info, flips=nflip, max_valence=int(net.val.max()), cage_quads_paired=nq, cage_tris_left=len(polys) - nq, patches=len(Q),
               regular_corners_pct=round(100 * float((net.val == 4).mean()), 1),
               dev_mean_mm=round(float(d.mean()), 3), dev_p99_mm=round(float(np.percentile(d, 99)), 3),
               dev_max_mm=round(float(d.max()), 3), kink_p50_deg=round(float(np.median(kink)), 2),
               kink_p99_deg=round(float(np.percentile(kink, 99)), 2), kink_max_deg=round(float(kink.max()), 2),
               vol_mm3=round(float(vol), 1), mesh_vol_mm3=round(float(mesh.volume), 1),
               vol_pct_vs_mesh=round(100 * float(vol / mesh.volume - 1), 3))
    return {'V': C.tolist(), 'quads': Q.tolist(), 'patches': np.round(P, 6).tolist(), 'report': rep}


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('mesh'); ap.add_argument('-o', required=True)
    ap.add_argument('--tris', type=int, default=1500); ap.add_argument('--fit', type=int, default=4)
    ap.add_argument('--no-cc', action='store_true'); ap.add_argument('--rebuild', type=float, default=0.0)
    a = ap.parse_args()
    from mts_facets import load_any
    o = run(load_any(a.mesh), a.tris, a.fit, not a.no_cc, a.rebuild)
    json.dump(o, open(a.o, 'w')); print(json.dumps(o['report']))
