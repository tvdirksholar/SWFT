#!/usr/bin/env python3
"""Downloads Ruffle's self-hosted web build into tools/ruffle-web/. Used by
both ./setup.sh (local dev) and CI (all three platforms need the same,
platform-independent web build)."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "tools" / "ruffle-web"
RELEASES_API = "https://api.github.com/repos/ruffle-rs/ruffle/releases"


def find_selfhosted_url() -> str:
    with urllib.request.urlopen(RELEASES_API) as resp:
        releases = json.load(resp)
    for release in releases:
        for asset in release.get("assets", []):
            if "web-selfhosted.zip" in asset["name"]:
                return asset["browser_download_url"]
    sys.exit("Could not find a web-selfhosted.zip asset in any recent Ruffle release.")


def main() -> None:
    if DEST.exists():
        print(f"{DEST} already present, skipping.")
        return

    url = find_selfhosted_url()
    print(f"Downloading {url}")
    with tempfile.TemporaryDirectory() as tmp:
        zip_path = Path(tmp) / "ruffle.zip"
        urllib.request.urlretrieve(url, zip_path)
        DEST.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(DEST)
    print(f"Ruffle web build ready at {DEST}")


if __name__ == "__main__":
    main()
