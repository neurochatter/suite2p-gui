"""
Tests for the in-place .npy row append that keeps Alt+Enter off the disk.

`save_traces` rewrites a trace file only when it has to; a merge appends one ROI
and the rest of the gigabytes on disk are already correct. The append edits the
shape in the header and puts the new rows on the end, so these tests care about
two things: that the fast path is actually taken (a silent fall-back to
`np.save` is correct but defeats the point), and that every way it can go wrong
ends in a full rewrite rather than a damaged file.
"""
import os

import numpy as np
import pytest

from suite2p.gui.io import save_traces, _append_traces


def rows(n, T=64, seed=0):
    return np.random.default_rng(seed).random((n, T)).astype(np.float32)


def test_append_is_taken_and_exact(tmp_path):
    p = str(tmp_path / "F.npy")
    a = rows(5)
    np.save(p, a)
    b = np.concatenate((a, rows(1, seed=1)))
    assert _append_traces(p, b) is True
    assert np.array_equal(np.load(p), b)


def test_repeated_appends_survive_a_header_length_change(tmp_path):
    # 9 -> 10 rows lengthens the shape written into the header, which is the
    # case that would overflow the padding if the padding were not respected
    p = str(tmp_path / "F.npy")
    a = rows(3)
    np.save(p, a)
    for i in range(20):
        a = np.concatenate((a, rows(1, seed=i + 10)))
        assert _append_traces(p, a) is True, "fell back at %d rows" % len(a)
        assert np.array_equal(np.load(p), a)


def test_appended_file_is_still_memory_mappable(tmp_path):
    p = str(tmp_path / "F.npy")
    a = rows(4)
    np.save(p, a)
    b = np.concatenate((a, rows(2, seed=2)))
    save_traces(p, b, appended=True)
    assert np.array_equal(np.asarray(np.load(p, mmap_mode="r")), b)


def test_appending_a_view_into_a_larger_buffer(tmp_path):
    # merge.append_trace hands out a view of a buffer with spare capacity
    p = str(tmp_path / "F.npy")
    buf = rows(10)
    np.save(p, buf[:5])
    save_traces(p, buf[:6], appended=True)
    assert np.array_equal(np.load(p), buf[:6])


@pytest.mark.parametrize("appended", [False, True])
def test_edited_rows_need_the_full_rewrite(tmp_path, appended):
    """ appended=True may only be passed when nothing existing changed """
    p = str(tmp_path / "F.npy")
    a = rows(5)
    np.save(p, a)
    a = a.copy()
    a[0] = 42.0
    save_traces(p, a, appended=appended)
    # appended=True is documented as append-only, so it is allowed to miss the
    # edit; appended=False -- what re-extraction uses -- must not
    assert appended or np.array_equal(np.load(p), a)


def test_dtype_mismatch_falls_back_to_a_full_write(tmp_path):
    p = str(tmp_path / "F.npy")
    a64 = rows(5).astype(np.float64)
    np.save(p, a64)
    a32 = np.concatenate((a64, rows(1, seed=3))).astype(np.float32)
    assert _append_traces(p, a32) is False
    save_traces(p, a32, appended=True)
    out = np.load(p)
    assert out.dtype == np.float32 and np.array_equal(out, a32)


def test_unexpected_file_length_is_refused(tmp_path):
    p = str(tmp_path / "F.npy")
    a = rows(5)
    np.save(p, a)
    with open(p, "ab") as f:
        f.write(b"\0" * 16)
    assert _append_traces(p, np.concatenate((a, rows(1, seed=4)))) is False


def test_no_growth_leaves_the_file_alone(tmp_path):
    p = str(tmp_path / "F.npy")
    a = rows(5)
    np.save(p, a)
    size = os.path.getsize(p)
    save_traces(p, a, appended=True)
    assert os.path.getsize(p) == size
    assert np.array_equal(np.load(p), a)


def test_fewer_rows_falls_back_to_a_full_write(tmp_path):
    p = str(tmp_path / "F.npy")
    a = rows(5)
    np.save(p, a)
    save_traces(p, a[:3], appended=True)
    assert np.array_equal(np.load(p), a[:3])


def test_missing_file_is_written_from_scratch(tmp_path):
    p = str(tmp_path / "F.npy")
    a = rows(5)
    save_traces(p, a, appended=True)
    assert np.array_equal(np.load(p), a)
