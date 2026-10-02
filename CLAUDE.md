# suite2p-gui — GUI development fork

Fork of [MouseLand/suite2p](https://github.com/MouseLand/suite2p) for custom GUI work.
Forked from upstream `main` at tag **v1.1.0** (`90be895`).

## Environment

Always use the `s2p-dev` conda env. It is a clone of the verified-working `suite2p`
env with this repo editable-installed over it.

```bash
conda activate s2p-dev
```

| | |
|---|---|
| Python | 3.11.15 |
| suite2p | 1.1.0 (editable, this repo) |
| Qt | via **qtpy** — resolves to PyQt5 5.15.11 (PyQt6 6.9.1 also present) |
| pyqtgraph | 0.14.0 |
| numpy | 2.4.6 |
| torch | 2.12.1+cu126 |

Launch the GUI with `suite2p`, or `python -m suite2p`.

**Never** modify the `suite2p` conda env — it is the user's working install for real
analysis. Same for `suite2p-v13`, `suite2p-v14`, `suite2p-v14-cellpose3`, and
`suite2p-v14-guitesting`; all are load-bearing references, not scratch space.

## Qt binding

suite2p 1.1.0 imports Qt through `qtpy`, **not** PyQt6 directly. Write
`from qtpy import QtWidgets` / `from qtpy.QtCore import ...`. Do not introduce
direct `PyQt5.*` or `PyQt6.*` imports — they break binding-agnosticism and will
differ from upstream style.

This matters when porting: the 0.14 fork (see below) uses direct PyQt6 imports,
so every ported file needs its imports rewritten.

## Prior work being ported from

The earlier GUI work lives in a **separate repo on suite2p 0.14.4**:
`~/Documents/GitHub/AJ-Suite2p` (GitHub: `neurochatter/AJ-Suite2p`).

That repo is reference material — read from it, do not modify it. Its history is
unrelated to upstream's, which is why this fresh fork exists. Files there ending in
`(copy).py` or ` copy.py` are backups of the *original* upstream version; the
modified versions are the normally-named files.

Changes there that are candidates for porting (diff vs upstream `v0.14.4`):

| File | Scale |
|---|---|
| `suite2p/gui/gui2p_left_and_right_ignore_cell_type.py` | +747 (new file) |
| `suite2p/detection/denoise.py` | +103 |
| `suite2p/gui/gui2p.py` | +59 |
| `suite2p/gui/traces.py` | +34 |
| `suite2p/detection/sparsedetect.py` | +24 |
| `suite2p/gui/reggui.py` | +9 |
| `suite2p/gui/io.py` | +8 |

Porting is **not** a mechanical copy. These changes are to be re-scoped and
restructured against the 1.1.0 architecture and the project's design goals before
being applied.

## Git conventions

Remotes:

- `upstream` → `MouseLand/suite2p` (fetch only; push is deliberately disabled).
- `origin` → the fork, `neurochatter/suite2p-gui`.

Three-tier branch model:

| Branch | Role |
|---|---|
| `main` | **Pure mirror of upstream.** Never commit here. Only ever fast-forwarded from `upstream/main`. |
| `dev` | Our baseline: `CLAUDE.md`, `dev/`, and merged GUI work. Branched off `main`. |
| `feat/*` | One branch per change, off `dev`, merged back into `dev`. |

Syncing with upstream:

```bash
git checkout main && git fetch upstream && git merge --ff-only upstream/main
git checkout dev  && git merge main          # resolve conflicts here, never on main
```

Keeping `main` pristine means `git diff main..dev` is always exactly "everything we
changed" — which is the diff to reason about when porting or debugging.

Keep that diff as small as the change allows; every extra modified line is a future
merge conflict.

## Worktrees

Background jobs and parallel sessions work in a worktree under `.claude/worktrees/`.
The user tests in the **main checkout** (`~/Documents/GitHub/suite2p-gui`) and never
in the worktree, so the branch has to be handed back cleanly. These five steps are
mandatory and none of them is optional.

**Run steps 1–2 the moment `EnterWorktree` returns, before making a single edit:**

1. `git reset --hard dev` — `EnterWorktree` branches off `origin/main`, but feature
   branches here come off `dev`.
2. `git branch -m feat/<topic>` — rename the auto-generated `worktree-*` branch.
   Do it now, while you are already thinking about the branch. Renaming is not a
   push-time concern and cannot be deferred to one.

**Run steps 3–5 after the final commit, as part of finishing the job:**

3. `git push -u origin feat/<topic>`.
4. `git checkout --detach`. A branch can be checked out in only one worktree at a
   time, so an attached worktree blocks the user from checking that branch out in
   the main checkout. Detaching releases the ref and leaves the worktree intact.
5. Hand over exactly two commands, nothing more:
   `git checkout feat/<topic>` to test, then
   `git checkout dev && git merge feat/<topic>` once it passes.

A job that ends with the worktree still attached has not finished, no matter how
complete the code is. Pushing does not detach, and a green push is not the signal
that the handoff is done — step 4 is.

Do not substitute `git push origin HEAD:feat/<topic>` for step 2. A refspec puts the
right name on the *remote* while the local branch stays `worktree-*`, so everything
looks delivered while the user still has no local branch to check out and the stray
ref is still pinned by the worktree.

Never remove or unlock a worktree, and never ask the user to. Removing one to free
its branch deletes the working directory of the session that is running in it.

### Testing code that lives in a worktree

`s2p-dev` has the **main checkout** editable-installed, so a bare `import suite2p`
resolves to the main checkout even when the cwd is the worktree — you will silently
test the wrong tree. Put the worktree first and assert that it took:

```python
sys.path.insert(0, "<worktree>")   # or run with PYTHONPATH=<worktree>
import suite2p
assert "worktrees" in suite2p.__file__
```

The assert is the point; without it a passing test proves nothing about your changes.
This is for your own verification only — never tell the user to `cd` into the
worktree or set `PYTHONPATH` to test.

## Reproducing the environment

`dev/environment.yml` (conda, no builds) and `dev/requirements-lock.txt` (exact pip
pins) are snapshots of a known-good `s2p-dev`. To rebuild from scratch:

```bash
conda env create -f dev/environment.yml
conda activate s2p-dev
pip install -e . --no-deps --no-build-isolation
```

`--no-deps` is deliberate: it stops pip re-resolving the working torch/cellpose
stack. `setuptools_scm` must be present or the version falls back to `0.0.0`.

If `import suite2p` ever yields `__file__ = None`, a stale `site-packages/suite2p/`
directory (left by an uninstall that skipped numba `.nbc` caches) is shadowing the
editable finder as a namespace package. Delete that directory and reinstall.

## ROI classifier

`dev/roiclf.py` scores ROIs with a cross-mouse model trained on hand-curated
sessions, and writes the probabilities into `iscell.npy` column 1 (the GUI's
bulk-sort panel thresholds that column). It beats the stock three-feature
classifier substantially: leave-one-session-out AP 0.921 vs 0.62, and the review
needed to recover 95% of true cells drops from ~670 ROIs to ~252.

```bash
python dev/roiclf.py apply <plane0>            # score and write (--dry-run first)
python dev/roiclf.py score <curated plane0>    # check it against cellstate.npy
python dev/roiclf.py add   <curated plane0>    # fold a new session in and refit
python dev/roiclf.py curve --plot              # held-out AP vs. training-set size
python dev/roiclf.py info                      # what the model was built from
```

`dev/roiclf_model.npz` holds the training feature table and labels rather than a
pickled estimator — the model refits on load in about a second, which keeps it
immune to scikit-learn version drift. Feature extraction takes 8–12 min per
session and caches to `roiclf_features.npz` beside the data.

`apply` keeps the pre-model probabilities at `iscell.stock.npy` (once, so the
original is never overwritten), refuses to score a session the model trained on,
and refuses to run on a curated session unless told what to do with
`cellstate.npy`.

Trained on four hand-sorted sessions: `757460_ms1/2/3` and `755774_ms4`, all
`collated_aligned` (ms2 is `collated_aligned_newclf`). Still improving with each
one added — `curve` is the check.

Research pipeline and evaluation live in `scratch/clf/` (git-ignored).

## Scratch

`scratch/` at the repo root is git-ignored. Put test data, exploratory notebooks,
and throwaway scripts there rather than in the package tree.
