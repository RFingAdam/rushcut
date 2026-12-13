"""Normalize director return values to plain JSON-ready dicts."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
from typing import Any

from ..edit.schema import EditError, validate_edit
from .errors import DirectorError
from .protocol import DIRECTOR_PROTOCOL


def as_mapping(value: Any, *, what: str) -> dict[str, Any]:
    if value is None:
        return {}
    if is_dataclass(value) and not isinstance(value, type):
        value = asdict(value)
    elif hasattr(value, "model_dump"):
        value = value.model_dump(by_alias=True, mode="json")
    if isinstance(value, Mapping):
        return dict(value)
    raise DirectorError(f"director {what} must be an object")


def as_caps(value: Any, *, default_name: str = "") -> dict[str, Any]:
    raw = as_mapping(value, what="capabilities()")
    outputs = raw.get("outputs") or []
    if isinstance(outputs, str):
        outputs = [outputs]
    if not isinstance(outputs, list):
        raise DirectorError("director capabilities().outputs must be a list")
    name = str(raw.get("name") or default_name or "").strip()
    if not name:
        raise DirectorError("director capabilities() needs a name")
    out = dict(raw)
    out["name"] = name
    out["protocol"] = str(raw.get("protocol") or DIRECTOR_PROTOCOL)
    out["outputs"] = [str(item) for item in outputs]
    out["can_refine"] = bool(raw.get("can_refine"))
    out["can_score"] = bool(raw.get("can_score"))
    if "can_plan" in raw:
        out["can_plan"] = bool(raw.get("can_plan"))
    return out


def unwrap_edit(value: Any, *, method: str) -> dict[str, Any]:
    """Accept a bare edit.json or ``{\"edit\": ...}`` (JSON-RPC wrappers)."""
    raw = as_mapping(value, what=f"{method} result")
    nested = raw.get("edit")
    if isinstance(nested, dict) and not any(key in raw for key in ("segments", "clips")):
        raw = nested
    return raw


def require_edit(value: Any, *, method: str) -> dict[str, Any]:
    raw = unwrap_edit(value, method=method)
    try:
        return validate_edit(raw)
    except EditError as exc:
        raise DirectorError(f"director returned invalid edit.json: {exc}") from exc


def unwrap_score(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        score = float(value)
        if not 0 <= score <= 10:
            raise DirectorError("director score must be in 0..10")
        return {"score": score, "reasons": []}
    raw = as_mapping(value, what="score() result")
    if "score" not in raw:
        raise DirectorError("director score() must return {score, reasons}")
    try:
        score = float(raw["score"])
    except (TypeError, ValueError) as exc:
        raise DirectorError("director score must be a number") from exc
    if not 0 <= score <= 10:
        raise DirectorError("director score must be in 0..10")
    out = dict(raw)
    out["score"] = score
    reasons = out.get("reasons") or []
    if isinstance(reasons, str):
        reasons = [reasons]
    if not isinstance(reasons, list):
        raise DirectorError("director score reasons must be a list")
    out["reasons"] = [str(item) for item in reasons]
    return out
