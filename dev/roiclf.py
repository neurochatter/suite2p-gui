#!/usr/bin/env python
"""Cross-mouse ROI classifier for suite2p planes.

Scores every ROI in a plane directory with a gradient-boosted model trained on
hand-curated sessions from more than one mouse, and writes the probabilities into
`iscell.npy` so the GUI's bulk-sort panel can threshold them.

Why it beats the stock classifier: the stock model uses three features
(`skew`, `compact`, `npix_norm`) and, on our tissue, predicts roughly twice as many
cells as a human accepts. This one uses 87 dimensionless features -- shape, trace
dynamics and summary-image contrast -- every one of which is either a ratio, a
correlation or a normalised score, so nothing carries a session's absolute scale.
Measured leave-one-session-out over the four curated sessions: mean average precision
0.921, and the review needed to recover 95% of true cells is ~17% of the session
(the stock classifier needed ~48% when it was last measured on two of them).

`curve` re-runs that check at every training-set size, which is how you tell whether
another curated session is still buying accuracy.

    # score a plane and write iscell.npy (keeps a one-time backup)
    python dev/roiclf.py apply /path/to/suite2p/plane0

    # see what it would do, without writing anything
    python dev/roiclf.py apply /path/to/suite2p/plane0 --dry-run

    # how good is it on a session you have already curated?
    python dev/roiclf.py score /path/to/curated/plane0

    # fold a newly curated session into the model and refit
    python dev/roiclf.py add /path/to/curated/plane0

    # rebuild the model from scratch over an explicit list of curated sessions
    python dev/roiclf.py train /path/a/plane0 /path/b/plane0

    # is the model still improving as sessions are added?
    python dev/roiclf.py curve --plot

The model file (`dev/roiclf_model.npz`) holds the training feature table and labels,
not a pickled estimator -- the model is refit on load, which takes about a second.
That keeps the file small, inspectable and immune to scikit-learn version drift.

Feature extraction reads F.npy/Fneu.npy in full and takes roughly 8-12 min per
session; the result is cached next to the data as `roiclf_features.npz` and reused
until `stat.npy` changes.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone

import numpy as np
from scipy.ndimage import gaussian_filter1d, maximum_filter1d, minimum_filter1d
from scipy.stats import kurtosis as skurt
from scipy.stats import skew as sskew

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODEL = os.path.join(HERE, "roiclf_model.npz")
CACHE_NAME = "roiclf_features.npz"
BACKUP_NAME = "iscell.stock.npy"
FEATURE_VERSION = 1


# ---------------------------------------------------------------------------
# feature extraction
# ---------------------------------------------------------------------------

SCALARS = ["npix", "npix_norm", "npix_norm_no_crop", "npix_soma", "compact", "footprint",
           "aspect_ratio", "mrs", "mrs0", "radius", "skew", "std", "snr", "motion_corr"]


def _neucoeff(ops):
    """ops["neucoeff"] exists but is None in these sessions, so .get(k, 0.7) is not enough."""
    v = ops.get("neucoeff")
    return 0.7 if v is None else float(v)


def stat_features(D):
    """Per-ROI shape and mask-weight features from stat.npy."""
    stat = np.load(os.path.join(D, "stat.npy"), allow_pickle=True)
    ops = np.load(os.path.join(D, "ops.npy"), allow_pickle=True).item()
    Ly, Lx = ops["Ly"], ops["Lx"]
    rows, names = [], None
    for s_ in stat:
        f, n = [], []
        for k in SCALARS:
            f.append(float(s_[k]) if k in s_ else np.nan); n.append(k)
        mrs, mrs0 = float(s_["mrs"]), float(s_["mrs0"])
        f.append(mrs / max(mrs0, 1e-9)); n.append("mrs_ratio")
        npix = float(s_["npix"])
        f.append(float(s_["npix_soma"]) / max(npix, 1)); n.append("soma_frac")
        ov = np.asarray(s_["overlap"])
        f.append(float(ov.mean())); n.append("overlap_frac")
        lam = np.asarray(s_["lam"], dtype=np.float64)
        ls = lam.sum()
        p = lam / max(ls, 1e-12)
        f.append(float(ls)); n.append("lam_sum")
        f.append(float(lam.max())); n.append("lam_max")
        f.append(float(lam.max() / max(lam.mean(), 1e-12))); n.append("lam_peakiness")
        f.append(float(-np.sum(p * np.log(p + 1e-12)))); n.append("lam_entropy")
        f.append(float(np.exp(-np.sum(p * np.log(p + 1e-12))) / max(npix, 1))); n.append("lam_eff_frac")
        ps = np.sort(p)[::-1]
        k25 = max(1, int(0.25 * len(ps)))
        f.append(float(ps[:k25].sum())); n.append("lam_top25")
        yp = np.asarray(s_["ypix"], dtype=np.float64); xp = np.asarray(s_["xpix"], dtype=np.float64)
        cy, cx = yp.mean(), xp.mean()
        h = yp.max() - yp.min() + 1; w = xp.max() - xp.min() + 1
        f.append(float(npix / (h * w))); n.append("bbox_fill")
        f.append(float(max(h, w) / max(min(h, w), 1))); n.append("bbox_aspect")
        r = np.sqrt((yp - cy) ** 2 + (xp - cx) ** 2)
        f.append(float((p * r).sum())); n.append("lam_radius")
        f.append(float((p * r).sum() / max(np.sqrt(npix / np.pi), 1e-9))); n.append("lam_radius_norm")
        med = np.asarray(s_["med"], dtype=np.float64)
        f.append(float(min(med[0], Ly - 1 - med[0], med[1], Lx - 1 - med[1]))); n.append("edge_dist")
        rows.append(f); names = n
    return np.array(rows), names


def _maximin(x, fs, sig=10., win=60.):
    """suite2p-style maximin baseline along axis=1."""
    xs = gaussian_filter1d(x, sig, axis=1)
    w = int(win * fs)
    xs = minimum_filter1d(xs, w, axis=1)
    return maximum_filter1d(xs, w, axis=1)


def _acorr(x, maxlag):
    """normalised autocorrelation along axis=1; x already mean-subtracted."""
    n = x.shape[1]
    nfft = 1 << int(np.ceil(np.log2(2 * n)))
    Fx = np.fft.rfft(x, nfft, axis=1)
    ac = np.fft.irfft(Fx * np.conj(Fx), nfft, axis=1)[:, :maxlag + 1]
    ac /= (ac[:, :1] + 1e-12)
    return ac


def seg_features(F, Fn, fs, neucoeff=0.7):
    """Trace features for one contiguous recording segment."""
    out, names = [], []

    def add(v, n):
        out.append(np.asarray(v, np.float64)); names.append(n)

    Fc = F - neucoeff * Fn
    F0 = np.maximum(_maximin(F, fs), 1.0)      # raw-F baseline: strictly positive scale
    Fc0 = _maximin(Fc, fs)
    dff = (Fc - Fc0) / F0

    med = np.median(dff, axis=1, keepdims=True)
    mad = 1.4826 * np.median(np.abs(dff - med), axis=1, keepdims=True) + 1e-9
    sd = dff.std(axis=1, keepdims=True) + 1e-9

    add(sskew(dff, axis=1), "t_skew_dff")
    add(skurt(dff, axis=1), "t_kurt_dff")
    for s_s in (0.25, 1.0, 3.0):
        sm = gaussian_filter1d(dff, s_s * fs, axis=1)
        add(sskew(sm, axis=1), f"t_skew_sm{s_s:g}")
        add(sm.std(axis=1) / sd[:, 0], f"t_sdratio_sm{s_s:g}")
    add(sd[:, 0], "t_std_dff")
    add(mad[:, 0], "t_mad_dff")
    add(sd[:, 0] / mad[:, 0], "t_std_over_mad")

    z = (dff - med) / mad
    add((z > 3).mean(axis=1), "t_frac_above3")
    add((z > 6).mean(axis=1), "t_frac_above6")
    add(np.percentile(z, 99.9, axis=1), "t_z999")
    add(z.max(axis=1), "t_zmax")

    above = z > 4
    edges = (above[:, 1:] & ~above[:, :-1]).sum(axis=1)
    add(edges / (dff.shape[1] / fs / 60.), "t_transients_per_min")
    add(above.sum(axis=1) / np.maximum(edges, 1) / fs, "t_transient_dur_s")

    dn = np.median(np.abs(np.diff(dff, axis=1)), axis=1) * 1.4826 / np.sqrt(2) + 1e-9
    add(dn, "t_noise")
    add(sd[:, 0] / dn, "t_snr_time")
    add(mad[:, 0] / dn, "t_mad_over_noise")

    xm = dff - dff.mean(axis=1, keepdims=True)
    ml = int(8 * fs)
    ac = _acorr(xm, ml)
    for lag_s in (0.25, 0.5, 1., 2., 4., 8.):
        add(ac[:, int(lag_s * fs)], f"t_ac{lag_s:g}s")
    below = ac < 0.5
    idx = np.where(below.any(axis=1), below.argmax(axis=1), ml)
    add(idx / fs, "t_ac_half_s")

    def rowcorr(a, b):
        a = a - a.mean(axis=1, keepdims=True); b = b - b.mean(axis=1, keepdims=True)
        return (a * b).sum(axis=1) / (np.sqrt((a * a).sum(axis=1) * (b * b).sum(axis=1)) + 1e-12)

    add(rowcorr(F, Fn), "t_corr_F_Fneu")
    add(rowcorr(Fc, Fn), "t_corr_Fc_Fneu")
    add(np.median(F, axis=1) / (np.median(Fn, axis=1) + 1e-9), "t_F_over_Fneu")
    add((np.median(F, axis=1) - np.median(Fn, axis=1)) / (np.std(Fn, axis=1) + 1e-9), "t_contrast_z")
    dffn = (Fn - _maximin(Fn, fs)) / np.maximum(_maximin(Fn, fs), 1.)
    add(sskew(dffn, axis=1), "t_skew_neu")
    add(sskew(dff, axis=1) - sskew(dffn, axis=1), "t_skew_excess_over_neu")

    n = dff.shape[1]
    P = np.abs(np.fft.rfft(xm, axis=1)) ** 2
    fr = np.fft.rfftfreq(n, 1 / fs)
    tot = P.sum(axis=1) + 1e-12
    add(P[:, fr < 0.5].sum(axis=1) / tot, "t_lfpow_0p5")
    add(P[:, (fr >= 0.5) & (fr < 2)].sum(axis=1) / tot, "t_pow_0p5_2")
    add(P[:, fr >= 2].sum(axis=1) / tot, "t_hfpow_2")
    return np.array(out).T, names


def trace_features(D, verbose=True):
    """Median and IQR of the per-segment trace features across recording segments."""
    ops = np.load(os.path.join(D, "ops.npy"), allow_pickle=True).item()
    fs, nc = float(ops["fs"]), _neucoeff(ops)
    Fm = np.load(os.path.join(D, "F.npy"), mmap_mode="r")
    Fnm = np.load(os.path.join(D, "Fneu.npy"), mmap_mode="r")
    bounds = np.cumsum(np.concatenate([[0], np.asarray(ops["frames_per_folder"]).ravel()]))
    if bounds[-1] != Fm.shape[1]:
        bounds = np.array([0, Fm.shape[1]])
    segs, names = [], None
    for i in range(len(bounds) - 1):
        a, b = int(bounds[i]), int(bounds[i + 1])
        if b - a < int(120 * fs):
            continue
        S, names = seg_features(np.asarray(Fm[:, a:b], np.float32),
                                np.asarray(Fnm[:, a:b], np.float32), fs, nc)
        segs.append(S)
        if verbose:
            print(f"    segment {i}  frames {a}:{b}", flush=True)
    if not segs:
        raise RuntimeError(f"{D}: no recording segment long enough for trace features")
    A = np.stack(segs)
    X = np.concatenate([np.nanmedian(A, axis=0),
                        np.nanpercentile(A, 75, axis=0) - np.nanpercentile(A, 25, axis=0)], axis=1)
    return X, names + [n + "_iqr" for n in names]


def _norm_img(I):
    I = np.asarray(I, np.float64)
    lo, hi = np.percentile(I, 1), np.percentile(I, 99)
    return (I - lo) / max(hi - lo, 1e-9)


def image_features(D):
    """Per-ROI contrast against the local surround in each summary image."""
    ops = np.load(os.path.join(D, "ops.npy"), allow_pickle=True).item()
    stat = np.load(os.path.join(D, "stat.npy"), allow_pickle=True)
    Ly, Lx = ops["Ly"], ops["Lx"]
    imgs = {k: _norm_img(ops[k]) for k in ("meanImg", "meanImg_crop", "max_proj", "Vcorr") if k in ops}

    occ = np.zeros((Ly, Lx), bool)
    for s in stat:
        occ[s["ypix"], s["xpix"]] = True

    rows, names = [], None
    yy, xx = np.mgrid[0:Ly, 0:Lx]
    for s in stat:
        f, n = [], []
        yp, xp = np.asarray(s["ypix"]), np.asarray(s["xpix"])
        lam = np.asarray(s["lam"], np.float64); w = lam / max(lam.sum(), 1e-12)
        cy, cx = yp.mean(), xp.mean()
        rad = max(float(s["radius"]), 3.0)
        y0, y1 = int(max(0, cy - 3 * rad)), int(min(Ly, cy + 3 * rad + 1))
        x0, x1 = int(max(0, cx - 3 * rad)), int(min(Lx, cx + 3 * rad + 1))
        sy, sx = yy[y0:y1, x0:x1], xx[y0:y1, x0:x1]
        rr = np.sqrt((sy - cy) ** 2 + (sx - cx) ** 2)
        ann = (rr > 1.3 * rad) & (rr < 3 * rad) & (~occ[y0:y1, x0:x1])
        if ann.sum() < 20:
            ann = (rr > 1.3 * rad) & (rr < 3 * rad)
        for key, I in imgs.items():
            v = I[yp, xp]
            sur = I[y0:y1, x0:x1][ann]
            smed = np.median(sur) if sur.size else 0.0
            ssd = 1.4826 * np.median(np.abs(sur - smed)) + 1e-6 if sur.size else 1.0
            f += [float((w * v).sum()), float(v.mean()), float(v.max()),
                  float(((w * v).sum() - smed) / ssd), float(v.max() - smed) / ssd,
                  float(np.corrcoef(lam, v)[0, 1]) if v.std() > 0 and lam.std() > 0 else 0.0,
                  float(smed)]
            n += [f"i_{key}_wmean", f"i_{key}_mean", f"i_{key}_max",
                  f"i_{key}_contrast", f"i_{key}_peakcontrast",
                  f"i_{key}_lamcorr", f"i_{key}_surround"]
        rows.append(f); names = n
    X = np.array(rows)
    X[~np.isfinite(X)] = np.nan
    return X, names


def extract(D, verbose=True):
    """Full 128-feature table for one plane directory."""
    if verbose:
        print(f"  shape features ...", flush=True)
    Xs, ns = stat_features(D)
    if verbose:
        print(f"  image features ...", flush=True)
    Xi, ni = image_features(D)
    if verbose:
        print(f"  trace features ...", flush=True)
    Xt, nt = trace_features(D, verbose=verbose)
    return np.concatenate([Xs, Xt, Xi], axis=1), ns + nt + ni


def features_for(D, cache=True, refresh=False, verbose=True):
    """Extract, or reuse a cached table if it is newer than stat.npy."""
    cpath = os.path.join(D, CACHE_NAME)
    spath = os.path.join(D, "stat.npy")
    if cache and not refresh and os.path.exists(cpath):
        try:
            d = np.load(cpath, allow_pickle=True)
            fresh = os.path.getmtime(cpath) >= os.path.getmtime(spath)
            n_ok = len(d["X"]) == len(np.load(spath, allow_pickle=True))
            if fresh and n_ok and int(d.get("version", 0)) == FEATURE_VERSION:
                if verbose:
                    print(f"  using cached features {cpath}")
                return np.asarray(d["X"], float), [str(v) for v in d["names"]]
            if verbose:
                print("  cached features are stale, re-extracting")
        except Exception as e:                       # noqa: BLE001 - cache is advisory
            if verbose:
                print(f"  ignoring unreadable cache ({e})")
    t0 = time.time()
    X, names = extract(D, verbose=verbose)
    if verbose:
        print(f"  extracted {X.shape[0]} ROIs x {X.shape[1]} features in {time.time()-t0:.0f}s")
    if cache:
        try:
            np.savez(cpath, X=X, names=np.array(names), version=FEATURE_VERSION)
            if verbose:
                print(f"  cached to {cpath}")
        except OSError as e:
            print(f"  could not write cache ({e}); continuing", file=sys.stderr)
    return X, names


# ---------------------------------------------------------------------------
# feature tiers
# ---------------------------------------------------------------------------

# Features carrying a session's absolute scale or a position in the FOV. Excluding
# them costs nothing within a mouse and is what makes the model port across mice.
ABSOLUTE = re.compile(r"^(npix$|npix_soma|lam_sum|lam_max|lam_peakiness|lam_entropy|lam_radius$"
                      r"|radius$|mrs$|mrs0$|std$|snr$|footprint|edge_dist"
                      r"|t_std_dff|t_mad_dff|t_noise|t_F_over_Fneu|t_contrast_z"
                      r"|i_.*_(mean|wmean|max|surround)$)")

# Columns that record how a session was curated rather than anything about the ROI.
# motion_corr is derived by the GUI at load time and written into stat.npy on its
# first save (a merge) for every ROI it loaded; ROIs a merge creates never get the
# key, so they read as NaN here. 85% of those are cells, so the column flags "a
# human merged this", and a session the GUI never saved is NaN throughout.
# (In collated sessions the saved value is 0.0 anyway: they have no offsets.) Still
# extracted, so the model file and every cached feature table stay valid.
LEAKS = {"motion_corr"}


def relative_columns(names):
    return [i for i, n in enumerate(names) if not ABSOLUTE.match(n) and n not in LEAKS]


def labels_of(D):
    """cellstate.npy -> 1 cell / 0 not-cell / -1 unsorted."""
    cs = np.load(os.path.join(D, "cellstate.npy"))
    y = np.full(len(cs), -1, np.int8)
    y[cs == 1] = 1
    y[cs == 2] = 0
    return y


# ---------------------------------------------------------------------------
# model
# ---------------------------------------------------------------------------

def make_clf(seed=0):
    from sklearn.ensemble import HistGradientBoostingClassifier
    return HistGradientBoostingClassifier(max_iter=300, learning_rate=0.08, max_leaf_nodes=15,
                                          l2_regularization=1.0, early_stopping=True,
                                          n_iter_no_change=25, random_state=seed)


def load_model(path=DEFAULT_MODEL):
    if not os.path.exists(path):
        raise SystemExit(f"no model at {path}\n"
                         f"build one with:  python {os.path.relpath(__file__)} train <curated plane0> ...")
    d = np.load(path, allow_pickle=True)
    return {"X": np.asarray(d["X"], float), "y": np.asarray(d["y"], int),
            "names": [str(v) for v in d["names"]], "sources": [str(v) for v in d["sources"]],
            "groups": np.asarray(d["groups"], int) if "groups" in d.files else None,
            "created": str(d["created"]), "version": int(d["version"])}


def model_groups(model):
    """Which source session each training row came from.

    Stored in the model file since 2026-08-26. Older files predate it, so fall back
    to recounting the labelled ROIs in each source directory -- which needs the data
    to be reachable. Any `train` or `add` writes the array and removes the need.
    """
    if model["groups"] is not None:
        return model["groups"]
    sizes = []
    for D in model["sources"]:
        if not os.path.exists(os.path.join(D, "cellstate.npy")):
            raise SystemExit(f"this model file predates stored group labels, and {D}\n"
                             "is not reachable to recount it. Re-run `train` over the "
                             "sources to write the groups in.")
        sizes.append(int((labels_of(D) >= 0).sum()))
    if sum(sizes) != len(model["y"]):
        raise SystemExit(f"cannot reconstruct session boundaries: sources now hold "
                         f"{sum(sizes)} labelled ROIs but the model holds {len(model['y'])}. "
                         "Re-run `train` over the sources.")
    return np.repeat(np.arange(len(sizes)), sizes)


def save_model(path, X, y, names, sources, groups):
    np.savez(path, X=X, y=y, names=np.array(names), sources=np.array(sources),
             groups=np.asarray(groups, int),
             created=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
             version=FEATURE_VERSION)


def fit(model, seed=0):
    """Refit the estimator from the stored training table. ~1 s."""
    cols = relative_columns(model["names"])
    clf = make_clf(seed)
    clf.fit(model["X"][:, cols], model["y"])
    return clf, cols


def predict(model, X, names, seed=0):
    if names != model["names"]:
        raise SystemExit("feature-order mismatch between this plane and the model; "
                         "re-extract with --refresh")
    clf, cols = fit(model, seed)
    return clf.predict_proba(X[:, cols])[:, 1]


def describe(model):
    n_cell = int((model["y"] == 1).sum())
    print(f"model: {len(model['y'])} labelled ROIs, {n_cell} cells ({n_cell/len(model['y']):.1%}), "
          f"{len(relative_columns(model['names']))} of {len(model['names'])} features used")
    print(f"  built {model['created']} from:")
    g = model["groups"]
    for i, s in enumerate(model["sources"]):
        if g is None:
            print(f"    {s}")
        else:
            m = g == i
            print(f"    {s}  ({int(m.sum())} ROIs, {int((model['y'][m] == 1).sum())} cells)")


# ---------------------------------------------------------------------------
# reporting helpers
# ---------------------------------------------------------------------------

def band_summary(p, lo=0.05, hi=0.90):
    n = len(p)
    a, b = int((p <= lo).sum()), int((p > hi).sum())
    mid = n - a - b
    print(f"  auto-reject  p <= {lo:.2f} : {a:5d} ({a/n:5.1%})")
    print(f"  needs review             : {mid:5d} ({mid/n:5.1%})")
    print(f"  auto-accept  p >  {hi:.2f} : {b:5d} ({b/n:5.1%})")
    print(f"  provisional cells (p>0.5): {int((p>0.5).sum()):5d} ({(p>0.5).mean():5.1%})")


def workload(y, p, recall=0.95):
    o = np.argsort(-p)
    cum = np.cumsum(y[o])
    return int(np.searchsorted(cum, np.ceil(recall * y.sum()))) + 1


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------

def cmd_extract(a):
    X, names = features_for(a.plane, cache=not a.no_cache, refresh=a.refresh)
    if a.out:
        np.savez(a.out, X=X, names=np.array(names), version=FEATURE_VERSION)
        print(f"wrote {a.out}  {X.shape}")


def cmd_train(a):
    Xs, ys, srcs, names = [], [], [], None
    for D in a.planes:
        print(f"{D}")
        if not os.path.exists(os.path.join(D, "cellstate.npy")):
            raise SystemExit(f"  {D} has no cellstate.npy -- it is not curated, so it cannot train")
        X, nm = features_for(D, cache=not a.no_cache, refresh=a.refresh)
        if names is None:
            names = nm
        elif nm != names:
            raise SystemExit(f"  {D}: feature names differ from the first session")
        y = labels_of(D)
        if len(y) != len(X):
            raise SystemExit(f"  {D}: cellstate has {len(y)} rows, stat.npy has {len(X)}")
        m = y >= 0
        print(f"  {int(m.sum())} labelled ROIs, {int((y == 1).sum())} cells")
        Xs.append(X[m]); ys.append(y[m].astype(int)); srcs.append(D)
    X = np.vstack(Xs); y = np.concatenate(ys)
    groups = np.repeat(np.arange(len(ys)), [len(v) for v in ys])
    save_model(a.out, X, y, names, srcs, groups)
    print(f"\nwrote {a.out}")
    describe(load_model(a.out))
    if len(srcs) > 1:
        _loso(Xs, ys, srcs, names)


def _label(D):
    """<mouse>/<session> from a .../<mouse>/<session>/suite2p/plane0 path."""
    parts = [q for q in os.path.normpath(D).split(os.sep) if q]
    return "/".join(parts[-4:-2]) if len(parts) >= 4 else D


def _loso(Xs, ys, srcs, names):
    """Leave-one-session-out check, printed after training on 2+ sessions."""
    from sklearn.metrics import average_precision_score, roc_auc_score
    cols = relative_columns(names)
    print("\nleave-one-session-out check:")
    for i, src in enumerate(srcs):
        tr = [j for j in range(len(srcs)) if j != i]
        clf = make_clf(0)
        clf.fit(np.vstack([Xs[j] for j in tr])[:, cols], np.concatenate([ys[j] for j in tr]))
        p = clf.predict_proba(Xs[i][:, cols])[:, 1]
        print(f"  held out {_label(src)}: "
              f"AUC {roc_auc_score(ys[i], p):.4f}  AP {average_precision_score(ys[i], p):.4f}  "
              f"review@95% {workload(ys[i], p)}/{len(ys[i])}")


def cmd_add(a):
    model = load_model(a.model)
    D = a.plane
    if D in model["sources"] and not a.force:
        raise SystemExit(f"{D} is already in the model; pass --force to add it again")
    if not os.path.exists(os.path.join(D, "cellstate.npy")):
        raise SystemExit(f"{D} has no cellstate.npy -- it is not curated")
    X, names = features_for(D, cache=not a.no_cache, refresh=a.refresh)
    if names != model["names"]:
        raise SystemExit("feature-order mismatch; rebuild the model with `train` instead")
    y = labels_of(D)
    m = y >= 0
    print(f"adding {int(m.sum())} labelled ROIs ({int((y == 1).sum())} cells)")
    if not a.dry_run:
        shutil.copy(a.model, a.model + ".prev")
        g = model_groups(model)
        save_model(a.model, np.vstack([model["X"], X[m]]),
                   np.concatenate([model["y"], y[m].astype(int)]),
                   names, model["sources"] + [D],
                   np.concatenate([g, np.full(int(m.sum()), len(model["sources"]))]))
        print(f"updated {a.model}  (previous kept at {a.model}.prev)")
        describe(load_model(a.model))
    else:
        print("dry run: model not written")


def cmd_score(a):
    from sklearn.metrics import average_precision_score, roc_auc_score
    model = load_model(a.model)
    D = a.plane
    if not os.path.exists(os.path.join(D, "cellstate.npy")):
        raise SystemExit(f"{D} has no cellstate.npy -- nothing to score against")
    if D in model["sources"]:
        print("WARNING: this session is part of the model's training set; "
              "the numbers below are optimistic, not a held-out estimate.\n")
    X, names = features_for(D, cache=not a.no_cache, refresh=a.refresh)
    p = predict(model, X, names)
    y = labels_of(D)
    m = y >= 0
    yy, pp = y[m].astype(int), p[m]
    print(f"\n{int(m.sum())} labelled ROIs, {int(yy.sum())} cells ({yy.mean():.1%})")
    print(f"  AUC {roc_auc_score(yy, pp):.4f}   AP {average_precision_score(yy, pp):.4f}")
    print(f"  review to 95% recall: {workload(yy, pp)}/{len(yy)}")
    lo = pp <= a.low
    hi = pp > a.high
    print(f"  auto-reject p<={a.low:.2f}: {int(lo.sum())} ROIs, {int((lo & (yy == 1)).sum())} true cells lost")
    print(f"  auto-accept p> {a.high:.2f}: {int(hi.sum())} ROIs, {int((hi & (yy == 0)).sum())} junk admitted")
    stock = os.path.join(D, BACKUP_NAME)
    if os.path.exists(stock):
        s = np.load(stock)
        if len(s) == len(y):
            print(f"  (stock classifier on the same labels: AUC {roc_auc_score(yy, s[m, 1]):.4f}  "
                  f"AP {average_precision_score(yy, s[m, 1]):.4f})")


def cmd_apply(a):
    model = load_model(a.model)
    D = a.plane
    describe(model)
    if D in model["sources"]:
        print("\nWARNING: this session is in the model's own training set. Scoring it with a "
              "model that memorised its labels is not a fair ranking for fresh curation.")
        if not a.force:
            raise SystemExit("refusing; pass --force if that is what you want")
    print()
    X, names = features_for(D, cache=not a.no_cache, refresh=a.refresh)
    stat = np.load(os.path.join(D, "stat.npy"), allow_pickle=True)
    isc_path = os.path.join(D, "iscell.npy")
    isc = np.load(isc_path)
    if not (len(stat) == len(isc) == len(X)):
        raise SystemExit(f"row-count mismatch: stat {len(stat)}, iscell {len(isc)}, features {len(X)}")

    p = predict(model, X, names)
    print(f"\nscored {len(p)} ROIs")
    band_summary(p, a.low, a.high)
    print(f"  current iscell.npy col 0: {int(isc[:,0].sum())} cells ({isc[:,0].mean():.1%})")

    cs_path = os.path.join(D, "cellstate.npy")
    has_cs = os.path.exists(cs_path)
    if has_cs and not (a.reset_curation or a.keep_curation):
        raise SystemExit(
            f"\n{cs_path} exists -- this session has been curated.\n"
            "  --keep-curation   keep it (curated ROIs stay as they are in the GUI)\n"
            "  --reset-curation  move it aside so every ROI starts unsorted")

    if a.dry_run:
        print("\ndry run: nothing written")
        return

    backup = os.path.join(D, BACKUP_NAME)
    if not os.path.exists(backup):
        shutil.copy(isc_path, backup)
        print(f"\nkept the pre-model probabilities at {backup}")
    else:
        print(f"\n{backup} already exists; leaving it as the original baseline")

    out = np.stack([(p > a.threshold).astype(np.float64), p.astype(np.float64)], axis=1)
    np.save(isc_path, out)
    print(f"wrote {isc_path}")

    if has_cs and a.reset_curation:
        aside = cs_path + ".prev"
        shutil.move(cs_path, aside)
        print(f"moved {cs_path} -> {aside}; all ROIs now start unsorted")

    print("\nOpen the plane in the suite2p GUI; the bulk-sort panel thresholds column 1.")
    print(f"Suggested bands: auto-reject p<={a.low:.2f}, auto-accept p>{a.high:.2f}, "
          "review the rest.")


def _subsets(pool, k, cap, rng):
    """All k-subsets of pool, or `cap` of them sampled without replacement."""
    from itertools import combinations
    all_ = list(combinations(pool, k))
    if len(all_) <= cap:
        return all_
    idx = rng.choice(len(all_), cap, replace=False)
    return [all_[i] for i in sorted(idx)]


def cmd_curve(a):
    """Is the model still getting better as sessions are added?

    For every held-out session, train on k of the others for k = 1 .. n-1 and average
    over the subsets of that size. Reading down a column is the usual leave-one-out
    check; reading across a row is what an extra session actually buys.
    """
    from sklearn.metrics import average_precision_score, roc_auc_score
    model = load_model(a.model)
    g = model_groups(model)
    srcs = model["sources"]
    n = len(srcs)
    if n < 3:
        raise SystemExit(f"only {n} session(s) in the model; a curve needs at least 3")
    cols = relative_columns(model["names"])
    Xs = [model["X"][g == i][:, cols] for i in range(n)]
    ys = [model["y"][g == i] for i in range(n)]
    labs = [_label(s) for s in srcs]
    rng = np.random.default_rng(0)

    ap = np.zeros((n, n - 1)); auc = np.zeros((n, n - 1)); rev = np.zeros((n, n - 1))
    spread = np.zeros((n, n - 1, 2))
    for i in range(n):
        others = [j for j in range(n) if j != i]
        for ki, k in enumerate(range(1, n)):
            va, vu, vr = [], [], []
            for tr in _subsets(others, k, a.max_subsets, rng):
                clf = make_clf(0)
                clf.fit(np.vstack([Xs[j] for j in tr]), np.concatenate([ys[j] for j in tr]))
                p = clf.predict_proba(Xs[i])[:, 1]
                va.append(average_precision_score(ys[i], p))
                vu.append(roc_auc_score(ys[i], p))
                vr.append(workload(ys[i], p))
            ap[i, ki], auc[i, ki], rev[i, ki] = np.mean(va), np.mean(vu), np.mean(vr)
            spread[i, ki] = (min(va), max(va))
        print(f"  {labs[i]} done", flush=True)

    w = max(len(l) for l in labs)
    hdr = "  ".join(f"k={k}".rjust(7) for k in range(1, n))
    print(f"\nlearning curve over {n} sessions -- each row is held out, "
          f"each column is how many\nof the remaining sessions it was trained on "
          f"(mean over all subsets of that size).\n")
    for title, M, fmt in (("average precision", ap, "{:7.4f}"),
                          ("AUC", auc, "{:7.4f}"),
                          ("ROIs to review for 95% recall", rev, "{:7.0f}")):
        print(f"{title}:")
        print(f"  {'held out'.ljust(w)}  {hdr}")
        for i in range(n):
            print(f"  {labs[i].ljust(w)}  " + "  ".join(fmt.format(v) for v in M[i]))
        print(f"  {'mean'.ljust(w)}  " + "  ".join(fmt.format(v) for v in M.mean(axis=0)))
        print()

    d_ap = ap.mean(axis=0)[-1] - ap.mean(axis=0)[-2]
    d_rev = rev.mean(axis=0)[-1] - rev.mean(axis=0)[-2]
    print(f"last step ({n-2} -> {n-1} training sessions): mean AP {d_ap:+.4f}, "
          f"mean review workload {d_rev:+.0f} ROIs")
    print("still improving" if d_ap > 0.002 else
          "flat -- extra sessions are no longer buying accuracy")

    if a.plot:
        _plot_curve(a.plot, labs, ap, rev, [len(v) for v in ys], spread)
        print(f"\nwrote {a.plot}")


def _plot_curve(path, labs, ap, rev, nroi, spread):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ks = np.arange(1, ap.shape[1] + 1)
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    for ax, M, ttl, yl in ((axes[0], ap, "average precision", "AP (held-out session)"),
                           (axes[1], rev / np.array(nroi)[:, None] * 100,
                            "review workload", "ROIs to review for 95% recall (%)")):
        for i, l in enumerate(labs):
            ax.plot(ks, M[i], "o-", lw=1, ms=4, alpha=0.55, label=l)
        ax.plot(ks, M.mean(axis=0), "o-", color="k", lw=2.4, ms=6, label="mean")
        ax.set_xticks(ks); ax.set_xlabel("training sessions"); ax.set_ylabel(yl)
        ax.set_title(ttl); ax.grid(alpha=0.25)
    axes[0].fill_between(ks, spread[:, :, 0].mean(axis=0), spread[:, :, 1].mean(axis=0),
                         color="k", alpha=0.08, lw=0)
    axes[1].legend(fontsize=7, loc="upper right")
    fig.suptitle("roiclf: held-out performance vs. number of training sessions", y=1.0)
    fig.tight_layout()
    fig.savefig(path, dpi=150, bbox_inches="tight")


def cmd_info(a):
    describe(load_model(a.model))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="See the module docstring for the full workflow.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, with_model=True):
        p.add_argument("--no-cache", action="store_true", help="do not read or write roiclf_features.npz")
        p.add_argument("--refresh", action="store_true", help="ignore any cached features and re-extract")
        if with_model:
            p.add_argument("--model", default=DEFAULT_MODEL, help=f"model file (default {DEFAULT_MODEL})")

    p = sub.add_parser("apply", help="score a plane and write iscell.npy")
    p.add_argument("plane"); common(p)
    p.add_argument("--dry-run", action="store_true", help="report what would happen, write nothing")
    p.add_argument("--threshold", type=float, default=0.5, help="iscell column 0 cutoff (default 0.5)")
    p.add_argument("--low", type=float, default=0.05, help="suggested auto-reject band (default 0.05)")
    p.add_argument("--high", type=float, default=0.90, help="suggested auto-accept band (default 0.90)")
    p.add_argument("--reset-curation", action="store_true", help="move cellstate.npy aside")
    p.add_argument("--keep-curation", action="store_true", help="leave cellstate.npy in place")
    p.add_argument("--force", action="store_true", help="allow scoring a session the model trained on")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("score", help="evaluate the model against a curated session")
    p.add_argument("plane"); common(p)
    p.add_argument("--low", type=float, default=0.05)
    p.add_argument("--high", type=float, default=0.90)
    p.set_defaults(func=cmd_score)

    p = sub.add_parser("train", help="build a model from curated sessions")
    p.add_argument("planes", nargs="+"); common(p, with_model=False)
    p.add_argument("-o", "--out", default=DEFAULT_MODEL)
    p.set_defaults(func=cmd_train)

    p = sub.add_parser("add", help="fold a newly curated session into the model")
    p.add_argument("plane"); common(p)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--force", action="store_true", help="add even if already present")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("extract", help="extract and cache features only")
    p.add_argument("plane"); common(p, with_model=False)
    p.add_argument("-o", "--out", help="also write the table here")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("curve", help="held-out performance vs. number of training sessions")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--plot", nargs="?", const="roiclf_curve.png", default=None,
                   metavar="PNG", help="also write a plot (default roiclf_curve.png)")
    p.add_argument("--max-subsets", type=int, default=8,
                   help="cap on training subsets averaged per cell (default 8)")
    p.set_defaults(func=cmd_curve)

    p = sub.add_parser("info", help="describe the model file")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.set_defaults(func=cmd_info)

    a = ap.parse_args(argv)
    a.func(a)


if __name__ == "__main__":
    main()
