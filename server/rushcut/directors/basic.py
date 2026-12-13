"""Default ``basic`` director: public heuristics plus optional BYO LLM."""
from __future__ import annotations

import copy
from typing import Any, Mapping, Sequence

from ..director.protocol import DIRECTOR_PROTOCOL
from ..edit.apply import expected_duration
from ..edit.schema import SCHEMA_NAME, validate_edit
from ..quality.chapters import check_chapters
from ..quality.pacing_checks import check_dead_air, check_first_speech
from ..quality.speech import check_speech_boundaries
from .heuristics import (
    as_map,
    is_shorts,
    length_bounds,
    max_dead_air,
    output_count,
    plan_longform,
    plan_shorts,
    remap_words,
    seed_from,
    source_from,
    words_from,
)
from .llm import (
    LlmPost,
    director_options,
    dump_json,
    llm_ready,
    plan_with_llm,
    refine_with_llm,
)


class BasicDirector:
    """Heuristic long-form tighten / shorts picker, with an optional LLM overlay."""

    name = "basic"

    def __init__(self, *, llm_post: LlmPost | None = None) -> None:
        self._llm_post = llm_post

    def capabilities(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "protocol": DIRECTOR_PROTOCOL,
            "outputs": ["short", "longform"],
            "can_plan": True,
            "can_refine": True,
            "can_score": True,
        }

    def plan(
        self,
        ctx: Mapping[str, Any],
        analysis: Mapping[str, Any],
        profile: Mapping[str, Any],
    ) -> dict[str, Any]:
        ctx_map = as_map(ctx)
        analysis_map = as_map(analysis)
        profile_map = as_map(profile)
        source, duration = source_from(ctx_map, analysis_map)
        if not source:
            raise ValueError("plan needs ctx.inputs or analysis.sources[].path")
        mode = "short" if is_shorts(profile_map) else "longform"
        seed = seed_from(ctx_map, profile_map)
        _, target, _ = length_bounds(profile_map, duration or 1.0)
        extra = {
            "planner": "heuristic",
            "fallback": False,
            "retries": 0,
            "reason": None,
            "mode": mode,
            "seed": seed,
        }
        timeout_s = float(ctx_map.get("timeout_s") or 30.0)
        options = director_options(profile_map)
        if llm_ready(profile_map):
            variables = self._template_vars(
                ctx_map,
                analysis_map,
                profile_map,
                source=source,
                duration=duration,
                mode=mode,
                seed=seed,
                target=target,
            )
            llm_edit, report = plan_with_llm(
                variables=variables,
                options=options,
                source=source,
                mode=mode,
                seed=seed,
                timeout_s=timeout_s,
                post=self._llm_post,
            )
            extra.update(report)
            if llm_edit is not None:
                return self._finish(llm_edit, extra, mode=mode)
        if mode == "short":
            segments = plan_shorts(
                source=source,
                duration=duration,
                analysis=analysis_map,
                profile=profile_map,
            )
            chapters: list[dict[str, Any]] = []
        else:
            segments, chapters = plan_longform(
                source=source,
                duration=duration,
                analysis=analysis_map,
                profile=profile_map,
            )
        edit: dict[str, Any] = {
            "schema": SCHEMA_NAME,
            "version": 1,
            "segments": segments,
        }
        if chapters:
            edit["chapters"] = chapters
        return self._finish(edit, extra, mode=mode)

    def refine(
        self,
        ctx: Mapping[str, Any],
        edit: Mapping[str, Any],
        feedback: Mapping[str, Any],
    ) -> dict[str, Any]:
        ctx_map = as_map(ctx)
        feedback_map = as_map(feedback)
        current = dict(edit)
        version = int(current.get("version") or 1) + 1
        extra = dict(current.get("x-basic") or {})
        extra["refined"] = True
        extra["prompt"] = str(feedback_map.get("prompt") or "")
        extra["seed"] = extra.get("seed", seed_from(ctx_map, {}))
        mode = str(extra.get("mode") or "longform")
        source = ""
        segments = list(current.get("segments") or [])
        if segments and isinstance(segments[0], dict):
            source = str(segments[0].get("source") or "")
        timeout_s = float(ctx_map.get("timeout_s") or 30.0)
        profile_map = as_map(ctx_map.get("profile"))
        analysis_map = as_map(ctx_map.get("analysis"))
        options = director_options(profile_map)
        if llm_ready(profile_map) and source:
            duration = sum(
                max(0.0, float(s.get("out") or 0) - float(s.get("in") or 0)) for s in segments
            )
            variables = self._template_vars(
                ctx_map,
                analysis_map,
                profile_map,
                source=source,
                duration=duration,
                mode=mode,
                seed=int(extra.get("seed") or 0),
                target=duration,
            )
            variables["edit"] = dump_json(current)
            variables["feedback"] = dump_json(feedback_map)
            llm_edit = refine_with_llm(
                variables=variables,
                options=options,
                source=source,
                mode=mode,
                version=version,
                seed=int(extra.get("seed") or 0),
                timeout_s=timeout_s,
                post=self._llm_post,
            )
            if llm_edit is not None:
                extra["planner"] = extra.get("planner") or "llm"
                return self._finish(llm_edit, extra, mode=mode, version=version)
        nxt = copy.deepcopy(current)
        nxt["version"] = version
        nxt = self._apply_hints(nxt, feedback_map.get("hints") or {})
        return self._finish(nxt, extra, mode=mode, version=version)

    def score(
        self,
        ctx: Mapping[str, Any],
        edit: Mapping[str, Any],
        renders: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        _ = renders
        document = dict(edit)
        try:
            document = validate_edit(document)
        except Exception:
            document = dict(edit)
        extra = dict(document.get("x-basic") or {})
        mode = str(extra.get("mode") or "longform")
        profile = as_map(as_map(ctx).get("profile"))
        analysis = as_map(as_map(ctx).get("analysis"))
        words = words_from(analysis)
        remapped = remap_words(words, list(document.get("segments") or []))
        try:
            duration = expected_duration(document)
        except (KeyError, TypeError, ValueError):
            duration = sum(
                max(0.0, float(s.get("out") or 0) - float(s.get("in") or 0))
                for s in (document.get("segments") or [])
            )
        checks: list[dict[str, Any]] = []
        _, target, hi = length_bounds(profile, duration or 1.0)
        cap = min(target, hi) if profile else None
        if cap is not None and duration:
            checks.append(
                {
                    "id": "duration",
                    "pass": duration <= cap + 0.05,
                    "value": round(duration, 3),
                    "limit": cap,
                }
            )
        if remapped and duration:
            checks.append(
                check_dead_air(
                    remapped,
                    duration_seconds=duration,
                    max_dead_air_s=max_dead_air(profile) if profile else 8.0,
                )
            )
            if mode == "short":
                checks.append(check_first_speech(remapped))
            checks.append(check_speech_boundaries(document, remapped))
        if document.get("chapters"):
            checks.append(check_chapters(document.get("chapters"), total_seconds=duration))
        usable = [c for c in checks if not c.get("skipped")]
        n = len(usable)
        n_fail = sum(1 for c in usable if not c.get("pass"))
        score = 10.0 if n == 0 else round(10.0 * (n - n_fail) / n, 2)
        reasons = ["objective quality gate"]
        for check in usable:
            status = "pass" if check.get("pass") else "fail"
            reasons.append(f"{check.get('id')}: {status}")
        return {"score": score, "reasons": reasons, "detail": {"checks": usable}}

    def _template_vars(
        self,
        ctx: Mapping[str, Any],
        analysis: Mapping[str, Any],
        profile: Mapping[str, Any],
        *,
        source: str,
        duration: float,
        mode: str,
        seed: int,
        target: float,
    ) -> dict[str, str]:
        _ = ctx
        return {
            "intent": str(profile.get("intent") or ""),
            "transcript": dump_json(analysis.get("transcript") or {"words": words_from(analysis)}),
            "analysis": dump_json(
                {
                    "path": analysis.get("path") or source,
                    "duration_seconds": analysis.get("duration_seconds") or duration,
                    "scenes": analysis.get("scenes"),
                    "audio": analysis.get("audio"),
                    "sources": analysis.get("sources"),
                }
            ),
            "profile": dump_json(profile),
            "mode": mode,
            "length_s": str(target),
            "count": str(output_count(profile)),
            "seed": str(seed),
            "source": source,
            "duration_seconds": str(duration),
        }

    def _finish(
        self,
        edit: Mapping[str, Any],
        extra: Mapping[str, Any],
        *,
        mode: str,
        version: int | None = None,
    ) -> dict[str, Any]:
        document = dict(edit)
        document["schema"] = document.get("schema") or SCHEMA_NAME
        document["version"] = int(version if version is not None else document.get("version") or 1)
        if not isinstance(document.get("output"), dict):
            document["output"] = {"preset": "vertical" if mode == "short" else "1080p"}
        document["x-basic"] = dict(extra)
        return validate_edit(document)

    def _apply_hints(self, edit: dict[str, Any], hints: Any) -> dict[str, Any]:
        if not isinstance(hints, dict) or not hints:
            return edit
        segments = [dict(s) for s in (edit.get("segments") or [])]
        drop = hints.get("drop")
        if drop is not None and segments:
            text = str(drop).strip().lower().lstrip("c")
            try:
                index = int(text)
            except ValueError:
                index = -1
            if 0 <= index < len(segments):
                segments.pop(index)
        shift_start = hints.get("start")
        if shift_start is not None and segments:
            delta = _seconds_delta(shift_start)
            segments[0]["in"] = max(0.0, float(segments[0]["in"]) + delta)
        shift_end = hints.get("end")
        if shift_end is not None and segments:
            delta = _seconds_delta(shift_end)
            segments[-1]["out"] = max(
                float(segments[-1]["in"]) + 0.04,
                float(segments[-1]["out"]) + delta,
            )
        if segments:
            edit["segments"] = segments
        return edit


def _seconds_delta(raw: Any) -> float:
    text = str(raw).strip().lower().rstrip("s")
    try:
        return float(text)
    except ValueError:
        return 0.0
