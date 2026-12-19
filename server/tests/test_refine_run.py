"""`rushcut refine` on synthetic lavfi runs: versions, diffs, partial re-render, undo."""
from __future__ import annotations

import copy
import json
import time
from pathlib import Path
from typing import Any

import pytest
from test_run_pipeline import _clip, _profile, _words

import rushcut.pipeline.run as run_mod
from rushcut.cli import main as cli_main
from rushcut.director import validate_feedback
from rushcut.directors.basic import BasicDirector, apply_edit_hints, clip_ids
from rushcut.pipeline import edit_diff, refine_run, run_edit, run_status

CAPTIONS = (
    "required_features: [captions, loudness_normalize]\n"
    "captions: {style: default, max_words: 3}\n"
    "exports: [mp4, srt, otio]"
)
CLIPS = ((0.5, 2.5), (3.0, 4.5), (5.0, 7.0))


@pytest.fixture(autouse=True)
def _private_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("RUSHCUT_OUTPUT_ROOTS", raising=False)
    monkeypatch.delenv("RUSHCUT_LLM_API_KEY", raising=False)
    monkeypatch.delenv("RUSHCUT_LLM_MODEL", raising=False)


class ThreeClips(BasicDirector):
    """`basic`, but plan() always returns the same three clips; records refine feedback."""

    name = "three-clips"

    def __init__(self) -> None:
        super().__init__()
        self.feedback: list[dict[str, Any]] = []

    def plan(self, ctx, analysis, profile):
        source = ctx["inputs"][0]
        edit = {
            "schema": "rushcut.edit/v1",
            "version": 1,
            "segments": [{"source": source, "in": a, "out": b} for a, b in CLIPS],
        }
        return self._finish(edit, {"planner": "fixed", "mode": "longform", "seed": 0}, mode="longform")

    def refine(self, ctx, edit, feedback):
        self.feedback.append(copy.deepcopy(dict(feedback)))
        return super().refine(ctx, edit, feedback)


@pytest.fixture
def three_clips(monkeypatch):
    director = ThreeClips()
    monkeypatch.setattr(run_mod, "_load_director", lambda spec, run_dir: director)
    return director


def _run(tmp_path: Path, ffmpeg: str, *, extra: str = CAPTIONS, seconds: float = 8.0) -> Path:
    clip = _clip(ffmpeg, tmp_path / "take.mp4", seconds)
    words = tmp_path / "words.json"
    words.write_text(json.dumps({"words": _words(seconds)}), encoding="utf-8")
    profile = _profile(tmp_path, "ci_refine", extra)
    result = run_edit([str(clip)], str(profile), run_dir=str(tmp_path / "run"), transcript=str(words), max_refine_passes=0)
    assert result["ok"] is True, result
    return Path(result["run_dir"])


def _segments(run_dir: Path, version: int) -> list[tuple[float, float]]:
    edit = json.loads((run_dir / f"edit.v{version}.json").read_text(encoding="utf-8"))
    return [(round(s["in"], 3), round(s["out"], 3)) for s in edit["segments"]]


def _events_after(run_dir: Path, count: int) -> list[dict[str, Any]]:
    lines = (run_dir / "log.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines[count:]]


def _log_len(run_dir: Path) -> int:
    return len((run_dir / "log.jsonl").read_text(encoding="utf-8").splitlines())


def _mtimes(paths: dict[str, Path]) -> dict[str, int]:
    return {name: path.stat().st_mtime_ns for name, path in paths.items()}


def test_caption_hint_rerenders_only_what_changed(tmp_path, ffmpeg_bin, three_clips, capsys):
    run_dir = _run(tmp_path, ffmpeg_bin)
    out = run_dir / "out"
    kept = {
        "srt": out / "take.srt",
        "otio": out / "take.otio",
        "timeline": run_dir / "work" / "v1" / "timeline.mp4",
    }
    before = _mtimes(kept)
    mp4_before = (out / "take.mp4").read_bytes()
    mp4_mtime = (out / "take.mp4").stat().st_mtime_ns
    start = _log_len(run_dir)
    time.sleep(0.02)

    code = cli_main(["refine", str(run_dir), "--hint", "captions.size=+10%", "--json"])
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True, result
    assert code == result["exit_code"] and code in (0, 2)
    assert result["version"] == 2 and result["base_version"] == 1
    assert (run_dir / "edit.v2.json").is_file()
    diff = json.loads((run_dir / "diff.v1-v2.json").read_text(encoding="utf-8"))
    assert diff["schema"] == "rushcut.edit-diff/v1"
    assert diff["profile"][0]["key"] == "captions.size"
    assert (diff["profile"][0]["from"], diff["profile"][0]["to"]) == (48, 53)
    assert diff["cut_changed"] is False
    assert diff["mode"] == "profile"  # no director call for a profile-only change
    assert three_clips.feedback == []

    # Only captions + audio master ran; the timeline render was reused.
    assert result["rerendered"] == ["captions", "audio"]
    assert result["reused"] == ["timeline"]
    assert not (run_dir / "work" / "v2" / "timeline.mp4").exists()
    assert _mtimes(kept) == before
    assert "take.srt" not in result["out_changed"] and "take.otio" not in result["out_changed"]
    assert {"take.mp4", "take.ass"} <= set(result["out_changed"])
    assert (out / "take.mp4").stat().st_mtime_ns != mp4_mtime
    assert (out / "take.mp4").read_bytes() != mp4_before
    assert "Style: Default,Arial,53," in (out / "take.ass").read_text(encoding="utf-8")

    # No analysis or planning on refine.
    stages = {e["stage"] for e in _events_after(run_dir, start)}
    assert "analyze" not in stages and "plan" not in stages
    assert "refine" in stages

    resolved = (run_dir / "profile.resolved.yaml").read_text(encoding="utf-8")
    assert "size: 53" in resolved and "# Version: v2" in resolved
    assert (run_dir / "work" / "v1" / "profile.yaml").is_file()
    assert (run_dir / "work" / "v2" / "profile.yaml").is_file()
    shipped = json.loads((run_dir / "edit.json").read_text(encoding="utf-8"))
    assert shipped["version"] == 2
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert report["shipped"]["version"] == 2 and report["version"] == 2
    assert report["run"]["exit_code"] == code
    assert report["refine_history"][0]["hints"] == {"captions.size": "+10%"}
    md = (run_dir / "report.md").read_text(encoding="utf-8")
    assert md.startswith("# rushcut refine:")
    assert "## Refine history" in md and "captions.size=+10%" in md
    assert "captions.size: 48 -> 53" in md

    # `rushcut check` still reads the run dir.
    assert cli_main(["check", str(run_dir), "--json"]) in (0, 2)
    capsys.readouterr()


def test_structured_hints_need_no_llm(tmp_path, ffmpeg_bin, three_clips):
    run_dir = _run(tmp_path, ffmpeg_bin)
    assert _segments(run_dir, 1) == [(0.5, 2.5), (3.0, 4.5), (5.0, 7.0)]

    moved = refine_run(run_dir, hints=["start=+1.5s", "end=-1s"])
    assert moved["ok"] is True, moved
    assert _segments(run_dir, 2) == [(2.0, 2.5), (3.0, 4.5), (5.0, 6.0)]
    assert "c1: start 0.50 -> 2.00 s (+1.50 s)" in moved["changes"]
    assert "c3: end 7.00 -> 6.00 s (-1.00 s)" in moved["changes"]
    assert moved["rerendered"] == ["timeline", "captions", "audio"]

    dropped = refine_run(run_dir, hints=["drop=c2"])
    assert dropped["ok"] is True, dropped
    assert dropped["version"] == 3
    assert _segments(run_dir, 3) == [(2.0, 2.5), (5.0, 6.0)]
    diff = json.loads((run_dir / "diff.v2-v3.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in diff["segments"]["removed"]] == ["c2"]
    assert diff["summary"][0].startswith("dropped c2 (3.00-4.50 s")

    clipped = refine_run(run_dir, clip="c1", hints={"end": "+0.25s"})
    assert clipped["ok"] is True, clipped
    assert _segments(run_dir, 4) == [(2.0, 2.75), (5.0, 6.0)]
    assert all(fb["prompt"] == "" for fb in three_clips.feedback)
    assert [fb.get("clip") for fb in three_clips.feedback] == [None, None, "c1"]
    edit4 = json.loads((run_dir / "edit.v4.json").read_text(encoding="utf-8"))
    assert edit4["x-basic"]["refine_mode"] == "hints"

    md = (run_dir / "report.md").read_text(encoding="utf-8")
    rows = [line for line in md.splitlines() if line.startswith("| v")]
    assert [row.split("|")[1].strip() for row in rows] == ["v2", "v3", "v4 (current)"]
    assert "drop=c2" in rows[1] and "--clip c1" in rows[2]


def test_feedback_carries_prompt_hints_and_gate_report(tmp_path, ffmpeg_bin, three_clips):
    run_dir = _run(tmp_path, ffmpeg_bin)
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    result = refine_run(run_dir, "hook is slow, start on the laugh", clip="c2", hints=["start=+0.5s"])
    assert result["ok"] is True, result
    (feedback,) = three_clips.feedback
    assert feedback["prompt"] == "hook is slow, start on the laugh"
    assert feedback["hints"] == {"start": "+0.5s"}
    assert feedback["clip"] == "c2"
    gate = feedback["gate_report"]
    assert gate["version"] == 1
    assert [c["id"] for c in gate["checks"]] == [c["id"] for c in report["checks"]]
    assert isinstance(feedback["checks"], list)
    assert validate_feedback(feedback) == []
    assert _segments(run_dir, 2)[1] == (3.5, 4.5)
    history = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))["refine_history"]
    assert history[0]["prompt"] == "hook is slow, start on the laugh"


def test_prompt_only_without_llm_keeps_the_cut_and_says_so(tmp_path, ffmpeg_bin, three_clips):
    run_dir = _run(tmp_path, ffmpeg_bin, extra="")
    result = refine_run(run_dir, "make it punchier")
    assert result["ok"] is True, result
    assert _segments(run_dir, 2) == _segments(run_dir, 1)
    assert any("did not change the edit" in w for w in result["warnings"])
    assert result["rerendered"] == []  # same cut, same profile: every render step reused


def test_set_profile_change_is_validated_and_recorded(tmp_path, ffmpeg_bin, three_clips):
    run_dir = _run(tmp_path, ffmpeg_bin)
    result = refine_run(run_dir, sets=["captions.preset=boxed"])
    assert result["ok"] is True, result
    resolved = (run_dir / "profile.resolved.yaml").read_text(encoding="utf-8")
    assert "preset: boxed" in resolved
    assert "preset: boxed" in (run_dir / "work" / "v2" / "profile.yaml").read_text(encoding="utf-8")
    ass = (run_dir / "out" / "take.ass").read_text(encoding="utf-8")
    style = next(line for line in ass.splitlines() if line.startswith("Style: Default,"))
    assert style.split(",")[15] == "3"  # BorderStyle: opaque box
    assert result["rerendered"] == ["captions", "audio"]

    bad = refine_run(run_dir, sets=["quality.gate=bogus"])
    assert bad["ok"] is False and bad["exit_code"] == 1
    assert "quality.gate" in bad["error"]
    unknown = refine_run(run_dir, sets=["captions.preset=sparkles"])
    assert unknown["exit_code"] == 1 and "unknown caption preset" in unknown["error"]
    assert not (run_dir / "edit.v3.json").exists()
    assert "preset: boxed" in (run_dir / "profile.resolved.yaml").read_text(encoding="utf-8")


def test_undo_restores_previous_version_without_rerendering(tmp_path, ffmpeg_bin, three_clips, capsys):
    run_dir = _run(tmp_path, ffmpeg_bin)
    v1_render = (run_dir / "out" / "take.mp4").read_bytes()
    v1_profile = (run_dir / "profile.resolved.yaml").read_text(encoding="utf-8")
    first = refine_run(run_dir, hints=["drop=c2", "captions.size=60"])
    assert first["ok"] is True, first
    assert (run_dir / "out" / "take.mp4").read_bytes() != v1_render
    start = _log_len(run_dir)

    code = cli_main(["refine", str(run_dir), "--undo", "--json"])
    undone = json.loads(capsys.readouterr().out)
    assert undone["ok"] is True, undone
    assert code == undone["exit_code"] and code in (0, 2)
    assert undone["version"] == 1 and undone["undone_version"] == 2
    assert undone["rerendered"] == []
    events = _events_after(run_dir, start)
    assert not [e for e in events if e["stage"] == "render" and e["event"] in {"timeline", "captions", "audio"}]
    assert {e["event"] for e in events if e["stage"] == "render"} <= {"start", "skipped"}
    assert not [e for e in events if e["stage"] == "gate" and e["event"] == "done"]
    assert (run_dir / "out" / "take.mp4").read_bytes() == v1_render
    assert json.loads((run_dir / "edit.json").read_text(encoding="utf-8"))["version"] == 1
    assert "size: 60" not in (run_dir / "profile.resolved.yaml").read_text(encoding="utf-8")
    assert "max_words: 3" in v1_profile
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert report["shipped"]["version"] == 1
    md = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "v2 (undone)" in md and "nothing re-rendered" in md

    assert cli_main(["refine", str(run_dir), "--undo"]) == 1
    assert "nothing to undo" in capsys.readouterr().err

    # A refine after an undo starts from the restored version with a new number.
    again = refine_run(run_dir, hints=["end=-0.5s"])
    assert again["ok"] is True and again["version"] == 3 and again["base_version"] == 1
    assert (run_dir / "diff.v1-v3.json").is_file()


def test_undo_rerenders_when_renders_are_gone(tmp_path, ffmpeg_bin, three_clips):
    run_dir = _run(tmp_path, ffmpeg_bin, extra="")
    assert refine_run(run_dir, hints=["drop=c3"])["ok"] is True
    for name in ("timeline.mp4", "mastered.mp4"):
        (run_dir / "work" / "v1" / name).unlink()
    undone = refine_run(run_dir, undo=True)
    assert undone["ok"] is True, undone
    assert undone["rerendered"] == ["timeline", "audio"]
    assert (run_dir / "work" / "v1" / "mastered.mp4").is_file()


def test_refine_errors_exit_1(tmp_path, ffmpeg_bin, three_clips, capsys):
    assert cli_main(["refine", str(tmp_path / "nope"), "--hint", "end=-1s"]) == 1
    assert "not a rushcut run directory" in capsys.readouterr().err
    run_dir = _run(tmp_path, ffmpeg_bin, extra="")
    assert cli_main(["refine", str(run_dir)]) == 1
    assert "nothing to refine" in capsys.readouterr().err
    for args, needle in (
        (["--hint", "drop=c9"], "no such clip"),
        (["--hint", "drop=c1,c2,c3"], "cannot drop every clip"),
        (["--clip", "c7", "--hint", "start=+1s"], "no such clip"),
        (["--hint", "start=soon"], "use seconds"),
        (["--hint", "oops"], "use key=value"),
        (["--undo", "--hint", "end=-1s"], "--undo takes no"),
    ):
        assert cli_main(["refine", str(run_dir), *args]) == 1, args
        assert needle in capsys.readouterr().err, args
    assert sorted(p.name for p in run_dir.glob("edit.v*.json")) == ["edit.v1.json"]
    assert not list(run_dir.glob("diff.*.json"))


def test_mcp_refine_edit_sync_and_background(tmp_path, ffmpeg_bin, three_clips):
    import rushcut

    run_dir = _run(tmp_path, ffmpeg_bin, extra="")
    done = rushcut.refine_edit(str(run_dir), hints=["end=-0.5s"])
    assert done["ok"] is True, done
    assert done["version"] == 2 and Path(done["diff_path"]).is_file()
    started = rushcut.refine_edit(str(run_dir), hints=["drop=c1"], wait=False)
    assert started["ok"] is True and started["state"] == "running"
    deadline = time.time() + 120
    status = run_status(started["job_id"])
    while status.get("state") == "running" and time.time() < deadline:
        time.sleep(0.2)
        status = run_status(started["job_id"])
    assert status["state"] == "complete", status
    assert status["result"]["version"] == 3
    assert status["run_dir"] == str(run_dir)
    undo = rushcut.refine_edit(str(run_dir), undo=True)
    assert undo["ok"] is True and undo["version"] == 2


def test_dry_run_refine_gates_the_edit_only(tmp_path, ffmpeg_bin, three_clips):
    clip = _clip(ffmpeg_bin, tmp_path / "dry.mp4", 8)
    profile = _profile(tmp_path, "ci_refine_dry")
    first = run_edit([str(clip)], str(profile), run_dir=str(tmp_path / "run"), dry_run=True)
    assert first["ok"] is True, first
    result = refine_run(tmp_path / "run", hints=["drop=c3"])
    assert result["ok"] is True, result
    assert result["status"].startswith("dry_run_")
    assert result["gate"]["media_checked"] is False
    assert not (tmp_path / "run" / "out").exists()
    assert len(_segments(tmp_path / "run", 2)) == 2


# ------------------------------------------------------------ unit level


def test_clip_ids_are_one_based_and_hints_name_the_base_edit():
    segs = [{"source": "a.mp4", "in": 0.0, "out": 2.0}, {"source": "a.mp4", "in": 3.0, "out": 5.0, "id": "laugh"}]
    assert clip_ids(segs) == ["c1", "laugh"]
    assert [s["in"] for s in apply_edit_hints(segs, {"drop": "c1"})] == [3.0]
    assert [s["in"] for s in apply_edit_hints(segs, {"drop": "laugh"})] == [0.0]
    # end= targets the last clip of the edit being refined, before the drop.
    out = apply_edit_hints(segs + [{"source": "a.mp4", "in": 6.0, "out": 9.0}], {"drop": "c3", "end": "-1s"})
    assert [(s["in"], s["out"]) for s in out] == [(0.0, 2.0), (3.0, 5.0)]
    shifted = apply_edit_hints(
        [{"source": "a.mp4", "in": 1.0, "out": 4.0, "audio_source": "mic.wav", "audio_offset": 1.5}],
        {"start": "+1s"},
    )
    assert shifted[0]["in"] == 2.0 and shifted[0]["audio_offset"] == 2.5


def test_basic_hints_skip_the_llm_even_when_configured(monkeypatch):
    monkeypatch.setenv("RUSHCUT_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("RUSHCUT_LLM_MODEL", "m")

    def boom(*args, **kwargs):
        raise AssertionError("the LLM must not be called for structured hints")

    profile = {"director": {"provider": "basic", "model": True}}
    edit = {
        "schema": "rushcut.edit/v1",
        "version": 1,
        "segments": [{"source": "/m/a.mp4", "in": 0.0, "out": 4.0}, {"source": "/m/a.mp4", "in": 5.0, "out": 8.0}],
    }
    nxt = BasicDirector(llm_post=boom).refine({"profile": profile}, edit, {"prompt": "x", "hints": {"drop": "c2"}})
    assert nxt["version"] == 2
    assert [(s["in"], s["out"]) for s in nxt["segments"]] == [(0.0, 4.0)]


def test_edit_diff_summarises_changes():
    a = {"segments": [{"source": "a", "in": 0.0, "out": 2.0}, {"source": "a", "in": 3.0, "out": 5.0}, {"source": "a", "in": 6.0, "out": 8.0}]}
    b = {"segments": [{"source": "a", "in": 0.5, "out": 2.0}, {"source": "a", "in": 6.0, "out": 8.0}]}
    diff = edit_diff(a, b, profile_changes=[{"key": "captions.size", "from": 48, "to": 53}])
    assert [r["id"] for r in diff["segments"]["removed"]] == ["c2"]
    assert diff["segments"]["changed"] == [{"from": "c1", "to": "c1", "in": [0.0, 0.5]}]
    assert diff["segments"]["kept"] == [{"from": "c3", "to": "c2"}]
    assert diff["summary"] == [
        "dropped c2 (3.00-5.00 s, 2.00 s)",
        "c1: start 0.00 -> 0.50 s (+0.50 s)",
        "captions.size: 48 -> 53",
        "length 6.00 -> 3.50 s (-2.50 s)",
    ]
    assert edit_diff(a, a)["summary"] == ["no change"]


def test_feedback_schema_validation():
    assert validate_feedback({"prompt": "p", "hints": {}, "gate_report": {}, "clip": "c1", "checks": []}) == []
    assert validate_feedback({"prompt": 3}) == ["feedback.prompt must be string"]
    assert validate_feedback({"checks": ["x"]}) == ["feedback.checks[0] must be object"]
    assert validate_feedback([]) == ["feedback must be an object"]
