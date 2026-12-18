"""Basic open director (#19): heuristics, optional BYO LLM, package prompts."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from rushcut.director.testing import run_conformance
from rushcut.directors.basic import BasicDirector
from rushcut.edit.schema import validate_edit


def _run_ffmpeg(ffmpeg_bin: str, args: list[str]) -> None:
    import subprocess

    proc = subprocess.run(args, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-800:])


def _silence_clip(media_dir: Path, ffmpeg_bin: str) -> Path:
    """2 s tone, 5 s silence, 2 s tone (9 s)."""
    out = media_dir / "silence.mp4"
    _run_ffmpeg(
        ffmpeg_bin,
        [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=gray:s=320x180:r=24:d=9",
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=if(lt(t\\,2)+gte(t\\,7)\\,sin(2*PI*440*t)\\,0):s=8000:d=9",
            "-shortest",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(out),
        ],
    )
    return out


def _flash_clip(media_dir: Path, ffmpeg_bin: str) -> Path:
    """Quiet gray, then a white flash + loud tone at 3 s, then quiet again."""
    out = media_dir / "flash.mp4"
    _run_ffmpeg(
        ffmpeg_bin,
        [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=gray:s=320x180:r=24:d=8",
            "-f",
            "lavfi",
            "-i",
            "color=c=white:s=320x180:r=24:d=0.4",
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=if(between(t\\,3\\,5)\\,sin(2*PI*880*t)\\,0.02*sin(2*PI*220*t)):s=8000:d=8",
            "-filter_complex",
            "[0:v][1:v]overlay=enable='between(t,3,3.4)'[v]",
            "-map",
            "[v]",
            "-map",
            "2:a",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-shortest",
            str(out),
        ],
    )
    return out


def _words(*spans: tuple[float, float, str]) -> list[dict[str, object]]:
    return [
        {"start_seconds": start, "end_seconds": end, "word": word}
        for start, end, word in spans
    ]


def _analysis(path: Path, duration: float, **extra: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema": "rushcut.analysis/v1",
        "path": str(path),
        "duration_seconds": duration,
        "sources": [{"path": str(path), "duration_seconds": duration}],
    }
    payload.update(extra)
    return payload


def _longform_profile(**extra: object) -> dict[str, object]:
    profile: dict[str, object] = {
        "schema": "rushcut.profile/v1",
        "id": "tighten",
        "intent": "Drop dead air. Keep speech.",
        "outputs": [{"kind": "longform", "length_s": {"target": 120, "min": 30, "max": 600}}],
        "director": {"provider": "basic", "model": None, "options": {"seed": 1}},
        "quality": {"pacing": {"max_dead_air_s": 2.0}, "length_s": 120},
    }
    profile.update(extra)
    return profile


def _shorts_profile(count: int = 2, length_s: float = 2.0, **extra: object) -> dict[str, object]:
    profile: dict[str, object] = {
        "schema": "rushcut.profile/v1",
        "id": "podcast_short",
        "intent": "Pick the loudest spoken moments.",
        "outputs": [
            {
                "kind": "short",
                "count": count,
                "length_s": {"target": length_s, "min": 1.0, "max": length_s},
            }
        ],
        "director": {"provider": "basic", "model": None, "options": {"seed": 1}},
        "shorts": {"max_seconds": length_s},
        "quality": {"length_s": length_s, "pacing": {"max_dead_air_s": 8.0, "hook_within_s": 3.0}},
    }
    profile.update(extra)
    return profile


class RecordedLLM:
    """Queued OpenAI-compatible chat responses. No network."""

    def __init__(self, responses: list[object]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, object]] = []

    def __call__(self, url: str, payload: dict[str, object], api_key: str, timeout: float) -> dict[str, object]:
        self.calls.append({"url": url, "payload": payload, "api_key": api_key, "timeout": timeout})
        if not self.responses:
            raise AssertionError("unexpected extra LLM call")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, dict) and "choices" in item:
            return item
        content = item if isinstance(item, str) else json.dumps(item)
        return {"choices": [{"message": {"content": content}}]}


def test_package_prompts_document_template_variables():
    from importlib import resources

    plan = resources.files("rushcut.prompts").joinpath("basic_plan.md").read_text(encoding="utf-8")
    refine = resources.files("rushcut.prompts").joinpath("basic_refine.md").read_text(encoding="utf-8")
    for text in (plan, refine):
        assert "{{transcript}}" in text
        assert "{{intent}}" in text
        assert "{{profile}}" in text
    assert "{{feedback}}" in refine
    assert "{{edit}}" in refine


def test_basic_director_passes_conformance_kit(color_clip, tmp_path):
    report = run_conformance(
        BasicDirector(),
        media_path=color_clip,
        profile=_longform_profile(quality={"pacing": {"max_dead_air_s": 8.0}, "length_s": 2.0}),
        run_dir=tmp_path / "run",
    )
    assert report["ok"] is True, report
    assert report["edit"]["version"] != report["refined"]["version"]


def test_longform_tighten_removes_known_five_second_silence(tmp_path, ffmpeg_bin):
    clip = _silence_clip(tmp_path, ffmpeg_bin)
    analysis = _analysis(
        clip,
        9.0,
        transcript={
            "words": _words(
                (0.1, 0.4, "hello"),
                (0.5, 1.1, "there"),
                (1.2, 1.9, "friends"),
                (7.1, 7.5, "welcome"),
                (7.6, 8.4, "back"),
            )
        },
        scenes={"cuts": [{"at_seconds": 7.0}], "scenes": []},
    )
    edit = BasicDirector().plan({}, analysis, _longform_profile())
    validated = validate_edit(edit)
    spans = [(round(s["in"], 2), round(s["out"], 2)) for s in validated["segments"]]
    assert spans, edit
    covered = []
    for start, end in spans:
        covered.append((start, end))
        assert not (start < 3.5 < end and start < 5.5 < end), spans
    assert any(start < 1.5 and end <= 3.0 for start, end in spans)
    assert any(start >= 6.5 for start, end in spans)
    assert edit.get("x-basic", {}).get("planner") == "heuristic"


def test_shorts_returns_count_non_overlapping_windows(tmp_path, ffmpeg_bin):
    clip = _flash_clip(tmp_path, ffmpeg_bin)
    analysis = _analysis(
        clip,
        8.0,
        transcript={
            "words": _words(
                (0.2, 0.5, "um"),
                (3.05, 3.4, "this"),
                (3.4, 3.7, "is"),
                (3.7, 4.2, "the"),
                (4.2, 4.8, "moment."),
                (6.2, 6.6, "later"),
                (6.6, 7.1, "bit."),
            )
        },
        scenes={"cuts": [{"at_seconds": 3.0}]},
        audio={"spikes": [{"at_seconds": 3.1, "kind": "peak", "peak": 20000, "rms": 8000}]},
    )
    count = 2
    length_s = 2.0
    edit = BasicDirector().plan({}, analysis, _shorts_profile(count=count, length_s=length_s))
    validated = validate_edit(edit)
    segs = validated["segments"]
    assert len(segs) == count
    for seg in segs:
        assert 0.0 <= seg["in"] < seg["out"] <= 8.0 + 0.05
        assert (seg["out"] - seg["in"]) <= length_s + 0.05
    ordered = sorted(segs, key=lambda s: s["in"])
    for a, b in zip(ordered, ordered[1:]):
        assert a["out"] <= b["in"] + 1e-6


def test_heuristics_without_key_or_network(monkeypatch):
    monkeypatch.delenv("RUSHCUT_LLM_API_KEY", raising=False)
    monkeypatch.delenv("RUSHCUT_LLM_MODEL", raising=False)
    monkeypatch.delenv("RUSHCUT_LLM_BASE_URL", raising=False)

    def boom(*_args, **_kwargs):
        raise AssertionError("LLM must not be called without env key/model")

    director = BasicDirector(llm_post=boom)
    analysis = _analysis(
        Path("/media/take.mp4"),
        6.0,
        transcript={"words": _words((0.1, 0.8, "hello"), (1.0, 1.6, "world"))},
    )
    profile = _longform_profile()
    profile["director"] = {"provider": "basic", "model": "gpt-4o-mini", "options": {"seed": 3}}
    edit = director.plan({}, analysis, profile)
    validate_edit(edit)
    assert edit["x-basic"]["planner"] == "heuristic"


def test_llm_recorded_response_plans_segments(monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHCUT_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("RUSHCUT_LLM_MODEL", "recorded-model")
    monkeypatch.setenv("RUSHCUT_LLM_BASE_URL", "https://llm.test/v1")
    source = str(tmp_path / "take.mp4")
    recorded = RecordedLLM(
        [
            {
                "schema": "rushcut.edit/v1",
                "segments": [{"source": source, "in": 1.0, "out": 3.5}],
            }
        ]
    )
    director = BasicDirector(llm_post=recorded)
    analysis = _analysis(
        Path(source),
        8.0,
        transcript={"words": _words((1.0, 1.4, "hello"), (1.5, 2.2, "there"))},
    )
    profile = _longform_profile()
    profile["director"] = {"provider": "basic", "model": True, "options": {"seed": 9}}
    edit = director.plan({"timeout_s": 5}, analysis, profile)
    validate_edit(edit)
    assert edit["segments"][0]["in"] == pytest.approx(1.0)
    assert edit["segments"][0]["out"] == pytest.approx(3.5)
    assert edit["x-basic"]["planner"] == "llm"
    assert recorded.calls
    call = recorded.calls[0]
    assert call["url"] == "https://llm.test/v1/chat/completions"
    assert call["api_key"] == "sk-test"
    body = call["payload"]
    assert body["model"] == "recorded-model"
    assert body["seed"] == 9
    user = body["messages"][1]["content"]
    assert "hello" in user
    assert "Drop dead air" in user


def test_invalid_llm_retries_then_falls_back_to_heuristics(monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHCUT_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("RUSHCUT_LLM_MODEL", "recorded-model")
    source = str(tmp_path / "take.mp4")
    recorded = RecordedLLM(["not-json", {"segments": [{"source": source, "in": 5, "out": 1}]}])
    director = BasicDirector(llm_post=recorded)
    analysis = _analysis(
        Path(source),
        6.0,
        transcript={"words": _words((0.1, 0.8, "hello"), (4.0, 4.6, "later"))},
    )
    profile = _longform_profile()
    profile["director"] = {"provider": "basic", "model": "openai", "options": {"seed": 1}}
    edit = director.plan({}, analysis, profile)
    validate_edit(edit)
    assert len(recorded.calls) == 2
    report = edit["x-basic"]
    assert report["planner"] == "heuristic"
    assert report["fallback"] is True
    assert report["retries"] == 1
    assert report.get("reason")


def test_prompt_file_override_is_sent_to_llm(monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHCUT_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("RUSHCUT_LLM_MODEL", "recorded-model")
    prompt = tmp_path / "custom_plan.md"
    prompt.write_text("CUSTOM_PLAN intent={{intent}} words={{transcript}}\n", encoding="utf-8")
    source = str(tmp_path / "take.mp4")
    recorded = RecordedLLM(
        [{"schema": "rushcut.edit/v1", "segments": [{"source": source, "in": 0.0, "out": 1.0}]}]
    )
    profile = _longform_profile()
    profile["director"] = {
        "provider": "basic",
        "model": True,
        "options": {"seed": 1, "prompt_file": str(prompt)},
    }
    analysis = _analysis(Path(source), 2.0, transcript={"words": _words((0.1, 0.4, "hi"))})
    BasicDirector(llm_post=recorded).plan({}, analysis, profile)
    user = recorded.calls[0]["payload"]["messages"][1]["content"]
    assert "CUSTOM_PLAN" in user
    assert "Drop dead air" in user  # intent still substituted


def test_same_input_profile_seed_is_deterministic():
    analysis = _analysis(
        Path("/media/take.mp4"),
        12.0,
        transcript={
            "words": _words(
                (0.1, 0.4, "one"),
                (0.5, 0.9, "two."),
                (4.0, 4.4, "three"),
                (4.5, 5.0, "four."),
                (8.0, 8.5, "five"),
            )
        },
        scenes={"cuts": [{"at_seconds": 4.0}, {"at_seconds": 8.0}]},
        audio={"spikes": [{"at_seconds": 4.1, "peak": 9000}, {"at_seconds": 8.2, "peak": 4000}]},
    )
    profile = _shorts_profile(count=2, length_s=2.0)
    a = BasicDirector().plan({}, analysis, profile)
    b = BasicDirector().plan({}, analysis, profile)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_score_is_heuristic_from_objective_gate_only():
    source = "/media/take.mp4"
    words = _words((0.1, 0.5, "hello"), (0.6, 1.2, "world"))
    analysis = _analysis(Path(source), 2.0, transcript={"words": words})
    director = BasicDirector()
    edit = director.plan({}, analysis, _longform_profile())
    scored = director.score({}, edit, [])
    assert scored is not None
    assert 0.0 <= float(scored["score"]) <= 10.0
    assert scored.get("reasons")
    assert "objective" in " ".join(scored["reasons"]).lower() or scored.get("detail")


def test_entry_point_name_is_basic():
    from importlib import metadata

    from rushcut.director import load_director

    names = {ep.name for ep in metadata.entry_points(group="rushcut.directors")}
    assert "basic" in names
    director = load_director("python:rushcut.directors.basic:BasicDirector")
    try:
        caps = director.capabilities()
        assert caps["name"] == "basic"
        assert "short" in caps["outputs"] and "longform" in caps["outputs"]
        assert caps["can_refine"] and caps["can_score"]
    finally:
        director.close()
