"""Where and how a multi-part (print-in-place) mesh articulates.

For every pair of shells facing each other across a small gap (print clearance), the facing faces (centroid p, normal n)
are fitted with the motion that keeps them gliding on each other (kinematic surface fit, Pottmann & Randrup 1998):
  velocity v(x) = cbar + c x x  must be tangent:  n . v(p) = 0  ->  smallest eigenvectors of  sum w l l^T,  l = (p x n, n).
Near-zero eigenvalues = free motions: 1 -> revolute (pitch 0) / slider (c = 0) / screw, 2 -> cylinder (turn+slide),
3 -> ball (all rotations about one point) or planar contact.

  python mts_joints.py a.stl [b.stl ...] [--gap 1.0] [-o joints.json]
"""
import sys, os, json, math, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import trimesh


def load_shells(paths):
    out = []
    for p in paths:
        from mts_facets import load_any                     # .bin (Fusion export, mm out) or stl/obj/3mf
        m = load_any(p)
        for k, s in enumerate(m.split(only_watertight=False)):
            if s.volume < 0:
                s.invert()
            out.append(('%s/%d' % (p.rsplit('/', 1)[-1].rsplit('.', 1)[0], k), s))
    return out


def facing(A, B, gap):
    """faces of A whose centroid lies within gap of B, B in front of the face (outside A)."""
    c = A.triangles_center; n = A.face_normals
    q, d, _ = trimesh.proximity.closest_point(B, c)
    sel = (d < gap) & (np.einsum('ij,ij->i', q - c, n) > -1e-6) & (d > 1e-4)
    return c[sel], n[sel], A.area_faces[sel], d[sel]


def fit_motion(P, N, W):
    ctr = (P * W[:, None]).sum(0) / W.sum(); sc = math.sqrt((W * ((P - ctr) ** 2).sum(1)).sum() / W.sum()) or 1.0
    X = (P - ctr) / sc
    L = np.c_[np.cross(X, N), N]
    M = (L * W[:, None]).T @ L / W.sum()
    w, U = np.linalg.eigh(M)
    return w, U, ctr, sc


def describe(w, U, ctr, sc, tol):
    dof = int((w < tol).sum())
    res = {'dof': dof, 'eig': [float('%.3g' % x) for x in w]}
    if dof == 0:                  # faceted / captive parts: no exact free motion, take the clearly best one
        sep = w[1] / max(w[0], 1e-12)
        res['distinct'] = round(float(sep), 1)
        if sep < 2.5:
            res['kind'] = 'locked (no motion stands out)'; return res
        dof = 1; res['approx'] = True
    c, cb = U[:3, 0], U[3:, 0] * sc                          # back to mm
    if dof == 1:
        if np.linalg.norm(c) < 1e-3:
            res.update(kind='slider', dir=(cb / np.linalg.norm(cb)).round(4).tolist())
        else:
            h = float(c @ cb / (c @ c)); a = c / np.linalg.norm(c); pt = np.cross(c, cb) / (c @ c) + ctr
            pt = pt - ((pt - ctr) @ a) * a
            ang = None
            res.update(kind='revolute' if abs(h) < 0.05 * sc else 'screw', axis=a.round(4).tolist(),
                       point=pt.round(3).tolist(), pitch_mm_per_rad=round(h, 4))
    elif dof == 2:
        res['kind'] = 'cylindrical (turn + slide) or two-way slide'
    elif dof == 3:
        cs = U[:3, :3]
        res['kind'] = 'ball joint' if np.linalg.matrix_rank(cs, 1e-2) == 3 else 'planar contact'
        if res['kind'] == 'ball joint':
            # centre: point whose velocity is zero for all three -> solve cbar_k + c_k x m = 0
            A = []; bvec = []
            for k in range(3):
                ck, cbk = U[:3, k], U[3:, k] * sc
                Cx = np.array([[0, -ck[2], ck[1]], [ck[2], 0, -ck[0]], [-ck[1], ck[0], 0]])
                A.append(Cx); bvec.append(-cbk)
            m = np.linalg.lstsq(np.vstack(A), np.concatenate(bvec), rcond=None)[0] + ctr
            res['centre'] = m.round(3).tolist()
    else:
        res['kind'] = 'loose (%d free motions)' % dof
    return res


def run(paths, gap=1.0, tol=2e-3, min_area=1.0):
    S = load_shells(paths)
    bb = [s.bounds for _, s in S]
    out = []
    for i in range(len(S)):
        for j in range(i + 1, len(S)):
            if np.any(bb[i][0] - gap > bb[j][1]) or np.any(bb[j][0] - gap > bb[i][1]):
                continue
            A, B = S[i][1], S[j][1]
            if A.contains(B.vertices[:1])[0] or B.contains(A.vertices[:1])[0]:
                pass
            pa, na, wa, da = facing(A, B, gap); pb, nb, wb, db = facing(B, A, gap)
            area = wa.sum() + wb.sum()
            if area < min_area:
                continue
            P = np.r_[pa, pb]; N = np.r_[na, nb]; W = np.r_[wa, wb]
            w, U, ctr, sc = fit_motion(P, N, W)
            r = describe(w, U, ctr, sc, tol)
            r.update(a=S[i][0], b=S[j][0], contact_mm2=round(float(area), 1),
                     gap_mm=round(float(np.median(np.r_[da, db])), 3), gap_min_mm=round(float(min(np.r_[da, db].min(), 9)), 3))
            out.append(r)
    return out


def lines(J):
    """One readable line per joint."""
    out = []
    for r in J:
        k = '~' + r['kind'] + ' (x%.0f)' % r['distinct'] if r.get('approx') else r['kind']
        out.append('%-12s <-> %-12s %-28s gap %.2f (min %.2f) mm, contact %6.1f mm2  %s  eig %s' % (
            r['a'], r['b'], k, r['gap_mm'], r['gap_min_mm'], r['contact_mm2'],
            ('axis %s through %s' % (r['axis'], r['point'])) if 'axis' in r else ('centre %s' % r['centre'] if 'centre' in r else ''),
            r['eig'][:4]))
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('mesh', nargs='+'); ap.add_argument('-o'); ap.add_argument('--gap', type=float, default=1.0)
    ap.add_argument('--tol', type=float, default=2e-3)
    a = ap.parse_args()
    J = run(a.mesh, a.gap, a.tol)
    print('\n'.join(lines(J)))
    if a.o:
        for r in J:
            if r.get('approx'):
                r['kind'] = '~' + r['kind'] + ' (x%.0f)' % r['distinct']
        json.dump(J, open(a.o, 'w'), indent=1)
