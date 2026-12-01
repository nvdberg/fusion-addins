#!/usr/bin/env python
"""Solid bodies -> ACIS text file (.sat, version 7.0), which Fusion reads in one go (TemporaryBRepManager.createFromFile):
about ten times faster than building the faces one by one.

  python mts_sat.py patches.json out.sat        (the net of mts_curved.py)
"""
import json, sys, time
import numpy as np

HEAD = '700 0 %d 0\n20 Mesh to Solid engine 7 ASM 7.0 24 Tue Dec  1 00:00:00 2026\n10 9.9999999999999995e-07 1e-10\n'


def write_net(o, path):
    V, E, Q = np.array(o['V'])/10, np.array(o['E']), np.array(o['Q'])/10; S = np.array(o['sides'], int).reshape(-1, 3, 2)
    M = np.array(o['mid']).reshape(-1, 2, 2, 3)/10; home = o['home']; outer = sorted(set(home)); nb = len(outer)
    ed = lambda k: np.where((S[:, k, 1] == 1)[:, None, None], Q[S[:, k, 0]][:, ::-1], Q[S[:, k, 0]])
    a, b, c = ed(0), ed(1), ed(2); P = np.empty((len(M), 4, 4, 3)); P[:, :, 0] = a; P[:, 3, :] = b; P[:, ::-1, 3] = c; P[:, 0] = a[:, :1]; P[:, 1:3, 1:3] = M
    # faces in order: patches, then flat ones; loops; coedges [edge, reversed, next, prev, loop]
    faces = [(int(k), [[(int(e), int(r)) for e, r in s]], None) for s, k in zip(S, o['shell'])]
    faces += [(f['shell'], f['loops'], f) for f in o['planes']]
    ne = np.unique(np.concatenate([S[:, :, 0].ravel()] + [np.array(L)[:, 0] for f in o['planes'] for L in f['loops']])) if len(faces) else []
    nv = np.unique(E[ne]); nf = len(faces); ns = len(home); nl = sum(len(f[1]) for f in faces); nc = sum(len(L) for f in faces for L in f[1])
    b0 = 0; lu0 = b0+nb; sh0 = lu0+nb; s0 = sh0+ns; f0 = s0+nf; l0 = f0+nf; c0 = l0+nl; e0 = c0+nc; v0 = e0+len(ne); p0 = v0+len(nv); k0 = p0+len(nv); q0 = k0+len(ne)
    en = -np.ones(len(E), int); en[ne] = np.arange(len(ne)); vn = -np.ones(len(V), int); vn[nv] = np.arange(len(nv))
    out = [HEAD % nb]; w = out.append; bn = {h: i for i, h in enumerate(outer)}
    of = [[] for _ in range(ns)]
    for i, f in enumerate(faces): of[f[0]].append(i)
    for i, h in enumerate(outer): w('body $-1 -1 $-1 $%d $-1 $-1 #\n' % (lu0+i))
    grp = {h: [h]+[k for k in range(ns) if home[k] == h and k != h] for h in outer}
    for i, h in enumerate(outer): w('lump $-1 -1 $-1 $-1 $%d $%d #\n' % (sh0+h, b0+i))
    nxs = {}
    for h, g in grp.items():
        for x, y in zip(g, g[1:]+[-1]): nxs[x] = sh0+y if y >= 0 else -1
    for k in range(ns): w('shell $-1 -1 $-1 $%d $-1 $%d $-1 $%d #\n' % (nxs[k], f0+of[k][0], lu0+bn[home[k]]))
    pt = '%.12g %.12g %.12g \n'
    fm = 'spline-surface $-1 -1 $-1 forward { exactsur full nubs 3 3 open open low none 2 2 \n0 3 1 3 \n0 3 1 3 \n'+16*pt+'0 \n\n0 \n0 \n0 \n0 \n0 \n0 \nF 1 F 0 F 1 F 0 } I I I I #\n'
    for row in P.transpose(0, 2, 1, 3).reshape(len(P), -1).tolist(): w(fm % tuple(row))
    for f in o['planes']:
        n = np.array(f['n']); n /= np.linalg.norm(n); x = np.cross(n, [1, 0, 0] if abs(n[0]) < 0.8 else [0, 1, 0]); x /= np.linalg.norm(x)
        w('plane-surface $-1 -1 $-1 %.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g forward_v I I I I #\n' % (*(np.array(f['p'])/10), *n, *x))
    nxf = -np.ones(nf, int)
    for q in of:
        for x, y in zip(q, q[1:]): nxf[x] = f0+y
    L0 = np.cumsum([0]+[len(f[1]) for f in faces])
    for i, f in enumerate(faces): w('face $-1 -1 $-1 $%d $%d $%d $-1 $%d forward single #\n' % (nxf[i], l0+L0[i], sh0+f[0], s0+i))
    k = 0; li = 0; co = []; use = {}
    for i, f in enumerate(faces):
        for j, L in enumerate(f[1]):
            w('loop $-1 -1 $-1 $%d $%d $%d #\n' % (l0+li+1 if j+1 < len(f[1]) else -1, c0+k, f0+i)); n = len(L)
            for m, (e, r) in enumerate(L): co.append((c0+k+(m+1) % n, c0+k+(m-1) % n, e, r, l0+li)); use.setdefault(e, []).append(c0+k+m)
            k += n; li += 1
    q = Q[ne]; d = q[:, 3]-q[:, 0]; ln = np.linalg.norm(d, axis=1); dn = d/ln[:, None]; off = np.zeros(len(ne)); bad = np.zeros(len(ne), bool)
    for j in (1, 2):
        x = q[:, j]-q[:, 0]; t = (x*dn).sum(1); off = np.maximum(off, np.linalg.norm(x-t[:, None]*dn, axis=1)); bad |= (t <= 0) | (t >= ln)
    st = (off < 1e-7) & ~bad & (np.linalg.norm(q[:, 1]-(2*q[:, 0]+q[:, 3])/3, axis=1) < 1e-7) & (np.linalg.norm(q[:, 2]-(q[:, 0]+2*q[:, 3])/3, axis=1) < 1e-7)
    for i, (nx, pv, e, r, l) in enumerate(co):
        u = use[e]; w('coedge $-1 -1 $-1 $%d $%d $%d $%d %s $%d $%d #\n' % (nx, pv, u[1] if u[0] == c0+i else u[0], e0+en[e], 'reversed' if r else 'forward', l, q0+i if i < 3*len(S) else -1))
    for i, e in enumerate(ne): w('edge $-1 -1 $-1 $%d 0 $%d %.17g $%d $%d forward @7 unknown #\n' % (v0+vn[E[e, 0]], v0+vn[E[e, 1]], ln[i] if st[i] else 1, use[int(e)][0], k0+i))
    first = {}
    for i, e in enumerate(ne): first.setdefault(int(E[e, 0]), e0+i); first.setdefault(int(E[e, 1]), e0+i)
    for i, v in enumerate(nv): w('vertex $-1 -1 $-1 $%d $%d #\n' % (first[int(v)], p0+i))
    for v in nv: w('point $-1 -1 $-1 %.12g %.12g %.12g #\n' % tuple(V[v]))
    fc = 'intcurve-curve $-1 -1 $-1 forward { exactcur full nubs 3 open 2 \n0 3 1 3 \n'+4*pt+'0 \n\nnull_surface \nnull_surface \nnullbs \nnullbs \nI I \n0 \n0 \n0 \nF 1 F 0 } F 0 F 1 #\n'
    for i in range(len(ne)):
        w('straight-curve $-1 -1 $-1 %.17g %.17g %.17g %.17g %.17g %.17g I I #\n' % (*q[i, 0], *dn[i]) if st[i] else fc % tuple(q[i].ravel().tolist()))
    uv = ('0 0 \n1 0 \n', '1 0 \n1 1 \n', '1 1 \n0 1 \n'); te = np.where(st, ln, 1.0).tolist(); en_ = en.tolist()
    for i, s3 in enumerate(S.tolist()):
        for k, (e, r) in enumerate(s3):
            t = te[en_[e]]; w('pcurve $-1 -1 $-1 0 forward { exppc nubs 1 open 2 \n%.17g 1 %.17g 1 \n%s0 \nspline forward { ref %d } I I I I \n} 0 0 #\n' % (-t if r else 0, 0 if r else t, uv[k], i))
    w('End-of-ACIS-data '); s = ''.join(out); open(path, 'w').write(s); return len(s), int(st.sum()), len(ne)


if __name__ == '__main__':
    o = json.load(open(sys.argv[1])); t = time.time(); r = write_net(o, sys.argv[2]); print(r, round(time.time()-t, 2))
