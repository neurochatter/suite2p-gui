"""
Three-state ROI curation state, stored alongside iscell.npy.

`iscell.npy` carries a binary cell / not-cell label, which conflates the
classifier's guess with a human decision: an ROI sitting on the "not cell" side
is indistinguishable from one nobody has reviewed yet. `cellstate.npy` adds the
missing axis -- has a human confirmed this ROI, and as what.

`iscell.npy` itself is untouched: still (n, 2) float64, column 0 the effective
binary label, column 1 the classifier probability. Every existing consumer keeps
working, and a dataset nobody has curated writes back bit-identical.

The two files are tied together by one invariant, enforced by `apply_to_iscell`:

    CELL     -> iscell True
    NOTCELL  -> iscell False
    UNSORTED -> iscell left as the classifier left it (provisional)
"""
import os
import logging

import numpy as np

logger = logging.getLogger(__name__)

UNSORTED = 0
CELL = 1
NOTCELL = 2

STATES = (UNSORTED, CELL, NOTCELL)
STATE_NAMES = {UNSORTED: "unsorted", CELL: "cell", NOTCELL: "not cell"}
# plural form, for labelling a whole panel
PANEL_LABELS = {UNSORTED: "unsorted", CELL: "cells", NOTCELL: "not cells"}
# abbreviated form, for labelling a view that shows two panels at once
PANEL_ABBREV = {UNSORTED: "Un.", CELL: "C.", NOTCELL: "N.C."}

# left-to-right order of the ROI panels in the GUI; flip this to put cells on the
# left again. Mask arrays are indexed by state value, not by screen column, so
# this constant only decides layout.
PANEL_ORDER = (NOTCELL, UNSORTED, CELL)
NPANEL = len(PANEL_ORDER)

FILENAME = "cellstate.npy"

DTYPE = np.int8


def default(ncells):
    """ curation state for a dataset nobody has reviewed: everything unsorted """
    return np.full(ncells, UNSORTED, dtype=DTYPE)


def path(basename):
    return os.path.join(basename, FILENAME)


def load(basename, ncells):
    """ read cellstate.npy from a save folder, falling back to all-unsorted

    a missing file is the normal case for any dataset processed before this
    existed, so it is not an error. a file of the wrong length or with values
    outside {0,1,2} is corrupt and is discarded loudly rather than silently
    mislabelling ROIs.
    """
    fname = path(basename)
    if not os.path.isfile(fname):
        return default(ncells)
    try:
        cellstate = np.load(fname)
    except (ValueError, OSError, RuntimeError, TypeError, EOFError) as e:
        logger.warning("could not read %s (%s), treating all ROIs as unsorted",
                       fname, e)
        return default(ncells)
    cellstate = np.asarray(cellstate).flatten()
    if cellstate.size != ncells:
        logger.warning(
            "%s has %d entries but there are %d ROIs, treating all as unsorted",
            fname, cellstate.size, ncells)
        return default(ncells)
    if not np.isin(cellstate, STATES).all():
        logger.warning("%s contains values outside %s, treating all as unsorted",
                       fname, STATES)
        return default(ncells)
    return cellstate.astype(DTYPE)


def save(basename, cellstate):
    np.save(path(basename), np.asarray(cellstate, dtype=DTYPE))


def apply_to_iscell(cellstate, iscell):
    """ force iscell to agree with the confirmed states, leaving unsorted alone

    returns a new bool array; unsorted ROIs keep whatever provisional label they
    came in with.
    """
    iscell = np.asarray(iscell).astype(bool).copy()
    cellstate = np.asarray(cellstate)
    iscell[cellstate == CELL] = True
    iscell[cellstate == NOTCELL] = False
    return iscell


def from_iscell(iscell):
    """ treat an existing binary label as fully confirmed curation

    not used when loading legacy datasets (those start unsorted) -- this is for
    callers that have just made a deliberate cell/not-cell decision for every
    ROI, e.g. hand-drawn ROIs.
    """
    iscell = np.asarray(iscell).astype(bool)
    return np.where(iscell, CELL, NOTCELL).astype(DTYPE)


def counts(cellstate):
    """ {state: n} for the GUI panel counters """
    cellstate = np.asarray(cellstate)
    return {s: int((cellstate == s).sum()) for s in STATES}


def bulk_threshold(cellstate, probcell, low, high):
    """ sort the unsorted ROIs the classifier is already confident about

    an unsorted ROI becomes NOTCELL when its classifier probability is at or
    below `low` and CELL when it is above `high`. Between the two it stays
    UNSORTED -- that band is where hand curation actually earns its keep.

    ROIs somebody has already confirmed are never touched, whichever side of
    the thresholds they land on, so a bulk sort cannot overwrite a decision
    made by hand.

    `low == high` collapses the band and reproduces the single cutoff suite2p
    has always used: every unsorted ROI is sorted one way or the other.

    returns a new state array; the inputs are not modified.
    """
    if not low <= high:
        raise ValueError("low threshold %r is above high threshold %r" %
                         (low, high))
    cellstate = np.asarray(cellstate, dtype=DTYPE).copy()
    probcell = np.asarray(probcell)
    if probcell.shape != cellstate.shape:
        raise ValueError("probcell has %d entries but cellstate has %d" %
                         (probcell.size, cellstate.size))
    unsorted = cellstate == UNSORTED
    cellstate[unsorted & (probcell <= low)] = NOTCELL
    cellstate[unsorted & (probcell > high)] = CELL
    return cellstate
