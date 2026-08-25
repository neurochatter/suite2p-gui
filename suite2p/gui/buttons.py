"""
Copyright © 2023 Howard Hughes Medical Institute, Authored by Carsen Stringer and Marius Pachitariu.
"""
import numpy as np
from qtpy import QtGui, QtCore
from qtpy.QtWidgets import QPushButton, QButtonGroup, QLabel, QLineEdit

from . import masks
from .. import curation


def make_selection(parent):
    """ buttons to draw a square on view """
    parent.topbtns = QButtonGroup()
    ql = QLabel("select cells")
    ql.setFont(QtGui.QFont("Arial", 8, QtGui.QFont.Bold))
    parent.l0.addWidget(ql, 0, 2, 1, 2)
    pos = [2, 3, 4]
    for b in range(3):
        btn = TopButton(b, parent)
        btn.setFont(QtGui.QFont("Arial", 8))
        parent.topbtns.addButton(btn, b)
        parent.l0.addWidget(btn, 0, (pos[b]) * 2, 1, 2)
        btn.setEnabled(False)
    parent.topbtns.setExclusive(True)
    parent.isROI = False
    parent.ROIplot = 0
    ql = QLabel("n=")
    ql.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
    ql.setFont(QtGui.QFont("Arial", 8, QtGui.QFont.Bold))
    parent.l0.addWidget(ql, 0, 10, 1, 1)
    parent.topedit = QLineEdit(parent)
    parent.topedit.setValidator(QtGui.QIntValidator(0, 500))
    parent.topedit.setText("40")
    parent.ntop = 40
    parent.topedit.setFixedWidth(35)
    parent.topedit.setAlignment(QtCore.Qt.AlignRight)
    parent.topedit.returnPressed.connect(parent.top_number_chosen)
    parent.l0.addWidget(parent.topedit, 0, 11, 1, 1)


# pairs of curation states that get a view of their own, in button order. Two
# panels side by side is the useful compromise when there is no room for three
PANEL_PAIRS = ((curation.UNSORTED, curation.CELL),
               (curation.NOTCELL, curation.UNSORTED))


def _pair_view(states):
    """ (label, panel indices) for a view showing `states` side by side """
    panels = tuple(sorted(masks.PANEL_OF_STATE[s] for s in states))
    label = " " + " + ".join(
        curation.PANEL_ABBREV[masks.PANEL_STATES[i]] for i in panels)
    return label, panels


# one button to isolate each panel, one to show them all, then one per pair.
# the second element is the panel indices that view shows, in screen order
SIZEBTNS = ([(" " + curation.PANEL_LABELS[s], (i,))
             for i, s in enumerate(masks.PANEL_STATES)] +
            [(" all", tuple(range(masks.NPANEL)))] +
            [_pair_view(states) for states in PANEL_PAIRS])


# minimize view
def make_cellnotcell(parent):
    """ buttons to pick which ROI panels are shown, labelled with ROI counts """
    parent.sizebtns = QButtonGroup(parent)
    for b, (label, panels) in enumerate(SIZEBTNS):
        btn = SizeButton(b, label, parent)
        btn.panels = panels
        # the panel shown on its own, None when the view shows more than one.
        # several places key single-panel-only behaviour off this
        btn.panel = panels[0] if len(panels) == 1 else None
        btn.shows_all = len(panels) == masks.NPANEL
        btn.base_text = label
        parent.sizebtns.addButton(btn, b)
        parent.l0.addWidget(btn, 0, 12 + 2 * b, 1, 2)
        btn.setEnabled(False)
        if btn.shows_all:
            btn.setChecked(True)
    parent.sizebtns.setExclusive(True)


def make_quadrants(parent):
    """ make quadrant buttons """
    parent.quadbtns = QButtonGroup(parent)
    for b in range(9):
        btn = QuadButton(b, " " + str(b + 1), parent)
        parent.quadbtns.addButton(btn, b)
        parent.l0.addWidget(btn, 0 + parent.quadbtns.button(b).ypos,
                            29 + parent.quadbtns.button(b).xpos, 1, 1)
        btn.setEnabled(False)
        b += 1
    parent.quadbtns.setExclusive(True)


class QuadButton(QPushButton):
    """ custom QPushButton class for quadrant plotting
        requires buttons to put into a QButtonGroup (parent.quadbtns)
         allows only 1 button to pressed at a time
    """

    def __init__(self, bid, Text, parent=None):
        super(QuadButton, self).__init__(parent)
        self.setText(Text)
        self.setCheckable(True)
        self.setFont(QtGui.QFont("Arial", 8, QtGui.QFont.Bold))
        self.resize(self.minimumSizeHint())
        self.setMaximumWidth(22)
        self.xpos = bid % 3
        self.ypos = int(np.floor(bid / 3))
        self.clicked.connect(lambda: self.press(parent, bid))
        self.show()

    def press(self, parent, bid):
        self.xrange = np.array([self.xpos - .15, self.xpos + 1.15
                               ]) * parent.ops["Lx"] / 3
        self.yrange = np.array([self.ypos - .15, self.ypos + 1.15
                               ]) * parent.ops["Ly"] / 3
        # change the zoom
        for i, p in enumerate(parent.panels):
            p.setXRange(self.xrange[0], self.xrange[1])
            p.setYRange(self.yrange[0], self.yrange[1])
            if i > 0:
                p.setXLink("plot1")
                p.setYLink("plot1")
        parent.show()


# size of view
class SizeButton(QPushButton):
    """ buttons to make trace box bigger or smaller """

    def __init__(self, bid, Text, parent=None):
        super(SizeButton, self).__init__(parent)
        self.setText(Text)
        self.setCheckable(True)
        self.setFont(QtGui.QFont("Arial", 8, QtGui.QFont.Bold))
        self.resize(self.minimumSizeHint())
        self.clicked.connect(lambda: self.press(parent))
        self.bid = bid
        self.show()

    def press(self, parent):
        ts = 100
        layout = parent.win.ci.layout
        for btn in parent.sizebtns.buttons():
            style = parent.stylePressed if btn is self else parent.styleUnpressed
            btn.setStyleSheet(style)
        # the leftmost visible panel is the one the rest follow. a hidden panel
        # is squeezed to a sliver, and aspect lock would drag that shape onto
        # anything linked to it, so it is neither master nor follower
        master = self.panels[0]
        for i, p in enumerate(parent.panels):
            layout.setColumnStretchFactor(i, ts if i in self.panels else 0)
            if i != master and i in self.panels:
                p.setXLink("plot%d" % (master + 1))
                p.setYLink("plot%d" % (master + 1))
            else:
                p.linkView(p.XAxis, view=None)
                p.linkView(p.YAxis, view=None)
        # only enable selection buttons when a single panel is shown
        if self.panel is not None:
            if parent.ops_plot["color"] != 0:
                for btn in parent.topbtns.buttons():
                    btn.setEnabled(True)
            else:
                parent.topbtns.button(0).setEnabled(True)
        else:
            parent.ROI_remove()
            for btn in parent.topbtns.buttons():
                btn.setEnabled(False)
        parent.win.show()
        parent.show()


#
class TopButton(QPushButton):
    """ selection of top neurons"""

    def __init__(self, bid, parent=None):
        super(TopButton, self).__init__(parent)
        text = [" draw selection", " select top n", " select bottom n"]
        self.bid = bid
        self.setText(text[bid])
        self.setCheckable(True)
        self.setFont(QtGui.QFont("Arial", 8, QtGui.QFont.Bold))
        self.resize(self.minimumSizeHint())
        self.clicked.connect(lambda: self.press(parent))
        self.show()

    def press(self, parent):
        bid = self.bid
        if parent.active_panel() is not None:
            if parent.ops_plot["color"] == 0:
                for b in [1, 2]:
                    parent.topbtns.button(b).setEnabled(False)
            else:
                for b in [1, 2]:
                    parent.topbtns.button(b).setEnabled(True)
        else:
            for b in range(3):
                parent.topbtns.button(b).setEnabled(False)
        if bid == 0:
            parent.ROI_selection()
        else:
            self.top_selection(parent)

    def top_selection(self, parent):
        bid = self.bid
        parent.ROI_remove()
        ncells = len(parent.stat)
        icells = np.minimum(ncells, parent.ntop)
        top = bid == 1
        wplot = parent.active_panel()
        if wplot is not None:
            if parent.ops_plot["color"] != 0:
                c = parent.ops_plot["color"]
                istat = parent.colors["istat"][c]
                inpanel = parent.roi_panel == wplot
                icell = np.flatnonzero(inpanel)
                istat = istat[inpanel]
                inds = istat.argsort()
                if top:
                    inds = inds[-icells:]
                    parent.ichosen = icell[inds[-1]]
                else:
                    inds = inds[:icells]
                    parent.ichosen = icell[inds[0]]
                parent.imerge = []
                for n in inds:
                    parent.imerge.append(icell[n])
                # draw choices
                parent.update_plot()
                parent.show()
