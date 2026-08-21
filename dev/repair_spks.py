#!/usr/bin/env python
"""Repair spks.npy rows that the GUI overwrote with display-scaled values.

`gui/traces.py:plot_trace` used to take `sp = parent.Spks[n, :]` -- a *view* --
and then rescale it in place to plot it against the F/Fneu band::

    sp /= sp.max()
    sp *= fmax - fmin

so simply clicking an ROI replaced its deconvolved trace, in memory, with the
same trace squashed onto the display range. Anything that saved afterwards
(`save_merge`, i.e. every Alt+Enter and every Ctrl+E) wrote that back to
spks.npy. F.npy and Fneu.npy were only ever read, so they are intact -- which is
what makes the damage repairable.

A mangled row is recognisable because the rescaling drives its maximum to
exactly the F/Fneu display range, and because applying the rescaling a second
time is a no-op, a row clicked many times looks the same as one clicked once.
The repair re-runs the pipeline's own deconvolution on that row's F and Fneu.

    python dev/repair_spks.py <plane folder> [<plane folder> ...]        # report
    python dev/repair_spks.py --write <plane folder> [...]               # repair

`--write` renames the existing spks.npy to spks.npy.bak (kept, never
overwritten) before writing the repaired file.
"""
import argparse
import os
import sys

import numpy as np

from suite2p.extraction import oasis, preprocess
from suite2p.run_s2p import _assign_torch_device

# the rescale lands the row's max on the display range to within float32; a real
# deconvolved trace matching that to 5 decimal places by chance does not happen
TOL = 1e-5


def display_range(f, fneu):
    """ the fmax - fmin that plot_trace would have scaled this row onto """
    if np.ptp(fneu) == 0:
        return float(f.max() - f.min())
    return float(max(f.max(), fneu.max()) - min(f.min(), fneu.min()))


def mangled_rows(F, Fneu, Spks):
    bad = []
    for n in range(Spks.shape[0]):
        smax = float(np.asarray(Spks[n]).max())
        if smax <= 0:
            continue
        rng = display_range(np.asarray(F[n]), np.asarray(Fneu[n]))
        if rng > 0 and abs(smax - rng) / rng < TOL:
            bad.append(n)
    return bad


def deconvolve(dF, ops):
    device = _assign_torch_device(ops.get("torch_device", "cpu"))
    batch_size = ops["extraction"]["batch_size"]
    if "dcnv_preprocess" in ops:
        dF = preprocess(F=dF, fs=ops["fs"], batch_size=batch_size, device=device,
                        **ops["dcnv_preprocess"])
    return oasis(F=dF, batch_size=batch_size, tau=ops["tau"], fs=ops["fs"])


def load_ops(folder):
    path = os.path.join(folder, "ops.npy")
    if os.path.isfile(path):
        return np.load(path, allow_pickle=True).item()
    ops = {}
    for name in ("db.npy", "settings.npy", "reg_outputs.npy", "detect_outputs.npy"):
        p = os.path.join(folder, name)
        if os.path.isfile(p):
            ops.update(np.load(p, allow_pickle=True).item())
    if not ops:
        raise SystemExit("no ops.npy (or settings.npy/db.npy) in %s" % folder)
    return ops


def repair(folder, write):
    F = np.load(os.path.join(folder, "F.npy"), mmap_mode="r")
    Fneu = np.load(os.path.join(folder, "Fneu.npy"), mmap_mode="r")
    Spks = np.load(os.path.join(folder, "spks.npy"), mmap_mode="r")
    bad = mangled_rows(F, Fneu, Spks)
    print("%s: %d of %d rows overwritten" % (folder, len(bad), Spks.shape[0]))
    if not bad or not write:
        if bad and not write:
            print("  (dry run -- pass --write to repair)")
        return len(bad)

    ops = load_ops(folder)
    neu = ops["extraction"]["neuropil_coefficient"]
    dF = np.asarray(F[bad], np.float32) - neu * np.asarray(Fneu[bad], np.float32)
    spks = deconvolve(dF, ops)

    out = np.array(Spks)  # the mmap is read-only; repair a real copy
    out[bad] = spks
    del F, Fneu, Spks

    dst = os.path.join(folder, "spks.npy")
    bak = dst + ".bak"
    if os.path.exists(bak):
        print("  %s already exists; leaving it alone" % bak)
    else:
        os.rename(dst, bak)
        print("  kept the damaged file as %s" % bak)
    np.save(dst, out)
    print("  rewrote %d rows of %s" % (len(bad), dst))
    return len(bad)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="+", help="planeX folder(s) to check")
    ap.add_argument("--write", action="store_true",
                    help="repair in place (keeps spks.npy.bak)")
    args = ap.parse_args(argv)
    total = sum(repair(f, args.write) for f in args.folders)
    print("\n%d damaged row(s) in total" % total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
