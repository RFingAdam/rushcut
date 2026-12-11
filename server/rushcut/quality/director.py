"""Optional director 0-10 score. Public Rushcut does not implement scoring."""
from __future__ import annotations

from typing import Any

from .result import check_record

DEFAULT_MIN_SCORE = 8.0


def check_director_score(
    score: float | int | None,
    *,
    min_score: float = DEFAULT_MIN_SCORE,
    reason: str | None = None,
    mode: str = "fail",
) -> dict[str, Any]:
    """Pass when a director score is present and ``score >= min_score``."""
    if str(mode).lower() == "off":
        return check_record(
            "director_score",
            passed=True,
            value=score,
            limit=float(min_score),
            mode="off",
            skipped=True,
            reason=reason,
        )
    if score is None:
        return check_record(
            "director_score",
            passed=True,
            value=None,
            limit=float(min_score),
            mode=mode,
            skipped=True,
            note="no director score",
            reason=reason,
        )
    value = float(score)
    passed = value >= float(min_score)
    return check_record(
        "director_score",
        passed=passed,
        value=value,
        limit=float(min_score),
        mode=mode,
        reason=reason,
        detail=None if passed else f"score {value:g} < min_score {min_score:g}" + (f": {reason}" if reason else ""),
    )
