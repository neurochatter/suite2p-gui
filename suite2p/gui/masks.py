"""
Copyright © 2023 Howard Hughes Medical Institute, Authored by Carsen Stringer and Marius Pachitariu.
"""
from pathlib import Path
import time
import matplotlib.cm
import numpy as np
import pyqtgraph as pg
from qtpy import QtGui, QtCore
from qtpy.QtWidgets import (QPushButton, QButtonGroup, QLabel, QComboBox, QLineEdit,
                            QWidget, QHBoxLayout)
from matplotlib.colors import hsv_to_rgb

import suite2p.gui.merge
from . import traces
from . import io
from .. import curation

# number of side-by-side ROI images, one per curation state. every class-keyed
# array has this as its leading dimension, and panel i shows the ROIs whose
# state is PANEL_STATES[i] -- left to right, not-cell / unsorted / cell
NPANEL = curation.NPANEL
PANEL_STATES = curation.PANEL_ORDER
# state value -> panel index
PANEL_OF_STATE = {s: i for i, s in enumerate(PANEL_STATES)}


def panel_of(parent, n):
    """ panel ROI n belongs in, given its current curation state """
    return PANEL_OF_STATE[int(parent.cellstate[n])]


def panel_index(parent):
    """ which panel each ROI belongs in, as an int array of length ncells """
    panel = np.zeros(len(parent.cellstate), np.int32)
    for state, i in PANEL_OF_STATE.items():
        panel[parent.cellstate == state] = i
    return panel


def make_buttons(parent, b0):
    """ color buttons at row b0 """
    # color buttons
    parent.color_names = [
        "A: random", "S: skew", "D: compact", "F: snr", "G: aspect_ratio",
        "H: chan2_prob", "J: classifier, cell prob=", "K: correlations, bin=",
        "L: corr with 1D var, bin=^^^", "M: rastermap / custom"
    ]
    parent.colorbtns = QButtonGroup(parent)
    clabel = QLabel(parent)
    clabel.setText("<font color='white'>Colors</font>")
    clabel.setFont(parent.boldfont)
    parent.l0.addWidget(clabel, b0, 0, 1, 1)

    iwid = 65

    # add colormaps
    parent.CmapChooser = QComboBox()
    cmaps = [
        "hsv", "viridis", "plasma", "inferno", "magma", "cividis", "viridis_r",
        "plasma_r", "inferno_r", "magma_r", "cividis_r"
    ]
    parent.CmapChooser.addItems(cmaps)
    parent.CmapChooser.setCurrentIndex(0)
    parent.CmapChooser.activated.connect(lambda: cmap_change(parent))
    parent.CmapChooser.setFont(QtGui.QFont("Arial", 8))
    parent.CmapChooser.setFixedWidth(iwid)
    parent.l0.addWidget(parent.CmapChooser, b0, 1, 1, 1)

    nv = b0
    b = 0
    # colorbars for different statistics
    colorsAll = parent.color_names.copy()
    for names in colorsAll:
        btn = ColorButton(b, "&" + names, parent)
        parent.colorbtns.addButton(btn, b)
        if b > 4 and b < 8:
            parent.l0.addWidget(btn, nv + b + 1, 0, 1, 1)
        else:
            parent.l0.addWidget(btn, nv + b + 1, 0, 1, 2)
        btn.setEnabled(False)
        parent.color_names[b] = parent.color_names[b][3:]
        b += 1
    parent.chan2edit = QLineEdit(parent)
    parent.chan2edit.setText("0.6")
    parent.chan2edit.setFixedWidth(iwid)
    parent.chan2edit.setAlignment(QtCore.Qt.AlignRight)
    parent.chan2edit.returnPressed.connect(lambda: chan2_prob(parent))
    parent.l0.addWidget(parent.chan2edit, nv + b - 4, 1, 1, 1)

    parent.probedit = QLineEdit(parent)
    parent.probedit.setText("0.5")
    parent.probedit.setFixedWidth(iwid)
    parent.probedit.setAlignment(QtCore.Qt.AlignRight)
    parent.probedit.returnPressed.connect(lambda: suite2p.gui.merge.apply(parent))
    parent.l0.addWidget(parent.probedit, nv + b - 3, 1, 1, 1)

    parent.binedit = QLineEdit(parent)
    parent.binedit.setValidator(QtGui.QIntValidator(0, 500))
    parent.binedit.setText("1")
    parent.binedit.setFixedWidth(iwid)
    parent.binedit.setAlignment(QtCore.Qt.AlignRight)
    parent.binedit.returnPressed.connect(
        lambda: parent.mode_change(parent.activityMode))
    parent.l0.addWidget(parent.binedit, nv + b - 2, 1, 1, 1)
    b0 = nv + b + 2
    return b0


def cmap_change(parent):
    index = parent.CmapChooser.currentIndex()
    parent.ops_plot["colormap"] = parent.CmapChooser.itemText(index)
    if parent.loaded:
        print("colormap changed to %s, loading..." % parent.ops_plot["colormap"])
        for c in range(1, len(parent.color_names)):
            apply_color_range(parent, c)
        parent.colormat = draw_colorbar(parent.ops_plot["colormap"])
        parent.update_plot()


def hsv2rgb(cols):
    cols = cols[:, np.newaxis]
    cols = np.concatenate((cols, np.ones_like(cols), np.ones_like(cols)), axis=-1)
    cols = (255 * hsv_to_rgb(cols)).astype(np.uint8)
    return cols


# percentiles the automatic colour range falls back to when a caller has no
# range of its own to offer
AUTO_PCT = 2.0

# "J: classifier, cell prob=". Unlike every other stat-derived colour this one
# is not a key of `stat`, so it has to be filled from `parent.probcell`.
CLASSIFIER_COLOR = 6


def set_color_stat(parent, c, raw, lo=None, hi=None, repaint=True, blank=None):
    """ record the raw per-ROI statistic behind colour c, then draw it

    Keeping the unnormalised values is what makes a manual range possible at
    all: colors["istat"] has already been squashed to 0-1 by the time it is
    stored, so rescaling has nothing to start from. `lo`/`hi` are the
    automatic range -- what gets used when nothing is pinned -- and default
    to a percentile clip. `blank` marks ROIs that get no colour at all,
    and is kept with the colour so that re-ranging does not resurrect them.
    """
    raw = np.asarray(raw, np.float64).flatten()
    parent.colors["raw"][c] = raw
    parent.colors["blank"][c] = blank
    if lo is None or hi is None:
        lo, hi = np.percentile(raw, [AUTO_PCT, 100 - AUTO_PCT])
    parent.colors["auto"][c] = [float(lo), float(hi)]
    apply_color_range(parent, c, repaint=repaint)


def color_range(parent, c):
    """ (lo, hi) colour c is actually drawn with; a pinned bound wins """
    lo, hi = parent.colors["auto"][c]
    ulo, uhi = parent.colors["user"][c]
    lo = lo if ulo is None else ulo
    hi = hi if uhi is None else uhi
    if not hi > lo:
        # a constant statistic, or bounds that collapsed onto each other
        hi = lo + 1e-6
    return lo, hi


def apply_color_range(parent, c, repaint=True):
    """ re-map colour c's statistic through whatever range is in force """
    lo, hi = color_range(parent, c)
    istat = np.clip((parent.colors["raw"][c] - lo) / (hi - lo), 0, 1)
    col = istat_transform(istat, parent.ops_plot["colormap"])
    blank = parent.colors["blank"][c]
    if blank is not None:
        col[blank] = 0
    parent.colors["istat"][c] = istat
    parent.colors["cols"][c] = col
    parent.colors["colorbar"][c] = [lo, (lo + hi) / 2, hi]
    # the RGB stack does not exist until init_masks has run
    if repaint and isinstance(parent.colors["RGB"], np.ndarray):
        rgb_masks(parent, col, c)


def set_class_color(parent, repaint=True):
    """ draw the classifier colour from the current cell probabilities

    Ranged on the actual min and max rather than a percentile clip: the
    probabilities already span the full 0-1 the colormap is there to show, and
    clipping the ends throws away the confident calls at both.
    """
    istat = np.asarray(getattr(parent, "probcell", []), np.float64).flatten()
    if istat.size != len(parent.stat):
        # a probability per ROI, or nothing: a scale that does not line up with
        # the ROIs colours them by the wrong numbers, which is worse than
        # leaving this colour unpainted
        return
    set_color_stat(parent, CLASSIFIER_COLOR, istat, istat.min(), istat.max(),
                   repaint=repaint)


def make_colors(parent):
    ncells = len(parent.stat)
    ncolors = len(parent.color_names)
    parent.colors["colorbar"] = [[0, 0.5, 1] for _ in range(ncolors)]
    parent.colors["cols"] = np.zeros((ncolors, ncells, 3), np.uint8)
    parent.colors["istat"] = np.zeros((ncolors, ncells), np.float32)
    # float64: the colour transform rounds to 8 bits and a float32 statistic
    # tips the odd ROI onto the other side of a rounding boundary
    parent.colors["raw"] = np.zeros((ncolors, ncells), np.float64)
    parent.colors["auto"] = [[0.0, 1.0] for _ in range(ncolors)]
    parent.colors["blank"] = [None] * ncolors
    # pinned ranges outlive a merge and a reload: they are in data units, and
    # holding one file's scale while stepping through the next is the point
    if len(parent.colors.get("user", [])) != ncolors:
        parent.colors["user"] = [[None, None] for _ in range(ncolors)]
    np.random.seed(seed=0)
    allcols = np.random.random((ncells,))
    if "meanImg_chan2" in parent.ops:
        allcols = allcols / 1.4
        allcols = allcols + 0.1
        print(f"number of red cells: {parent.redcell.sum()}")
        parent.randcols = allcols.copy()
        allcols[parent.redcell] = 0
    else:
        parent.randcols = allcols
    parent.colors["istat"][0] = parent.randcols
    parent.colors["cols"][0] = hsv2rgb(allcols)

    # the stat-derived colours. init_masks has not built the RGB stack yet, so
    # these only fill in the colour tables
    for b, names in enumerate(parent.color_names[:-3]):
        if b == 0:
            continue
        if b == CLASSIFIER_COLOR:
            # the classifier probability is an array of its own, not a stat
            # key, so the lookup below found nothing and left this colour a
            # field of zeros. Only the load path called class_masks to put the
            # probabilities back, which meant every merge and every
            # re-extraction -- both of which call make_colors -- repainted the
            # colour flat until the folder was next opened.
            set_class_color(parent, repaint=False)
            continue
        istat = np.zeros(ncells)
        if names in parent.stat[0]:
            for n in range(0, ncells):
                istat[n] = parent.stat[n][names]
        set_color_stat(parent, b, istat, repaint=False)


def assign_state(parent, n, state):
    """ set ROI n's curation state, keeping iscell in step

    confirming forces the effective label; un-confirming leaves the label alone,
    so an ROI sent back to unsorted keeps whatever call it currently carries
    until the classifier threshold is re-applied.
    """
    parent.cellstate[n] = state
    if state == curation.CELL:
        parent.iscell[n] = True
    elif state == curation.NOTCELL:
        parent.iscell[n] = False


# how many curation edits can be taken back. an entry is a whole-array
# snapshot rather than a diff, which is what makes a hand edit and a bulk sort
# the same kind of thing to undo; at one int8 + one bool per ROI it is cheap
# enough that the depth does not matter
UNDO_DEPTH = 50


def clear_undo(parent):
    """ drop the undo history, e.g. when a different dataset is loaded """
    parent.undostack = []
    parent.undoCuration.setEnabled(False)


def record_undo(parent, what):
    """ snapshot the curation state, to be called just before changing it

    `what` is the description shown in the menu, so it reads as the edit that
    Ctrl+Z would take back.
    """
    parent.undostack.append((what, parent.cellstate.copy(), parent.iscell.copy()))
    del parent.undostack[:-UNDO_DEPTH]
    parent.undoCuration.setText("&Undo %s" % what)
    parent.undoCuration.setEnabled(True)


def undo(parent):
    """ put the curation state back the way the last edit found it

    merging ROIs and drawing new ones change how many ROIs there are, so
    snapshots taken before that no longer line up with the current arrays.
    Rather than try to translate them, the history is dropped.
    """
    if parent.undostack and parent.undostack[-1][1].size != parent.cellstate.size:
        clear_undo(parent)
    if not parent.undostack:
        print("nothing to undo")
        parent.undoCuration.setEnabled(False)
        return None
    what, cellstate, iscell = parent.undostack.pop()
    parent.cellstate = cellstate
    parent.iscell = iscell
    init_masks(parent)
    parent.update_plot()
    io.save_iscell(parent)
    print("undo: %s" % what)
    if parent.undostack:
        parent.undoCuration.setText("&Undo %s" % parent.undostack[-1][0])
    else:
        parent.undoCuration.setText("&Undo curation")
        parent.undoCuration.setEnabled(False)
    return what


def apply_cellstate(parent, cellstate):
    """ install a curation state for every ROI at once and rebuild the panels

    the per-ROI path (`set_state`) moves each ROI with `flip_roi`, which is only
    safe for ROIs that are actually drawn -- the children of a merge are not.
    A bulk edit touches too many ROIs for that to be worth unpicking, so the
    masks are rebuilt from scratch instead, exactly as `flip_for_class` does for
    a large classifier flip.

    returns the number of ROIs whose state changed.
    """
    cellstate = np.asarray(cellstate, curation.DTYPE).copy()
    # a merge shows one ROI, and the ROIs it consumed stay retired however the
    # merge itself is sorted -- see `set_state`
    for n in range(len(parent.stat)):
        if "imerge" in parent.stat[n]:
            for k in parent.stat[n]["imerge"]:
                cellstate[k] = curation.NOTCELL
    nchanged = int((cellstate != parent.cellstate).sum())
    if nchanged == 0:
        return 0
    record_undo(parent, "bulk sort of %d ROIs" % nchanged)
    parent.cellstate = cellstate
    parent.iscell = curation.apply_to_iscell(cellstate, parent.iscell)
    init_masks(parent)
    return nchanged


def step_state(parent, step):
    """ move the selected ROIs one panel along, wrapping around """
    i = (panel_of(parent, parent.ichosen) + step) % NPANEL
    set_state(parent, PANEL_STATES[i])


def set_state(parent, state):
    """ curate the selected ROIs as `state` and move them into its panel """
    # a keypress that changes nothing must not bury the last real edit
    if any(parent.cellstate[n] != state for n in parent.imerge):
        record_undo(parent, "%d ROI(s) -> %s" % (len(parent.imerge),
                                                 curation.STATE_NAMES[state]))
    parent.iflip = parent.ichosen
    for n in parent.imerge:
        assign_state(parent, n, state)
        parent.ichosen = n
        flip_roi(parent)
        # an ROI a merge consumed is retired, and curating the merge does not
        # bring it back: it is not drawn, so following the merge into `cells`
        # would put an invisible duplicate of it in the panel count and mark it
        # a cell in iscell.npy
        if "imerge" in parent.stat[n]:
            for k in parent.stat[n]["imerge"]:
                assign_state(parent, k, curation.NOTCELL)

    parent.update_plot()

    # Check if `iscell.npy` file exists
    if not Path(parent.basename).joinpath("iscell.npy").exists():
        # Try the `plane0` folder in case of NWB file loaded
        if Path(parent.basename).joinpath("plane0", "iscell.npy").exists():
            parent.basename = str(Path(parent.basename).joinpath("plane0"))
        else:
            raise FileNotFoundError("Unable to find `iscell.npy` file")

    io.save_iscell(parent)


def chan2_prob(parent):
    chan2prob = float(parent.chan2edit.text())
    if abs(parent.chan2prob - chan2prob) > 1e-3:
        parent.chan2prob = chan2prob
        parent.redcell = parent.probredcell > parent.chan2prob
        chan2_masks(parent)
        parent.update_plot()
        io.save_redcell(parent)


# the left panel is this wide, so the colorbar may as well be. At 150 the bar
# had two thirds of the room going spare while its three tick labels ran into
# each other as soon as a statistic needed more than a couple of digits
PANEL_WIDTH = 238


def make_colorbar(parent, b0):
    """ colorbar, its tick labels and its range boxes, from row b0

    Returns the next free row. The ticks are plain QLabels rather than
    pyqtgraph labels because only Qt can pin them to the ends of the bar:
    a LabelItem centres itself in its third of the layout, which put the
    lowest value a sixth of the way in and read as a tick for a value the
    bar never reaches.
    """
    colorbarW = pg.GraphicsLayoutWidget(parent)
    colorbarW.setMaximumHeight(30)
    colorbarW.setMaximumWidth(PANEL_WIDTH)
    colorbarW.ci.layout.setContentsMargins(0, 0, 0, 0)
    parent.l0.addWidget(colorbarW, b0, 0, 1, 2)
    parent.colorbar = pg.ImageItem()
    cbar = colorbarW.addViewBox(row=0, col=0)
    cbar.setMenuEnabled(False)
    # no padding, so the image spans the widget exactly and the tick labels
    # below line up with it; no mouse, so a stray scroll cannot zoom the bar
    cbar.setDefaultPadding(0)
    cbar.setMouseEnabled(x=False, y=False)
    cbar.addItem(parent.colorbar)
    b0 += 1

    _, row = _panel_row(parent, b0)
    parent.clabel = []
    for text, align in (("0.0", QtCore.Qt.AlignLeft), ("0.5", QtCore.Qt.AlignHCenter),
                        ("1.0", QtCore.Qt.AlignRight)):
        label = QLabel(text)
        label.setFont(QtGui.QFont("Arial", 8, QtGui.QFont.Bold))
        label.setStyleSheet("color: white; font-weight: bold;")
        label.setAlignment(align | QtCore.Qt.AlignVCenter)
        row.addWidget(label, 1)
        parent.clabel.append(label)
    b0 += 1

    b0 = make_range_edits(parent, b0)
    return b0


def _panel_row(parent, b0):
    """ full-width container spanning both panel columns at row b0 """
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    holder.setMaximumWidth(PANEL_WIDTH)
    parent.l0.addWidget(holder, b0, 0, 1, 2)
    return holder, row


def make_range_edits(parent, b0):
    """ boxes that pin the colour scale, at row b0

    Skew and friends are heavy-tailed enough that even a percentile clip
    leaves most ROIs crowded into the bottom of the colormap, so the
    automatic range is a starting point rather than an answer. Leave a box
    empty to keep the automatic bound for that end -- the greyed number in
    an empty box is what it currently is.
    """
    _, row = _panel_row(parent, b0)
    caption = QLabel("range")
    caption.setFont(QtGui.QFont("Arial", 8))
    caption.setStyleSheet("color: white;")
    row.addWidget(caption, 0)

    parent.rangemin = _range_edit(parent)
    parent.rangemax = _range_edit(parent)
    row.addWidget(parent.rangemin, 1)
    row.addWidget(parent.rangemax, 1)

    parent.rangeauto = QPushButton("auto")
    parent.rangeauto.setFont(QtGui.QFont("Arial", 8))
    parent.rangeauto.setFixedWidth(42)
    parent.rangeauto.setEnabled(False)
    parent.rangeauto.clicked.connect(lambda: range_auto(parent))
    row.addWidget(parent.rangeauto, 0)
    return b0 + 1


def _range_edit(parent):
    edit = QLineEdit(parent)
    edit.setFont(QtGui.QFont("Arial", 8))
    edit.setAlignment(QtCore.Qt.AlignRight)
    edit.setEnabled(False)
    # hand focus back on enter, so the curation keys work again straight away
    edit.returnPressed.connect(lambda: (range_changed(parent), parent.setFocus()))
    return edit


def _parse(text):
    """ float in the box, or None for anything that is not one (blank = auto) """
    try:
        return float(text)
    except ValueError:
        return None


def _fmt(v):
    """ tick text: three significant figures, exponent only when it has to be.
        Covers a correlation of -0.304 and a skew of 1.48e+04 alike, which
        "%1.2f" did not -- it printed both as a wall of digits or as 0.00 """
    return "%.3g" % v


def range_changed(parent):
    """ pin the current colour to the typed bounds; an empty box means auto """
    bid = parent.ops_plot["color"]
    if not parent.loaded or bid == 0:
        return
    lo = _parse(parent.rangemin.text())
    hi = _parse(parent.rangemax.text())
    if lo is not None and hi is not None and lo > hi:
        # entered the wrong way round: swap rather than draw a dead scale, and
        # write it back so the swap is visible instead of merely inferred
        lo, hi = hi, lo
        parent.rangemin.setText("%g" % lo)
        parent.rangemax.setText("%g" % hi)
    parent.colors["user"][bid] = [lo, hi]
    apply_color_range(parent, bid)
    parent.update_plot()


def range_auto(parent):
    """ drop both pinned bounds and go back to the automatic range """
    bid = parent.ops_plot["color"]
    if not parent.loaded or bid == 0:
        return
    parent.colors["user"][bid] = [None, None]
    parent.rangemin.setText("")
    parent.rangemax.setText("")
    apply_color_range(parent, bid)
    parent.update_plot()


def sync_range_edits(parent):
    """ show the current colour's range: pinned bounds as text, automatic ones
        as placeholders, so which is which never has to be guessed """
    bid = parent.ops_plot["color"]
    auto = parent.colors.get("auto") or []
    user = parent.colors.get("user") or []
    on = bool(parent.loaded) and bid > 0 and bid < len(auto)
    for edit, a, u in zip((parent.rangemin, parent.rangemax),
                          auto[bid] if on else [0.0, 1.0],
                          user[bid] if on else [None, None]):
        edit.setEnabled(on)
        edit.setPlaceholderText(_fmt(a) if on else "")
        # only rewrite the box when it does not already say this number, so a
        # redraw never reformats what is being typed
        if _parse(edit.text()) != u:
            edit.setText("" if u is None else "%g" % u)
    parent.rangeauto.setEnabled(on)


def init_masks(parent):
    """
    creates RGB masks from stat and sorts each ROI into one of the NPANEL
    images according to `panel_index`
    args:
        settings: mean_image, Vcorr
        stat: xpix,ypix,xext,yext
        settings_plot: plotROI, view, color, randcols
    sets:
        parent.roi_panel and the panel-keyed arrays in parent.rois / parent.colors
    """
    stat = parent.stat
    cols = parent.colors["cols"]
    ncells = len(stat)
    Ly = parent.Ly
    Lx = parent.Lx
    parent.roi_panel = panel_index(parent)
    parent.rois["Sroi"] = np.zeros((NPANEL, Ly, Lx), "bool")
    LamAll = np.zeros((Ly, Lx), np.float32)
    # these have 3 layers
    parent.rois["Lam"] = np.zeros((NPANEL, 3, Ly, Lx), np.float32)
    parent.rois["iROI"] = -1 * np.ones((NPANEL, 3, Ly, Lx), np.int32)

    if parent.checkBoxN.isChecked():
        parent.checkBoxN.setChecked(False)

    # ignore merged cells
    iignore = np.zeros(ncells, "bool")
    parent.roi_text_labels = []
    for n in np.arange(ncells - 1, -1, -1, int):
        ypix = stat[n]["ypix"]
        if ypix is not None and not iignore[n]:
            if "imerge" in stat[n]:
                for k in stat[n]["imerge"]:
                    iignore[k] = True
                    print(f"ROI {k} in merged ROI")
            xpix = stat[n]["xpix"]
            lam = stat[n]["lam"]
            lam = lam / lam.sum()
            i = int(parent.roi_panel[n])
            # add cell on top
            parent.rois["iROI"][i, 2, ypix, xpix] = parent.rois["iROI"][i, 1, ypix,
                                                                        xpix]
            parent.rois["iROI"][i, 1, ypix, xpix] = parent.rois["iROI"][i, 0, ypix,
                                                                        xpix]
            parent.rois["iROI"][i, 0, ypix, xpix] = n

            # add weighting to all layers
            parent.rois["Lam"][i, 2, ypix, xpix] = parent.rois["Lam"][i, 1, ypix, xpix]
            parent.rois["Lam"][i, 1, ypix, xpix] = parent.rois["Lam"][i, 0, ypix, xpix]
            parent.rois["Lam"][i, 0, ypix, xpix] = lam
            parent.rois["Sroi"][i, ypix, xpix] = 1
            LamAll[ypix, xpix] = lam
            med = stat[n]["med"]
            cell_str = str(n)
        else:
            cell_str = ""
            med = (0, 0)
        txt = pg.TextItem(cell_str, color=(180, 180, 180), anchor=(0.5, 0.5))
        txt.setPos(med[1], med[0])
        txt.setFont(QtGui.QFont("Times", 8, weight=QtGui.QFont.Bold))
        parent.roi_text_labels.append(txt)
    parent.roi_text_labels = parent.roi_text_labels[::-1]

    parent.rois["LamMean"] = LamAll[LamAll > 1e-10].mean()
    parent.rois["LamNorm"] = np.maximum(
        0, np.minimum(1, 0.75 * parent.rois["Lam"][:, 0] / parent.rois["LamMean"]))
    parent.colors["RGB"] = np.zeros((NPANEL, cols.shape[0], Ly, Lx, 4), np.uint8)

    for c in range(0, cols.shape[0]):
        rgb_masks(parent, cols[c], c)


def rgb_masks(parent, col, c):
    for i in range(NPANEL):
        #S = np.expand_dims(parent.rois["Sroi"][i],axis=2)
        H = col[parent.rois["iROI"][i, 0], :]
        #H = np.expand_dims(H,axis=2)
        #hsv = np.concatenate((H,S,S),axis=2)
        #rgb = (hsv_to_rgb(hsv)*255).astype(np.uint8)
        parent.colors["RGB"][i, c, :, :, :3] = H


def draw_masks(parent):  #settings, stat, settings_plot, iscell, ichosen):
    """

    creates the RGB image for each panel and highlights the selected ROIs
    args:
        settings: mean_image, Vcorr
        stat: xpix,ypix
        settings_plot: plotROI, view, color, randcols
    outputs:
        list of NPANEL RGBA images, in panel order

    """
    view = parent.ops_plot["view"]
    color = parent.ops_plot["color"]
    opacity = parent.ops_plot["opacity"]

    # reset transparency
    for i in range(NPANEL):
        parent.colors["RGB"][i, color, :, :,
                             3] = (opacity[view == 0] * parent.rois["Sroi"][i] *
                                   parent.rois["LamNorm"][i]).astype(np.uint8)
    M = [np.array(parent.colors["RGB"][i, color]) for i in range(NPANEL)]

    if view == 0:
        for n in parent.imerge:
            wplot = int(parent.roi_panel[n])
            ypix = parent.stat[n]["ypix"].flatten()
            xpix = parent.stat[n]["xpix"].flatten()
            v = (parent.rois["iROI"][wplot][:, ypix, xpix] > -1).sum(axis=0) - 1
            v = 1 - v / 3
            M[wplot] = make_chosen_ROI(M[wplot], ypix, xpix, v)
    else:
        for n in parent.imerge:
            wplot = int(parent.roi_panel[n])
            ycirc = parent.stat[n]["ycirc"]
            xcirc = parent.stat[n]["xcirc"]
            ypix = parent.stat[n]["ypix"].flatten()
            xpix = parent.stat[n]["xpix"].flatten()
            M[wplot][ypix, xpix, 3] = 0
            col = parent.colors["cols"][color, n]
            sat = 1
            M[wplot] = make_chosen_circle(M[wplot], ycirc, xcirc, col, sat)

    return M


def make_chosen_ROI(M0, ypix, xpix, v):
    M0[ypix, xpix, :] = np.tile((255 * v[:, np.newaxis]).astype(np.uint8), (1, 4))
    return M0


def make_chosen_circle(M0, ycirc, xcirc, col, sat):
    ncirc = ycirc.size
    M0[ycirc, xcirc, :3] = col  #[np.newaxis,:]
    M0[ycirc, xcirc, 3] = 255
    return M0


def chan2_masks(parent):
    c = 0
    col = parent.randcols.copy()
    col[parent.redcell] = 0
    col = col.flatten()
    parent.colors["cols"][c] = hsv2rgb(col)
    rgb_masks(parent, parent.colors["cols"][c], c)


def custom_masks(parent):
    c = 9
    istat = np.asarray(parent.custom_mask, np.float64)
    lo, hi = np.percentile(istat, [1, 99])
    set_color_stat(parent, c, istat, lo, hi)


def smoothed_skew_masks(parent):
    """ colour ROIs by the skew of the smoothed dF trace in the trace panel

        rides the custom-hue slot instead of adding a colour mode of its own.
        That slot already takes an arbitrary per-ROI number, so this costs no
        changes to the colour list, its index arithmetic, or the key map --
        which is the point: it is here to show whether the metric is worth
        wiring up properly, not to be the finished wiring.
    """
    tic = time.time()
    parent.custom_mask = traces.smooth_dF_skew(parent.Fcell, parent.Fneu,
                                               parent.smoothSigma)
    print(f"smoothed dF skew (sigma={parent.smoothSigma:g}) for "
          f"{parent.Fcell.shape[0]} ROIs: {time.time() - tic:.2f} sec")
    custom_masks(parent)
    b = len(parent.color_names) - 1
    parent.colorbtns.button(b).setEnabled(True)
    parent.colorbtns.button(b).setStyleSheet(parent.styleUnpressed)
    parent.colorbtns.button(b).setChecked(True)
    parent.colorbtns.button(b).press(parent, b)
    parent.show()


def rastermap_masks(parent):
    c = 9
    istat = np.asarray(parent.isort, np.float64)
    # ROIs rastermap left out get no colour at all
    set_color_stat(parent, c, istat, 0, istat.max(), blank=parent.isort == -1)


def beh_masks(parent):
    c = 8
    n = np.array(parent.imerge)
    nb = int(np.floor(parent.beh_resampled.size / parent.bin))
    sn = np.reshape(parent.beh_resampled[:nb * parent.bin],
                    (nb, parent.bin)).mean(axis=1)
    sn -= sn.mean()
    snstd = (sn**2).mean()**0.5
    cc = np.dot(parent.Fbin, sn.T) / parent.Fbin.shape[-1] / (parent.Fstd * snstd)
    cc[n] = cc.mean()
    set_color_stat(parent, c, cc, cc.min(), cc.max())


def corr_masks(parent):
    c = 7
    n = np.array(parent.imerge)
    sn = parent.Fbin[n].mean(axis=-2).squeeze()
    snstd = (sn**2).mean()**0.5
    cc = np.dot(parent.Fbin, sn.T) / parent.Fbin.shape[-1] / (parent.Fstd * snstd)
    cc[n] = cc.mean()
    set_color_stat(parent, c, cc, cc.min(), cc.max())


def flip_for_class(parent, iscell):
    ncells = iscell.size
    if (iscell == parent.iscell).sum() < 100:
        for n in range(ncells):
            if iscell[n] != parent.iscell[n]:
                parent.iscell[n] = iscell[n]
                parent.ichosen = n
                flip_roi(parent)
    else:
        parent.iscell = iscell
        init_masks(parent)


def plot_colorbar(parent):
    bid = parent.ops_plot["color"]
    if bid == 0:
        parent.colorbar.setImage(np.zeros((20, 100, 3)))
    else:
        parent.colorbar.setImage(parent.colormat)
    for k in range(3):
        parent.clabel[k].setText(_fmt(parent.colors["colorbar"][bid][k]))
    sync_range_edits(parent)


def plot_masks(parent, M):
    for img, m in zip(parent.colorimgs, M):
        img.setImage(m, levels=(0., 255.))
        img.show()


def remove_roi(parent, n, i0):
    """
    removes roi n from view i0
    """
    ypix = parent.stat[n]["ypix"]
    xpix = parent.stat[n]["xpix"]
    # cell indices
    ipix = np.array((parent.rois["iROI"][i0, 0, :, :] == n).nonzero()).astype(np.int32)
    ipix1 = np.array((parent.rois["iROI"][i0, 1, :, :] == n).nonzero()).astype(np.int32)
    ipix2 = np.array((parent.rois["iROI"][i0, 2, :, :] == n).nonzero()).astype(np.int32)
    # get rid of cell and push up overlaps on main views
    parent.rois["Lam"][i0, 0, ipix[0, :],
                       ipix[1, :]] = parent.rois["Lam"][i0, 1, ipix[0, :], ipix[1, :]]
    parent.rois["Lam"][i0, 1, ipix[0, :], ipix[1, :]] = 0
    parent.rois["Lam"][i0, 1, ipix1[0, :],
                       ipix1[1, :]] = parent.rois["Lam"][i0, 2, ipix1[0, :],
                                                         ipix1[1, :]]
    parent.rois["Lam"][i0, 2, ipix1[0, :], ipix1[1, :]] = 0
    parent.rois["Lam"][i0, 2, ipix2[0, :], ipix2[1, :]] = 0
    parent.rois["iROI"][i0, 0, ipix[0, :],
                        ipix[1, :]] = parent.rois["iROI"][i0, 1, ipix[0, :], ipix[1, :]]
    parent.rois["iROI"][i0, 1, ipix[0, :], ipix[1, :]] = -1
    parent.rois["iROI"][i0, 1, ipix1[0, :],
                        ipix1[1, :]] = parent.rois["iROI"][i0, 2, ipix1[0, :],
                                                           ipix1[1, :]]
    parent.rois["iROI"][i0, 2, ipix1[0, :], ipix1[1, :]] = -1
    parent.rois["iROI"][i0, 2, ipix2[0, :], ipix2[1, :]] = -1

    # remove +/- 1 ROI exists
    parent.rois["Sroi"][i0, ypix, xpix] = parent.rois["iROI"][i0, 0, ypix, xpix] > 0

    parent.rois["LamNorm"][i0, ypix, xpix] = np.maximum(
        0,
        np.minimum(
            1, 0.75 * parent.rois["Lam"][i0, 0, ypix, xpix] / parent.rois["LamMean"]))


def add_roi(parent, n, i):
    """
    add roi n to view i
    """
    ypix = parent.stat[n]["ypix"]
    xpix = parent.stat[n]["xpix"]
    lam = parent.stat[n]["lam"]
    parent.rois["iROI"][i, 2, ypix, xpix] = parent.rois["iROI"][i, 1, ypix, xpix]
    parent.rois["iROI"][i, 1, ypix, xpix] = parent.rois["iROI"][i, 0, ypix, xpix]
    parent.rois["iROI"][i, 0, ypix, xpix] = n
    parent.rois["Lam"][i, 2, ypix, xpix] = parent.rois["Lam"][i, 1, ypix, xpix]
    parent.rois["Lam"][i, 1, ypix, xpix] = parent.rois["Lam"][i, 0, ypix, xpix]
    parent.rois["Lam"][i, 0, ypix, xpix] = lam  #/ lam.sum()

    # set whether or not an ROI + weighting of pixels
    parent.rois["Sroi"][i, ypix, xpix] = 1
    parent.rois["LamNorm"][:, ypix, xpix] = np.maximum(
        0,
        np.minimum(1, 0.75 * parent.rois["Lam"][:, 0, ypix, xpix] /
                   parent.rois["LamMean"]))


def redraw_masks(parent, ypix, xpix):
    """
    redraw masks after roi added/removed
    """
    for c in range(parent.colors["cols"].shape[0]):
        for i in range(NPANEL):
            col = parent.colors["cols"][c]
            rgb = col[parent.rois["iROI"][i, 0, ypix, xpix], :]
            parent.colors["RGB"][i, c, ypix, xpix, :3] = rgb


def flip_roi(parent):
    """
    moves parent.ichosen into whichever panel its current class puts it in
    there are 3 levels of overlap so this may be buggy if more than 3 cells are on
    top of each other
    """
    n = parent.ichosen
    i0 = int(parent.roi_panel[n])
    i = panel_of(parent, n)
    if i == i0:
        return
    parent.roi_panel[n] = i
    if parent.checkBoxN.isChecked():
        parent.panels[i0].removeItem(parent.roi_text_labels[n])
        parent.panels[i].addItem(parent.roi_text_labels[n])

    # remove ROI
    remove_roi(parent, n, i0)
    # add cell to the new panel (on top) and push down overlaps
    add_roi(parent, n, i)
    # redraw colors
    ypix = parent.stat[n]["ypix"]
    xpix = parent.stat[n]["xpix"]
    redraw_masks(parent, ypix, xpix)


def draw_colorbar(colormap="hsv"):
    H = np.linspace(0, 1, 101).astype(np.float32)
    rgb = istat_transform(H, colormap)
    colormat = np.expand_dims(rgb, axis=0)
    colormat = np.tile(colormat, (20, 1, 1))
    return colormat


def istat_hsv(istat):
    istat = istat / 1.4
    istat = istat + (0.4 / 1.4)
    icols = 1 - istat
    icols = hsv2rgb(icols.flatten())
    return icols


def istat_transform(istat, colormap="hsv"):
    if colormap == "hsv":
        icols = istat_hsv(istat)
    else:
        try:
            # matplotlib 3.9 removed cm.get_cmap; the old call raised an
            # AttributeError straight into a bare except, so every colormap
            # but hsv silently fell back to hsv
            cmap = matplotlib.colormaps[colormap]
        except KeyError:
            print("bad colormap, using hsv")
            icols = istat_hsv(istat)
        else:
            icols = cmap(istat)[:, :3]
            icols *= 255
            icols = icols.astype(np.uint8)
    return icols


### Changes colors of ROIs
# button group is exclusive (at least one color is always chosen)
class ColorButton(QPushButton):

    def __init__(self, bid, Text, parent=None):
        super(ColorButton, self).__init__(parent)
        self.setText(Text)
        self.setCheckable(True)
        self.setStyleSheet(parent.styleInactive)
        self.setFont(QtGui.QFont("Arial", 8, QtGui.QFont.Bold))
        self.resize(self.minimumSizeHint())
        self.clicked.connect(lambda: self.press(parent, bid))
        self.show()

    def press(self, parent, bid):
        for b in range(len(parent.color_names)):
            if parent.colorbtns.button(b).isEnabled():
                parent.colorbtns.button(b).setStyleSheet(parent.styleUnpressed)
        self.setStyleSheet(parent.stylePressed)
        parent.ops_plot["color"] = bid
        # top-n selection only makes sense while a single panel is isolated
        if parent.active_panel() is not None:
            if bid == 0:
                for b in [1, 2]:
                    parent.topbtns.button(b).setEnabled(False)
                    parent.topbtns.button(b).setStyleSheet(parent.styleInactive)
            else:
                for b in [1, 2]:
                    parent.topbtns.button(b).setEnabled(True)
                    parent.topbtns.button(b).setStyleSheet(parent.styleUnpressed)
        else:
            for b in range(3):
                parent.topbtns.button(b).setEnabled(False)
                parent.topbtns.button(b).setStyleSheet(parent.styleInactive)
        parent.update_plot()
        parent.show()
