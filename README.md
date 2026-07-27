# SWFT

A modern replacement for the old "Swivel" app: converts Flash `.swf` cartoons
(e.g. Homestar Runner Strong Bad Emails) into high-resolution `.mp4` files
suitable for a Jellyfin library.

## How it works

The app embeds **[Ruffle](https://ruffle.rs)** (an actively maintained,
open-source Flash emulator) as a real, interactive player - the **Source
Monitor**. You load a `.swf` into it, watch/interact with it exactly like a
real Flash player would (including any click-triggered Easter eggs), and
record the session directly from the page's own canvas + Web Audio output.
The recording is then transcoded to the final MP4 (or audio-only file) via
ffmpeg at your chosen quality settings.

No Adobe AIR, no Flash Player, nothing deprecated in the pipeline.

## Usage

Double-click **`Run Converter.command`** (or run `./venv/bin/python app/gui.py`).

The window is a single page built around the Source Monitor:

- **Source Monitor** (the live, interactive Ruffle player) and the **File
  List** sit side by side across the top, split by a draggable divider -
  drag it to give either one more room, or all the way to either edge to
  collapse that side out of the way (standard Qt splitter behavior).
- A thin **Controls** strip (Quality/Resolution/Audio) sits directly below
  that row.

The Source Monitor's on-screen display is responsive - it fills whatever
space it's given, growing or shrinking live as you drag the divider or
resize the window. This is purely a display convenience: the resolution
actually recorded is locked to the **Resolution** setting in the Controls
strip for the duration of any recording, regardless of what size the panel
happens to be at that moment.

Click **Fullscreen** (on the Source Monitor's own toolbar, next to Start
Recording) to hide the File List and Controls strip and let the monitor -
and the SWF content inside it - fill the entire window; click it again, or
press **Esc**, to bring them back. This control is deliberately part of the
monitor itself - not a panel that Fullscreen could ever hide - so there's
always a way out, and the app never remembers being in fullscreen between
launches (it always starts in the normal layout).

Click **Clear Monitor** (also on the Source Monitor's toolbar) to stop
whatever's currently loaded/playing there, independent of the file list -
useful if you just want to stop a cartoon without touching your queue.
**Clear List** clears the file list *and* stops the monitor, since a
recording/playback session with no corresponding list entry doesn't make
sense; if you're mid-recording, either button asks for confirmation first,
and declining leaves everything - including the list - untouched.

### File List & Controls

1. **Add Files...** or **Add Folder...** (above the file table) to queue up
   `.swf` files - or just drag and drop them onto the window, or
   double-click anywhere in the file list (an existing row or empty space)
   to open the same Add Files dialog.
2. Pick a **Quality** preset and a **Resolution** (native size, an upscale
   multiplier, or a fixed target like 1080p/4K) in the Controls strip.
3. Pick an **Audio Quality** preset, and use the **Export Video** / **Export
   Audio** checkboxes to choose what the output actually contains - both
   checked (default) gives a normal video+audio file, unchecking one gives
   video-only or audio-only. When exporting audio-only, an **Audio Format**
   dropdown picks the container (AAC `.m4a`, `.mp3`, or lossless `.wav`).
   Unchecking both disables Record until at least one is checked again.
4. Optionally choose an output folder (below the file table, defaults to a
   `Converted` subfolder next to each source file).
5. Select a file in the list - it loads live into the Source Monitor
   automatically (no separate button needed).

### Recording

1. Click **Start Recording** first.
2. Click the movie itself to start playback (Flash content needs a click to
   unlock audio in modern browsers) — from that point everything you click
   is genuinely interactive.
3. Click any hidden buttons/Easter eggs as they come up, then click
   **Stop & Save**.

The recording is captured directly from the page's own canvas + Web Audio
output (not a screen/microphone recording), then transcoded using the
Quality/Audio Quality/Export Video/Export Audio/Audio Format controls in the
Controls strip. No virtual audio driver or OS-level screen recording setup
required.

If you're mid-recording and select a different file in the list, the app
asks for confirmation before discarding the in-progress capture. If a
transcode ever fails, the error dialog includes the actual ffmpeg output so
it's diagnosable (bad codec, disk space, corrupt input, etc.), not just a
generic "command failed" message.

## Known limitations

- **This is a manual, one-file-at-a-time workflow.** There's no headless
  batch mode - every file is watched and recorded live, since that's the
  only reliable way to capture a short's actual normal playback (including
  any loading screen or click-triggered content) without guessing.
- **Interactive capture fidelity depends on your display/GPU**, same as any
  real-time recording — if a capture looks choppy, try a smaller capture
  resolution before recording.

## Installing

**Prebuilt app (macOS Apple Silicon, Windows, Linux):** grab the latest
build for your platform from the
[Latest Release](https://github.com/tvdirksholar/SWFT/releases/latest) -
no Python, no Homebrew, nothing else to install. ffmpeg and the Ruffle web
player are bundled inside. (Always links to whatever's newest - don't reuse
an old direct link to a specific version tag, since old browser tabs/bookmarks
won't auto-update to point at new releases.)

- **macOS**: open the `.dmg`, drag SWFT into Applications. The app isn't
  code-signed/notarized (that requires a paid Apple Developer account), so
  macOS will refuse to open it with a plain double-click the first time.
  Try right-click (or Control-click) the app and choose **Open** instead,
  then confirm - this still works on some macOS versions. If you instead
  get a **"SWFT is damaged and can't be opened"** dialog, that's normal
  Gatekeeper behavior for an unsigned app on newer macOS (Sequoia/Tahoe),
  not an actually-corrupt download - open Terminal and run:
  ```
  xattr -cr /Applications/SWFT.app
  ```
  then open it normally. You only need to do this once.
- **Windows**: unzip and run `SWFT.exe` inside the extracted folder.
- **Linux**: extract the `.tar.gz` and run the `SWFT` executable inside.

**Running from source instead:** requires macOS with
[Homebrew](https://brew.sh) installed (Windows/Linux source setup isn't
scripted yet - the CI workflow in `.github/workflows/build.yml` shows the
exact steps if you want to run from source there). From the project folder:

```bash
./setup.sh
```

This installs ffmpeg (via Homebrew) if missing, downloads Ruffle's
self-hosted web build into `tools/`, and creates the Python virtual
environment in `venv/` with PySide6 installed. Safe to re-run - it skips
anything already present. Then launch the app with
`open "Run Converter.command"`.

`tools/`, `venv/`, `dist/`, `build/`, and `test_samples/` are intentionally
not committed to this repository - the first four are regenerated by
`setup.sh`/the build scripts, and `test_samples/` holds copyrighted Flash
cartoons used only for local testing.

## Building the standalone installers

Each platform's build must run on that platform natively (PyInstaller
doesn't cross-compile) - `.github/workflows/build.yml` does this
automatically for all three on every `v*` tag push, or on-demand via the
Actions tab's "Run workflow" button, uploading the results as build
artifacts (and attaching them to a GitHub Release when triggered by a tag).

To build locally instead:

```bash
./venv/bin/pip install -r packaging/requirements-build.txt
./venv/bin/python packaging/fetch_ruffle.py   # if tools/ruffle-web/ isn't already there

# ffmpeg bundling differs by platform - a plain `brew install ffmpeg` copy
# on macOS depends on Homebrew's own libraries and isn't redistributable:
./packaging/bundle_ffmpeg_macos.sh            # macOS only
./venv/bin/python packaging/fetch_ffmpeg.py   # Windows/Linux only

./venv/bin/python packaging/build.py
```

Output lands in `dist/` - a `.dmg` on macOS, a folder (zip it for
distribution) on Windows/Linux.
