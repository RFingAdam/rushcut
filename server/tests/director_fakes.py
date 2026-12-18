"""In-process director used by unit tests (python: discovery)."""
from __future__ import annotations

from typing import Any


class FakeDirector:
    """Plans a single in-source segment and bumps version on refine."""

    name = "fake"

    def __init__(self) -> None:
        self.plans = 0
        self.refines = 0
        self.scores = 0

    def capabilities(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "protocol": "rushcut.director/v1",
            "outputs": ["short", "longform"],
            "can_refine": True,
            "can_score": True,
        }

    def plan(self, ctx: Any, analysis: Any, profile: Any) -> dict[str, Any]:
        self.plans += 1
        source, duration = _source(ctx, analysis)
        cap = _length_cap(profile, duration)
        return {
            "schema": "rushcut.edit/v1",
            "version": 1,
            "output": {"preset": "1080p"},
            "segments": [{"source": source, "in": 0.0, "out": cap}],
            "x-fake": {"planned": True},
        }

    def refine(self, ctx: Any, edit: Any, feedback: Any) -> dict[str, Any]:
        self.refines += 1
        nxt = dict(edit)
        nxt["version"] = int(edit.get("version") or 1) + 1
        nxt["x-fake"] = {**(edit.get("x-fake") or {}), "prompt": (feedback or {}).get("prompt")}
        return nxt

    def score(self, ctx: Any, edit: Any, renders: Any) -> dict[str, Any]:
        self.scores += 1
        return {"score": 8.0, "reasons": ["fake heuristic"]}


def _source(ctx: Any, analysis: Any) -> tuple[str, float]:
    ctx = ctx or {}
    analysis = analysis or {}
    inputs = ctx.get("inputs") or ctx.get("media") or []
    if isinstance(inputs, str):
        inputs = [inputs]
    sources = analysis.get("sources") or []
    path = ""
    duration = 1.0
    if sources and isinstance(sources[0], dict):
        path = str(sources[0].get("path") or "")
        duration = float(sources[0].get("duration_seconds") or 1.0)
    if not path and inputs:
        path = str(inputs[0])
    if analysis.get("path") and not path:
        path = str(analysis["path"])
        duration = float(analysis.get("duration_seconds") or duration)
    return path, duration


def _length_cap(profile: Any, duration: float) -> float:
    profile = profile or {}
    quality = profile.get("quality") or {}
    shorts = profile.get("shorts") or {}
    cap = duration
    if quality.get("length_s") is not None:
        cap = min(cap, float(quality["length_s"]))
    if shorts.get("max_seconds") is not None:
        cap = min(cap, float(shorts["max_seconds"]))
    return max(0.04, cap)
