#!/usr/bin/env python3
"""Generate tiny synthetic clips for docs and CI. No large files.

Usage (from the repo root, ffmpeg on PATH):

    python examples/media/make_samples.py --out /tmp/rushcut-samples
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


DURATION = 1.2
SIZE = "320x180"
FPS = 24


def _ffmpeg() -> str:
    override = os.environ.get("FFMPEG_BIN")
    if override and os.path.isfile(override):
        return override
    found = shutil.which("ffmpeg")
    if not found:
        raise SystemExit("ffmpeg is not on PATH. Install ffmpeg and retry.")
    return found


def _run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise SystemExit(f"ffmpeg failed ({proc.returncode}): {proc.stderr[-400:]}")


def _color_clip(ffmpeg: str, dest: Path, color: str, frequency: int) -> None:
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s={SIZE}:r={FPS}:d={DURATION}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={frequency}:sample_rate=48000:duration={DURATION}",
            "-shortest",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(dest),
        ]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default=".",
        help="Directory to write clips into (created if missing)",
    )
    args = parser.parse_args(argv)
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    ffmpeg = _ffmpeg()

    talking = out / "talking_head.mp4"
    cam_a = out / "cam_a.mp4"
    cam_b = out / "cam_b.mp4"
    _color_clip(ffmpeg, talking, "0x334455", 440)
    _color_clip(ffmpeg, cam_a, "red", 330)
    _color_clip(ffmpeg, cam_b, "blue", 550)

    edit = {
        "schema": "rushcut.edit/v1",
        "output": {"width": 320, "height": 180, "fps": FPS},
        "join_fade_ms": 0,
        "segments": [{"source": str(talking), "in": 0.0, "out": 0.8}],
    }
    edit_path = out / "talking_head.edit.json"
    edit_path.write_text(json.dumps(edit, indent=2) + "\n", encoding="utf-8")

    payload = {
        "ok": True,
        "out": str(out),
        "duration_seconds": DURATION,
        "files": [str(talking), str(cam_a), str(cam_b), str(edit_path)],
    }
    json.dump(payload, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
