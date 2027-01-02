#!/bin/bash
# Double-click launcher for macOS (sets up Python environment once, then opens Light Slide).
# Tip: On first double-click, macOS may ask for confirmation — Right-Click -> Open.

set -e
cd "$(dirname "$0")"

# Prefer Homebrew Python 3.12 / 3.11 if available, otherwise fall back to python3.
if command -v python3.12 >/dev/null 2>&1; then
    PY=python3.12
elif command -v python3.11 >/dev/null 2>&1; then
    PY=python3.11
else
    PY=python3
fi

if [ ! -d ".venv" ]; then
    echo "Setting up Light Slide for first-time use (this takes about a minute)..."
    "$PY" -m venv .venv
    .venv/bin/pip install --upgrade pip >/dev/null
    .venv/bin/pip install -r requirements.txt
fi

exec .venv/bin/python main.py
