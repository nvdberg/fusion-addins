#!/usr/bin/env python
"""mts_all.py: every engine step in one process (mesh -> flat faces -> fillets -> cylinders -> cones -> tapers ->
fillet / ball faces -> free-form faces -> joints).

  python mts_all.py mesh.(bin|stl) --dir WORK --tag 123 [--ang 0.5 --flat 0.005 --fuse 0.05] [--skip id;id] [--no-edge]
                    [--facets WORK/facets_123.json]      (start from finished flat faces: a second try after a refused fillet)

Writes <step>_<tag>.json per step and, last, all_<tag>.json:
  {'nf': flat faces, 'sculpted': bool, 'steps': [{'step', 'file', 'ok', 'lines', 'secs'}], 'joints': [lines], 'secs'}
and prints one line "step <name> <seconds>" per finished step (the add-in shows them while it waits).
The same steps can still be run one by one (mts_facets.py ... mts_joints.py); the results are the same.
"""
import argparse, json, os, sys, time, traceback


def guard():
    """Stop (exit code 3) before this process pushes the whole computer into swap."""
    import sys, threading
    try:
        import resource
        unit = 1 if sys.platform == 'darwin' else 1024
        ram = os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES')
    except Exception:                          # (Windows: no limit)
        return
    lim = min(8 << 30, 0.4 * ram)

    def watch():
        while True:
            time.sleep(0.5)
            if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit > lim:
                print('out of memory: more than %.1f GB' % (lim / 2**30), flush=True); os._exit(3)
    threading.Thread(target=watch, daemon=True).start()


SCULPT = 40000                                 # nearly flat pieces; parts with fillets and threads so far: under 10000


def quick(mesh):
    """Sculpted shapes recognised within a second: None, or a stand-in for the flat-face result (which such a mesh does not need)."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components as cc
    import mts_facets
    m = mts_facets.load_any(mesh); V, F = np.asarray(m.vertices, float), np.asarray(m.faces)
    if len(F) <= SCULPT:
        return None
    P = V[F]; N = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]); N /= np.linalg.norm(N, axis=1, keepdims=True) + 1e-30
    E = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]).astype(np.int64); fi = np.tile(np.arange(len(F)), 3)
    k = E.min(1) * len(V) + E.max(1); o = np.argsort(k, kind='stable'); k = k[o]; w = k[1:] == k[:-1]; a, b = fi[o[:-1][w]], fi[o[1:][w]]
    f = (N[a] * N[b]).sum(1) > np.cos(np.radians(0.5))
    n = cc(coo_matrix((np.ones(f.sum()), (a[f], b[f])), shape=(len(F),) * 2), directed=False)[0]
    if n <= SCULPT:
        return None
    ns, lab = cc(coo_matrix((np.ones(len(a)), (a, b)), shape=(len(F),) * 2), directed=False)
    cnt = np.unique(k, return_counts=True)[1]
    if (cnt != 2).any():                                         # open or badly joined edges: the thorough way will say which shell
        return None
    J = {'bodies': [], 'report': [], 'pieces': int(n)}
    for s in range(ns):
        fs = F[lab == s]; nv = len(np.unique(fs)); q = V[fs]
        J['bodies'].append({'name': 'shell %d' % s, 'V': [], 'E': [], 'F': [], 'C': {}})
        J['report'].append({'shell': s, 'tris': len(fs), 'mesh_vol': round(abs(float(np.einsum('ij,ij->i', q[:, 0], np.cross(q[:, 1], q[:, 2])).sum())) / 6, 3),
                            'holes': int(1 - (nv - 1.5 * len(fs) + len(fs)) / 2)})
    return J


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mesh'); ap.add_argument('--dir', required=True); ap.add_argument('--tag', default='0')
    ap.add_argument('--ang', type=float, default=0.5); ap.add_argument('--flat', type=float, default=0.005)
    ap.add_argument('--fuse', type=float, default=0.0); ap.add_argument('--facets', default='')
    ap.add_argument('--skip', default=''); ap.add_argument('--no-edge', action='store_true'); ap.add_argument('--no-cyl', action='store_true'); ap.add_argument('--no-prim', action='store_true'); ap.add_argument('--no-quick', action='store_true')
    ap.add_argument('--no-cone', action='store_true'); ap.add_argument('--no-joints', action='store_true')
    ap.add_argument('--max-faces', type=int, default=6000)
    a = ap.parse_args()
    guard(); t0 = time.time(); R = {'nf': 0, 'sculpted': False, 'steps': [], 'joints': []}
    path = lambda s: os.path.join(a.dir, '%s_%s.json' % (s, a.tag))
    load = lambda p: json.loads(open(p, encoding='utf-8').read())

    def write(p, txt):
        with open(p + '.part', 'w', encoding='utf-8') as f:
            f.write(txt)
        os.replace(p + '.part', p)

    def done(step, t, txt=None, lines=(), ok=True, file=None):
        if txt is not None:
            file = path(step); write(file, txt)
        R['steps'].append({'step': step, 'file': file, 'ok': ok, 'lines': list(lines), 'secs': round(time.time() - t, 2)})
        print('step %s %.2f' % (step, time.time() - t), flush=True)

    def step(name, fn, raw, key):
        """One step on the JSON text `raw`; returns the new text (the old one when the step failed)."""
        t = time.time()
        try:
            J = json.loads(raw); B = J['bodies']; fin = [b.get('done') for b in B]
            if all(fin):
                done(name, t, raw); return raw
            J['bodies'] = [b for b, f in zip(B, fin) if not f]; J = fn(J); it = iter(J['bodies'])
            J['bodies'] = [b if f else next(it) for b, f in zip(B, fin)]       # finished bodies stay as they are
            txt = json.dumps(J); done(name, t, txt, J.get(key, [])); return txt
        except Exception as ex:
            traceback.print_exc()
            done(name, t, None, ['%s step failed (%s: %s), input passed through' % (name, type(ex).__name__, str(ex)[:200])], ok=False)
            return raw

    t = time.time()
    if not a.facets and not a.no_quick:
        Q = quick(a.mesh)
        if Q:                                                    # far too many small pieces: a sculpted shape, known in a second
            done('facets', t, json.dumps(Q), ['sculpted: %d nearly flat pieces' % Q['pieces']])
            R['nf'], R['sculpted'], R['secs'] = Q['pieces'], True, round(time.time() - t0, 2)
            write(path('all'), json.dumps(R)); print('done %.2f' % R['secs'], flush=True); return
    if a.facets:
        raw = open(a.facets, encoding='utf-8').read(); J = json.loads(raw); done('facets', t, file=a.facets)
    else:
        import mts_facets
        J = mts_facets.run(a.mesh, a.ang, a.flat, merge_ang=3.0, merge_flat=a.fuse, prim=not a.no_prim); raw = json.dumps(J)
        done('facets', t, raw, [str(r) for r in J['report']] + J.get('notes', []))
    R['nf'] = nf = sum(len(b['F']) for b in J['bodies']); many = len(J['bodies']) > 1
    free = sum('pg' not in f for b in J['bodies'] for f in b['F'])  # flat pieces that are not part of a round shape found
    if nf > SCULPT or free > 2 * a.max_faces or (nf > a.max_faces and a.no_cyl):   # organic / sculpted: not a job for exact faces
        R['sculpted'] = True
    elif not a.no_cyl:
        if not a.no_edge:
            import mts_edge
            t = time.time()
            try:
                J = mts_edge.run(json.loads(raw), tuple(x for x in a.skip.split(';') if x))
                if J.get('edge_features'):
                    raw = json.dumps(J); done('edge', t, raw, J['edge_report'])
                else:
                    done('edge', t, lines=J.get('edge_report', []))
            except Exception as ex:
                traceback.print_exc(); done('edge', t, None, ['edge step failed (%s)' % str(ex)[:200]], ok=False)
        if any(b.get('prim') for b in json.loads(raw)['bodies']):
            import mts_prim
            raw = step('prim', mts_prim.run, raw, 'prim_report')
        import mts_cyl
        mts_cyl.HINTS[:] = []; mts_cyl.FITC.clear(); mts_cyl.MOVE_TOL = 0.08; mts_cyl.TIGHT = 0.015   # facets used them too
        raw0 = raw; raw = step('cyl', lambda J: mts_cyl.run(J, 0.08, 0.03), raw, 'cyl_report')
        if R['steps'][-1]['ok']:
            if not a.no_cone:
                import mts_cone
                raw = step('cone', mts_cone.run, raw, 'cone_report')
                import mts_taper
                raw = step('taper', mts_taper.run, raw, 'taper_report')
                import mts_torus
                raw = step('torus', mts_torus.run, raw, 'torus_report')
                import mts_blend
                raw = step('blend', mts_blend.run, raw, 'blend_report')
    if many and not a.no_joints and not R['sculpted']:
        import mts_joints
        t = time.time()
        try:
            R['joints'] = mts_joints.lines(mts_joints.run([a.mesh])); done('joints', t)
        except Exception as ex:
            traceback.print_exc(); done('joints', t, ok=False)
    R['secs'] = round(time.time() - t0, 2)
    write(path('all'), json.dumps(R)); print('done %.2f' % R['secs'], flush=True)


if __name__ == '__main__':
    main()
