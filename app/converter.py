"""Shared SWF metadata/quality-preset infrastructure, plus the transcode
helper for Interactive Capture recordings.

Interactive Capture (the Source Monitor) is the app's only conversion path:
a real Ruffle player the user drives by hand and records live via the
browser's own canvas + Web Audio pipeline (see interactive_capture.py). This
module provides the pieces that path depends on:
  - Quality/Resolution/Audio presets shared by the GUI's controls.
  - read_swf_metadata()/resolve_target_size(), used to size the live capture
    to a deliberate, consistent resolution regardless of the on-screen
    panel's size. Metadata is read directly from the SWF's own binary
    header (a small, stable, publicly documented format) with no external
    dependency - no Java, no FFDec.
  - transcode_capture(), which re-encodes a recorded webm into the final
    MP4/audio-only file at the chosen quality settings, via ffmpeg.
"""

from __future__ import annotations

import struct
import subprocess
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import runtime_paths

LogFn = Callable[[str], None]
ProgressFn = Callable[[float], None]  # 0.0 - 1.0


class ConversionError(RuntimeError):
    pass


@dataclass
class QualityPreset:
    name: str
    description: str
    video_args: list[str]


QUALITY_PRESETS: dict[str, QualityPreset] = {
    "lossless": QualityPreset(
        name="Lossless (recommended)",
        description="H.264 CRF 0 - mathematically lossless video, largest files.",
        video_args=["-c:v", "libx264", "-preset", "slow", "-crf", "0", "-pix_fmt", "yuv420p"],
    ),
    "visually_lossless": QualityPreset(
        name="Visually Lossless (smaller files)",
        description="H.264 CRF 12 - indistinguishable from source, much smaller files.",
        video_args=["-c:v", "libx264", "-preset", "slow", "-crf", "12", "-pix_fmt", "yuv420p"],
    ),
}


@dataclass
class AudioPreset:
    name: str
    description: str
    audio_args: list[str]


AUDIO_QUALITY_PRESETS: dict[str, AudioPreset] = {
    "audio_high": AudioPreset(
        name="High (320kbps AAC)",
        description="Highest quality, largest audio size.",
        audio_args=["-c:a", "aac", "-b:a", "320k"],
    ),
    "audio_medium": AudioPreset(
        name="Medium (192kbps AAC)",
        description="Good quality, smaller files.",
        audio_args=["-c:a", "aac", "-b:a", "192k"],
    ),
    "audio_low": AudioPreset(
        name="Low (128kbps AAC)",
        description="Smallest files, noticeable quality loss.",
        audio_args=["-c:a", "aac", "-b:a", "128k"],
    ),
}

RESOLUTION_PRESETS: dict[str, Optional[int]] = {
    "Native resolution": None,
    "2x upscale": -2,
    "3x upscale": -3,
    "4x upscale": -4,
    "720p (1280x720)": 720,
    "1080p (1920x1080)": 1080,
    "1440p (2560x1440)": 1440,
    "2160p / 4K (3840x2160)": 2160,
}

# Export-mode constants: which stream(s) the final output should contain.
EXPORT_VIDEO_AUDIO = "video_audio"
EXPORT_AUDIO_ONLY = "audio_only"
EXPORT_VIDEO_ONLY = "video_only"

# Audio-only export container/codec choices.
AUDIO_FORMATS: dict[str, dict] = {
    "aac": {"label": "AAC (.m4a)", "ext": ".m4a", "codec_args": ["-c:a", "aac"]},
    "mp3": {"label": "MP3 (.mp3)", "ext": ".mp3", "codec_args": ["-c:a", "libmp3lame"]},
    "wav": {"label": "Lossless WAV (.wav)", "ext": ".wav", "codec_args": ["-c:a", "pcm_s16le"]},
}


def audio_only_extension(audio_format: str) -> str:
    return AUDIO_FORMATS[audio_format]["ext"]


def _run(cmd: list[str], log: LogFn, **kwargs) -> subprocess.CompletedProcess:
    log(f"$ {' '.join(str(c) for c in cmd)}")
    proc = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    if proc.stdout:
        log(proc.stdout.strip())
    if proc.stderr:
        log(proc.stderr.strip())
    if proc.returncode != 0:
        raise ConversionError(f"Command failed ({proc.returncode}): {' '.join(str(c) for c in cmd)}")
    return proc


@dataclass
class SwfMetadata:
    frame_rate: float
    width_px: int
    height_px: int
    frame_count: int


class _BitReader:
    """MSB-first bit reader over a bytes object, used only for the SWF
    header's variable-width RECT structure."""

    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0  # index of the next unread byte
        self._buffer = 0
        self._bits_left = 0

    def read_bits(self, n: int) -> int:
        value = 0
        remaining = n
        while remaining > 0:
            if self._bits_left == 0:
                self._buffer = self.data[self.pos]
                self.pos += 1
                self._bits_left = 8
            take = min(remaining, self._bits_left)
            shift = self._bits_left - take
            chunk = (self._buffer >> shift) & ((1 << take) - 1)
            value = (value << take) | chunk
            self._bits_left -= take
            remaining -= take
        return value

    def read_signed_bits(self, n: int) -> int:
        value = self.read_bits(n)
        if value & (1 << (n - 1)):
            value -= 1 << n
        return value


def read_swf_metadata(swf_path: Path, log: LogFn) -> SwfMetadata:
    """Read frame rate, stage size, and frame count directly from the SWF's
    own binary header - a small, stable, publicly documented format
    (signature, version, RECT, frame rate, frame count). No external tool
    or runtime required."""
    with open(swf_path, "rb") as f:
        raw = f.read()

    if len(raw) < 8:
        raise ConversionError(f"Not a valid SWF file: {swf_path.name}")

    signature = raw[0:3]
    version = raw[3]

    if signature == b"FWS":
        body = raw[8:]
    elif signature == b"CWS":
        try:
            body = zlib.decompress(raw[8:])
        except zlib.error as exc:
            raise ConversionError(f"Could not decompress {swf_path.name} (zlib): {exc}")
    elif signature == b"ZWS":
        raise ConversionError(
            f"{swf_path.name} uses LZMA compression (SWF 13+/Flash Player 11+) - "
            "unsupported, and very unusual for content this old."
        )
    else:
        raise ConversionError(f"Not a recognized SWF file (bad signature): {swf_path.name}")

    reader = _BitReader(body)
    nbits = reader.read_bits(5)
    xmin = reader.read_signed_bits(nbits)
    xmax = reader.read_signed_bits(nbits)
    ymin = reader.read_signed_bits(nbits)
    ymax = reader.read_signed_bits(nbits)

    pos = reader.pos  # byte-aligned position right after the RECT
    if pos + 4 > len(body):
        raise ConversionError(f"Truncated SWF header: {swf_path.name}")

    frame_rate_raw = struct.unpack_from("<H", body, pos)[0]
    frame_count = struct.unpack_from("<H", body, pos + 2)[0]

    log(f"Read SWF header for {swf_path.name}: SWF v{version}")

    return SwfMetadata(
        frame_rate=frame_rate_raw / 256.0,
        width_px=round((xmax - xmin) / 20),
        height_px=round((ymax - ymin) / 20),
        frame_count=frame_count,
    )


def _resolve_zoom(meta: SwfMetadata, resolution_key: str) -> float:
    target = RESOLUTION_PRESETS[resolution_key]
    if target is None:
        return 1.0
    if target < 0:  # upscale multiplier encoded as negative int
        return float(-target)
    # target is a desired output height in pixels
    return max(1.0, target / meta.height_px)


def resolve_target_size(meta: SwfMetadata, resolution_key: str) -> tuple[int, int]:
    """Pixel dimensions the chosen Resolution setting resolves to for this
    SWF - used to size the Interactive Capture recording deliberately and
    consistently, regardless of the on-screen panel's current size."""
    zoom = _resolve_zoom(meta, resolution_key)
    return round(meta.width_px * zoom), round(meta.height_px * zoom)


def transcode_capture(
    webm_path: Path,
    out_path: Path,
    quality_key: str,
    log: LogFn,
    audio_quality_key: str = "audio_high",
    export_mode: str = EXPORT_VIDEO_AUDIO,
    audio_format: str = "aac",
) -> None:
    """Transcode a live interactive-capture recording (webm/vp9+opus) into
    the final MP4 or audio-only file at the chosen quality settings."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = runtime_paths.ffmpeg_path()

    if export_mode == EXPORT_AUDIO_ONLY:
        cmd = [ffmpeg, "-y", "-i", str(webm_path), "-vn", *AUDIO_FORMATS[audio_format]["codec_args"], str(out_path)]
        _run(cmd, log)
        return

    video_preset = QUALITY_PRESETS[quality_key]
    cmd = [ffmpeg, "-y", "-i", str(webm_path), *video_preset.video_args]
    if export_mode == EXPORT_VIDEO_ONLY:
        cmd += ["-an"]
    else:
        audio_preset = AUDIO_QUALITY_PRESETS[audio_quality_key]
        cmd += [*audio_preset.audio_args]
    cmd += [str(out_path)]
    _run(cmd, log)
