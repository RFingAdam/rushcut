"""YouTube chapter rules: first at 0:00, each at least 10 s."""
from __future__ import annotations

from typing import Any

from ..formats.planner import CHAPTER_MIN_SECONDS, validate_chapters
from .result import check_record


def _normalize(chapters: Any) -> list[dict[str, Any]]:
    if chapters is None:
        return []
    if isinstance(chapters, dict):
        inner = chapters.get("chapters") or chapters.get("markers") or []
        return _normalize(inner)
    rows: list[dict[str, Any]] = []
    for item in chapters:
        if isinstance(item, dict):
            t = item.get("t_sec", item.get("t", item.get("start_seconds", item.get("start"))))
            title = item.get("title") or item.get("name") or item.get("label") or ""
            try:
                rows.append({"t_sec": float(t), "title": str(title)})
            except (TypeError, ValueError):
                continue
        elif isinstance(item, (int, float)):
            rows.append({"t_sec": float(item), "title": ""})
    rows.sort(key=lambda r: r["t_sec"])
    return rows


def check_chapters(
    chapters: Any,
    *,
    total_seconds: float | None = None,
    min_length_s: float = CHAPTER_MIN_SECONDS,
    min_count: int = 3,
    mode: str = "fail",
) -> dict[str, Any]:
    """YouTube-valid chapters. Skipped when no chapter list is provided."""
    if str(mode).lower() == "off":
        return check_record(
            "chapters",
            passed=True,
            value=0,
            limit=0,
            mode="off",
            skipped=True,
        )
    rows = _normalize(chapters)
    if not rows:
        return check_record(
            "chapters",
            passed=True,
            value=0,
            limit=0,
            mode=mode,
            skipped=True,
            note="no chapters",
        )
    checked = validate_chapters(
        rows,
        total_seconds=total_seconds,
        min_count=min_count,
        min_length_s=float(min_length_s),
    )
    problems = list(checked.get("problems") or [])
    at_s = rows[0]["t_sec"] if rows and rows[0]["t_sec"] != 0.0 else None
    return check_record(
        "chapters",
        passed=bool(checked.get("valid")),
        value=len(problems),
        limit=0,
        at_s=at_s,
        mode=mode,
        problems=problems,
        detail="; ".join(problems) or None,
    )
