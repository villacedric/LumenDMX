"""Bundle-safe path resolution for both source runs and frozen PyInstaller apps.

When launched as a macOS `.app` bundle or Windows `.exe`, the working directory
is often read-only (e.g. `/` on macOS). Always store user-generated files such as
demo videos and presets inside `app_data_dir()` (`~/Documents/LumenDMX`).
"""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller / frozen executable."""
    return bool(getattr(sys, "frozen", False))


def resource_path(relative_path: str) -> Path:
    """Resolve a bundled read-only asset relative to the app root or PyInstaller `_MEIPASS`."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        base = Path(sys._MEIPASS)  # type: ignore[attr-defined]
    else:
        base = Path(__file__).resolve().parent.parent
    return base / relative_path


def app_data_dir() -> Path:
    """Return a writable per-user directory for saved slides, config, and generated demo videos."""
    docs = Path.home() / "Documents" / "LumenDMX"
    try:
        docs.mkdir(parents=True, exist_ok=True)
        return docs
    except OSError:
        fallback = Path.home() / ".lumendmx"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def slides_dir() -> Path:
    """Directory for saved slide decks (with associated zones and analysis settings)."""
    folder = app_data_dir() / "Slides"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def presets_dir() -> Path:
    """Legacy directory for older preset files (kept for backward-compatible migration)."""
    folder = app_data_dir() / "Presets"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def app_state_path() -> Path:
    """Path to the persisted application configuration file (output, fixtures, zones, slides)."""
    return app_data_dir() / "config.json"
