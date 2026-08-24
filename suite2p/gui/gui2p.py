"""
Copyright © 2023 Howard Hughes Medical Institute, Authored by Carsen Stringer and Marius Pachitariu.
"""
import os, pathlib, shutil, sys, warnings

import numpy as np
import pyqtgraph as pg
from qtpy import QtGui, QtCore
from qtpy.QtWidgets import QMainWindow, QApplication, QWidget, QGridLayout, QCheckBox, QLineEdit, QLabel
from qtpy.QtWidgets import QComboBox, QAbstractSpinBox, QAbstractItemView

from . import menus, io, merge, views, buttons, classgui, traces, graphics, masks, utils, rungui, bulkgui
from .. import run_s2p, default_settings
from .. import curation


# keys that curate or step through ROIs. Qt spends the arrows on moving focus
# between widgets, so from a button or a checkbox these never reach
# keyPressEvent at all -- see MainWindow.eventFilter. Sending an ROI back to
# unsorted is a menu shortcut instead, so it sidesteps focus entirely.
CURATION_KEYS = (QtCore.Qt.Key_Up, QtCore.Qt.Key_Down, QtCore.Qt.Key_Left,
                 QtCore.Qt.Key_Right, QtCore.Qt.Key_Comma, QtCore.Qt.Key_Period)

# widgets that have a real claim on those keys: text being edited, a dropdown
# being chosen from, a list being scrolled. They keep them.
KEY_OWNING_WIDGETS = (QLineEdit, QComboBox, QAbstractSpinBox, QAbstractItemView)


class MainWindow(QMainWindow):

    def __init__(self, statfile=None):
        super(MainWindow, self).__init__()
        import suite2p
        s2p_dir = pathlib.Path(suite2p.__file__).parent
        ### first time running, need to check for user files
        user_dir = pathlib.Path.home().joinpath(".suite2p")
        user_dir.mkdir(exist_ok=True)

        pg.setConfigOptions(imageAxisOrder="row-major")

        self.setGeometry(50, 50, 1500, 800)
        self.setWindowTitle("suite2p (run pipeline or load stat.npy)")
        icon_path = os.fspath(s2p_dir.joinpath("logo", "logo.png"))

        app_icon = QtGui.QIcon()
        app_icon.addFile(icon_path, QtCore.QSize(16, 16))
        app_icon.addFile(icon_path, QtCore.QSize(24, 24))
        app_icon.addFile(icon_path, QtCore.QSize(32, 32))
        app_icon.addFile(icon_path, QtCore.QSize(48, 48))
        app_icon.addFile(icon_path, QtCore.QSize(64, 64))
        app_icon.addFile(icon_path, QtCore.QSize(256, 256))
        self.setWindowIcon(app_icon)
        #self.setStyleSheet("QMainWindow {background: 'black';}")
        self.stylePressed = ("QPushButton {Text-align: left; "
                             "background-color: rgb(100,50,100); "
                             "color:white;}")
        self.styleUnpressed = ("QPushButton {Text-align: left; "
                               "background-color: rgb(50,50,50); "
                               "color:white;}")
        self.styleInactive = ("QPushButton {Text-align: left; "
                              "background-color: rgb(50,50,50); "
                              "color:gray;}")
        self.setStyleSheet(utils.stylesheet())
        self.loaded = False
        # snapshots of curation state, most recent last; see masks.record_undo
        self.undostack = []
        self.ops_plot = []

        
        # check for classifier file
        class_dir = user_dir.joinpath("classifiers")
        class_dir.mkdir(exist_ok=True)
        self.classuser = os.fspath(class_dir.joinpath("classifier_user.npy"))
        self.classorig = os.fspath(s2p_dir.joinpath("classifiers", "classifier.npy"))
        if not os.path.isfile(self.classuser):
            shutil.copy(self.classorig, self.classuser)
        self.classfile = self.classuser

        # check for settings file (for running suite2p)
        settings_dir = user_dir.joinpath("settings")
        settings_dir.mkdir(exist_ok=True)
        self.opsuser = os.fspath(settings_dir.joinpath("settings_user.npy"))
        if not os.path.isfile(self.opsuser):
            np.save(self.opsuser, default_settings())
        self.opsfile = self.opsuser

        menus.mainmenu(self)
        menus.classifier(self)
        menus.visualizations(self)
        menus.registration(self)
        menus.mergebar(self)
        menus.curationbar(self)
        # on the application, so it sees keys aimed at any child widget
        QApplication.instance().installEventFilter(self)
        menus.plugins(self)

        self.boldfont = QtGui.QFont("Arial", 10, QtGui.QFont.Bold)

        # default plot options
        self.ops_plot = {
            "ROIs_on": True,
            "color": 0,
            "view": 0,
            "opacity": [127, 255],
            "saturation": [0, 255],
            "colormap": "hsv"
        }
        self.rois = {"iROI": 0, "Sroi": 0, "Lam": 0, "LamMean": 0, "LamNorm": 0}
        # "raw" keeps each colour's statistic in its own units so the scale can
        # be re-mapped; "auto"/"user" are its automatic and pinned ranges
        self.colors = {
            "RGB": 0, "cols": 0, "colorbar": [], "raw": 0, "auto": [], "user": []
        }

        # --------- MAIN WIDGET LAYOUT ---------------------
        cwidget = QWidget()
        self.l0 = QGridLayout()
        cwidget.setLayout(self.l0)
        self.setCentralWidget(cwidget)

        b0 = self.make_buttons()
        self.make_graphics(b0)
        # so they"re on top of plot, draw last
        buttons.make_quadrants(self)

        # initialize merges
        self.merged = []
        self.imerge = [0]
        self.ichosen = 0
        self.rastermap = False
        model = np.load(self.classorig, allow_pickle=True).item()
        self.default_keys = model["keys"]

        
        # load initial file
        if statfile is not None:
            self.fname = statfile
            io.load_proc(self)
            #self.manual_label()
        self.setAcceptDrops(True)
        self.show()
        self.win.show()
        
        #RW = rungui.RunWindow(self)
        #RW.show()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        files = [u.toLocalFile() for u in event.mimeData().urls()]
        print(files)
        self.fname = files[0]
        if os.path.splitext(self.fname)[-1] == ".npy":
            io.load_proc(self)
        elif os.path.splitext(self.fname)[-1] == ".nwb":
            io.load_NWB(self)
        else:
            print("invalid extension %s, use .nwb or .npy" %
                  os.path.splitext(self.fname)[-1])

    def make_buttons(self):
        # ROI CHECKBOX
        self.l0.setVerticalSpacing(4)
        self.checkBox = QCheckBox("ROIs On [space bar]")
        self.checkBox.setStyleSheet("color: white;")
        self.checkBox.toggle()
        self.checkBox.stateChanged.connect(self.ROIs_on)
        self.l0.addWidget(self.checkBox, 0, 0, 1, 2)

        buttons.make_selection(self)
        buttons.make_cellnotcell(self)
        b0 = views.make_buttons(self)  # b0 says how many
        b0 = masks.make_buttons(self, b0)
        b0 = masks.make_colorbar(self, b0)
        b0 = classgui.make_buttons(self, b0)
        b0 += 1
        b0 = bulkgui.make_buttons(self, b0)
        b0 += 1

        # ------ CELL STATS / ROI SELECTION --------
        # which stats
        self.stats_to_show = [
            "med", "npix_norm", "skew", "compact", "snr", "aspect_ratio",
            "motion_corr"
        ]
        lilfont = QtGui.QFont("Arial", 8)
        qlabel = QLabel(self)
        qlabel.setFont(self.boldfont)
        qlabel.setText("<font color='white'>Selected ROI:</font>")
        self.l0.addWidget(qlabel, b0, 0, 1, 1)
        self.ROIedit = QLineEdit(self)
        self.ROIedit.setValidator(QtGui.QIntValidator(0, 10000))
        self.ROIedit.setText("0")
        self.ROIedit.setFixedWidth(65)
        self.ROIedit.setAlignment(QtCore.Qt.AlignRight)
        self.ROIedit.returnPressed.connect(self.number_chosen)
        self.l0.addWidget(self.ROIedit, b0, 1, 1, 1)
        b0 += 1
        self.ROIstats = []
        self.ROIstats.append(qlabel)
        for k in range(1, len(self.stats_to_show) + 1):
            llabel = QLabel(self.stats_to_show[k - 1])
            self.ROIstats.append(llabel)
            self.ROIstats[k].setFont(lilfont)
            self.ROIstats[k].setStyleSheet("color: white;")
            self.ROIstats[k].resize(self.ROIstats[k].minimumSizeHint())
            self.l0.addWidget(self.ROIstats[k], b0, 0, 1, 2)
            b0 += 1
        # not a stat key -- comes from parent.probcell -- so it gets its own row
        self.ROIprob = QLabel("cell prob")
        self.ROIprob.setFont(lilfont)
        self.ROIprob.setStyleSheet("color: white;")
        self.ROIprob.resize(self.ROIprob.minimumSizeHint())
        self.l0.addWidget(self.ROIprob, b0, 0, 1, 2)
        b0 += 1
        self.l0.addWidget(QLabel(""), b0, 0, 1, 2)
        self.l0.setRowStretch(b0, 1)
        b0 += 2
        b0 = traces.make_buttons(self, b0)

        # zoom to cell CHECKBOX
        self.l0.setVerticalSpacing(4)
        self.checkBoxz = QCheckBox("zoom to cell")
        self.checkBoxz.setStyleSheet("color: white;")
        self.zoomtocell = False
        self.checkBoxz.stateChanged.connect(self.zoom_cell)
        self.l0.addWidget(self.checkBoxz, b0, 15, 1, 2)

        self.checkBoxN = QCheckBox("add ROI # to plot")
        self.checkBoxN.setStyleSheet("color: white;")
        self.roitext = False
        self.checkBoxN.stateChanged.connect(self.roi_text)
        self.checkBoxN.setEnabled(False)
        self.l0.addWidget(self.checkBoxN, b0, 18, 1, 2)

        return b0

    def roi_text(self, state):
        if QtCore.Qt.CheckState(state) == QtCore.Qt.Checked:
            for n in range(len(self.roi_text_labels)):
                self.panels[int(self.roi_panel[n])].addItem(self.roi_text_labels[n])
            self.roitext = True
        else:
            for n in range(len(self.roi_text_labels)):
                try:
                    self.panels[int(self.roi_panel[n])].removeItem(
                        self.roi_text_labels[n])
                except:
                    pass

            self.roitext = False

    def zoom_cell(self, state):
        if self.loaded:
            if QtCore.Qt.CheckState(state) == QtCore.Qt.Checked:
                self.zoomtocell = True
            else:
                self.zoomtocell = False
            self.update_plot()

    def make_graphics(self, b0):
        ##### -------- MAIN PLOTTING AREA ---------- ####################
        self.win = pg.GraphicsLayoutWidget()
        self.win.move(600, 0)
        self.win.resize(1000, 500)
        self.l0.addWidget(self.win, 1, 2, b0 - 1, 30)
        # --- one ROI image per class, side by side, all sharing a view range.
        # panel 0 is the link master; its name stays "plot1" because several
        # places link to that string by name.
        self.panels = []
        self.viewimgs = []
        self.colorimgs = []
        for i in range(masks.NPANEL):
            p = graphics.ViewBox(parent=self, lockAspect=True,
                                 name="plot%d" % (i + 1),
                                 border=[100, 100, 100], invertY=True)
            self.win.addItem(p, 0, i)
            p.setMenuEnabled(False)
            p.scene().contextMenuItem = p
            view = pg.ImageItem(viewbox=p, parent=self)
            view.autoDownsample = False
            color = pg.ImageItem(viewbox=p, parent=self)
            color.autoDownsample = False
            p.addItem(view)
            p.addItem(color)
            view.setLevels([0, 255])
            color.setLevels([0, 255])
            if i > 0:
                p.setXLink("plot1")
                p.setYLink("plot1")
            self.panels.append(p)
            self.viewimgs.append(view)
            self.colorimgs.append(color)

        # names kept for the many call sites that still reach for them directly
        self.p1, self.p2 = self.panels[0], self.panels[1]
        self.view1, self.view2 = self.viewimgs[0], self.viewimgs[1]
        self.color1, self.color2 = self.colorimgs[0], self.colorimgs[1]

        # --- fluorescence trace plot
        self.p3 = graphics.TraceBox(parent=self, invertY=False)
        self.p3.setMouseEnabled(x=True, y=False)
        self.p3.enableAutoRange(x=True, y=True)
        self.win.addItem(self.p3, row=1, col=0, colspan=masks.NPANEL)
        self.win.ci.layout.setRowStretchFactor(0, 2)
        layout = self.win.ci.layout
        for i in range(masks.NPANEL):
            layout.setColumnMinimumWidth(i, 1)
        layout.setHorizontalSpacing(20)
        #self.win.scene().sigMouseClicked.connect(self.plot_clicked)

    def eventFilter(self, obj, event):
        """ let the curation keys through to keyPressEvent whatever has focus

        without this, which keys work depends on where you last clicked: from
        a button or a checkbox the arrows walk the focus ring instead of
        curating.
        """
        if not (event.type() == QtCore.QEvent.KeyPress and self.loaded and
                self.isActiveWindow()):
            return super().eventFilter(obj, event)
        in_text_widget = isinstance(QApplication.focusWidget(), KEY_OWNING_WIDGETS)
        if event.key() == QtCore.Qt.Key_X and in_text_widget:
            # a focused text box outranks a single-key menu shortcut. Every box
            # in this window holds a number, so nothing is lost by taking X back
            self.unsortSelection.trigger()
            return True
        if event.key() in CURATION_KEYS and not in_text_widget:
            self.keyPressEvent(event)
            return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        if self.loaded:
            if event.modifiers() != QtCore.Qt.ControlModifier and event.modifiers(
            ) != QtCore.Qt.ShiftModifier:
                if event.key() == QtCore.Qt.Key_Return:
                    if event.modifiers() == QtCore.Qt.AltModifier:
                        if len(self.imerge) > 1:
                            merge.do_merge(self)
                elif event.key() == QtCore.Qt.Key_Escape:
                    self.zoom_plot(1)
                    self.zoom_plot(3)
                    self.show()
                elif event.key() == QtCore.Qt.Key_Delete:
                    self.ROI_remove()
                elif event.key() == QtCore.Qt.Key_Q:
                    self.viewbtns.button(0).setChecked(True)
                    self.viewbtns.button(0).press(self, 0)
                elif event.key() == QtCore.Qt.Key_W:
                    self.viewbtns.button(1).setChecked(True)
                    self.viewbtns.button(1).press(self, 1)
                elif event.key() == QtCore.Qt.Key_E:
                    self.viewbtns.button(2).setChecked(True)
                    self.viewbtns.button(2).press(self, 2)
                elif event.key() == QtCore.Qt.Key_R:
                    self.viewbtns.button(3).setChecked(True)
                    self.viewbtns.button(3).press(self, 3)
                elif event.key() == QtCore.Qt.Key_T:
                    self.viewbtns.button(4).setChecked(True)
                    self.viewbtns.button(4).press(self, 4)
                elif event.key() == QtCore.Qt.Key_U:
                    if "meanImg_chan2" in self.ops:
                        self.viewbtns.button(6).setChecked(True)
                        self.viewbtns.button(6).press(self, 6)
                elif event.key() == QtCore.Qt.Key_Y:
                    if "meanImg_chan2_corrected" in self.ops:
                        self.viewbtns.button(5).setChecked(True)
                        self.viewbtns.button(5).press(self, 5)
                elif event.key() == QtCore.Qt.Key_Space:
                    self.checkBox.toggle()
                #Agus
                elif event.key() == QtCore.Qt.Key_N:
                    self.checkBoxd.toggle()
                elif event.key() == QtCore.Qt.Key_B:
                    self.checkBoxn.toggle()
                elif event.key() == QtCore.Qt.Key_V:
                    self.checkBoxt.toggle()
                elif event.key() == QtCore.Qt.Key_Z:
                    self.checkBoxm.toggle()
                elif event.key() == QtCore.Qt.Key_P:
                    self.checkBoxp.toggle()
                #
                elif event.key() == QtCore.Qt.Key_A:
                    self.colorbtns.button(0).setChecked(True)
                    self.colorbtns.button(0).press(self, 0)
                elif event.key() == QtCore.Qt.Key_S:
                    self.colorbtns.button(1).setChecked(True)
                    self.colorbtns.button(1).press(self, 1)
                elif event.key() == QtCore.Qt.Key_D:
                    self.colorbtns.button(2).setChecked(True)
                    self.colorbtns.button(2).press(self, 2)
                elif event.key() == QtCore.Qt.Key_F:
                    self.colorbtns.button(3).setChecked(True)
                    self.colorbtns.button(3).press(self, 3)
                elif event.key() == QtCore.Qt.Key_G:
                    self.colorbtns.button(4).setChecked(True)
                    self.colorbtns.button(4).press(self, 4)
                elif event.key() == QtCore.Qt.Key_H:
                    if self.hasred:
                        self.colorbtns.button(5).setChecked(True)
                        self.colorbtns.button(5).press(self, 5)
                elif event.key() == QtCore.Qt.Key_J:
                    self.colorbtns.button(6).setChecked(True)
                    self.colorbtns.button(6).press(self, 6)
                elif event.key() == QtCore.Qt.Key_K:
                    self.colorbtns.button(7).setChecked(True)
                    self.colorbtns.button(7).press(self, 7)
                elif event.key() == QtCore.Qt.Key_L:
                    if self.bloaded:
                        self.colorbtns.button(8).setChecked(True)
                        self.colorbtns.button(8).press(self, 8)
                elif event.key() == QtCore.Qt.Key_M:
                    if self.rastermap:
                        self.colorbtns.button(9).setChecked(True)
                        self.colorbtns.button(9).press(self, 9)
                elif event.key() == QtCore.Qt.Key_Left:
                    self.select_roi_step(-1)
                elif event.key() == QtCore.Qt.Key_Right:
                    self.select_roi_step(1)
                elif event.key() == QtCore.Qt.Key_Comma:
                    self.select_roi_step(-1, same_category=True)
                elif event.key() == QtCore.Qt.Key_Period:
                    self.select_roi_step(1, same_category=True)
                ##Agus
                elif event.key() == QtCore.Qt.Key_Up:
                    masks.set_state(self, curation.CELL)
                    self.ROI_remove()
                elif event.key() == QtCore.Qt.Key_Down:
                    masks.set_state(self, curation.NOTCELL)
                    self.ROI_remove()

    def update_plot(self):
        if self.ops_plot["color"] == 7:
            masks.corr_masks(self)
        masks.plot_colorbar(self)
        self.ichosen_stats()
        views.plot_views(self)
        M = masks.draw_masks(self)
        masks.plot_masks(self, M)
        traces.plot_trace(self)
        self.refresh_binary_trace()
        if self.zoomtocell:
            self.zoom_to_cell()
        for p in self.panels:
            p.show()
        self.win.show()
        self.show()

    def refresh_binary_trace(self):
        """ redraw the trace panel of an open registered-binary window

        it reads the activity mode from here, so a mode change -- or a new
        smoothing sigma while in that mode -- has to reach it. One ROI's
        trace, so a couple of ms.
        """
        RW = getattr(self, "RW", None)
        try:
            if RW is not None and RW.isVisible() and RW.Floaded and RW.loaded:
                RW.plot_trace()
        except RuntimeError:
            pass  # window already destroyed on the C++ side

    def activity(self, rows=slice(None)):
        """ the traces the current activity mode correlates on, for `rows` """
        i = self.activityMode
        if i == 0:
            return self.Fcell[rows]
        elif i == 1:
            return self.Fneu[rows]
        elif i == 2:
            return self.Fcell[rows] - 0.7 * self.Fneu[rows]
        elif i == 4:
            return traces.smooth_dF_all(self.Fcell[rows], self.Fneu[rows],
                                        self.smoothSigma)
        else:
            return self.Spks[rows]

    def bin_activity(self, f):
        """ bin an (nrois, nframes) activity block down to the correlation traces

        returns the binned, per-ROI-demeaned traces and their RMS -- the two
        arrays every correlation in the GUI is computed from.
        """
        nb = int(np.floor(float(f.shape[1]) / float(self.bin)))
        fbin = f[:, :nb * self.bin].reshape((f.shape[0], nb, self.bin)).mean(axis=2)
        fbin -= fbin.mean(axis=1)[:, np.newaxis]
        return fbin, (fbin**2).mean(axis=1)**0.5

    def append_binned(self, n):
        """ extend Fbin/Fstd with the last n ROIs instead of re-binning every one

        `mode_change` re-bins the whole (ncells, nframes) activity array, which
        on a full session means allocating and sweeping gigabytes to account for
        one appended row -- seconds of work per merge, and the single largest
        cost of Alt+Enter. A merge only ever appends, so bin the new rows alone.

        Falls back to the full re-bin if the bin width has been changed since
        Fbin was built, since the existing rows would then be at the wrong
        resolution to append to.
        """
        if not self.loaded:
            return
        nb = int(np.floor(float(self.Fcell.shape[1]) / float(self.bin)))
        if (not hasattr(self, "Fbin") or self.Fbin.shape[1] != nb or
                self.Fbin.shape[0] != len(self.stat) - n):
            self.mode_change(self.activityMode)
            return
        fbin, fstd = self.bin_activity(np.atleast_2d(self.activity(slice(-n, None))))
        self.Fbin = np.concatenate((self.Fbin, fbin.astype(self.Fbin.dtype)), axis=0)
        self.Fstd = np.concatenate((self.Fstd, fstd.astype(self.Fstd.dtype)), axis=0)
        if self.ops_plot["color"] == 8:
            masks.beh_masks(self)
            masks.plot_colorbar(self)

    def mode_change(self, i):
        """

            changes the activity mode that is used when multiple neurons are selected
            or in visualization windows like rastermap or for correlation computation!

            activityMode =
            0 : F
            1 : Fneu
            2 : F - 0.7 * Fneu (default)
            3 : spks
            4 : gaussian-smoothed F - Fneu, at the sigma beside the [P] box

            uses binning set by self.bin

        """
        self.activityMode = i
        if self.loaded:
            # activity used for correlations
            self.bin = max(1, int(self.binedit.text()))
            self.Fbin, self.Fstd = self.bin_activity(self.activity())
            self.trange = np.arange(0, self.Fcell.shape[1])
            # if in behavior-view, recompute
            if self.ops_plot["color"] == 8:
                masks.beh_masks(self)
                masks.plot_colorbar(self)
            self.update_plot()

    def top_number_chosen(self):
        self.ntop = int(self.topedit.text())
        if self.loaded:
            if self.active_panel() is not None:
                for b in [1, 2]:
                    if self.topbtns.button(b).isChecked():
                        self.topbtns.button(b).top_selection(self)
                        self.show()

    def active_panel(self):
        """ index of the panel currently shown on its own, None if all are """
        for btn in self.sizebtns.buttons():
            if btn.isChecked():
                return btn.panel
        return None

    def ROI_selection(self):
        wplot = self.active_panel()
        draw = wplot is not None
        if draw:
            view = self.panels[wplot].viewRange()
            self.ROI_remove()
            self.topbtns.button(0).setStyleSheet(self.stylePressed)
            self.ROIplot = wplot
            imx = (view[0][1] + view[0][0]) / 2
            imy = (view[1][1] + view[1][0]) / 2
            dx = (view[0][1] - view[0][0]) / 4
            dy = (view[1][1] - view[1][0]) / 4
            dx = np.minimum(dx, 300)
            dy = np.minimum(dy, 300)
            imx = imx - dx / 2
            imy = imy - dy / 2
            self.ROI = pg.RectROI([imx, imy], [dx, dy], pen="w", sideScalers=True)
            self.panels[wplot].addItem(self.ROI)
            self.ROI_position()
            self.ROI.sigRegionChangeFinished.connect(self.ROI_position)
            self.isROI = True

    def ROI_remove(self):
        if self.isROI:
            self.panels[self.ROIplot].removeItem(self.ROI)
            self.isROI = False
        if self.active_panel() is None:
            self.topbtns.button(0).setStyleSheet(self.styleInactive)
            self.topbtns.button(0).setEnabled(False)
        else:
            self.topbtns.button(0).setStyleSheet(self.styleUnpressed)

    def ROI_position(self):
        pos0 = self.ROI.getSceneHandlePositions()
        pos = self.panels[self.ROIplot].mapSceneToView(pos0[0][1])
        posy = pos.y()
        posx = pos.x()
        sizex, sizey = self.ROI.size()
        xrange = (np.arange(-1 * int(sizex), 1) + int(posx)).astype(np.int32)
        yrange = (np.arange(-1 * int(sizey), 1) + int(posy)).astype(np.int32)
        xrange = xrange[xrange >= 0]
        xrange = xrange[xrange < self.ops["Lx"]]
        yrange = yrange[yrange >= 0]
        yrange = yrange[yrange < self.ops["Ly"]]
        ypix, xpix = np.meshgrid(yrange, xrange)
        self.select_cells(ypix, xpix)

    def select_cells(self, ypix, xpix):
        i = self.ROIplot
        iROI0 = self.rois["iROI"][i, 0, ypix, xpix]
        icells = np.unique(iROI0[iROI0 >= 0])
        self.imerge = []
        for n in icells:
            if (self.rois["iROI"][i, :, ypix,
                                  xpix] == n).sum() > 0.6 * self.stat[n]["npix"]:
                self.imerge.append(n)
        if len(self.imerge) > 0:
            self.ichosen = self.imerge[0]
            self.update_plot()
            self.show()

    def number_chosen(self):
        if self.loaded:
            self.ichosen = int(self.ROIedit.text())
            if self.ichosen >= len(self.stat):
                self.ichosen = len(self.stat) - 1
            self.imerge = [self.ichosen]
            self.update_plot()
            self.show()

    def select_roi_step(self, step, same_category=False):
        """ move the ROI selection by step, wrapping around

            with same_category, only stop on ROIs in the same panel as the
            current one (bound to , and .); otherwise step through every ROI
            in index order (arrow keys)
        """
        ncells = len(self.stat)
        if ncells == 0:
            return
        ctype = self.cellstate[self.ichosen]
        n = self.ichosen
        for i in range(ncells):
            n = (n + step) % ncells
            if not same_category or self.cellstate[n] == ctype:
                break
        self.ichosen = n
        self.imerge = [self.ichosen]
        self.ROI_remove()
        self.update_plot()
        self.show()

    def ROIs_on(self, state):
        if QtCore.Qt.CheckState(state) == QtCore.Qt.Checked:
            self.ops_plot["ROIs_on"] = True
            for p, color in zip(self.panels, self.colorimgs):
                p.addItem(color)
        else:
            self.ops_plot["ROIs_on"] = False
            for p, color in zip(self.panels, self.colorimgs):
                p.removeItem(color)
        self.win.show()
        self.show()

    def plot_clicked(self, event):
        """left-click chooses a cell, right-click flips cell to other view"""
        flip = False
        choose = False
        zoom = False
        replot = False
        items = self.win.scene().items(event.scenePos())
        posx = 0
        posy = 0
        iplot = 0
        if self.loaded:
            # print(event.modifiers() == QtCore.Qt.ControlModifier)
            for x in items:
                if x == self.img1:
                    pos = self.p1.mapSceneToView(event.scenePos())
                    posy = pos.x()
                    posx = pos.y()
                    iplot = 1
                elif x == self.img2:
                    pos = self.p2.mapSceneToView(event.scenePos())
                    posy = pos.x()
                    posx = pos.y()
                    iplot = 2
                elif x == self.p3:
                    iplot = 3
                elif ((x == self.p1 or x == self.p2) and x != self.img1 and
                      x != self.img2):
                    iplot = 4
                    if event.double():
                        zoom = True
                if iplot == 1 or iplot == 2:
                    if event.button() == QtCore.Qt.RightButton:
                        flip = True
                    elif event.button() == QtCore.Qt.LeftButton:
                        if event.double():
                            zoom = True
                        else:
                            choose = True
                if iplot == 3 and event.double():
                    zoom = True
                posy = int(posy)
                posx = int(posx)
                if zoom:
                    self.zoom_plot(iplot)
                if (choose or flip) and (iplot == 1 or iplot == 2):
                    ichosen = int(self.iROI[iplot - 1, 0, posx, posy])
                    if ichosen < 0:
                        choose = False
                        flip = False
                if choose:
                    merged = False
                    if event.modifiers() == QtCore.Qt.ShiftModifier or event.modifiers(
                    ) == QtCore.Qt.ControlModifier:
                        if self.iscell[self.imerge[0]] == self.iscell[ichosen]:
                            if ichosen not in self.imerge:
                                self.imerge.append(ichosen)
                                self.ichosen = ichosen
                                merged = True
                            elif ichosen in self.imerge and len(self.imerge) > 1:
                                self.imerge.remove(ichosen)
                                self.ichosen = self.imerge[0]
                                merged = True
                    if not merged:
                        self.imerge = [ichosen]
                        self.ichosen = ichosen
                if flip:
                    if ichosen not in self.imerge:
                        self.imerge = [ichosen]
                        self.ichosen = ichosen
                    self.flip_plot(iplot)
                if choose or flip or replot:
                    if self.isROI:
                        self.ROI_remove()
                    if not self.sizebtns.button(1).isChecked():
                        for btn in self.topbtns.buttons():
                            if btn.isChecked():
                                btn.setStyleSheet(self.styleUnpressed)
                    self.update_plot()
                elif event.button() == QtCore.Qt.RightButton:
                    if iplot == 1:
                        event.acceptedItem = self.p1
                        self.p1.raiseContextMenu(event)
                    elif iplot == 2:
                        event.acceptedItem = self.p2
                        self.p2.raiseContextMenu(event)

    def ichosen_stats(self):
        n = self.ichosen
        self.ROIedit.setText(str(self.ichosen))
        for k in range(1, len(self.stats_to_show) + 1):
            key = self.stats_to_show[k - 1]
            ival = self.stat[n][key] if key in self.stat[n] else 0
            if k == 1:
                self.ROIstats[k].setText(key + ": [%d, %d]" % (ival[0], ival[1]))
            else:
                self.ROIstats[k].setText(key + ": %2.2f" % (ival))
        prob = np.asarray(getattr(self, "probcell", []), np.float64).flatten()
        if n < prob.size:
            self.ROIprob.setText("cell prob: %2.2f" % prob[n])
        else:
            self.ROIprob.setText("cell prob: --")

    def zoom_to_cell(self):
        irange = 0.1 * np.array([self.Ly, self.Lx]).max()
        if len(self.imerge) > 1:
            apix = np.zeros((0, 2))
            for i, k in enumerate(self.imerge):
                apix = np.append(
                    apix,
                    np.concatenate((self.stat[k]["ypix"].flatten()[:, np.newaxis],
                                    self.stat[k]["xpix"].flatten()[:, np.newaxis]),
                                   axis=1), axis=0)

            imin = apix.min(axis=0)
            imax = apix.max(axis=0)
            icent = apix.mean(axis=0)
            imin[0] = min(icent[0] - irange, imin[0])
            imin[1] = min(icent[1] - irange, imin[1])
            imax[0] = max(icent[0] + irange, imax[0])
            imax[1] = max(icent[1] + irange, imax[1])
        else:
            icent = np.array(self.stat[self.ichosen]["med"])
            imin = icent - irange
            imax = icent + irange
        for p in self.panels:
            p.setYRange(imin[0], imax[0])
            p.setXRange(imin[1], imax[1])
        self.win.show()
        self.show()


def run(statfile=None):
    # Always start by initializing Qt (only once per application)
    warnings.filterwarnings("ignore")
    app = QApplication(sys.argv)
    import suite2p
    s2ppath = os.path.dirname(os.path.realpath(suite2p.__file__))
    icon_path = os.path.join(s2ppath, "logo", "logo.png")
    app_icon = QtGui.QIcon()
    app_icon.addFile(icon_path, QtCore.QSize(16, 16))
    app_icon.addFile(icon_path, QtCore.QSize(24, 24))
    app_icon.addFile(icon_path, QtCore.QSize(32, 32))
    app_icon.addFile(icon_path, QtCore.QSize(48, 48))
    app_icon.addFile(icon_path, QtCore.QSize(64, 64))
    app_icon.addFile(icon_path, QtCore.QSize(256, 256))
    app.setWindowIcon(app_icon)
    app.setStyle("Fusion")
    app.setPalette(utils.DarkPalette())
    app.setStyleSheet(utils.stylesheet())
    GUI = MainWindow(statfile=statfile)
    ret = app.exec_()
    
    # GUI.save_gui_data()
    sys.exit(ret)


# run()
