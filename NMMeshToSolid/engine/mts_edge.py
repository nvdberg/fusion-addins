#!/usr/bin/env python
"""mts_edge.py: edge fillets / chamfers -> sharp edges + a list of real features.  Runs right after mts_facets.py.

A fillet or chamfer on the edge between a flat face P and walls that stand square on P (the common case: the end
edges of an extruded part, a chamfered hole) shows up in the facets as a band of small faces between P and the walls.
Here that band is recognised, measured (radius / chamfer distance) and REMOVED: the walls are run on to P's plane, so
the body gets its sharp edge back.  The later steps then see simple walls, and the add-in puts a true Fusion fillet /
chamfer of the measured size on the listed edges.

Rules (never make things worse):
  - walls next to the band must be square to P; the band must end on P, on the walls, or on one flat cap face per end;
  - the cross-section must be a quarter circle of one radius (fillet) or a 45 degree line (equal chamfer);
  - after the change every edge must still join exactly two faces and every touched face must still be flat;
  - anything else: the band is left alone.  On any error the body is passed through unchanged.

Output: the same JSON with the changed bodies; top level 'edge_features' = [{body, kind, size, segs, sharp_vol}],
segs = the sharp edge as line pieces [[x, y, z], [x, y, z]] (mm).
"""
import argparse, copy, json, math, pickle
from collections import defaultdict
import numpy as np
import mts_check

SQ = 0.03                                  # |cos| below this: a wall is square to P
TOP = 0.9995                               # cos above this: still P's own plane
AMIN = 2.0                                 # mm2: smallest face tried as P
NMAX = 60                                  # largest faces tried as P per body
FLAT = 0.01                                # mm: touched faces must stay this flat
WHY = []                                   # why a band was left alone (debug / report)
STRAIGHT = 2e-5                            # mm: a corner this close to the line of its two edges is on it
PASS = 0.97                                # share of band corners that must fit the cross-section


def _maps(b):
    ef = defaultdict(list)
    for fi, f in enumerate(b['F']):
        for L in f['loops']:
            for e, o in L:
                ef[e].append((fi, o))
    return ef


def _lv(E, L):
    return [E[e][1] if o else E[e][0] for e, o in L]


def _varea(V, E, f):
    a = np.zeros(3)
    for L in f['loops']:
        P = V[_lv(E, L)]
        a += 0.5 * np.cross(P, np.roll(P, -1, axis=0)).sum(0)
    return a


def _vareas(V, E, F):
    """_varea of every face, (nF, 3), and the first corner of every face."""
    E = np.asarray(E, int); ul = []; fl = []; st = []; first = np.zeros(len(F), int); nu = 0
    for fi, f in enumerate(F):
        for k, L in enumerate(f['loops']):
            st.append((nu, len(L)))
            for e, o in L:
                ul.append(E[e, 1] if o else E[e, 0]); fl.append(fi)
            if k == 0:
                first[fi] = ul[nu]
            nu += len(L)
    u = np.array(ul, int); nx = np.arange(1, nu + 1)
    for s, n in st:
        nx[s + n - 1] = s
    A = np.zeros((len(F), 3)); np.add.at(A, np.array(fl, int), 0.5 * np.cross(V[u], V[u[nx]]))
    return A, first


def volume(b):
    V = np.array(b['V'], float); A, first = _vareas(V, b['E'], b['F'])
    return abs(float((V[first] * A).sum())) / 3.0


def _segdist(Q, A, B):
    """Distance of every point Q[i] to the nearest of the segments A[j]-B[j]."""
    d = B - A; L2 = np.maximum((d * d).sum(1), 1e-18)
    t = np.clip(((Q[:, None, :] - A[None]) * d[None]).sum(2) / L2[None], 0.0, 1.0)
    return np.linalg.norm(Q[:, None, :] - (A[None] + t[:, :, None] * d[None]), axis=2).min(1)


def _snap(r):
    for step in (0.5, 0.25, 0.1, 0.05):
        q = round(r / step) * step
        if q > 0 and abs(q - r) <= max(0.004, 0.012 * r):
            return round(q, 4)
    return round(r, 2)


def _tidy(loops, E2, V2):
    """Drop corners that sit on a straight edge between the same two faces (left over where a band ended)."""
    inc = defaultdict(set)
    for L in loops.values():
        for LL in L:
            for e, _ in LL:
                inc[E2[e][0]].add(e); inc[E2[e][1]].add(e)
    R = set()
    for v, es in inc.items():
        if len(es) == 2:
            e1, e2 = es
            a = [x for x in E2[e1] if x != v][0]; b = [x for x in E2[e2] if x != v][0]
            d1 = V2[v] - V2[a]; d2 = V2[b] - V2[v]; l1, l2 = np.linalg.norm(d1), np.linalg.norm(d2)
            # straight on, or folded back over itself (the band's end lay on a face that ends in line with P: the outline
            # would run out and back with no width, which Fusion triangulates wrongly)
            if a != b and np.linalg.norm(np.cross(d1, d2)) <= max(1e-7 * l1 * l2, STRAIGHT * max(l1, l2)):
                R.add(v)
    if not R:
        return loops
    new = {}
    for fi, L in loops.items():
        out = []
        for LL in L:
            ends = [(E2[e][1], E2[e][0]) if o else (E2[e][0], E2[e][1]) for e, o in LL]
            k0 = next((k for k, (s, _) in enumerate(ends) if s not in R), None)
            if k0 is None:
                out.append(LL); continue
            LL = LL[k0:] + LL[:k0]; ends = ends[k0:] + ends[:k0]; res = []; k = 0
            while k < len(LL):
                j = k
                while ends[j][1] in R:
                    j += 1
                if j == k:
                    res.append(LL[k])
                else:
                    a, b = ends[k][0], ends[j][1]; key = (min(a, b), max(a, b))
                    if key not in new:
                        new[key] = len(E2); E2.append([a, b])
                    e = new[key]; res.append([e, E2[e][0] != a])
                k = j + 1
            out.append(res)
        loops[fi] = out
    return loops


CROSSED = set()                                               # bands left alone because an outline would cross itself
_LAST = [None, None]                                          # body, its arrays (try_plane looks at many planes of one body)


def _full_step(c, P, cosn, ef, E, F, W):
    """True when the first or last row of band c turns a whole step from the face next to it: then that 'flat' face is one
    more facet of the same arc (a plain cylinder).  A real fillet starts and ends half a step off its flat faces."""
    th = {f: math.degrees(math.acos(max(-1.0, min(1.0, cosn[f])))) for f in c}; lo = []; hi = []
    for f in c:
        gs = [g for e, _ in F[f]['loops'][0] for g, _ in ef[e] if g != f]
        up = [th[g] - th[f] for g in gs if g in th and th[g] - th[f] > 0.5]; dn = [th[f] - th[g] for g in gs if g in th and th[f] - th[g] > 0.5]
        if P in gs and up:
            lo.append(th[f] / max(up))
        if dn and any(e in W for e, _ in F[f]['loops'][0]):
            hi.append((90.0 - th[f]) / max(dn))
    return any(x and 0.8 < np.median(x) < 1.25 for x in (lo, hi))


def try_plane(b, P, skip=()):
    """Bands (edge fillets / chamfers) around the flat face P.  Returns (new body, features, faces removed) or None."""
    if _LAST[0] is not b:
        _LAST[:] = [b, (np.array(b['V'], float), _maps(b), np.array([f['n'] for f in b['F']], float))]
    V, ef, N = _LAST[1]; E = b['E']; F = b['F']
    n = N[P]; o = V[_lv(E, F[P]['loops'][0])[0]]
    cosn = N @ n
    isband = lambda g: g != P and len(F[g]['loops']) == 1 and SQ < cosn[g] < TOP
    other = lambda e, f: [g for g, _ in ef[e] if g != f]
    st = [g for L in F[P]['loops'] for e, _ in L for g in other(e, P) if isband(g)]
    band = set(st)
    while st:
        f = st.pop()
        for e, _ in F[f]['loops'][0]:
            for g in other(e, f):
                if g not in band and isband(g):
                    band.add(g); st.append(g)
    if not band:
        return None
    h = -(V - o) @ n; Q = V + h[:, None] * n[None]            # depth under P, and the corner dropped onto P
    comps = []; left = set(band)
    while left:
        s = left.pop(); c = {s}; st = [s]
        while st:
            f = st.pop()
            for e, _ in F[f]['loops'][0]:
                for g in other(e, f):
                    if g in left:
                        left.discard(g); c.add(g); st.append(g)
        comps.append(c)
    cands = []
    for c in comps:
        cv = sorted({v for f in c for e, _ in F[f]['loops'][0] for v in E[e]})
        fid = '%s|%s' % (','.join('%.2f' % x for x in list(n) + [float(n @ o)]), ','.join('%.2f' % x for x in V[cv].mean(0)))
        if fid in skip:
            WHY.append('%d faces: skipped on request' % len(c)); continue
        if h[cv].min() < -0.01:
            WHY.append('%d faces: rises above the face' % len(c)); continue
        hmax = float(h[cv].max()); W = []; pv = set(); wallv = set(); ok = True
        for f in c:
            for e, _ in F[f]['loops'][0]:
                gs = other(e, f)
                if len(gs) != 1:
                    ok = False; break
                g = gs[0]
                if g in c:
                    continue
                if g == P:
                    pv.update(E[e]); continue
                if abs(cosn[g]) > SQ:
                    ok = False; break
                wallv.update(E[e])
                d = V[E[e][1]] - V[E[e][0]]
                if abs(d @ n) < 0.3 * np.linalg.norm(d) and min(h[E[e][0]], h[E[e][1]]) > 0.5 * hmax:
                    W.append(e)
            if not ok:
                break
        if not ok or not W or not pv:
            WHY.append('%d faces: ends on a slanted face (ok %s, wall edges %d)' % (len(c), ok, len(W))); continue
        wv = sorted({v for e in W for v in E[e]}); r = float(np.median(h[wv]))
        if r < 0.02 or np.abs(h[wv] - r).max() > max(0.03, 0.06 * r):
            WHY.append('%d faces: wall side not at one depth (%.3f, off by %.3f)' % (len(c), r, np.abs(h[wv] - r).max())); continue
        # cross-section: quarter circle (fillet) or 45 degree line (chamfer)
        A = Q[[E[e][0] for e in W]]; B = Q[[E[e][1] for e in W]]
        s = _segdist(Q[cv], A, B); hc = h[cv]; tol = max(0.02, 0.05 * r)
        fil = np.abs(np.hypot(s - r, hc - r) - r) <= tol
        cha = np.abs(s + hc - r) <= tol
        cs = np.array([cosn[f] for f in c]); one = float(cs.max() - cs.min()) < 0.02   # one slope: a chamfer face
        if one and cha.mean() >= PASS and abs(float(cs.mean()) - math.sqrt(0.5)) < 0.015:
            kind = 'chamfer'
        elif not one and len(c) >= 3 and fil.mean() >= PASS:
            kind = 'fillet'
            if _full_step(c, P, cosn, ef, E, F, set(W)):
                WHY.append('%d faces: part of a longer arc, not a fillet between two flat faces' % len(c)); continue
        else:
            WHY.append('%d faces, depth %.3f: section is no quarter circle (%.0f%%) and no 45 deg line (%.0f%%)' % (
                len(c), r, 100 * fil.mean(), 100 * cha.mean())); continue
        chk = [v for v in cv if h[v] > 0.02]; chk = chk[::max(1, len(chk) // 150)]
        cands.append((c, cv, {'kind': kind, 'size': _snap(r), 'measured': round(r, 4), 'id': fid,
                              'segs': [[Q[E[e][0]].round(6).tolist(), Q[E[e][1]].round(6).tolist()] for e in W],
                              'pts': V[chk].round(5).tolist()}))

    def build(sel):
        gone = set(); moved = set()
        for c, cv, _ in sel:
            gone |= c; moved.update(cv)
        V2 = V.copy()
        for v in moved:
            V2[v] = Q[v]
        # corners that now coincide (a band border that ran straight down a wall) become one
        merge = {}; seen = {}
        near = moved | {v for f in gone for e, _ in F[f]['loops'][0] for g in other(e, f) if g not in gone
                        for L in F[g]['loops'] for e2, _ in L for v in E[e2]}
        for v in sorted(near, key=lambda v: (v in moved, v)):
            k = tuple(np.round(V2[v], 5))
            if k in seen:
                merge[v] = seen[k]
            else:
                seen[k] = v
        mv = lambda v: merge.get(v, v)
        E2 = [[mv(a), mv(c_)] for a, c_ in E]
        live = lambda e: E2[e][0] != E2[e][1]
        U = gone | {P}; uses = []
        for f in U:
            for L in F[f]['loops']:
                for e, o_ in L:
                    if live(e) and not any(g in U for g in other(e, f)):
                        uses.append((e, o_))
        start = defaultdict(list)
        for e, o_ in uses:
            start[E2[e][1] if o_ else E2[e][0]].append((e, o_))
        ploops = []
        while any(start.values()):
            v0 = next(v for v, l in start.items() if l); L = []; v = v0
            while True:
                if not start[v]:
                    return None
                e, o_ = start[v].pop(); L.append([e, o_]); v = E2[e][0] if o_ else E2[e][1]
                if v == v0:
                    break
            ploops.append(L)
        loops = {}
        for fi, f in enumerate(F):
            if fi == P:
                loops[fi] = ploops
            elif fi not in gone:
                loops[fi] = [[[e, o_] for e, o_ in L if live(e)] for L in f['loops']]
        loops = _tidy(loops, E2, V2)
        va = lambda L: 0.5 * np.cross(V2[_lv(E2, L)], np.roll(V2[_lv(E2, L)], -1, axis=0)).sum(0)
        loops[P].sort(key=lambda L: -abs(float(va(L) @ n)))
        # checks: every face still a polygon and flat, every edge joins two faces (once each way), no doubled edges
        touched = moved | set(merge) | set(merge.values())
        cnt = defaultdict(list); pair = {}
        for fi, Ls in loops.items():
            if any(len(L) < 3 for L in Ls):
                return None
            vs = [v for L in Ls for v in _lv(E2, L)]
            if touched & set(vs):
                fn = np.array(F[fi]['n'], float); keepv = [v for v in vs if v not in touched]
                d = (V2[vs] - o) @ n if fi == P else ((V2[vs] - V2[keepv[0]]) @ fn if keepv else np.zeros(1))
                if np.abs(d).max() > FLAT:
                    return None
            for L in Ls:
                for e, o_ in L:
                    cnt[e].append(o_)
        for e, os_ in cnt.items():
            if sorted(os_) != [False, True]:
                return None
            k = tuple(sorted(E2[e]))
            if k in pair:
                return None
            pair[k] = e
        # tidy: drop the removed faces, unused edges and corners; fresh areas
        eu = sorted(cnt); em = {e: i for i, e in enumerate(eu)}
        vu = sorted({v for e in eu for v in E2[e]}); vm = {v: i for i, v in enumerate(vu)}
        out = {k: v for k, v in b.items() if k not in ('V', 'E', 'F')}
        out['V'] = [V2[v].tolist() for v in vu]; out['E'] = [[vm[E2[e][0]], vm[E2[e][1]]] for e in eu]; out['F'] = []
        if out.get('C'):
            out['C'] = {str(em[int(k)]): v for k, v in out['C'].items() if int(k) in em}
        Vn = np.array(out['V'], float)
        fis = sorted(loops); newl = [[[[em[e], o_] for e, o_ in L] for L in loops[fi]] for fi in fis]
        ars = np.sqrt((_vareas(Vn, out['E'], [{'loops': x} for x in newl])[0] ** 2).sum(1)).tolist()
        for fi, lo_, ar in zip(fis, newl, ars):
            f = {k: (v if k == 'loops' else copy.deepcopy(v)) for k, v in F[fi].items()}; f['loops'] = lo_
            vs = [v for L in f['loops'] for v in _lv(out['E'], L)]
            f['area'] = ar; c0 = Vn[vs].mean(0)
            f['o'] = (c0 - ((c0 - o) @ n) * n if fi == P else c0 - ((c0 - Vn[vs[0]]) @ np.array(f['n'], float)) * np.array(f['n'], float)).round(6).tolist()
            out['F'].append(f)
        tv = [vm[v] for v in touched if v in vm]; tv = set(tv)
        why = mts_check.worse(b, sorted(gone), out, [i for i, f in enumerate(out['F']) if any(v in tv for L in f['loops'] for e, _ in L for v in out['E'][e])], at=spots)
        if why:
            WHY.append(why); return None
        return out, [x[2] for x in sel], len(gone)
    cands = [x for x in cands if x[2]['id'] not in CROSSED]
    if not cands:
        return None
    spots = []; r = build(cands)
    while r is None and spots and cands:                      # outlines would cross: leave out the bands that do it
        S = np.array(spots); del spots[:]
        d = [min(float(np.linalg.norm(p[:, None] - S[None], axis=2).min()) for p in (V[x[1]], Q[x[1]])) for x in cands]
        no = [k for k, x in enumerate(d) if x <= max(1e-3, min(d) + 1e-6)]
        CROSSED.update(cands[k][2]['id'] for k in no); cands = [x for k, x in enumerate(cands) if k not in no]
        if not cands:
            return None
        r = build(cands)
    if r is None and len(cands) > 1:                          # one band spoils it: take the bands one at a time
        for x in cands:
            r = build([x])
            if r:
                break
            WHY.append('%d faces: would not close after the change' % len(x[0]))
    elif r is None:
        WHY.append('%d faces: would not close after the change' % len(cands[0][0]))
    return r


def run_body(b, skip=()):
    feats = []; log = []; tried = set()
    for _ in range(4 * NMAX):
        A = np.array([f.get('area', 0.0) for f in b['F']]); done = False
        for P in np.argsort(-A)[:NMAX]:
            P = int(P)
            key = tuple(np.round(b['F'][P]['n'], 4)) + (round(float(np.dot(b['F'][P]['n'], b['F'][P]['o'])), 3), len(feats))
            if A[P] < AMIN or key in tried:
                continue
            tried.add(key)
            r = try_plane(b, P, skip)
            if r:
                b, fs, ng = r; feats += fs; done = True
                for f in fs:
                    ln = sum(math.dist(p, q) for p, q in f['segs'])
                    log.append('edge: %s %.2f mm found (measured %.3f) along %.1f mm of edge, made sharp for a true %s' % (
                        f['kind'], f['size'], f['measured'], ln, f['kind']))
                break
        if not done:
            break
    return b, feats, log


def run(J, skip=()):
    rep = []; allf = []
    for bi, b in enumerate(J['bodies']):
        keep = b; CROSSED.clear()
        try:
            nb, feats, log = run_body(pickle.loads(pickle.dumps(b, -1)), skip)
            if feats:
                sv = volume(nb)
                for f in feats:
                    f['body'] = bi; f['sharp_vol'] = sv
        except Exception as ex:
            nb, feats, log = keep, [], ['edge step failed (%s: %s), body left unchanged' % (type(ex).__name__, ex)]
        J['bodies'][bi] = nb; allf += feats
        rep += ['%s: %s' % (nb.get('name', bi), l) for l in log]
    J['edge_features'] = allf; J['edge_report'] = rep
    return J


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('inp'); ap.add_argument('-o', '--out', required=True)
    ap.add_argument('--skip', default='', help='feature ids to leave alone, separated by ;')
    ap.add_argument('--why', action='store_true')
    a = ap.parse_args()
    J = run(json.load(open(a.inp)), tuple(x for x in a.skip.split(';') if x))
    open(a.out, 'w').write(json.dumps(J))
    print('\n'.join(J['edge_report']))
    if a.why:
        print('\n'.join('  left alone: ' + w for w in WHY))
