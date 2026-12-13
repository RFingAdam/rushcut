"""Load the published JSON Schemas shipped next to this package."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_DIR = Path(__file__).resolve().parent


def _load(name: str) -> dict[str, Any]:
    path = _DIR / name
    with open(path, encoding="utf-8") as fh:
        payload = json.load(fh)
    if not isinstance(payload, dict):
        raise ValueError(f"{name}: schema root must be an object")
    return payload


def analysis_schema() -> dict[str, Any]:
    """JSON Schema for the Analysis document passed to ``plan``."""
    return _load("analysis.schema.json")


def feedback_schema() -> dict[str, Any]:
    """JSON Schema for the Feedback document passed to ``refine``."""
    return _load("feedback.schema.json")


def quality_score_schema() -> dict[str, Any]:
    """JSON Schema for the QualityScore document returned by ``score``."""
    return _load("quality_score.schema.json")


def capabilities_schema() -> dict[str, Any]:
    """JSON Schema for DirectorCaps returned by ``capabilities``."""
    return _load("capabilities.schema.json")
