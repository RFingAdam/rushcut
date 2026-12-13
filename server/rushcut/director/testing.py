"""Conformance kit: run a director against synthetic (or given) media.

Asserts a valid edit.json, every segment inside its source, length limits
from the profile, and that refine returns a new version.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping

from ..analysis.probe import probe_media
from ..edit.apply import expected_duration
from ..edit.schema import EditError, validate_edit
from ..quality.result import check_record
from .discover import load_director
from .errors import DirectorError
from .protocol import Director


def _length_limit(profile: Mapping[str, Any] | None) -> float | None:
    if not profile:
        return None
    caps: list[float] = []
    quality = profile.get("quality") or {}
    if isinstance(quality, dict) and quality.get("length_s") is not None:
        caps.append(float(quality["length_s"]))
    shorts = profile.get("shorts") or {}
    if isinstance(shorts, dict) and shorts.get("max_seconds") is not None:
        caps.append(float(shorts["max_seconds"]))
    for output in profile.get("outputs") or []:
        if not isinstance(output, dict):
            continue
        length = output.get("length_s") or {}
        if isinstance(length, dict):
            for key in ("max", "hard_cap", "target"):
                if length.get(key) is not None:
                    caps.append(float(length[key]))
                    break
        elif isinstance(length, (int, float)):
            caps.append(float(length))
    return min(caps) if caps else None


def _analysis_for(media_path: str) -> dict[str, Any]:
    probe = probe_media(media_path)
    if not probe.get("ok"):
        raise DirectorError(probe.get("error") or f"could not probe {media_path}")
    duration = float(probe.get("duration_seconds") or 0.0)
    return {
        "schema": "rushcut.analysis/v1",
        "path": os.path.abspath(media_path),
        "duration_seconds": duration,
        "sources": [
            {
                "path": os.path.abspath(media_path),
                "duration_seconds": duration,
                "width": probe.get("width"),
                "height": probe.get("height"),
                "fps": probe.get("fps"),
            }
        ],
        "probe": {k: probe.get(k) for k in ("duration_seconds", "width", "height", "fps", "has_audio")},
    }


def _source_duration(path: str, analysis: Mapping[str, Any]) -> float | None:
    abs_path = os.path.abspath(path)
    for source in analysis.get("sources") or []:
        if isinstance(source, dict) and os.path.abspath(str(source.get("path") or "")) == abs_path:
            if source.get("duration_seconds") is not None:
                return float(source["duration_seconds"])
    if os.path.isfile(path):
        probe = probe_media(path)
        if probe.get("ok") and probe.get("duration_seconds") is not None:
            return float(probe["duration_seconds"])
    return None


def _check_segments(edit: Mapping[str, Any], analysis: Mapping[str, Any]) -> dict[str, Any]:
    violations: list[dict[str, Any]] = []
    for i, segment in enumerate(edit.get("segments") or []):
        source = str(segment.get("source") or "")
        start = float(segment.get("in") or 0.0)
        end = float(segment.get("out") or 0.0)
        duration = _source_duration(source, analysis)
        if start < -1e-6:
            violations.append({"index": i, "field": "in", "value": start, "detail": "in < 0"})
        if duration is not None and end - duration > 0.05:
            violations.append(
                {
                    "index": i,
                    "field": "out",
                    "value": end,
                    "limit": duration,
                    "detail": "out past source end",
                }
            )
        if end <= start:
            violations.append({"index": i, "field": "out", "value": end, "detail": "out <= in"})
    return check_record(
        "segments_in_source",
        passed=not violations,
        value=len(violations),
        limit=0,
        violations=violations,
    )


def _check_length(edit: Mapping[str, Any], profile: Mapping[str, Any] | None) -> dict[str, Any]:
    cap = _length_limit(profile)
    if cap is None:
        return check_record("length_limit", passed=True, value=None, limit=None, skipped=True)
    try:
        length = expected_duration(dict(edit))
    except (KeyError, TypeError, ValueError):
        length = sum(
            max(0.0, float(seg.get("out") or 0) - float(seg.get("in") or 0))
            for seg in (edit.get("segments") or [])
        )
    return check_record(
        "length_limit",
        passed=length <= cap + 0.05,
        value=length,
        limit=cap,
    )


def run_conformance(
    director: Director | str | type,
    *,
    media_path: str | os.PathLike[str],
    profile: Mapping[str, Any] | None = None,
    run_dir: str | os.PathLike[str] | None = None,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """Exercise ``plan`` / ``refine`` / ``score`` and return a check report."""
    media = os.path.abspath(str(media_path))
    work = Path(run_dir) if run_dir else Path(media).parent
    work.mkdir(parents=True, exist_ok=True)
    profile_map = dict(profile or {})
    analysis = _analysis_for(media)
    ctx = {
        "run_dir": str(work),
        "workdir": str(work),
        "inputs": [media],
        "timeout_s": timeout_s,
    }
    loaded: Any = None
    own = isinstance(director, str)
    checks: list[dict[str, Any]] = []
    edit: dict[str, Any] | None = None
    refined: dict[str, Any] | None = None
    score: dict[str, Any] | None = None
    error: str | None = None
    try:
        loaded = load_director(director, run_dir=str(work), timeout_s=timeout_s) if own else director
        caps = dict(loaded.capabilities())
        edit = loaded.plan(ctx, analysis, profile_map)
        try:
            validated = validate_edit(edit)
            edit = validated
            checks.append(check_record("valid_edit", passed=True, value=len(validated["segments"]), limit=1))
        except EditError as exc:
            checks.append(
                check_record("valid_edit", passed=False, value=None, limit=1, detail=str(exc))
            )
            raise
        checks.append(_check_segments(edit, analysis))
        checks.append(_check_length(edit, profile_map))
        feedback = {
            "prompt": "conformance: return a new version",
            "hints": {},
            "gate_report": {"ok": False, "checks": [c for c in checks if not c.get("pass")]},
        }
        refined = loaded.refine(ctx, edit, feedback)
        try:
            refined = validate_edit(refined)
            checks.append(check_record("valid_refine", passed=True, value=refined.get("version"), limit=None))
        except EditError as exc:
            checks.append(check_record("valid_refine", passed=False, value=None, limit=None, detail=str(exc)))
            raise
        plan_ver = edit.get("version")
        ref_ver = refined.get("version")
        new_version = plan_ver is not None and ref_ver is not None and plan_ver != ref_ver
        checks.append(
            check_record(
                "refine_version",
                passed=bool(new_version),
                value=ref_ver,
                limit=plan_ver,
                detail=None if new_version else "refine must return a new version",
            )
        )
        if caps.get("can_score"):
            score = loaded.score(ctx, refined, [])
            ok_score = score is not None and 0 <= float(score.get("score")) <= 10
            checks.append(
                check_record(
                    "score_range",
                    passed=bool(ok_score),
                    value=None if score is None else score.get("score"),
                    limit=[0, 10],
                )
            )
    except (DirectorError, EditError, OSError, ValueError, TypeError) as exc:
        error = str(exc)
        if not any(c.get("id") == "valid_edit" for c in checks):
            checks.append(check_record("valid_edit", passed=False, value=None, limit=1, detail=error))
    finally:
        if own and loaded is not None:
            close = getattr(loaded, "close", None)
            if callable(close):
                close()
    passed = all(c.get("pass") or c.get("skipped") for c in checks) and error is None
    return {
        "ok": passed,
        "passed": passed,
        "checks": checks,
        "edit": edit,
        "refined": refined,
        "score": score,
        "analysis": analysis,
        "error": error,
        "run_dir": str(work),
    }
