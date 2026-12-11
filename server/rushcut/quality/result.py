"""Shared {id, pass, value, limit, at_s} payload for public quality checks."""
from __future__ import annotations

from typing import Any


def check_record(
    check_id: str,
    *,
    passed: bool,
    value: Any,
    limit: Any,
    at_s: float | None = None,
    mode: str = "fail",
    **extra: Any,
) -> dict[str, Any]:
    """One check result. Extra keys are allowed; these five are required."""
    out: dict[str, Any] = {
        "id": check_id,
        "pass": bool(passed),
        "value": value,
        "limit": limit,
        "at_s": at_s,
        "mode": str(mode).lower(),
    }
    out.update(extra)
    return out
