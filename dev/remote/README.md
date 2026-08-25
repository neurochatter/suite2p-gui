# Remote suite2p over VNC

Run the suite2p GUI on the machine that holds the data, and stream only pixels to
wherever you are. **`data.bin` never moves.** A single session's binary is 20 GB and
a collated one is 150 GB; the pixels needed to look at it are a few tens of Mbps.

This exists because `Registration → View registered binary` is used dozens of times
in a sorting session, and reggui reads frames straight out of `data.bin`. There is
no way to have that locally without either the binary or a pixel stream.

## Why VNC rather than a copy or a screen sharer

Copying just the non-binary files works for pure curation — six files (`stat`, `F`,
`Fneu`, `spks`, `iscell`, `ops`) totalling ~900 MB per plane are enough to load a
folder. But it costs you reggui, drawroi, and `Ctrl+E` re-extraction, all of which
need the binary.

TigerVNC ships **Xvnc**, a real X server whose screen is RAM rather than a monitor.
The GUI draws directly into the buffer the VNC server compresses — no polling, no
screen scraping, and no physical desktop involved. That is the difference from
AnyDesk/TeamViewer/`x11vnc`, which mirror a display that already exists. It also
means the session **survives disconnection**: close the laptop, the GUI keeps running.

## Prerequisites

On the host (one-time, needs sudo):

```bash
sudo apt install -y tigervnc-standalone-server tigervnc-common tigervnc-viewer openbox
```

Tailscale should be up. The scripts bind the server to the tailnet address and
nothing else — not the LAN, not the internet.

## First run

```bash
dev/remote/s2p-vnc password     # sets ~/.vnc/passwd (VNC caps this at 8 chars)
dev/remote/s2p-vnc start        # starts the desktop and launches suite2p
```

`start` prints the address to connect to, e.g. `100.100.207.24:5902`.

## Running the script

The examples below are written **from the repository root**. Three ways to invoke it:

```bash
dev/remote/s2p-vnc status       # from the repo root
./s2p-vnc status                # from inside dev/remote -- the ./ is required,
                                # because . is not on PATH on Linux
s2p-vnc status                  # from anywhere, after the symlink below
```

To get the bare command, link it onto your PATH once (`~/.local/bin` is added by
Ubuntu's default `~/.profile` when it exists):

```bash
ln -s "$PWD/dev/remote/s2p-vnc" ~/.local/bin/s2p-vnc
```

The script resolves its own location with `readlink -f`, so it still finds
`xstartup` and `openbox-menu.xml` in the repo when called through that symlink.

## Daily use

```bash
dev/remote/s2p-vnc start        # start desktop + GUI (2560×1440)
dev/remote/s2p-vnc start --1080 # ...at 1920×1080 instead, for a 1080p client
dev/remote/s2p-vnc status       # desktop size, bind address, clients, window list
dev/remote/s2p-vnc gui          # launch another suite2p on the running desktop
dev/remote/s2p-vnc gui -t       # ...attached to its own terminal window
dev/remote/s2p-vnc log          # last 200 lines of suite2p's terminal output
dev/remote/s2p-vnc log -f       # ...and follow it
dev/remote/s2p-vnc term         # same output, in a window on the VNC desktop
dev/remote/s2p-vnc config       # reinstall xstartup/menu from the repo copies
dev/remote/s2p-vnc restore      # un-minimise windows (see Troubleshooting)
dev/remote/s2p-vnc stop         # kill the desktop and everything on it
```

### Screen size and scaling

The suite2p main window has a hard floor on its height. The left panel is ~47 grid
rows of one-line-tall widgets, so the layout's `minimumSizeHint` comes out at
**1341×1136** with no folder loaded (measured directly on this tree), and Qt will not
let the window be shorter than that. On a 1440p desktop it fits with 300 px to spare.
On a 1080p one it does not: the bottom trace strip and the checkbox row under it fall
off the screen, with no way to scroll to them.

So the script scales the GUI down to fit. **`--1080` sets the desktop geometry; the
fitting is automatic and separate from it**, measured against whatever size the desktop
actually is at the moment the GUI is launched:

```bash
s2p-vnc start --1080          # desktop 1920×1080, GUI fitted to it
s2p-vnc gui                   # refit to the desktop as it is right now
s2p-vnc gui --dpi 72          # force a specific size
s2p-vnc gui --dpi off         # no scaling, the old behaviour
```

`gui` is the one to reach for after connecting, because **`RemoteResize` has by then
already resized the desktop to your viewer window** and the fit is computed from the
real number. The desktop's right-click menu goes through `s2p-vnc gui` for the same
reason, so launching from there is fitted too. Nothing changes on a 1440p client: the
fit resolves to Qt's default and no scaling is applied.

| desktop height | chosen `QT_FONT_DPI` | resulting window |
|---|---|---|
| 1440 | 96 (default, untouched) | 1500×1136 |
| 1100 | 88 | 1500×1069 |
| 1080 | 80 | 1500×1041 |
| 1000 | 72 | 1500×960 |
| below ~960 | 64, with a warning | 1500×910 |

**`QT_FONT_DPI`, not `QT_SCALE_FACTOR`.** The scale factor is the obvious knob and it
is broken for this GUI: every fractional value tested on Qt 5.15.11 (0.9, 0.8, 0.75)
renders the main window with the **entire left panel unpainted** and the `ROIs On` row
clipped. `QT_FONT_DPI` leaves the device pixel ratio at 1, changes only the
points-to-pixels conversion, and paints correctly all the way down.

If the fit warns that nothing fits, the desktop is shorter than ~960 px, and the cause
is almost always the client-side DPI setting below rather than the monitor.

### Seeing terminal output

suite2p prints things worth reading — `Ctrl+E` re-extraction progress, merge
diagnostics, load errors — but the GUI is launched detached, so there is no
terminal attached to it. Output goes to `~/.vnc/suite2p-<display>.log` instead.

- **`s2p-vnc log -f`** follows it from any shell, including over plain SSH with no
  VNC client running. This is the one to use while a long `Ctrl+E` is grinding.
- **`s2p-vnc term`** opens a *suite2p output* window on the VNC desktop next to the
  GUI, tailing the same file.
- **`s2p-vnc gui -t`** instead launches suite2p *inside* a terminal window, the way
  you'd run it locally, and `tee`s to the log as well. The trade-off is that they
  are attached: **closing that terminal kills the GUI.**

All three are on the desktop's right-click menu too.

Everything is launched with **`python -u`**, and that is load-bearing. Redirected to
a file, stdout is block buffered, so `print()` output — reggui's `playing`/`paused`,
the merge and load messages — sits in an 8 KB buffer and reaches the log only when
the process *exits*. stderr is line buffered even when redirected, which is why a
`logger.warning` like the pynwb notice would be the only thing that ever appeared.
If you ever see a log that stops after the pynwb line, something launched suite2p
without `-u`.

Launching from the desktop menu redirects to that same file, so the log is complete
however suite2p was started. `config` is what installs that menu on an
already-running desktop — `start` only installs it when creating a new one.

Environment overrides: `S2P_VNC_DISPLAY` (default 2), `S2P_VNC_GEOMETRY`
(default 2560x1440), `S2P_VNC_FONT_DPI` (default `auto`), `S2P_VNC_ENV` (default
`s2p-dev`), `S2P_VNC_PYTHON`. `--1080`/`--1440`/`--geometry` and `--dpi` are the
command-line equivalents of the middle two.

**`stop` kills every process on that desktop.** Save your curation first.

## Connecting

Get the **TigerVNC Viewer** from <https://github.com/TigerVNC/tigervnc/releases> —
grab `vncviewer64-*.exe` on Windows, which is a standalone binary needing no
installer and no admin rights. Connect to the address `start` printed and enter
your VNC password.

### Windows: turn off DPI scaling for the viewer

**Do this before anything else.** Right-click `vncviewer64-*.exe` → Properties →
Compatibility → **Change high DPI settings** → tick *Override high DPI scaling
behavior*, Scaling performed by: **Application**.

Without it, a viewer on a 1440p display at 125% scaling reports a 2048×1152
viewport, and Windows then upscales the result back to 2560×1440 — so the image is
soft *and* there is not enough vertical room for the suite2p window (see below).
With it, you get a pixel-exact 2560×1440.

This bites hardest on a **1080p laptop**, where the margin is gone to begin with: at
125% scaling a maximised viewer reports only 1536×801, which is too short for the
suite2p window at any font size the fitter will pick. Turn the override on and you get
the full 1920×1080, which `--1080` then fits comfortably.

### Encoding settings

Defaults ("Auto select" on) are fine for normal use. To reproduce the benchmark
below, turn Auto off and set Tight / Quality 8 / Compression 2.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Connects only from the host, not over the tailnet | `tigervncserver` **silently rewrites `-localhost no` to `-localhost=1`** whenever the security type is unencrypted, so plain `VncAuth` can only ever bind to loopback. The script uses `TLSVnc`, which satisfies that policy *and* encrypts. Confirm the real bind address with `s2p-vnc status`, never the "New Xtigervnc server" message. |
| suite2p window is taller than the screen; can't reach the bottom | The layout's `minimumSizeHint` is **1341×1136** with no folder loaded, so at the default font size the window cannot be shorter than that, regardless of what `gui2p.py:41` requests. `s2p-vnc gui` now scales the fonts to fit the desktop automatically — see *Screen size and scaling*. If even the smallest step does not fit, the desktop itself is too short: fix the viewer's DPI scaling. |
| Left panel and bottom strip are white/grey instead of white-on-black | Something created a bare `QApplication` and called `MainWindow()` directly, skipping the three lines `gui2p.run()` performs: `setStyle("Fusion")`, `setPalette(utils.DarkPalette())`, `setStyleSheet(utils.stylesheet())`. Launch via `s2p-vnc gui` or the desktop menu, both of which go through `run()`. |
| Right-clicking the desktop does nothing | Ubuntu's stock `rc.xml` loads `/var/lib/openbox/debian-menu.xml` first; that file doesn't exist without the `menu` package, and its absence breaks the whole root menu. `s2p-vnc start` installs a user `rc.xml` with that line removed. |
| Menu's suite2p entry fails with `CondaError: Run 'conda init' before 'conda activate'` | The menu runs a non-interactive shell with no conda hook. The generated `menu.xml` calls the env's python by absolute path instead. |
| Minimised the window and now the screen is black | Right-click the desktop → window list, or middle-click the desktop. From a shell: `s2p-vnc restore`. `restore-window.py` sends the EWMH `_NET_ACTIVE_WINDOW` message; note that `XMapRaised` alone does **not** deiconify under openbox. |
| Want the desktop resized to your window | The viewer's `RemoteResize` is **on by default** and already does this — the desktop tracks your viewer window, overriding `S2P_VNC_GEOMETRY` after connect. |

## Measured performance

`757460_ms1/tone_d1` (400×796, 33100 frames), reggui playing full tilt, host
`galaxybrain` → Windows client over a direct tailnet path:

| | |
|---|---|
| RTT / retransmits | 13 ms / zero |
| Sustained during playback | 60–66 Mbps |
| Peaks while scrubbing | 110–127 Mbps |
| Delivered | ~58 fps (app produces 85.7; reggui targets 100) |
| Encoded | 212.9 MiB, 719 Mpixels, 1:12.9 |
| Pixels droppable as unchanged | **5%** |

Two things worth understanding from those numbers.

RFB is **client-pull**: the client asks for the next update when it has finished
drawing the last, so the frame rate self-regulates to the link. 85.7 fps produced
became ~58 delivered with no queue building up between you and the truth. This is
why it feels native rather than laggy.

That 5% figure says two-photon shot noise has **essentially no frame-to-frame
redundancy**, so interframe codecs buy almost nothing here — measured directly,
MPEG-4 came out *worse* than per-frame JPEG on this content. Tight's JPEG path is
the right tool, and "just use H.264" would not help.

If playback ever feels choppy, in order: drop Quality 8 → 6 (roughly halves the
bytes), then reconsider `reggui.py:586`, which hardcodes playback at **5× real-time**
(`1/fs*1000/5` → 100 fps on a 20 Hz recording). Capping that at real-time is worth
5× on its own.
