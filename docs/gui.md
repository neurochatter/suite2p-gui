# Using the GUI

Once you’ve run the processing, you can open the output `stat.npy`
file from the GUI. This allows you to explore the data in depth both
spatially and in time. In addition you can classify ROIs as ‘cells’ or
‘NOT cells’ and train a classifier to automatically identify the cells
as one of these two classes. Note that these categories do not have to
be ‘cells’ and ‘NOT cells’, they could be ‘boutons’ and ‘NOT boutons’,
we just chose to say ‘cells’ because that’s the most common ROI studied.

ROIs sit in one of **three** panels, left to right: *not cells*,
*unsorted*, *cells*. Everything starts *unsorted* — including datasets
processed before this existed — and moves out of the middle panel only
when you say so. That is what tells you whether an ROI on the ‘not cell’
side is a confirmed rejection or one you simply have not looked at yet.
The buttons above the panels show how many ROIs are in each, and clicking
one blows that panel up to the full width; *all* shows all three.

The curation state is saved in `cellstate.npy` next to `iscell.npy`.
`iscell.npy` keeps its usual meaning and format, so existing analysis
code is unaffected: confirming an ROI sets its 0/1 label, and unsorted
ROIs keep whatever call the classifier gave them.

You can now **drag and drop** your `stat.npy` files into the GUI!

## Different views and colors for ROI panels

### Views

To turn off ROIs in views 2-4, uncheck *ROIs on*

1. *ROIs*: ROIs only are drawn
2. *mean img*: mean image is shown in background
3. *mean img (enhanced)*: mean image filtered with a min-max filter
   shown in background
4. *correlation map*: map of correlated pixels shown in background
5. *mean img (non-functional)*: the non-functional mean image shown in
   background (if nchannels=2)

### Colors

![image](_static/colorbar.png)

Randomly colored ROI view is the default view. The ROIs in the random
view are colored between purple and yellow, with red reserved for ROIs
assigned to be RED based on the non-functional channel (you can change
the threshold for calling a cell RED with the number next to the chan2
prob button). The other color views color the ROIs based on their
statistics. The values of those statistics are shown in the colorbar
below the buttons.

### Colorbar range

By default each statistic is scaled between its 2nd and 98th percentile.
For heavy-tailed statistics -- skew above all -- that is still not enough:
a handful of extreme ROIs stretch the scale so far that everything else
lands in the bottom of the colormap and reads as one flat colour.

The two boxes under the colorbar pin the ends of the scale. Type a number
and press enter; anything outside the range is clamped to the end colour.
Leave a box empty to keep the automatic bound for that end -- the greyed
number in an empty box is what that bound currently is. *auto* drops both
and goes back to the percentile range.

The range is per colour view, so pinning skew leaves snr alone, and it is
kept when you switch views or load another file. That is deliberate: it is
what lets you hold one scale fixed while stepping through a set of
recordings and compare them by eye.

Here is more info about the less explanatory views:

### Correlations

In correlation color view, the selected cell’s activity (or the mean of
the selected cells’ activities) is correlated with the activity of all
the other ROIs. The ROIs are colored according to these correlations.
The bin in which to compute the correlations can be chosen (in units of
frames). The default bin size is the number of frames per second
(`settings['fs']`).

If a 1D external variable is loaded, then the *corr with 1D var* button
is activated. The cells are then colored according to their correlation
with the external variable. The bin size is determined by the box next
to the *correlations* button.

### Correlations with 1D var

You can load an external stimulus or behavioral trace (1D) using “File -
Load behavior or stim trace (1D only)”. The GUI expects a \*.npy file
that is the same length as the data in time (F.shape[1] from “F.npy”).
The length should match the number of frames in “F.npy”. You can then look at the correlation of each
cell with this trace. And it will be plotted along with the cell traces
if you select multiple cells or in the “Visualize” menu.

<a id="rastermap-custom"></a>

### Rastermap / custom

Rastermap: Click ‘Visualize selected cells’ in the Visualizations menu
and run rastermap on the cells. The selected cells (which could be all
cells on LEFT or RIGHT) will then be colored based on their position in
the rastermap.

Custom map: Use ‘Load custom hue’ in the Visualizations menu to load a
\*.npy file with the same number of values as ROIs (length of stat) and
these values will become the hues of the cells (scaled to between 0 and 1) for the
HSV map. If you do rastermap after this then the colors will change and
vice versa this will overwrite the rastermap colors.

<a id="buttons-shortcuts-for-cell-selection"></a>

## Buttons / shortcuts for cell selection

### Mouse control

- **double left click = returns to full view in ALL PLOTS**
- left click = select cell
- left click + CTRL = select multiple cells
- left click + drag = moves field of view
- right click = move selected ROI(s) one panel to the right
  (shift+right click moves them left), – or if clicked in trace view,
  will open up “export” option
- scroll wheel = zoom in and out

### Keyboard shortcuts

- Esc = returns to full view
- Delete = removes box from *draw selection* from window For the
  letters, just press the letter (do not capitalize)
- O = turn of ROIs in non-ROI view
- Q-U = different views (can change saturation with slider)
- A-M = different color maps
- Left and right keys = cycle between all ROIs in index order
- , and . = cycle between ROIs of the same panel
- Up Key = confirm selected ROI(s) as cells
- Down Key = confirm selected ROI(s) as NOT cells
- X = send selected ROI(s) back to unsorted
- Ctrl+Z = undo the last curation edit, by hand or in bulk
- Alt+Enter = merge selected ROIs
- Ctrl+E = re-extract every merged ROI's traces from the registered binary

* note you can also ask the GUI to auto-suggest merges with the Merge>Auto-suggest merges window \*

### Multi-cell selection

You can select multiple cells by holding down CTRL while left-clicking
on cells. If you are viewing a single panel (not the ‘all’ view),
then several buttons for multi-cell selection activate.

![image](_static/multi_select.PNG)

The *draw selection* button activates a box that you can drag and resize
to select multiple cells. To delete the box, click the Delete key.
*select top n* selects n=X top neurons from the current colormap. For
instance, in ‘skew’ view, *select top n* will select the most skewed
neurons. In ‘correlation’ view, it will choose the most correlated
neurons with the currently selected neuron.

## Trace view (bottom row)

When one cell is selected, the fluorescence, neuropil and deconvolved
traces are shown for the chosen cell in the bottom row of the GUI. When
multiple cells are selected, you can choose what type of traces to view
with the drop-down menu in the lower left:

- F: fluorescence
- Fneu: neuropil fluorescence
- F - 0.7\*Fneu: corrected fluorescence
- deconvolved: deconvolution of corrected fluorescence

You can resize the trace view with the triangle buttons (bigger = ▲,
smaller = ▼). If multiple cells are selected, you can vary how much the
traces overlap with the +/- buttons.

You can select as many cells as you want, but by default only 40 of
those will be plotted. You can increase or decrease this number by
changing the number in the box below *max # plotted*.

You can hide the fluorescence, neuropil and/or the deconvolved traces by
toggling the chechboxes or using the keys as follows:

Deconvolved - N key
Neuropil - B Key
Fluorescence - V Key

## Classifying cells

suite2p comes with a *built-in* classifier (based on our own manual
curation of GCaMP6s imaging of cells in cortex). The *default*
classifier is initialized as the *built-in* classifier, but can be
modified by the user.

After running suite2p, the cells are automatically classified by the
default classifier (at the time of running the pipeline), and these cell
probabilities are shown as the colors in the *classifier* view. Every ROI
still starts *unsorted*, because the classifier’s call is a guess and not
a decision. You can then manually curate this data, moving ROIs into the
*cells* and *not cells* panels depending on your criteria.

Only ROIs you have confirmed are used as training data when you add the
dataset to a classifier — unsorted ROIs carry the classifier’s own output,
so feeding them back would just reinforce it.

### Bulk sorting a first pass

Most ROIs are not marginal, and hand-sorting the obvious ones is a waste
of an afternoon. The *Bulk sort* box takes two classifier cutoffs at once:
everything at or below the low one becomes *not cell*, everything above
the high one becomes *cell*, and the band in between is left *unsorted*
for you to work through by hand. Setting both to the same number gives you
the single cutoff suite2p has always had, sorting every unsorted ROI one
way or the other.

It only ever touches ROIs that are still *unsorted*, so it cannot overwrite
a decision you made by hand — you can bulk sort at any point, not just
before you start. The line above the button is a live count of what the
current cutoffs would do (`cell, not cell, left`), so you can dial the band
in before committing.

A bulk-sorted ROI is a confirmed ROI: once you have reviewed it, it counts
as training data exactly like one you sorted by hand, and nothing
distinguishes the two.

If the cutoffs turn out to be wrong, Ctrl+Z takes the whole sort back in one
go. X sends individual ROIs back to *unsorted*.

### Adding data to a classifier

You can add this manually curated data to an already built classifier:

1. Load a classifier by going to the “Classifier” menu and clicking
   “Load”. Choose the *default* classifier, or load another classifier
   that you’ve built and saved with the *from file* option.
2. Click the *add current data to classifier* button. This will either
   overwrite the classifier file that is loaded, or you can specify a
   file location for the classifier with this newly added data.

### Building your own classifier

Go to the “Classifier” menu and click “Build”. A window will pop up and
in the window you can add datasets as training samples for the
classifier. Click the *Load iscell.npy* button and add an `iscell.npy`
file. You can add as many as you like, then click *build classifier*,
and it will ask you to specify a file location for the new classifier.
Then you can load the classifier that you built into the GUI, or you can
save it as your default classifier.

### Applying a custom classifier

Go to the “Classifier” menu and click “Load / from file”. A window will
pop up and allow you to select a classfier from a file that you have
already built. Upon loading, the GUI will recolor ROIs according to their
iscell probability according to the new classifier, but they will retain
their previous category and the `iscell.npy` file will not be updated.
If you want to apply this new classifier to the ROIs category and update
the `iscell.npy` file, then click the classifier probability box, enter
your threshold, and press enter. This only relabels ROIs that are still
unsorted; anything you have confirmed keeps the label you gave it.

## Visualizing activity

Go to the “Visualizations” menu and click “Visualize selected cells”. If
only one ROI is selected, then all ROIs in that view (cell or not cell)
will be plotted. Otherwise the selected cells are plotted. You can sort
the neurons by their principal component weights, or by our algorithm
[rastermap](http://www.github.com/mouseland/rastermap) by clicking the compute buttons. Once you click the
*compute* buttons, they will be grayed out, because you can’t compute
them again (they won’t change). The plot below shows a mesoscope
recording sorted by rastermap. You can change between sorting by
rastermap and by the PCs by using the drop-down menu.

![image](_static/visualize.png)

The red box allows you to zoom in on specific segments of the recording.
You can move it by dragging the mouse when in the box, or with the arrow
keys. You can resize it by using the diamond handles on the sides of the
box, or by holding down the shift key and using the arrow keys.

If you click the *show selected cells in GUI* button, then the cells
surrounded by the red box will show up as white in the GUI.

![image](_static/visualize_selected.png)

## Manual adding of ROIs

You can add ROIs in the File>Manual labelling. You MUST keep the binary file for the
computing of the mask’s activity across time. When you save and exit the ROIs will be
added to the *.npy files as the first N ROIs (where N is the number that you drew).

![image](_static/manual_roi.png)

## Merging ROIs

You can merge selected ROIs (multi-select with CTRL) by pressing ALT+ENTER,
or get suggested merges in the “Merge ROI” menu. The merged ROIs then must
be saved before you close the GUI to write the new ROIs to the *.npy files.
Each merged ROI is appended to the end of the list of ROIs (in stat), and the
ROIs that were merged to create it are in the key ‘imerge’. Note in the stat file
and other files the original ROIs (that create the ROI) are NOT removed so that
you retain the original signals and original suite2p output. In the GUI
ROI view the merged ROIs are shown.

The merged footprint is the selected ROIs’ pixels with their lam weights
concatenated, and the merged trace is combined on the same terms: each ROI
contributes in proportion to the total lam it was extracted with, not equally.
A plain mean would let a small dim ROI pull as hard on the result as the large
bright one it was split off from — on real data that is worth up to tens of
percent of signal when a cell has been split into a body and an edge fragment.

That combination is exact wherever the merged ROIs did not overlap each other,
but it cannot recover the pixels they shared (extraction dropped those from both
ROIs) and it cannot produce a neuropil trace for the surround of the union. To
settle both, run **Merge ROIs > Re-extract merged ROIs from binary** (Ctrl+E),
which reads the registered binary and replaces the traces, neuropil and spikes
of every merged ROI. The menu entry counts how many are waiting.

Every pending merge is handled in a single pass over the binary, so the cost is
one sweep of the file no matter how many merges have piled up: merge freely
while curating, then re-extract once when the file is done. This needs the
registered binary to still be present (`reg_file` in the settings, or `data.bin`
beside the output); without it the merged traces stay as the weighted
combination.

The list of merges is available in the stat for you to choose alternative
strategies for combining signals.

### Which binary gets read

`data.bin` sitting beside the outputs you opened is preferred over the
`reg_file` path in the settings. That recorded path is absolute, written when
the pipeline ran, so it keeps naming the original drive after the folder has
been copied — and since it usually still exists, preferring it would quietly
read the old drive instead of the copy. The recorded path is used only when
there is no binary beside the outputs, which is what the combined view and a
`fast_disk` scratch drive rely on.

The practical consequence: re-extraction runs at the speed of the drive holding
the binary, so moving a session onto a fast disk is just a copy — nothing in the
settings needs rewriting. Symlinking `data.bin` alone onto the fast disk works
equally well and saves copying the rest.

## View registered binary

Open the “Registration” menu and click “View registered binary”. A
window will pop up with the binary file loaded (first row) along with
the registration shifts (second row), and the fluorescence of a selected
ROI (third row). If `db['keep_movie_raw']=True`, then both the unregistered
and registered binaries will be shown in the first row. You can select
an ROI by typing in the ROI number in the upper right.

You can zoom in and out on any of the plots. The shift plot and the
fluorescence plot have linked x-axes. To return to full view,
double-click on the plot that you want to recenter.

When not playing the movie, you can click on the shift plot and the
fluorescence plot to go to a specific point in time in the movie. You
can also seek through the movie by clicking the slide bar. The left and
right arrow keys will move the slide bar incrementally. The space bar will pause and play the movie.

![image](_static/binary.png)

You can also view all the masks, and go from cell to cell by clicking on them.

![image](_static/binary_masks.png)

### Z-stack Alignment

You can also now load a Z-stack into this view. You can compute the z-position of the recording across time
IF you keep the registered binary file. It expects the Z-stack to be a tiff with number of planes
by number of pixels in Y by number of pixels in X. The results of the correlation between z-stack and each frame are saved in
`zcorr.npy` which is number of frames by number of planes (in Z). The GUI smooths this matrix across Z and then takes the max
and plots the max across time in the third row.

## View registration metrics

Open the “Registration” menu and click “View registration metrics”. A
window will pop up with `regDX` and `regPC` plotted from `reg_outputs.npy`. The
`regPC`'s are computed by taking the principal components of the
registered movie. `regPC[0,0,:,:]` is the average of the top
500 frames of the 1st PC, `regPC[1,0,:,:]` is the average of
the bottom 500 frames of the 1st PC. `regDX` quantifies the
movement in each PC (`iPC`) by registering `regPC[0,iPC,:,:]`
and `regPC[1,iPC,:,:]` to each other.

The first plot in the upper left shows the magnitude of the shifts (both
rigid and non-rigid) in the PCs (`regDX`). The second row of
plots are meant to help explore the direction of the PC. The first image
is the “difference” between the top and the bottom of the PC. The second
image is the “merged” image of the top and bottom of the PC. The third
image allows you to flip between the top and bottom PCs using the “play”
button.

The left and right arrow keys will change the PC number (or you can type
in a number). The space bar will pause and play the movie.

The example below shows a movie that has been rigid registered but not
non-rigid registered. The metrics suggest that non-rigid registration
should also be performed on this recording.

![image](_static/reg_metrics.png)
