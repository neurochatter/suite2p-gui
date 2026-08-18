"""
Bulk curation: sort the ROIs the classifier is already sure about.

Hand curation is worth spending on genuinely marginal ROIs, not on the obvious
ones. This panel applies two classifier cutoffs at once -- everything at or
below the low one is not a cell, everything above the high one is -- and leaves
the band between them unsorted for a human to work through.

Only unsorted ROIs are ever touched, so a bulk sort cannot undo hand curation.
Widening the band afterwards does not put ROIs back: this is a first pass, not
a live filter. Send an ROI back with backspace, or reload the dataset.
"""
from qtpy import QtGui, QtCore
from qtpy.QtWidgets import QLabel, QLineEdit, QPushButton

from . import io, masks
from .. import curation

LOW_DEFAULT = "0.20"
HIGH_DEFAULT = "0.80"


def make_buttons(parent, b0):
    """ bulk sort controls at row b0 """
    label = QLabel("<font color='white'>Bulk sort</font>")
    label.setFont(parent.boldfont)
    parent.l0.addWidget(label, b0, 0, 1, 2)
    b0 += 1

    parent.bulklow = _threshold_edit(parent, LOW_DEFAULT)
    parent.l0.addWidget(_caption("not cell if p <="), b0, 0, 1, 1)
    parent.l0.addWidget(parent.bulklow, b0, 1, 1, 1)
    b0 += 1

    parent.bulkhigh = _threshold_edit(parent, HIGH_DEFAULT)
    parent.l0.addWidget(_caption("cell if p >"), b0, 0, 1, 1)
    parent.l0.addWidget(parent.bulkhigh, b0, 1, 1, 1)
    b0 += 1

    # standing count of what the current thresholds would do, so the button is
    # never a leap of faith -- there is no undo yet
    parent.bulkLabel = _caption("")
    parent.l0.addWidget(parent.bulkLabel, b0, 0, 1, 2)
    b0 += 1

    parent.bulkbtn = QPushButton(" sort unsorted ROIs")
    parent.bulkbtn.setFont(QtGui.QFont("Arial", 8, QtGui.QFont.Bold))
    parent.bulkbtn.clicked.connect(lambda: apply(parent))
    parent.bulkbtn.setEnabled(False)
    parent.l0.addWidget(parent.bulkbtn, b0, 0, 1, 2)
    b0 += 1
    return b0


def _caption(text):
    label = QLabel(text)
    label.setFont(QtGui.QFont("Arial", 8))
    label.setStyleSheet("color: white;")
    return label


def _threshold_edit(parent, default):
    edit = QLineEdit(parent)
    edit.setValidator(QtGui.QDoubleValidator(0.0, 1.0, 3))
    edit.setText(default)
    edit.setFixedWidth(65)
    edit.setAlignment(QtCore.Qt.AlignRight)
    edit.textChanged.connect(lambda: preview(parent))
    # hand focus back to the window on enter, so the curation keys work again
    # straight away rather than typing into the box you just committed
    edit.returnPressed.connect(lambda: (apply(parent), parent.setFocus()))
    return edit


def thresholds(parent):
    """ (low, high) from the two boxes, or None if they do not make sense

    half-typed and out-of-order input is normal while someone is editing, so an
    unusable pair disables the button rather than raising.
    """
    try:
        low = float(parent.bulklow.text())
        high = float(parent.bulkhigh.text())
    except ValueError:
        return None
    if not 0.0 <= low <= high <= 1.0:
        return None
    return low, high


def would_sort(parent):
    """ (n_to_cell, n_to_notcell, n_left_unsorted) for the current thresholds """
    band = thresholds(parent)
    if band is None:
        return None
    new = curation.bulk_threshold(parent.cellstate, parent.probcell, *band)
    unsorted = parent.cellstate == curation.UNSORTED
    return (int((unsorted & (new == curation.CELL)).sum()),
            int((unsorted & (new == curation.NOTCELL)).sum()),
            int((new == curation.UNSORTED).sum()))


def preview(parent):
    """ refresh the standing count, and enable the button only when it is usable

    called on every keystroke in the threshold boxes and from
    `io.update_cell_counts`, so the count tracks hand curation too.

    the first keystroke arrives while `make_buttons` is still filling the boxes
    in, and `update_cell_counts` runs just before `parent.loaded` is set, so
    this checks for the widget and the data rather than for the loaded flag.
    """
    if getattr(parent, "bulkLabel", None) is None:
        return
    if getattr(parent, "cellstate", None) is None:
        return
    counts = would_sort(parent)
    if counts is None:
        parent.bulkLabel.setText("<font color='#d47f7f'>need 0 &lt;= low &lt;= "
                                 "high &lt;= 1</font>")
        parent.bulkbtn.setEnabled(False)
        return
    ncell, nnot, nleft = counts
    parent.bulkLabel.setText("%d cell, %d not cell, %d left" %
                             (ncell, nnot, nleft))
    parent.bulkbtn.setEnabled(ncell + nnot > 0)


def apply(parent):
    """ sort every confidently-classified unsorted ROI into its panel """
    band = thresholds(parent)
    if band is None or not getattr(parent, "loaded", False):
        return
    # read the counts off the same helper the label uses, so what gets logged
    # is what was on screen when the button was pressed
    counts = would_sort(parent)
    cellstate = curation.bulk_threshold(parent.cellstate, parent.probcell, *band)
    if masks.apply_cellstate(parent, cellstate) == 0:
        return
    print("bulk sort at p <= %g / p > %g: %d cell, %d not cell, %d left unsorted"
          % (*band, *counts))
    parent.update_plot()
    io.save_iscell(parent)
