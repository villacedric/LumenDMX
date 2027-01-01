#!/usr/bin/env python3
"""Entry point for the Light Slide desktop application."""

from __future__ import annotations

import argparse
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from lumen_dmx.paths import resource_path
from lumen_dmx.ui import MainWindow
from lumen_dmx.ui.theme import DARK_CONSOLE_QSS


def main() -> int:
    parser = argparse.ArgumentParser(description="Light Slide — Video to DMX Lighting")
    parser.add_argument("--video", "-v", default="", help="Optional path to a video file to load on startup")
    # Use parse_known_args() so macOS Finder launch flags (e.g. -psn_0_*) never crash the app.
    args, _ = parser.parse_known_args()

    app = QApplication(sys.argv)
    app.setApplicationName("Light Slide")
    app.setOrganizationName("Light Slide")
    app.setStyleSheet(DARK_CONSOLE_QSS)

    icon_file = resource_path("assets/lumen_dmx_icon.png")
    if icon_file.exists():
        app.setWindowIcon(QIcon(str(icon_file)))

    window = MainWindow(initial_video=args.video)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
