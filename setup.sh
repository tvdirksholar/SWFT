#!/bin/bash
# One-time setup for a fresh clone: installs Java (via Homebrew), downloads
# FFDec and Ruffle's self-hosted web build, and creates the Python venv.
# Safe to re-run - it skips anything already present.
set -euo pipefail
cd "$(dirname "$0")"

echo "== Checking for Homebrew =="
if ! command -v brew >/dev/null 2>&1; then
    echo "Homebrew not found. Install it from https://brew.sh first, then re-run this script." >&2
    exit 1
fi

echo "== Checking for OpenJDK (required by FFDec) =="
if ! brew --prefix openjdk >/dev/null 2>&1; then
    brew install openjdk
else
    echo "OpenJDK already installed."
fi

echo "== Checking for ffmpeg =="
if ! command -v ffmpeg >/dev/null 2>&1; then
    brew install ffmpeg
else
    echo "ffmpeg already installed."
fi

mkdir -p tools

if [ ! -d "tools/ffdec" ]; then
    echo "== Downloading FFDec (JPEXS Free Flash Decompiler) =="
    curl -L -o /tmp/ffdec.zip "https://github.com/jindrapetrik/jpexs-decompiler/releases/download/version26.2.1/ffdec_26.2.1.zip"
    mkdir -p tools/ffdec
    unzip -q /tmp/ffdec.zip -d tools/ffdec
    chmod +x tools/ffdec/ffdec.sh
    rm /tmp/ffdec.zip
else
    echo "FFDec already present."
fi

if [ ! -d "tools/ruffle-web" ]; then
    echo "== Downloading Ruffle self-hosted web build =="
    RUFFLE_URL=$(curl -s https://api.github.com/repos/ruffle-rs/ruffle/releases \
        | grep -m1 "browser_download_url.*web-selfhosted.zip" \
        | sed -E 's/.*"(https[^"]+)".*/\1/')
    if [ -z "$RUFFLE_URL" ]; then
        echo "Could not find a Ruffle web-selfhosted release automatically." >&2
        echo "Download one manually from https://github.com/ruffle-rs/ruffle/releases" >&2
        echo "and unzip it into tools/ruffle-web/" >&2
        exit 1
    fi
    curl -L -o /tmp/ruffle.zip "$RUFFLE_URL"
    mkdir -p tools/ruffle-web
    unzip -q /tmp/ruffle.zip -d tools/ruffle-web
    rm /tmp/ruffle.zip
else
    echo "Ruffle web build already present."
fi

if [ ! -d "venv" ]; then
    echo "== Creating Python virtual environment =="
    python3 -m venv venv
fi

echo "== Installing Python dependencies =="
./venv/bin/pip install --upgrade pip -q
./venv/bin/pip install -r app/requirements.txt -q

echo
echo "Setup complete. Launch the app with: open \"Run Converter.command\""
