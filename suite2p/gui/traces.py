"""
Copyright © 2023 Howard Hughes Medical Institute, Authored by Carsen Stringer and Marius Pachitariu.
"""
import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.stats import skew
from qtpy import QtGui, QtCore
from qtpy.QtWidgets import QLabel, QComboBox, QPushButton, QLineEdit, QCheckBox


def rescale_to(x, ref):
    """ center x on ref's mean and scale it to ref's range

        lets a registration offset trace, in pixels, overlay legibly on a
        fluorescence trace without rescaling the y axis
    """
    xrange = np.ptp(x)
    if xrange == 0:
        return np.full(x.shape, ref.mean(), dtype=float)
    return (x - x.mean()) / xrange * np.ptp(ref) + ref.mean()


def smooth_dF(f, fneu, sigma):
    """ neuropil-subtracted fluorescence, gaussian-smoothed along time

        recomputed for whichever ROI is on screen rather than cached: one
        trace of a 33k-frame recording takes ~2 ms, where smoothing every
        cell up front costs seconds of load time and a second copy of F
    """
    return gaussian_filter1d(f - fneu, sigma)


def smooth_dF_all(Fcell, Fneu, sigma, chunk=256):
    """ smoothed dF for every ROI, as an (nrois, nframes) array

        gaussian_filter1d allocates a full second copy of whatever it is
        handed, which on a whole session is hundreds of MB on top of the
        result; filling a preallocated output a chunk of ROIs at a time holds
        that transient to tens of MB. Measured on 2000 x 33000 float32: 279 MB
        over baseline against 504 MB unchunked, for 1.3 s against 1.0 s.
    """
    out = np.empty(Fcell.shape, dtype=np.result_type(Fcell, Fneu))
    for i in range(0, Fcell.shape[0], chunk):
        sl = slice(i, i + chunk)
        out[sl] = smooth_dF(Fcell[sl], Fneu[sl], sigma)
    return out


def smooth_dF_skew(Fcell, Fneu, sigma, chunk=256):
    """ skew of the smoothed dF trace, per ROI, for the whole population

        chunked over ROIs so peak memory stays at tens of MB instead of a
        second copy of F; the wall time is the same either way
    """
    out = np.zeros(Fcell.shape[0])
    for i in range(0, Fcell.shape[0], chunk):
        sl = slice(i, i + chunk)
        out[sl] = skew(smooth_dF(Fcell[sl], Fneu[sl], sigma), axis=1)
    return out


def plot_trace(parent):
    parent.p3.clear()
    ax = parent.p3.getAxis("left")
    if len(parent.imerge) == 1:
        n = parent.imerge[0]
        f = parent.Fcell[n, :]
        fneu = parent.Fneu[n, :]
        sp = parent.Spks[n, :]
        if np.ptp(fneu) == 0:
            fmax = f.max()
            fmin = f.min()
        else:
            fmax = np.maximum(f.max(), fneu.max())
            fmin = np.minimum(f.min(), fneu.min())
        #sp from 0 to fmax
        # on a copy: `sp` is a view into parent.Spks, so scaling it in place
        # overwrote the ROI's deconvolved trace with display units -- and every
        # save wrote that back out, permanently, for every ROI ever clicked
        sp = sp / sp.max()
        #agus
        sp = sp * (fmax - fmin)
        #sp += fmin*0.95
        if parent.motionOn:
            # offsets share the neuropil's band so they stay legible beside the
            # traces, falling back to the cell trace where neuropil is flat
            ref = fneu if np.ptp(fneu) > 0 else f
            parent.p3.plot(parent.trange, rescale_to(parent.xoff, ref), pen="y")
            parent.p3.plot(parent.trange, rescale_to(parent.yoff, ref), pen="g")
        if parent.tracesOn:
            parent.p3.plot(parent.trange, f, pen="c")
        if parent.neuropilOn:
            parent.p3.plot(parent.trange, fneu, pen="r")
        if parent.deconvOn:
            parent.p3.plot(parent.trange, (sp + fmin), pen=(255, 255, 255, 150))
        if parent.processedOn:
            df = smooth_dF(f, fneu, parent.smoothSigma)
            # dropped onto the floor of the F/Fneu band, not rescaled onto it,
            # so its height still reads in the same units as the traces above
            df = df - df.min() + fmin
            parent.p3.plot(parent.trange, df, pen="m")
            fmax = np.maximum(fmax, df.max())
        parent.fmin = fmin
        parent.fmax = fmax
        ax.setTicks(None)
    else:
        nmax = int(parent.ncedit.text())
        kspace = 1.0 / parent.sc
        ttick = list()
        pmerge = parent.imerge[:np.minimum(len(parent.imerge), nmax)]
        k = len(pmerge) - 1
        i = parent.activityMode
        favg = np.zeros((parent.Fcell.shape[1],))
        for n in pmerge[::-1]:
            if i == 0:
                f = parent.Fcell[n, :]
            elif i == 1:
                f = parent.Fneu[n, :]
            elif i == 2:
                f = parent.Fcell[n, :] - 0.7 * parent.Fneu[n, :]
            elif i == 4:
                f = smooth_dF(parent.Fcell[n, :], parent.Fneu[n, :],
                              parent.smoothSigma)
            else:
                f = parent.Spks[n, :]
            favg += f.flatten()
            fmax = f.max()
            fmin = f.min()
            f = (f - fmin) / (fmax - fmin)
            rgb = parent.colors["cols"][0][n, :]
            parent.p3.plot(parent.trange, f + k * kspace, pen=rgb)
            ttick.append((k * kspace + f.mean(), str(n)))
            k -= 1
        bsc = len(pmerge) / 25 + 1
        favg -= favg.min()
        favg /= favg.max()
        # at bottom plot behavior and avg trace
        parent.fmin = 0
        if len(pmerge) > 5:
            parent.p3.plot(parent.trange, -1 * bsc + favg * bsc, pen=(140, 140, 140))
            parent.fmin = -1 * bsc
        if parent.bloaded:
            parent.p3.plot(parent.trange, -1 * bsc + favg * bsc, pen=(140, 140, 140))
            parent.p3.plot(parent.beh_time, -1 * bsc + parent.beh * bsc, pen="w")
            parent.fmin = -1 * bsc
            #parent.traceLabel[0].setText("<font color="gray">mean activity</font>")
            #parent.traceLabel[1].setText("<font color='white'>1D variable</font>")
            #parent.traceLabel[2].setText("")
            #ck.append((-0.5*bsc,"1D var"))

        parent.fmax = (len(pmerge) - 1) * kspace + 1
        ax.setTicks([ttick])
    #parent.p3.setXRange(0,parent.Fcell.shape[1])
    parent.p3.setYRange(parent.fmin, parent.fmax)


def make_buttons(parent, b0):
    # combo box to decide what kind of activity to view
    qlabel = QLabel(parent)
    qlabel.setText("Activity mode")
    parent.l0.addWidget(qlabel, b0, 0, 1, 1)
    parent.comboBox = QComboBox(parent)
    parent.comboBox.setFixedWidth(100)
    parent.l0.addWidget(parent.comboBox, b0 + 1, 0, 1, 1)
    parent.comboBox.addItem("F")
    parent.comboBox.addItem("Fneu")
    parent.comboBox.addItem("F - 0.7*Fneu")
    parent.comboBox.addItem("deconvolved")
    parent.comboBox.addItem("smoothed \u0394F")
    parent.activityMode = 3
    parent.comboBox.setCurrentIndex(parent.activityMode)
    parent.comboBox.currentIndexChanged.connect(parent.mode_change)

    # up/down arrows to resize view
    parent.level = 1
    parent.arrowButtons = [
        QPushButton(u" \u25b2"),
        QPushButton(u" \u25bc"),
    ]
    parent.arrowButtons[0].clicked.connect(lambda: expand_trace(parent))
    parent.arrowButtons[1].clicked.connect(lambda: collapse_trace(parent))
    b = 0
    for btn in parent.arrowButtons:
        btn.setMaximumWidth(22)
        btn.setFont(QtGui.QFont("Arial", 11, QtGui.QFont.Bold))
        btn.setStyleSheet(parent.styleUnpressed)
        parent.l0.addWidget(btn, b0 + b, 1, 1, 1, QtCore.Qt.AlignRight)
        b += 1

    parent.pmButtons = [QPushButton(" +"), QPushButton(" -")]
    parent.pmButtons[0].clicked.connect(lambda: expand_scale(parent))
    parent.pmButtons[1].clicked.connect(lambda: collapse_scale(parent))
    b = 0
    parent.sc = 2
    for btn in parent.pmButtons:
        btn.setMaximumWidth(22)
        btn.setFont(QtGui.QFont("Arial", 11, QtGui.QFont.Bold))
        btn.setStyleSheet(parent.styleUnpressed)
        parent.l0.addWidget(btn, b0 + b, 1, 1, 1)
        b += 1
    # choose max # of cells plotted
    parent.l0.addWidget(
        QLabel("<font color='white'>max # plotted:</font>"),
        b0 + 2,
        0,
        1,
        1,
    )
    b0 += 3
    parent.ncedit = QLineEdit(parent)
    parent.ncedit.setValidator(QtGui.QIntValidator(0, 400))
    parent.ncedit.setText("40")
    parent.ncedit.setFixedWidth(35)
    parent.ncedit.setAlignment(QtCore.Qt.AlignRight)
    parent.ncedit.returnPressed.connect(lambda: nc_chosen(parent))
    parent.l0.addWidget(parent.ncedit, b0, 0, 1, 1)
    #Agus
    # Deconv CHECKBOX
    parent.l0.setVerticalSpacing(4)
    parent.checkBoxd = QCheckBox("deconv [N]")
    parent.checkBoxd.setStyleSheet("color: white;")
    parent.checkBoxd.toggled.connect(lambda: deconv_on(parent))
    parent.deconvOn = False
    parent.l0.addWidget(parent.checkBoxd, b0, 3, 1, 2)
    # neuropil CHECKBOX
    parent.l0.setVerticalSpacing(4)
    parent.checkBoxn = QCheckBox("neuropil [B]")
    parent.checkBoxn.setStyleSheet("color: red;")
    parent.checkBoxn.toggled.connect(lambda: neuropil_on(parent))
    parent.neuropilOn = True
    parent.checkBoxn.toggle()
    parent.l0.addWidget(parent.checkBoxn, b0, 5, 1, 2)
    # traces CHECKBOX
    parent.l0.setVerticalSpacing(4)
    parent.checkBoxt = QCheckBox("raw fluor [V]")
    parent.checkBoxt.setStyleSheet("color: cyan;")
    parent.checkBoxt.toggled.connect(lambda: traces_on(parent))
    parent.tracesOn = True
    parent.checkBoxt.toggle()
    parent.l0.addWidget(parent.checkBoxt, b0, 7, 1, 2)
    # registration offset CHECKBOX
    parent.l0.setVerticalSpacing(4)
    parent.checkBoxm = QCheckBox("motion corr. [Z]")
    parent.checkBoxm.setStyleSheet("color: yellow;")
    parent.checkBoxm.toggled.connect(lambda: motion_on(parent))
    parent.motionOn = True
    parent.checkBoxm.toggle()
    parent.l0.addWidget(parent.checkBoxm, b0, 9, 1, 2)
    # smoothed F - Fneu CHECKBOX, with its kernel width beside it
    parent.l0.setVerticalSpacing(4)
    parent.checkBoxp = QCheckBox("smoothed \u0394F [P]")
    parent.checkBoxp.setStyleSheet("color: magenta;")
    parent.checkBoxp.toggled.connect(lambda: processed_on(parent))
    parent.processedOn = False
    parent.l0.addWidget(parent.checkBoxp, b0, 11, 1, 2)
    parent.smoothSigma = 5.0
    parent.l0.addWidget(QLabel("<font color='magenta'>\u03c3</font>"), b0, 13, 1, 1,
                        QtCore.Qt.AlignRight)
    parent.sigmaedit = QLineEdit(parent)
    parent.sigmaedit.setValidator(QtGui.QDoubleValidator(0.0, 500.0, 1))
    parent.sigmaedit.setText("5")
    parent.sigmaedit.setToolTip("gaussian kernel width, in frames")
    parent.sigmaedit.setFixedWidth(35)
    parent.sigmaedit.setAlignment(QtCore.Qt.AlignRight)
    parent.sigmaedit.returnPressed.connect(lambda: sigma_chosen(parent))
    parent.l0.addWidget(parent.sigmaedit, b0, 14, 1, 1)
    return b0


def expand_scale(parent):
    parent.sc += 0.5
    parent.sc = np.minimum(10, parent.sc)
    plot_trace(parent)
    parent.show()


def collapse_scale(parent):
    parent.sc -= 0.5
    parent.sc = np.maximum(0.5, parent.sc)
    plot_trace(parent)
    parent.show()


def expand_trace(parent):
    parent.level += 1
    parent.level = np.minimum(5, parent.level)
    parent.win.ci.layout.setRowStretchFactor(1, parent.level)
    #parent.p1.zoom_plot()


def collapse_trace(parent):
    parent.level -= 1
    parent.level = np.maximum(1, parent.level)
    parent.win.ci.layout.setRowStretchFactor(1, parent.level)
    #parent.p1.zoom_plot()


def nc_chosen(parent):
    if parent.loaded:
        plot_trace(parent)
        parent.show()


#Agus
def deconv_on(parent):
    state = parent.checkBoxd.isChecked()
    if parent.loaded:
        if state:
            parent.deconvOn = True
        else:
            parent.deconvOn = False
        plot_trace(parent)
        parent.win.show()
        parent.show()


def neuropil_on(parent):
    state = parent.checkBoxn.isChecked()
    if parent.loaded:
        if state:
            parent.neuropilOn = True
        else:
            parent.neuropilOn = False
        plot_trace(parent)
        parent.win.show()
        parent.show()


def traces_on(parent):
    state = parent.checkBoxt.isChecked()
    if parent.loaded:
        if state:
            parent.tracesOn = True
        else:
            parent.tracesOn = False
        plot_trace(parent)
        parent.win.show()
        parent.show()


def processed_on(parent):
    state = parent.checkBoxp.isChecked()
    if parent.loaded:
        if state:
            parent.processedOn = True
        else:
            parent.processedOn = False
        plot_trace(parent)
        parent.win.show()
        parent.show()


def sigma_chosen(parent):
    try:
        sigma = float(parent.sigmaedit.text())
    except ValueError:
        return
    parent.smoothSigma = max(0.0, sigma)
    if not parent.loaded:
        return
    if parent.activityMode == 4:
        # the smoothed traces are also what the correlations bin, so the whole
        # activity array has to be rebuilt, not just the plot redrawn
        parent.mode_change(parent.activityMode)
    elif parent.processedOn:
        plot_trace(parent)
        parent.show()


def motion_on(parent):
    state = parent.checkBoxm.isChecked()
    if parent.loaded:
        if state:
            parent.motionOn = True
        else:
            parent.motionOn = False
        plot_trace(parent)
        parent.win.show()
        parent.show()
