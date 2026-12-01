"""Faceted fillets / rounded ends -> true torus and sphere faces (NM Mesh to Solid).  Runs after mts_taper.py.

Looks for connected groups of leftover planar facets that lie on a surface of revolution with a circular profile about
the axis of an already recognised cylinder / cone face: a torus (fillet round a bore, boss or pin end) or, when the
profile circle is centred on the axis, a sphere.  The profile circle (centre height, R, r) is fitted to the corners; if
the fillet touches a coaxial cylinder or a plane square to the axis it is made exactly tangent to it.

New faces:  'torus': {'o': centre on the axis, 'a': axis, 'R': major radius, 'r': tube radius}
            'sphere': {'o': centre, 'r': radius}
            'rev': True = the face normal points towards the centre of the tube / ball (concave fillet).
R may be smaller than r (rounded pin end that runs past the tube centre: "apple" torus), see SPINDLE.

Boundaries (same rules and code path as mts_taper.py, with the meridian circle in place of the ruling):
  * neighbour = plane square to the axis, coaxial cylinder or cone   -> latitude circle, 3-point arc
  * edge along a meridian circle                                     -> 3-point arc
  * any other plane / cylinder / cone / torus / sphere               -> exact intersection, interpolating cubic B-spline
    lying on both; where the neighbour only touches (tangent) the run through the old corners on the torus is used
    and must stay within OFF of the neighbour.
Faces are split with seams along meridian circles so that none spans more than SECTOR about the axis; a group that
runs more than SECTOR round the tube, reaches the axis (pole) or has holes is refused.  A group is refused (kept
faceted, body untouched) if a corner would move more than MOVE or a neighbour would be left more than OFF off a corner.

  python mts_torus.py body_taper.json -o body_torus.json
"""
import sys, json, math, argparse, copy, pickle
from collections import defaultdict, Counter
import numpy as np
import mts_fast
import mts_check
from scipy.optimize import least_squares
from scipy.interpolate import make_interp_spline, CubicSpline

TOL, MOVE, OFF = 0.03, 0.10, 0.02          # mm: fit of corners to the torus / largest corner move / corner off a neighbour
MINF, MINSWEEP, MINTUBE, MINLEN = 8, 15.0, 15.0, 0.25   # facets / degrees about the axis / degrees round the tube / mm
LINE, ARC, SPL = 1e-6, 2e-6, 2e-6          # mm: chord good enough as a line / 3-point arc good enough / spline vs exact curve
CLR = 0.02                                 # mm: a seam may not land closer than this to an existing corner (unless on it)
SECTOR = 170.0                             # degrees: largest face, about the axis and round the tube
ELLMOVE = 0.01                             # mm: up to this an ellipse edge is eased onto its moved end as a spline
ELL = 1e-3                                 # mm: an ellipse edge (mts_cyl) may not have its end moved further than this
SPINDLE = True                             # allow tori with R < r (set False if the CAD kernel refuses them)
TIGHT = 0.004                              # mm: smallest fit tolerance used when growing a group
SPHERE = 0.02                              # mm: profile centre this close to the axis -> sphere


class Refuse(Exception):
    pass


def frame(a):
    t = np.array([1.0, 0, 0]) if abs(a[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(a, t); u /= np.linalg.norm(u)
    return u, np.cross(a, u)


def ends(E, e, o):
    i, j = E[e]
    return (j, i) if o else (i, j)


class Tor:
    """Tube of radius r round the circle of radius R at height tc on the axis (o, a), o.a = 0.
    Point (phi, s) = o + (tc + r sin s) a + (R + r cos s) e(phi);  sg = +1 if the normals point away from the tube centre."""
    def __init__(s, o, a, tc, R, r, sg, s0=0.0):
        s.o, s.a, s.tc, s.R, s.r, s.sg, s.s0 = o, a, float(tc), float(R), float(r), sg, s0
        s.u, s.v = frame(a)
        s._c = None

    def coords(s, P):
        d = np.atleast_2d(P) - s.o; x = d @ s.u; y = d @ s.v; rho = np.hypot(x, y)
        th = np.arctan2(d @ s.a - s.tc, rho - s.R)
        return s.s0 + np.remainder(th - s.s0 + math.pi, 2 * math.pi) - math.pi, rho, np.arctan2(y, x)

    def res(s, P):
        d = np.atleast_2d(P) - s.o; t = d @ s.a
        return np.hypot(np.linalg.norm(d - np.outer(t, s.a), axis=1) - s.R, t - s.tc) - s.r

    def X(s, phi, th):
        return s.o + (s.tc + s.r * math.sin(th)) * s.a + (s.R + s.r * math.cos(th)) * (math.cos(phi) * s.u + math.sin(phi) * s.v)

    def X3(s, phi, th):
        """X(phi, th) as three plain numbers (the corner solver calls this millions of times)."""
        c = s._c
        if c is None:
            c = s._c = tuple(float(x) for x in (*s.o, *s.a, *s.u, *s.v))
        w = s.tc + s.r * math.sin(th); q = s.R + s.r * math.cos(th); cp = math.cos(phi); sp = math.sin(phi)
        return (c[0] + w * c[3] + q * (cp * c[6] + sp * c[9]), c[1] + w * c[4] + q * (cp * c[7] + sp * c[10]),
                c[2] + w * c[5] + q * (cp * c[8] + sp * c[11]))

    def pk(s):
        """(o, a, u, v, tc, R, r) for the compiled corner / edge solvers."""
        return np.array([*s.o, *s.a, *s.u, *s.v, s.tc, s.R, s.r], float)

    def Xs(s, phi, th):
        """X for arrays of angles."""
        w = s.tc + s.r * np.sin(th); q = s.R + s.r * np.cos(th)
        return s.o + np.outer(w, s.a) + np.outer(q * np.cos(phi), s.u) + np.outer(q * np.sin(phi), s.v)

    def nrm(s, phi, th):
        return s.sg * (math.cos(th) * (math.cos(phi) * s.u + math.sin(phi) * s.v) + math.sin(th) * s.a)

    def centre(s, P):
        th = np.arctan2((np.atleast_2d(P) - s.o) @ s.a - s.tc, s.coords(P)[1] - s.R)
        s.s0 = float(math.atan2(np.sin(th).mean(), np.cos(th).mean()))


def fit(P, Cn, Nn, K, cons=None, sphere=False):
    """Least-squares profile circle (axis fixed) through corners P; facet centres Cn with normals Nn steady it.
    cons: {'tp': (t, sign)} tangent to the plane t = const, {'rc': (r, sign)} tangent to the coaxial cylinder r."""
    cons = cons or {}
    d = P - K.o; t = d @ K.a; rho = np.linalg.norm(d - np.outer(t, K.a), axis=1)
    dc = Cn - K.o; tq = dc @ K.a; rq = np.linalg.norm(dc - np.outer(tq, K.a), axis=1); na = Nn @ K.a

    if mts_fast.HAVE:                                         # compiled, exact derivatives
        M = np.zeros((3, 3)); k = np.zeros(3); n = 1; M[0, 0] = 1.0; x0 = [K.r]
        if 'tp' in cons:
            k[1] = cons['tp'][0]; M[1, 0] = -cons['tp'][1]
        else:
            M[1, n] = 1.0; n += 1; x0.append(K.tc)
        if sphere:
            pass
        elif 'rc' in cons:
            k[2] = cons['rc'][0]; M[2, 0] = -cons['rc'][1]
        else:
            M[2, n] = 1.0; n += 1; x0.append(K.R)
        x = mts_fast.tor_fit(np.array(x0, float), M, k, rho, t, rq, tq, na, float(K.sg)); r, tc, R = M[:, :n] @ x + k
        return Tor(K.o, K.a, float(tc), float(R), abs(float(r)), K.sg, K.s0)

    def unpack(x):
        r = x[0]; i = 1
        if 'tp' in cons:
            tc = cons['tp'][0] - cons['tp'][1] * r
        else:
            tc = x[i]; i += 1
        R = 0.0 if sphere else cons['rc'][0] - cons['rc'][1] * r if 'rc' in cons else x[i]
        return tc, R, r

    def res(x):
        tc, R, r = unpack(x)
        return np.concatenate([np.hypot(rho - R, t - tc) - r, 0.1 * (na - K.sg * (tq - tc) / np.maximum(np.hypot(rq - R, tq - tc), 1e-9))])
    x0 = [K.r] + ([] if 'tp' in cons else [K.tc]) + ([] if sphere or 'rc' in cons else [K.R])
    tc, R, r = unpack(least_squares(res, np.array(x0)).x)
    return Tor(K.o, K.a, tc, R, abs(r), K.sg, K.s0)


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
        s._sr = {}
        s._sk = {}

    def plane(s, fi):
        f = s.F[fi]
        return 'cyl' not in f and 'cone' not in f and 'torus' not in f and 'sphere' not in f

    def kind(s, fi):
        f = s.F[fi]
        return next((k for k, w in (('cyl', 'cylinder'), ('cone', 'cone'), ('torus', 'torus'), ('sphere', 'sphere')) if k in f), 'plane')

    def flat(s, fi):
        return s.plane(fi) and len(s.F[fi]['loops']) == 1

    def fv(s, fi):
        if fi not in s._fv:
            s._fv[fi] = sorted({x for L in s.F[fi]['loops'] for e, _ in L for x in s.E[e]})
        return s._fv[fi]

    def sr(s, g):
        """sres for face g as a function of three plain numbers (x, y, z)."""
        fn = s._sr.get(g)
        if fn is not None:
            return fn
        f = s.F[g]; hyp = math.hypot; sq = math.sqrt
        if 'cyl' in f or 'cone' in f or 'torus' in f:
            k = f.get('cyl') or f.get('cone') or f.get('torus')
            ox, oy, oz = (float(x) for x in k['o']); ax, ay, az = (float(x) for x in k['a'])
            if 'cyl' in f:
                r = float(k['r'])
                def fn(x, y, z):
                    dx = x - ox; dy = y - oy; dz = z - oz; t = dx * ax + dy * ay + dz * az
                    dx -= t * ax; dy -= t * ay; dz -= t * az
                    return sq(dx * dx + dy * dy + dz * dz) - r
            elif 'cone' in f:
                r = float(k['r']); tn = math.tan(k['half']); cs = math.cos(k['half'])
                def fn(x, y, z):
                    dx = x - ox; dy = y - oy; dz = z - oz; t = dx * ax + dy * ay + dz * az
                    dx -= t * ax; dy -= t * ay; dz -= t * az
                    return (sq(dx * dx + dy * dy + dz * dz) - r - tn * t) * cs
            else:
                R = float(k['R']); r = float(k['r'])
                def fn(x, y, z):
                    dx = x - ox; dy = y - oy; dz = z - oz; t = dx * ax + dy * ay + dz * az
                    dx -= t * ax; dy -= t * ay; dz -= t * az
                    return hyp(sq(dx * dx + dy * dy + dz * dz) - R, t) - r
        elif 'sphere' in f:
            ox, oy, oz = (float(x) for x in f['sphere']['o']); r = float(f['sphere']['r'])
            def fn(x, y, z):
                dx = x - ox; dy = y - oy; dz = z - oz
                return sq(dx * dx + dy * dy + dz * dz) - r
        else:
            ox, oy, oz = (float(x) for x in f['o']); nx, ny, nz = (float(x) for x in s.N[g])
            def fn(x, y, z):
                return (x - ox) * nx + (y - oy) * ny + (z - oz) * nz
        s._sr[g] = fn
        return fn

    def sk(s, g):
        """Surface of face g packed for the compiled solvers."""
        k = s._sk.get(g)
        if k is None:
            k = s._sk[g] = mts_fast.pack(s.F[g], s.N[g])
        return k

    def sres(s, g, P):
        """Distance of point P from the surface of face g."""
        f = s.F[g]
        if 'cyl' in f:
            c = f['cyl']; ca = np.array(c['a']); d = P - np.array(c['o']); d = d - (d @ ca) * ca
            return float(np.linalg.norm(d) - c['r'])
        if 'cone' in f:
            k = f['cone']; ka = np.array(k['a']); d = P - np.array(k['o']); t = d @ ka
            return float((np.linalg.norm(d - t * ka) - k['r'] - math.tan(k['half']) * t) * math.cos(k['half']))
        if 'torus' in f:
            k = f['torus']; ka = np.array(k['a']); d = P - np.array(k['o']); t = d @ ka
            return float(math.hypot(np.linalg.norm(d - t * ka) - k['R'], t) - k['r'])
        if 'sphere' in f:
            return float(np.linalg.norm(P - np.array(f['sphere']['o'])) - f['sphere']['r'])
        return float((P - np.array(f['o'])) @ s.N[g])


# ---------------------------------------------------------------- finding the groups
def known_axes(B):
    """Axes of the recognised cylinder / cone / torus faces: [(a, o with o.a = 0, label)]."""
    out = {}
    for f in B.F:
        k = f.get('cyl') or f.get('cone') or f.get('torus')
        if k:
            a = np.array(k['a'], float); a = a * np.sign(a[np.argmax(np.abs(a))]); o = np.array(k['o'], float); o = o - (o @ a) * a
            lab = 'cylinder r %.3f' % k['r'] if 'cyl' in f else 'cone r %.3f' % k['r'] if 'cone' in f else 'fillet R %.3f' % k['R']
            out.setdefault((tuple(np.round(a, 4)), tuple(np.round(o, 3))), (a, o, lab))
    return list(out.values())


def gverts(B, G):
    return sorted({x for g in G for x in B.fv(g)})


def grow(B, s, K, tol=TOL):
    F, N, V = B.F, B.N, B.V
    if mts_fast.HAVE:                                         # compiled flood (same tests as ok() below)
        fa = getattr(B, '_fa', None)
        if fa is None:
            fa = B._fa = mts_fast.arrays(B)
        k = fa['pos'].get(s)
        if k is None:
            return set()
        fa['stamp'] += 1
        r = mts_fast.tor_grow(k, fa['ap'], fa['adj'], fa['seen'], fa['stamp'], fa['PV'], fa['vst'], fa['vf'], fa['MP'], fa['mst'],
                              fa['mf'], fa['C'], fa['N'], np.ascontiguousarray(K.o, float), np.ascontiguousarray(K.a, float), K.u, K.v,
                              float(K.tc), float(K.R), float(K.r), float(K.sg), float(K.s0), float(tol))
        return set(fa['ids'][r].tolist())

    def ok(g):
        if not B.flat(g) or abs(N[g] @ K.a) > 0.9995:
            return False
        P = V[B.fv(g)]; th, rho, phi = K.coords(P)
        if np.abs(K.res(P)).max() > tol or rho.min() < 1e-3:
            return False
        E = B.E
        mids = np.array([(V[E[e][0]] + V[E[e][1]]) / 2 for e, _ in F[g]['loops'][0]])
        if np.abs(K.res(mids)).max() > 0.08 + 0.01 * rho.max():   # wide flat land, not a fillet facet
            return False
        tc, _, pc = K.coords(P.mean(0)); pc = float(pc[0]); tc = float(tc[0])
        span = max(max(abs(math.remainder(p - pc, 2 * math.pi)) for p in phi), float(np.abs(th - tc).max()))
        return N[g] @ K.nrm(pc, tc) > math.cos(min(span, math.radians(40)) + math.radians(5))
    if not ok(s):
        return set()
    G = {s}; st = [s]
    while st:
        f = st.pop()
        for e, _ in F[f]['loops'][0]:
            for g in B.ef[e]:
                if g not in G and ok(g):
                    G.add(g); st.append(g)
    return G


def _akey(x):
    return (tuple(np.round(x[0], 4)), tuple(np.round(x[1], 3)))


def find(B, st):
    """Yield (group, torus, how) for every fillet-like group of facets not yet looked at.
    st = {'done', 'found', 'axes'}: carried from body to body by run_body, so that after a conversion only the facets
    near it (and facets a new axis fits) are looked at again."""
    F, N, V = B.F, B.N, B.V; done, found = st['done'], st['found']; axes = known_axes(B)
    flat = [i for i in range(len(F)) if B.flat(i)]
    if not flat or not axes:
        return
    cen = np.zeros((len(F), 3)); fl = np.zeros(len(F), bool); fl[flat] = True
    for i in flat:
        cen[i] = V[B.fv(i)].mean(0)
    pre = []
    for a, o, lab in axes:
        d = cen - o; t = d @ a; rad = d - np.outer(t, a); rho = np.linalg.norm(rad, axis=1); er = rad / np.maximum(rho, 1e-9)[:, None]
        nt = N @ a; nr = (N * er).sum(1); ntan = (N * np.cross(a, er)).sum(1)
        pre.append((fl & (np.abs(ntan) < 0.03) & (rho > 0.05) & (np.abs(nt) < 0.9995), t, rho, nt, nr))
    if st['axes'] is not None:
        for x, pr in zip(axes, pre):
            if _akey(x) not in st['axes']:
                done -= set(np.flatnonzero(pr[0]).tolist())
    st['axes'] = {_akey(x) for x in axes}

    def refine(s, K):
        G = grow(B, s, K); tol = TOL
        for _ in range(10):
            if len(G) < 4:
                break
            gl = sorted(G); P = V[gverts(B, G)]
            K2 = fit(P, cen[gl], N[gl], K); K2.centre(P)
            if K2.R < SPHERE and K2.r > 2 * SPHERE:
                K2 = fit(P, cen[gl], N[gl], K2, sphere=True); K2.centre(P)
            # the facets of a fillet that runs on tangentially leave the torus only slowly: keep to what really fits
            tol2 = min(TOL, max(TIGHT, 3 * float(np.quantile(np.abs(K2.res(P)), 0.9))))
            G2 = grow(B, s, K2, tol2)
            if not G2:
                break
            K = K2
            if G2 == G and tol2 == tol:
                break
            G = G2; tol = tol2
        return G, K, tol
    for s in flat:
        if s in done:
            continue
        best = None
        for (a, o, lab), (cand, t, rho, nt, nr) in zip(axes, pre):
            if not cand[s]:
                continue
            nbs = sorted({g for e, _ in F[s]['loops'][0] for g in B.ef[e] if g != s and cand[g] and abs(nt[g] - nt[s]) > 0.03},
                         key=lambda g: -abs(nt[g] - nt[s]))
            for g in nbs[:2]:
                mf = np.array([nt[s], nr[s]]); mg = np.array([nt[g], nr[g]]); mf /= np.linalg.norm(mf); mg /= np.linalg.norm(mg)
                M = np.c_[-mf, mg]
                if abs(np.linalg.det(M)) < 0.02:
                    continue
                lf, lg = np.linalg.solve(M, np.array([t[g] - t[s], rho[g] - rho[s]]))
                if lf * lg <= 0 or abs(lf - lg) > 0.3 * max(abs(lf), abs(lg)):
                    continue
                c = np.array([t[s], rho[s]]) - lf * mf; r = (abs(lf) + abs(lg)) / 2
                if c[1] < -SPHERE - 0.1 * r or r < 0.1:
                    continue
                K = Tor(o, a, c[0], max(c[1], 0.0), r, float(np.sign(lf))); K.centre(V[B.fv(s)])
                G, K, tol = refine(s, K)
                if len(G) >= 4 and (best is None or len(G) > len(best[0])):
                    best = (G, K, lab, tol)
                if len(G) >= 4:
                    break
        done.add(s)
        if best is None:
            continue
        G, K, lab, tol = best
        if len(G) < MINF or any(len(G & g0) > 0.5 * len(G) for g0 in found):
            continue
        done |= G; found.append(G); how = 'axis of ' + lab
        # a fillet touches its neighbours: make it exactly tangent to a coaxial cylinder / a plane square to the axis
        gl = sorted(G); P = V[gverts(B, G)]; r0 = float(np.abs(K.res(P)).max()); lim = min(TOL, max(2 * r0, r0 + 0.003)); cons = {}; tl = []
        tol = max(tol, lim)
        for g in sorted({h for q in G for e, _ in F[q]['loops'][0] for h in B.ef[e]} - G):
            f = F[g]
            if B.plane(g) and abs(N[g] @ K.a) > 1 - 1e-9 and 'tp' not in cons:
                tp = float(np.array(f['o']) @ N[g]) / float(N[g] @ K.a)
                if abs(abs(tp - K.tc) - K.r) < 0.02:
                    cons['tp'] = (tp, float(np.sign(tp - K.tc))); tl.append('end plane')
            elif 'cyl' in f and 'rc' not in cons and K.R > 0:
                ca = np.array(f['cyl']['a']); dd = np.array(f['cyl']['o']) - K.o
                if abs(ca @ K.a) > 1 - 1e-9 and np.linalg.norm(dd - (dd @ K.a) * K.a) < 1e-4 and abs(abs(f['cyl']['r'] - K.R) - K.r) < 0.02:
                    cons['rc'] = (f['cyl']['r'], float(np.sign(f['cyl']['r'] - K.R))); tl.append('cylinder r %.3f' % f['cyl']['r'])
        if cons:
            K3 = fit(P, cen[gl], N[gl], K, cons, sphere=K.R == 0); K3.centre(P)
            if np.abs(K3.res(P)).max() <= lim and K3.R >= 0:
                G3 = grow(B, s, K3, tol)
                if len(G3) >= len(G):
                    K, G = K3, G3; done |= G; found[-1] = G; how += ', tangent to ' + ' + '.join(tl)
        yield G, K, how


# ---------------------------------------------------------------- one group -> torus / sphere faces
def unpinch(B, G):
    """A group whose boundary passes twice through one corner cannot be one face: drop the smaller fan of facets at
    that corner (they stay flat) and keep the largest edge-connected part. Returns the trimmed group."""
    E, F = B.E, B.F; G = set(G)
    for _ in range(40):
        cnt = Counter(e for g in G for e, _ in F[g]['loops'][0])
        deg = Counter(x for e, c in cnt.items() if c == 1 for x in E[e])
        pin = [p for p, c in deg.items() if c > 2]
        if not pin:
            return G
        p = pin[0]; at = [g for g in G if p in B.fv(g)]; fan = {g: g for g in at}
        def root(g):
            while fan[g] != g:
                g = fan[g]
            return g
        for e in B.inc[p]:
            gs = [g for g in B.ef[e] if g in fan]
            if cnt.get(e) == 2 and len(gs) == 2:
                fan[root(gs[0])] = root(gs[1])
        fans = defaultdict(list)
        for g in at:
            fans[root(g)].append(g)
        if len(fans) < 2:
            return G
        keep = max(fans.values(), key=lambda fs: sum(F[g].get('area', 0) for g in fs))
        G -= {g for fs in fans.values() if fs is not keep for g in fs}
        best = set(); left = set(G)                          # largest edge-connected part
        while left:
            s = left.pop(); c = {s}; st = [s]
            while st:
                x = st.pop()
                for e, _ in F[x]['loops'][0]:
                    for y in B.ef[e]:
                        if y in left:
                            left.discard(y); c.add(y); st.append(y)
            if len(c) > len(best):
                best = c
        G = best
    return G


def convert(B, G, K, how):
    """Returns (new body dict, log line). Raises Refuse(reason) if the group must stay faceted.
    Same walk as mts_taper.convert with the meridian circle (angle s round the tube) in place of the ruling."""
    V, E, F = B.V, B.E, B.F
    n0 = len(G); G = unpinch(B, G)
    if len(G) < MINF:
        raise Refuse('boundary touches itself')
    if len(G) < n0:
        how += ', %d corner facets left flat' % (n0 - len(G))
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
    if rho_.min() < 0.05:
        raise Refuse('reaches the axis (pole not handled)')
    if np.ptp(t_) > math.radians(SECTOR):
        raise Refuse('wraps %.0f deg round the tube' % math.degrees(np.ptp(t_)))

    lat = {}

    def latitude(g):
        """Neighbour that is a surface of revolution about our axis with a straight profile (plane square to the axis,
        coaxial cylinder / cone): the s values of the latitude circle(s) where it meets (or just touches) the tube."""
        if g in lat:
            return lat[g]
        f = F[g]; out = None; x = None; sh = 0.0
        if 'cyl' in f or 'cone' in f:
            k = f.get('cyl') or f['cone']; ka = np.array(k['a']); ko = np.array(k['o']); d = ko - K.o
            if abs(ka @ K.a) > 1 - 1e-9 and np.linalg.norm(d - (d @ K.a) * K.a) < 1e-4:
                if 'cyl' in f:
                    x = (k['r'] - K.R) / K.r
                else:
                    sn = float(np.sign(ka @ K.a)); B2 = math.tan(k['half']) * sn; A2 = k['r'] - B2 * float(d @ K.a)
                    sh = math.atan(B2); x = (A2 + B2 * K.tc - K.R) / (K.r * math.sqrt(1 + B2 * B2))
                if abs(x) <= 1 + OFF / K.r:
                    c = math.acos(max(-1.0, min(1.0, x))); out = [c - sh, -c - sh]
        elif 'torus' not in f and 'sphere' not in f and abs(B.N[g] @ K.a) > 1 - 1e-9:
            tp = float(np.array(f['o']) @ B.N[g]) / float(B.N[g] @ K.a); x = (tp - K.tc) / K.r
            if abs(x) <= 1 + OFF / K.r:
                c = math.asin(max(-1.0, min(1.0, x))); out = [c, math.pi - c]
        lat[g] = out
        return out

    pk = K.pk(); none = np.zeros(0)

    def lats(g):
        ls = latitude(g)
        return none if ls is None else np.array(ls, float)

    def hit(g, phi, tg):
        """s along the meridian circle at angle phi where it meets the surface of face g (root nearest tg), or None."""
        x = float(mts_fast.tor_hit(*B.sk(g), pk, lats(g), float(phi), float(tg)))
        return None if x != x else x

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

    # new positions of kept corners: on the torus and on the neighbour surface(s)
    newpos = {}; PHn = {}; Tn = {}

    def solve2(g1, g2, phi, t):
        ok, p, x = mts_fast.tor_solve2(*B.sk(g1), *B.sk(g2), pk, float(phi), float(t))
        return (float(p), float(x)) if ok else None

    def square(g):
        return B.plane(g) and abs(B.N[g] @ K.a) > 0.9999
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
                pref = [g for g in (g0, g1) if latitude(g) is not None] or [g for g in (g0, g1) if not B.plane(g)] or \
                       ([g0] if g0 == g1 else [])
                if pref:
                    t2 = hit(pref[0], phi, t)
                    if t2 is not None and abs(t2 - t) * K.r < 0.05:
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

    def curve_ts(R, phis):
        """t of the run's exact curve at the (unwrapped) angles phis; ends blended onto the kept corners."""
        ph, ts = R['ph'], R['ts']; phis = np.asarray(phis, float)
        xs, ys = (ph, ts) if ph[-1] > ph[0] else (ph[::-1], ts[::-1])
        xs = np.array(xs, float); ys = np.array(ys, float)
        ps = phis if R['closed'] else np.r_[phis, ph[0], ph[-1]]
        if not R.get('approx'):
            t = np.empty(len(ps)); lim = (0.1 + 0.1 * R['step']) / K.r + 0.5 * R['dt']
            if not mts_fast.tor_raw(ps, xs, ys, bool(R['closed']), *B.sk(R['g']), pk, lats(R['g']), float(lim), t):
                R['approx'] = True
        if R.get('approx'):                                   # smooth run through the old corners
            p = xs[0] + (ps - xs[0]) % (xs[-1] - xs[0]) if R['closed'] else ps
            if 'pch' not in R:
                R['pch'] = CubicSpline(xs, ys) if len(xs) > 2 else None
            t = R['pch'](p) if R['pch'] is not None else np.interp(p, xs, ys)
        if R['closed']:
            return t
        d0 = ts[0] - t[-2]; d1 = ts[-1] - t[-1]
        return t[:-2] + d0 + (d1 - d0) * (phis - ph[0]) / (ph[-1] - ph[0])

    def curve_t(R, phi):
        return float(curve_ts(R, [phi])[0])
    for R in runs:
        R['dt'] = float(np.abs(np.diff(R['ts'])).max()); R['span'] = abs(R['ph'][-1] - R['ph'][0])
        R['step'] = float(np.abs(np.diff(R['ph'])).max()) * rmid
        R['rule'] = len(R['es']) == 1 and R['span'] * rmid < 1e-4      # edge along a meridian circle
        if not R['rule']:                                     # neighbour nearly along the meridians: no clean crossing,
            curve_ts(R, np.linspace(R['ph'][0], R['ph'][-1], 65))   # use the interpolated run on the torus instead (checked below)

    # seams along meridian circles so that no face spans more than SECTOR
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
    kept_ph = sorted(PHn.values()); SV = dict(T); SV.update(Tn)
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
                x = len(V2); SV[x] = curve_t(R, p); V2.append(K.X(p, SV[x])); R['cuts'].append((p, x)); newpos[x] = V2[x]
            sv.append(x)
        if sv[0] in seam_at or sv[1] in seam_at or sv[0] == sv[1]:
            raise Refuse('seams collide')
        se = len(E2); E2.append((sv[0], sv[1])); seam_at[sv[0]] = (se, sv[1]); seam_at[sv[1]] = (se, sv[0])
        if abs(SV[sv[0]] - SV[sv[1]]) * K.r < 1e-4:
            raise Refuse('seam of no length')
        C2[str(se)] = [float(c) for c in K.X(ps, (SV[sv[0]] + SV[sv[1]]) / 2)]

    # new edges: every run piece -> line / arc / spline
    kinds = Counter(); new_of = {}; out_b = {}; dev_nb = 0.0

    def make_edge(R, pa, pb, xa, xb):
        nonlocal dev_nb
        Pa = np.round(V2[xa], 7); Pb = np.round(V2[xb], 7)
        ne = len(E2); E2.append((xa, xb)); out_b[xa] = (ne, xb)
        if R['rule']:                                         # along a meridian circle
            sa, sb = SV[xa], SV[xb]; pm = pa + (pb - pa) / 2
            dev_nb = max(dev_nb, max(abs(B.sres(R['g'], K.X(pm, sa + (sb - sa) * x))) for x in (0.25, 0.5, 0.75)))
            C2[str(ne)] = [float(c) for c in K.X(pm, (sa + sb) / 2)]; kinds['meridian arc'] += 1; return ne

        def exact(p):
            return K.Xs(p, curve_ts(R, p))
        ps = np.linspace(pa, pb, 17); pts = exact(ps); pts[0] = Pa; pts[-1] = Pb
        dev_nb = max(dev_nb, float(mts_fast.surf_max(*B.sk(R['g']), np.ascontiguousarray(pts[1:-1]))))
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
            u = np.linspace(0, 1, n); pts = exact(pa + (pb - pa) * u); pts[0] = Pa; pts[-1] = Pb
            sp = make_interp_spline(u, pts, k=3)
            um = (u[:-1] + u[1:]) / 2
            err = float(np.linalg.norm(sp(um) - exact(pa + (pb - pa) * um), axis=1).max())
            if err < SPL:
                break
            if n > 1100:
                raise Refuse('edge curve against a %s does not converge (%.1e mm)' % (B.kind(R['g']), err))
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
    cen = [float(c) for c in K.o + K.tc * K.a]
    surf = {'sphere': {'o': cen, 'r': float(K.r)}} if K.R == 0 else \
           {'torus': {'o': cen, 'a': [float(c) for c in K.a], 'R': float(K.R), 'r': float(K.r)}}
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
        newF.append({'o': [float(c) for c in K.o], 'n': n0, 'loops': [loop], 'area': 0.0, 'rev': bool(K.sg < 0), **copy.deepcopy(surf)})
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
    eased = set()
    for x in newpos:                                          # a kept spline edge ends on a corner that moved: take its end along
        for e in (B.inc[x] if x < len(V) else ()):
            m = C2.get(str(e))
            if isinstance(m, dict) and 'ell' in m and e not in new_of and e not in inner and np.linalg.norm(newpos[x] - V[x]) > ELL:
                dm = float(np.linalg.norm(newpos[x] - V[x]))
                if dm > ELLMOVE:
                    raise Refuse('would move the end of an ellipse edge by %.4f mm' % dm)
                # small move: the edge becomes a spline along the same ellipse, eased onto the moved corner(s)
                c_, n_, M_, R_, r_, t0, t1 = m['ell']; c_ = np.array(c_, float); n_ = np.array(n_, float); M_ = np.array(M_, float)
                i_, j_ = E[e]; u = np.linspace(0, 1, 33); pts = None
                for W in (np.cross(n_, M_), np.cross(M_, n_)):
                    q = np.array([c_ + R_ * math.cos(s) * M_ + r_ * math.sin(s) * W for s in t0 + (t1 - t0) * u])
                    for qq in (q, q[::-1]):
                        if np.linalg.norm(qq[0] - V[i_]) < 2e-3 and np.linalg.norm(qq[-1] - V[j_]) < 2e-3:
                            pts = qq.copy()
                if pts is None:
                    raise Refuse('would move the end of an ellipse edge by %.4f mm' % dm)
                di = (newpos[i_] - V[i_]) if i_ in newpos else (V[i_] - pts[0])
                dj = (newpos[j_] - V[j_]) if j_ in newpos else (V[j_] - pts[-1])
                if max(np.linalg.norm(di), np.linalg.norm(dj)) > ELLMOVE:
                    raise Refuse('would move the end of an ellipse edge by %.4f mm' % max(np.linalg.norm(di), np.linalg.norm(dj)))
                pts += np.outer(1 - u, di) + np.outer(u, dj)
                pts[0] = newpos.get(i_, V[i_]); pts[-1] = newpos.get(j_, V[j_])
                sp = make_interp_spline(u, pts, k=3); cp = sp.c.copy(); cp[0] = pts[0]; cp[-1] = pts[-1]
                C2[str(e)] = {'spl': {'cp': [[round(float(c), 9) for c in p] for p in cp], 'kn': [float(k_) for k_ in sp.t], 'deg': 3}}
                eased.add(e); continue
            if e in eased:
                continue
            if isinstance(m, dict) and 'spl' in m and e not in new_of and e not in inner:
                if np.linalg.norm(newpos[x] - V[x]) > 1e-3:
                    raise Refuse('would move the end of a curved edge by %.4f mm' % np.linalg.norm(newpos[x] - V[x]))
                cp = [list(c) for c in m['spl']['cp']]
                cp[0 if E[e][0] == x else -1] = [round(float(c), 7) for c in newpos[x]]
                C2[str(e)] = {'spl': dict(m['spl'], cp=cp)}
    em = {e: i for i, e in enumerate(ue)}; uv = sorted({x for e in ue for x in E2[e]}); vm = {x: i for i, x in enumerate(uv)}
    nbod = dict(B.b, V=[[round(float(c), 7) for c in V2[x]] for x in uv], E=[[vm[E2[e][0]], vm[E2[e][1]]] for e in ue],
                C={str(em[int(e)]): m for e, m in C2.items() if int(e) in em},
                F=[dict(f, loops=[[[em[e], bool(oo)] for e, oo in L] for L in f['loops']]) for f in F2])
    ed = ', '.join('%d %s%s' % (c, k, '' if c == 1 else 's') for k, c in sorted(kinds.items()))
    msg = '%d facets -> %d %s face%s (%s), edges: %s + %d seam%s, corners moved <= %.3f mm, neighbours within %.4f mm' % (
        len(G), len(newF), 'sphere' if K.R == 0 else 'torus', '' if len(newF) == 1 else 's', how, ed, len(seam_at) // 2, '' if len(seam_at) == 2 else 's', mv, max(off, dev_nb))
    return nbod, msg, G


def run_body(b):
    log = []; st = {'done': set(), 'found': [], 'axes': None}
    for _ in range(300):
        B = Body(b); hit = None
        for G, K, how in find(B, st):
            P = B.V[gverts(B, G)]; K.centre(P); th, rho, phi = K.coords(P)
            if K.R == 0 and rho.min() < 0.05:                 # ball patch that reaches the pole: any axis through the
                c = K.o + K.tc * K.a; m = B.N[sorted(G)].mean(0); m /= np.linalg.norm(m)   # centre will do, take one that
                a2 = K.a - (K.a @ m) * m                      # has the patch on its equator
                if np.linalg.norm(a2) > 0.2:
                    a2 /= np.linalg.norm(a2); K = Tor(c - (c @ a2) * a2, a2, float(c @ a2), 0.0, K.r, K.sg); K.centre(P)
                    th, rho, phi = K.coords(P); how += ', turned off the pole'
            ps = np.sort(phi); gap = float(np.diff(np.r_[ps, ps[0] + 2 * math.pi]).max()); sweep = 360 - math.degrees(gap)
            tube = math.degrees(float(np.ptp(th)))
            tag = ('ball r %.3f' % K.r if K.R == 0 else 'fillet R %.3f r %.3f' % (K.R, K.r)) + ' (%s, %.0f deg round the tube)' % (
                'convex' if K.sg > 0 else 'concave', tube)
            try:
                if sweep < MINSWEEP or tube < MINTUBE or math.radians(tube) * K.r < MINLEN or math.radians(sweep) * rho.max() < MINLEN:
                    raise Refuse('too small to call a fillet (%.0f deg sweep)' % sweep)
                if 0 < K.R < K.r and not SPINDLE:
                    raise Refuse('tube wider than the ring (R < r)')
                hit, msg, G2 = convert(B, G, K, how)
                nf = [f for f in hit['F'] for k in [f.get('torus') or f.get('sphere')]
                      if k and abs(k['r'] - K.r) < 1e-6 and abs(k.get('R', 0.0) - K.R) < 1e-6]
                fa = mts_check.facet_area(B.V, B.E, B.F, G) if len(nf) == 1 else None
                for f in nf:                                  # outline folds over itself -> Fusion makes a wrong face
                    good, why, _ = mts_check.outline(hit, f, fa)
                    if not good:
                        hit = None
                        raise Refuse(why)
                why = mts_check.worse(b, G2, hit, range(len(b['F']) - len(G2), len(hit['F'])))
                if why:
                    hit = None; raise Refuse(why)
            except Refuse as r:
                line = '%s: %d facets, %s, kept faceted' % (tag, len(G), r)
                if line not in log:
                    log.append(line)
                continue
            log.append('%s: %s' % (tag, msg)); break
        if hit is None:
            break
        # what was looked at stays looked at, except near the conversion (its facets and the faces next to them changed)
        Q = B.V[sorted({x for g in G2 for h in ({g} | {h for e, _ in B.F[g]['loops'][0] for h in B.ef[e]}) for x in B.fv(h)})]
        lo, hi = Q.min(0) - 1.0, Q.max(0) + 1.0; inb = ((B.V >= lo) & (B.V <= hi)).all(1); near = set(G2) | set(G)
        for g in range(len(B.F)):
            if g not in near and B.flat(g) and inb[B.fv(g)].any():
                near.add(g)
        old = [g0 for g0 in st['found'] if not g0 & near]
        st['done'] -= near.union(*[g0 for g0 in st['found'] if g0 & near])
        new = {g: i for i, g in enumerate(g for g in range(len(B.F)) if g not in G2)}
        st['done'] = {new[g] for g in st['done'] if g in new}
        st['found'] = [{new[g] for g in g0} for g0 in old]
        b = hit
    return b, log


def run(J):
    rep = []
    for bi, b in enumerate(J['bodies']):
        keep = pickle.loads(pickle.dumps(b, -1))
        try:
            nb_, log = run_body(b)
        except Exception as ex:                               # never make things worse: this body stays as it came in
            nb_, log = keep, ['torus step failed (%s: %s), body left unchanged' % (type(ex).__name__, ex)]
        J['bodies'][bi] = nb_
        rep += ['%s: %s' % (nb_.get('name', bi), l) for l in log]
    J['torus_report'] = rep
    stale = []                                                # groups the cone step gave up on that are fillet strips:
    for r in J.get('taper_refused', []):                      # their "kept faceted" line is no longer true
        try:
            B = Body(J['bodies'][r['b']]); P = np.array(r['P'], float)
            for g, f in enumerate(B.F):
                if ('torus' in f or 'sphere' in f) and np.mean([abs(B.sres(g, p)) < 0.06 for p in P]) >= 0.8:
                    stale.append(r['line']); break
        except Exception:
            pass
    J['stale_lines'] = stale
    return J


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('body'); ap.add_argument('-o', required=True)
    a = ap.parse_args(); raw = open(a.body).read()
    try:
        J = run(json.loads(raw)); out = json.dumps(J)
    except Exception as ex:                                   # on any failure the input goes out unchanged
        J = json.loads(raw); J['torus_report'] = ['torus step failed (%s: %s), input passed through' % (type(ex).__name__, ex)]
        out = json.dumps(J)
    open(a.o, 'w').write(out); print('\n'.join(J['torus_report']))
