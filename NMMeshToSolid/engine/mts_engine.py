"""Engine for the NM Mesh to Solid Fusion add-in.  Runs in the meshfit venv (numpy, scipy, trimesh);
the add-in calls it with subprocess and reads JSON back.

  python mts_engine.py section  mesh.bin --frame frame.json [--tol 0.01] [--system mm] [--search 0.5] -o out.json
  python mts_engine.py levels   mesh.bin --frame frame.json -o out.json
  python mts_engine.py tostl    mesh.bin out.stl

mesh.bin = what the add-in writes: int32 n_nodes, int32 n_tris, n_nodes*3 float64 (cm, world), n_tris*3 int32.
frame.json = {"origin": [x,y,z], "x": [...], "y": [...], "z": [...]} in cm (the sketch's own frame).
Section output: loops of TRUE entities (line / arc / circle / conic / spline) in sketch mm, snapped to
nice values, each loop closed, plus the section offset actually used (nudged off vertex-rows)."""
import sys, json, math, argparse
import numpy as np
import trimesh
from curves import segment
from meshfit import snap_entities, to_json, signed_area, clean_loop, nice_label, snap, choose_system
from scipy.spatial import cKDTree


def load_bin(path):
    with open(path, "rb") as f:
        n, t = np.fromfile(f, np.int32, 2)
        V = np.fromfile(f, np.float64, n * 3).reshape(-1, 3) * 10.0       # cm -> mm
        F = np.fromfile(f, np.int32, t * 3).reshape(-1, 3)
    m = trimesh.Trimesh(V, F, process=False)
    m.merge_vertices(digits_vertex=5)
    return m


def to_frame(m, fr):
    o = np.array(fr["origin"]) * 10.0
    R = np.array([fr["x"], fr["y"], fr["z"]], float)
    R /= np.linalg.norm(R, axis=1)[:, None]
    L = m.copy()
    L.vertices = (m.vertices - o) @ R.T
    return L


def clean_offset(L, at, search):
    """A section through a row of vertices (a flat face, a band edge) is degenerate.  Keep the plane
    when no vertex is within 0.02 mm, else use the middle of the widest vertex-free gap within +-search."""
    z = np.unique(np.round(L.vertices[np.abs(L.vertices[:, 2] - at) < search, 2], 6))
    if not len(z) or np.min(np.abs(z - at)) > 0.02:
        return float(at)
    pts = np.r_[at - search, z, at + search]
    k = int(np.argmax(np.diff(pts)))
    return float((pts[k] + pts[k + 1]) / 2)


def sample_entity(e, n=24):
    """Points along an entity as Fusion will draw it (JSON form, sketch mm)."""
    t = e["type"]
    p0 = np.asarray(e.get("p0", (0, 0)), float); p1 = np.asarray(e.get("p1", (0, 0)), float)
    if t == "line":
        return p0 + np.linspace(0, 1, n)[:, None] * (p1 - p0)
    if t == "circle":
        a = np.linspace(0, 2 * math.pi, 4 * n)
        return np.asarray(e["c"]) + e["r"] * np.c_[np.cos(a), np.sin(a)]
    if t == "arc":
        c = np.asarray(e["c"], float)
        a0, a1, am = (math.atan2(*(np.asarray(v, float) - c)[::-1]) for v in (p0, p1, e["mid"]))
        ccw = lambda a, b: (b - a) % (2 * math.pi)
        sweep = ccw(a0, a1) if ccw(a0, am) < ccw(a0, a1) else -ccw(a1, a0)
        u = a0 + np.linspace(0, sweep, n)
        return c + e["r"] * np.c_[np.cos(u), np.sin(u)]
    if t == "conic":
        A = np.asarray(e["apex"], float); r = float(e["rho"]); w = r / (1 - r)
        u = np.linspace(0, 1, n)[:, None]
        num = (1 - u) ** 2 * p0 + 2 * w * u * (1 - u) * A + u ** 2 * p1
        return num / ((1 - u) ** 2 + 2 * w * u * (1 - u) + u ** 2)
    if t == "spline":
        from scipy.interpolate import BSpline
        C = np.asarray(e["control_points"], float); k = min(3, len(C) - 1)
        kn = np.r_[[0] * k, np.linspace(0, 1, len(C) - k + 1), [1] * k]
        return BSpline(kn, C, k)(np.linspace(0, 1, 4 * n))
    return np.array([p0, p1])


def rdp(P, eps):
    """Ramer-Douglas-Peucker on an open polyline."""
    if len(P) < 3:
        return P
    A, B = P[0], P[-1]; d = B - A; L = np.hypot(*d)
    Q = P[1:-1] - A
    off = np.abs(Q[:, 0] * d[1] - Q[:, 1] * d[0]) / L if L > 1e-12 else np.hypot(Q[:, 0], Q[:, 1])
    k = int(np.argmax(off))
    if off[k] <= eps:
        return np.array([A, B])
    return np.vstack([rdp(P[:k + 2], eps)[:-1], rdp(P[k + 1:], eps)])


def crossings(samp, eps=1e-4):
    """Pairs of entities (sampled polylines) that cross or overlap: they split the profile in Fusion.
    Neighbours may only share their joint point."""
    from shapely.geometry import LineString, Point
    from shapely.strtree import STRtree
    n = len(samp)
    G = [LineString(q) if len(q) > 1 and np.ptp(q, axis=0).max() > 0 else Point(q[0]) for q in samp]
    tree = STRtree(G)
    out = []
    for i in range(n):
        for j in tree.query(G[i]):
            j = int(j)
            if j <= i:
                continue
            x = G[i].intersection(G[j])
            if x.is_empty:
                continue
            if j == i + 1 or (i == 0 and j == n - 1):          # neighbours: allow the shared end point
                joint = Point(samp[i][-1]) if j == i + 1 else Point(samp[i][0])
                if x.difference(joint.buffer(max(eps, 1e-3))).is_empty:
                    continue
            out.append((i, j))
    return out


def repair_loop(loop, P, tol, max_dev=0.15):
    """Every entity must stay on the raw section (densified, KD-tree).  Runs of entities that stray more
    than max_dev mm are replaced by a polyline through the raw points between the good neighbours."""
    Pc = np.r_[P, P[:1]]
    seg = np.diff(Pc, axis=0); ln = np.hypot(seg[:, 0], seg[:, 1])
    dense = np.vstack([Pc[i] + np.linspace(0, 1, max(2, int(ln[i] / 0.05) + 1))[:, None] * seg[i] for i in range(len(seg))])
    tree = cKDTree(dense)
    rawtree = cKDTree(P)
    samp = [sample_entity(e) for e in loop]
    dev = [float(tree.query(q)[0].max()) for q in samp]
    bad = [d > max_dev for d in dev]
    for i, j in crossings(samp):
        bad[i] = bad[j] = True
    if not any(bad):
        return loop, 0
    if all(bad) or len(loop) == 1:
        Q = rdp(Pc, max(tol, 0.02))[:-1]
        return [{"type": "line", "p0": Q[i].tolist(), "p1": Q[(i + 1) % len(Q)].tolist(), "fit": 0.0, "repaired": True}
                for i in range(len(Q))], len(loop)
    n = len(loop)
    s0 = next(i for i in range(n) if not bad[i])            # start the walk at a good entity
    order = [(s0 + i) % n for i in range(n)]
    out, i, fixed = [], 0, 0
    while i < n:
        k = order[i]
        if not bad[k]:
            out.append(loop[k]); i += 1; continue
        j = i
        while j < n and bad[order[j]]:
            j += 1
        fixed += j - i
        a = np.asarray(loop[order[i - 1]]["p1"], float)        # end of the good entity before
        b = np.asarray(loop[order[j % n]]["p0"], float)        # start of the good entity after
        ia, ib = int(rawtree.query(a)[1]), int(rawtree.query(b)[1])
        idx = np.arange(ia, ib + (len(P) if ib < ia else 0) + 1) % len(P)
        R = np.vstack([a, P[idx], b])
        R = rdp(R, max(tol, 0.02))
        for q0, q1 in zip(R[:-1], R[1:]):
            if np.hypot(*(q1 - q0)) > 1e-6:
                out.append({"type": "line", "p0": q0.tolist(), "p1": q1.tolist(), "fit": 0.0, "repaired": True})
        i = j
    return out, fixed


def merge_collinear(ents, tol, ang=math.radians(2)):
    """Neighbouring lines that continue each other are one line (else snapping 'intersects' two parallel
    lines far away).  Also drops zero-length lines."""
    out = [e for e in ents if not (e["type"] == "line" and np.hypot(*(e["p1"] - e["p0"])) < 1e-6)]
    changed = True
    while changed and len(out) > 2:
        changed = False
        for i in range(len(out)):
            a, b = out[i], out[(i + 1) % len(out)]
            if a["type"] != "line" or b["type"] != "line" or a.get("corner_next"):
                continue
            da, db = a["p1"] - a["p0"], b["p1"] - b["p0"]
            c = abs(da[0] * db[1] - da[1] * db[0]) / (np.hypot(*da) * np.hypot(*db))
            off = abs(da[0] * (b["p1"] - a["p0"])[1] - da[1] * (b["p1"] - a["p0"])[0]) / np.hypot(*da)
            if c < math.sin(ang) and float(da @ db) > 0 and off < max(2 * tol, 0.02):
                a["p1"] = b["p1"].copy(); a.pop("corner_next", None)
                if b.get("corner_next"):
                    a["corner_next"] = b["corner_next"]
                out.pop((i + 1) % len(out))
                changed = True
                break
    return out


def thin_runs(P, keep, dev=0.01):
    """Between two kept (vertical-edge) points, drop the other points only when they lie on the chord
    between them (diagonals across one flat facet: they add nothing and pull arcs onto the chords).
    Runs that leave the chord are real shape (sloped / rounded walls with no vertical edges): keep them."""
    n = len(P)
    out = keep.copy()
    idx = np.flatnonzero(keep)
    for a, b in zip(idx, np.r_[idx[1:], idx[0] + n]):
        run = np.arange(a + 1, b) % n
        if not len(run):
            continue
        A, B = P[a], P[b % n]
        d = B - A
        L2 = float(d @ d)
        Q = P[run] - A
        if L2 < 1e-12:
            off = np.hypot(Q[:, 0], Q[:, 1])
        else:
            t = np.clip(Q @ d / L2, 0, 1)
            off = np.hypot(*(Q - t[:, None] * d).T)
        if off.max() > dev:
            out[run] = True
    return out


def section_loops(L, at):
    """Closed section loops as (full points, [candidate point sets]).  Candidates: only the points on
    mesh edges that run along the plane normal (exact on extruded walls), and those plus every run that
    leaves the facet chords (sloped / rounded walls).  Each candidate is fitted; the better one wins."""
    s = L.section(plane_origin=(0, 0, at), plane_normal=(0, 0, 1))
    if s is None:
        return []
    V = L.vertices
    eu = L.edges_unique
    d = V[eu[:, 1]] - V[eu[:, 0]]
    along = (np.hypot(d[:, 0], d[:, 1]) < 1e-4) & (np.abs(d[:, 2]) > 1e-4)
    tree = cKDTree(V[eu[along, 0]][:, :2]) if along.any() else None
    out = []
    for P3 in s.discrete:
        P = clean_loop(P3[:, :2], 1e-4)
        if len(P) < 3:
            continue
        if signed_area(P) < 0:
            P = P[::-1]
        cands = []
        if tree is not None:
            keep = tree.query(P)[0] < 2e-3
            if keep.sum() >= 3:
                cands.append(P[keep])
                t = thin_runs(P, keep)
                if t.sum() > keep.sum():
                    cands.append(P[t])
        if not cands:
            cands.append(P)
        out.append((P, cands))
    return out


def insert_chamfers(ents):
    """segment() marks a straight corner chamfer on the curve before it; put it in the loop as a line."""
    out = []
    n = len(ents)
    for i, e in enumerate(ents):
        out.append(e)
        c = e.get("corner_next")
        if not c:
            continue
        b = ents[(i + 1) % n]
        p = e["p1"].copy()
        if e["type"] == "line" and b["type"] == "line":
            da = (e["p1"] - e["p0"]) / np.linalg.norm(e["p1"] - e["p0"])
            db = (b["p1"] - b["p0"]) / np.linalg.norm(b["p1"] - b["p0"])
            q0, q1 = p - c["d1"] * da, p + c["d2"] * db
        else:
            q0, q1 = np.asarray(c["line"]["p0"], float), np.asarray(c["line"]["p1"], float)
        e["p1"] = q0
        b["p0"] = q1
        out.append({"type": "line", "p0": q0, "p1": q1, "res": 0.0})
        e.pop("corner_next", None)
    return out


def fit_loop(C, P, tol, system):
    """Fit candidate points C, snap, check against the full section P.  Returns (entities json, repaired, snap log)."""
    log = []
    ents = segment(C)
    ents = merge_collinear(ents, tol)
    ents = snap_entities(ents, tol, system, log)
    ents = insert_chamfers(ents)
    loop = to_json([{"kind": "band", "z0": 0, "z1": 0, "ents": ents}], {}, np.eye(3), np.zeros(3), [])["features"][0]["loop"]
    for d, e in zip(loop, ents):
        d["fit"] = round(float(e.get("res", 0.0)), 6)
        if d["type"] == "arc" and "mid" in d and "r" in d:          # flat "arcs" (sagitta below tol) are lines
            ch = math.dist(d["p0"], d["p1"])
            if d["r"] > ch and d["r"] - math.sqrt(max(d["r"] ** 2 - ch ** 2 / 4, 0)) < tol:
                p0, p1 = list(d["p0"]), list(d["p1"])
                d.clear(); d.update({"type": "line", "p0": p0, "p1": p1, "fit": 0.0})
    total = 0
    for _ in range(4):                                       # repair until no curve strays or crosses
        loop, nfix = repair_loop(loop, P, tol)
        total += nfix
        if not nfix:
            break
    else:
        if crossings([sample_entity(e) for e in loop]):      # last resort: the whole loop as a polyline
            Q = rdp(np.r_[P, P[:1]], max(tol, 0.02))[:-1]
            loop = [{"type": "line", "p0": Q[i].tolist(), "p1": Q[(i + 1) % len(Q)].tolist(), "fit": 0.0, "repaired": True}
                    for i in range(len(Q))]
            total += len(loop)
    return loop, total, log


def cmd_section(a):
    m = load_bin(a.mesh)
    L = to_frame(m, json.load(open(a.frame)))
    at = clean_offset(L, 0.0, a.search) if a.search > 0 else 0.0
    loops = section_loops(L, at)
    if not loops:
        json.dump({"ok": False, "msg": "the plane does not cut the mesh", "at": at}, open(a.o, "w"))
        return
    vals = [2 * e["r"] for P, cands in loops for e in segment(cands[0]) if "r" in e]
    system = a.system or choose_system(vals, a.tol)[0]
    out, log, repaired = [], [], 0
    for P, cands in loops:
        best = None
        for C in cands:
            loop, nfix, lg = fit_loop(C, P, a.tol, system)
            score = (nfix, len(loop))
            if best is None or score < best[0]:
                best = (score, loop, nfix, lg)
        _, loop, nfix, lg = best
        repaired += nfix
        log += lg
        out.append({"area": round(abs(float(signed_area(P))), 3), "box": [P.min(0).round(4).tolist(), P.max(0).round(4).tolist()],
                    "entities": loop})
    out.sort(key=lambda l: -l["area"])
    snapped = [{"what": w, "measured": round(float(v), 5), "snapped": round(float(s), 5), "label": nice_label(s),
                "fit": float(r)} for w, v, s, r in log]
    json.dump({"ok": True, "at": at, "system": system, "loops": out, "snaps": snapped, "repaired": repaired}, open(a.o, "w"), indent=1)


def cmd_levels(a):
    """Flat faces facing along the frame's z: offsets (mm) and areas, for 'extrude to a mesh level'."""
    m = load_bin(a.mesh)
    L = to_frame(m, json.load(open(a.frame)))
    out = []
    for f, ar in zip(L.facets, L.facets_area):
        n = L.face_normals[f[0]]
        if abs(n[2]) > 0.9999 and ar > 1.0:
            z = float(L.vertices[np.unique(L.faces[f]), 2].mean())
            out.append({"z": round(z, 5), "snapped": round(snap(z, a.tol, a.system or "mm")[0], 5),
                        "area": round(float(ar), 2), "facing": "+" if n[2] > 0 else "-"})
    out.sort(key=lambda r: r["z"])
    lo, hi = L.vertices[:, 2].min(), L.vertices[:, 2].max()
    json.dump({"ok": True, "levels": out, "min": float(lo), "max": float(hi)}, open(a.o, "w"), indent=1)


def cmd_tostl(a):
    load_bin(a.mesh).export(a.stl)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("section"); s.add_argument("mesh"); s.add_argument("--frame", required=True)
    s.add_argument("--tol", type=float, default=0.01); s.add_argument("--system", choices=("mm", "inch"))
    s.add_argument("--search", type=float, default=0.5); s.add_argument("-o", required=True)
    l = sp.add_parser("levels"); l.add_argument("mesh"); l.add_argument("--frame", required=True)
    l.add_argument("--tol", type=float, default=0.01); l.add_argument("--system", choices=("mm", "inch"))
    l.add_argument("-o", required=True)
    t = sp.add_parser("tostl"); t.add_argument("mesh"); t.add_argument("stl")
    a = ap.parse_args()
    {"section": cmd_section, "levels": cmd_levels, "tostl": cmd_tostl}[a.cmd](a)
