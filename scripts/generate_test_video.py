#!/usr/bin/env python3
"""CLI wrapper for generating a synthetic moving-gradient test video for LumenDMX."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lumen_dmx.demo_video import generate_video, render_frame  # noqa: E402,F401


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic moving-gradient test video for LumenDMX.")
    parser.add_argument("--output", "-o", default="test_visuals.mp4", help="Output video path")
    parser.add_argument("--duration", "-d", type=float, default=12.0, help="Duration in seconds")
    parser.add_argument("--fps", type=int, default=30, help="Frames per second")
    parser.add_argument("--width", type=int, default=640, help="Frame width")
    parser.add_argument("--height", type=int, default=360, help="Frame height")
    args = parser.parse_args()

    saved = generate_video(args.output, args.duration, args.fps, args.width, args.height)
    print(f"Generated synthetic test video: {saved}")


if __name__ == "__main__":
    main()
