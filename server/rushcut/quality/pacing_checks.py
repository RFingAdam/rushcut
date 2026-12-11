"""Dead-air and first-speech checks. Reuse analysis.pacing word gaps."""
from __future__ import annotations

from typing import Any

from ..analysis.pacing import pacing_from_words
from .result import check_record

DEFAULT_MAX_DEAD_AIR_S = 8.0
DEFAULT_HOOK_WITHIN_S = 3.0


def _words(speech: Any) -> list[dict[str, Any]]:
    if speech is None:
        return []
    if isinstance(speech, list):
        return [w for w in speech if isinstance(w, dict)]
    if isinstance(speech, dict):
        if isinstance(speech.get("words"), list):
            return [w for w in speech["words"] if isinstance(w, dict)]
        if any(k in speech for k in ("start_seconds", "s", "start")):
            return [speech]
    return []


def check_dead_air(
    speech: Any,
    *,
    duration_seconds: float,
    max_dead_air_s: float = DEFAULT_MAX_DEAD_AIR_S,
    mode: str = "fail",
) -> dict[str, Any]:
    """Fail when a gap with no transcribed word exceeds ``max_dead_air_s``."""
    if str(mode).lower() == "off":
        return check_record(
            "dead_air",
            passed=True,
            value=0,
            limit=float(max_dead_air_s),
            mode="off",
            skipped=True,
        )
    words = _words(speech)
    metrics = pacing_from_words(
        words,
        duration_seconds,
        dead_threshold_s=float(max_dead_air_s),
        wpm_min=None,
    )
    if not metrics.get("ok"):
        return check_record(
            "dead_air",
            passed=False,
            value=None,
            limit=float(max_dead_air_s),
            mode=mode,
            error=metrics.get("error"),
            detail=metrics.get("error"),
        )
    longest = metrics.get("longest_gap") or {}
    value = float(longest.get("seconds") or 0.0)
    at_s = longest.get("start_s")
    passed = value < float(max_dead_air_s) or not metrics.get("dead_stretches")
    # Inclusive: a gap of exactly max_dead_air_s is a dead stretch.
    if metrics.get("dead_stretches"):
        worst = max(metrics["dead_stretches"], key=lambda d: d["seconds"])
        value = float(worst["seconds"])
        at_s = worst.get("start_s")
        passed = False
    return check_record(
        "dead_air",
        passed=passed,
        value=round(value, 3),
        limit=float(max_dead_air_s),
        at_s=None if at_s is None else round(float(at_s), 3),
        mode=mode,
        dead_stretches=metrics.get("dead_stretches") or [],
        detail=None if passed else f"dead air {value:.2f}s > {max_dead_air_s:g}s",
    )


def check_first_speech(
    speech: Any,
    *,
    hook_within_s: float = DEFAULT_HOOK_WITHIN_S,
    mode: str = "fail",
) -> dict[str, Any]:
    """Shorts hook: first transcribed word must start within ``hook_within_s``."""
    if str(mode).lower() == "off":
        return check_record(
            "first_speech",
            passed=True,
            value=0,
            limit=float(hook_within_s),
            mode="off",
            skipped=True,
        )
    words = _words(speech)
    starts: list[float] = []
    for word in words:
        raw = word.get("start_seconds", word.get("s", word.get("start")))
        try:
            starts.append(float(raw))
        except (TypeError, ValueError):
            continue
    if not starts:
        return check_record(
            "first_speech",
            passed=False,
            value=None,
            limit=float(hook_within_s),
            mode=mode,
            detail="no speech",
        )
    at_s = min(starts)
    passed = at_s <= float(hook_within_s)
    return check_record(
        "first_speech",
        passed=passed,
        value=round(at_s, 3),
        limit=float(hook_within_s),
        at_s=round(at_s, 3),
        mode=mode,
        detail=None if passed else f"first speech at {at_s:.2f}s > {hook_within_s:g}s",
    )
