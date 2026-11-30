"""Reduce an organic (sculpted) mesh to a triangle budget, so it can become a solid with a workable face count.

  python mts_reduce.py mesh.(bin|stl|obj) -o reduced.stl --tris 6000

Quadric decimation. Prints one JSON line: triangles before / after, watertight, volume change and the largest
distance from the new surface back to the original (mm)."""
import argparse, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def reduce(m, tris):
    import trimesh, fast_simplification
    V, F = fast_simplification.simplify(np.asarray(m.vertices, np.float32), np.asarray(m.faces, np.int32),
                                        target_count=tris, agg=7)
    r = trimesh.Trimesh(V.astype(float), F, process=True)
    r.update_faces(r.nondegenerate_faces())
    for _ in range(5):                                        # back-to-back face pairs (collapsed fins) break the solid
        c = np.unique(np.sort(r.faces, axis=1), axis=0, return_inverse=True, return_counts=True)
        keep = c[2][c[1].ravel()] == 1
        if keep.all():
            break
        r.update_faces(keep)
    r.remove_unreferenced_vertices(); trimesh.repair.fix_normals(r)
    P = r.sample(4000); dev = 0.0
    for i in range(0, len(P), 800):
        dev = max(dev, float(trimesh.proximity.closest_point(m, P[i:i + 800])[1].max()))
    return r, {'tris_in': len(m.faces), 'tris_out': len(r.faces), 'watertight': bool(r.is_watertight),
               'vol_pct': round(100 * (r.volume / m.volume - 1), 3), 'max_dev_mm': round(dev, 3)}


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('mesh'); ap.add_argument('-o', required=True)
    ap.add_argument('--tris', type=int, default=6000)
    a = ap.parse_args()
    from mts_facets import load_any
    r, info = reduce(load_any(a.mesh), a.tris)
    r.export(a.o); print(json.dumps(info))
