"""Auto-refine: feed failing checks back until the gate passes or gains stop."""
from __future__ import annotations

from os import PathLike
from typing import Any, Callable

Produce = Callable[[dict[str, Any] | None, Any], dict[str, Any]]


def feedback_from_result(result: dict[str, Any] | None) -> dict[str, Any]:
    """Failing check ids and values for a director ``refine`` step."""
    if not result:
        return {"checks": [], "director": None, "version": None}
    failing: list[dict[str, Any]] = []
    for check in result.get("checks") or []:
        if check.get("skipped") or check.get("warned"):
            continue
        if check.get("pass"):
            continue
        failing.append(
            {
                "id": check.get("id"),
                "value": check.get("value"),
                "limit": check.get("limit"),
                "at_s": check.get("at_s"),
                "detail": check.get("detail") or check.get("reason"),
            }
        )
    director = result.get("director")
    if director is None:
        for check in result.get("checks") or []:
            if check.get("id") == "director_score" and not check.get("skipped"):
                director = {
                    "score": check.get("value"),
                    "reason": check.get("reason") or check.get("detail"),
                    "pass": check.get("pass"),
                    "limit": check.get("limit"),
                }
                break
    return {
        "checks": failing,
        "director": director,
        "version": result.get("version"),
        "ok": bool(result.get("ok")),
    }


def _fail_weight(check: dict[str, Any]) -> float:
    if check.get("pass") or check.get("skipped") or check.get("warned"):
        return 0.0
    value = check.get("value")
    limit = check.get("limit")
    try:
        return abs(float(value) - float(limit))
    except (TypeError, ValueError):
        return 1.0


def _rank(result: dict[str, Any]) -> tuple[int, int, float, float]:
    checks = [c for c in (result.get("checks") or []) if not c.get("skipped")]
    n_fail = sum(1 for c in checks if not c.get("pass") and not c.get("warned"))
    weight = sum(_fail_weight(c) for c in checks)
    director = result.get("director") or {}
    score = director.get("score")
    if score is None:
        for check in checks:
            if check.get("id") == "director_score" and check.get("value") is not None:
                score = check.get("value")
                break
    try:
        score_f = float(score)
    except (TypeError, ValueError):
        score_f = -1.0
    passed = 1 if result.get("ok") else 0
    return (passed, -n_fail, score_f, -weight)


def refine_until_pass(
    produce: Produce,
    *,
    max_passes: int = 3,
    min_score: float | None = None,
    initial_feedback: dict[str, Any] | None = None,
    dest: str | PathLike[str] | None = None,
) -> dict[str, Any]:
    """Run ``produce(feedback, version)`` until pass, no gain, or ``max_passes``.

    ``produce`` is the director: it consumes failing check ids/values and
    returns a ``run_checks`` result (or the same shape). Rushcut keeps the
    best version. A later pass that does not beat the best rank stops early.
    ``min_score`` is accepted for callers; pass/fail still comes from ``produce``.
    When ``dest`` is set, the best version's ``report.json`` / ``report.md``
    are written there (not the last attempt).
    """
    _ = min_score
    limit = max(1, int(max_passes))
    feedback = initial_feedback
    version: Any = None
    history: list[dict[str, Any]] = []
    best: dict[str, Any] | None = None
    best_rank: tuple[int, int, float, float] | None = None
    stop_reason = "max_passes"

    for index in range(limit):
        result = produce(feedback, version)
        if not isinstance(result, dict):
            raise TypeError("produce must return a mapping")
        history.append(result)
        rank = _rank(result)
        if best is None or rank > best_rank:
            best = result
            best_rank = rank
        elif index > 0:
            stop_reason = "no_improvement"
            feedback = feedback_from_result(result)
            break
        if result.get("ok"):
            stop_reason = "passed"
            feedback = feedback_from_result(result)
            break
        feedback = feedback_from_result(result)
        version = result.get("version")
        if index == limit - 1:
            stop_reason = "max_passes"

    best = best or (history[-1] if history else {"ok": False, "checks": []})
    report_path = None
    if dest is not None:
        from .check import write_report

        report_path = write_report(best, dest)
    return {
        "ok": bool(best.get("ok")),
        "passed": bool(best.get("ok")),
        "best": best,
        "attempts": len(history),
        "history": history,
        "feedback": feedback_from_result(best),
        "stop_reason": stop_reason,
        "version": best.get("version"),
        "report": best,
        "report_path": report_path,
    }
