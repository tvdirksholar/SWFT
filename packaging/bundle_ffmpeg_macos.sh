#!/bin/bash
# Produces a self-contained ffmpeg for macOS packaging: Homebrew's ffmpeg is
# dynamically linked against Homebrew's own .dylib files, so copying just
# the executable would break on any Mac without Homebrew installed.
# dylibbundler rewrites its dependencies to bundled, relative copies instead.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v ffmpeg >/dev/null 2>&1; then
    echo "ffmpeg not found - run: brew install ffmpeg" >&2
    exit 1
fi
if ! command -v dylibbundler >/dev/null 2>&1; then
    echo "dylibbundler not found - run: brew install dylibbundler" >&2
    exit 1
fi

rm -rf tools/ffmpeg-bin
mkdir -p tools/ffmpeg-bin/bin tools/ffmpeg-bin/libs
cp "$(command -v ffmpeg)" tools/ffmpeg-bin/bin/ffmpeg

dylibbundler -od -b \
    -x tools/ffmpeg-bin/bin/ffmpeg \
    -d tools/ffmpeg-bin/libs \
    -p '@executable_path/../libs/'

echo "Self-contained ffmpeg ready at tools/ffmpeg-bin/bin/ffmpeg"
echo "Remaining dependencies (should be only macOS system frameworks):"
otool -L tools/ffmpeg-bin/bin/ffmpeg | grep -v "@executable_path" | tail -n +2
