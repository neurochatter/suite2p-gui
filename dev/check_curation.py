"""
Read-only invariant checker for the three-state curation work.

Point it at one or more suite2p save folders (the directory holding stat.npy):

    python dev/check_curation.py scratch/testdata/tone_d1/suite2p/plane0

It never writes anything. Run it after each hand-test in the GUI -- the whole
point of the sidecar design is that iscell.npy stays valid on its own, and that
only holds if cellstate.npy stays row-aligned with it.
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from suite2p import curation  # noqa: E402


def check(folder):
    problems = []
    note = []

    stat_path = os.path.join(folder, "stat.npy")
    iscell_path = os.path.join(folder, "iscell.npy")
    state_path = curation.path(folder)

    if not os.path.isfile(stat_path):
        return ["no stat.npy in %s" % folder], []
    if not os.path.isfile(iscell_path):
        return ["no iscell.npy in %s" % folder], []

    stat = np.load(stat_path, allow_pickle=True)
    iscell = np.load(iscell_path)
    nstat = len(stat)

    note.append("stat.npy      %d ROIs" % nstat)
    note.append("iscell.npy    shape %s dtype %s" % (iscell.shape, iscell.dtype))

    if iscell.ndim != 2 or iscell.shape[1] != 2:
        problems.append("iscell.npy should be (n, 2), got %s" % (iscell.shape,))
        return problems, note
    if iscell.shape[0] != nstat:
        problems.append("iscell.npy has %d rows, stat.npy has %d" %
                        (iscell.shape[0], nstat))
    col0 = np.unique(iscell[:, 0])
    if not np.isin(col0, [0, 1]).all():
        problems.append("iscell.npy column 0 must stay binary, found %s" % col0)
    note.append("  cells %d / not-cells %d" %
                (int(iscell[:, 0].sum()), int((1 - iscell[:, 0]).sum())))

    if not os.path.isfile(state_path):
        note.append("cellstate.npy missing -> every ROI reads as unsorted")
        return problems, note

    cellstate = np.load(state_path)
    note.append("cellstate.npy shape %s dtype %s" %
                (cellstate.shape, cellstate.dtype))

    if cellstate.ndim != 1:
        problems.append("cellstate.npy should be 1-D, got %s" % (cellstate.shape,))
        return problems, note
    if cellstate.size != nstat:
        problems.append("cellstate.npy has %d entries, stat.npy has %d ROIs" %
                        (cellstate.size, nstat))
        return problems, note
    bad = np.setdiff1d(np.unique(cellstate), np.array(curation.STATES))
    if bad.size:
        problems.append("cellstate.npy has values outside %s: %s" %
                        (curation.STATES, bad))

    n = curation.counts(cellstate)
    note.append("  unsorted %d / cell %d / not-cell %d" %
                (n[curation.UNSORTED], n[curation.CELL], n[curation.NOTCELL]))

    # the invariant: confirmed states must agree with iscell column 0
    binary = iscell[:, 0].astype(bool)
    wrong_cell = np.flatnonzero((cellstate == curation.CELL) & ~binary)
    wrong_not = np.flatnonzero((cellstate == curation.NOTCELL) & binary)
    if wrong_cell.size:
        problems.append("%d ROIs are confirmed CELL but iscell==0 (e.g. %s)" %
                        (wrong_cell.size, wrong_cell[:5]))
    if wrong_not.size:
        problems.append("%d ROIs are confirmed NOTCELL but iscell==1 (e.g. %s)" %
                        (wrong_not.size, wrong_not[:5]))

    return problems, note


def main(folders):
    failed = False
    for folder in folders:
        print("== %s" % folder)
        problems, note = check(folder)
        for line in note:
            print("   %s" % line)
        for line in problems:
            print("   FAIL: %s" % line)
        if problems:
            failed = True
        else:
            print("   OK")
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1:]))
