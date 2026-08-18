"""
Tests for the three-state ROI curation labels in suite2p/curation.py.
"""
import numpy as np
import pytest

from suite2p import curation


def test_default_is_all_unsorted():
    cellstate = curation.default(5)
    assert cellstate.shape == (5,)
    assert cellstate.dtype == curation.DTYPE
    assert (cellstate == curation.UNSORTED).all()


def test_panel_order_covers_every_state():
    assert sorted(curation.PANEL_ORDER) == sorted(curation.STATES)
    assert curation.NPANEL == len(curation.STATES)


def test_apply_to_iscell_forces_confirmed_and_spares_unsorted():
    cellstate = np.array([curation.CELL, curation.NOTCELL, curation.UNSORTED,
                          curation.UNSORTED], curation.DTYPE)
    iscell = np.array([False, True, True, False])
    out = curation.apply_to_iscell(cellstate, iscell)
    assert list(out) == [True, False, True, False]
    # the input must not be mutated
    assert list(iscell) == [False, True, True, False]


def test_from_iscell_round_trips():
    iscell = np.array([True, False, True])
    cellstate = curation.from_iscell(iscell)
    assert list(cellstate) == [curation.CELL, curation.NOTCELL, curation.CELL]
    assert list(curation.apply_to_iscell(cellstate, ~iscell)) == list(iscell)


def test_counts():
    cellstate = np.array([0, 1, 1, 2], curation.DTYPE)
    assert curation.counts(cellstate) == {
        curation.UNSORTED: 1,
        curation.CELL: 2,
        curation.NOTCELL: 1,
    }


def test_load_missing_file_is_all_unsorted(tmp_path):
    cellstate = curation.load(str(tmp_path), 7)
    assert cellstate.shape == (7,)
    assert (cellstate == curation.UNSORTED).all()


def test_save_load_round_trip(tmp_path):
    cellstate = np.array([curation.UNSORTED, curation.CELL, curation.NOTCELL],
                         curation.DTYPE)
    curation.save(str(tmp_path), cellstate)
    assert np.array_equal(curation.load(str(tmp_path), 3), cellstate)


@pytest.mark.parametrize("bad", [
    np.zeros(2, "int8"),          # wrong length for ncells=3
    np.array([0, 1, 7], "int8"),  # value outside {0, 1, 2}
])
def test_load_rejects_corrupt_file(tmp_path, bad):
    np.save(curation.path(str(tmp_path)), bad)
    cellstate = curation.load(str(tmp_path), 3)
    assert cellstate.shape == (3,)
    assert (cellstate == curation.UNSORTED).all()


def test_bulk_threshold_sorts_only_the_confident_unsorted():
    cellstate = curation.default(5)
    probcell = np.array([0.02, 0.2, 0.5, 0.8, 0.95])
    out = curation.bulk_threshold(cellstate, probcell, 0.2, 0.8)
    # <= low is not cell, > high is cell, the band in between is left alone
    assert list(out) == [curation.NOTCELL, curation.NOTCELL, curation.UNSORTED,
                         curation.UNSORTED, curation.CELL]
    # the input must not be mutated
    assert (cellstate == curation.UNSORTED).all()


def test_bulk_threshold_never_touches_confirmed_rois():
    cellstate = np.array([curation.CELL, curation.NOTCELL], curation.DTYPE)
    # both are on the wrong side of the thresholds for the state they hold
    probcell = np.array([0.01, 0.99])
    out = curation.bulk_threshold(cellstate, probcell, 0.2, 0.8)
    assert np.array_equal(out, cellstate)


def test_bulk_threshold_equal_bounds_is_the_classic_single_cutoff():
    cellstate = curation.default(4)
    probcell = np.array([0.1, 0.5, 0.5001, 0.9])
    out = curation.bulk_threshold(cellstate, probcell, 0.5, 0.5)
    assert not (out == curation.UNSORTED).any()
    assert np.array_equal(out == curation.CELL, probcell > 0.5)


def test_bulk_threshold_rejects_inverted_bounds():
    with pytest.raises(ValueError):
        curation.bulk_threshold(curation.default(2), np.zeros(2), 0.8, 0.2)


def test_bulk_threshold_rejects_mismatched_lengths():
    with pytest.raises(ValueError):
        curation.bulk_threshold(curation.default(3), np.zeros(2), 0.2, 0.8)
