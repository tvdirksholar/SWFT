"""Locating bundled resources (Ruffle's web build, ffmpeg) both when running
from source and when frozen into a standalone app by PyInstaller.

Both path rules below were verified empirically against a real PyInstaller
onedir .app build, not assumed:
  - Data files (--add-data) land in Contents/Resources on macOS, which is
    NOT where sys._MEIPASS points (Contents/Frameworks).
  - Binaries (--add-binary) land in Contents/Frameworks on macOS, which IS
    where sys._MEIPASS points.
On Windows/Linux, PyInstaller's onedir layout is flat - sys._MEIPASS is
correct for both cases there.
"""

from __future__ import annotations

import platform
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
PROJECT_DIR = APP_DIR.parent


def is_frozen() -> bool:
    return getattr(sys, "frozen", False)


def data_root() -> Path:
    """Base directory for bundled data files (tools/ruffle-web, assets/icon.png)."""
    if is_frozen():
        if platform.system() == "Darwin":
            return Path(sys.executable).resolve().parent.parent / "Resources"
        return Path(sys._MEIPASS)
    return PROJECT_DIR


def binary_root() -> Path:
    """Base directory for bundled binaries (ffmpeg)."""
    if is_frozen():
        return Path(sys._MEIPASS)
    return PROJECT_DIR / "tools" / "ffmpeg-bin"


def ffmpeg_path() -> str:
    """Path to a bundled ffmpeg if one was packaged, else just "ffmpeg" to
    fall back to PATH (dev mode, or a user-installed copy)."""
    exe_name = "ffmpeg.exe" if platform.system() == "Windows" else "ffmpeg"
    candidate = binary_root() / "bin" / exe_name
    if candidate.exists():
        return str(candidate)
    return "ffmpeg"


def icon_path() -> Path:
    """Path to the app icon (assets/icon.png), for setting the window/taskbar
    icon at runtime - distinct from the platform bundle icon (assets/icon.icns,
    assets/icon.ico) that packaging/build.py passes to PyInstaller directly."""
    return data_root() / "assets" / "icon.png"
