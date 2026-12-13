"""Public long-form and shorts heuristics for the basic director."""
from __future__ import annotations

import os
import re
from typing import Any, Mapping

from ..analysis.probe import probe_media
from ..analysis.transcript import speech_spans_from_words, word_times
from ..formats.planner import chapters_from_beats
from ..quality.pacing_checks import DEFAULT_MAX_DEAD_AIR_S

MIN_SEGMENT_S = 0.04
SPEECH_PAD_S = 0.12
SCENE_SNAP_S = 0.25
SENTENCE_SNAP_S = 0.5
FILLERS = frozenset({"um", "uh", "er", "ah", "hmm", "huh", "mm", "mmm", "uhh", "umm"})
_PUNCT = re.compile(r"[.!?…]+[\"')\]]*$")
_WORD_STRIP = re.compile(r"^[^A-Za-z0-9']+|[^A-Za-z0-9']+$")


def as_map(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return dict(dump(by_alias=True))
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def seed_from(ctx: Mapping[str, Any], profile: Mapping[str, Any]) -> int:
    options = (profile.get("director") or {}).get("options") or {}
    if isinstance(options, dict) and options.get("seed") is not None:
        return int(options["seed"])
    if ctx.get("seed") is not None:
        return int(ctx["seed"])
    return 0


def is_shorts(profile: Mapping[str, Any]) -> bool:
    if profile.get("shorts"):
        return True
    ident = str(profile.get("id") or "").lower()
    if "short" in ident:
        return True
    for output in profile.get("outputs") or []:
        if not isinstance(output, dict):
            continue
        kind = str(output.get("kind") or "").lower()
        if kind in {"short", "shorts"}:
            return True
    return False


def output_count(profile: Mapping[str, Any]) -> int:
    options = (profile.get("director") or {}).get("options") or {}
    if isinstance(options, dict) and options.get("count") is not None:
        return max(1, int(options["count"]))
    for output in profile.get("outputs") or []:
        if not isinstance(output, dict):
            continue
        kind = str(output.get("kind") or "").lower()
        if kind in {"short", "shorts", ""} and output.get("count") is not None:
            return max(1, int(output["count"]))
    return 1


def _length_from_block(block: Any) -> tuple[float | None, float | None, float | None]:
    if block is None:
        return None, None, None
    if isinstance(block, (int, float)) and not isinstance(block, bool):
        value = float(block)
        return value, value, value
    if not isinstance(block, dict):
        return None, None, None
    target = block.get("target", block.get("length_s"))
    lo = block.get("min")
    hi = block.get("max", block.get("hard_cap"))
    return (
        None if target is None else float(target),
        None if lo is None else float(lo),
        None if hi is None else float(hi),
    )


def length_bounds(profile: Mapping[str, Any], duration: float) -> tuple[float, float, float]:
    """Return (min, target, max) window/output lengths in seconds."""
    duration = max(MIN_SEGMENT_S, float(duration))
    target = duration
    lo = MIN_SEGMENT_S
    hi = duration
    quality = profile.get("quality") or {}
    if isinstance(quality, dict) and quality.get("length_s") is not None:
        cap = float(quality["length_s"])
        target = min(target, cap)
        hi = min(hi, cap)
    shorts = profile.get("shorts") or {}
    if isinstance(shorts, dict) and shorts.get("max_seconds") is not None:
        cap = float(shorts["max_seconds"])
        target = min(target, cap)
        hi = min(hi, cap)
    for output in profile.get("outputs") or []:
        if not isinstance(output, dict):
            continue
        t, mn, mx = _length_from_block(output.get("length_s"))
        if t is not None:
            target = min(target, t)
        if mn is not None:
            lo = max(lo, mn)
        if mx is not None:
            hi = min(hi, mx)
    hi = max(MIN_SEGMENT_S, min(hi, duration))
    target = min(max(target, lo), hi)
    lo = min(lo, hi)
    return lo, target, hi


def source_from(ctx: Mapping[str, Any], analysis: Mapping[str, Any]) -> tuple[str, float]:
    path = ""
    duration = 0.0
    sources = analysis.get("sources") or []
    if sources and isinstance(sources[0], dict):
        path = str(sources[0].get("path") or "")
        if sources[0].get("duration_seconds") is not None:
            duration = float(sources[0]["duration_seconds"])
    inputs = ctx.get("inputs") or ctx.get("media") or []
    if isinstance(inputs, str):
        inputs = [inputs]
    if not path and inputs:
        path = str(inputs[0])
    if analysis.get("path") and not path:
        path = str(analysis["path"])
    if analysis.get("duration_seconds") is not None:
        duration = float(analysis["duration_seconds"])
    if duration <= 0 and path and os.path.isfile(path):
        probe = probe_media(path)
        if probe.get("ok") and probe.get("duration_seconds") is not None:
            duration = float(probe["duration_seconds"])
    return path, max(0.0, duration)


def words_from(analysis: Mapping[str, Any]) -> list[dict[str, Any]]:
    transcript = analysis.get("transcript") or analysis.get("words")
    rows: list[Any]
    if isinstance(transcript, dict):
        rows = list(transcript.get("words") or [])
    elif isinstance(transcript, list):
        rows = transcript
    else:
        rows = []
    out: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        pair = word_times(item)
        if pair is None:
            continue
        text = str(item.get("word") or item.get("text") or item.get("w") or "").strip()
        out.append(
            {
                "start_seconds": pair[0],
                "end_seconds": pair[1],
                "word": text,
            }
        )
    out.sort(key=lambda w: w["start_seconds"])
    return out


def scene_cuts(analysis: Mapping[str, Any]) -> list[float]:
    raw = analysis.get("scenes") or analysis.get("scene_cuts") or []
    times: list[float] = []
    if isinstance(raw, dict):
        for item in raw.get("cuts") or []:
            if isinstance(item, dict) and item.get("at_seconds") is not None:
                times.append(float(item["at_seconds"]))
            elif isinstance(item, (int, float)):
                times.append(float(item))
        for item in raw.get("scenes") or []:
            if isinstance(item, dict) and item.get("start_seconds") is not None:
                start = float(item["start_seconds"])
                if start > 0:
                    times.append(start)
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                t = item.get("at_seconds", item.get("start_seconds", item.get("t")))
                if t is not None:
                    try:
                        times.append(float(t))
                    except (TypeError, ValueError):
                        continue
            elif isinstance(item, (int, float)):
                times.append(float(item))
    unique = sorted({round(t, 3) for t in times if t > 0})
    return unique


def spikes_from(analysis: Mapping[str, Any]) -> list[dict[str, Any]]:
    audio = analysis.get("audio") or {}
    if not isinstance(audio, dict):
        return []
    rows = audio.get("spikes") or audio.get("windows") or audio.get("samples") or []
    out: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        t = item.get("at_seconds", item.get("t", item.get("start_seconds")))
        if t is None:
            continue
        peak = item.get("peak", item.get("rms", item.get("dbfs")))
        try:
            out.append({"at_seconds": float(t), "peak": float(peak or 0.0)})
        except (TypeError, ValueError):
            continue
    return out


def max_dead_air(profile: Mapping[str, Any]) -> float:
    quality = profile.get("quality") or {}
    pacing = {}
    if isinstance(quality, dict):
        pacing = quality.get("pacing") or {}
    if not pacing:
        pacing = profile.get("pacing") or {}
    if isinstance(pacing, dict) and pacing.get("max_dead_air_s") is not None:
        return float(pacing["max_dead_air_s"])
    return DEFAULT_MAX_DEAD_AIR_S


def cut_fillers_enabled(profile: Mapping[str, Any]) -> bool:
    options = (profile.get("director") or {}).get("options") or {}
    if isinstance(options, dict) and "cut_fillers" in options:
        return bool(options["cut_fillers"])
    return False


def _norm_word(text: str) -> str:
    return _WORD_STRIP.sub("", text).lower()


def _filter_fillers(words: list[dict[str, Any]], enabled: bool) -> list[dict[str, Any]]:
    if not enabled:
        return words
    return [w for w in words if _norm_word(str(w.get("word") or "")) not in FILLERS]


def keep_ranges(
    words: list[dict[str, Any]],
    *,
    duration: float,
    max_dead_air_s: float,
    cuts: list[float],
    pad_s: float = SPEECH_PAD_S,
) -> list[tuple[float, float]]:
    if not words:
        return [(0.0, duration)] if duration > 0 else []
    spans = speech_spans_from_words(words, merge_gap_seconds=float(max_dead_air_s))
    ranges: list[tuple[float, float]] = []
    for span in spans:
        start = float(span["start_seconds"])
        end = float(span["end_seconds"])
        pad_left = pad_s
        pad_right = pad_s
        start = max(0.0, start - pad_left)
        end = min(duration, end + pad_right)
        for cut in cuts:
            if abs(start - cut) <= SCENE_SNAP_S:
                start = min(start, cut)
            if abs(end - cut) <= SCENE_SNAP_S:
                end = max(end, cut)
        if end - start >= MIN_SEGMENT_S:
            ranges.append((round(start, 3), round(end, 3)))
    merged: list[tuple[float, float]] = []
    for start, end in ranges:
        if merged and start - merged[-1][1] < MIN_SEGMENT_S:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    if merged and merged[0][0] <= 0.08:
        merged[0] = (0.0, merged[0][1])
    if merged and duration - merged[-1][1] <= 0.08:
        merged[-1] = (merged[-1][0], round(duration, 3))
    return merged


def _segments_from_ranges(
    source: str,
    ranges: list[tuple[float, float]],
    *,
    cap: float | None,
) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    used = 0.0
    for start, end in ranges:
        length = end - start
        if length < MIN_SEGMENT_S:
            continue
        if cap is not None and used + length > cap + 1e-6:
            length = cap - used
            if length < MIN_SEGMENT_S:
                break
            end = start + length
        segments.append(
            {
                "source": source,
                "in": round(start, 3),
                "out": round(end, 3),
            }
        )
        used += end - start
        if cap is not None and used >= cap - 1e-9:
            break
    return segments


def _beats_on_output(
    segments: list[dict[str, Any]],
    cuts: list[float],
) -> list[dict[str, Any]]:
    beats = [{"t_sec": 0.0, "label": "Intro"}]
    cursor = 0.0
    index = 1
    for seg in segments:
        start = float(seg["in"])
        end = float(seg["out"])
        for cut in cuts:
            if start < cut < end - MIN_SEGMENT_S:
                beats.append({"t_sec": cursor + (cut - start), "label": f"Scene {index}"})
                index += 1
        cursor += end - start
    return beats


def plan_longform(
    *,
    source: str,
    duration: float,
    analysis: Mapping[str, Any],
    profile: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    words = _filter_fillers(words_from(analysis), cut_fillers_enabled(profile))
    cuts = scene_cuts(analysis)
    max_gap = max_dead_air(profile)
    _, target, hi = length_bounds(profile, duration)
    cap = min(target, hi)
    ranges = keep_ranges(words, duration=duration, max_dead_air_s=max_gap, cuts=cuts)
    if not ranges:
        ranges = [(0.0, min(duration, cap))]
    segments = _segments_from_ranges(source, ranges, cap=cap if cap < duration else None)
    if not segments:
        segments = [
            {
                "source": source,
                "in": 0.0,
                "out": round(min(duration, cap), 3),
            }
        ]
    chapters: list[dict[str, Any]] = []
    total = sum(float(s["out"]) - float(s["in"]) for s in segments)
    if total >= 30.0:
        built = chapters_from_beats(_beats_on_output(segments, cuts), total_seconds=total)
        if built.get("ok"):
            chapters = list(built.get("chapters") or [])
    return segments, chapters


def _sentence_spans(words: list[dict[str, Any]]) -> list[tuple[float, float]]:
    if not words:
        return []
    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for word in words:
        if not current:
            current = [word]
            continue
        gap = float(word["start_seconds"]) - float(current[-1]["end_seconds"])
        punct = bool(_PUNCT.search(str(current[-1].get("word") or "").strip()))
        if punct or gap > 0.6:
            groups.append(current)
            current = [word]
        else:
            current.append(word)
    if current:
        groups.append(current)
    return [
        (float(group[0]["start_seconds"]), float(group[-1]["end_seconds"]))
        for group in groups
        if float(group[-1]["end_seconds"]) - float(group[0]["start_seconds"]) >= MIN_SEGMENT_S
    ]


def _snap_window(
    start: float,
    end: float,
    *,
    duration: float,
    sentences: list[tuple[float, float]],
    length: float,
) -> tuple[float, float]:
    starts = [0.0] + [s[0] for s in sentences]
    ends = [s[1] for s in sentences] + [duration]

    def nearest(times: list[float], value: float) -> float:
        best = value
        delta = SENTENCE_SNAP_S
        for t in times:
            gap = abs(t - value)
            if gap <= delta:
                best = t
                delta = gap
        return best

    start = nearest(starts, start)
    end = nearest(ends, end)
    if end - start < MIN_SEGMENT_S:
        end = min(duration, start + length)
    if end - start > length + 0.05:
        end = start + length
    start = max(0.0, min(start, duration - MIN_SEGMENT_S))
    end = max(start + MIN_SEGMENT_S, min(end, duration))
    return round(start, 3), round(end, 3)


def _window_score(
    start: float,
    end: float,
    *,
    words: list[dict[str, Any]],
    spikes: list[dict[str, Any]],
    cuts: list[float],
) -> float:
    length = max(MIN_SEGMENT_S, end - start)
    covered = 0.0
    for word in words:
        a = max(start, float(word["start_seconds"]))
        b = min(end, float(word["end_seconds"]))
        if b > a:
            covered += b - a
    speech = min(1.0, covered / length)
    peak_vals = [float(s["peak"]) for s in spikes]
    max_peak = max(peak_vals) if peak_vals else 1.0
    local = [
        float(s["peak"])
        for s in spikes
        if start - 0.05 <= float(s["at_seconds"]) <= end + 0.05
    ]
    loud = (max(local) / max_peak) if local and max_peak else 0.0
    if any(start <= c <= start + 0.5 for c in cuts):
        scene = 1.0
    elif any(start < c < end for c in cuts):
        scene = 0.4
    else:
        scene = 0.0
    return round(0.45 * loud + 0.40 * speech + 0.15 * scene, 6)


def _overlap(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return not (a[1] <= b[0] + 1e-6 or b[1] <= a[0] + 1e-6)


def plan_shorts(
    *,
    source: str,
    duration: float,
    analysis: Mapping[str, Any],
    profile: Mapping[str, Any],
) -> list[dict[str, Any]]:
    words = _filter_fillers(words_from(analysis), cut_fillers_enabled(profile))
    cuts = scene_cuts(analysis)
    spikes = spikes_from(analysis)
    count = output_count(profile)
    _, target, hi = length_bounds(profile, duration)
    length = min(target, hi, duration)
    length = max(MIN_SEGMENT_S, length)
    sentences = _sentence_spans(words)
    raw: list[tuple[float, float]] = []
    for start, end in sentences:
        win_end = min(duration, max(end, start + length))
        win_start = max(0.0, win_end - length)
        raw.append((win_start, win_end))
        win_start = max(0.0, start)
        win_end = min(duration, win_start + length)
        raw.append((win_start, win_end))
    for cut in cuts:
        win_start = max(0.0, cut)
        win_end = min(duration, win_start + length)
        if win_end - win_start >= MIN_SEGMENT_S:
            raw.append((win_start, win_end))
    hop = max(0.25, length / 2.0)
    t = 0.0
    while t + length <= duration + 1e-6:
        raw.append((t, t + length))
        t += hop
    if duration >= length:
        raw.append((max(0.0, duration - length), duration))
    candidates: list[tuple[float, float, float]] = []
    seen: set[tuple[float, float]] = set()
    for start, end in raw:
        snapped = _snap_window(start, end, duration=duration, sentences=sentences, length=length)
        key = (round(snapped[0], 2), round(snapped[1], 2))
        if key in seen or snapped[1] - snapped[0] < MIN_SEGMENT_S:
            continue
        seen.add(key)
        score = _window_score(snapped[0], snapped[1], words=words, spikes=spikes, cuts=cuts)
        candidates.append((score, snapped[0], snapped[1]))
    candidates.sort(key=lambda row: (-row[0], row[1]))
    picked: list[tuple[float, float]] = []
    for _, start, end in candidates:
        span = (start, end)
        if any(_overlap(span, other) for other in picked):
            continue
        picked.append(span)
        if len(picked) >= count:
            break
    if len(picked) < count:
        for _, start, end in sorted(candidates, key=lambda row: row[1]):
            span = (start, end)
            if any(_overlap(span, other) for other in picked):
                continue
            picked.append(span)
            if len(picked) >= count:
                break
    picked.sort(key=lambda span: span[0])
    return [
        {"source": source, "in": round(start, 3), "out": round(end, 3)}
        for start, end in picked[:count]
    ]


def remap_words(
    words: list[dict[str, Any]],
    segments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    remapped: list[dict[str, Any]] = []
    cursor = 0.0
    for seg in segments:
        start = float(seg["in"])
        end = float(seg["out"])
        for word in words:
            w0 = float(word["start_seconds"])
            w1 = float(word["end_seconds"])
            if w1 <= start or w0 >= end:
                continue
            a = max(w0, start) - start + cursor
            b = min(w1, end) - start + cursor
            if b - a < 1e-4:
                continue
            remapped.append(
                {
                    "start_seconds": round(a, 3),
                    "end_seconds": round(b, 3),
                    "word": word.get("word") or "",
                }
            )
        cursor += end - start
    remapped.sort(key=lambda w: w["start_seconds"])
    return remapped
