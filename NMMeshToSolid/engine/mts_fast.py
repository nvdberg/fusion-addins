"""
Compiled inner loops of the Mesh to Solid engine (numba).  Each kernel does what the plain numpy code in
mts_taper.py / mts_torus.py does, but only for the facets the flood actually reaches, in machine code.
Without numba (HAVE = False) the callers keep their own numpy code, so the engine still works, only slower.
"""
import math
import numpy as np

try:
    from numba import njit
    HAVE = True
except Exception:                                             # numba missing or broken: callers use their numpy path
    HAVE = False

    def njit(*a, **k):
        return (lambda f: f) if not (a and callable(a[0])) else a[0]

PI2 = 2 * math.pi


def arrays(B):
    """Per body, once: corners, edge middles, centres, normals and neighbours of all flat facets as flat arrays."""
    F, V = B.F, B.V; nE = len(B.E); E = np.array(B.E, np.int64).reshape(-1, 2)
    ids = [g for g in range(len(F)) if B.flat(g)]
    pos = {g: k for k, g in enumerate(ids)}
    Ls = [F[g]['loops'][0] for g in ids]; mf = np.array([len(L) for L in Ls], np.int64)
    le = np.array([e for L in Ls for e, _ in L], np.int64); ids = np.array(ids, np.int64); n = len(ids)
    own = np.repeat(np.arange(n), mf); nv = max(len(V), 1)
    key = np.unique(np.concatenate([own * nv + E[le, 0], own * nv + E[le, 1]])) if n else np.zeros(0, np.int64)
    vo = key // nv; PV = np.ascontiguousarray(V[key % nv], float).reshape(-1, 3)
    vf = np.bincount(vo, minlength=n).astype(np.int64)
    vst = np.r_[0, np.cumsum(vf)[:-1]].astype(np.int64); mst = np.r_[0, np.cumsum(mf)[:-1]].astype(np.int64)
    C = np.add.reduceat(PV, vst) / vf[:, None] if n else np.zeros((0, 3))
    MP = np.ascontiguousarray((V[E[le, 0]] + V[E[le, 1]]) / 2, float) if n else np.zeros((0, 3))
    posa = np.full(len(F) + 1, -1, np.int64); posa[ids] = np.arange(n)
    cnt = np.zeros(nE, np.int64); e1 = np.full(nE, -1, np.int64); e2 = np.full(nE, -1, np.int64); many = False
    for e, fs in B.ef.items():
        c = len(fs); cnt[e] = c
        if c:
            e1[e] = fs[0]
        if c > 1:
            e2[e] = fs[1]
        many = many or c > 2
    if many:                                                  # an edge with more than two faces: the plain way
        adj, ap = [], [0]
        for g, L in zip(ids.tolist(), Ls):
            adj += [pos[h] for e, _ in L for h in B.ef[e] if h != g and h in pos]; ap.append(len(adj))
        adj = np.array(adj, np.int64); ap = np.array(ap, np.int64)
    else:
        oth = np.where(e1[le] == ids[own], e2[le], e1[le]) if n else np.zeros(0, np.int64)
        oth = np.where(oth == ids[own], -1, oth) if n else oth   # (a seam: both sides the same facet)
        adj = posa[oth]; keep = (oth >= 0) & (adj >= 0)
        ap = np.r_[0, np.cumsum(np.bincount(own[keep], minlength=n))].astype(np.int64); adj = adj[keep].astype(np.int64)
    return {'ids': ids, 'PV': PV, 'vst': vst, 'vf': vf, 'MP': MP, 'mst': mst, 'mf': mf,
            'C': np.ascontiguousarray(C), 'N': np.ascontiguousarray(B.N[ids], float).reshape(-1, 3), 'pos': pos,
            'ap': ap, 'adj': adj, 'seen': np.zeros(n, np.int64), 'stamp': 0, 'tmp': np.empty(n + 1, np.int64)}


@njit(cache=True)
def _wrap(x):
    return abs((x + math.pi) % PI2 - math.pi)


@njit(cache=True)
def _cone_ok(k, PV, vst, vf, MP, mst, mf, C, N, o, a, u, v, A, Bc, cs, sg, q, tol):
    n0, n1, n2 = N[k, 0], N[k, 1], N[k, 2]
    Na = n0 * a[0] + n1 * a[1] + n2 * a[2]
    if abs(Na - q) > 0.03:
        return False
    dx, dy, dz = C[k, 0] - o[0], C[k, 1] - o[1], C[k, 2] - o[2]
    pc = math.atan2(dx * v[0] + dy * v[1] + dz * v[2], dx * u[0] + dy * u[1] + dz * u[2])
    rmin = 1e300; rmax = 0.0; dmax = 0.0; span = 0.0
    for i in range(vst[k], vst[k] + vf[k]):
        dx, dy, dz = PV[i, 0] - o[0], PV[i, 1] - o[1], PV[i, 2] - o[2]
        t = dx * a[0] + dy * a[1] + dz * a[2]; x = dx * u[0] + dy * u[1] + dz * u[2]; y = dx * v[0] + dy * v[1] + dz * v[2]
        rho = math.hypot(x, y)
        rmin = min(rmin, rho); rmax = max(rmax, rho); dmax = max(dmax, abs(rho - A - Bc * t)); span = max(span, _wrap(math.atan2(y, x) - pc))
    if rmin < 1e-3 or dmax * cs > tol:
        return False
    land = 0.08 + 0.01 * rmax
    for i in range(mst[k], mst[k] + mf[k]):
        dx, dy, dz = MP[i, 0] - o[0], MP[i, 1] - o[1], MP[i, 2] - o[2]
        t = dx * a[0] + dy * a[1] + dz * a[2]
        rho = math.hypot(dx * u[0] + dy * u[1] + dz * u[2], dx * v[0] + dy * v[1] + dz * v[2])
        if abs(rho - A - Bc * t) * cs > land:
            return False
    cp, sp = math.cos(pc), math.sin(pc)
    Nr = n0 * (cp * u[0] + sp * v[0]) + n1 * (cp * u[1] + sp * v[1]) + n2 * (cp * u[2] + sp * v[2])
    return sg * cs * (Nr - Bc * Na) > math.cos(min(span, 0.6981317007977318) + 0.08726646259971647)


@njit(cache=True)
def cone_grow(k0, ap, adj, seen, stamp, PV, vst, vf, MP, mst, mf, C, N, o, a, u, v, A, Bc, cs, sg, q, tol):
    """Flood from facet k0 over the facets that lie on the cone; returns their positions.  seen[] == stamp: accepted,
    == -stamp: tested and refused (stamp is new for every call, so seen needs no clearing)."""
    if not _cone_ok(k0, PV, vst, vf, MP, mst, mf, C, N, o, a, u, v, A, Bc, cs, sg, q, tol):
        return np.zeros(0, np.int64)
    out = np.empty(len(seen), np.int64); out[0] = k0; n = 1; seen[k0] = stamp; i = 0
    while i < n:
        f = out[i]; i += 1
        for j in range(ap[f], ap[f + 1]):
            g = adj[j]
            if seen[g] == stamp or seen[g] == -stamp:
                continue
            if _cone_ok(g, PV, vst, vf, MP, mst, mf, C, N, o, a, u, v, A, Bc, cs, sg, q, tol):
                seen[g] = stamp; out[n] = g; n += 1
            else:
                seen[g] = -stamp
    return out[:n].copy()


@njit(cache=True)
def axis_screen(n, P, cen, AX, OX, lo, tol):
    """For facet (normal n, corners P, centre cen) and every known axis: can a cone about that axis pass through it?
    Returns rows (axis index, slope B, sign, A) for the axes that can."""
    out = np.empty((len(AX), 4)); m = 0
    for i in range(len(AX)):
        a0, a1, a2 = AX[i, 0], AX[i, 1], AX[i, 2]; o0, o1, o2 = OX[i, 0], OX[i, 1], OX[i, 2]
        c = n[0] * a0 + n[1] * a1 + n[2] * a2
        if not (lo <= abs(c) < 0.985):
            continue
        if abs(c) < 0.008:
            c = 0.0
        dx, dy, dz = cen[0] - o0, cen[1] - o1, cen[2] - o2; t = dx * a0 + dy * a1 + dz * a2
        rx, ry, rz = dx - t * a0, dy - t * a1, dz - t * a2; rr = math.sqrt(rx * rx + ry * ry + rz * rz)
        if rr < 0.05:
            continue
        ex, ey, ez = rx / rr, ry / rr, rz / rr
        if abs(n[0] * (a1 * ez - a2 * ey) + n[1] * (a2 * ex - a0 * ez) + n[2] * (a0 * ey - a1 * ex)) > 0.03:
            continue
        s = n[0] * rx + n[1] * ry + n[2] * rz
        if s == 0.0:
            continue
        sg = 1.0 if s > 0 else -1.0
        Bs = -c / (sg * math.sqrt(1 - c * c)) if c != 0.0 else 0.0
        A = 0.0
        for j in range(len(P)):
            dx, dy, dz = P[j, 0] - o0, P[j, 1] - o1, P[j, 2] - o2; t = dx * a0 + dy * a1 + dz * a2
            A += math.sqrt((dx - t * a0) ** 2 + (dy - t * a1) ** 2 + (dz - t * a2) ** 2) - Bs * t
        A /= len(P); cs = 1 / math.sqrt(1 + Bs * Bs); bad = False
        for j in range(len(P)):
            dx, dy, dz = P[j, 0] - o0, P[j, 1] - o1, P[j, 2] - o2; t = dx * a0 + dy * a1 + dz * a2
            if abs(math.sqrt((dx - t * a0) ** 2 + (dy - t * a1) ** 2 + (dz - t * a2) ** 2) - A - Bs * t) * cs > tol * 1.0001:
                bad = True; break
        if bad:
            continue
        out[m, 0] = i; out[m, 1] = Bs; out[m, 2] = sg; out[m, 3] = A; m += 1
    return out[:m].copy()


@njit(cache=True)
def _cone_res(f, P, Nn, a0, o0, u, v, sg, out):
    ax = a0[0] + f[0] * u[0] + f[1] * v[0]; ay = a0[1] + f[0] * u[1] + f[1] * v[1]; az = a0[2] + f[0] * u[2] + f[1] * v[2]
    n = math.sqrt(ax * ax + ay * ay + az * az); ax /= n; ay /= n; az /= n
    ox = o0[0] + f[2] * u[0] + f[3] * v[0]; oy = o0[1] + f[2] * u[1] + f[3] * v[1]; oz = o0[2] + f[2] * u[2] + f[3] * v[2]
    A = f[4]; B = f[5]; c = 1 / math.sqrt(1 + B * B); m = len(P)
    for i in range(m):
        dx, dy, dz = P[i, 0] - ox, P[i, 1] - oy, P[i, 2] - oz; t = dx * ax + dy * ay + dz * az
        out[i] = (math.sqrt((dx - t * ax) ** 2 + (dy - t * ay) ** 2 + (dz - t * az) ** 2) - A - B * t) * c
    for i in range(len(Nn)):
        out[m + i] = 0.3 * (Nn[i, 0] * ax + Nn[i, 1] * ay + Nn[i, 2] * az + sg * B * c)


@njit(cache=True)
def cone_fit(P, Nn, a0, o0, u, v, sg, A0, B0, free_axis, free_pos):
    """Least-squares cone (Levenberg-Marquardt, scaled variables) through corners P with facet normals Nn.
    Returns f = (axis tilt u, v, position u, v, A, B) as mts_taper.fit unpacks it."""
    scale = np.array([0.01, 0.01, 0.1, 0.1, 1.0, 0.1])
    act = np.zeros(6, np.int64); na = 0
    for j in range(6):
        if (j < 2 and free_axis) or (2 <= j < 4 and free_pos) or j >= 4:
            act[na] = j; na += 1
    f = np.zeros(6); f[4] = A0; f[5] = B0
    m = len(P) + len(Nn); r = np.empty(m); r2 = np.empty(m); J = np.empty((m, na)); ft = np.empty(6)
    _cone_res(f, P, Nn, a0, o0, u, v, sg, r); cost = 0.0
    for i in range(m):
        cost += r[i] * r[i]
    lam = 1e-3
    for it in range(200):
        for k in range(na):
            j = act[k]; h = 1e-7 * scale[j] * max(1.0, abs(f[j] / scale[j]))
            for q in range(6):
                ft[q] = f[q]
            ft[j] += h
            _cone_res(ft, P, Nn, a0, o0, u, v, sg, r2)
            for i in range(m):
                J[i, k] = (r2[i] - r[i]) / h * scale[j]
        H = J.T @ J; g = J.T @ r; done = False; better = False
        for tries in range(30):
            Hl = H.copy()
            for k in range(na):
                Hl[k, k] += lam * max(H[k, k], 1e-12)
            dy = np.linalg.solve(Hl, -g)
            for q in range(6):
                ft[q] = f[q]
            sn = 0.0; yn = 0.0
            for k in range(na):
                j = act[k]; ft[j] += dy[k] * scale[j]; sn += dy[k] * dy[k]; yn += (f[j] / scale[j]) ** 2
            _cone_res(ft, P, Nn, a0, o0, u, v, sg, r2); c2 = 0.0
            for i in range(m):
                c2 += r2[i] * r2[i]
            if c2 < cost:
                red = cost - c2
                for q in range(6):
                    f[q] = ft[q]
                for i in range(m):
                    r[i] = r2[i]
                cost = c2; lam = max(lam * 0.3, 1e-12); better = True
                if red <= 1e-14 * cost or sn <= 1e-22 * (yn + 1e-12):
                    done = True
                break
            lam *= 4.0
            if sn <= 1e-24 * (yn + 1e-12):
                break
        if done or not better or cost < 1e-28:
            break
    return f


@njit(cache=True)
def _tor_ok(k, PV, vst, vf, MP, mst, mf, C, N, o, a, u, v, tc, R, r, sg, s0, tol):
    n0, n1, n2 = N[k, 0], N[k, 1], N[k, 2]
    if abs(n0 * a[0] + n1 * a[1] + n2 * a[2]) > 0.9995:
        return False
    dx, dy, dz = C[k, 0] - o[0], C[k, 1] - o[1], C[k, 2] - o[2]
    x = dx * u[0] + dy * u[1] + dz * u[2]; y = dx * v[0] + dy * v[1] + dz * v[2]
    pc = math.atan2(y, x)
    thc = s0 + (math.atan2(dx * a[0] + dy * a[1] + dz * a[2] - tc, math.hypot(x, y) - R) - s0 + math.pi) % PI2 - math.pi
    rmin = 1e300; rmax = 0.0; span = 0.0
    for i in range(vst[k], vst[k] + vf[k]):
        dx, dy, dz = PV[i, 0] - o[0], PV[i, 1] - o[1], PV[i, 2] - o[2]
        t = dx * a[0] + dy * a[1] + dz * a[2]; x = dx * u[0] + dy * u[1] + dz * u[2]; y = dx * v[0] + dy * v[1] + dz * v[2]
        rho = math.hypot(x, y)
        if abs(math.hypot(rho - R, t - tc) - r) > tol:
            return False
        th = s0 + (math.atan2(t - tc, rho - R) - s0 + math.pi) % PI2 - math.pi
        rmin = min(rmin, rho); rmax = max(rmax, rho)
        span = max(span, _wrap(math.atan2(y, x) - pc), abs(th - thc))
    if rmin < 1e-3:
        return False
    land = 0.08 + 0.01 * rmax
    for i in range(mst[k], mst[k] + mf[k]):
        dx, dy, dz = MP[i, 0] - o[0], MP[i, 1] - o[1], MP[i, 2] - o[2]
        t = dx * a[0] + dy * a[1] + dz * a[2]
        rho = math.hypot(dx * u[0] + dy * u[1] + dz * u[2], dx * v[0] + dy * v[1] + dz * v[2])
        if abs(math.hypot(rho - R, t - tc) - r) > land:
            return False
    cp, sp = math.cos(pc), math.sin(pc); ct, st = math.cos(thc), math.sin(thc)
    d = sg * (ct * (n0 * (cp * u[0] + sp * v[0]) + n1 * (cp * u[1] + sp * v[1]) + n2 * (cp * u[2] + sp * v[2]))
              + st * (n0 * a[0] + n1 * a[1] + n2 * a[2]))
    return d > math.cos(min(span, 0.6981317007977318) + 0.08726646259971647)


@njit(cache=True)
def tor_grow(k0, ap, adj, seen, stamp, PV, vst, vf, MP, mst, mf, C, N, o, a, u, v, tc, R, r, sg, s0, tol):
    """Flood from facet k0 over the facets that lie on the torus; returns their positions (see cone_grow)."""
    if not _tor_ok(k0, PV, vst, vf, MP, mst, mf, C, N, o, a, u, v, tc, R, r, sg, s0, tol):
        return np.zeros(0, np.int64)
    out = np.empty(len(seen), np.int64); out[0] = k0; n = 1; seen[k0] = stamp; i = 0
    while i < n:
        f = out[i]; i += 1
        for j in range(ap[f], ap[f + 1]):
            g = adj[j]
            if seen[g] == stamp or seen[g] == -stamp:
                continue
            if _tor_ok(g, PV, vst, vf, MP, mst, mf, C, N, o, a, u, v, tc, R, r, sg, s0, tol):
                seen[g] = stamp; out[n] = g; n += 1
            else:
                seen[g] = -stamp
    return out[:n].copy()


@njit(cache=True)
def inside_grid(a, b, gx, gy):
    """Grid points (gx, gy) inside the outline given by 2D segments a -> b (even-odd), as rows (x, y)."""
    out = np.empty((len(gx) * len(gy), 2)); n = 0; m = len(a); xc = np.empty(m)
    for yq in gy:
        k = 0
        for i in range(m):
            if (a[i, 1] > yq) != (b[i, 1] > yq):
                xc[k] = a[i, 0] + (yq - a[i, 1]) / (b[i, 1] - a[i, 1]) * (b[i, 0] - a[i, 0]); k += 1
        if k == 0:
            continue
        for xq in gx:
            c = 0; dm = 1e300
            for i in range(k):
                if xc[i] > xq:
                    c += 1
                dm = min(dm, abs(xc[i] - xq))
            if c % 2 == 1 and dm > 1e-6:
                out[n, 0] = xq; out[n, 1] = yq; n += 1
    return out[:n].copy()


# ---------------------------------------------------------------- mts_blend.py: bicubic height field fit
@njit(cache=True, nogil=True)
def _bs(x, kn, n, N):
    """Cubic B-spline basis at x on the clamped knots kn with n spans: fills N[0..3], returns the first column."""
    i = int((x - kn[3]) / (kn[n + 3] - kn[3]) * n)
    if i < 0:
        i = 0
    if i > n - 1:
        i = n - 1
    s = i + 3
    while s > 3 and x < kn[s]:
        s -= 1
    while s < n + 2 and x >= kn[s + 1]:
        s += 1
    N[0] = 1.0
    l1 = 0.0; l2 = 0.0; l3 = 0.0; r1 = 0.0; r2 = 0.0; r3 = 0.0
    for j in range(1, 4):
        if j == 1:
            l1 = x - kn[s]; r1 = kn[s + 1] - x
        elif j == 2:
            l2 = x - kn[s - 1]; r2 = kn[s + 2] - x
        else:
            l3 = x - kn[s - 2]; r3 = kn[s + 3] - x
        sv = 0.0
        for r in range(j):
            rr = r1 if r == 0 else (r2 if r == 1 else r3)
            q = j - r
            ll = l1 if q == 1 else (l2 if q == 2 else l3)
            t = N[r] / (rr + ll)
            N[r] = sv + rr * t
            sv = ll * t
        N[j] = sv
    return s - 3


@njit(cache=True, nogil=True)
def bl_normal(ab, rhs, x, y, h, w2, ku, kv, nu, nv):
    """Add the weighted points to the lower banded normal matrix ab (ab[d, j] = A[j + d, j]); column = i * (nv + 3) + j."""
    Nu = np.empty(4); Nv = np.empty(4); M = nv + 3; cols = np.empty(16, np.int64); va = np.empty(16)
    for k in range(len(x)):
        i = _bs(x[k], ku, nu, Nu); j = _bs(y[k], kv, nv, Nv); q = 0
        for a in range(4):
            for b in range(4):
                cols[q] = (i + a) * M + j + b; va[q] = Nu[a] * Nv[b]; q += 1
        w = w2[k]
        for p in range(16):
            vp = w * va[p]; cp = cols[p]; rhs[cp] += vp * h[k]
            for r in range(p, 16):
                ab[cols[r] - cp, cp] += vp * va[r]


@njit(cache=True, nogil=True)
def _add3(ab, a, b, c, w2):
    ab[0, a] += w2; ab[0, b] += 4 * w2; ab[0, c] += w2
    ab[b - a, a] -= 2 * w2; ab[c - b, b] -= 2 * w2; ab[c - a, a] += w2


@njit(cache=True, nogil=True)
def bl_rough(ab, NU, NV, w2):
    """Second differences of the net (both ways) and the twist, squared, times w2."""
    for i in range(NU):
        for j in range(NV):
            k = i * NV + j
            if i + 2 < NU:
                _add3(ab, k, k + NV, k + 2 * NV, w2)
            if j + 2 < NV:
                _add3(ab, k, k + 1, k + 2, w2)
            if i + 1 < NU and j + 1 < NV:
                a = k; b = k + NV; c = k + 1; d = k + NV + 1        # a - b - c + d
                ab[0, a] += w2; ab[0, b] += w2; ab[0, c] += w2; ab[0, d] += w2
                ab[b - a, a] -= w2; ab[c - a, a] -= w2; ab[d - a, a] += w2
                ab[b - c, c] += w2; ab[d - b, b] -= w2; ab[d - c, c] -= w2


@njit(cache=True, nogil=True)
def bl_chol(ab, rhs, n, bw):
    """Banded Cholesky solve in place (lower band, column by column). Returns False when not positive definite."""
    for j in range(n):
        d = ab[0, j]
        if not d > 0.0:
            return False
        d = math.sqrt(d); ab[0, j] = d; m = min(bw, n - 1 - j)
        for i in range(1, m + 1):
            ab[i, j] /= d
        for k in range(1, m + 1):
            f = ab[k, j]
            if f != 0.0:
                for i in range(k, m + 1):
                    ab[i - k, j + k] -= f * ab[i, j]
    for j in range(n):
        rhs[j] /= ab[0, j]; f = rhs[j]
        for i in range(1, min(bw, n - 1 - j) + 1):
            rhs[j + i] -= ab[i, j] * f
    for j in range(n - 1, -1, -1):
        f = rhs[j]
        for i in range(1, min(bw, n - 1 - j) + 1):
            f -= ab[i, j] * rhs[j + i]
        rhs[j] = f / ab[0, j]
    return True


@njit(cache=True, nogil=True)
def bl_eval(c, x, y, ku, kv, nu, nv):
    Nu = np.empty(4); Nv = np.empty(4); M = nv + 3; out = np.empty(len(x))
    for k in range(len(x)):
        i = _bs(x[k], ku, nu, Nu); j = _bs(y[k], kv, nv, Nv); s = 0.0
        for a in range(4):
            q = (i + a) * M + j
            s += Nu[a] * (Nv[0] * c[q] + Nv[1] * c[q + 1] + Nv[2] * c[q + 2] + Nv[3] * c[q + 3])
        out[k] = s
    return out


@njit(cache=True, nogil=True)
def inside_many(S, sp, N, step, kmax):
    """Grid points inside every face of a patch: segments S (m x 2 x 3), face k = S[sp[k]:sp[k + 1]] with normal N[k].
    Same points as mts_blend._inside, all faces in one go.  Returns (points, face index)."""
    cap = 256; P = np.empty((cap, 3)); own = np.empty(cap, np.int64); n = 0
    for k in range(len(sp) - 1):
        s0 = sp[k]; m = sp[k + 1] - s0
        a0, a1, a2 = N[k, 0], N[k, 1], N[k, 2]
        if abs(a0) < 0.9:                                      # frame(): u = a x t, w = a x u
            u0, u1, u2 = 0.0, a2, -a1
        else:
            u0, u1, u2 = -a2, 0.0, a0
        l = math.sqrt(u0 * u0 + u1 * u1 + u2 * u2); u0 /= l; u1 /= l; u2 /= l
        w0, w1, w2 = a1 * u2 - a2 * u1, a2 * u0 - a0 * u2, a0 * u1 - a1 * u0
        o0, o1, o2 = S[s0, 0, 0], S[s0, 0, 1], S[s0, 0, 2]
        A = np.empty((m, 4)); x0 = 1e300; x1 = -1e300; y0 = 1e300; y1 = -1e300
        for i in range(m):
            for e in range(2):
                d0, d1, d2 = S[s0 + i, e, 0] - o0, S[s0 + i, e, 1] - o1, S[s0 + i, e, 2] - o2
                px = d0 * u0 + d1 * u1 + d2 * u2; py = d0 * w0 + d1 * w1 + d2 * w2
                A[i, 2 * e] = px; A[i, 2 * e + 1] = py
                x0 = min(x0, px); x1 = max(x1, px); y0 = min(y0, py); y1 = max(y1, py)
        kx = int(min(kmax, max(3, math.ceil((x1 - x0) / step)))); ky = int(min(kmax, max(3, math.ceil((y1 - y0) / step))))
        xc = np.empty(m)
        for jy in range(ky):
            yq = y0 + (jy + 0.37) / ky * (y1 - y0); c = 0
            for i in range(m):
                if (A[i, 1] > yq) != (A[i, 3] > yq):
                    xc[c] = A[i, 0] + (yq - A[i, 1]) / (A[i, 3] - A[i, 1]) * (A[i, 2] - A[i, 0]); c += 1
            if c == 0:
                continue
            for jx in range(kx):
                xq = x0 + (jx + 0.5) / kx * (x1 - x0); q = 0; dm = 1e300
                for i in range(c):
                    if xc[i] > xq:
                        q += 1
                    dm = min(dm, abs(xc[i] - xq))
                if q % 2 == 1 and dm > 1e-6:
                    if n == cap:
                        cap *= 2; P2 = np.empty((cap, 3)); P2[:n] = P[:n]; P = P2
                        w_ = np.empty(cap, np.int64); w_[:n] = own[:n]; own = w_
                    P[n, 0] = o0 + xq * u0 + yq * w0; P[n, 1] = o1 + xq * u1 + yq * w1; P[n, 2] = o2 + xq * u2 + yq * w2
                    own[n] = k; n += 1
    return P[:n].copy(), own[:n].copy()


# ---------------------------------------------------------------- edges of a round face: where it meets its neighbour
def pack(f, n):
    """Surface of face f (plane normal n) as (kind, numbers) for surf(): 0 plane, 1 cylinder, 2 cone, 3 torus, 4 sphere."""
    q = np.zeros(9)
    k = f.get('cyl') or f.get('cone') or f.get('torus') or f.get('sphere')
    if k is None:
        q[:3] = f['o']; q[3:6] = n; return 0, q
    q[:3] = k['o']; q[6] = k['r']
    if 'sphere' in f:
        return 4, q
    q[3:6] = k['a']
    if 'cyl' in f:
        return 1, q
    if 'cone' in f:
        q[7] = math.tan(k['half']); q[8] = math.cos(k['half']); return 2, q
    q[7] = k['R']; return 3, q


@njit(cache=True)
def surf(kd, q, x, y, z):
    """Signed distance of (x, y, z) from the surface (same formulas as Body.sres)."""
    dx = x - q[0]; dy = y - q[1]; dz = z - q[2]
    if kd == 0:
        return dx * q[3] + dy * q[4] + dz * q[5]
    if kd == 4:
        return math.sqrt(dx * dx + dy * dy + dz * dz) - q[6]
    t = dx * q[3] + dy * q[4] + dz * q[5]
    dx -= t * q[3]; dy -= t * q[4]; dz -= t * q[5]
    rho = math.sqrt(dx * dx + dy * dy + dz * dz)
    if kd == 1:
        return rho - q[6]
    if kd == 2:
        return (rho - q[6] - q[7] * t) * q[8]
    return math.hypot(rho - q[7], t) - q[6]


@njit(cache=True)
def surf_max(kd, q, P):
    m = 0.0
    for i in range(len(P)):
        m = max(m, abs(surf(kd, q, P[i, 0], P[i, 1], P[i, 2])))
    return m


@njit(cache=True)
def _tor_at(c, phi, s, kd, q):
    """surf() at the point (phi, s) of the torus c = (o, a, u, v, tc, R, r)."""
    w = c[12] + c[14] * math.sin(s); h = c[13] + c[14] * math.cos(s); cp = math.cos(phi); sp = math.sin(phi)
    return surf(kd, q, c[0] + w * c[3] + h * (cp * c[6] + sp * c[9]), c[1] + w * c[4] + h * (cp * c[7] + sp * c[10]),
                c[2] + w * c[5] + h * (cp * c[8] + sp * c[11]))


@njit(cache=True)
def tor_hit(kd, q, c, ls, phi, tg):
    """mts_torus hit(): s where the meridian circle at phi meets the surface (root nearest tg); nan = no clean crossing."""
    if len(ls):
        best = np.nan; bd = 1e300
        for x in ls:
            d = x - tg; y = tg + d - PI2 * np.rint(d / PI2)
            if abs(y - tg) < bd:
                bd = abs(y - tg); best = y
        return best
    s = tg; h = 1e-6
    for _ in range(30):
        r = _tor_at(c, phi, s, kd, q)
        if abs(r) < 1e-12:
            return s
        d = (_tor_at(c, phi, s + h, kd, q) - _tor_at(c, phi, s - h, kd, q)) / (2 * h)
        if abs(d) < 0.02 * c[14]:
            return np.nan
        s -= r / d
        if abs(s - tg) > 1.0:
            return np.nan
    return s if abs(_tor_at(c, phi, s, kd, q)) < 1e-10 else np.nan


@njit(cache=True)
def _interp(p, xs, ys):
    n = len(xs)
    if p <= xs[0]:
        return ys[0]
    if p >= xs[n - 1]:
        return ys[n - 1]
    lo = 0; hi = n - 1
    while hi - lo > 1:
        m = (lo + hi) // 2
        if xs[m] <= p:
            lo = m
        else:
            hi = m
    return ys[lo] + (ys[lo + 1] - ys[lo]) / (xs[lo + 1] - xs[lo]) * (p - xs[lo])


@njit(cache=True)
def tor_raw(ps, xs, ys, closed, kd, q, c, ls, lim, out):
    """The exact s of a run at the angles ps into out; False as soon as one has no clean crossing within lim."""
    n = len(xs)
    for i in range(len(ps)):
        p = ps[i]
        if closed:
            p = xs[0] + (p - xs[0]) % (xs[n - 1] - xs[0])
        tg = _interp(p, xs, ys)
        t = tor_hit(kd, q, c, ls, p, tg)
        if np.isnan(t) or abs(t - tg) > lim:
            return False
        out[i] = t
    return True


@njit(cache=True)
def tor_solve2(k1, q1, k2, q2, c, phi, t):
    """mts_torus solve2(): corner on the torus and on two neighbours; (ok, phi, t)."""
    h = 1e-6
    for _ in range(25):
        r1 = _tor_at(c, phi, t, k1, q1); r2 = _tor_at(c, phi, t, k2, q2)
        if max(abs(r1), abs(r2)) < 1e-11:
            return True, phi, t
        a = (_tor_at(c, phi + h, t, k1, q1) - _tor_at(c, phi - h, t, k1, q1)) / (2 * h)
        b = (_tor_at(c, phi, t + h, k1, q1) - _tor_at(c, phi, t - h, k1, q1)) / (2 * h)
        d = (_tor_at(c, phi + h, t, k2, q2) - _tor_at(c, phi - h, t, k2, q2)) / (2 * h)
        e = (_tor_at(c, phi, t + h, k2, q2) - _tor_at(c, phi, t - h, k2, q2)) / (2 * h)
        det = a * e - b * d
        if abs(det) < 1e-9:
            return False, phi, t
        x = (-r1 * e + b * r2) / det; y = (-a * r2 + d * r1) / det
        phi += x; t += y
        if abs(y) > 0.5 or abs(x) > 0.5:
            return False, phi, t
    return False, phi, t


@njit(cache=True)
def _cone_at(c, phi, t, kd, q):
    """surf() at the point (phi, t) of the cone c = (o, a, u, v, A, B)."""
    w = c[12] + c[13] * t; cp = math.cos(phi); sp = math.sin(phi)
    return surf(kd, q, c[0] + t * c[3] + w * (cp * c[6] + sp * c[9]), c[1] + t * c[4] + w * (cp * c[7] + sp * c[10]),
                c[2] + t * c[5] + w * (cp * c[8] + sp * c[11]))


@njit(cache=True)
def cone_solve2(k1, q1, k2, q2, c, phi, t):
    """mts_taper solve2(): corner on the cone and on two neighbours; (ok, phi, t)."""
    h = 1e-6
    for _ in range(25):
        r1 = _cone_at(c, phi, t, k1, q1); r2 = _cone_at(c, phi, t, k2, q2)
        if max(abs(r1), abs(r2)) < 1e-11:
            return True, phi, t
        a = (_cone_at(c, phi + h, t, k1, q1) - _cone_at(c, phi - h, t, k1, q1)) / (2 * h)
        b = (_cone_at(c, phi, t + h, k1, q1) - _cone_at(c, phi, t - h, k1, q1)) / (2 * h)
        d = (_cone_at(c, phi + h, t, k2, q2) - _cone_at(c, phi - h, t, k2, q2)) / (2 * h)
        e = (_cone_at(c, phi, t + h, k2, q2) - _cone_at(c, phi, t - h, k2, q2)) / (2 * h)
        det = a * e - b * d
        if abs(det) < 1e-9:
            return False, phi, t
        x = (-r1 * e + b * r2) / det; y = (-a * r2 + d * r1) / det
        phi += x; t += y
        if abs(y) > 0.5 or abs(x) > 0.5:
            return False, phi, t
    return False, phi, t


@njit(cache=True)
def cone_hit(kd, q, c, cx, phi, tg):
    """mts_taper hit(): t along the ruling at phi where it meets the surface (root nearest tg); nan = none.
    cx = (A2, B2) of a cone on the same axis, else empty."""
    cp = math.cos(phi); sp = math.sin(phi)
    ex = cp * c[6] + sp * c[9]; ey = cp * c[7] + sp * c[10]; ez = cp * c[8] + sp * c[11]
    px = c[0] + c[12] * ex; py = c[1] + c[12] * ey; pz = c[2] + c[12] * ez
    dx = c[3] + c[13] * ex; dy = c[4] + c[13] * ey; dz = c[5] + c[13] * ez
    wx = px - q[0]; wy = py - q[1]; wz = pz - q[2]
    if kd == 0:
        den = dx * q[3] + dy * q[4] + dz * q[5]
        if abs(den) < 1e-6:
            return np.nan
        return -(wx * q[3] + wy * q[4] + wz * q[5]) / den
    if len(cx):
        return np.nan if abs(c[13] - cx[1]) < 1e-9 else (cx[0] - c[12]) / (c[13] - cx[1])
    s0 = wx * q[3] + wy * q[4] + wz * q[5]; ds = dx * q[3] + dy * q[4] + dz * q[5]
    wx -= s0 * q[3]; wy -= s0 * q[4]; wz -= s0 * q[5]
    dx -= ds * q[3]; dy -= ds * q[4]; dz -= ds * q[5]
    r0 = q[6]; dr = 0.0
    if kd == 2:
        r0 = q[6] + q[7] * s0; dr = q[7] * ds
    qa = dx * dx + dy * dy + dz * dz - dr * dr; qb = 2 * (wx * dx + wy * dy + wz * dz - r0 * dr); qc = wx * wx + wy * wy + wz * wz - r0 * r0
    if abs(qa) < 1e-12:
        if kd == 1 or abs(qb) <= 1e-12:
            return np.nan
        t = -qc / qb
        return t if r0 + t * dr > 0 else np.nan
    disc = qb * qb - 4 * qa * qc
    if disc < 0:
        return np.nan
    sq = math.sqrt(disc); t1 = (-qb - sq) / (2 * qa); t2 = (-qb + sq) / (2 * qa)
    if kd == 2:                                               # the real half of the other cone only
        ok1 = r0 + t1 * dr > 0; ok2 = r0 + t2 * dr > 0
        if not (ok1 and ok2):
            return t1 if ok1 else t2 if ok2 else np.nan
    return t1 if abs(t1 - tg) <= abs(t2 - tg) else t2


@njit(cache=True)
def cone_raw(ps, xs, ys, closed, kd, q, c, cx, lim, out):
    n = len(xs)
    for i in range(len(ps)):
        p = ps[i]
        if closed:
            p = xs[0] + (p - xs[0]) % (xs[n - 1] - xs[0])
        tg = _interp(p, xs, ys)
        t = cone_hit(kd, q, c, cx, p, tg)
        if np.isnan(t) or abs(t - tg) > lim:
            return False
        out[i] = t
    return True


@njit(cache=True)
def _tor_sys(x, M, k, n, rho, t, rq, tq, na, sg, H, g):
    """Cost (and, if H is given, normal equations) of tor_fit at x; full numbers f = (r, tc, R) = M x + k."""
    f0 = k[0]; f1 = k[1]; f2 = k[2]
    for j in range(n):
        f0 += M[0, j] * x[j]; f1 += M[1, j] * x[j]; f2 += M[2, j] * x[j]
    need = len(H) > 0
    if need:
        H[:] = 0.0; g[:] = 0.0
    row = np.zeros(3); cost = 0.0
    for i in range(len(rho)):
        dp = rho[i] - f2; dt = t[i] - f1; h = math.hypot(dp, dt); e = h - f0; cost += e * e
        if need:
            h = max(h, 1e-12); a1 = -dt / h; a2 = -dp / h
            for j in range(n):
                row[j] = -M[0, j] + a1 * M[1, j] + a2 * M[2, j]
            for j in range(n):
                g[j] += row[j] * e
                for m in range(n):
                    H[j, m] += row[j] * row[m]
    for i in range(len(rq)):
        dp = rq[i] - f2; dt = tq[i] - f1; h = max(math.hypot(dp, dt), 1e-9); e = 0.1 * (na[i] - sg * dt / h); cost += e * e
        if need:
            a1 = 0.1 * sg * dp * dp / (h * h * h); a2 = -0.1 * sg * dt * dp / (h * h * h)
            for j in range(n):
                row[j] = a1 * M[1, j] + a2 * M[2, j]
            for j in range(n):
                g[j] += row[j] * e
                for m in range(n):
                    H[j, m] += row[j] * row[m]
    return cost


@njit(cache=True)
def tor_fit(x, M, k, rho, t, rq, tq, na, sg):
    """Least-squares profile circle (Levenberg-Marquardt, exact derivatives): mts_torus.fit."""
    n = len(x); H = np.zeros((n, n)); g = np.zeros(n); E = np.zeros((0, 0)); e0 = np.zeros(0); lam = 1e-4
    cost = _tor_sys(x, M, k, n, rho, t, rq, tq, na, sg, H, g)
    for it in range(200):
        better = False; done = False
        for tries in range(30):
            Hl = H.copy()
            for j in range(n):
                Hl[j, j] += lam * max(H[j, j], 1e-12)
            dy = np.linalg.solve(Hl, -g); sn = 0.0; xn = 0.0; y = x + dy
            for j in range(n):
                sn += dy[j] * dy[j]; xn += x[j] * x[j]
            c2 = _tor_sys(y, M, k, n, rho, t, rq, tq, na, sg, E, e0)
            if c2 < cost:
                red = cost - c2; x = y; cost = _tor_sys(x, M, k, n, rho, t, rq, tq, na, sg, H, g); lam = max(lam * 0.2, 1e-13); better = True
                done = red <= 1e-14 * cost or sn <= 1e-24 * (xn + 1e-12)
                break
            lam = max(lam, 1e-9) * 5.0
            if sn <= 1e-24 * (xn + 1e-12):
                break
        if done or not better or cost < 1e-28:
            break
    return x


# ---------------------------------------------------------------- mts_taper: seeds
@njit(cache=True)
def seed_patch(k, ap, adj, N, seen, stamp, out):
    """The up to 40 (and a few) facets round facet k that bend gently, into out; returns how many, 0 if their normals
    do not look like those of a cone (same tests as mts_taper.seed_fit)."""
    seen[k] = stamp; out[0] = k; n = 1; i = 0
    while i < n and n < 40:
        f = out[i]; i += 1
        for j in range(ap[f], ap[f + 1]):
            g = adj[j]
            if seen[g] != stamp and N[g, 0] * N[f, 0] + N[g, 1] * N[f, 1] + N[g, 2] * N[f, 2] > 0.75:
                seen[g] = stamp; out[n] = g; n += 1
    if n < 6:
        return 0
    m0 = 0.0; m1 = 0.0; m2 = 0.0
    for i in range(n):
        m0 += N[out[i], 0]; m1 += N[out[i], 1]; m2 += N[out[i], 2]
    m0 /= n; m1 /= n; m2 /= n
    S = np.zeros((3, 3))
    for i in range(n):
        a = N[out[i], 0] - m0; b = N[out[i], 1] - m1; c = N[out[i], 2] - m2
        S[0, 0] += a * a; S[0, 1] += a * b; S[0, 2] += a * c; S[1, 1] += b * b; S[1, 2] += b * c; S[2, 2] += c * c
    S[1, 0] = S[0, 1]; S[2, 0] = S[0, 2]; S[2, 1] = S[1, 2]
    w = np.linalg.eigvalsh(S / n); s2 = math.sqrt(max(w[0], 0.0)); s1 = math.sqrt(max(w[1], 0.0))
    if s2 > 0.006 * 1.001 or s1 < 0.01 * 0.999 or s2 > 0.3 * s1 * 1.001:   # (a hair wider: the caller tests exactly)
        return 0
    return n


@njit(cache=True)
def axis_best(k, n, P, cen, AX, OX, UX, VX, use, lo, tol, ap, adj, seen, stamp, out, PV, vst, vf, MP, mst, mf, C, N):
    """mts_taper.axis_seed: of the known axes marked in use, the one whose cone through facet k collects the most facets.
    Returns (axis index or -1, slope B, sign, A, facets, last stamp used)."""
    sc = axis_screen(n, P, cen, AX, OX, lo, tol); best = 0; bi = -1; bB = 0.0; bs = 0.0; bA = 0.0
    for r in range(len(sc)):
        i = int(sc[r, 0])
        if not use[i]:
            continue
        Bs = sc[r, 1]; sg = sc[r, 2]; A = sc[r, 3]; cs = 1 / math.sqrt(1 + Bs * Bs); q = -sg * Bs * cs
        a = AX[i]; o = OX[i]; u = UX[i]; v = VX[i]; bad = False
        for j in range(len(P)):
            dx, dy, dz = P[j, 0] - o[0], P[j, 1] - o[1], P[j, 2] - o[2]
            x = dx * u[0] + dy * u[1] + dz * u[2]; y = dx * v[0] + dy * v[1] + dz * v[2]
            if abs(math.hypot(x, y) - A - Bs * (dx * a[0] + dy * a[1] + dz * a[2])) * cs > tol:
                bad = True; break
        if bad:
            continue
        stamp += 1
        if not _cone_ok(k, PV, vst, vf, MP, mst, mf, C, N, o, a, u, v, A, Bs, cs, sg, q, tol):
            continue
        out[0] = k; m = 1; seen[k] = stamp; z = 0
        while z < m:
            f = out[z]; z += 1
            for j in range(ap[f], ap[f + 1]):
                g = adj[j]
                if seen[g] == stamp or seen[g] == -stamp:
                    continue
                if _cone_ok(g, PV, vst, vf, MP, mst, mf, C, N, o, a, u, v, A, Bs, cs, sg, q, tol):
                    seen[g] = stamp; out[m] = g; m += 1
                else:
                    seen[g] = -stamp
        if m >= (3 if Bs == 0.0 else 4) and m > best:
            best = m; bi = i; bB = Bs; bs = sg; bA = A
    return bi, bB, bs, bA, best, stamp


# ---------------------------------------------------------------- mts_cyl: circles through a run of bands
@njit(cache=True)
def _sym3(a, b, c, d, e, f, y0, y1, y2):
    """Solve [[a,b,c],[b,d,e],[c,e,f]] x = y.  Returns (ok, x0, x1, x2); not ok when near singular."""
    A = d * f - e * e; B = c * e - b * f; D = b * e - c * d
    det = a * A + b * B + c * D
    if not (abs(det) > 1e-9 * abs(a * d * f)):
        return False, 0.0, 0.0, 0.0
    E = a * f - c * c; G = b * c - a * e; H = a * d - b * b
    return True, (A * y0 + B * y1 + D * y2) / det, (B * y0 + E * y1 + G * y2) / det, (D * y0 + G * y1 + H * y2) / det


@njit(cache=True)
def circle2d(P):
    """Kasa fit + 3 Gauss-Newton steps.  Returns (ok, cx, cy, r, max |d - r|)."""
    n = len(P); mx = 0.0; my = 0.0
    for i in range(n):
        mx += P[i, 0]; my += P[i, 1]
    mx /= n; my /= n
    a = 0.0; b = 0.0; c = 0.0; d = 0.0; e = 0.0; y0 = 0.0; y1 = 0.0; y2 = 0.0
    for i in range(n):
        x = P[i, 0] - mx; y = P[i, 1] - my; q = x * x + y * y
        a += 4 * x * x; b += 4 * x * y; c += 2 * x; d += 4 * y * y; e += 2 * y
        y0 += 2 * x * q; y1 += 2 * y * q; y2 += q
    ok, s0, s1, s2 = _sym3(a, b, c, d, e, float(n), y0, y1, y2)
    if not ok:
        return False, 0.0, 0.0, 0.0, 0.0
    cx = s0; cy = s1; r = math.sqrt(max(s2 + cx * cx + cy * cy, 1e-12))
    for _ in range(3):
        a = 0.0; b = 0.0; c = 0.0; d = 0.0; e = 0.0; y0 = 0.0; y1 = 0.0; y2 = 0.0
        for i in range(n):
            x = P[i, 0] - mx - cx; y = P[i, 1] - my - cy; h = math.sqrt(x * x + y * y)
            if h == 0.0:
                return False, 0.0, 0.0, 0.0, 0.0
            x = -x / h; y = -y / h; w = r - h
            a += x * x; b += x * y; c -= x; d += y * y; e -= y; y0 += x * w; y1 += y * w; y2 -= w
        ok, s0, s1, s2 = _sym3(a, b, c, d, e, float(n), y0, y1, y2)
        if not ok:
            return False, 0.0, 0.0, 0.0, 0.0
        cx += s0; cy += s1; r += s2
    dev = 0.0
    for i in range(n):
        dev = max(dev, abs(math.sqrt((P[i, 0] - mx - cx) ** 2 + (P[i, 1] - my - cy) ** 2) - r))
    return True, cx + mx, cy + my, r, dev


@njit(cache=True)
def arc_run(i, k, P, off, C, Nn, coff, M, S, fl, tol, rel, size):
    """mts_cyl.strips: bands i..k-1 as one arc.  Returns (state, cx, cy, r, dev, sign, sweep in degrees);
    state 1 = an arc, 0 = none, -1 = solve it the plain way (near singular)."""
    no = (0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    a = off[i]; b = off[k]
    if b - a < 4:
        return no
    if k - i < 4 and k - i > 1:
        lo = fl[i]; hi = fl[i]
        for j in range(i + 1, k - 1):
            lo = min(lo, fl[j]); hi = max(hi, fl[j])
        if hi - lo > 3.0:
            return no
    ok, cx, cy, r, dev = circle2d(P[a:b])
    if not ok:
        return (-1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    if not (dev <= tol and dev <= rel * r and r <= size * 0.5):
        return no
    s0 = 0.0
    for j in range(coff[i], coff[k]):
        s = (C[j, 0] - cx) * Nn[j, 0] + (C[j, 1] - cy) * Nn[j, 1]; s = 1.0 if s > 0 else (-1.0 if s < 0 else 0.0)
        if j == coff[i]:
            s0 = s
        elif s != s0:
            return no
    prev = math.atan2(M[i, 1] - cy, M[i, 0] - cx); tot = 0.0
    for j in range(i, k):
        if j < k - 1:
            q = math.atan2(S[j, 1] - cy, S[j, 0] - cx)
        else:
            q = math.atan2(M[k - 1, 1] - cy, M[k - 1, 0] - cx)
        d = q - prev
        if d > math.pi:
            d -= 2 * math.pi
        elif d < -math.pi:
            d += 2 * math.pi
        tot += d; prev = q
    an = np.empty(b - a)
    for j in range(a, b):
        an[j - a] = math.atan2(P[j, 1] - cy, P[j, 0] - cx)
    for j in range(i, k):                                     # a band this wide is a flat land, not part of the arc
        x = np.sort(an[off[j] - a:off[j + 1] - a]); g = x[0] + 2 * math.pi - x[-1]
        for t in range(len(x) - 1):
            g = max(g, x[t + 1] - x[t])
        if r * (1 - math.cos((2 * math.pi - g) / 2)) > tol:
            return no
    return (1, cx, cy, r, dev, s0, math.degrees(abs(tot)))
