"""Faceted tapered bores / free-standing cones -> true cone faces (NM Mesh to Solid).  Runs after mts_cone.py.

mts_cone.py only finds cones that touch a coaxial cylinder and end on two circles.  This step fits a cone to any connected
group of planar facets (axis, apex and half angle from the facet normals and corners; an existing coaxial cylinder or a
square end plane sharpens the axis) and accepts any boundary that can be described exactly:
  * neighbour = plane square to the axis        -> circle arc
  * neighbour = any other plane                  -> conic (plane x cone), stored as an interpolating cubic B-spline
  * neighbour = recognised cylinder face         -> cone x cylinder curve (quadratic per ruling), cubic B-spline
  * neighbour = cone face on the same axis       -> circle arc
  * neighbour = cone face on another axis        -> cone x cone curve (quadratic per ruling), cubic B-spline
  * edge along a ruling                          -> straight line
Runs of old edges against the same neighbour become one edge; the neighbour's loop gets the same new edges (opposite
direction).  Full rings are split into sectors with straight seams along rulings.  A group is refused (kept faceted,
body untouched) if a corner would move more than MOVE or a neighbouring face would be left more than OFF off a corner.

Edge curves in C:  [x,y,z] = arc midpoint,  {'ell': ..} (mts_cyl),  {'spl': {'cp': [[x,y,z]..], 'kn': [..], 'deg': 3}}.

  python mts_taper.py body_cone.json -o body_taper.json
"""
import sys, json, math, argparse, copy
from collections import defaultdict, Counter
import numpy as np
from scipy.optimize import least_squares
from scipy.interpolate import make_interp_spline, CubicSpline

OFF2 = 0.03                                # mm: neighbour limit in the second, looser pass
TOL, MOVE, OFF = 0.03, 0.10, 0.02          # mm: fit of corners to the cone / largest corner move / corner off a neighbour
OFF_STRICT = OFF
REFUSED = {}                               # refusal line -> corners of that group (for mts_torus)
MINF, MINSWEEP, MINLEN = 12, 60.0, 0.25    # facets / degrees about the axis / mm along the cone: smaller groups are left alone
LINE, ARC, SPL = 1e-6, 2e-6, 2e-6          # mm: chord good enough as a line / 3-point arc good enough / spline vs exact curve
CLR = 0.02                                 # mm: a seam may not land closer than this to an existing corner (unless on it)
SECTOR = 170.0                             # degrees: largest cone face
HINTS = []                                 # round walls mts_cyl.py left faceted: [{'o','a','r'}] (J['cyl_hints'])
MAXHINT = 60                               # more refused round walls than this are noise (organic shape): skip them
EASE2 = 0.02                               # mm: the same in the second, looser pass
EASE = 0.01                                # mm: a kept spline edge is eased onto an end that moves up to this far
CYL = True                                 # also take straight (cylinder) walls that mts_cyl.py had to leave: fillets meeting at a corner
MINF_AX, MINSWEEP_AX = 8, 15.0             # the same limits when the axis is that of a recognised cylinder / cone face


def ease_spline(s, at_start, dv):
    """Control points of spline s with one end moved by dv and the move fading out linearly to the other end."""
    cp = np.array(s['cp'], float); kn = np.array(s['kn'], float); d = int(s.get('deg', 3)); n = len(cp)
    g = np.array([kn[k + 1:k + d + 1].mean() for k in range(n)]); g = (g - kn[0]) / (kn[-1] - kn[0])
    w = (1 - g) if at_start else g
    return [[round(float(c), 9) for c in p] for p in cp + np.outer(w, dv)]


class Refuse(Exception):
    pass


def frame(a):
    t = np.array([1.0, 0, 0]) if abs(a[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(a, t); u /= np.linalg.norm(u)
    return u, np.cross(a, u)


def ends(E, e, o):
    i, j = E[e]
    return (j, i) if o else (i, j)


class Cone:
    """rho = A + B t about the axis (o, a); sg = +1 if the solid is inside (normals point away from the axis)."""
    def __init__(s, o, a, A, B, sg):
        s.a = a / np.linalg.norm(a); s.o = o - (o @ s.a) * s.a; s.A = A + B * (o @ s.a); s.B = B; s.sg = sg
        s.u, s.v = frame(s.a); s.cs = 1 / math.sqrt(1 + B * B); s.q = -sg * B * s.cs

    def coords(s, P):
        d = np.atleast_2d(P) - s.o; x = d @ s.u; y = d @ s.v
        return d @ s.a, np.hypot(x, y), np.arctan2(y, x)

    def res(s, P):
        t, rho, _ = s.coords(P)
        return (rho - s.A - s.B * t) * s.cs

    def X(s, phi, t):
        return s.o + t * s.a + (s.A + s.B * t) * (math.cos(phi) * s.u + math.sin(phi) * s.v)

    def ruling(s, phi):
        e = math.cos(phi) * s.u + math.sin(phi) * s.v
        return s.o + s.A * e, s.a + s.B * e


def fit(P, Nn, K, free):
    """Least-squares cone through corners P with facet normals Nn, starting at K. free = (axis, position)."""
    a0, o0, u, v, sg = K.a, K.o, K.u, K.v, K.sg
    idx = ([0, 1] if free[0] else []) + ([2, 3] if free[1] else []) + [4, 5]

    def unpack(x):
        f = np.zeros(6); f[idx] = x
        a = a0 + f[0] * u + f[1] * v; a /= np.linalg.norm(a)
        return a, o0 + f[2] * u + f[3] * v, f[4], f[5]

    def res(x):
        a, o, A, B = unpack(x); d = P - o; t = d @ a; rho = np.linalg.norm(d - np.outer(t, a), axis=1)
        c = 1 / math.sqrt(1 + B * B)
        return np.concatenate([(rho - A - B * t) * c, 0.3 * (Nn @ a + sg * B * c)])
    x0 = np.zeros(6); x0[4], x0[5] = K.A, K.B
    r = least_squares(res, x0[idx], x_scale=np.array([0.01, 0.01, 0.1, 0.1, 1, 0.1])[idx])
    a, o, A, B = unpack(r.x)
    return Cone(o, a, A, B, sg)


class Body:
    def __init__(s, b):
        s.b = b; s.V = np.array(b['V'], float); s.E = [tuple(e) for e in b['E']]; s.F = b['F']
        s.ef = defaultdict(list)
        for fi, f in enumerate(s.F):
            for L in f['loops']:
                for e, _ in L:
                    s.ef[e].append(fi)
        s.N = np.array([f['n'] for f in s.F], float)
        s.inc = defaultdict(set)
        for e, (i, j) in enumerate(s.E):
            if e in s.ef:
                s.inc[i].add(e); s.inc[j].add(e)
        s._fv = {}

    def flat(s, fi):
        f = s.F[fi]
        return 'cyl' not in f and 'cone' not in f and len(f['loops']) == 1

    def fv(s, fi):
        if fi not in s._fv:
            s._fv[fi] = sorted({x for L in s.F[fi]['loops'] for e, _ in L for x in s.E[e]})
        return s._fv[fi]

    def sres(s, g, P):
        """Distance of point P from the surface of face g."""
        f = s.F[g]
        if 'cyl' in f:
            c = f['cyl']; ca = np.array(c['a']); d = P - np.array(c['o']); d = d - (d @ ca) * ca
            return float(np.linalg.norm(d) - c['r'])
        if 'cone' in f:
            k = f['cone']; ka = np.array(k['a']); d = P - np.array(k['o']); t = d @ ka
            return float((np.linalg.norm(d - t * ka) - k['r'] - math.tan(k['half']) * t) * math.cos(k['half']))
        return float((P - np.array(f['o'])) @ s.N[g])


# ---------------------------------------------------------------- finding the groups
def seed_fit(B, s):
    """Local cone estimate around facet s from the facet normals, refined on the corners. None if not cone-like."""
    F, N = B.F, B.N
    patch = [s]; seen = {s}; q = [s]
    while q and len(patch) < 40:
        f = q.pop(0)
        for e, _ in F[f]['loops'][0]:
            for g in B.ef[e]:
                if g not in seen and B.flat(g) and N[g] @ N[f] > 0.75:
                    seen.add(g); patch.append(g); q.append(g)
    if len(patch) < 6:
        return None
    Nn = N[patch]; m = Nn.mean(0)
    _, sv, Vt = np.linalg.svd(Nn - m); sv = sv / math.sqrt(len(patch))
    a = Vt[2]; c = float(m @ a)
    if sv[2] > 0.006 or sv[1] < 0.01 or sv[2] > 0.3 * sv[1] or not (0.0 if CYL else 0.008) <= abs(c) < 0.985:
        return None
    u, v = frame(a)
    cen = np.array([B.V[B.fv(g)].mean(0) for g in patch])
    # every facet normal line crosses the axis: least-squares point in the plane square to a
    c2 = np.c_[cen @ u, cen @ v]; n2 = np.c_[Nn @ u, Nn @ v]; n2 /= np.linalg.norm(n2, axis=1)[:, None]
    M = np.c_[-n2[:, 1], n2[:, 0]]; rhs = (M * c2).sum(1)
    p2 = np.linalg.lstsq(M, rhs, rcond=None)[0]
    o = p2[0] * u + p2[1] * v
    rad = c2 - p2; rn = np.linalg.norm(rad, axis=1)
    if rn.min() < 1e-6:
        return None
    sg = float(np.sign(((rad / rn[:, None]) * n2).sum(1).mean()))
    if sg == 0:
        return None
    Bs = -c / (sg * math.sqrt(1 - c * c))
    P = B.V[sorted({x for g in patch for x in B.fv(g)})]
    d = P - o; t = d @ a; rho = np.linalg.norm(d - np.outer(t, a), axis=1)
    K = Cone(o, a, float(np.mean(rho - Bs * t)), Bs, sg)
    K = fit(P, Nn, K, (True, True))
    if abs(K.q) < 0.008:                                      # a straight wall: a cylinder, exactly
        if not CYL:
            return None
        K = straight(P, K)
    if np.abs(K.res(P)).max() > TOL or not abs(K.q) < 0.985:
        return None
    return K


def straight(P, K):
    d = P - K.o; t = d @ K.a; rho = np.linalg.norm(d - np.outer(t, K.a), axis=1)
    return Cone(K.o, K.a, float(rho.mean()), 0.0, K.sg)


def _garr(B):
    """Per body, once: the corners, edge middles and centres of all flat facets as arrays (grow tests them all at once)."""
    ga = getattr(B, '_ga', None)
    if ga is None:
        F, V, E = B.F, B.V, B.E
        ids = [g for g in range(len(F)) if B.flat(g)]
        vi, vf, mp, mf = [], [], [], []
        for g in ids:
            vs = B.fv(g); vi += vs; vf.append(len(vs))
            L = F[g]['loops'][0]; mp += [(V[E[e][0]] + V[E[e][1]]) / 2 for e, _ in L]; mf.append(len(L))
        vf = np.array(vf, int); mf = np.array(mf, int); ids = np.array(ids, int)
        PV = V[vi] if len(vi) else np.zeros((0, 3)); vst = np.r_[0, np.cumsum(vf)[:-1]].astype(int)
        mst = np.r_[0, np.cumsum(mf)[:-1]].astype(int)
        ga = B._ga = {'ids': ids, 'PV': PV, 'vst': vst, 'vf': vf, 'MP': np.array(mp).reshape(-1, 3), 'mst': mst,
                      'C': np.add.reduceat(PV, vst) / vf[:, None] if len(ids) else np.zeros((0, 3)), 'N': B.N[ids],
                      'pos': {int(g): k for k, g in enumerate(ids)}}
    return ga


def grow(B, s, K, tol=TOL):
    """Facets connected to s that lie on cone K (corners within tol, no wide flat land, normal as the cone's)."""
    F = B.F; ga = _garr(B)
    if s not in ga['pos']:
        return set()
    N, vst = ga['N'], ga['vst']
    m = np.abs(N @ K.a - K.q) <= 0.03
    d = ga['PV'] - K.o; t = d @ K.a; x = d @ K.u; y = d @ K.v; rho = np.hypot(x, y); phi = np.arctan2(y, x)
    m &= np.maximum.reduceat(np.abs(rho - K.A - K.B * t), vst) * K.cs <= tol
    m &= np.minimum.reduceat(rho, vst) >= 1e-3
    if not m[ga['pos'][s]]:
        return set()
    d = ga['MP'] - K.o                                         # wide flat land, not a cone facet
    rm = np.abs(np.hypot(d @ K.u, d @ K.v) - K.A - K.B * (d @ K.a)) * K.cs
    m &= np.maximum.reduceat(rm, ga['mst']) <= 0.08 + 0.01 * np.maximum.reduceat(rho, vst)
    d = ga['C'] - K.o; pc = np.arctan2(d @ K.v, d @ K.u)
    dp = phi - np.repeat(pc, ga['vf']); span = np.maximum.reduceat(np.abs((dp + math.pi) % (2 * math.pi) - math.pi), vst)
    nid = K.sg * (np.outer(np.cos(pc), K.u) + np.outer(np.sin(pc), K.v) - K.B * K.a) * K.cs   # cone normal at the centre
    m &= (N * nid).sum(1) > np.cos(np.minimum(span, math.radians(40)) + math.radians(5))
    if not m[ga['pos'][s]]:
        return set()
    okf = set(ga['ids'][m].tolist())
    G = {s}; st = [s]
    while st:
        f = st.pop()
        for e, _ in F[f]['loops'][0]:
            for g in B.ef[e]:
                if g not in G and g in okf:
                    G.add(g); st.append(g)
    return G


def known_axes(B):
    """Axes of the recognised cylinder / cone faces: [(a, o with o.a = 0, label)]."""
    out = {}
    for f in B.F:
        k = f.get('cyl') or f.get('cone')
        if k:
            a = np.array(k['a'], float); a = a * np.sign(a[np.argmax(np.abs(a))]); o = np.array(k['o'], float); o = o - (o @ a) * a
            out.setdefault((tuple(np.round(a, 4)), tuple(np.round(o, 3))), (a, o, '%s r %.3f' % ('cylinder' if 'cyl' in f else 'cone', k['r'])))
    for k in HINTS:
        a = np.array(k['a'], float); o = np.array(k['o'], float)
        out.setdefault((tuple(np.round(a, 4)), tuple(np.round(o, 3))), (a, o, 'round wall r %.3f' % k['r']))
    return list(out.values())


def axis_seed(B, s, axes):
    """Cone through facet s about one of the known axes (chamfer / draft bands that run on round several centres
    have no usable local fit).  Returns (cone, label) for the axis that collects the most facets, or None."""
    n = B.N[s]; P = B.V[B.fv(s)]; cen = P.mean(0); best = None
    for a, o, lab in axes:
        c = float(n @ a)
        if not (0.0 if CYL else 0.008) <= abs(c) < 0.985:
            continue
        if abs(c) < 0.008:
            c = 0.0
        d = cen - o; rad = d - (d @ a) * a; rr = np.linalg.norm(rad)
        if rr < 0.05 or abs(n @ np.cross(a, rad / rr)) > 0.03:
            continue
        sg = float(np.sign(n @ rad))
        if sg == 0:
            continue
        Bs = -c / (sg * math.sqrt(1 - c * c)) if c else 0.0; dd = P - o; t = dd @ a; rho = np.linalg.norm(dd - np.outer(t, a), axis=1)
        K = Cone(o, a, float(np.mean(rho - Bs * t)), Bs, sg)
        if np.abs(K.res(P)).max() > TOL:
            continue
        G = grow(B, s, K)
        if len(G) >= (3 if Bs == 0.0 else 4) and (best is None or len(G) > len(best[2])):
            best = (K, lab, G)
    return best and best[:2]


def fillet_row(B, G, K):
    """True if the group is one row of a faceted fillet / ball about its axis: a neighbouring facet is a band of
    another slope about the same axis.  Those rows belong to mts_torus.py, not here."""
    for g in {h for q in G for e, _ in B.F[q]['loops'][0] for h in B.ef[e]} - G:
        if not B.flat(g):
            continue
        n = B.N[g]; c = float(n @ K.a)
        if not 0.008 < abs(c) < 0.9995 or abs(c - K.q) < 0.03:
            continue
        P = B.V[B.fv(g)]; t, rho, phi = K.coords(P); pc = math.atan2(np.sin(phi).mean(), np.cos(phi).mean())
        if rho.min() < 1e-3 or max(abs(math.remainder(p - pc, 2 * math.pi)) for p in phi) > 0.5:
            continue
        if abs(n @ (-math.sin(pc) * K.u + math.cos(pc) * K.v)) < 0.03:
            return True
    return False


def gverts(B, G):
    return sorted({x for g in G for x in B.fv(g)})


def find(B, done):
    """Yield (group, cone) for every cone-like group of facets not yet looked at."""
    F = B.F; found = []; axes = known_axes(B)
    for s in range(len(F)):
        if s in done or not B.flat(s):
            continue
        K = seed_fit(B, s); known = None
        if K is None:
            ks = axis_seed(B, s, axes)
            if ks is None:
                continue
            K, known = ks
        G = grow(B, s, K)
        for _ in range(6):                                    # refit on the whole group until it stops changing
            if len(G) < (3 if K.B == 0.0 else 4):
                break
            K2 = fit(B.V[gverts(B, G)], B.N[sorted(G)], K, (known is None, known is None))
            if K.B == 0.0 or abs(K2.q) < 0.008:
                K2 = straight(B.V[gverts(B, G)], K2)
            G2 = grow(B, s, K2)
            if not G2:
                break
            K = K2
            if G2 == G:
                break
            G = G2
        if len(G) < (3 if K.B == 0.0 else 4):
            continue
        done.add(s)
        if len(G) < (MINF if known is None else 3 if K.B == 0.0 else MINF_AX) or any(len(G & g0) > 0.5 * len(G) for g0 in found):
            continue
        if known is not None:                                 # quietly skip fillet rows and slivers of a few degrees
            ph = np.sort(K.coords(B.V[gverts(B, G)])[2])
            if 360 - math.degrees(float(np.diff(np.r_[ph, ph[0] + 2 * math.pi]).max())) < MINSWEEP_AX or (K.B != 0.0 and fillet_row(B, G, K)):
                continue
        done |= G; found.append(G)
        if known is not None:
            if K.B != 0.0 and len(G) >= MINF_AX:              # a drafted blend sits beside its cylinder, not on its axis
                P = B.V[gverts(B, G)]; K3 = fit(P, B.N[sorted(G)], K, (False, True)); r0 = float(np.abs(K.res(P)).max())
                sh = float(np.linalg.norm(K3.o - K.o))
                if 0.02 < sh < 2.0 and np.abs(K3.res(P)).max() < 0.5 * r0:
                    G3 = grow(B, s, K3)
                    if len(G3) >= len(G):
                        K, G = K3, G3; done |= G; found[-1] = G; known += ' moved %.2f mm sideways' % sh
            yield G, K, 'axis of ' + known
            continue
        # sharpen the axis: a recognised cylinder on the same axis, else a square end plane
        P = B.V[gverts(B, G)]; Nn = B.N[sorted(G)]; r0 = float(np.abs(K.res(P)).max()); lim = min(TOL, max(2 * r0, r0 + 0.003))
        t, _, _ = K.coords(P); om = K.o + float(t.mean()) * K.a; snap = None; best = 0.2
        for f in F:
            if 'cyl' in f:
                ca = np.array(f['cyl']['a']); d = om - np.array(f['cyl']['o']); off = np.linalg.norm(d - (d @ ca) * ca)
                if abs(ca @ K.a) > math.cos(math.radians(2)) and off < best:
                    best = off; co = np.array(f['cyl']['o'])
                    snap = (ca * np.sign(ca @ K.a), co + ((om - co) @ ca) * ca, (False, False), 'cylinder r %.3f' % f['cyl']['r'])
        if snap is None:
            ar = 0.0
            for g in {h for q in G for e, _ in F[q]['loops'][0] for h in B.ef[e]} - G:
                f = F[g]
                if 'cyl' not in f and 'cone' not in f and abs(B.N[g] @ K.a) > 0.9995 and f.get('area', 0) >= ar:
                    ar = f.get('area', 0); snap = (B.N[g] * np.sign(B.N[g] @ K.a), K.o, (False, True), 'end plane')
        how = 'fitted axis'
        if snap is not None:
            K3 = Cone(snap[1], snap[0], K.A - K.B * 0, K.B, K.sg)
            d = P - K3.o; tt = d @ K3.a; rho = np.linalg.norm(d - np.outer(tt, K3.a), axis=1)
            K3 = Cone(K3.o, K3.a, float(np.mean(rho - K.B * tt)), K.B, K.sg)
            K3 = fit(P, Nn, K3, snap[2])
            if K.B == 0.0:
                K3 = straight(P, K3)
            if np.abs(K3.res(P)).max() <= lim:
                G3 = grow(B, s, K3)
                if len(G3) >= len(G):
                    K, G, how = K3, G3, 'axis from ' + snap[3]; done |= G; found[-1] = G
        yield G, K, how


# ---------------------------------------------------------------- one group -> cone faces
def convert(B, G, K, how):
    """Returns (new body dict, log line). Raises Refuse(reason) if the group must stay faceted."""
    V, E, F = B.V, B.E, B.F
    cnt = Counter(e for g in G for e, _ in F[g]['loops'][0])
    bd = {e for e, c in cnt.items() if c == 1}; inner = set(cnt) - bd
    nb = {}
    for e in bd:
        g = [x for x in B.ef[e] if x not in G]
        if len(g) != 1:
            raise Refuse('open edge')
        nb[e] = g[0]
    allv = gverts(B, G); t_, rho_, phi_ = K.coords(V[allv])
    T = dict(zip(allv, map(float, t_))); PH = dict(zip(allv, map(float, phi_)))
    if min(K.A + K.B * t_.min(), K.A + K.B * t_.max()) < 0.05:
        raise Refuse('pointed cone (runs into its apex)')

    def coax(g):                                              # neighbour cone on the same axis -> (A2, B2) in our t
        k = F[g]['cone']; ka = np.array(k['a']); ko = np.array(k['o']); d = ko - K.o
        if abs(ka @ K.a) < 1 - 1e-9 or np.linalg.norm(d - (d @ K.a) * K.a) > 1e-4:
            return None
        s = float(np.sign(ka @ K.a)); B2 = math.tan(k['half']) * s
        return k['r'] - B2 * float(d @ K.a), B2

    def hit(g, phi, tg):
        """t along the ruling at angle phi where it meets the surface of face g (root nearest tg), or None."""
        p0, d = K.ruling(phi); f = F[g]
        if 'cyl' in f:
            c = f['cyl']; ca = np.array(c['a']); w = p0 - np.array(c['o']); w = w - (w @ ca) * ca; dd = d - (d @ ca) * ca
            qa = dd @ dd; qb = 2 * (w @ dd); qc = w @ w - c['r'] ** 2
            if qa < 1e-12:
                return None
            disc = qb * qb - 4 * qa * qc
            if disc < 0:
                return None
            sq = math.sqrt(disc)
            return min(((-qb - sq) / (2 * qa), (-qb + sq) / (2 * qa)), key=lambda x: abs(x - tg))
        if 'cone' in f:
            cx = coax(g)
            if cx is not None:
                A2, B2 = cx
                return None if abs(K.B - B2) < 1e-9 else (A2 - K.A) / (K.B - B2)
            k = f['cone']; ka = np.array(k['a']); w = p0 - np.array(k['o']); B2 = math.tan(k['half'])   # cone on another axis:
            s0 = w @ ka; ds = d @ ka; w = w - s0 * ka; dd = d - ds * ka; r0 = k['r'] + B2 * s0; dr = B2 * ds   # |w + t dd| = r0 + t dr
            qa = dd @ dd - dr * dr; qb = 2 * (w @ dd - r0 * dr); qc = w @ w - r0 * r0
            if abs(qa) < 1e-12:
                rt = [-qc / qb] if abs(qb) > 1e-12 else []
            else:
                disc = qb * qb - 4 * qa * qc
                if disc < 0:
                    return None
                sq = math.sqrt(disc); rt = [(-qb - sq) / (2 * qa), (-qb + sq) / (2 * qa)]
            rt = [x for x in rt if r0 + x * dr > 0]             # the real half of the other cone only
            return min(rt, key=lambda x: abs(x - tg)) if rt else None
        n = B.N[g]; den = d @ n
        if abs(den) < 1e-6:
            return None
        return float(-((p0 - np.array(f['o'])) @ n) / den)

    # directed boundary (the way the cone facets walk it) -> closed loops
    nxt = {}
    for g in G:
        for e, oo in F[g]['loops'][0]:
            if e in bd:
                p, q = ends(E, e, oo)
                if p in nxt:
                    raise Refuse('boundary touches itself')
                nxt[p] = (e, q)
    loops = []; seen = set()
    for p0 in sorted(nxt):
        if p0 in seen:
            continue
        cyc = []; p = p0
        while p not in seen:
            seen.add(p)
            if p not in nxt:
                raise Refuse('boundary not closed')
            e, q = nxt[p]; cyc.append((e, p, q)); p = q
        if p != p0:
            raise Refuse('boundary not closed')
        loops.append(cyc)
    unw = []; wind = []
    for cyc in loops:
        ph = [PH[cyc[0][1]]]
        for e, p, q in cyc:
            ph.append(ph[-1] + math.remainder(PH[q] - PH[p], 2 * math.pi))
        unw.append(ph); wind.append(int(round((ph[-1] - ph[0]) / (2 * math.pi))))
    ring = len(loops) == 2 and sorted(wind) == [-1, 1]
    if not ring and not (len(loops) == 1 and wind[0] == 0):
        raise Refuse('%d boundary loops winding %s about the axis (holes / apex not handled)' % (len(loops), wind))

    # kept corners: where another edge arrives or the neighbour changes
    def is_hard(cyc, i):
        e1 = cyc[i - 1][0]; e0 = cyc[i][0]; x = cyc[i][1]
        return bool(B.inc[x] - inner - {e0, e1}) or nb[e0] != nb[e1]
    hard = [[is_hard(cyc, i) for i in range(len(cyc))] for cyc in loops]
    for li, cyc in enumerate(loops):
        if not ring and not any(hard[li]):
            hard[li][0] = True
        hs = [i for i, h in enumerate(hard[li]) if h]
        n = len(cyc)
        for a_, b_ in zip(hs, hs[1:] + [hs[0] + n] if hs else []):   # a run must go one way round the axis
            d = np.diff([unw[li][i % n] + (unw[li][n] - unw[li][0]) * (i // n) for i in range(a_, b_ + 1)])
            if b_ - a_ > 1 and not (np.all(d > 1e-9) or np.all(d < -1e-9)):
                for i in range(a_ + 1, b_):
                    hard[li][i % n] = True
        if not hs and ring:
            d = np.diff(unw[li])
            if not (np.all(d > 1e-9) or np.all(d < -1e-9)):
                raise Refuse('ring edge doubles back')

    # new positions of kept corners: on the cone and on the neighbour surface(s)
    newpos = {}; PHn = {}; Tn = {}

    def solve2(g1, g2, phi, t):
        for _ in range(25):
            r = np.array([B.sres(g1, K.X(phi, t)), B.sres(g2, K.X(phi, t))])
            if np.abs(r).max() < 1e-11:
                return phi, t
            h = 1e-6
            J = np.array([[(B.sres(g, K.X(phi + h, t)) - B.sres(g, K.X(phi - h, t))) / (2 * h),
                           (B.sres(g, K.X(phi, t + h)) - B.sres(g, K.X(phi, t - h))) / (2 * h)] for g in (g1, g2)])
            if abs(np.linalg.det(J)) < 1e-9:
                return None
            dx = np.linalg.solve(J, -r); phi += dx[0]; t += dx[1]
            if abs(dx[1]) > 0.5 or abs(dx[0]) > 0.5:
                return None
        return None

    def square(g):
        return 'cyl' not in F[g] and 'cone' not in F[g] and abs(B.N[g] @ K.a) > 0.9999
    for li, cyc in enumerate(loops):
        for i, (e0, x, _) in enumerate(cyc):
            if not hard[li][i]:
                continue
            g0 = nb[e0]; g1 = nb[cyc[i - 1][0]]; phi, t = PH[x], T[x]; base = K.X(phi, t); sol = None
            if g0 != g1:
                sol = solve2(g0, g1, phi, t)
                if sol is not None and np.linalg.norm(K.X(*sol) - base) > 0.01:
                    sol = None                                # near-parallel neighbours: do not slide along the seam
            if sol is None:
                pref = [g for g in (g0, g1) if 'cyl' in F[g] or 'cone' in F[g]] or [g for g in (g0, g1) if square(g)] or \
                       ([g0] if g0 == g1 else [])
                if pref:
                    t2 = hit(pref[0], phi, t)
                    if t2 is not None and abs(t2 - t) < 0.02:
                        sol = (phi, t2)
            if sol is None:
                sol = (phi, t)
            PHn[x], Tn[x] = sol; newpos[x] = K.X(*sol)

    # runs between kept corners
    runs = []                                                 # dict: g, es, vs, ph (unwrapped, monotone), ts, closed, cuts
    for li, cyc in enumerate(loops):
        n = len(cyc); hs = [i for i, h in enumerate(hard[li]) if h]; per = unw[li][n] - unw[li][0]
        spans = list(zip(hs, hs[1:] + [hs[0] + n])) if hs else [(0, n)]
        for a_, b_ in spans:
            es = [cyc[i % n][0] for i in range(a_, b_)]
            vs = [cyc[i % n][1] for i in range(a_, b_ + 1)]
            ph = [unw[li][i % n] + per * (i // n) for i in range(a_, b_ + 1)]
            ts = [T[x] for x in vs]
            if hs:
                ph[0] += math.remainder(PHn[vs[0]] - ph[0], 2 * math.pi); ts[0] = Tn[vs[0]]
                ph[-1] += math.remainder(PHn[vs[-1]] - ph[-1], 2 * math.pi); ts[-1] = Tn[vs[-1]]
            runs.append({'g': nb[es[0]], 'es': es, 'vs': vs, 'ph': ph, 'ts': ts, 'closed': not hs, 'cuts': [], 'loop': li})
    rmid = float(np.mean(rho_))

    def curve_t(R, phi):
        """t of the run's exact curve at (unwrapped) angle phi; ends blended onto the kept corners."""
        ph, ts = R['ph'], R['ts']
        xs, ys = (ph, ts) if ph[-1] > ph[0] else (ph[::-1], ts[::-1])

        def raw(p):
            if R['closed']:
                p = xs[0] + (p - xs[0]) % (xs[-1] - xs[0])
            if R.get('approx') and not R['closed']:           # stand-in: one smooth line on the cone, corner to corner
                return float(ys[0] + (ys[-1] - ys[0]) * (p - xs[0]) / (xs[-1] - xs[0]))   # (through the mesh points it kinks)
            tg = float(np.interp(p, xs, ys))
            if R.get('approx'):
                return tg
            t = hit(R['g'], p, tg)
            lim = 0.1 + 0.5 * R['dt'] + 0.1 * R['step']
            if t is None or abs(t - tg) > lim:
                R['approx'] = True; return tg
            return t
        t = raw(phi)
        if R['closed']:
            return t
        d0 = ts[0] - raw(ph[0]); d1 = ts[-1] - raw(ph[-1])
        return t + d0 + (d1 - d0) * (phi - ph[0]) / (ph[-1] - ph[0])
    for R in runs:
        R['dt'] = float(np.abs(np.diff(R['ts'])).max()); R['span'] = abs(R['ph'][-1] - R['ph'][0])
        R['step'] = float(np.abs(np.diff(R['ph'])).max()) * rmid
        R['rule'] = len(R['es']) == 1 and R['span'] * rmid < 1e-4      # edge along a ruling: straight line
        if not R['rule']:                                     # neighbour nearly along the rulings: no clean crossing,
            for p in np.linspace(R['ph'][0], R['ph'][-1], 65):   # use the straight run on the cone instead (checked below)
                curve_t(R, p)

    # seams along rulings so that no face spans more than SECTOR
    V2 = [p.copy() for p in V]
    for x, p in newpos.items():
        V2[x] = p
    E2 = list(E); C2 = dict(B.b.get('C', {})); seam_at = {}

    def crossings(ps):
        out = {}
        for ri, R in enumerate(runs):
            lo, hi = sorted((R['ph'][0], R['ph'][-1]))
            if R['rule']:
                if abs(math.remainder(lo - ps, 2 * math.pi)) * rmid < CLR:
                    return None
                continue
            k = math.ceil((lo - ps) / (2 * math.pi) - 1e-12)
            while ps + 2 * math.pi * k <= hi + 1e-12:
                p = ps + 2 * math.pi * k; k += 1
                if R['closed']:
                    if p >= hi - 1e-12:
                        continue
                    if any(abs(p - c) * rmid < CLR for c, _ in R['cuts']):
                        return None
                    out[('n', ri)] = (ri, p, None); continue
                at = 0 if abs(p - R['ph'][0]) < 1e-9 else -1 if abs(p - R['ph'][-1]) < 1e-9 else None
                if at is not None:
                    out[('v', R['vs'][at])] = (ri, p, R['vs'][at]); continue
                if min(abs(p - lo), abs(hi - p)) * rmid < CLR or any(abs(p - c) * rmid < CLR for c, _ in R['cuts']):
                    return None
                out[('n', ri, k)] = (ri, p, None)
        return list(out.values())
    if ring:
        lo = min(min(R['ph'][0], R['ph'][-1]) for R in runs if not R['closed']) if any(not R['closed'] for R in runs) else 0.0
        targets = [lo + 2 * math.pi * k / 3 for k in range(3)]; slack = math.radians((SECTOR - 120) / 2)
    else:
        lo, hi = min(unw[0]), max(unw[0]); S = hi - lo
        ns = 0 if S <= math.radians(190) else math.ceil(S / math.radians(120)) - 1
        targets = [lo + S * (k + 1) / (ns + 1) for k in range(ns)]; slack = math.radians(25)
    kept_ph = sorted(PHn.values())
    for tg in targets:
        cands = sorted((p0 + 2 * math.pi * k for p0 in kept_ph for k in (-1, 0, 1) if abs(p0 + 2 * math.pi * k - tg) <= slack),
                       key=lambda p: abs(p - tg))
        cands += [tg + s * j * math.radians(1) for j in range(0, int(math.degrees(slack)) + 1) for s in (1, -1)]
        for ps in cands:
            cr = crossings(ps)
            if cr is not None and len(cr) == 2 and cr[0][0] != cr[1][0] or (cr is not None and len(cr) == 2 and cr[0][2] != cr[1][2]):
                break
        else:
            raise Refuse('no place for a seam near %.0f deg' % math.degrees(tg))
        sv = []
        for ri, p, x in cr:
            R = runs[ri]
            if x is None:
                x = len(V2); V2.append(K.X(p, curve_t(R, p))); R['cuts'].append((p, x)); newpos[x] = V2[x]
            sv.append(x)
        if sv[0] in seam_at or sv[1] in seam_at or sv[0] == sv[1]:
            raise Refuse('seams collide')
        se = len(E2); E2.append((sv[0], sv[1])); seam_at[sv[0]] = (se, sv[1]); seam_at[sv[1]] = (se, sv[0])

    # new edges: every run piece -> line / arc / spline
    kinds = Counter(); new_of = {}; out_b = {}; dev_nb = 0.0

    def by_length(exact, pa, pb, Pa, Pb):
        """Spline through the exact curve spaced by length along it (a curve that runs along a ruling at one end is
        steep in phi there, and even steps in phi never settle)."""
        x = (1 - np.cos(np.pi * np.linspace(0, 1, 1025))) / 2
        tab = np.array([exact(pa + (pb - pa) * q) for q in x]); tab[0] = Pa; tab[-1] = Pb
        L = np.r_[0, np.cumsum(np.linalg.norm(np.diff(tab, axis=0), axis=1))]
        if L[-1] < 1e-9 or np.diff(L).min() <= 0:
            return None
        ref = CubicSpline(L / L[-1], tab); n = 9
        while n <= 1100:
            u = np.linspace(0, 1, n); pts = ref(u); pts[0] = Pa; pts[-1] = Pb
            sp = make_interp_spline(u, pts, k=3); um = (u[:-1] + u[1:]) / 2
            if np.linalg.norm(sp(um) - ref(um), axis=1).max() < SPL:
                return sp
            n = 2 * n - 1
        return None

    def make_edge(R, pa, pb, xa, xb):
        nonlocal dev_nb
        Pa = np.round(V2[xa], 7); Pb = np.round(V2[xb], 7)
        ne = len(E2); E2.append((xa, xb)); out_b[xa] = (ne, xb)
        if R['rule']:
            kinds['line'] += 1; return ne

        def exact(p):
            return K.X(p, curve_t(R, p))
        ps = np.linspace(pa, pb, 17); pts = np.array([exact(p) for p in ps]); pts[0] = Pa; pts[-1] = Pb
        dev_nb = max(dev_nb, max(abs(B.sres(R['g'], q)) for q in pts[1:-1]))
        ch = Pb - Pa; L = np.linalg.norm(ch)
        if L > 1e-9:
            w = pts - Pa; w = w - np.outer(w @ ch / L, ch / L)
            if np.linalg.norm(w, axis=1).max() < LINE:
                kinds['line'] += 1; return ne
        mid = pts[8]
        nrm = np.cross(mid - Pa, Pb - mid)
        if np.linalg.norm(nrm) > 1e-12:                        # circle through start, middle, end
            nrm /= np.linalg.norm(nrm); ex = (mid - Pa) / np.linalg.norm(mid - Pa); ey = np.cross(nrm, ex)
            bx, by = (Pb - Pa) @ ex, (Pb - Pa) @ ey; mx = (mid - Pa) @ ex
            cy = (bx * bx + by * by - mx * bx) / (2 * by); cen = Pa + mx / 2 * ex + cy * ey; rad = np.linalg.norm(Pa - cen)
            w = pts - cen; off = w @ nrm
            if np.hypot(np.linalg.norm(w - np.outer(off, nrm), axis=1) - rad, off).max() < ARC:
                C2[str(ne)] = [float(c) for c in mid]; kinds['arc'] += 1; return ne
        n = 5
        while True:
            u = np.linspace(0, 1, n); pts = np.array([exact(pa + (pb - pa) * x) for x in u]); pts[0] = Pa; pts[-1] = Pb
            sp = make_interp_spline(u, pts, k=3)
            um = (u[:-1] + u[1:]) / 2
            err = max(np.linalg.norm(sp(x) - exact(pa + (pb - pa) * x)) for x in um)
            if err < SPL:
                break
            if n > 130:
                sp = by_length(exact, pa, pb, Pa, Pb)
                if sp is None:
                    raise Refuse('edge curve does not converge (%.1e mm)' % err)
                break
            n = 2 * n - 1
        cp = sp.c.copy(); cp[0] = Pa; cp[-1] = Pb
        C2[str(ne)] = {'spl': {'cp': [[round(float(c), 9) for c in p] for p in cp], 'kn': [float(x) for x in sp.t], 'deg': 3}}
        kinds['spline'] += 1; return ne
    for ri, R in enumerate(runs):
        d = 1 if R['ph'][-1] > R['ph'][0] else -1
        cuts = sorted(R['cuts'], key=lambda c: d * c[0])
        if R['closed']:
            if not cuts:
                raise Refuse('closed edge without a seam')
            per = R['ph'][-1] - R['ph'][0]
            pcs = [(cuts[i][0], cuts[i + 1][0] if i + 1 < len(cuts) else cuts[0][0] + per, cuts[i][1], cuts[(i + 1) % len(cuts)][1])
                   for i in range(len(cuts))]
        else:
            st = [(R['ph'][0], R['vs'][0])] + cuts + [(R['ph'][-1], R['vs'][-1])]
            pcs = [(st[i][0], st[i + 1][0], st[i][1], st[i + 1][1]) for i in range(len(st) - 1)]
        nes = [make_edge(R, *pc) for pc in pcs]
        for e in R['es']:
            new_of[e] = (ri, nes)
        if R.get('approx') and dev_nb > OFF:
            raise Refuse('edge leaves its neighbour face by %.3f mm' % dev_nb)
    if dev_nb > OFF:
        raise Refuse('edge leaves its neighbour face by %.3f mm' % dev_nb)

    # faces: walk the boundary, turn into a seam wherever one starts
    t0 = float(t_.min()); cone = {'o': [float(c) for c in K.o + t0 * K.a], 'a': [float(c) for c in K.a],
                                  'r': float(K.A + K.B * t0), 'half': math.atan(K.B)}
    n0 = [float(c) for c in B.N[min(G)]]; newF = []; usedb = set()
    for start in sorted(out_b):
        if start in usedb:
            continue
        loop = []; x = start; sweep = 0.0; guard = 0
        while True:
            usedb.add(x); ne, q = out_b[x]; loop.append([ne, False]); x = q
            if x in seam_at:
                se, y = seam_at[x]; loop.append([se, E2[se][0] != x]); x = y
            guard += 1
            if x == start:
                break
            if x in usedb or guard > len(out_b) + 5:
                raise Refuse('faces do not close')
        pts = [np.asarray(V2[E2[e][1] if oo else E2[e][0]]) for e, oo in loop]
        ph = K.coords(np.array(pts))[2]; un = np.unwrap(np.r_[ph, ph[0]])
        if abs(un[-1] - un[0]) > 1e-6:
            raise Refuse('a face would wrap all the way round')
        newF.append({'o': [float(c) for c in K.o], 'n': n0, 'loops': [loop], 'area': 0.0, 'rev': bool(K.sg < 0), **({'cyl': {k_: cone[k_] for k_ in 'oar'}} if K.B == 0.0 else {'cone': dict(cone)})})
    if len(usedb) != len(out_b):
        raise Refuse('faces do not close')

    # corner moves / neighbours still on their corners
    mv = max([float(np.linalg.norm(newpos[x] - V[x])) for x in newpos if x < len(V)] or [0.0]); off = 0.0
    for x, p in newpos.items():
        fs = {g for e in B.inc[x] for g in B.ef[e]} - G if x < len(V) else set()
        for g in fs:
            off = max(off, abs(B.sres(g, p)))
    if mv > MOVE or off > OFF:
        raise Refuse('corners move %.2f mm / %.3f mm off a neighbour' % (mv, off))

    def rewrite(L):
        n = len(L); key = [new_of[e][0] if e in new_of else -1 - i for i, (e, _) in enumerate(L)]
        k0 = next((i for i in range(n) if key[i] != key[i - 1]), 0); out = []; prev = None
        for i in range(n):
            e, oo = L[(k0 + i) % n]
            if e in new_of:
                ri, nes = new_of[e]
                if ri != prev:
                    out += [[ne, True] for ne in nes[::-1]]
                prev = ri
            else:
                out.append([e, oo]); prev = None
        return out
    F2 = [dict(f, loops=[rewrite(L) for L in f['loops']]) for fi, f in enumerate(F) if fi not in G] + newF
    use = defaultdict(int)
    for f in F2:
        for L in f['loops']:
            for e, oo in L:
                use[(e, bool(oo))] += 1
            for (e, oo), (e2, o2) in zip(L, L[1:] + L[:1]):
                if ends(E2, e, oo)[1] != ends(E2, e2, o2)[0]:
                    raise Refuse('a loop would not close')
    ue = sorted({e for e, _ in use})
    if any(use[(e, False)] != 1 or use[(e, True)] != 1 for e in ue):
        raise Refuse('edges would not match up')
    for x in newpos:                                          # a kept spline edge ends on a corner that moved: take its end along
        for e in (B.inc[x] if x < len(V) else ()):
            m = C2.get(str(e))
            if isinstance(m, dict) and 'spl' in m and e not in new_of and e not in inner:
                dv = newpos[x] - V[x]
                if np.linalg.norm(dv) > (EASE2 if OFF > OFF_STRICT else EASE):
                    raise Refuse('would move the end of a curved edge by %.4f mm' % np.linalg.norm(dv))
                cp = ease_spline(m['spl'], E[e][0] == x, dv)
                cp[0 if E[e][0] == x else -1] = [round(float(c), 7) for c in newpos[x]]
                C2[str(e)] = {'spl': dict(m['spl'], cp=cp)}
    em = {e: i for i, e in enumerate(ue)}; uv = sorted({x for e in ue for x in E2[e]}); vm = {x: i for i, x in enumerate(uv)}
    nbod = dict(B.b, V=[[round(float(c), 7) for c in V2[x]] for x in uv], E=[[vm[E2[e][0]], vm[E2[e][1]]] for e in ue],
                C={str(em[int(e)]): m for e, m in C2.items() if int(e) in em},
                F=[dict(f, loops=[[[em[e], bool(oo)] for e, oo in L] for L in f['loops']]) for f in F2])
    ed = ', '.join('%d %s%s' % (c, k, '' if c == 1 else 's') for k, c in sorted(kinds.items()))
    msg = ('%d facets -> %d ' + ('cylinder' if K.B == 0.0 else 'cone') + ' face%s (%s), edges: %s + %d seam%s, corners moved <= %.3f mm, neighbours within %.4f mm') % (
        len(G), len(newF), '' if len(newF) == 1 else 's', how, ed, len(seam_at) // 2, '' if len(seam_at) == 2 else 's', mv, max(off, dev_nb))
    return nbod, msg


def run_body(b):
    """Strict pass first; then one more pass that lets a neighbour sit up to OFF2 off, for what is left (done first,
    a loose small cone can spoil the corners a larger exact one needs)."""
    global OFF
    log = []; strict = OFF
    try:
        b = run_pass(b, log); n = len(log)
        if not any('kept faceted' in l and l.startswith('taper') for l in log):
            return b, log                                     # no cone was refused: nothing for the loose pass
        OFF = OFF2
        b = run_pass(b, log)
        log[n:] = [l for l in log[n:] if 'kept faceted' not in l]
        refused = [l.split(':')[0] for l in log[:n] if 'kept faceted' in l]
        done2 = {l.split(':')[0] for l in log[n:]}
        log[:n] = [l for l in log[:n] if not ('kept faceted' in l and l.split(':')[0] in done2)]
    finally:
        OFF = strict
    return b, log


def run_pass(b, log):
    for _ in range(200):
        B = Body(b); done = set(); hit = None
        for G, K, how in find(B, done):
            P = B.V[gverts(B, G)]; t, rho, phi = K.coords(P)
            tag = 'taper r %.3f..%.3f, %.1f deg' % (rho.min(), rho.max(), math.degrees(math.atan(abs(K.B))))
            if K.B == 0.0:
                tag = 'straight round r %.3f' % K.A
            ps = np.sort(phi); gap = float(np.diff(np.r_[ps, ps[0] + 2 * math.pi]).max()); sweep = 360 - math.degrees(gap)
            slant = float(np.ptp(t)) / K.cs
            if K.B == 0.0 and OFF > OFF_STRICT:               # loose pass: cones only (a loose straight round can
                continue                                      # take the facets a fillet needs in the next step)
            try:
                if sweep < (MINSWEEP_AX if how.startswith('axis of') else MINSWEEP) or slant < MINLEN or (K.B != 0.0 and abs(K.B) * np.ptp(t) < 0.05):
                    raise Refuse('too small to call a cone (%.0f deg sweep, %.2f mm long)' % (sweep, slant))
                hit, msg = convert(B, G, K, how)
            except Refuse as r:
                line = '%s: %d facets, %s, kept faceted' % (tag, len(G), r)
                REFUSED[line] = B.V[gverts(B, G)][:60].round(4).tolist()   # the fillet step may still convert these
                if line not in log:
                    log.append(line)
                continue
            log.append('%s: %s' % (tag, msg)); break
        if hit is None:
            break
        b = hit
    return b


def fan_hints(H):
    """Indices of hints that are slices of a doubly curved blend, not straight rounds: a torus or ball patch looks like
    a fan of equal-radius cylinders whose axes cross near one point a few degrees apart. Those belong to mts_torus."""
    P = [(np.array(h['o'], float), np.array(h['a'], float) / np.linalg.norm(h['a']), float(h['r'])) for h in H]

    if len(P) < 3:
        return set()
    O = np.array([p[0] for p in P]); A = np.array([p[1] for p in P]); R = np.array([p[2] for p in P])
    s3, s25 = np.sin(np.radians(3)), np.sin(np.radians(25))
    out = set()
    for i in range(len(P)):
        n = np.cross(A[i], A); s = np.linalg.norm(n, axis=1)
        ok = (np.abs(R[i] - R) <= 0.03) & (s > s3) & (s < s25); ok[i] = False
        if ok.sum() < 2:
            continue
        n = n[ok]; s = s[ok]; d = O[ok] - O[i]
        k2 = np.abs((d * n).sum(1)) / s <= 0.05
        if k2.sum() < 2:
            continue
        t1 = ((np.cross(d, A[ok]) * n).sum(1) / (s * s))[k2]
        X = O[i] + np.outer(t1, A[i])
        if (np.linalg.norm(X - X[0], axis=1) < R[i]).sum() >= 2:
            out.add(i)
    return out


def run(J):
    H = J.get('cyl_hints', []) if CYL else []
    fan = fan_hints(H)
    HINTS[:] = [h for i, h in enumerate(H) if i not in fan]
    rep = []; refused = []; REFUSED.clear()
    if len(HINTS) > MAXHINT:                                  # an organic shape: every patch looks a little like a round
        rep.append('%d round-wall hints, too many to be real straight rounds, not tried' % len(HINTS)); HINTS[:] = []
    if fan:
        rep.append('%d of %d round-wall hints are slices of a doubly curved blend, left for the fillet step' % (len(fan), len(H)))
    for bi, b in enumerate(J['bodies']):
        keep = copy.deepcopy(b)
        try:
            nb_, log = run_body(b)
        except Exception as ex:                               # never make things worse: this body stays as it came in
            nb_, log = keep, ['taper step failed (%s: %s), body left unchanged' % (type(ex).__name__, ex)]
        J['bodies'][bi] = nb_
        rep += ['%s: %s' % (nb_.get('name', bi), l) for l in log]
        refused += [{'line': '%s: %s' % (nb_.get('name', bi), l), 'b': bi, 'P': REFUSED[l]} for l in log if l in REFUSED]
        REFUSED.clear()
    J['taper_report'] = rep; J['taper_refused'] = refused
    return J


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('body'); ap.add_argument('-o', required=True)
    a = ap.parse_args(); raw = open(a.body).read()
    try:
        J = run(json.loads(raw)); out = json.dumps(J)
    except Exception as ex:                                   # on any failure the input goes out unchanged
        J = json.loads(raw); J['taper_report'] = ['taper step failed (%s: %s), input passed through' % (type(ex).__name__, ex)]
        out = json.dumps(J)
    open(a.o, 'w').write(out); print('\n'.join(J['taper_report']))
