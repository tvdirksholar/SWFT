#!/usr/bin/env python3
"""Downloads a static ffmpeg build for Windows or Linux CI into
tools/ffmpeg-bin/bin/. Not used on macOS - Homebrew's ffmpeg is dynamically
linked against Homebrew's own libraries, so it needs the dedicated
dylibbundler-based packaging/bundle_ffmpeg_macos.sh instead of a plain
static-build download.

Source: BtbN/FFmpeg-Builds (https://github.com/BtbN/FFmpeg-Builds) - an
actively maintained, widely-used source of static ffmpeg builds for exactly
this kind of bundling, updated continuously from current ffmpeg master.
"""

from __future__ import annotations

import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST_DIR = ROOT / "tools" / "ffmpeg-bin" / "bin"

ASSET_BY_SYSTEM = {
    "Windows": "ffmpeg-master-latest-win64-gpl.zip",
    "Linux": "ffmpeg-master-latest-linux64-gpl.tar.xz",
}
RELEASE_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/{asset}"


def main() -> None:
    system = platform.system()
    if system == "Darwin":
        sys.exit("Use packaging/bundle_ffmpeg_macos.sh on macOS instead.")
    asset = ASSET_BY_SYSTEM.get(system)
    if not asset:
        sys.exit(f"No known static ffmpeg build for platform: {system}")

    exe_name = "ffmpeg.exe" if system == "Windows" else "ffmpeg"
    dest_path = DEST_DIR / exe_name
    if dest_path.exists():
        print(f"{dest_path} already present, skipping.")
        return

    url = RELEASE_URL.format(asset=asset)
    print(f"Downloading {url}")
    DEST_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive_path = Path(tmp) / asset
        urllib.request.urlretrieve(url, archive_path)

        extract_dir = Path(tmp) / "extracted"
        if asset.endswith(".zip"):
            with zipfile.ZipFile(archive_path) as zf:
                zf.extractall(extract_dir)
        else:
            with tarfile.open(archive_path) as tf:
                tf.extractall(extract_dir)

        found = next(extract_dir.rglob(exe_name))
        shutil.copy2(found, dest_path)

    if system != "Windows":
        dest_path.chmod(0o755)
    print(f"ffmpeg ready at {dest_path}")


if __name__ == "__main__":
    main()
