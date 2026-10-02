# `dev/` — maintenance and analysis scripts

Standalone tools that operate on suite2p output directories. They are not part of
the `suite2p` package and are never imported by the GUI.

Most of this file documents **`roiclf.py`**, the ROI classifier. The other scripts
are listed at the bottom.

---

# `roiclf.py` — cross-mouse ROI classifier

## What it does

Suite2p ships a classifier that scores each ROI on three numbers (`skew`,
`compact`, `npix_norm`). On our tissue it is badly miscalibrated: it calls roughly
**30% of ROIs cells when the true rate is 11–13%**, so most of what it flags is
junk you have to click through.

`roiclf.py` replaces that score. It computes 128 features per ROI — mask shape,
trace dynamics, contrast against the local surround in the summary images — keeps
the 87 that carry no absolute scale and are not a by-product of curation, and runs a
gradient-boosted model trained on sessions you have already curated by hand.

Measured by training on every curated session but one and scoring the one held out,
averaged over the four sessions currently in the model:

| | stock classifier | `roiclf.py` |
|---|---|---|
| average precision | 0.62 | **0.921** |
| ROIs to review to find 95% of true cells | ~670 | **~252** |

The stock column was measured on the first two sessions only; its backups have since
been invalidated by ROI merges, so it has not been re-run on all four.

It writes its probabilities into `iscell.npy` column 1, which is exactly what the
GUI's bulk-sort panel thresholds. Nothing else about your session changes.

## Requirements

`numpy`, `scipy`, `scikit-learn`. **It does not import suite2p**, so any
environment with those three works — `s2p-dev` is fine but not required.

## The normal workflow

### 1. Score a session you are about to curate

```bash
python dev/roiclf.py apply /path/to/session/suite2p/plane0 --dry-run   # look first
python dev/roiclf.py apply /path/to/session/suite2p/plane0             # then write
```

`--dry-run` prints exactly what it would do and writes nothing. Always run it
first; the real run is identical minus the writes.

Typical output:

```
scored 1358 ROIs
  auto-reject  p <= 0.05 :  1118 (82.3%)
  needs review           :   124 ( 9.1%)
  auto-accept  p >  0.90 :   116 ( 8.5%)
  provisional cells (p>0.5): 172 (12.7%)
  current iscell.npy col 0: 414 cells (30.5%)
```

**The last two lines are your sanity check.** If the provisional cell rate is
wildly outside 10–15%, something is wrong — see *When to distrust it* below.

### 2. Curate in the GUI, using bands rather than a threshold

Open the plane as usual. The point of the model is not that `p > 0.5` is correct;
it is that the **extremes are trustworthy and the middle is not**:

- `p ≤ 0.05` — auto-reject. Costs you 6–10% of true cells.
- `p > 0.90` — auto-accept. Lets in a handful of junk ROIs.
- everything else — **look at these**. It is only 8–12% of the session.

Nearly all of the model's error lives in that middle band, and it is error no
amount of extra training data will fix — the information separating those ROIs
(how the mask looks against the movie) is not in the feature table at all. So the
middle band is where your eyes are actually worth something.

### 3. Fold your finished curation back into the model

Once the session is **fully sorted and reviewed**:

```bash
python dev/roiclf.py add /path/to/session/suite2p/plane0
```

This appends that session's labelled rows to the model and refits. The previous
model is kept at `roiclf_model.npz.prev`. Every mouse you add makes the next one
easier — pooling two mice measurably beat either one alone.

Only add sessions you have finished reviewing. Adding a half-sorted session
teaches the model your unfinished guesses.

### 4. Check that the session actually helped

```bash
python dev/roiclf.py curve --plot
```

See *Is it still improving?* below.

## Checking that it works

On a session you have already curated:

```bash
python dev/roiclf.py score /path/to/curated/plane0
```

It prints AUC, average precision, review workload, and how many true cells the
auto-reject band would have thrown away.

**If that session is part of the model's training set, the numbers are
meaningless** — the model has memorised it and will report AUC ≈ 0.999. The
command warns you when this happens. A real estimate requires a curated session
the model has never seen.

## What it writes, and how to undo it

Inside the plane directory:

| file | what it is |
|---|---|
| `iscell.npy` | **overwritten** — col 0 = `p > 0.5`, col 1 = probability |
| `iscell.stock.npy` | one-time backup of `iscell.npy` as it was before the first run |
| `roiclf_features.npz` | cached feature table (~1.4 MB), safe to delete |

To undo completely:

```bash
cp iscell.stock.npy iscell.npy
```

The backup is written **only if it does not already exist**, so re-running `apply`
can never overwrite your original with a model-generated one.

`stat.npy`, `F.npy`, `Fneu.npy` and `spks.npy` are read-only throughout.

## Safety rails

The tool refuses rather than guessing:

- **Session is in the model's training set** → refuses (`--force` to override).
  Scoring a session the model memorised gives a ranking that looks perfect and is
  useless for fresh curation.
- **`cellstate.npy` exists** (i.e. you have already curated this session) →
  refuses until you say what to do:
  - `--keep-curation` — leave it; already-sorted ROIs stay sorted in the GUI.
  - `--reset-curation` — move it to `cellstate.npy.prev`; every ROI starts unsorted.
- **Row counts disagree** between `stat.npy`, `iscell.npy` and the features →
  refuses. This is what catches a stale cache after a merge changed the ROI count.

## Speed and the feature cache

Feature extraction reads `F.npy` and `Fneu.npy` in full: **8–12 minutes** for a
full concatenated session. The result is cached beside the data as
`roiclf_features.npz` and reused as long as it is newer than `stat.npy` and has
the same number of rows, so everything after the first run is instant.

If you merge ROIs or re-extract, the cache invalidates itself. To force it:

```bash
python dev/roiclf.py apply <plane0> --refresh     # ignore and rebuild the cache
python dev/roiclf.py apply <plane0> --no-cache    # never read or write it
```

To pay the extraction cost ahead of time (e.g. overnight, for several sessions):

```bash
python dev/roiclf.py extract <plane0>
```

## The model file

`dev/roiclf_model.npz` (~2.9 MB) contains the **training feature table and labels**,
not a pickled estimator. The model is refit from that table every time it loads,
which takes about a second.

That is deliberate: the file stays inspectable, and it cannot be broken by a
scikit-learn upgrade the way a pickle would be. It also means `add` is just
"append rows and refit" — the same shape as suite2p's own *add to classifier*.

```bash
python dev/roiclf.py info          # what it was trained on, and when
```

To rebuild from scratch over an explicit list of curated sessions:

```bash
python dev/roiclf.py train /path/a/plane0 /path/b/plane0 [...]
```

`train` prints a leave-one-session-out check at the end — train on all but one
session, score the held-out one. **That is the only honest performance number
available**, so read it. Currently:

```
held out 757460_ms2/collated_aligned_newclf: AUC 0.9893  AP 0.9135  review@95% 209/1393
held out 757460_ms3/collated_aligned:        AUC 0.9810  AP 0.9105  review@95% 302/1402
held out 757460_ms1/collated_aligned:        AUC 0.9911  AP 0.9361  review@95% 203/1367
held out 755774_ms4/collated_aligned:        AUC 0.9886  AP 0.9243  review@95% 295/1651
```

The file also stores a `groups` array — which source session each training row came
from — which is what lets `curve` rebuild those splits without the data being mounted.

Two kinds of extracted feature are never fitted on: anything carrying a session's
absolute scale or FOV position (`ABSOLUTE` in the script), and `motion_corr`
(`LEAKS`). The GUI writes `motion_corr` into `stat.npy` on its first save, for every
ROI it had loaded, and ROIs a merge creates never get it — so in a curated session
its missing values mark the hand-merged ROIs, 85% of which are cells. Dropping it
moved held-out AP by +0.003. Both are dropped when the model is fitted, not at
extraction, so excluding a column never needs the model file or a feature cache
rebuilt.

## Is it still improving?

```bash
python dev/roiclf.py curve            # table only
python dev/roiclf.py curve --plot     # also writes roiclf_curve.png
```

`curve` answers the question you actually have after curating a session: *was that
worth it?* For every held-out session it trains on **k** of the others, for k = 1 up
to n−1, averaging over every subset of that size. Reading down a column is the
ordinary leave-one-out check; reading **across a row** is what each extra session
bought. It needs at least three sessions, uses the cached feature table in the model
file, and takes about half a minute.

At four sessions it is still climbing, and the gain has not started to flatten:

```
average precision:
  held out                                k=1      k=2      k=3
  757460_ms2/collated_aligned_newclf   0.8759   0.9023   0.9135
  757460_ms3/collated_aligned          0.8527   0.8970   0.9105
  757460_ms1/collated_aligned          0.8938   0.9182   0.9361
  755774_ms4/collated_aligned          0.8706   0.9045   0.9243
  mean                                 0.8732   0.9055   0.9211

ROIs to review for 95% recall:
  mean                                    286      267      252
```

Every session improves on every other session, which is the shape you want — it means
the model is learning what a cell looks like, not what one mouse looks like. Watch two
things as you add more: the mean AP rising, and the **spread between rows shrinking**.
When a new session lands on the mean instead of below it, the model has generalised to
it before ever seeing it.

Stop adding sessions when a row stops climbing between its last two columns. The
printed verdict line calls that: `still improving` vs `flat`.

## When to distrust it

- **Predicted cell rate far from 10–15%.** The model was trained on four mice with
  true cell rates of 11.4%, 13.4%, 11.6% and 13.7%. A very different rate means the new session does
  not look like the training data — different expression, depth, or a detection
  run with different settings.
- **A session imaged very differently** (laser power, objective, frame rate). The
  features are dimensionless by design and this shifts less than you would expect,
  but it is untested outside 20 Hz, 400×796 sparsery output.
- **Four mice are in the model**, three from cage 757460 and one from 755774. Held
  out, the out-of-cage mouse scores AP 0.924 — right on the mean — so crossing cages
  costs nothing measurable. Generalisation to a genuinely different *preparation* is
  still unmeasured.
- **The middle band is not going to improve.** If you find yourself wishing the
  model were more decisive between 0.05 and 0.90, that is the known ceiling, not a
  tuning problem.

## Where the evidence lives

The research pipeline — feature exploration, cross-mouse evaluation, the feature
families that were tried and rejected — is in `scratch/clf/` and `scratch/clf/mm/`,
which are **git-ignored**, so it exists only on the machine where it was run.
`scratch/clf/mm/report.html` is the written-up version.

Provenance of the current model: trained on `757460_ms2/collated_aligned_newclf`,
`757460_ms3/collated_aligned`, `757460_ms1/collated_aligned` and
`755774_ms4/collated_aligned`, all fully hand-sorted.

One caveat recorded there and worth repeating: the `ms2` labels were curated on
top of predictions from a model trained on `ms3`, so the two label sets are not
fully independent and the cross-mouse numbers above are an upper bound.

---

# Other scripts in `dev/`

| script | what it does |
|---|---|
| `check_curation.py` | Read-only invariant checker for the three-state curation sidecar. Run it after hand-testing the GUI to confirm `cellstate.npy` is still row-aligned with `iscell.npy`. Never writes. |
| `repair_spks.py` | Repairs `spks.npy` rows that an older `traces.py` bug overwrote with display-scaled values. `F.npy`/`Fneu.npy` were never damaged, which is what makes it recoverable. |
| `environment.yml`, `requirements-lock.txt` | Snapshots of a known-good `s2p-dev` environment. See the *Reproducing the environment* section of `CLAUDE.md`. |
| `remote/` | VNC / openbox session setup for running the GUI on a remote machine. |
