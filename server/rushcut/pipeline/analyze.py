"""Ingest + analysis for ``rushcut run``: probe, scenes, audio, transcript.

Each piece is one existing tool (``probe_media``, ``detect_scenes``,
``analyze_audio``, ``analyze_transcript``, ``speech_spans_from_audio``)
cached by the media's content hash, so a second run or a second profile on
the same footage skips the work. The result is a ``rushcut.analysis/v1``
document for ``Director.plan``.
"""
from __future__ import annotations

import functools
import json
import os
import re
from pathlib import Path
from typing import Any, Callable

from ..profile import EditProfile
from .cache import cache_get, cache_key, cache_put, content_hash

ANALYSIS_SCHEMA = "rushcut.analysis/v1"
_ROLE_SPEC = re.compile(r"^([A-Za-z][A-Za-z0-9_-]{0,31})=(.+)$")
_AUDIO_ONLY = {".wav", ".flac", ".m4a", ".mp3", ".aac", ".ogg", ".opus", ".wma"}


def parse_input(spec: str) -> tuple[str, str | None]:
    """``path`` or ``role=path`` (only when ``spec`` is not itself a file)."""
    text = str(spec).strip()
    if os.path.isfile(text):
        return text, None
    match = _ROLE_SPEC.match(text)
    if match and os.path.isfile(match.group(2)):
        return match.group(2), match.group(1).lower()
    return text, None


def _same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.abspath(a) == os.path.abspath(b)


def assign_roles(
    inputs: list[tuple[str, str | None]],
    profile: EditProfile,
    probes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Give each input a role: explicit ``role=path``, ``profile.sources[].kind``
    by path or file name, else ``main`` for the first input and ``mic`` /
    ``camera`` for audio-only / video extras."""
    rows: list[dict[str, Any]] = []
    for index, ((path, explicit), probe) in enumerate(zip(inputs, probes)):
        role = explicit
        offset = 0.0
        if role is None:
            for item in profile.sources:
                if _same_file(item.path, path) or os.path.basename(item.path) == os.path.basename(path):
                    role = (item.kind or "").strip().lower() or None
                    extra = item.model_dump()
                    try:
                        offset = float(extra.get("offset_seconds") or 0.0)
                    except (TypeError, ValueError):
                        offset = 0.0
                    break
        if role is None:
            if index == 0:
                role = "main"
            elif not probe.get("has_video"):
                role = "mic"
            else:
                role = "camera"
        rows.append({"path": os.path.abspath(path), "role": role, "offset_seconds": offset})
    return rows


def _cached(
    kind: str,
    media_hash: str,
    params: dict[str, Any],
    compute: Callable[[], dict[str, Any]],
    *,
    no_cache: bool,
    hits: list[str],
) -> dict[str, Any]:
    key = cache_key(kind, media_hash, params)
    if not no_cache:
        hit = cache_get(key)
        if hit is not None and hit.get("ok"):
            hits.append(kind)
            return hit
    result = compute()
    if result.get("ok"):
        cache_put(key, result)
    return result


def _transcript_params(profile: EditProfile) -> dict[str, Any]:
    return {
        "model": profile.transcript.model,
        "chunk_seconds": profile.transcript.chunk_seconds,
        "overlap_seconds": profile.transcript.overlap_seconds,
        "drift_threshold_s": profile.transcript.drift_threshold_s,
        "initial_prompt": profile.lexicon.initial_prompt,
        "hotwords": list(profile.lexicon.hotwords),
        "tracks": [t.model_dump() for t in profile.audio.tracks],
    }


def _shift(rows: list[dict[str, Any]], delta: float) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        for key in ("start_seconds", "end_seconds", "start", "end", "s", "e"):
            if isinstance(item.get(key), (int, float)):
                item[key] = round(float(item[key]) + delta, 6)
        out.append(item)
    return out


def load_words(value: Any) -> list[dict[str, Any]]:
    """Words from a transcript JSON path, ``{words: [...]}`` or a list."""
    data = value
    if isinstance(value, (str, os.PathLike)):
        data = json.loads(Path(value).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("words") or []
    if not isinstance(data, list):
        raise ValueError("transcript must be a list of words or {words: [...]}")
    return [dict(w) for w in data if isinstance(w, dict)]


def analyze_inputs(
    inputs: list[tuple[str, str | None]],
    profile: EditProfile,
    *,
    transcript: Any = None,
    no_cache: bool = False,
) -> dict[str, Any]:
    """Probe and analyze every input. Returns the analysis document.

    ``transcript`` (path / words) skips Whisper. Without it, the speech
    source (a ``mic`` input when there is one, else the main input) is
    transcribed when faster-whisper is installed; otherwise the transcript
    is marked unavailable and energy speech spans are used by the gate.
    """
    hits: list[str] = []
    notes: list[str] = []
    probes: list[dict[str, Any]] = []
    hashes: list[str] = []
    from ..analysis.probe import probe_media

    for path, _role in inputs:
        if not os.path.isfile(path):
            raise FileNotFoundError(f"input not found: {path}")
        media_hash = content_hash(path)
        hashes.append(media_hash)
        probe = _cached(
            "probe", media_hash, {}, functools.partial(probe_media, path), no_cache=no_cache, hits=hits
        )
        if not probe.get("ok"):
            raise ValueError(f"probe failed for {path}: {probe.get('error')}")
        probe = dict(probe)
        probe["path"] = os.path.abspath(path)
        probes.append(probe)
    roles = assign_roles(inputs, profile, probes)

    sources: list[dict[str, Any]] = []
    for row, probe, media_hash in zip(roles, probes, hashes):
        sources.append(
            {
                "path": row["path"],
                "role": row["role"],
                "kind": row["role"],
                "offset_seconds": row["offset_seconds"],
                "content_hash": media_hash,
                "duration_seconds": float(probe.get("duration_seconds") or 0.0),
                "width": probe.get("width"),
                "height": probe.get("height"),
                "fps": probe.get("fps"),
                "has_video": bool(probe.get("has_video")),
                "has_audio": bool(probe.get("has_audio")),
            }
        )
    main_index = next((i for i, s in enumerate(sources) if s["has_video"]), 0)
    main = sources[main_index]
    if main_index != 0:
        sources.insert(0, sources.pop(main_index))
        hashes.insert(0, hashes.pop(main_index))
    speech_index = next(
        (i for i, s in enumerate(sources) if s["role"] == "mic" and s["has_audio"]),
        0,
    )
    speech_src = sources[speech_index]
    speech_hash = hashes[speech_index]

    scenes: list[dict[str, Any]] = []
    if main["has_video"]:
        from ..analysis.scenes import detect_scenes

        scene_res = _cached(
            "scenes",
            hashes[0],
            {"threshold": 0.3},
            lambda: detect_scenes(main["path"], 0.3),
            no_cache=no_cache,
            hits=hits,
        )
        if scene_res.get("ok"):
            scenes = list(scene_res.get("cuts") or scene_res.get("scenes") or [])
        else:
            notes.append(f"detect_scenes: {scene_res.get('error')}")

    audio: dict[str, Any] = {}
    if speech_src["has_audio"]:
        from ..analysis.audio import analyze_audio

        audio_res = _cached(
            "audio",
            speech_hash,
            {"spike_ratio": 2.2, "max_spikes": 40},
            lambda: analyze_audio(speech_src["path"]),
            no_cache=no_cache,
            hits=hits,
        )
        if audio_res.get("ok"):
            audio = {
                k: audio_res.get(k)
                for k in ("spikes", "median_rms", "median_peak", "max_peak", "global_rms", "spike_count")
            }
            audio["path"] = speech_src["path"]
        else:
            notes.append(f"analyze_audio: {audio_res.get('error')}")

    transcript_doc: dict[str, Any]
    if transcript is not None:
        words = load_words(transcript)
        transcript_doc = {
            "available": True,
            "source": "supplied",
            "path": speech_src["path"],
            "words": words,
        }
    elif speech_src["has_audio"]:
        from ..analysis.transcript import analyze_transcript

        params = _transcript_params(profile)
        tr = _cached(
            "transcript",
            speech_hash,
            params,
            lambda: analyze_transcript(speech_src["path"], profile=profile),
            no_cache=no_cache,
            hits=hits,
        )
        if tr.get("ok") and tr.get("words"):
            transcript_doc = {
                "available": True,
                "source": "whisper",
                "path": speech_src["path"],
                "model": tr.get("model"),
                "words": list(tr.get("words") or []),
                "speakers": tr.get("speakers") or [],
            }
        else:
            reason = tr.get("error") or "no words"
            notes.append(f"transcript unavailable: {reason}")
            transcript_doc = {
                "available": False,
                "source": None,
                "path": speech_src["path"],
                "words": [],
                "error": reason,
            }
    else:
        transcript_doc = {"available": False, "source": None, "words": [], "error": "no audio"}

    speech_spans: list[dict[str, Any]] = []
    if transcript_doc.get("words"):
        from ..analysis.transcript import speech_spans_from_words

        speech_spans = speech_spans_from_words(transcript_doc["words"])
    elif speech_src["has_audio"]:
        from ..analysis.transcript import speech_spans_from_audio

        energy = _cached(
            "speech_energy",
            speech_hash,
            {},
            lambda: speech_spans_from_audio(speech_src["path"]),
            no_cache=no_cache,
            hits=hits,
        )
        if energy.get("ok"):
            speech_spans = list(energy.get("spans") or [])
    transcript_doc["speech_spans"] = speech_spans
    offset = float(speech_src.get("offset_seconds") or 0.0)
    if speech_src is not main and offset:
        # Mic time = main time + offset. Keep every time on the main input's clock.
        transcript_doc["words"] = _shift(transcript_doc.get("words") or [], -offset)
        transcript_doc["speech_spans"] = _shift(transcript_doc["speech_spans"], -offset)
        transcript_doc["shifted_seconds"] = -offset
    transcript_doc["timebase"] = main["path"]

    return {
        "schema": ANALYSIS_SCHEMA,
        "path": main["path"],
        "duration_seconds": main["duration_seconds"],
        "sources": sources,
        "speech_source": speech_src["path"],
        "transcript": transcript_doc,
        "scenes": scenes,
        "audio": audio,
        "x-run": {"cache_hits": sorted(set(hits)), "notes": notes},
    }
