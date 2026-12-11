"""Captions must sit inside the platform (16:9 / 9:16) safe rectangle."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from .result import check_record

# Fractions of frame. 9:16 keeps copy out of the typical Shorts chrome.
SAFE_AREAS = {
    "9:16": {"left": 0.03, "right": 0.03, "top": 0.10, "bottom": 0.20},
    "16:9": {"left": 0.05, "right": 0.05, "top": 0.05, "bottom": 0.10},
}

_POS_RE = re.compile(r"\\pos\(\s*([0-9.]+)\s*,\s*([0-9.]+)\s*\)")


def _aspect_key(play_x: int, play_y: int) -> str:
    if play_y > play_x:
        return "9:16"
    return "16:9"


def _parse_ass_map(header: str, line: str) -> dict[str, str]:
    names = [p.strip() for p in header.split(",")]
    # Style: Name, ...  / Dialogue: Layer, ...
    payload = line.split(":", 1)[1].strip()
    parts = payload.split(",", len(names) - 1)
    return {names[i]: parts[i].strip() if i < len(parts) else "" for i in range(len(names))}


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _boxes_from_ass(text: str) -> tuple[int, int, int, list[dict[str, float]]]:
    play_x = 1920
    play_y = 1080
    fontsize = 48
    style_fmt = ""
    event_fmt = ""
    styles: dict[str, dict[str, str]] = {}
    boxes: list[dict[str, float]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.lower().startswith("playresx:"):
            play_x = _int(line.split(":", 1)[1], play_x)
        elif line.lower().startswith("playresy:"):
            play_y = _int(line.split(":", 1)[1], play_y)
        elif line.lower().startswith("format:") and "fontname" in line.lower():
            style_fmt = line.split(":", 1)[1].strip()
        elif line.lower().startswith("format:") and "effect" in line.lower():
            event_fmt = line.split(":", 1)[1].strip()
        elif line.lower().startswith("style:") and style_fmt:
            row = _parse_ass_map(style_fmt, line)
            styles[row.get("Name") or "Default"] = row
        elif line.lower().startswith("dialogue:") and event_fmt:
            row = _parse_ass_map(event_fmt, line)
            style = styles.get(row.get("Style") or "Default") or {}
            fontsize = _int(style.get("Fontsize"), 48)
            align = _int(style.get("Alignment"), 2)
            margin_l = _int(row.get("MarginL")) or _int(style.get("MarginL"))
            margin_r = _int(row.get("MarginR")) or _int(style.get("MarginR"))
            margin_v = _int(row.get("MarginV")) or _int(style.get("MarginV"))
            body = row.get("Text") or ""
            pos = _POS_RE.search(body)
            if pos:
                x = float(pos.group(1))
                y = float(pos.group(2))
                boxes.append(
                    {
                        "x0": x - fontsize,
                        "y0": y - fontsize,
                        "x1": x + fontsize,
                        "y1": y + fontsize,
                    }
                )
                continue
            if align in {7, 8, 9}:
                y0 = float(margin_v)
                y1 = y0 + fontsize
            elif align in {4, 5, 6}:
                mid = play_y / 2.0
                y0 = mid - fontsize / 2.0
                y1 = mid + fontsize / 2.0
            else:
                y1 = float(play_y - margin_v)
                y0 = y1 - fontsize
            if align in {1, 4, 7}:
                x0 = float(margin_l)
                x1 = x0 + play_x * 0.5
            elif align in {3, 6, 9}:
                x1 = float(play_x - margin_r)
                x0 = x1 - play_x * 0.5
            else:
                x0 = float(margin_l)
                x1 = float(play_x - margin_r)
            boxes.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1})
    return play_x, play_y, fontsize, boxes


def check_caption_safe_area(
    captions: str | os.PathLike[str] | dict[str, Any] | None,
    *,
    play_res: tuple[int, int] | None = None,
    safe: dict[str, float] | None = None,
    mode: str = "fail",
) -> dict[str, Any]:
    """Pass when ASS cues sit inside the platform safe area. SRT has no position."""
    if str(mode).lower() == "off":
        return check_record(
            "caption_safe_area",
            passed=True,
            value=0,
            limit=0,
            mode="off",
            skipped=True,
        )
    if captions is None:
        return check_record(
            "caption_safe_area",
            passed=True,
            value=0,
            limit=0,
            mode=mode,
            skipped=True,
            note="no captions",
        )
    text = ""
    path = None
    if isinstance(captions, dict):
        text = str(captions.get("ass") or captions.get("text") or "")
        path = captions.get("path")
    else:
        path = str(captions)
        candidate = os.fspath(captions)
        if os.path.isfile(candidate):
            text = Path(candidate).read_text(encoding="utf-8")
            if candidate.lower().endswith(".srt"):
                return check_record(
                    "caption_safe_area",
                    passed=True,
                    value=0,
                    limit=0,
                    mode=mode,
                    skipped=True,
                    note="SRT has no layout; pass ASS for a safe-area check",
                    path=os.path.abspath(candidate),
                )
        else:
            text = candidate
    play_x, play_y, _fontsize, boxes = _boxes_from_ass(text)
    if play_res:
        play_x, play_y = int(play_res[0]), int(play_res[1])
    if not boxes:
        return check_record(
            "caption_safe_area",
            passed=False,
            value=1,
            limit=0,
            mode=mode,
            detail="no ASS cues",
            path=os.path.abspath(path) if path and os.path.isfile(str(path)) else path,
        )
    area = dict(SAFE_AREAS[_aspect_key(play_x, play_y)])
    if safe:
        area.update(safe)
    sx0 = area["left"] * play_x
    sy0 = area["top"] * play_y
    sx1 = play_x * (1.0 - area["right"])
    sy1 = play_y * (1.0 - area["bottom"])
    overflow = 0.0
    at_s = 0.0
    for box in boxes:
        dx = max(0.0, sx0 - box["x0"], box["x1"] - sx1)
        dy = max(0.0, sy0 - box["y0"], box["y1"] - sy1)
        amount = max(dx / play_x, dy / play_y)
        if amount > overflow:
            overflow = amount
    passed = overflow <= 1e-6
    return check_record(
        "caption_safe_area",
        passed=passed,
        value=round(overflow, 4),
        limit=0,
        at_s=at_s if not passed else None,
        mode=mode,
        safe_area=area,
        play_x=play_x,
        play_y=play_y,
        detail=None if passed else f"captions overflow the {_aspect_key(play_x, play_y)} safe area by {overflow:.3f}",
        path=os.path.abspath(path) if path and os.path.isfile(str(path)) else path,
    )
