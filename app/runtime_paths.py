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

import os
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


def fix_macos_webengine_helper() -> None:
    """PyInstaller's macOS bundling of QtWebEngineCore.framework has been
    observed (PyInstaller 6.21/PySide6 6.11.1, verified against a real
    built .app) to misplace the framework's Versions/A/Resources content
    (both the QtWebEngineProcess helper .app and the resource files like
    icudtl.dat/qtwebengine_resources.pak) under a stray Versions/Resources
    directory instead. That breaks the framework's own Helpers/Resources
    symlinks (e.g. Helpers -> Versions/Current/Helpers -> Versions/A/Helpers)
    and leaves QtWebEngineView unable to start its render process at all
    ("could not find QtWebEngineProcess" / "could not find any" resources).
    Rather than assume that exact broken path stays the same across
    PyInstaller/Qt versions, search the bundle for wherever things actually
    ended up and point Qt at them directly via QTWEBENGINEPROCESS_PATH /
    QTWEBENGINE_RESOURCES_PATH - must be called before any QWebEngineView
    is created (so before QApplication, to be safe)."""
    if not is_frozen() or platform.system() != "Darwin":
        return
    frameworks = Path(sys.executable).resolve().parent.parent / "Frameworks"
    fw_root = frameworks / "PySide6" / "Qt" / "lib" / "QtWebEngineCore.framework"

    if "QTWEBENGINEPROCESS_PATH" not in os.environ:
        helper_matches = [p for p in fw_root.glob("**/QtWebEngineProcess") if p.is_file()]
        if helper_matches:
            os.environ["QTWEBENGINEPROCESS_PATH"] = str(helper_matches[0])

    if "QTWEBENGINE_RESOURCES_PATH" not in os.environ:
        icu_matches = [p for p in fw_root.glob("**/icudtl.dat") if p.is_file()]
        if icu_matches:
            os.environ["QTWEBENGINE_RESOURCES_PATH"] = str(icu_matches[0].parent)

    if "QTWEBENGINE_LOCALES_PATH" not in os.environ:
        locale_matches = [p for p in fw_root.glob("**/qtwebengine_locales/en-US.pak") if p.is_file()]
        if locale_matches:
            os.environ["QTWEBENGINE_LOCALES_PATH"] = str(locale_matches[0].parent)
