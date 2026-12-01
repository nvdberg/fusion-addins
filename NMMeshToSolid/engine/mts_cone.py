"""Faceted chamfers / countersinks -> true cones (NM Mesh to Solid).  Runs on the output of mts_cyl.py.

A chamfer or countersink shares its axis with the cylinder it touches, so the axis is taken from that cylinder.
A patch is accepted only if its corners sit on exactly two levels along the axis (two circles); the ring edges become
arcs, inner facet corners disappear, full rings are split into sectors.  Anything else is left faceted and reported.

  python mts_cone.py body_cyl.json -o body_cone.json
"""
import sys, json, math, argparse
from collections import defaultdict
import numpy as np
import mts_check

TOL, MOVE = 0.03, 0.10                                        # mm: fit of corners to the cone / largest corner move


def frame(a):
    t = np.array([1.0, 0, 0]) if abs(a[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(a, t); u /= np.linalg.norm(u)
    return u, np.cross(a, u)


def ends(E, e, o):
    i, j = E[e]
    return (j, i) if o else (i, j)


def one(b, o, a, r, log, TOL=TOL):
    """Try every cone touching the cylinders on this axis. Returns a new body or None if nothing changed."""
    V = np.array(b['V'], float); E = [tuple(e) for e in b['E']]; F = b['F']
    ef = defaultdict(list)
    for fi, f in enumerate(F):
        for L in f['loops']:
            for e, _ in L:
                ef[e].append(fi)
    coax = {fi for fi, f in enumerate(F) if 'cyl' in f and abs(np.dot(f['cyl']['a'], a)) > 0.99999
            and np.linalg.norm(np.cross(np.array(f['cyl']['o']) - o, a)) < 1e-3 and abs(f['cyl']['r'] - r) < 1e-4}
    u, v = frame(a)

    def cyl_c(P):
        d = np.atleast_2d(P) - o
        return d @ a, np.hypot(d @ u, d @ v), np.arctan2(d @ v, d @ u)

    def fv(fi):
        return sorted({x for L in F[fi]['loops'] for e, _ in L for x in E[e]})

    def flat(fi):
        return 'cyl' not in F[fi] and 'cone' not in F[fi] and len(F[fi]['loops']) == 1

    seeds = {g for fi in coax for L in F[fi]['loops'] for e, _ in L for g in ef[e]
             if flat(g) and 0.08 < abs(np.dot(F[g]['n'], a)) < 0.985}
    done = set()
    for s in sorted(seeds):
        if s in done:
            continue
        n0 = np.array(F[s]['n']); q0 = float(n0 @ a)
        tt, rr, ph = cyl_c(V[fv(s)])
        cen = V[fv(s)].mean(0); dc = cen - o; er = dc - (dc @ a) * a
        if np.linalg.norm(er) < 1e-6:
            continue
        er /= np.linalg.norm(er); sg = np.sign(n0 @ er)
        if sg == 0 or np.ptp(tt) < 0.02:
            continue
        # rho = A + B t; tangent-plane slope from the facet normal
        B_ = -q0 / (sg * math.sqrt(1 - q0 * q0)); A_ = float(np.mean(rr - B_ * tt))

        def ok(g):
            n = np.array(F[g]['n'])
            if not flat(g) or abs(n @ a - q0) > 0.03:
                return False
            P = V[fv(g)]; t, rho, _ = cyl_c(P)
            if np.abs(rho - A_ - B_ * t).max() > TOL:
                return False
            mids = np.array([(V[E[e][0]] + V[E[e][1]]) / 2 for e, _ in F[g]['loops'][0]]); t, rho, _ = cyl_c(mids)
            if np.abs(rho - A_ - B_ * t).max() > 0.08:        # wide flat land, not a cone facet
                return False
            c = P.mean(0) - o; e_ = c - (c @ a) * a; e_ /= max(np.linalg.norm(e_), 1e-9)
            return sg * (n @ e_) / math.sqrt(max(1e-9, 1 - (n @ a) ** 2)) > math.cos(math.radians(20))
        if not ok(s):
            continue
        G = {s}; st = [s]
        while st:
            f = st.pop()
            for e, _ in F[f]['loops'][0]:
                for g in ef[e]:
                    if g not in G and ok(g):
                        G.add(g); st.append(g)
        done |= G
        tag = 'cone r %.3f %.0f deg' % (r, math.degrees(math.atan(abs(B_))))
        if len(G) < 4:
            continue
        # boundary edges, two levels
        cnt = defaultdict(int)
        for g in G:
            for e, _ in F[g]['loops'][0]:
                cnt[e] += 1
        bd = {e for e, c in cnt.items() if c == 1}
        bv = sorted({x for e in bd for x in E[e]})
        allv = sorted({x for g in G for x in fv(g)})
        t, rho, phi = cyl_c(V[allv]); T = dict(zip(allv, t)); RH = dict(zip(allv, rho)); PH = dict(zip(allv, phi))
        tmid = (t.min() + t.max()) / 2
        lev = {x: int(T[x] > tmid) for x in allv}
        if any(np.ptp([T[x] for x in allv if lev[x] == k]) > 0.06 for k in (0, 1)):
            log.append('%s: %d facets not between two circles, kept faceted' % (tag, len(G))); continue
        Tl = [float(np.mean([T[x] for x in allv if lev[x] == k])) for k in (0, 1)]
        Rl = [float(np.mean([RH[x] for x in allv if lev[x] == k])) for k in (0, 1)]
        ring = {0: [], 1: []}; side = []; bad = None; nb = {}
        for e in sorted(bd):
            g = [x for x in ef[e] if x not in G]
            if len(g) != 1:
                bad = 'open edge'; break
            nb[e] = g[0]; i, j = E[e]
            if lev[i] != lev[j]:
                side.append(e); continue
            k = lev[i]; f = F[g[0]]
            if g[0] in coax:
                Rl[k] = r
            elif 'cyl' not in f and 'cone' not in f and abs(np.dot(f['n'], a)) > 0.9999:
                Tl[k] = float((np.array(f['o']) - o) @ a) / 1.0
            else:
                bad = 'ring does not end on a square face or its own cylinder'; break
            ring[k].append(e)
        if bad or len(side) not in (0, 2) or not ring[0] or not ring[1]:
            log.append('%s: %d facets, %s, kept faceted' % (tag, len(G), bad or '%d side edges' % len(side))); continue
        beta = (Rl[1] - Rl[0]) / (Tl[1] - Tl[0])
        # order every ring by angle
        sgn = None; chains = {}
        for k in (0, 1):
            adj = defaultdict(list)
            for e in ring[k]:
                adj[E[e][0]].append(e); adj[E[e][1]].append(e)
            starts = [x for x in adj if len(adj[x]) == 1]
            if (side and len(starts) != 2) or (not side and starts) or any(len(x) > 2 for x in adj.values()):
                bad = 'ring not one chain'; break
            x = starts[0] if starts else min(adj); seq = [x]; used = set()
            while True:
                nx = [e for e in adj[x] if e not in used]
                if not nx:
                    break
                e = nx[0]; used.add(e); x = E[e][1] if E[e][0] == x else E[e][0]; seq.append(x)
                if not starts and x == seq[0]:
                    break
            if len(used) != len(ring[k]):
                bad = 'ring in pieces'; break
            un = np.unwrap([PH[x] for x in seq])
            if un[-1] < un[0]:
                seq = seq[::-1]
            chains[k] = seq
        if bad:
            log.append('%s: %d facets, %s, kept faceted' % (tag, len(G), bad)); continue
        inner_e = set(cnt) - bd
        inc = defaultdict(set)
        for e, (i, j) in enumerate(E):
            if e in ef:
                inc[i].add(e); inc[j].add(e)
        ringset = set(ring[0]) | set(ring[1])
        hard = {x for k in (0, 1) for x in chains[k] if inc[x] - inner_e - ringset}
        newpos = {}

        def at(k, ang):
            return o + Tl[k] * a + Rl[k] * (math.cos(ang) * u + math.sin(ang) * v)
        kc = 0 if any(nb[e] in coax for e in ring[0]) else 1   # ring on the cylinder rules the split angles
        ko = 1 - kc
        ang_of = {}
        for k in (0, 1):
            for x in chains[k]:
                if x in hard:
                    ang_of[x] = PH[x]
        splits = []                                           # (vertex on ring kc, vertex on ring ko)
        if side:
            for e in side:
                i, j = E[e]; x, y = (i, j) if lev[i] == kc else (j, i)
                ang_of[y] = ang_of[x] = PH[x]; splits.append((x, y))
            ends_ok = {chains[kc][0], chains[kc][-1]} == {p[0] for p in splits} and {chains[ko][0], chains[ko][-1]} == {p[1] for p in splits}
            if not ends_ok:
                log.append('%s: %d facets, side edges do not close the patch, kept faceted' % (tag, len(G))); continue
        else:
            C1 = chains[kc][:-1]; C2 = chains[ko][:-1]
            H = [x for x in C1 if x in hard]
            if len(H) < 2:
                H = [C1[i * len(C1) // 3] for i in range(3)]
            used2 = set(); fail = False
            for x in H:
                soft = [y for y in C2 if y not in hard and y not in used2]
                if not soft:
                    fail = True; break
                y = min(soft, key=lambda y: abs(math.remainder(PH[y] - PH[x], 2 * math.pi)))
                used2.add(y); ang_of[x] = PH[x]; ang_of[y] = PH[x]; splits.append((x, y))
            gaps = np.diff(sorted(PH[x] for x in H) + [min(PH[x] for x in H) + 2 * math.pi])
            if fail or len(H) < 2 or gaps.max() > math.radians(300):
                log.append('%s: ring could not be split, kept faceted' % tag); continue
        keepv = hard | {x for p in splits for x in p}
        for x in keepv:
            newpos[x] = at(lev[x], ang_of[x])
        mv = max(np.linalg.norm(newpos[x] - V[x]) if x in hard else 0.0 for x in keepv)
        off = 0.0
        for x in keepv:                                       # faces that stay must still hold the moved corner
            for e in inc[x]:
                for g in ef[e]:
                    if g in G:
                        continue
                    f = F[g]
                    if 'cyl' in f:
                        d = newpos[x] - np.array(f['cyl']['o']); ca = np.array(f['cyl']['a']); d = d - (d @ ca) * ca
                        off = max(off, abs(np.linalg.norm(d) - f['cyl']['r']))
                    elif 'cone' not in f:
                        off = max(off, abs((newpos[x] - np.array(f['o'])) @ np.array(f['n'])))
        if mv > MOVE or off > 0.02:
            log.append('%s: %d facets, corners move %.2f mm / %.3f mm off a neighbour, kept faceted' % (tag, len(G), mv, off)); continue
        # new edges: one arc per run between kept vertices and same neighbour face
        E2 = list(E); C2_ = dict(b.get('C', {})); run_of = {}; V2 = V.copy()
        for x, p in newpos.items():
            V2[x] = p
        ring_arcs = {0: [], 1: []}; fail = False
        for k in (0, 1):
            seq = chains[k]
            if not side:                                      # start the closed ring at a split vertex
                base = seq[:-1]; s0 = next(i for i, x in enumerate(base) if x in {p[0] if k == kc else p[1] for p in splits})
                seq = base[s0:] + base[:s0] + [base[s0]]
            ebp = {frozenset(E[e]): e for e in ring[k]}
            idx = [i for i, x in enumerate(seq) if x in keepv]
            for i0, i1 in zip(idx[:-1], idx[1:]):
                es = [ebp[frozenset((seq[i], seq[i + 1]))] for i in range(i0, i1)]
                if len({nb[e] for e in es}) != 1:
                    fail = True
                p0 = ang_of[seq[i0]]; p1 = ang_of[seq[i1]]; dphi = (p1 - p0) % (2 * math.pi)
                if dphi < 1e-6:
                    dphi = 2 * math.pi; fail = True
                ne = len(E2); E2.append((seq[i0], seq[i1]))
                C2_[str(ne)] = [float(c) for c in at(k, p0 + dphi / 2)]
                for e in es:
                    run_of[e] = (ne, seq[i0])
                ring_arcs[k].append((seq[i0], seq[i1], ne))
        if fail:
            log.append('%s: ring runs broken, kept faceted' % tag); continue
        pairs = {p[0]: p[1] for p in splits}; side_e = {}
        for x, y in splits:
            e = next((e for e in side if set(E[e]) == {x, y}), None)
            if e is None:
                e = len(E2); E2.append((x, y))
            side_e[x] = e
        # sectors between consecutive splits (counter-clockwise about a)
        order = [x for x, _, _ in ring_arcs[kc] if x in pairs]
        if side:
            sectors = [(chains[kc][0], chains[kc][-1])]
        else:
            sectors = list(zip(order, order[1:] + order[:1]))

        def walk(k, s_, t_):
            out = []; x = s_; arcs = {p: (q, e) for p, q, e in ring_arcs[k]}
            while True:
                q, e = arcs[x]; out.append((e, x, q)); x = q
                if x == t_:
                    return out
        al = math.atan(beta); newF = []
        for x0, x1 in sectors:
            lo = walk(kc, x0, x1); hi = walk(ko, pairs[x0], pairs[x1])
            cyc = lo + [(side_e[x1], x1, pairs[x1])] + [(e, q, p) for e, p, q in hi[::-1]] + [(side_e[x0], pairs[x0], x0)]
            # cyc runs kc ring forward (ccw about a).  Outward normal: sg*radial.  For lev kc below ko this is CCW from outside.
            fwd = (sg > 0) == (kc == 0)
            if not fwd:
                cyc = [(e, q, p) for e, p, q in cyc[::-1]]
            loop = [[e, E2[e][0] != p] for e, p, q in cyc]
            newF.append({'o': list(map(float, o)), 'n': [float(c) for c in n0], 'loops': [loop], 'rev': bool(sg < 0),
                         'cone': {'o': [float(c) for c in o + Tl[0] * a], 'a': [float(c) for c in a], 'r': Rl[0], 'half': al}})

        def rewrite(L):
            n = len(L); key = [run_of[e][0] if e in run_of else -1 - i for i, (e, _) in enumerate(L)]
            k0 = next((i for i in range(n) if key[i] != key[i - 1]), 0); out = []; prev = None
            for i in range(n):
                e, oo = L[(k0 + i) % n]
                if e in run_of:
                    ne, p0 = run_of[e]
                    if ne != prev:
                        out.append([ne, ends(E, e, oo)[0] != p0])
                    prev = ne
                else:
                    out.append([e, oo]); prev = None
            return out
        F2 = [dict(f, loops=[rewrite(L) for L in f['loops']]) for fi, f in enumerate(F) if fi not in G] + newF
        use = defaultdict(int)
        for f in F2:
            for L in f['loops']:
                for e, oo in L:
                    use[(e, bool(oo))] += 1
        ue = sorted({e for e, _ in use})
        if any(use[(e, False)] != 1 or use[(e, True)] != 1 for e in ue):
            log.append('%s: edges would not match up, kept faceted' % tag); continue
        em = {e: i for i, e in enumerate(ue)}; uv = sorted({x for e in ue for x in E2[e]}); vm = {x: i for i, x in enumerate(uv)}
        nbod = dict(b, V=[[round(float(c), 7) for c in V2[x]] for x in uv], E=[[vm[E2[e][0]], vm[E2[e][1]]] for e in ue],
                    C={str(em[int(e)]): m for e, m in C2_.items() if int(e) in em},
                    F=[dict(f, loops=[[[em[e], bool(oo)] for e, oo in L] for L in f['loops']]) for f in F2])
        why = mts_check.worse(b, G, nbod, range(len(F2) - len(newF), len(F2)))
        if why:
            log.append('%s: %s, kept faceted' % (tag, why)); continue
        log.append('%s: %d facets -> %d cone face%s, r %.3f / %.3f, corners moved <= %.3f mm' % (
            tag, len(G), len(newF), 's' if len(newF) > 1 else '', Rl[0], Rl[1], mv))
        return nbod
    return None


def run(J):
    rep = []
    for bi, b in enumerate(J['bodies']):
        log = []; tried = set()
        while True:
            hit = None
            for f in b['F']:
                if 'cyl' not in f:
                    continue
                c = f['cyl']; o = np.array(c['o']); a = np.array(c['a'])
                key = (tuple(np.round(o - (o @ a) * a, 3)), tuple(np.round(a, 4)), round(c['r'], 3))
                if key in tried:
                    continue
                for tl in (0.004, TOL):                        # exact facets first, then a looser fit for coarse meshes
                    l2 = []; hit = one(b, o, a, c['r'], l2, tl)
                    if hit is not None:
                        break
                if hit is not None:
                    log += l2[-1:]; b = hit; break
                log += l2; tried.add(key)
            if hit is None:
                break
        J['bodies'][bi] = b
        rep += ['%s: %s' % (b.get('name', bi), l) for l in log]
    J['cone_report'] = rep
    return J


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('body'); ap.add_argument('-o', required=True)
    a = ap.parse_args(); J = run(json.load(open(a.body))); open(a.o, 'w').write(json.dumps(J)); print('\n'.join(J['cone_report']))
