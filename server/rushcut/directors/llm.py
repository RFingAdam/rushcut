"""Optional OpenAI-compatible LLM client for the basic director.

Reads ``RUSHCUT_LLM_BASE_URL``, ``RUSHCUT_LLM_MODEL`` and
``RUSHCUT_LLM_API_KEY`` from the environment only. Keys never come from the
profile. ``llm_post`` is injectable so tests can replay recorded responses.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping

from ..edit.schema import EditError, validate_edit
from ..prompts import load_prompt

ENV_BASE = "RUSHCUT_LLM_BASE_URL"
ENV_MODEL = "RUSHCUT_LLM_MODEL"
ENV_KEY = "RUSHCUT_LLM_API_KEY"
DEFAULT_BASE = "https://api.openai.com/v1"

LlmPost = Callable[[str, dict[str, Any], str, float], dict[str, Any]]

_FENCE = re.compile(r"```(?:json)?\s*(.+?)\s*```", re.DOTALL | re.IGNORECASE)
_SECRET_KEY = re.compile(r"(_key|_token|_secret)$", re.IGNORECASE)


def llm_env() -> dict[str, str]:
    """Model, key and base URL from the process environment only."""
    return {
        "base_url": (os.environ.get(ENV_BASE) or DEFAULT_BASE).strip(),
        "model": (os.environ.get(ENV_MODEL) or "").strip(),
        "api_key": (os.environ.get(ENV_KEY) or "").strip(),
    }


def director_block(profile: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = (profile or {}).get("director") or {}
    return dict(raw) if isinstance(raw, dict) else {}


def director_options(profile: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = director_block(profile).get("options") or {}
    return dict(raw) if isinstance(raw, dict) else {}


def llm_requested(profile: Mapping[str, Any] | None) -> bool:
    """True when the profile asked for the LLM path (``director.model`` set)."""
    model = director_block(profile).get("model")
    if model is None or model is False:
        return False
    if isinstance(model, str) and not model.strip():
        return False
    return True


def llm_ready(profile: Mapping[str, Any] | None) -> bool:
    """LLM path runs only with a profile flag *and* env model + key."""
    if not llm_requested(profile):
        return False
    cfg = llm_env()
    return bool(cfg["model"] and cfg["api_key"])


def chat_url(base_url: str) -> str:
    base = (base_url or DEFAULT_BASE).rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def default_post(url: str, payload: dict[str, Any], api_key: str, timeout: float) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "application/json")
    if api_key:
        request.add_header("Authorization", f"Bearer {api_key}")
    try:
        with urllib.request.urlopen(request, timeout=float(timeout)) as response:
            body = response.read().decode("utf-8")
    except urllib.error.URLError as exc:
        raise ValueError(f"LLM request failed: {exc}") from exc
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        raise ValueError(f"LLM response is not JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("LLM response must be an object")
    return parsed


def dump_json(value: Any) -> str:
    cleaned = _strip_secrets(value)
    return json.dumps(cleaned, sort_keys=True, default=str, ensure_ascii=True)


def _strip_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_secrets(item)
            for key, item in value.items()
            if not _SECRET_KEY.search(str(key))
        }
    if isinstance(value, list):
        return [_strip_secrets(item) for item in value]
    return value


def render_template(template: str, variables: Mapping[str, Any]) -> str:
    text = template
    for key, value in variables.items():
        text = text.replace("{{" + str(key) + "}}", str(value))
    return text


def load_templates(options: Mapping[str, Any] | None) -> tuple[str, str]:
    plan = load_prompt("basic_plan.md")
    refine = load_prompt("basic_refine.md")
    prompt_file = (options or {}).get("prompt_file")
    if isinstance(prompt_file, dict):
        plan_path = prompt_file.get("plan") or prompt_file.get("plan_file")
        refine_path = prompt_file.get("refine") or prompt_file.get("refine_file")
        if plan_path:
            plan = Path(str(plan_path)).read_text(encoding="utf-8")
        if refine_path:
            refine = Path(str(refine_path)).read_text(encoding="utf-8")
        return plan, refine
    if not prompt_file:
        return plan, refine
    path = Path(str(prompt_file))
    if path.is_dir():
        for name in ("basic_plan.md", "plan.md"):
            candidate = path / name
            if candidate.is_file():
                plan = candidate.read_text(encoding="utf-8")
                break
        for name in ("basic_refine.md", "refine.md"):
            candidate = path / name
            if candidate.is_file():
                refine = candidate.read_text(encoding="utf-8")
                break
        return plan, refine
    if path.is_file():
        plan = path.read_text(encoding="utf-8")
    return plan, refine


def parse_edit_payload(content: str) -> dict[str, Any]:
    text = (content or "").strip()
    if not text:
        raise ValueError("LLM returned empty content")
    fenced = _FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            text = text[start : end + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"LLM content is not JSON: {exc}") from exc
    if isinstance(data, list):
        return {"segments": data}
    if not isinstance(data, dict):
        raise ValueError("LLM JSON must be an object or a segment list")
    nested = data.get("edit")
    if isinstance(nested, dict) and "segments" in nested:
        return nested
    return data


def content_from_response(response: Mapping[str, Any]) -> str:
    error = response.get("error")
    if isinstance(error, dict) and error.get("message"):
        raise ValueError(str(error["message"]))
    choices = response.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        raise ValueError("LLM response has no choices")
    message = choices[0].get("message") or {}
    if isinstance(message, dict) and message.get("content") is not None:
        return str(message["content"])
    if choices[0].get("text") is not None:
        return str(choices[0]["text"])
    raise ValueError("LLM choice has no content")


def coerce_edit(
    raw: Mapping[str, Any],
    *,
    source: str,
    mode: str,
    version: int = 1,
) -> dict[str, Any]:
    edit = dict(raw)
    edit["schema"] = edit.get("schema") or "rushcut.edit/v1"
    edit["version"] = int(edit.get("version") or version)
    if not isinstance(edit.get("output"), dict):
        edit["output"] = {"preset": "vertical" if mode == "short" else "1080p"}
    segments = edit.get("segments") or edit.get("clips") or []
    if not isinstance(segments, list):
        raise ValueError("LLM edit.segments must be a list")
    cleaned: list[dict[str, Any]] = []
    for item in segments:
        if not isinstance(item, dict):
            raise ValueError("LLM segment must be an object")
        row = dict(item)
        row["source"] = str(row.get("source") or row.get("path") or source)
        if row.get("in") is None:
            row["in"] = row.get("start", row.get("start_seconds", 0.0))
        if row.get("out") is None:
            row["out"] = row.get("end", row.get("end_seconds"))
        cleaned.append(row)
    edit["segments"] = cleaned
    return validate_edit(edit)


def complete_chat(
    messages: list[dict[str, str]],
    *,
    seed: int,
    timeout_s: float,
    post: LlmPost | None = None,
) -> str:
    cfg = llm_env()
    if not cfg["model"] or not cfg["api_key"]:
        raise ValueError("RUSHCUT_LLM_MODEL and RUSHCUT_LLM_API_KEY are required")
    payload = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": 0,
        "seed": int(seed),
    }
    sender = post or default_post
    response = sender(chat_url(cfg["base_url"]), payload, cfg["api_key"], float(timeout_s))
    return content_from_response(response)


def plan_with_llm(
    *,
    variables: Mapping[str, Any],
    options: Mapping[str, Any] | None,
    source: str,
    mode: str,
    seed: int,
    timeout_s: float,
    post: LlmPost | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Return (edit, report). ``edit`` is None when both attempts fail."""
    plan_template, _ = load_templates(options)
    user = render_template(plan_template, variables)
    messages = [
        {
            "role": "system",
            "content": "You return only JSON for rushcut.edit/v1. No markdown.",
        },
        {"role": "user", "content": user},
    ]
    last_reason = "invalid LLM output"
    for attempt in range(2):
        content = ""
        try:
            content = complete_chat(messages, seed=seed, timeout_s=timeout_s, post=post)
            raw = parse_edit_payload(content)
            edit = coerce_edit(raw, source=source, mode=mode, version=1)
            return edit, {
                "planner": "llm",
                "fallback": False,
                "retries": attempt,
                "reason": None,
            }
        except (ValueError, EditError, KeyError, TypeError, OSError) as exc:
            last_reason = str(exc)
            if attempt == 0:
                messages.append({"role": "assistant", "content": content or last_reason})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Return only valid rushcut.edit/v1 JSON with "
                            "segments[].source, in, out. Previous output was invalid: "
                            + last_reason
                        ),
                    }
                )
    return None, {
        "planner": "heuristic",
        "fallback": True,
        "retries": 1,
        "reason": last_reason,
    }


def refine_with_llm(
    *,
    variables: Mapping[str, Any],
    options: Mapping[str, Any] | None,
    source: str,
    mode: str,
    version: int,
    seed: int,
    timeout_s: float,
    post: LlmPost | None = None,
) -> dict[str, Any] | None:
    _, refine_template = load_templates(options)
    user = render_template(refine_template, variables)
    messages = [
        {
            "role": "system",
            "content": "You return only JSON for rushcut.edit/v1. No markdown.",
        },
        {"role": "user", "content": user},
    ]
    try:
        content = complete_chat(messages, seed=seed, timeout_s=timeout_s, post=post)
        raw = parse_edit_payload(content)
        return coerce_edit(raw, source=source, mode=mode, version=version)
    except (ValueError, EditError, KeyError, TypeError, OSError):
        return None
