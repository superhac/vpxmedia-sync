#!/bin/sh
# Builds dist/vpxmedia-sync (Linux) or dist/vpxmedia-sync.app (macOS) in a
# throwaway virtualenv. PyInstaller builds for the OS it runs on only.
set -eu
cd "$(dirname "$0")"
python3 -m venv .build-venv
.build-venv/bin/pip install -q -r requirements-build.txt
.build-venv/bin/python -m unittest discover -s tests
.build-venv/bin/pyinstaller --clean --noconfirm vpxmedia-sync.spec
if [ "$(uname)" = Darwin ]; then
    dist/vpxmedia-sync.app/Contents/MacOS/vpxmedia-sync --version
else
    dist/vpxmedia-sync --version
fi
