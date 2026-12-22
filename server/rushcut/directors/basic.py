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
        hints = feedback_map.get("hints") or {}
        clip = feedback_map.get("clip")
        if clip is None and isinstance(hints, dict):
            clip = hints.get("clip")
        structured = isinstance(hints, dict) and any(k in hints for k in EDIT_HINTS)
        if structured:
            # start=/end=/drop= are exact edits: apply them, never guess with the LLM.
            extra["refine_mode"] = "hints"
            nxt = copy.deepcopy(current)
            nxt["version"] = version
            nxt = self._apply_hints(nxt, hints, clip=clip)
            return self._finish(nxt, extra, mode=mode, version=version)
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
        nxt = self._apply_hints(nxt, hints, clip=clip)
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

    def _apply_hints(self, edit: dict[str, Any], hints: Any, *, clip: Any = None) -> dict[str, Any]:
        """Apply ``start`` / ``end`` / ``drop`` hints. See :func:`apply_edit_hints`."""
        if not isinstance(hints, dict) or not hints:
            return edit
        segments = apply_edit_hints(list(edit.get("segments") or []), hints, clip=clip)
        if segments:
            edit["segments"] = segments
        return edit


EDIT_HINTS = ("start", "end", "drop")


def clip_ids(segments: Sequence[Any]) -> list[str]:
    """Clip ids for an edit's segments: the segment's own ``id``, else ``c1``, ``c2``, ..."""
    ids: list[str] = []
    for i, seg in enumerate(segments):
        own = seg.get("id") if isinstance(seg, dict) else None
        ids.append(str(own) if own not in (None, "") else f"c{i + 1}")
    return ids


def clip_index(segments: Sequence[Any], ref: Any) -> int | None:
    """Index of the segment named by ``ref`` (``c2``, ``2`` or a segment ``id``), else None."""
    if ref is None:
        return None
    text = str(ref).strip()
    if not text:
        return None
    ids = clip_ids(segments)
    if text in ids:
        return ids.index(text)
    lowered = text.lower()
    digits = lowered[1:] if lowered.startswith("c") else lowered
    if digits.isdigit():
        index = int(digits) - 1
        if 0 <= index < len(segments):
            return index
    return None


def apply_edit_hints(
    segments: list[Any],
    hints: Mapping[str, Any],
    *,
    clip: Any = None,
) -> list[dict[str, Any]]:
    """Deterministic structured edits on a segment list. No LLM.

    ``start=+1.5s`` moves the in point of ``clip`` (default the first clip),
    ``end=-2s`` moves the out point of ``clip`` (default the last clip),
    ``drop=c2`` (or ``c2,c4``) removes clips. Clip ids are 1-based (``c1`` is
    the first segment) or a segment's own ``id``, and always name the clips
    of the edit being refined, before anything is dropped.
    """
    segs = [dict(s) for s in segments if isinstance(s, dict)]
    if not segs:
        return segs
    target = clip_index(segs, clip)
    first = target if target is not None else 0
    last = target if target is not None else len(segs) - 1
    shift_start = hints.get("start")
    if shift_start is not None:
        seg = segs[first]
        delta = _seconds_delta(shift_start)
        old_in = float(seg["in"])
        seg["in"] = round(max(0.0, min(old_in + delta, float(seg["out"]) - 0.04)), 6)
        if seg.get("audio_source") and seg.get("audio_offset") is not None:
            # A separate audio take starts where the picture does.
            moved = float(seg["in"]) - old_in
            seg["audio_offset"] = round(max(0.0, float(seg["audio_offset"]) + moved), 6)
    shift_end = hints.get("end")
    if shift_end is not None:
        seg = segs[last]
        delta = _seconds_delta(shift_end)
        seg["out"] = round(max(float(seg["in"]) + 0.04, float(seg["out"]) + delta), 6)
    drop = hints.get("drop")
    if drop is not None:
        refs = drop if isinstance(drop, (list, tuple)) else str(drop).split(",")
        gone = {i for i in (clip_index(segs, r) for r in refs) if i is not None}
        kept = [s for i, s in enumerate(segs) if i not in gone]
        if kept:
            segs = kept
    return segs


def _seconds_delta(raw: Any) -> float:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    text = str(raw).strip().lower().rstrip("s")
    try:
        return float(text)
    except ValueError:
        return 0.0
