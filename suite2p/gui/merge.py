"""
Copyright © 2023 Howard Hughes Medical Institute, Authored by Carsen Stringer and Marius Pachitariu.
"""
import os
import sys
import time
import numpy as np
import pyqtgraph as pg
from tqdm import tqdm
from qtpy import QtGui
from qtpy.QtWidgets import QDialog, QLineEdit, QGridLayout, QMessageBox, QLabel, QPushButton, QWidget
from scipy import stats

from . import masks, io
from . import utils
from .. import curation
from ..detection.stats import roi_stats, median_pix
from ..extraction.dcnv import oasis, preprocess
from ..extraction.extract import extract_traces
from ..extraction.masks import create_cell_mask, create_cell_pix, create_neuropil_masks
from ..io.binary import BinaryFile
from ..run_s2p import _assign_torch_device


def distance_matrix(parent, ilist):
    idist = 1e6 * np.ones((len(ilist), len(ilist)))
    for ij, j in enumerate(ilist):
        for ik, k in enumerate(ilist):
            if ij < ik:
                idist[ij,
                      ik] = (((parent.stat[j]["ypix"][np.newaxis, :] -
                               parent.stat[k]["ypix"][:, np.newaxis])**2 +
                              (parent.stat[j]["xpix"][np.newaxis, :] -
                               parent.stat[k]["xpix"][:, np.newaxis])**2)**0.5).mean()
    return idist


def extraction_weights(parent, cells):
    """ how much each ROI's trace counts towards a merge of them all

    a trace is its pixels weighted by lam and divided by the total lam, so the
    trace of the union is the parents' traces recombined in proportion to the
    lam each was extracted with. Averaging them equally instead -- which is what
    a plain mean does -- lets a small dim ROI pull as hard on the result as the
    large bright one it was split off from.

    only the pixels a parent was actually extracted with count, so overlapping
    pixels, which extraction dropped, are left out of its weight too.
    """
    w = np.zeros(len(cells), "float64")
    for k, n in enumerate(cells):
        lam = parent.stat[n]["lam"]
        overlap = parent.stat[n].get("overlap")
        if overlap is not None and np.shape(overlap) == lam.shape:
            lam = lam[~overlap]
        w[k] = lam.sum()
    if w.sum() <= 0:
        # nothing to tell the ROIs apart by; fall back to the plain mean
        return np.full(w.size, 1.0 / max(w.size, 1))
    return w / w.sum()


def deconvolve(parent, dF, device=None):
    """ spikes from a neuropil-subtracted trace, the way the pipeline does it

    the pipeline baselines a trace before deconvolving it, and merged ROIs used
    to skip that step, which left their spks on a different footing from every
    other row of spks.npy.
    """
    batch_size = parent.ops["extraction"]["batch_size"]
    if "dcnv_preprocess" in parent.ops:
        if device is None:
            device = _assign_torch_device(parent.ops.get("torch_device", "cpu"))
        dF = preprocess(F=dF, fs=parent.ops["fs"], batch_size=batch_size,
                        device=device, **parent.ops["dcnv_preprocess"])
    return oasis(F=dF, batch_size=batch_size, tau=parent.ops["tau"],
                 fs=parent.ops["fs"])


def append_trace(parent, name, row):
    """ put one more ROI on the end of parent.<name>, without recopying it all

    `np.concatenate` cannot extend an array in place, so appending one trace to
    F, Fneu and spks meant allocating and filling a fresh copy of each -- on a
    full session several GB per merge, which is slow in its own right and, on a
    box already deep into swap, the thing that makes Alt+Enter unpredictable.

    Instead keep a buffer with room to spare and hand out a view of the used
    rows. The view is an ordinary C-contiguous ndarray, so everything that reads
    or writes parent.Fcell -- including np.save -- is unaffected; only every
    twentieth-odd merge pays for a copy, when the buffer is grown again.
    """
    arr = getattr(parent, name)
    bufs = parent.__dict__.setdefault("_trace_bufs", {})
    buf = bufs.get(name)
    n = arr.shape[0]
    if buf is None or arr.base is not buf or buf.shape[0] < n + 1:
        # reallocating from `arr` and not from `buf` is what makes this safe if
        # something else replaced the array behind our back (a reload, say)
        buf = np.empty((n + max(16, n // 20), arr.shape[1]), arr.dtype)
        buf[:n] = arr
        bufs[name] = buf
    buf[n] = row
    setattr(parent, name, buf[:n + 1])


def consumed_rois(parent):
    """ ROIs a merge has retired: still rows of stat, but replaced in the FOV

    read out of `imerge` rather than `inmerge` because `io.load` resets
    `inmerge`, which makes `imerge` the only record of a retirement that
    survives a reload.
    """
    consumed = set()
    for n in range(len(parent.stat)):
        consumed.update(int(k) for k in parent.stat[n].get("imerge", []))
    return consumed


def expand_selection(parent, ilist):
    """ split a merge selection into the ROIs to build from and the ROIs to retire

    merging onto an already-merged ROI has to rebuild the union from the
    *original* ROIs: their traces are the ones extraction produced, while the
    intermediate's is already a combination of them, and feeding that back in
    would count the same pixels twice.

    `retire` is everything the merge takes off the table -- those originals plus
    every intermediate in the selection -- and it is what goes into the new
    ROI's `imerge`, because that key is what every reader of a retirement
    consults: `masks.init_masks` to decide what to draw, `consumed_rois` to work
    out which ROIs are still real neighbours. Leaving the intermediate out of it
    left a duplicate of the merge on top of it, counted as a cell and
    re-extracted from zero pixels.
    """
    build, retire = [], []
    for n in ilist:
        n = int(n)
        retire.append(n)
        # `imerge` is transitive, so a merge of a merge of a merge still lists
        # the originals directly and this never has to recurse
        members = [int(k) for k in parent.stat[n]["imerge"]]
        if len(members) > 0:
            retire.extend(members)
            build.extend(k for k in members if len(parent.stat[k]["imerge"]) == 0)
        else:
            build.append(n)
    return np.unique(np.array(build)), np.unique(np.array(retire))


def normalize_retirements(parent):
    """ make a folder saved before this was tightened up agree about retirements

    Two things used to leave an ROI that a merge had replaced still looking live
    -- present in a panel count and in iscell.npy, while the FOV never draws it:

    * curating a merge pushed its own state onto its members, so marking a merge
      as a cell marked every ROI underneath it a cell as well;
    * merging onto an already-merged ROI left that intermediate out of the new
      ROI's `imerge`, so nothing recorded that it had been replaced, and
      re-extraction went on treating it as a live neighbour lying exactly on top
      of the ROI that replaced it.

    Both are repaired on load rather than left for the next save, so the counts
    a folder opens with are the ones it should have had. An intermediate is
    recognised by its `imerge` being a strict subset of another merge's: that
    can only happen when the second merge was built out of the first.

    returns (intermediates folded in, ROIs put back into retirement).
    """
    members = {n: set(int(k) for k in parent.stat[n].get("imerge", []))
               for n in range(len(parent.stat))
               if len(parent.stat[n].get("imerge", [])) > 0}

    # the merge that replaced each intermediate: the smallest one whose members
    # strictly contain its own. Strict containment can never cycle, so walking
    # the chain upwards always terminates.
    replaced_by = {}
    for n, mine in members.items():
        owner = None
        for m, theirs in members.items():
            if m != n and mine < theirs and (owner is None or theirs < members[owner]):
                owner = m
        if owner is not None:
            replaced_by[n] = owner

    adopted = 0
    for n in replaced_by:
        m = replaced_by.get(n)
        while m is not None:
            # `imerge` is transitive, so every merge above n has to list it
            if n not in members[m]:
                members[m].add(n)
                parent.stat[m]["imerge"] = np.array(sorted(members[m]))
                adopted += 1
            m = replaced_by.get(m)

    consumed = consumed_rois(parent)
    revived = [n for n in consumed if parent.cellstate[n] != curation.NOTCELL]
    for n in revived:
        parent.cellstate[n] = curation.NOTCELL
        parent.iscell[n] = False
    if adopted:
        print("folded %d merged ROI(s) into the merge that replaced them" % adopted)
    if revived:
        print("retired %d ROI(s) that a merge had already replaced" % len(revived))
    return adopted, len(revived)


def pending_merges(parent):
    """ merged ROIs whose traces are still the provisional weighted combination """
    if not hasattr(parent, "stat"):
        return []
    consumed = consumed_rois(parent)
    return [
        n for n in range(len(parent.stat))
        if len(parent.stat[n].get("imerge", [])) > 0 and
        not parent.stat[n].get("merge_extracted", False) and n not in consumed
    ]


def update_merge_menu(parent):
    """ keep the re-extract action showing how many merges are waiting """
    if not hasattr(parent, "reextractMerge"):
        return
    n = len(pending_merges(parent))
    if n == 0:
        parent.reextractMerge.setText("&Re-extract merged ROIs from binary")
    else:
        parent.reextractMerge.setText("&Re-extract %d merged ROI%s from binary" %
                                      (n, "" if n == 1 else "s"))
    parent.reextractMerge.setEnabled(n > 0)


def binary_path(parent):
    """ the registered binary, or None if it is not where the settings say """
    path = parent.ops.get("reg_file", "")
    if not path or not os.path.isfile(path):
        # the usual reason is that the folder was moved after processing
        path = os.path.join(parent.basename, "data.bin")
    return path if os.path.isfile(path) else None


class ProgressBinary:
    """ a BinaryFile that draws a progress bar as it is read through

    re-extraction is one pass over the registered binary, which on a full-length
    session is 150+ GB and takes minutes. It runs on the Qt main thread, so the
    window is frozen for the whole sweep and there is nothing to distinguish it
    from a hang. `extract_traces` does report progress, but through `logging` at
    INFO, and the GUI installs no handler -- so that output is dropped before it
    reaches the terminal. Rather than configure logging globally, or edit
    `extract_traces` (which the pipeline shares), count the frames on their way
    out of the file and draw the bar here.

    `extract_traces` only ever asks a binary for `shape` and a slice of frames,
    so forwarding those two is enough.
    """

    def __init__(self, f_reg, desc):
        self.f_reg = f_reg
        n_frames, Ly, Lx = f_reg.shape
        self.t0 = time.time()
        # counted in bytes rather than frames so the rate reads as MB/s, which
        # is the number to compare against the drive when this feels slow
        self.bar = tqdm(total=n_frames * Ly * Lx * 2, desc=desc, unit="B",
                        unit_scale=True, unit_divisor=1024, mininterval=1.0,
                        file=sys.stdout)

    @property
    def shape(self):
        return self.f_reg.shape

    def __getitem__(self, items):
        data = self.f_reg[items]
        self.bar.update(data.nbytes)
        return data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.bar.close()
        # tqdm's own elapsed goes with the bar; restate it so the terminal keeps
        # a plain line saying how long the sweep took
        print("read %s in %.1fs" % (self.f_reg.filename, time.time() - self.t0))


def do_merge(parent):
    dm = QMessageBox.question(
        parent,
        "Merge cells",
        "Do you want to merge selected cells?",
        QMessageBox.Yes | QMessageBox.No,
    )
    if dm == QMessageBox.Yes:
        merge_activity_masks(parent)
        parent.merged.append(parent.imerge)
        parent.update_plot()
        io.save_merge(parent, appended=True)
        update_merge_menu(parent)
        print(parent.merged)
        print("merged ROIs")


def merge_activity_masks(parent):
    print("merging activity... this may take some time")
    i0 = int(parent.roi_panel[parent.ichosen])
    ypix = np.zeros((0,), np.int32)
    xpix = np.zeros((0,), np.int32)
    lam = np.zeros((0,), np.float32)
    footprints = np.array([])
    F = np.zeros((0, parent.Fcell.shape[1]), np.float32)
    Fneu = np.zeros((0, parent.Fcell.shape[1]), np.float32)
    if parent.hasred:
        F_chan2 = np.zeros((0, parent.Fcell.shape[1]), np.float32)
        Fneu_chan2 = np.zeros((0, parent.Fcell.shape[1]), np.float32)
        if not hasattr(parent, "F_chan2"):
            parent.F_chan2 = np.load(os.path.join(parent.basename, "F_chan2.npy"))
            parent.Fneu_chan2 = np.load(os.path.join(parent.basename, "Fneu_chan2.npy"))

    probcell = []
    probredcell = []
    merged_cells, retired = expand_selection(parent, parent.imerge)

    for n in merged_cells:
        ypix = np.append(ypix, parent.stat[n]["ypix"])
        xpix = np.append(xpix, parent.stat[n]["xpix"])
        lam = np.append(lam, parent.stat[n]["lam"])
        footprints = np.append(footprints, parent.stat[n]["footprint"])
        F = np.append(F, parent.Fcell[n, :][np.newaxis, :], axis=0)
        Fneu = np.append(Fneu, parent.Fneu[n, :][np.newaxis, :], axis=0)
        if parent.hasred:
            F_chan2 = np.append(F_chan2, parent.F_chan2[n, :][np.newaxis, :], axis=0)
            Fneu_chan2 = np.append(Fneu_chan2, parent.Fneu_chan2[n, :][np.newaxis, :],
                                   axis=0)
        probcell.append(parent.probcell[n])
        probredcell.append(parent.probredcell[n])

    probcell = np.array(probcell)
    probredcell = np.array(probredcell)
    pmean = probcell.mean()
    prmean = probredcell.mean()

    # remove overlaps
    ipix = np.concatenate((ypix[:, np.newaxis], xpix[:, np.newaxis]), axis=1)
    _, goodi = np.unique(ipix, return_index=True, axis=0)
    ypix = ypix[goodi]
    xpix = xpix[goodi]
    lam = lam[goodi]

    ### compute statistics of merges
    stat0 = {}
    # every ROI this merge replaces, not just the ones its pixels came from
    stat0["imerge"] = retired
    if "iplane" in parent.stat[merged_cells[0]]:
        stat0["iplane"] = parent.stat[merged_cells[0]]["iplane"]
    stat0["ypix"] = ypix
    stat0["xpix"] = xpix
    stat0["med"] = median_pix(ypix, xpix)
    stat0["lam"] = lam / lam.sum()

    if "aspect" in parent.ops:
        d0 = np.array([int(parent.ops["aspect"] * 10), 10])
    else:
        d0 = parent.ops["diameter"]
        if isinstance(d0, int):
            d0 = [d0, d0]

    # red prob
    stat0["chan2_prob"] = -1
    # inmerge
    stat0["inmerge"] = -1
    # the trace below is the provisional weighted combination; reextract_merges
    # replaces it with one read from the binary, and flips this
    stat0["merge_extracted"] = False
    # which neighbours this footprint overlaps is only worked out at re-extraction
    stat0["overlap"] = np.zeros(ypix.size, bool)

    ### compute activity of merged cells
    # weighted, not averaged: the footprint above is the parents' raw lam
    # concatenated, so the trace has to be combined on the same terms or the
    # mask and the trace end up describing two different ROIs. This is exact
    # wherever the parents did not overlap each other; `reextract_merges` reads
    # the binary to settle the rest.
    # the weights are float64, so the sums come back float64; cast them back to
    # the traces' own dtype before they are appended. Concatenating a float64
    # row onto a float32 F promotes the entire (ncells, nframes) array, which
    # silently doubles F.npy, the resident set, and the cost of every later
    # merge -- for precision that a float32 pipeline never had.
    w = extraction_weights(parent, merged_cells)[:, np.newaxis]
    F = (F * w).sum(axis=0).astype(parent.Fcell.dtype, copy=False)
    Fneu = (Fneu * w).sum(axis=0).astype(parent.Fneu.dtype, copy=False)
    if parent.hasred:
        F_chan2 = (F_chan2 * w).sum(axis=0).astype(parent.F_chan2.dtype, copy=False)
        Fneu_chan2 = (Fneu_chan2 * w).sum(axis=0).astype(parent.Fneu_chan2.dtype,
                                                         copy=False)
    dF = F - parent.ops["extraction"]["neuropil_coefficient"] * Fneu
    # activity stats
    stat0["skew"] = stats.skew(dF)
    stat0["std"] = dF.std()
    stat0["snr"] = 1 - 0.5 * np.diff(dF).var() / dF.var()

    spks = deconvolve(parent, dF[np.newaxis, :])

    ### everything this merge replaces is retired in one place, further down.
    # upstream retired the originals there but tried to cut the intermediates
    # out here, with a column of `np.delete(parent.X, k, 0)` calls whose results
    # were thrown away. np.delete never deletes in place, so they changed
    # nothing -- they only allocated and discarded a full copy of every trace
    # array (gigabytes, per re-merged ROI), and the F_chan2 one raised
    # AttributeError outright on a single-channel recording. An ROI is retired
    # by `imerge`, `inmerge` and `cellstate`, not by being cut out of the arrays.

    # add cell to structs
    parent.stat = np.concatenate((parent.stat, np.array([stat0])), axis=0)
    parent.stat = roi_stats(parent.stat, parent.Ly, parent.Lx,
                            diameter=parent.ops["diameter"],
                            do_soma_crop=parent.ops["detection"]["soma_crop"],
                            max_overlap=None)
    parent.stat[-1]["lam"] = parent.stat[-1]["lam"] * merged_cells.size
    append_trace(parent, "Fcell", F)
    append_trace(parent, "Fneu", Fneu)
    if parent.hasred:
        append_trace(parent, "F_chan2", F_chan2)
        append_trace(parent, "Fneu_chan2", Fneu_chan2)
    append_trace(parent, "Spks", spks[0])
    iscell = np.array([parent.iscell[parent.ichosen]], dtype=bool)
    parent.iscell = np.concatenate((parent.iscell, iscell), axis=0)
    # the merged ROI inherits the curation state of the one that was selected,
    # and so lands in the same panel (i0)
    parent.cellstate = np.append(parent.cellstate,
                                 parent.cellstate[parent.ichosen])
    parent.roi_panel = np.append(parent.roi_panel, i0)
    parent.probcell = np.append(parent.probcell, pmean)
    parent.probredcell = np.append(parent.probredcell, -1)
    parent.redcell = np.append(parent.redcell, False)
    parent.notmerged = np.append(parent.notmerged, False)

    ### for GUI drawing
    ycirc, xcirc = utils.circle(parent.stat[-1]["med"], parent.stat[-1]["radius"])
    goodi = ((ycirc >= 0) & (xcirc >= 0) & (ycirc < parent.ops["Ly"]) &
             (xcirc < parent.ops["Lx"]))
    parent.stat[-1]["ycirc"] = ycirc[goodi]
    parent.stat[-1]["xcirc"] = xcirc[goodi]
    # boundary pixels, built the way io.load builds them for every other ROI.
    # The FOV draws the circle above, so nothing here noticed they were missing,
    # but reggui reads them straight out of stat and only computes them itself
    # for ROIs that are cells -- leaving a merge of two uncurated ROIs with no
    # boundary at all until the folder was next loaded.
    yext, xext = utils.boundary(parent.stat[-1]["ypix"].flatten(),
                                parent.stat[-1]["xpix"].flatten())
    parent.stat[-1]["yext"] = yext
    parent.stat[-1]["xext"] = xext

    # * add colors *
    masks.make_colors(parent)
    # bin the one new trace onto the end of Fbin, rather than re-binning every
    # ROI: this appends, it does not rewrite, so there is nothing to recompute
    parent.append_binned(1)

    # retire every ROI the merge replaced -- the originals it was built from and
    # any already-merged ROI it was dropped onto
    for n in retired:
        parent.stat[n]["inmerge"] = len(parent.stat) - 1
        parent.iscell[n] = False
        parent.cellstate[n] = curation.NOTCELL
        parent.roi_panel[n] = masks.panel_of(parent, n)
        masks.remove_roi(parent, n, i0)
    masks.add_roi(parent, len(parent.stat) - 1, i0)
    masks.redraw_masks(parent, ypix, xpix)


def reextract_merges(parent):
    """ replace the provisional merged traces with ones read from the binary

    the weighted combination in `merge_activity_masks` is exact wherever the
    merged ROIs did not overlap each other, but it cannot recover the pixels
    they shared -- extraction dropped those from both parents -- and it has no
    way to produce a neuropil trace for the surround of the union. Reading the
    binary settles both.

    every pending merge is done in one pass, so the cost is one sweep of the
    file however many merges have piled up. Merge freely, re-extract once at the
    end.
    """
    cells = pending_merges(parent)
    if len(cells) == 0:
        print("no merged ROIs are waiting to be re-extracted")
        return False
    path = binary_path(parent)
    if path is None:
        print("ERROR: no registered binary found (looked for %s and %s) -- "
              "merged traces are left as the weighted combination" %
              (parent.ops.get("reg_file", "<unset>"),
               os.path.join(parent.basename, "data.bin")))
        return False

    print("re-extracting %d merged ROI(s) from %s" % (len(cells), path))
    Ly, Lx = parent.ops["Ly"], parent.ops["Lx"]
    extraction = parent.ops["extraction"]

    # ROIs a merge consumed are still in stat, sitting underneath the ROI that
    # replaced them. They must not count as neighbours here, or every pixel of a
    # merged ROI looks overlapped and its surround looks walled in.
    consumed = consumed_rois(parent)
    active = np.array([n not in consumed for n in range(len(parent.stat))])
    cover = np.zeros((Ly, Lx), "int32")
    for n in np.flatnonzero(active):
        cover[parent.stat[n]["ypix"], parent.stat[n]["xpix"]] += 1
    for n in cells:
        stat = parent.stat[n]
        # >1 means some other surviving ROI claims the pixel as well
        stat["overlap"] = cover[stat["ypix"], stat["xpix"]] > 1

    cell_masks = [
        create_cell_mask(parent.stat[n], Ly=Ly, Lx=Lx,
                         allow_overlap=extraction["allow_overlap"]) for n in cells
    ]
    cell_pix = create_cell_pix(parent.stat[active], Ly=Ly, Lx=Lx,
                               lam_percentile=extraction["lam_percentile"])
    neuropil_masks = create_neuropil_masks(
        ypixs=[parent.stat[n]["ypix"] for n in cells],
        xpixs=[parent.stat[n]["xpix"] for n in cells],
        cell_pix=cell_pix,
        inner_neuropil_radius=extraction["inner_neuropil_radius"],
        min_neuropil_pixels=extraction["min_neuropil_pixels"],
        circular=extraction["circular_neuropil"],
    )

    device = _assign_torch_device(parent.ops.get("torch_device", "cpu"))
    f_reg = BinaryFile(Ly, Lx, path, write=False)
    with ProgressBinary(f_reg, "extracting") as f_prog:
        F, Fneu = extract_traces(f_prog, cell_masks, neuropil_masks,
                                 batch_size=extraction["batch_size"], device=device)
    f_reg.close()

    if parent.hasred and parent.ops.get("reg_file_chan2") and os.path.isfile(
            parent.ops["reg_file_chan2"]):
        f_reg2 = BinaryFile(Ly, Lx, parent.ops["reg_file_chan2"], write=False)
        with ProgressBinary(f_reg2, "extracting chan2") as f_prog2:
            F_chan2, Fneu_chan2 = extract_traces(f_prog2, cell_masks,
                                                 neuropil_masks,
                                                 batch_size=extraction["batch_size"],
                                                 device=device)
        f_reg2.close()
        for k, n in enumerate(cells):
            parent.F_chan2[n] = F_chan2[k]
            parent.Fneu_chan2[n] = Fneu_chan2[k]

    dF = F - extraction["neuropil_coefficient"] * Fneu
    spks = deconvolve(parent, dF, device=device)

    for k, n in enumerate(cells):
        parent.Fcell[n] = F[k]
        parent.Fneu[n] = Fneu[k]
        parent.Spks[n] = spks[k]
        parent.stat[n]["skew"] = stats.skew(dF[k])
        parent.stat[n]["std"] = dF[k].std()
        parent.stat[n]["snr"] = 1 - 0.5 * np.diff(dF[k]).var() / dF[k].var()
        parent.stat[n]["merge_extracted"] = True

    masks.make_colors(parent)
    parent.mode_change(parent.activityMode)
    io.save_merge(parent)
    update_merge_menu(parent)
    parent.update_plot()
    print("re-extracted %d merged ROI(s)" % len(cells))
    return True


class MergeWindow(QDialog):

    def __init__(self, parent=None):
        super(MergeWindow, self).__init__(parent)
        self.setGeometry(700, 300, 700, 700)
        self.setWindowTitle("Choose merge options")
        self.cwidget = QWidget(self)
        self.layout = QGridLayout()
        self.layout.setVerticalSpacing(2)
        self.layout.setHorizontalSpacing(25)
        self.cwidget.setLayout(self.layout)
        self.win = pg.GraphicsLayoutWidget()
        self.layout.addWidget(self.win, 11, 0, 4, 4)
        self.p0 = self.win.addPlot(row=0, col=0)
        self.p0.setMouseEnabled(x=False, y=False)
        self.p0.enableAutoRange(x=True, y=True)
        # initial settings values
        mkeys = ["corr_thres", "dist_thres"]
        mlabels = ["correlation threshold", "euclidean distance threshold"]
        self.settings = {"corr_thres": 0.8, "dist_thres": 100.0}
        self.layout.addWidget(QLabel("Press enter in a text box to update params"), 0,
                              0, 1, 2)
        self.layout.addWidget(
            QLabel("(Correlations use 'activity mode' and 'bin' from main GUI)"), 1, 0,
            1, 2)
        self.layout.addWidget(QLabel(">>>>>>>>>>>> Parameters <<<<<<<<<<<"), 2, 0, 1, 2)
        self.doMerge = QPushButton("merge selected ROIs", default=False,
                                   autoDefault=False)
        self.doMerge.clicked.connect(lambda: self.do_merge(parent))
        self.doMerge.setEnabled(False)
        self.layout.addWidget(self.doMerge, 9, 0, 1, 1)

        self.suggestMerge = QPushButton("next merge suggestion", default=False,
                                        autoDefault=False)
        self.suggestMerge.clicked.connect(lambda: self.suggest_merge(parent))
        self.suggestMerge.setEnabled(False)
        self.layout.addWidget(self.suggestMerge, 10, 0, 1, 1)

        self.nMerge = QLabel("= X possible merges found with these parameters")
        self.layout.addWidget(self.nMerge, 7, 0, 1, 2)

        self.iMerge = QLabel("suggested ROIs to merge: ")
        self.layout.addWidget(self.iMerge, 8, 0, 1, 2)

        self.editlist = []
        self.keylist = []
        k = 1
        for lkey, llabel in zip(mkeys, mlabels):
            qlabel = QLabel(llabel)
            qlabel.setFont(QtGui.QFont("Times", weight=QtGui.QFont.Bold))
            self.layout.addWidget(qlabel, k * 2 + 1, 0, 1, 2)
            qedit = LineEdit(lkey, self)
            qedit.set_text(self.settings)
            qedit.setFixedWidth(90)
            qedit.returnPressed.connect(lambda: self.compute_merge_list(parent))
            self.layout.addWidget(qedit, k * 2 + 2, 0, 1, 2)
            self.editlist.append(qedit)
            self.keylist.append(lkey)
            k += 1

        print("creating merge window... this may take some time")
        self.CC = np.matmul(parent.Fbin[parent.iscell],
                            parent.Fbin[parent.iscell].T) / parent.Fbin.shape[-1]
        self.CC /= np.matmul(parent.Fstd[parent.iscell][:, np.newaxis],
                             parent.Fstd[parent.iscell][np.newaxis, :]) + 1e-3
        self.CC -= np.diag(np.diag(self.CC))

        self.compute_merge_list(parent)

    def do_merge(self, parent):
        merge_activity_masks(parent)
        parent.merged.append(parent.imerge)
        parent.update_plot()
        io.save_merge(parent, appended=True)
        update_merge_menu(parent)

        self.cc_row = np.matmul(parent.Fbin[parent.iscell],
                                parent.Fbin[-1].T) / parent.Fbin.shape[-1]
        self.cc_row /= parent.Fstd[parent.iscell] * parent.Fstd[-1] + 1e-3
        self.cc_row[-1] = 0
        self.CC = np.concatenate((self.CC, self.cc_row[np.newaxis, :-1]), axis=0)
        self.CC = np.concatenate((self.CC, self.cc_row[:, np.newaxis]), axis=1)
        for n in parent.imerge:
            self.CC[parent.imerge] = 0
            self.CC[:, parent.imerge] = 0

        parent.ichosen = parent.stat.size - 1
        parent.imerge = [parent.ichosen]
        print("ROIs merged: %s" % parent.stat[parent.ichosen]["imerge"])
        self.compute_merge_list(parent)

    def compute_merge_list(self, parent):
        print("computing automated merge suggestions...")
        for k, key in enumerate(self.keylist):
            self.settings[key] = self.editlist[k].get_text()
        goodind = []
        NN = len(parent.stat[parent.iscell])
        notused = np.ones(NN, "bool")  # not in a suggested merge
        icell = np.where(parent.iscell)[0]
        for k in range(NN):
            if notused[k]:
                ilist = [
                    i for i, x in enumerate(self.CC[k]) if x >= self.settings["corr_thres"]
                ]
                ilist.append(k)
                if len(ilist) > 1:
                    for n, i in enumerate(ilist):
                        if notused[i]:
                            ilist[n] = icell[i]
                            if parent.stat[ilist[n]]["inmerge"] > 0:
                                ilist[n] = parent.stat[ilist[n]]["inmerge"]
                    ilist = np.unique(np.array(ilist))
                    if ilist.size > 1:
                        idist = distance_matrix(parent, ilist)
                        idist = idist.min(axis=1)
                        ilist = ilist[idist <= self.settings["dist_thres"]]
                        if ilist.size > 1:
                            for i in ilist:
                                notused[parent.iscell[:i].sum()] = False
                            goodind.append(ilist)
        self.set_merge_list(parent, goodind)

    def set_merge_list(self, parent, goodind):
        self.nMerge.setText("= %d possible merges found with these parameters" %
                            len(goodind))
        self.merge_list = goodind
        self.n = 0
        if len(self.merge_list) > 0:
            self.suggestMerge.setEnabled(True)
            self.unmerged = np.ones(len(self.merge_list), bool)
            self.suggest_merge(parent)

    def suggest_merge(self, parent):
        parent.ichosen = self.merge_list[self.n][0]
        parent.imerge = list(self.merge_list[self.n])
        if self.unmerged[self.n]:
            self.iMerge.setText("suggested ROIs to merge: %s" % parent.imerge)
            self.doMerge.setEnabled(True)
            self.p0.clear()
            cell0 = parent.imerge[0]
            sstring = ""
            for i in parent.imerge[1:]:
                rgb = parent.colors["cols"][0, i]
                pen = pg.mkPen(rgb, width=3)
                scatter = pg.ScatterPlotItem(parent.Fbin[cell0], parent.Fbin[i],
                                             pen=pen)
                self.p0.addItem(scatter)
                sstring += " %d " % i
            self.p0.setLabel("left", sstring)
            self.p0.setLabel("bottom", str(cell0))
        else:
            # set to the merged ROI index
            parent.ichosen = parent.stat[parent.ichosen]["inmerge"]
            parent.imerge = [parent.ichosen]
            self.iMerge.setText("ROIs merged: %s" %
                                list(parent.stat[parent.ichosen]["imerge"]))
            self.doMerge.setEnabled(False)
            self.p0.clear()

        self.n += 1
        if self.n > len(self.merge_list) - 1:
            self.n = 0
        parent.checkBoxz.setChecked(True)
        parent.update_plot()
        parent.win.show()
        parent.show()


class LineEdit(QLineEdit):

    def __init__(self, key, parent=None):
        super(LineEdit, self).__init__(parent)
        self.key = key
        #self.textEdited.connect(lambda: self.edit_changed(parent.ops, k))

    def get_text(self):
        key = self.key
        okey = float(self.text())
        return okey

    def set_text(self, settings):
        key = self.key
        dstr = str(settings[key])
        self.setText(dstr)


def apply(parent):
    """ re-apply the classifier threshold to ROIs nobody has confirmed yet

    confirmed cells and confirmed not-cells keep the label the human gave them;
    only unsorted ROIs pick up the new provisional call.
    """
    classval = float(parent.probedit.text())
    iscell = parent.probcell > classval
    unsorted = parent.cellstate == curation.UNSORTED
    iscell = np.where(unsorted, iscell, parent.iscell)
    masks.flip_for_class(parent, iscell)
    parent.update_plot()
    io.save_iscell(parent)
