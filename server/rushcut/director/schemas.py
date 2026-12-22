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


_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list, tuple),
    "string": (str,),
    "number": (int, float),
    "integer": (int,),
    "boolean": (bool,),
}


def _type_ok(value: Any, kind: Any) -> bool:
    kinds = kind if isinstance(kind, list) else [kind]
    for name in kinds:
        if name == "null" and value is None:
            return True
        allowed = _TYPES.get(str(name))
        if allowed is None:
            return True
        if isinstance(value, bool) and name in {"number", "integer"}:
            continue
        if isinstance(value, allowed):
            return True
    return False


def validate_feedback(document: Any) -> list[str]:
    """Check a Feedback document against ``feedback.schema.json``. Returns problems.

    Covers what the schema says: an object, and each listed property of the
    declared type (``items`` types for arrays). No ``jsonschema`` dependency.
    """
    schema = feedback_schema()
    if not isinstance(document, dict):
        return ["feedback must be an object"]
    problems: list[str] = []
    for key, rule in (schema.get("properties") or {}).items():
        if key not in document or not isinstance(rule, dict) or "type" not in rule:
            continue
        value = document[key]
        if not _type_ok(value, rule["type"]):
            problems.append(f"feedback.{key} must be {rule['type']}")
            continue
        items = rule.get("items")
        if isinstance(items, dict) and "type" in items and isinstance(value, (list, tuple)):
            for i, item in enumerate(value):
                if not _type_ok(item, items["type"]):
                    problems.append(f"feedback.{key}[{i}] must be {items['type']}")
    return problems
