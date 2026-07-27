#!/usr/bin/env python3
"""Builds a standalone SWFT app for the current platform via PyInstaller:
a macOS .app (+ .dmg), or a Windows/Linux onedir folder. Run once per target
platform - PyInstaller does not cross-compile, which is why CI builds each
platform on its own native runner (see .github/workflows/build.yml).

Prerequisites:
  - tools/ruffle-web/ (from ./setup.sh, or downloaded manually)
  - tools/ffmpeg-bin/bin/<ffmpeg or ffmpeg.exe> - a *static*, self-contained
    ffmpeg with no external library dependencies. Optional: if missing, the
    build still succeeds but the packaged app falls back to a
    system-installed ffmpeg on PATH instead of being fully standalone.
      * macOS: a plain `brew install ffmpeg` copy is NOT self-contained (it
        depends on Homebrew's own .dylib files) - run
        packaging/bundle_ffmpeg_macos.sh first, which uses dylibbundler to
        produce tools/ffmpeg-bin/bin/ffmpeg + tools/ffmpeg-bin/libs/*.dylib.
      * Windows/Linux: download a static build (e.g. BtbN/FFmpeg-Builds) and
        place the executable at tools/ffmpeg-bin/bin/ffmpeg[.exe].
  - PyInstaller installed: pip install -r packaging/requirements-build.txt
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_ENTRY = ROOT / "app" / "gui.py"
DIST = ROOT / "dist"
RUFFLE_WEB = ROOT / "tools" / "ruffle-web"
FFMPEG_BIN = ROOT / "tools" / "ffmpeg-bin"
ASSETS = ROOT / "assets"

APP_NAME = "SWFT"

# Bundle icon per platform - PyInstaller needs a format each OS actually
# understands (.icns/.ico); Linux .desktop-style icons aren't handled by
# PyInstaller's --icon at all, so there's no entry for it here.
ICON_BY_SYSTEM = {
    "Darwin": ASSETS / "icon.icns",
    "Windows": ASSETS / "icon.ico",
}


def run(cmd: list[str], **kwargs) -> None:
    print("$", " ".join(str(c) for c in cmd))
    subprocess.run(cmd, check=True, **kwargs)


def main() -> None:
    system = platform.system()
    if not RUFFLE_WEB.exists():
        sys.exit(f"Missing {RUFFLE_WEB} - run ./setup.sh first.")

    data_sep = ";" if system == "Windows" else ":"
    pyinstaller_cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--name",
        APP_NAME,
        "--noconfirm",
        "--windowed",
        "--paths",
        str(ROOT / "app"),
        "--add-data",
        f"{RUFFLE_WEB}{data_sep}tools/ruffle-web",
        "--add-data",
        f"{ASSETS / 'icon.png'}{data_sep}assets",
    ]
    icon = ICON_BY_SYSTEM.get(system)
    if icon and icon.exists():
        pyinstaller_cmd += ["--icon", str(icon)]
    pyinstaller_cmd.append(str(APP_ENTRY))
    run(pyinstaller_cmd, cwd=ROOT)

    _bundle_ffmpeg(system)

    if system == "Darwin":
        # PyInstaller ad-hoc-signs the .app as its last build step, but
        # _bundle_ffmpeg() above adds files to it afterward - that leaves a
        # signature that no longer matches the bundle's actual contents.
        # Gatekeeper doesn't treat that as "unsigned" (which is recoverable
        # via right-click > Open); it treats it as "damaged" and refuses to
        # open it at all, with no override. Re-sign after all files are in
        # place so the signature actually covers what's shipped.
        _resign_macos_app()
        _make_dmg()

    print(f"\nDone. Output in {DIST}")


def _bundle_ffmpeg(system: str) -> None:
    ffmpeg_name = "ffmpeg.exe" if system == "Windows" else "ffmpeg"
    src_bin = FFMPEG_BIN / "bin" / ffmpeg_name
    if not src_bin.exists():
        print(
            f"NOTE: {src_bin} not found - shipping without a bundled ffmpeg. "
            "The app will fall back to a system-installed ffmpeg on PATH."
        )
        return

    dest_base = (DIST / f"{APP_NAME}.app" / "Contents" / "Frameworks") if system == "Darwin" else (DIST / APP_NAME)

    dest_bin_dir = dest_base / "bin"
    dest_bin_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_bin, dest_bin_dir / ffmpeg_name)
    if system != "Windows":
        (dest_bin_dir / ffmpeg_name).chmod(0o755)

    libs_dir = FFMPEG_BIN / "libs"
    if libs_dir.exists():
        shutil.copytree(libs_dir, dest_base / "libs", dirs_exist_ok=True)

    print(f"Bundled ffmpeg into {dest_bin_dir}")


def _resign_macos_app() -> None:
    app_path = DIST / f"{APP_NAME}.app"
    contents = app_path / "Contents"

    # `codesign --deep` trips over Qt's Frameworks/Versions symlink layout
    # ("embedded framework contains modified or invalid version") - sign
    # bottom-up by hand instead: loose dylibs/.so files, then each
    # .framework bundle (deepest first), then the bundled ffmpeg binary,
    # then finally the .app itself (no --deep needed - everything inside
    # is already properly signed by that point).
    for dylib in contents.rglob("*.dylib"):
        run(["codesign", "--force", "--sign", "-", str(dylib)])
    for so_file in contents.rglob("*.so"):
        run(["codesign", "--force", "--sign", "-", str(so_file)])
    for fw in sorted(contents.rglob("*.framework"), key=lambda p: -len(p.parts)):
        run(["codesign", "--force", "--sign", "-", str(fw)])
    ffmpeg_bin = contents / "Frameworks" / "bin" / "ffmpeg"
    if ffmpeg_bin.exists():
        run(["codesign", "--force", "--sign", "-", str(ffmpeg_bin)])

    run(["codesign", "--force", "--sign", "-", str(app_path)])

    # `codesign --verify --deep --strict` is known to false-positive on
    # QtWebEngineCore.framework's embedded-Chromium bundle layout even when
    # the app is genuinely fine to launch. spctl is what macOS itself
    # actually consults to decide whether to show the recoverable
    # "unidentified developer" prompt (expected for an ad-hoc/unnotarized
    # app - see README) versus the unrecoverable "is damaged" one, so
    # check that instead of chasing strict-verify purity.
    result = subprocess.run(
        ["spctl", "-a", "-vv", "--type", "execute", str(app_path)],
        capture_output=True,
        text=True,
    )
    output = (result.stdout + result.stderr).strip()
    print(output)
    if "sealed resource" in output or "damaged" in output:
        sys.exit("App bundle signature is broken (Gatekeeper would refuse to open it) - see output above.")
    print("Re-signed app bundle (ad-hoc, bottom-up) after adding ffmpeg")


def _make_dmg() -> None:
    app_path = DIST / f"{APP_NAME}.app"
    dmg_path = DIST / f"{APP_NAME}.dmg"
    dmg_path.unlink(missing_ok=True)
    run(
        [
            "hdiutil",
            "create",
            "-volname",
            APP_NAME,
            "-srcfolder",
            str(app_path),
            "-ov",
            "-format",
            "UDZO",
            str(dmg_path),
        ]
    )
    print(f"Created {dmg_path}")


if __name__ == "__main__":
    main()
