#!/usr/bin/env python3
"""Generate tiny synthetic clips for docs and CI. No large files.

Usage (from the repo root, ffmpeg on PATH):

    python examples/media/make_samples.py --out /tmp/rushcut-samples

Writes, all 320x180 at 24 fps with a sine tone for audio:

- ``talking_head.mp4``, ``cam_a.mp4``, ``cam_b.mp4``: 1.2 s clips
- ``talking_head.edit.json``: a one-segment edit for ``rushcut apply``
- ``takes.mp4`` + ``takes.words.json``: 20 s, four 3 s "takes" of tone
  with 2 s of silence between them, and a word list that matches, for
  ``rushcut run --transcript`` and ``rushcut refine`` examples
- ``mic.wav``: the takes' audio as a separate mono mic track, for
  ``--input mic=mic.wav``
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
TAKES = 4
TAKE_SECONDS = 3.0
GAP_SECONDS = 2.0
WORDS_PER_TAKE = 6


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


def _takes_audio() -> tuple[str, float]:
    """A lavfi tone that is on during each take and silent in the gaps."""
    period = TAKE_SECONDS + GAP_SECONDS
    total = TAKES * period
    graph = (
        f"sine=frequency=440:sample_rate=48000:duration={total},"
        f"volume=volume=0:enable='gte(mod(t,{period}),{TAKE_SECONDS})'"
    )
    return graph, total


def _takes_clip(ffmpeg: str, dest: Path) -> float:
    audio, total = _takes_audio()
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x445566:s={SIZE}:r={FPS}:d={total}",
            "-f",
            "lavfi",
            "-i",
            audio,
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
    return total


def _takes_mic(ffmpeg: str, dest: Path) -> None:
    """The takes' audio on its own, as a separate mono mic recording would be."""
    audio, _ = _takes_audio()
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            audio,
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(dest),
        ]
    )


def _takes_words() -> list[dict[str, object]]:
    """Evenly spaced words inside each take; the last word of a take ends a sentence."""
    step = TAKE_SECONDS / WORDS_PER_TAKE
    words: list[dict[str, object]] = []
    for take in range(TAKES):
        start = take * (TAKE_SECONDS + GAP_SECONDS)
        for i in range(WORDS_PER_TAKE):
            text = f"take{take + 1}word{i + 1}"
            if i == WORDS_PER_TAKE - 1:
                text += "."
            words.append(
                {
                    "word": text,
                    "start_seconds": round(start + i * step, 3),
                    "end_seconds": round(start + (i + 1) * step - 0.05, 3),
                }
            )
    return words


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

    takes = out / "takes.mp4"
    takes_duration = _takes_clip(ffmpeg, takes)
    mic = out / "mic.wav"
    _takes_mic(ffmpeg, mic)
    takes_words = out / "takes.words.json"
    takes_words.write_text(
        json.dumps({"words": _takes_words()}, indent=2) + "\n", encoding="utf-8"
    )

    payload = {
        "ok": True,
        "out": str(out),
        "duration_seconds": DURATION,
        "takes_duration_seconds": takes_duration,
        "files": [
            str(talking),
            str(cam_a),
            str(cam_b),
            str(edit_path),
            str(mic),
            str(takes),
            str(takes_words),
        ],
    }
    json.dump(payload, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
