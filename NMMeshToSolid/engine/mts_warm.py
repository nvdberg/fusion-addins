"""Run once after the engine is installed: the inner loops (numba) are turned into machine code now, so that the first mesh
does not have to wait for it.  Harmless and optional: without numba there is nothing to prepare, and a loop that is not
listed here is simply prepared when it is first needed.

  python mts_warm.py            (about half a minute; nothing to do the next time)
"""
import sys

# loop, then its inputs: f / i / h / b = float64 / int64 / int32 / bool; with digits = array of that many dimensions, C / F order
LOOPS = """
mts_fast.arc_run i i f2C i1C f2C f2C i1C f2C f2C f1C f f f
mts_fast.axis_best i f1C f2C f1C f2C f2C f2C f2C b1C f f i1C i1C i1C i i1C f2C i1C i1C f2C i1C i1C f2C f2C
mts_fast.axis_screen f1C f2C f1C f2C f2C f f
mts_fast.bl_chol f2F f1C i i
mts_fast.bl_eval f1C f1C f1C f1C f1C i i
mts_fast.bl_normal f2F f1C f1C f1C f1C f1C f1C f1C i i
mts_fast.bl_rough f2F i i f
mts_fast.circle2d f2C
mts_fast.cone_fit f2C f2C f1C f1C f1C f1C f f f b b
mts_fast.cone_grow i i1C i1C i1C i f2C i1C i1C f2C i1C i1C f2C f2C f1C f1C f1C f1C f f f f f f
mts_fast.cone_hit i f1C f1C f1C f f
mts_fast.cone_raw f1C f1C f1C b i f1C f1C f1C f f1C
mts_fast.cone_solve2 i f1C i f1C f1C f f
mts_fast.inside_many f3C i1C f2C f i
mts_fast.seed_patch i i1C i1C f2C i1C i i1C
mts_fast.surf i f1C f f f
mts_fast.surf_max i f1C f2C
mts_fast.tor_fit f1C f2C f1C f1C f1C f1C f1C f1C f
mts_fast.tor_grow i i1C i1C i1C i f2C i1C i1C f2C i1C i1C f2C f2C f1C f1C f1C f1C f f f f f f
mts_fast.tor_hit i f1C f1C f1C f f
mts_fast.tor_raw f1C f1C f1C b i f1C f1C f1C f f1C
mts_fast.tor_solve2 i f1C i f1C f1C f f
mts_curved._build f2C i2C f1C f i i i
mts_curved._flood h1C i2C f2C b1C
mts_curved._place i i2C f2C f2C i1C b1C f f
mts_curved._query f2C f2C i2C f2C i1C h1C f1C f i i i f2C f f2C f1C i1C
mts_curved.flips f2C i2C h2C b1C f2C f2C i1C i f
mts_curved.move f2C i2C h2C b1C f2C f2C i1C i1C f i i f
mts_curved.opposite i2C
mts_curved.reduce f2C i2C i1C i f f f f f b1C
mts_curved.scores f2C i2C h2C b1C f2C f2C i1C
mts_curved.spread f2C i2C h2C i2C i2C b1C f2C f3C f f
"""


def main():
    import mts_fast
    if not mts_fast.HAVE:
        print('numba is not there: nothing to prepare'); return
    import mts_curved
    from numba import types
    T = {'f': types.float64, 'i': types.int64, 'h': types.int32, 'b': types.boolean}
    M = {'mts_fast': mts_fast, 'mts_curved': mts_curved}; n = bad = 0
    for line in LOOPS.split('\n'):
        w = line.split()
        if not w:
            continue
        mod, name = w[0].split('.'); f = getattr(M[mod], name, None)
        try:
            f.compile(tuple(T[t] if len(t) == 1 else types.Array(T[t[0]], int(t[1]), t[2]) for t in w[1:])); n += 1
        except Exception as ex:
            bad += 1; print('%s: %s' % (w[0], str(ex).split('\n')[0][:120]))
    print('%d loops ready%s' % (n, ', %d left for later' % bad if bad else ''))


if __name__ == '__main__':
    try:
        main()
    except Exception as ex:
        print('not prepared: %s: %s' % (type(ex).__name__, ex)); sys.exit(0)
