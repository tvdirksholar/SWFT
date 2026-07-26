#!/bin/bash
# One-time setup for a fresh clone: installs ffmpeg (via Homebrew), downloads
# Ruffle's self-hosted web build, and creates the Python venv.
# Safe to re-run - it skips anything already present.
set -euo pipefail
cd "$(dirname "$0")"

echo "== Checking for Homebrew =="
if ! command -v brew >/dev/null 2>&1; then
    echo "Homebrew not found. Install it from https://brew.sh first, then re-run this script." >&2
    exit 1
fi

echo "== Checking for ffmpeg =="
if ! command -v ffmpeg >/dev/null 2>&1; then
    brew install ffmpeg
else
    echo "ffmpeg already installed."
fi

if [ ! -d "venv" ]; then
    echo "== Creating Python virtual environment =="
    python3 -m venv venv
fi

echo "== Installing Python dependencies =="
./venv/bin/pip install --upgrade pip -q
./venv/bin/pip install -r app/requirements.txt -q

echo "== Downloading Ruffle self-hosted web build =="
./venv/bin/python packaging/fetch_ruffle.py

echo
echo "Setup complete. Launch the app with: open \"Run Converter.command\""
