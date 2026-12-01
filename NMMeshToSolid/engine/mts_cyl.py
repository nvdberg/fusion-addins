"""Faceted cylinders -> true cylinders (post-process of mts_facets.py bodies).

A run of planar facets that all wrap one axis (shared edges parallel to the axis, normals perpendicular to it,
every corner on one circle) is "obviously a circle". It becomes cylindrical face(s); the edges where it meets a
cap plane square to the axis become true arcs. Faces/edges get extra keys read by mts_core.brep_from_facets:
  face {'cyl': {'o','a','r'}, 'rev': bool}       edge index -> {'arc': mid point}  (body['C'])

  python mts_cyl.py facets.json -o facets_cyl.json [--fold 2,40] [--tol 0.02]
"""
import copy, pickle, sys, json, math, argparse
from collections import defaultdict
import numpy as np
import mts_fast
import mts_check


DRAFT = 0.008                                                 # |n.a| of a drafted wall (0.46 deg)
SEAM_COST = 50
TIGHT, LOOSE_COST = 0.015, 15               # mm: a clean tessellated arc fits this well; bands a loose fit must earn


FITC = {}                                  # arc fits of one body, shared by the loose and the clean pass
HINTS = []                                 # (o, a, r) of round walls this step had to leave faceted: mts_taper.py tries them
ELL_END = 0.05                             # mm: an ellipse edge may not end further than this from its corner

def _copy(b):
    """Deep copy of a body (pickle is several times faster than copy.deepcopy on these nested lists)."""
    return pickle.loads(pickle.dumps(b, -1))


def _solve3(J, y):
    """Least squares for 3 unknowns by the normal equations; the slower SVD route only when they are near singular."""
    M = J.T @ J
    try:
        x = np.linalg.solve(M, J.T @ y)
        if np.isfinite(x).all() and abs(np.linalg.det(M)) > 1e-9 * abs(M[0, 0] * M[1, 1] * M[2, 2]):
            return x
    except np.linalg.LinAlgError:
        pass
    return np.linalg.lstsq(J, y, rcond=None)[0]


def _circle2d(P):
    """Kasa fit + 3 Gauss-Newton steps; P (n,2). Returns c, r, max |d - r|."""
    if mts_fast.HAVE:
        ok, x, y, r, dev = mts_fast.circle2d(np.ascontiguousarray(P, float))
        if ok:
            return np.array([x, y]), r, dev
    P = np.asarray(P, float); m = P.mean(0); Q = P - m; n = len(Q)
    A = np.empty((n, 3)); A[:, :2] = 2 * Q; A[:, 2] = 1.0
    s = _solve3(A, (Q * Q).sum(1))
    c = s[:2]; r = math.sqrt(max(s[2] + c @ c, 1e-12))
    J = np.empty((n, 3)); J[:, 2] = -1.0
    for _ in range(3):
        D = Q - c; d = np.sqrt((D * D).sum(1)); J[:, :2] = -D / d[:, None]
        dx = _solve3(J, r - d); c = c + dx[:2]; r += dx[2]
    D = Q - c; d = np.sqrt((D * D).sum(1))
    return c + m, r, float(np.abs(d - r).max())


def fit_circle(P, fixed=()):
    """Least-squares circle to P (n,2) that passes exactly through 0, 1 or 2 fixed points. Returns c, r, max dev."""
    if not len(fixed):
        return _circle2d(P)
    from scipy.optimize import least_squares
    c0 = _circle2d(P)[0]
    if len(fixed) == 1:
        F0 = np.asarray(fixed[0], float)
        c = least_squares(lambda c: np.linalg.norm(P - c, axis=1) - np.linalg.norm(c - F0), c0).x
    else:
        F0, F1 = (np.asarray(f, float) for f in fixed[:2]); m = (F0 + F1) / 2; d = F1 - F0
        nrm = np.array([-d[1], d[0]]) / np.linalg.norm(d)
        t = least_squares(lambda t: np.linalg.norm(P - (m + t[0] * nrm), axis=1) - np.linalg.norm(m + t[0] * nrm - F0),
                          [(c0 - m) @ nrm]).x
        c = m + t[0] * nrm
    r = float(np.linalg.norm(c - (fixed[0])))
    return c, r, float(np.abs(np.linalg.norm(P - c, axis=1) - r).max())


def _frame(a):
    t = np.array([1.0, 0, 0]) if abs(a[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(a, t); u /= np.linalg.norm(u); return u, np.cross(a, u)


class Body:
    def __init__(self, b):
        self.b = b
        self.V = np.array(b['V'], float)
        self.E = [tuple(e) for e in b['E']]
        self.F = b['F']
        self.size = float(np.linalg.norm(self.V.max(0) - self.V.min(0)))
        self.efaces = defaultdict(list)                       # edge -> [(face, loop, pos)]
        for fi, f in enumerate(self.F):
            for li, L in enumerate(f['loops']):
                for k, (e, o) in enumerate(L):
                    self.efaces[e].append(fi)

    def fverts(self, fi):
        return sorted({v for L in self.F[fi]['loops'] for e, _ in L for v in self.E[e]})

    def fpts(self, fi):
        """Corners plus the middle of every edge: a flat facet whose corners lie on a circle still sags between them."""
        es = [e for L in self.F[fi]['loops'] for e, _ in L]
        return np.vstack([self.V[self.fverts(fi)], [(self.V[self.E[e][0]] + self.V[self.E[e][1]]) / 2 for e in es]])

    def groups(self, fold=(2.0, 40.0), tol=0.02, rel=0.01, min_faces=3, min_sweep=20.0):
        V, E, F = self.V, self.E, self.F
        N = [np.array(f['n']) for f in F]
        cand = {}
        for e, fs in self.efaces.items():
            if len(fs) != 2 or fs[0] == fs[1]:
                continue
            d = V[E[e][1]] - V[E[e][0]]; L = np.linalg.norm(d)
            if L < 1e-6:
                continue
            d /= L; n1, n2 = N[fs[0]], N[fs[1]]
            ang = math.degrees(math.acos(max(-1, min(1, n1 @ n2))))
            if abs(n1 @ d) < 2e-3 and abs(n2 @ d) < 2e-3 and fold[0] <= ang <= fold[1]:
                cand[e] = d
        adj = defaultdict(list)
        for e, d in cand.items():
            f1, f2 = self.efaces[e]; adj[f1].append((f2, e, d)); adj[f2].append((f1, e, d))
        seen, out = set(), []
        for f0 in sorted(adj, key=lambda f: -len(adj[f])):
            if f0 in seen or len(F[f0]['loops']) > 1:
                continue
            a = adj[f0][0][2]; grp, inner, st = {f0}, set(), [f0]
            while st:
                f = st.pop()
                for g, e, d in adj[f]:
                    if abs(d @ a) > 0.9995 and g not in seen and len(F[g]['loops']) == 1:
                        inner.add(e)
                        if g not in grp:
                            grp.add(g); st.append(g)
            if len(grp) < min_faces:
                continue
            folds = [math.degrees(math.acos(max(-1, min(1, N[self.efaces[e][0]] @ N[self.efaces[e][1]])))) for e in inner]
            Nm = np.array([N[f] for f in grp])
            w, U = np.linalg.eigh(Nm.T @ Nm); ax = U[:, 0]          # axis = direction most perpendicular to all normals
            u, v = _frame(ax)
            vs = sorted({x for f in grp for x in self.fverts(f)})
            P = V[vs]; c2, r, res = _circle2d(np.c_[P @ u, P @ v])
            if res > tol or res > rel * r or r > self.size * 0.5:
                continue
            o = c2[0] * u + c2[1] * v
            # absorb strip mates: a band split into two triangles a fraction of a degree apart (fold < fold[0])
            grow = True
            while grow:
                grow = False
                for f in list(grp):
                    for e, _ in F[f]['loops'][0]:
                        for h in self.efaces[e]:
                            if h in grp or h in seen or len(F[h]['loops']) != 1 or abs(N[h] @ ax) > 0.01:
                                continue
                            if math.degrees(math.acos(max(-1, min(1, N[h] @ N[f])))) >= fold[0]:
                                continue
                            Q = V[self.fverts(h)] - o; Q = Q - np.outer(Q @ ax, ax)
                            if np.abs(np.linalg.norm(Q, axis=1) - r).max() > tol:
                                continue
                            grp.add(h); inner.add(e); grow = True
            if grow is False and len(vs) != len({x for f in grp for x in self.fverts(f)}):
                vs = sorted({x for f in grp for x in self.fverts(f)})
                P = V[vs]; c2, r, res = _circle2d(np.c_[P @ u, P @ v]); o = c2[0] * u + c2[1] * v
            # convex (pin) or concave (hole)?
            sgn = []
            for f in grp:
                cen = V[self.fverts(f)].mean(0); rad = cen - o - ((cen - o) @ ax) * ax
                sgn.append(np.sign(N[f] @ rad))
            if abs(sum(sgn)) != len(sgn):
                continue
            th = sorted(math.degrees(math.atan2(N[f] @ v, N[f] @ u)) for f in grp)
            gaps = np.diff(th + [th[0] + 360]); sweep = 360 - gaps.max() + (360 / len(grp) if gaps.max() < 1.5 * 360 / len(grp) else 0)
            if not (gaps.max() < 1.5 * 360 / len(grp)) and 360 - gaps.max() < min_sweep:
                continue
            if (len(grp) < 4 or 360 - gaps.max() < 55) and folds and (max(folds) > 20 or max(folds) - min(folds) > 1.5):
                continue                                            # small arc: only even, fine facets count as a circle
            seen |= grp
            out.append({'faces': sorted(grp), 'inner': sorted(inner), 'o': o, 'a': ax, 'r': float(r), 'res': res,
                        'convex': sgn[0] > 0, 'closed': bool(gaps.max() < 1.5 * 360 / len(grp)),
                        'sweep': float(min(360, sweep)), 'verts': vs})
        return out

    def strips(self, fold=(2.0, 25.0), tol=0.08, rel=0.03, min_units=3, min_sweep=20.0, log=None):
        """Extruded strips of fine facets -> a chain of arcs per strip (C-shapes, lips, pins, holes).

        A strip = bands joined by parallel edges (normals perpendicular to them, fold 2..25 deg). A band is one face,
        or two triangles a fraction of a degree apart. Along each strip a DP picks the fewest arcs that cover the most
        bands, each arc within tol (and rel*r) of every corner; neighbouring arcs are refitted to meet exactly."""
        V, E, F = self.V, self.E, self.F; skip = getattr(self, 'skip', ())
        N = [np.array(f['n']) for f in F]
        log = [] if log is None else log
        fd = {}
        e2 = [e for e, fs in self.efaces.items() if len(fs) > 1]
        if e2:
            Na = np.array(N, float); f12 = np.array([self.efaces[e][:2] for e in e2])
            fd = dict(zip(e2, np.degrees(np.arccos(np.clip((Na[f12[:, 0]] * Na[f12[:, 1]]).sum(1), -1, 1))).tolist()))
        def fold_of(e):
            return fd[e]
        cand = {}
        for e, fs in self.efaces.items():
            if len(fs) != 2 or fs[0] == fs[1] or fs[0] in skip or fs[1] in skip or len(F[fs[0]]['loops']) > 1 or len(F[fs[1]]['loops']) > 1:
                continue
            d = V[E[e][1]] - V[E[e][0]]; L = np.linalg.norm(d)
            if L < 1e-6:
                continue
            d /= L
            if abs(N[fs[0]] @ d) < 5e-3 and abs(N[fs[1]] @ d) < 5e-3 and fold[0] <= fold_of(e) <= fold[1]:
                cand[e] = d
        touch = {f for e in cand for f in self.efaces[e]}
        par = {f: f for f in touch}                            # bands (union-find)
        def root(f):
            while par[f] != f:
                par[f] = par[par[f]]; f = par[f]
            return f
        for e, fs in self.efaces.items():
            if len(fs) == 2 and fs[0] in touch and fs[1] in touch and e not in cand and fold_of(e) < fold[0]:
                par[root(fs[0])] = root(fs[1])
        band = defaultdict(set)
        for f in touch:
            band[root(f)].add(f)
        bof = {f: root(f) for f in touch}
        done, out = set(), []
        for e0, d0 in cand.items():
            if e0 in done:
                continue
            # one strip: cand edges parallel to d0, reachable through bands
            es, st, units = set(), [e0], set()
            while st:
                e = st.pop()
                if e in es:
                    continue
                es.add(e)
                for f in self.efaces[e]:
                    units.add(bof[f])
                    for g in band[bof[f]]:
                        for L in F[g]['loops']:
                            for e2, _ in L:
                                if e2 in cand and e2 not in es and abs(cand[e2] @ d0) > 0.99985:
                                    st.append(e2)
            done |= es
            adj = defaultdict(set); between = defaultdict(list)
            for e in es:
                u1, u2 = bof[self.efaces[e][0]], bof[self.efaces[e][1]]
                if u1 != u2:
                    adj[u1].add(u2); adj[u2].add(u1); between[frozenset((u1, u2))].append(e)
            hubs = {x for x in units if len(adj[x]) > 2}      # a flat face touching several strips (pins on the bed)
            if len(units) < min_units:
                continue
            rest = units - hubs; comps = []
            while rest:
                st_ = [rest.pop()]; cp = set(st_)
                while st_:
                    x = st_.pop()
                    for y in adj[x]:
                        if y in rest:
                            rest.discard(y); cp.add(y); st_.append(y)
                comps.append(cp)
            if hubs:
                log.append('strip of %d bands split at %d hub face(s) into %d run(s)' % (len(units), len(hubs), len(comps)))
            adj0, es0 = adj, es
            for units in comps:
              if len(units) < min_units:
                  continue
              adj = {x: adj0[x] & units for x in units}
              es = {e for e in es0 if bof[self.efaces[e][0]] in units and bof[self.efaces[e][1]] in units and bof[self.efaces[e][0]] != bof[self.efaces[e][1]]}
              ends = [x for x in units if len(adj[x]) == 1]
              closed = not ends
              order = [ends[0] if ends else min(units)]
              prev = None
              while True:
                  nx = [x for x in adj[order[-1]] if x != prev and x not in order]
                  if not nx:
                      break
                  prev = order[-1]; order.append(nx[0])
              if len(order) != len(units):
                  continue
              a = sum(cand[e] * np.sign(cand[e] @ d0) for e in es); a = a / np.linalg.norm(a)
              u, v = _frame(a)
              P2 = {x: np.array([[V[q] @ u, V[q] @ v] for q in sorted({q for g in band[x] for q in self.fverts(g)})]) for x in units}
              spc = {}
              def seam_pt(x, y):
                  k_ = frozenset((x, y))
                  if k_ not in spc:
                      vv = {q for e in between[k_] for q in E[e]}
                      spc[k_] = np.mean([[V[q] @ u, V[q] @ v] for q in vv], axis=0)
                  return spc[k_]
              bc = {}                                          # per band: its faces' centres and normals in 2D
              for x in units:
                  gs_ = list(band[x])
                  bc[x] = (np.array([np.mean([[V[q] @ u, V[q] @ v] for q in self.fverts(g)], axis=0) for g in gs_]),
                           np.array([[N[g] @ u, N[g] @ v] for g in gs_]))
              PR = {}
              def prep(order):                                 # arrays over the whole run: any arc is a slice of them
                  n_ = len(order)
                  cnt = np.array([len(P2[x]) for x in order]); ccnt = np.array([len(bc[x][0]) for x in order])
                  PR.update(P=np.vstack([P2[x] for x in order]), off=np.r_[0, np.cumsum(cnt)],
                            bid=np.repeat(np.arange(n_), cnt),
                            C=np.vstack([bc[x][0] for x in order]), Nn=np.vstack([bc[x][1] for x in order]),
                            coff=np.r_[0, np.cumsum(ccnt)], M=np.array([P2[x].mean(0) for x in order]),
                            S=np.array([seam_pt(order[k], order[k + 1]) for k in range(n_ - 1)]).reshape(-1, 2),
                            fl=np.array([fold_of(between[frozenset((order[k], order[k + 1]))][0]) for k in range(n_ - 1)]),
                            cache=FITC.setdefault((fold, tol, rel, tuple(order)), {}))
                  PR['args'] = tuple(np.ascontiguousarray(PR[x]) for x in ('P', 'off', 'C', 'Nn', 'coff', 'M', 'S', 'fl')) + (float(tol), float(rel), float(self.size))
              def arc_ok(i, k, fixed=()):                      # bands order[i:k]
                  if not len(fixed):
                      if (i, k) not in PR['cache']:
                          PR['cache'][(i, k)] = arc_ok_(i, k)
                      f_ = PR['cache'][(i, k)]
                      return dict(f_) if f_ else None
                  return arc_ok_(i, k, fixed)
              def arc_ok_(i, k, fixed=()):
                  if mts_fast.HAVE and not len(fixed):
                      st, cx, cy, r, dev, sg, sweep = mts_fast.arc_run(i, k, *PR['args'])
                      if st >= 0:
                          return {'c': np.array([cx, cy]), 'r': r, 'dev': dev, 'convex': bool(sg > 0), 'sweep': sweep} if st else None
                  off = PR['off']; P = PR['P'][off[i]:off[k]]
                  if len(P) < 4:
                      return None
                  fl = PR['fl'][i:k - 1]
                  if k - i < 4 and len(fl) and fl.max() - fl.min() > 3.0:
                      return None
                  c, r, dev = fit_circle(P, fixed)
                  if dev > tol or dev > rel * r or r > self.size * 0.5 or not np.isfinite(r):
                      return None
                  coff = PR['coff']
                  sg = np.sign(((PR['C'][coff[i]:coff[k]] - c) * PR['Nn'][coff[i]:coff[k]]).sum(1))
                  if (sg != sg[0]).any():
                      return None
                  pts = np.vstack([PR['M'][i:i + 1], PR['S'][i:k - 1], PR['M'][k - 1:k]]) - c
                  ang = np.unwrap(np.arctan2(pts[:, 1], pts[:, 0]))
                  sweep = math.degrees(abs(ang[-1] - ang[0]))
                  # a band this wide is a flat land, not part of the arc
                  an = np.arctan2(P[:, 1] - c[1], P[:, 0] - c[0])
                  an = an[np.lexsort((an, PR['bid'][off[i]:off[k]]))]
                  st = off[i:k] - off[i]; en = off[i + 1:k + 1] - off[i] - 1
                  d = np.empty(len(an)); d[:-1] = an[1:] - an[:-1]; d[en] = an[st] + 2 * math.pi - an[en]
                  span = 2 * math.pi - np.maximum.reduceat(d, st)
                  if (r * (1 - np.cos(span / 2)) > tol).any():
                      return None
                  return {'c': c, 'r': r, 'dev': dev, 'convex': bool(sg[0] > 0), 'sweep': sweep}
              arcs_ = []                                       # (i, j, fit) over order
              n = len(order)
              if closed:
                  prep(order); fit = arc_ok(0, n)
                  if fit:
                      fit['sweep'] = 360.0; arcs_ = [(0, n - 1, fit)]
                  else:                                        # cut the ring at its sharpest fold
                      k = max(range(n), key=lambda k: fold_of(between[frozenset((order[k], order[(k + 1) % n]))][0]))
                      order = order[k + 1:] + order[:k + 1]; closed = False
              if not arcs_:
                  prep(order)
                  best = [(0, [])] + [None] * n
                  fits = {}
                  for k in range(1, n + 1):
                      best[k] = (best[k - 1][0] + 10, best[k - 1][1])
                      for i in range(0, k - min_units + 1):
                          f_ = arc_ok(i, k)
                          if not f_ or f_['sweep'] < min_sweep:
                              continue
                          cost = 1 + (LOOSE_COST if f_['dev'] > TIGHT else 0)   # loose fit = over-reach into the next curve
                          cost += min(0.9, SEAM_COST * f_['dev'])              # same arcs, best seam: band goes to the arc it fits
                          if best[i][0] + cost < best[k][0]:
                              best[k] = (best[i][0] + cost, best[i][1] + [(i, k - 1)])
                  # refit neighbours so they meet exactly on the shared seam
                  prevfit = None; prevj = None
                  for i, j in best[n][1]:
                      fixed = []
                      if prevfit is not None and prevj == i - 1:
                          S = seam_pt(order[i - 1], order[i]); c, r = prevfit['c'], prevfit['r']
                          fixed = [c + r * (S - c) / np.linalg.norm(S - c)]
                      f_ = arc_ok(i, j + 1, fixed) or (arc_ok(i, j + 1) if fixed else None)  # else seam lock fixes it
                      if f_ is None:
                          log.append('arc of %d bands would not meet its neighbour, kept faceted' % (j - i + 1))
                          prevfit = None; continue
                      arcs_.append((i, j, f_)); prevfit = f_; prevj = j
              for i, j, f_ in arcs_:
                  seq = order[i:j + 1]
                  G = {g for x in seq for g in band[x]}
                  inner = sorted({e for g in G for L in F[g]['loops'] for e, _ in L
                                  if len(self.efaces[e]) == 2 and self.efaces[e][0] in G and self.efaces[e][1] in G})
                  c = f_['c']
                  out.append({'faces': sorted(G), 'inner': inner, 'o': c[0] * u + c[1] * v, 'a': a, 'r': f_['r'],
                              'res': f_['dev'], 'convex': f_['convex'], 'closed': bool(closed and len(arcs_) == 1),
                              'sweep': min(360.0, f_['sweep']), 'verts': sorted({q for g in G for q in self.fverts(g)})})
        out = self._merge(out, tol, rel)
        for g_ in out:                                       # strip-end triangles that lie on the arc (tapered fans)
            G = set(g_['faces']); a, c3, r = g_['a'], g_['o'], g_['r']
            owned = {f for o_ in out if o_ is not g_ for f in o_['faces']}
            grow = True
            while grow:
                grow = False
                for g in list(G):
                    for e, _ in F[g]['loops'][0]:
                        for h in self.efaces[e]:
                            if h in G or h in owned or len(F[h]['loops']) != 1 or abs(N[h] @ a) > 0.01 or fold_of(e) > fold[1]:
                                continue
                            Q = self.fpts(h) - c3; Q = Q - np.outer(Q @ a, a)   # corners + edge middles (no wide flat lands)
                            if np.abs(np.linalg.norm(Q, axis=1) - r).max() <= min(tol, max(TIGHT, 2 * g_['res'])):
                                G.add(h); grow = True
            if len(G) > len(g_['faces']):
                g_['faces'] = sorted(G); g_['verts'] = sorted({q for g in G for q in self.fverts(g)})
                g_['inner'] = sorted({e for g in G for L in F[g]['loops'] for e, _ in L
                                      if len(self.efaces[e]) == 2 and self.efaces[e][0] in G and self.efaces[e][1] in G})
        out = self._merge(out, tol, rel)
        own = defaultdict(list)
        for k, g_ in enumerate(out):
            for f in g_['faces']:
                own[f].append(k)
        for f, ks in own.items():
            if len(ks) < 2:
                continue
            def fit(k):
                Q = V[self.fverts(f)] - out[k]['o']; Q = Q - np.outer(Q @ out[k]['a'], out[k]['a'])
                return float(np.abs(np.linalg.norm(Q, axis=1) - out[k]['r']).max())
            best = min(ks, key=fit)
            for k in ks:
                if k != best:
                    out[k]['faces'] = [x for x in out[k]['faces'] if x != f]
        for g_ in out:
            G = set(g_['faces'])
            g_['verts'] = sorted({q for g in G for q in self.fverts(g)})
            g_['inner'] = sorted({e for g in G for L in F[g]['loops'] for e, _ in L
                                  if len(self.efaces[e]) == 2 and self.efaces[e][0] in G and self.efaces[e][1] in G})
        return [g_ for g_ in out if g_['faces']]

    def _merge(self, out, tol, rel):
        """Arcs from neighbouring strips that share corners and fit one circle -> one arc (no near-tangent seam)."""
        V, N = self.V, [np.array(f['n']) for f in self.F]
        vset = {}; bad = set(); cnt = [0]
        def key(g_):
            if '_k' not in g_:
                cnt[0] += 1; g_['_k'] = cnt[0]; vset[cnt[0]] = set(g_['verts'])
            return g_['_k']
        def test(i, j):
            A, B = out[i], out[j]; ka, kb = key(A), key(B)
            if (ka, kb) in bad:
                return None
            bad.add((ka, kb))
            if not vset[ka] & vset[kb] or abs(A['a'] @ B['a']) < 0.999 or A['convex'] != B['convex']:
                return None
            a = A['a']; u, v = _frame(a)
            vs = sorted(vset[ka] | vset[kb])
            c, r, dev = _circle2d(np.array([[V[q] @ u, V[q] @ v] for q in vs]))
            if dev > tol or dev > rel * r or (dev > TIGHT and dev > 2 * max(A['res'], B['res'])):
                return None                                  # two clean arcs must not become one sloppy one
            G = set(A['faces']) | set(B['faces'])
            inner = sorted({e for g in G for L in self.F[g]['loops'] for e, _ in L
                            if len(self.efaces[e]) == 2 and self.efaces[e][0] in G and self.efaces[e][1] in G})
            cc = c[0] * u + c[1] * v
            ang = np.sort([math.atan2((V[q] - cc) @ v, (V[q] - cc) @ u) for q in vs])
            gap = max(np.diff(np.append(ang, ang[0] + 2 * math.pi)))
            M = dict(A, faces=sorted(G), inner=inner, o=cc, r=float(r), res=dev, verts=vs,
                     closed=False, sweep=float(math.degrees(2 * math.pi - gap)))
            del M['_k']
            return M
        # same result as "start again from the first pair after every merge": only pairs with the changed arc are new
        i = 0
        while i < len(out):
            j = i + 1
            while j < len(out):
                M = test(i, j)
                if M is None:
                    j += 1; continue
                out[i] = M; del out[j]
                h = 0
                while h < i:
                    M = test(h, i)
                    if M is None:
                        h += 1
                    else:
                        out[h] = M; del out[i]; i = h; h = 0
                j = i + 1
            i += 1
        for g_ in out:
            g_.pop('_k', None)
        return out


def coedge_ends(E, e, o):
    a, b = E[e]
    return (b, a) if o else (a, b)


MOVE_TOL = 0.08
DEBUG = False


def apply(b, groups, log):
    """Rewrite body dict b: each group -> cylindrical face pieces (<=170 deg) with arc cap edges."""
    V = np.array(b['V'], float); E = [list(e) for e in b['E']]; F = b['F']
    N = [np.array(f['n']) for f in F]
    efaces = defaultdict(list)
    for fi, f in enumerate(F):
        for L in f['loops']:
            for e, o in L:
                efaces[e].append(fi)
    newF, drop, runs_of_edge = [], set(), {}
    arcs = {int(k): m for k, m in b.get('C', {}).items()}     # curves of an earlier pass stay (the fine pass runs on its result)
    old = lambda h: any(q in F[h] for q in ('cyl', 'cone', 'torus', 'sphere', 'nurbs'))   # already round: its 'n' is an axis, not a cap
    # two arcs meeting along a seam that is not a straight line along both axes (fillet corners, crossing holes)
    # cannot both become cylinders: keep the bigger one, the smaller stays facets (its facets are then a plane cut)
    gof = {f: gi for gi, g in enumerate(groups) for f in g['faces']}
    clash = set()
    for gi, g in enumerate(groups):
        for f in g['faces']:
            for L in F[f]['loops']:
                for e, _ in L:
                    for h in efaces[e]:
                        gj = gof.get(h)
                        if gj is None or gj == gi or (min(gi, gj), max(gi, gj)) in clash:
                            continue
                        d = V[E[e][1]] - V[E[e][0]]; d /= np.linalg.norm(d)
                        a1, a2 = g['a'], groups[gj]['a']
                        if not (abs(a1 @ a2) > 0.9995 and abs(d @ a1) > 0.999):
                            clash.add((min(gi, gj), max(gi, gj)))
    for k, g in enumerate(groups):
        g['k'] = k                                            # its place in the list that came in
    size = lambda k: (len(groups[k]['faces']), groups[k]['sweep'], k)
    gone = set()
    while clash:
        loser = min({min(c, key=size) for c in clash}, key=size)
        log.append('arc r %.3f meets another arc at an angle (fillet corner?), kept faceted' % groups[loser]['r'])
        HINTS.append((groups[loser]['o'], groups[loser]['a'], groups[loser]['r']))
        gone.add(loser); clash = {c for c in clash if loser not in c}
    groups = [g for k, g in enumerate(groups) if k not in gone]
    if not groups:
        return b
    allG = {f for g in groups for f in g['faces']}
    gof = {f: gi for gi, g in enumerate(groups) for f in g['faces']}
    fin = []
    for g in groups:                                          # final axis: exactly along the first cap normal
        G = set(g['faces']); a = g['a']; o = g['o']
        caps = sorted({h for f in G for L in F[f]['loops'] for e, _ in L for h in efaces[e] if h not in G and not old(h) and abs(N[h] @ a) > 0.999})
        oc = o + ((V[g['verts']].mean(0) - o) @ a) * a      # pivot on the axis at the part itself, not at the origin
        if caps:
            a = N[caps[0]] * np.sign(N[caps[0]] @ a)
        fin.append((oc - (oc @ a) * a, a, g['r']))
    # seam vertices shared by two cylinders: put them on both circles (2D circle-circle intersection)
    lock = {}
    vg = defaultdict(set)
    for gi, g in enumerate(groups):
        for f in g['faces']:
            for L in F[f]['loops']:
                for e, _ in L:
                    for x in E[e]:
                        vg[x].add(gi)
    oc_ = defaultdict(set)                                    # corner -> cylinders of an earlier pass
    for fi, f in enumerate(F):
        if 'cyl' in f:
            for L in f['loops']:
                for e, _ in L:
                    for x in E[e]:
                        if x in vg:
                            oc_[x].add(fi)
    for x, gs_ in vg.items():
        if len(gs_) == 1 and len({tuple(np.round([*F[h]['cyl']['o'], F[h]['cyl']['r']], 4)) for h in oc_.get(x, ())}) == 1:
            (o1, a1, r1), k_ = fin[next(iter(gs_))], F[next(iter(oc_[x]))]['cyl']
            o2, a2, r2 = np.array(k_['o']), np.array(k_['a']), k_['r']
        elif len(gs_) == 2:
            i, j = sorted(gs_); (o1, a1, r1), (o2, a2, r2) = fin[i], fin[j]
        else:
            continue
        if abs(a1 @ a2) < 0.9995:
            continue
        u, v = _frame(a1); c1 = np.array([o1 @ u, o1 @ v]); c2 = np.array([o2 @ u, o2 @ v]); p = np.array([V[x] @ u, V[x] @ v])
        d = np.linalg.norm(c2 - c1)
        if d < 1e-9 or d > r1 + r2 or d < abs(r1 - r2):
            continue
        l = (r1 * r1 - r2 * r2 + d * d) / (2 * d); h = math.sqrt(max(r1 * r1 - l * l, 0))
        m = c1 + l * (c2 - c1) / d; nrm = np.array([-(c2 - c1)[1], (c2 - c1)[0]]) / d
        q = min((m + h * nrm, m - h * nrm), key=lambda q: np.linalg.norm(q - p))
        if np.linalg.norm(q - p) < 0.3:
            lock[x] = q[0] * u + q[1] * v
    for gi, g in enumerate(groups):
        G = set(g['faces']); o, a, r = fin[gi]
        u, v = _frame(a)
        # order facets around the axis, split into pieces of <= 170 deg
        th = {f: math.atan2(N[f] @ v, N[f] @ u) for f in G}
        order = sorted(G, key=lambda f: th[f])
        if not g['closed']:
            gaps = [(th[order[(i + 1) % len(order)]] - th[order[i]]) % (2 * math.pi) for i in range(len(order))]
            k = int(np.argmax(gaps)); order = order[k + 1:] + order[:k + 1]
        m = max(1, math.ceil(g['sweep'] / 170.0)) if not g['closed'] else max(3, math.ceil(360 / 170.0))
        piece = {f: i * m // len(order) for i, f in enumerate(order)}
        for _ in range(3):                                    # never split a band along its diagonal
            for e in g['inner']:
                f1, f2 = efaces[e][:2]
                d = V[E[e][1]] - V[E[e][0]]
                if piece[f1] != piece[f2] and abs(d @ a) < 0.999 * np.linalg.norm(d):
                    piece[f2] = piece[f1]
        inner = {e for e in g['inner'] if len({piece[x] for x in efaces[e]}) == 1}
        # a piece may hold separate patches (a roll interrupted by a slot): one piece per connected patch
        nb = defaultdict(set)
        for e in inner:
            f1, f2 = efaces[e][:2]; nb[f1].add(f2); nb[f2].add(f1)
        lab = {}
        for f in order:
            if f in lab:
                continue
            k = len(set(lab.values())); st_ = [f]; lab[f] = k
            while st_:
                x = st_.pop()
                for y in nb[x]:
                    if y not in lab:
                        lab[y] = k; st_.append(y)
        piece = lab; m = len(set(lab.values()))
        # boundary coedges of each piece, chained
        ok = True; pieces = []; piece_of_loop = []            # a piece may have holes: several loops (a bore through the wall)
        for pk in range(m):
            co = [(e, oo) for f in G if piece[f] == pk for L in F[f]['loops'] for e, oo in L if e not in inner]
            nxt = {}
            for e, oo in co:
                s0, s1 = coedge_ends(E, e, oo)
                if s0 in nxt:
                    ok = False
                nxt[s0] = (e, oo, s1)
            if not ok or not nxt:
                ok = False; break
            while nxt and ok:
                loop = []; s0 = next(iter(nxt)); start = s0
                while True:
                    e, oo, s1 = nxt.pop(s0); loop.append((e, oo)); s0 = s1
                    if s0 == start:
                        break
                    if s0 not in nxt:
                        ok = False; break
                pieces.append(loop); piece_of_loop.append(pk)
        if not ok:
            log.append('group %d: piece loops not simple, kept faceted' % gi); continue
        # classify boundary coedges: ('c', h) square cap -> circle arc, ('e', h) slanted cap -> ellipse arc,
        # None = straight seam along the axis, 'bad' = anything else (kept faceted)
        def kind(e):
            others = [h for h in efaces[e] if h not in G]
            h = others[0] if others else None
            d = V[E[e][1]] - V[E[e][0]]; d /= np.linalg.norm(d)
            if h is not None and h in allG:
                return None if abs(d @ a) > 0.999 and abs(fin[gof[h]][1] @ a) > 0.9995 else 'bad'
            if e in arcs:
                return 'bad'
            if h is not None and old(h):                      # next to a cylinder of the earlier pass: straight seam only
                return None if 'cyl' in F[h] and abs(d @ a) > 0.999 and abs(np.array(F[h]['cyl']['a']) @ a) > 0.9995 and \
                    all(x in lock for x in E[e]) else 'bad'
            if h is not None and abs(N[h] @ a) > 0.999:
                return ('c', h)
            if abs(d @ a) > 0.999:
                return None
            if h is not None and abs(N[h] @ a) > 0.02:
                return ('e', h)
            return 'bad'
        kinds = [[kind(e) for e, oo in loop] for loop in pieces]
        if any(k == 'bad' for ks in kinds for k in ks):
            bad = [(e) for loop, ks in zip(pieces, kinds) for (e, oo), k in zip(loop, ks) if k == 'bad']
            e = bad[0]; d = V[E[e][1]] - V[E[e][0]]; L_ = np.linalg.norm(d); h = [x for x in efaces[e] if x not in G]
            HINTS.append(fin[gi])
            log.append('group %d: boundary not on a plane cut (%d edges; e.g. len %.2f d.a %.3f nbr n.a %s%s), kept faceted' % (
                gi, len(bad), L_, abs(d @ a) / L_, '%.3f' % abs(N[h[0]] @ a) if h else '-', ' other arc' if h and h[0] in allG else ''))
            continue
        # snap vertices onto the cylinder; cap vertices also onto their cap plane (along the axis)
        capof = {}
        for loop, ks in zip(pieces, kinds):
            for (e, oo), k in zip(loop, ks):
                if k:
                    for x in E[e]:
                        capof[x] = k[1]
        V_keep = V.copy()
        wall = {}
        for loop, ks in zip(pieces, kinds):
            for (e, oo), k in zip(loop, ks):
                others = [h for h in efaces[e] if h not in G]
                if k is None and others and others[0] not in allG and not old(others[0]):
                    for x in E[e]:
                        wall[x] = others[0]
        vs = {x for loop in pieces for e, _ in loop for x in E[e]}
        mv = 0.0; why = ''
        for x in vs:
            p = V[x]; t = (p - o) @ a; rad = p - o - t * a; rad /= np.linalg.norm(rad)
            base = lock[x] if x in lock else o + r * rad      # in-plane position (no component along a)
            if x not in lock and x in wall:                   # stay on the wall plane: circle x line
                h = wall[x]; n_ = N[h] - (N[h] @ a) * a; nn = np.linalg.norm(n_)
                if nn > 0.5:
                    n_ /= nn; q = np.array(F[h]['o']); w = np.cross(a, n_)
                    foot = o + ((q - o) @ n_) * n_; foot = foot - (foot @ a) * a
                    dd = (q - o) @ n_; hh = r * r - dd * dd
                    p2 = p - (p @ a) * a
                    if hh > 0:
                        base = min((foot + math.sqrt(hh) * w, foot - math.sqrt(hh) * w), key=lambda z: np.linalg.norm(z - p2))
                    else:
                        base = foot
                    if np.linalg.norm(base - p2) > 0.25:
                        base = o + r * rad
            if x in capof:
                h = capof[x]; q = np.array(F[h]['o']); n_ = N[h]
                t = ((q - base) @ n_) / (a @ n_)
            else:
                t = p @ a
            dm = float(np.linalg.norm(base + t * a - p))
            if x not in lock and x in wall and x not in capof:
                # sliding along a flat wall the arc runs into (near-tangent) keeps the shape: measure the shape error,
                # i.e. how far the old corner was off the new cylinder, not how far the corner travelled
                pr = p - o - ((p - o) @ a) * a
                dm = min(dm, abs(float(np.linalg.norm(pr)) - r) + abs(float((base + t * a - p) @ (N[wall[x]]))))
            elif x not in lock and x in wall:
                h = wall[x]; pr = p - o - ((p - o) @ a) * a
                slide = base + t * a - p; slide_n = abs(float(slide @ N[h])) + abs(float(slide @ N[capof[x]]))
                dm = min(dm, abs(float(np.linalg.norm(pr)) - r) + slide_n)
            if dm > mv:
                mv = dm; why = ('lock' if x in lock else 'wall' if x in wall else 'radial') + ('+cap(%s)' % ('square' if abs(N[capof[x]] @ a) > 0.999 else 'n.a %.3f' % abs(N[capof[x]] @ a)) if x in capof else '')
            V[x] = base + t * a
        # a drafted (tapered) wall is a cone: its facet normals lie on a plane that misses the origin (cylinder: through it)
        Nn = np.array([N[f] for f in g['faces']]); w_ = np.linalg.eigh(np.cov(Nn.T))[1][:, 0] if len(Nn) > 3 else a
        lean = Nn @ w_; ar = float(lean.mean())
        if mv > 0.05 and abs(ar) > DRAFT and lean.std() < 0.2 * abs(ar) and abs(w_ @ a) > 0.99:
            V[:] = V_keep
            log.append('group %d (r %.3f): drafted wall, %.2f deg (a cone, not a cylinder; corners would move %.2f mm), kept faceted' % (gi, g['r'], math.degrees(math.asin(abs(ar))), mv)); continue
        if mv > max(2 * MOVE_TOL, 0.15):
            V[:] = V_keep
            HINTS.append(fin[gi])
            log.append('group %d (r %.3f): would move corners %.2f mm (%s), kept faceted' % (gi, g['r'], mv, why)); continue
        # a slanted cut: a corner that is off the cut plane sits off the ellipse by that distance / |n.a| (shallow cuts amplify)
        em = 0.0
        for loop, ks in zip(pieces, kinds):
            for i_, ((e, oo), k) in enumerate(zip(loop, ks)):
                if k and k[0] == 'e':                         # only the two ends of each run become corners
                    h = k[1]; q_ = np.array(F[h]['o']); s_, t_ = coedge_ends(E, e, oo)
                    xs = ([s_] if ks[i_ - 1] != k else []) + ([t_] if ks[(i_ + 1) % len(ks)] != k else [])
                    for x in xs:
                        em = max(em, abs(float((V[x] - q_) @ N[h])) / abs(float(N[h] @ a)))
        if em > ELL_END:
            V[:] = V_keep
            HINTS.append(fin[gi])
            log.append('group %d (r %.3f): slanted cut would end %.3f mm off its corner, kept faceted' % (gi, g['r'], em)); continue
        # runs of cap coedges with the same cap face -> one arc / elliptical arc edge
        for loop, ks in zip(pieces, kinds):
            capk = [k[1] if k else None for k in ks]
            n = len(loop)
            k0 = next((i for i in range(n) if capk[i] != capk[i - 1]), 0)
            i = 0
            while i < n:
                j = (k0 + i) % n; h = capk[j]
                if h is None:
                    i += 1; continue
                run = [loop[j]]; i += 1
                while i < n and capk[(k0 + i) % n] == h:
                    run.append(loop[(k0 + i) % n]); i += 1
                s0 = coedge_ends(E, *run[0])[0]; s1 = coedge_ends(E, *run[-1])[1]
                pts = [V[coedge_ends(E, *c)[0]] for c in run] + [V[s1]]
                ne = len(E)
                if abs(N[h] @ a) > 0.999:
                    ang = [math.atan2((p - o) @ v, (p - o) @ u) for p in pts]
                    un = [ang[0]]
                    for q in ang[1:]:
                        un.append(un[-1] + ((q - un[-1] + math.pi) % (2 * math.pi) - math.pi))
                    tm = (un[0] + un[-1]) / 2; hm = (pts[0] @ a + pts[-1] @ a) / 2 - o @ a
                    mid = o + hm * a + r * (math.cos(tm) * u + math.sin(tm) * v)
                    E.append([s0, s1]); arcs[ne] = mid.tolist()
                else:                                         # plane x cylinder = ellipse
                    n_ = N[h]; q = np.array(F[h]['o'])
                    c = o + a * (((q - o) @ n_) / (a @ n_))
                    mn = np.cross(a, n_); mn /= np.linalg.norm(mn)
                    M = np.cross(n_, mn); M /= np.linalg.norm(M); Y = np.cross(n_, M)
                    R = r / abs(a @ n_)
                    ang = [math.atan2(((p - c) @ Y) / r, ((p - c) @ M) / R) for p in pts]
                    un = [ang[0]]
                    for q2 in ang[1:]:
                        un.append(un[-1] + ((q2 - un[-1] + math.pi) % (2 * math.pi) - math.pi))
                    if un[-1] > un[0]:
                        E.append([s0, s1]); t0, t1 = un[0], un[-1]
                    else:
                        E.append([s1, s0]); t0, t1 = un[-1], un[0]
                    arcs[ne] = {'ell': [c.tolist(), n_.tolist(), M.tolist(), R, r, t0, t1]}
                for cc in run:
                    runs_of_edge[cc[0]] = (ne, E[ne][0], E[ne][1])
        for pk in sorted(set(piece_of_loop)):
            loops_ = sorted((lp for lp, q_ in zip(pieces, piece_of_loop) if q_ == pk), key=len, reverse=True)
            newF.append(({'o': o.tolist(), 'n': a.tolist(), 'loops': loops_, 'area': 0.0,
                          'cyl': {'o': o.tolist(), 'a': a.tolist(), 'r': r}, 'rev': not g['convex'], 'grp': g['k']}, gi))
        drop |= G
        log.append('arc %d: %d facets -> %d cylinder face%s, r %.3f mm, %s, %.0f deg, corners moved <= %.3f mm' % (
            gi, len(G), m, '' if m == 1 else 's', r, 'convex' if g['convex'] else 'concave', g['sweep'], mv))

    def rewrite(L):
        n = len(L)
        k0 = next((i for i in range(n) if runs_of_edge.get(L[i][0], (None,))[0] != runs_of_edge.get(L[i - 1][0], (None,))[0]), 0)
        out, prev = [], None
        for i in range(n):
            e, oo = L[(k0 + i) % n]
            if e in runs_of_edge:
                ne, s0, s1 = runs_of_edge[e]
                if ne != prev:
                    st = coedge_ends(E, e, oo)[0]
                    out.append([ne, st != s0])
                prev = ne
            else:
                out.append([e, oo]); prev = None
        return out
    F2 = [dict(f, loops=[rewrite(L) for L in f['loops']]) for fi, f in enumerate(F) if fi not in drop]
    F2 += [dict(f, loops=[rewrite(L) for L in f['loops']]) for f, _ in newF]
    # compact vertices / edges
    used_e = sorted({e for f in F2 for L in f['loops'] for e, _ in L})
    emap = {e: i for i, e in enumerate(used_e)}
    used_v = sorted({x for e in used_e for x in E[e]})
    vmap = {x: i for i, x in enumerate(used_v)}
    out = dict(b)
    out['V'] = [[round(float(c), 7) for c in V[x]] for x in used_v]
    out['E'] = [[vmap[E[e][0]], vmap[E[e][1]]] for e in used_e]
    out['C'] = {str(emap[e]): m for e, m in arcs.items() if e in emap}
    out['F'] = [dict(f, loops=[[[emap[e], bool(oo)] for e, oo in L] for L in f['loops']]) for f in F2]
    return out


def put(b, groups, log):
    """apply(), but a cylinder that makes the outline of a face cross itself stays faceted (the smallest one first)."""
    groups = list(groups); n = len(log); extra = []; Y = None
    for _ in range(40):
        del log[n:]; log += extra
        nb = apply(_copy(b), groups, log); F = nb['F']
        made = [i for i, f in enumerate(F) if 'grp' in f]; X = mts_check.crossings(nb, mts_check.around(nb, made), small=mts_check.SMALL, near=mts_check.NEAR) if made else []
        if X:
            use = defaultdict(set)
            for i in made:
                for L in F[i]['loops']:
                    for e, _ in L:
                        use[('e', e)].add(F[i]['grp'])
                        for x in nb['E'][e]:
                            use[('v', x)].add(F[i]['grp'])
            if Y is None:                                     # what crossed before is not the fault of a cylinder
                Y = mts_check.crossings(b, small=mts_check.SMALL, near=mts_check.NEAR); VY = np.array([b['V'][x] for y in Y for e in y[1:3] for x in b['E'][e]], float).reshape(-1, 3)
            bad = set()
            for fi, e1, e2, w in X:
                if len(VY) and all(np.linalg.norm(VY - nb['V'][x], axis=1).min() < 1e-3 for e in (e1, e2) for x in nb['E'][e]):
                    continue
                c = use[('e', e1)] | use[('e', e2)] | ({F[fi]['grp']} if 'grp' in F[fi] else set()) or \
                    set().union(*(use[('v', x)] for e in (e1, e2) for x in nb['E'][e]))
                if c:
                    bad.add((min(c, key=lambda k: (sum(b['F'][f].get('area', 0.0) for f in groups[k]['faces']), k)), round(w, 3)))
            if bad:
                for k in sorted({k for k, _ in bad}):
                    g = groups[k]; HINTS.append((g['o'], g['a'], g['r']))
                    extra.append('arc r %.3f: the outline of a face would cross itself by %.3f mm, kept faceted' % (g['r'], max(w for q, w in bad if q == k)))
                groups = [g for k, g in enumerate(groups) if k not in {k for k, _ in bad}]
                if not groups:
                    del log[n:]; log += extra
                    return b
                continue
        break
    for f in nb['F']:
        f.pop('grp', None)
    return nb


def run(J, tol=0.08, rel=0.03):
    rep = []
    for bi, b in enumerate(J['bodies']):
        global MOVE_TOL
        MOVE_TOL = tol
        # loose fit first (coarse meshes need it); if anything is refused try the clean-arc fit, keep whichever refuses less
        best = None; FITC.clear()
        for tight in (False, True):
            global TIGHT
            TIGHT = 0.015 if tight else tol
            B = Body(_copy(b)); log = []; gs = B.strips(tol=tol, rel=rel, log=log)
            nb = put(b, gs, log) if gs else b
            kept = sum('kept faceted' in l for l in log)
            if best is None or (kept, len(nb['F'])) < best[0]:
                best = ((kept, len(nb['F'])), nb, log)
            if kept == 0:
                break
        J['bodies'][bi], log = best[1], best[2]
        # second pass, leftovers only: big finely faceted cylinders (facets under 2 deg apart). Done after the first
        # pass because a fine fold limit everywhere breaks up small arcs.
        try:
            TIGHT = tol; FITC.clear()
            B2 = Body(_copy(J['bodies'][bi])); log2 = []; g2 = B2.strips(fold=(0.6, 25.0), tol=tol, rel=rel, log=log2)
            g2 = [g for g in g2 if len(g['faces']) >= 12]
            if g2:
                n2 = len(log2); nb2 = put(J['bodies'][bi], g2, log2)
                if len(nb2['F']) < len(J['bodies'][bi]['F']):
                    J['bodies'][bi] = nb2; log = log + ['fine pass: ' + l for l in log2[n2:] if l.startswith('arc ')]
        except Exception as ex:
            log = log + ['fine pass skipped: %s' % repr(ex)[:100]]
        rep += ['%s: %s' % (b.get('name', bi), l) for l in log]
    J['cyl_report'] = rep
    hs = {}
    for o, a, r in HINTS:
        a = np.array(a, float); a = a * np.sign(a[np.argmax(np.abs(a))]); o = np.array(o, float); o = o - (o @ a) * a
        hs.setdefault((tuple(np.round(a, 4)), tuple(np.round(o, 3))), {'o': o.tolist(), 'a': a.tolist(), 'r': float(r)})
    J['cyl_hints'] = list(hs.values())
    return J

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('facets'); ap.add_argument('-o')
    ap.add_argument('--tol', type=float, default=0.08, help='max corner deviation from an arc, mm')
    ap.add_argument('--rel', type=float, default=0.03, help='... and at most this fraction of the radius')
    a = ap.parse_args()
    J = json.load(open(a.facets))
    if a.o:
        J = run(J, a.tol, a.rel); open(a.o, 'w').write(json.dumps(J)); print('\n'.join(J['cyl_report'])); sys.exit()
    for bi, b in enumerate(J['bodies']):
        B = Body(b)
        for g in B.strips(tol=a.tol, rel=a.rel):
            print('body %d: %2d faces  r %.3f  res %.4f  %s %s sweep %.0f  axis %s  o %s' % (
                bi, len(g['faces']), g['r'], g['res'], 'pin ' if g['convex'] else 'hole', 'ring' if g['closed'] else 'arc ',
                g['sweep'], np.round(g['a'], 3), np.round(g['o'], 1)))
