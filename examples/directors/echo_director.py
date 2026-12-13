#!/usr/bin/env python3
"""Minimal out-of-process Rushcut director (JSON-RPC 2.0 over stdio).

Pass it as ``--director exec:"python examples/directors/echo_director.py"``.
It plans one in-source segment, bumps ``version`` on refine, and scores 8/10.
Media is referenced by path only; nothing is read into the JSON.

This file is self-contained so a third-party director can copy the loop
without importing Rushcut.
"""
from __future__ import annotations

import json
import sys
from typing import Any

PROTOCOL = "rushcut.director/v1"
NAME = "echo"


def capabilities(_params: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": NAME,
        "protocol": PROTOCOL,
        "outputs": ["short", "longform"],
        "can_refine": True,
        "can_score": True,
        "can_plan": True,
    }


def _params(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, list):
        merged: dict[str, Any] = {}
        for item in raw:
            if isinstance(item, dict):
                merged.update(item)
        return merged
    if isinstance(raw, dict):
        return dict(raw)
    return {}


def _source(ctx: dict[str, Any], analysis: dict[str, Any]) -> tuple[str, float]:
    sources = analysis.get("sources") or []
    path = ""
    duration = 1.0
    if sources and isinstance(sources[0], dict):
        path = str(sources[0].get("path") or "")
        duration = float(sources[0].get("duration_seconds") or duration)
    inputs = ctx.get("inputs") or ctx.get("media") or []
    if isinstance(inputs, str):
        inputs = [inputs]
    if not path and inputs:
        path = str(inputs[0])
    if analysis.get("path") and not path:
        path = str(analysis["path"])
    if analysis.get("duration_seconds") is not None:
        duration = float(analysis["duration_seconds"])
    return path, max(0.04, duration)


def _length_cap(profile: dict[str, Any], duration: float) -> float:
    cap = duration
    quality = profile.get("quality") or {}
    if isinstance(quality, dict) and quality.get("length_s") is not None:
        cap = min(cap, float(quality["length_s"]))
    shorts = profile.get("shorts") or {}
    if isinstance(shorts, dict) and shorts.get("max_seconds") is not None:
        cap = min(cap, float(shorts["max_seconds"]))
    for output in profile.get("outputs") or []:
        if not isinstance(output, dict):
            continue
        length = output.get("length_s") or {}
        if isinstance(length, dict):
            for key in ("max", "hard_cap", "target"):
                if length.get(key) is not None:
                    cap = min(cap, float(length[key]))
                    break
    return max(0.04, cap)


def plan(params: dict[str, Any]) -> dict[str, Any]:
    ctx = dict(params.get("ctx") or {})
    analysis = dict(params.get("analysis") or {})
    profile = dict(params.get("profile") or {})
    source, duration = _source(ctx, analysis)
    if not source:
        raise ValueError("plan needs ctx.inputs or analysis.sources[].path")
    cap = _length_cap(profile, duration)
    return {
        "schema": "rushcut.edit/v1",
        "version": 1,
        "output": {"preset": "1080p"},
        "join_fade_ms": 8,
        "segments": [{"source": source, "in": 0.0, "out": cap}],
        "x-echo": {"note": "echo director", "source_duration": duration},
    }


def refine(params: dict[str, Any]) -> dict[str, Any]:
    edit = dict(params.get("edit") or {})
    if not edit:
        raise ValueError("refine needs an edit")
    nxt = dict(edit)
    nxt["version"] = int(edit.get("version") or 1) + 1
    extra = dict(edit.get("x-echo") or {})
    feedback = dict(params.get("feedback") or {})
    extra["prompt"] = feedback.get("prompt") or ""
    nxt["x-echo"] = extra
    return nxt


def score(params: dict[str, Any]) -> dict[str, Any]:
    edit = params.get("edit") or {}
    n = len((edit or {}).get("segments") or [])
    return {
        "score": 8.0,
        "reasons": [f"echo: {n} segment(s)", "heuristic placeholder"],
    }


HANDLERS = {
    "capabilities": capabilities,
    "plan": plan,
    "refine": refine,
    "score": score,
}


def handle(message: dict[str, Any]) -> dict[str, Any] | None:
    req_id = message.get("id")
    if message.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Invalid Request"}}
    method = str(message.get("method") or "")
    handler = HANDLERS.get(method)
    if handler is None:
        if req_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    try:
        result = handler(_params(message.get("params")))
    except Exception as exc:
        if req_id is None:
            return None
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
    if req_id is None:
        return None
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def main() -> int:
    print(f"{NAME} director ready ({PROTOCOL})", file=sys.stderr)
    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            sys.stdout.write(
                json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                + "\n"
            )
            sys.stdout.flush()
            continue
        if not isinstance(message, dict):
            sys.stdout.write(
                json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
                + "\n"
            )
            sys.stdout.flush()
            continue
        reply = handle(message)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
