"""Interactive capture mode: embeds Ruffle (a real, interactive Flash player)
in a local web page so the user can click buttons / trigger Easter eggs in
real time, and records that live session directly from the browser's own
canvas + Web Audio pipeline (no OS-level screen/audio capture needed).
"""

from __future__ import annotations

import http.server
import mimetypes
import shutil
import socket
import tempfile
import threading
from pathlib import Path

import runtime_paths

RUFFLE_WEB_DIR = runtime_paths.data_root() / "tools" / "ruffle-web"

mimetypes.add_type("application/wasm", ".wasm")

_HARNESS_TEMPLATE = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<style>
  html, body {{
    margin:0; padding:0; background:#222; overflow:hidden; width:100%; height:100%;
    display:flex; align-items:center; justify-content:center;
  }}
  /* flex-shrink/flex-grow: 0 is load-bearing - without it, flexbox itself
     (not just our own width/height) can resize this box away from the
     pinned recording resolution whenever the flex container is smaller,
     which previously corrupted the actual recorded resolution during a
     live splitter drag. Only our own explicit transform may resize this
     box visually now. */
  #player-container {{ width: 100%; height: 100%; overflow: hidden; flex-shrink: 0; flex-grow: 0; }}
  /* !important beats whatever inline size Ruffle asserts on itself after
     load (by default it sizes to the movie's own stage dimensions, not
     its container, unless forced harder than a plain rule can be
     overridden). */
  ruffle-player {{
    width: 100% !important;
    height: 100% !important;
    max-width: 100% !important;
    max-height: 100% !important;
  }}
  #status {{
    position: fixed; top: 4px; left: 4px; color: #0f0; font-family: monospace;
    font-size: 12px; background: rgba(0,0,0,0.6); padding: 2px 6px; z-index: 9999;
  }}
</style>
</head>
<body>
<div id="status">idle</div>
<div id="player-container"></div>
<script>
// Live viewing is responsive (the player fills whatever space it's given -
// the Qt panel, or the whole window in Fullscreen). Recording is different:
// Ruffle sizes its internal canvas from this container's rendered CSS size,
// so captureStream() would drift to whatever size the panel happens to be
// at record time unless we pin it. startRecording() locks the container to
// this fixed, deliberate resolution for the recording's duration - but a
// pinned pixel size can be bigger or smaller than the actual on-screen
// viewport, so it's also visually scaled (via CSS transform, which doesn't
// affect the canvas's real backing-store resolution, or its own flex-basis
// layout size - see flex-shrink:0 above) to letterbox-fit within the
// viewport instead of overflowing past the window edge. The scale is
// recalculated on every resize (e.g. dragging the Source Monitor/File List
// splitter) for the duration of the recording, so it keeps fitting live.
// The onstop handler below removes the scale and lets it go responsive
// again afterward.
const RECORD_WIDTH = {width};
const RECORD_HEIGHT = {height};

function waitFrames(n, cb) {{
  if (n <= 0) {{ cb(); return; }}
  requestAnimationFrame(() => waitFrames(n - 1, cb));
}}

(function() {{
  // Tap whatever Web Audio graph Ruffle builds so we can record its output,
  // without altering normal playback. Works regardless of how many nodes
  // connect straight to the context's destination.
  const recorderDestinations = new WeakMap();
  const origConnect = AudioNode.prototype.connect;
  AudioNode.prototype.connect = function(dest, ...args) {{
    const ctx = this.context;
    if (dest === ctx.destination) {{
      if (!recorderDestinations.has(ctx)) {{
        recorderDestinations.set(ctx, ctx.createMediaStreamDestination());
      }}
      origConnect.call(this, recorderDestinations.get(ctx));
    }}
    return origConnect.apply(this, [dest, ...args]);
  }};
  window.__recorderDestinations = recorderDestinations;
  window.__allAudioContexts = [];
  const OrigAudioContext = window.AudioContext || window.webkitAudioContext;
  function PatchedAudioContext(...args) {{
    const ctx = new OrigAudioContext(...args);
    window.__allAudioContexts.push(ctx);
    return ctx;
  }}
  PatchedAudioContext.prototype = OrigAudioContext.prototype;
  window.AudioContext = PatchedAudioContext;
  window.webkitAudioContext = PatchedAudioContext;
}})();

window.__mediaRecorder = null;
window.__recordedChunks = [];

function setStatus(text) {{
  document.getElementById('status').textContent = text;
}}

// Re-fit the pinned-resolution container to the viewport whenever the Qt
// panel is resized (e.g. the user drags the Source Monitor/File List
// QSplitter mid-recording). Only touches the visual transform, never the
// container's actual width/height, so the recorded resolution never moves.
function applyRecordingScale() {{
  const container = document.getElementById('player-container');
  const scale = Math.min(window.innerWidth / RECORD_WIDTH, window.innerHeight / RECORD_HEIGHT);
  container.style.transform = 'scale(' + scale + ')';
}}

window.addEventListener('resize', () => {{
  if (window.__mediaRecorder && window.__mediaRecorder.state !== 'inactive') {{
    applyRecordingScale();
  }}
}});

function findCanvas() {{
  const player = document.querySelector('ruffle-player');
  if (player && player.shadowRoot) {{
    const c = player.shadowRoot.querySelector('canvas');
    if (c) return c;
  }}
  return document.querySelector('canvas');
}}

window.startRecording = function() {{
  const canvas = findCanvas();
  if (!canvas) {{ setStatus('error: no canvas found yet'); return 'no-canvas'; }}

  const container = document.getElementById('player-container');
  container.style.width = RECORD_WIDTH + 'px';
  container.style.height = RECORD_HEIGHT + 'px';
  applyRecordingScale();
  setStatus('locking recording resolution...');

  // Ruffle's resize reaction to the container's new CSS size isn't
  // guaranteed synchronous with the style change above - give it a couple
  // of frames to settle before we start pulling frames from the canvas, so
  // the very first captured frame is already at RECORD_WIDTH x RECORD_HEIGHT.
  waitFrames(3, () => {{
    const videoStream = canvas.captureStream(30);
    let audioTracks = [];
    for (const ctx of (window.__allAudioContexts || [])) {{
      const dest = window.__recorderDestinations.get(ctx);
      if (dest) audioTracks = audioTracks.concat(dest.stream.getAudioTracks());
    }}
    const combined = new MediaStream([...videoStream.getVideoTracks(), ...audioTracks]);
    window.__recordedChunks = [];
    let mimeType = 'video/webm;codecs=vp9,opus';
    if (!MediaRecorder.isTypeSupported(mimeType)) mimeType = 'video/webm';
    window.__mediaRecorder = new MediaRecorder(combined, {{mimeType, videoBitsPerSecond: 20000000}});
    window.__mediaRecorder.ondataavailable = (e) => {{ if (e.data.size > 0) window.__recordedChunks.push(e.data); }};
    window.__mediaRecorder.onstop = () => {{
      const blob = new Blob(window.__recordedChunks, {{type: 'video/webm'}});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'capture.webm';
      document.body.appendChild(a);
      a.click();
      setTimeout(() => {{ document.body.removeChild(a); URL.revokeObjectURL(url); }}, 4000);
      // Recording's done - let the live view fill the panel again.
      container.style.width = '100%';
      container.style.height = '100%';
      container.style.transform = '';
      setStatus('saved');
    }};
    window.__mediaRecorder.start();
    setStatus('recording at ' + RECORD_WIDTH + 'x' + RECORD_HEIGHT + ' (audio tracks: ' + audioTracks.length + ')');
  }});

  return 'recording';
}};

window.stopRecording = function() {{
  if (window.__mediaRecorder && window.__mediaRecorder.state !== 'inactive') {{
    window.__mediaRecorder.stop();
    setStatus('finishing...');
    return 'stopping';
  }}
  return 'not-recording';
}};

// Browsers block audio until a real user gesture. Resume every tracked
// AudioContext on the first click/keypress so sound reliably kicks in the
// moment the user clicks the movie to start it (which they need to do
// anyway for Flash content that waits for a click to play).
window.addEventListener('pointerdown', () => {{
  for (const ctx of (window.__allAudioContexts || [])) {{
    if (ctx.state === 'suspended') ctx.resume();
  }}
}}, {{capture: true}});

window.addEventListener('DOMContentLoaded', () => {{
  window.RufflePlayer = window.RufflePlayer || {{}};
  const ruffle = window.RufflePlayer.newest();
  const player = ruffle.createPlayer();
  player.style.width = '100%';
  player.style.height = '100%';
  document.getElementById('player-container').appendChild(player);
  player.ruffle().load('movie.swf');
  setStatus('loaded - click Start Recording, then click the movie to begin playback');
}});
</script>
<script src="ruffle.js"></script>
</body>
</html>
"""


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CaptureServer:
    """A tiny local HTTP server (Ruffle needs a real origin, not file://) that
    serves the Ruffle bundle + the target SWF + a generated harness page."""

    def __init__(self, swf_path: Path, width: int, height: int):
        if not RUFFLE_WEB_DIR.exists():
            raise RuntimeError(f"Ruffle web bundle not found at {RUFFLE_WEB_DIR}")

        self.workdir = Path(tempfile.mkdtemp(prefix="swf2mp4_capture_"))
        for item in RUFFLE_WEB_DIR.iterdir():
            dest = self.workdir / item.name
            if item.is_file():
                shutil.copy2(item, dest)
        shutil.copy2(swf_path, self.workdir / "movie.swf")
        (self.workdir / "index.html").write_text(
            _HARNESS_TEMPLATE.format(width=width, height=height), encoding="utf-8"
        )

        self.port = _free_port()
        handler = lambda *args, **kwargs: http.server.SimpleHTTPRequestHandler(
            *args, directory=str(self.workdir), **kwargs
        )
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/index.html"

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.workdir, ignore_errors=True)
