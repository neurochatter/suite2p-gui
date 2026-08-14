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

## Scratch

`scratch/` at the repo root is git-ignored. Put test data, exploratory notebooks,
and throwaway scripts there rather than in the package tree.
