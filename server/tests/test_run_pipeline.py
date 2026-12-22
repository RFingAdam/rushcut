"""`rushcut run` end to end on synthetic lavfi clips (no committed media)."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

from rushcut.cli import main as cli_main
from rushcut.pipeline import choose_run_dir, run_edit, run_status, start_run
from rushcut.pipeline.profiles import resolve_profile
from rushcut.render.sidecar import verify_output

PROFILE = """\
schema: rushcut.profile/v1
id: {id}
outputs:
  - {{kind: longform, aspect: "16:9", count: 1}}
director: {{provider: basic, model: null, options: {{}}}}
render:
  output: {{width: 320, height: 180, fps: 24}}
{extra}
quality:
  gate: strict
  max_refine_passes: 1
"""


@pytest.fixture(autouse=True)
def _private_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("RUSHCUT_OUTPUT_ROOTS", raising=False)
    monkeypatch.delenv("RUSHCUT_LLM_API_KEY", raising=False)
    monkeypatch.delenv("RUSHCUT_LLM_MODEL", raising=False)


def _clip(ffmpeg: str, dest: Path, seconds: float, *, volume: float = 1.0) -> Path:
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s=320x180:r=24:d={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=48000:duration={seconds}",
            "-af",
            f"volume={volume}",
            "-shortest",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(dest),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-600:]
    return dest


def _profile(tmp_path: Path, ident: str, extra: str = "") -> Path:
    path = tmp_path / f"{ident}.yaml"
    path.write_text(PROFILE.format(id=ident, extra=extra), encoding="utf-8")
    return path


def _words(seconds: float) -> list[dict]:
    tokens = ["so", "this", "is", "a", "test."]
    words = []
    t = 0.4
    i = 0
    while t + 0.3 < seconds - 0.4:
        words.append({"word": tokens[i % len(tokens)], "start_seconds": round(t, 3), "end_seconds": round(t + 0.3, 3)})
        t += 0.45
        i += 1
    return words


def test_run_60s_basic_director_renders_gates_and_resumes(tmp_path, ffmpeg_bin, capsys):
    clip = _clip(ffmpeg_bin, tmp_path / "take.mp4", 60)
    profile = _profile(tmp_path, "ci_longform")
    runs = tmp_path / "runs"

    code = cli_main(["run", str(clip), "--profile", str(profile), "--out", str(runs), "--json"])
    summary = json.loads(capsys.readouterr().out)
    assert summary["ok"] is True, summary
    assert code in (0, 2)
    assert code == summary["exit_code"]
    run_dir = Path(summary["run_dir"])
    assert run_dir.parent == runs.resolve()
    assert run_dir.name.endswith("_take")

    # Documented layout.
    for name in (
        "edit.v1.json",
        "edit.json",
        "report.json",
        "report.md",
        "log.jsonl",
        "profile.resolved.yaml",
        "analysis.json",
        "transcript.json",
        "state.json",
    ):
        assert (run_dir / name).is_file(), name
    render = Path(summary["outputs"]["render"])
    assert render.parent == run_dir / "out"
    assert render.suffix == ".mp4"
    verified = verify_output(str(render))
    assert verified["ok"] is True, verified

    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert report["schema"] == "rushcut.run/v1"
    assert report["run"]["exit_code"] == code
    assert report["run"]["status"] in {"passed", "shipped_with_warnings", "shipped_with_failures"}
    assert report["shipped"]["version"] == 1
    assert isinstance(report["checks"], list) and report["checks"]
    ids = {c["id"] for c in report["checks"]}
    assert {"verify_output", "loudness", "director_score"} <= ids
    verify_row = next(c for c in report["checks"] if c["id"] == "verify_output")
    assert verify_row["pass"] is True
    assert report["gate_summary"]["media_checked"] is True
    edit = json.loads((run_dir / "edit.v1.json").read_text(encoding="utf-8"))
    assert edit["schema"] == "rushcut.edit/v1" and edit["version"] == 1
    assert (run_dir / "report.md").read_text(encoding="utf-8").startswith("# rushcut run:")
    events = [json.loads(line) for line in (run_dir / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert events[0]["event"] == "start" and events[-1]["event"] == "done"

    # `rushcut check` reads the same run dir.
    assert cli_main(["check", str(run_dir), "--json"]) in (0, 2)
    capsys.readouterr()

    # Re-running resumes: every stage is skipped.
    started = time.monotonic()
    again = run_edit([str(clip)], str(profile), out=str(runs))
    assert time.monotonic() - started < 15
    assert again["run_dir"] == summary["run_dir"]
    assert again["exit_code"] == code
    assert set(again["stages"].values()) == {"skipped"}, again["stages"]

    # A second profile reuses the content-hash analysis cache; --no-cache does not.
    other = _profile(tmp_path, "ci_other", "intent: other")
    dry = run_edit([str(clip)], str(other), out=str(runs), name="take-other", dry_run=True)
    assert dry["ok"] is True, dry
    hits = json.loads((Path(dry["run_dir"]) / "report.json").read_text())["run"]["analysis_cache_hits"]
    assert {"probe", "scenes", "audio"} <= set(hits)
    fresh = run_edit([str(clip)], str(other), out=str(runs), name="take-other", dry_run=True, no_cache=True)
    assert fresh["stages"]["analyze"] == "done"
    hits = json.loads((Path(fresh["run_dir"]) / "report.json").read_text())["run"]["analysis_cache_hits"]
    assert hits == []


def test_captions_only_change_rerenders_without_replanning(tmp_path, ffmpeg_bin):
    clip = _clip(ffmpeg_bin, tmp_path / "talk.mp4", 6)
    words = tmp_path / "words.json"
    words.write_text(json.dumps({"words": _words(6)}), encoding="utf-8")
    profile = _profile(
        tmp_path,
        "ci_captions",
        "required_features: [captions, loudness_normalize]\ncaptions: {style: default, max_words: 3}\n"
        "exports: [mp4, srt, otio]",
    )
    runs = tmp_path / "runs"
    first = run_edit([str(clip)], str(profile), out=str(runs), transcript=str(words))
    assert first["ok"] is True, first
    outs = first["outputs"]
    assert Path(outs["srt"]).is_file() and Path(outs["ass"]).is_file()
    assert Path(outs["exports"]["otio"]).is_file()
    report = json.loads(Path(first["report_path"]).read_text())
    feats = next(c for c in report["checks"] if c["id"] == "required_features")
    assert feats["pass"] is True, feats

    profile.write_text(profile.read_text().replace("max_words: 3", "max_words: 2"), encoding="utf-8")
    second = run_edit([str(clip)], str(profile), out=str(runs), transcript=str(words))
    assert second["run_dir"] == first["run_dir"]
    assert second["stages"]["analyze"] == "skipped"
    assert second["stages"]["plan"] == "skipped"
    assert second["stages"]["render.v1"] == "done"
    log = [json.loads(line) for line in (Path(second["run_dir"]) / "log.jsonl").read_text().splitlines()]
    last_render = [e for e in log if e["stage"] == "render" and e["event"] == "done"][-1]
    assert "timeline" not in last_render["steps"]
    assert "captions" in last_render["steps"]


def test_crashed_run_resumes_at_the_failed_stage(tmp_path, ffmpeg_bin, monkeypatch):
    import rushcut.quality as quality

    clip = _clip(ffmpeg_bin, tmp_path / "crash.mp4", 3)
    profile = _profile(tmp_path, "ci_crash")
    runs = tmp_path / "runs"
    real = quality.run_checks

    def boom(**kwargs):
        raise OSError("disk went away")

    monkeypatch.setattr(quality, "run_checks", boom)
    crashed = run_edit([str(clip)], str(profile), out=str(runs))
    assert crashed["ok"] is False and crashed["exit_code"] == 1
    assert "disk went away" in crashed["error"]
    report = json.loads(Path(crashed["report_path"]).read_text())
    assert report["run"]["status"] == "error"

    monkeypatch.setattr(quality, "run_checks", real)
    resumed = run_edit([str(clip)], str(profile), out=str(runs))
    assert resumed["ok"] is True, resumed
    assert resumed["run_dir"] == crashed["run_dir"]
    assert resumed["stages"]["analyze"] == "skipped"
    assert resumed["stages"]["plan"] == "skipped"
    assert resumed["stages"]["render.v1"] == "skipped"
    assert resumed["stages"]["gate.v1"] == "done"


def test_dry_run_writes_edit_and_report_without_rendering(tmp_path, ffmpeg_bin):
    clip = _clip(ffmpeg_bin, tmp_path / "dry.mp4", 4)
    profile = _profile(tmp_path, "ci_dry")
    result = run_edit([str(clip)], str(profile), out=str(tmp_path / "runs"), dry_run=True)
    assert result["ok"] is True, result
    assert result["exit_code"] in (0, 2)
    assert result["status"].startswith("dry_run_")
    run_dir = Path(result["run_dir"])
    assert (run_dir / "edit.json").is_file() and (run_dir / "edit.v1.json").is_file()
    assert (run_dir / "report.json").is_file() and (run_dir / "report.md").is_file()
    assert not (run_dir / "out").exists()
    assert not (run_dir / "work").exists()
    assert result["gate"]["media_checked"] is False


def test_separate_mic_input_gets_role_and_program_audio(tmp_path, ffmpeg_bin):
    clip = _clip(ffmpeg_bin, tmp_path / "cam.mp4", 4)
    mic = tmp_path / "mic.wav"
    proc = subprocess.run(
        [ffmpeg_bin, "-y", "-f", "lavfi", "-i", "sine=frequency=300:duration=4", str(mic)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-400:]
    profile = _profile(tmp_path, "ci_mic")
    code = cli_main(
        ["run", str(clip), "--input", f"mic={mic}", "--profile", str(profile), "--out", str(tmp_path / "runs"), "--dry-run", "-q"]
    )
    assert code in (0, 2)
    run_dir = next((tmp_path / "runs").iterdir())
    analysis = json.loads((run_dir / "analysis.json").read_text())
    roles = {Path(s["path"]).name: s["role"] for s in analysis["sources"]}
    assert roles == {"cam.mp4": "main", "mic.wav": "mic"}
    assert Path(analysis["speech_source"]).name == "mic.wav"
    edit = json.loads((run_dir / "edit.v1.json").read_text())
    assert all(Path(s["audio_source"]).name == "mic.wav" for s in edit["segments"])


def test_profile_sources_set_mic_role_and_offset(tmp_path, ffmpeg_bin):
    clip = _clip(ffmpeg_bin, tmp_path / "cam.mp4", 4)
    mic = tmp_path / "lav.wav"
    proc = subprocess.run(
        [ffmpeg_bin, "-y", "-f", "lavfi", "-i", "sine=frequency=300:duration=5", str(mic)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-400:]
    words = tmp_path / "words.json"
    words.write_text(json.dumps([{"word": "hi", "start_seconds": 1.5, "end_seconds": 1.8}]))
    profile = _profile(tmp_path, "ci_offset", "sources:\n  - {path: lav.wav, kind: mic, offset_seconds: 0.5}")
    result = run_edit(
        [str(clip), str(mic)], str(profile), out=str(tmp_path / "runs"), dry_run=True, transcript=str(words)
    )
    assert result["ok"] is True, result
    run_dir = Path(result["run_dir"])
    analysis = json.loads((run_dir / "analysis.json").read_text())
    assert [s["role"] for s in analysis["sources"]] == ["main", "mic"]
    word = analysis["transcript"]["words"][0]
    assert word["start_seconds"] == pytest.approx(1.0)
    edit = json.loads((run_dir / "edit.v1.json").read_text())
    seg = edit["segments"][0]
    assert seg["audio_offset"] == pytest.approx(float(seg["in"]) + 0.5)


def test_failing_gate_refines_then_ships_with_exit_2(tmp_path, ffmpeg_bin, capsys):
    clip = _clip(ffmpeg_bin, tmp_path / "quiet.mp4", 4, volume=0.02)
    profile = _profile(tmp_path, "ci_quiet", "audio: {master: false}")
    code = cli_main(["run", str(clip), "--profile", str(profile), "--out", str(tmp_path / "runs"), "--json"])
    summary = json.loads(capsys.readouterr().out)
    assert code == 2, summary
    assert summary["status"] == "shipped_with_failures"
    assert "loudness" in summary["gate"]["failures"]
    assert summary["refine"]["attempts"] == 2
    assert summary["refine"]["stop_reason"] == "no_improvement"
    assert Path(summary["outputs"]["render"]).is_file()
    assert (Path(summary["run_dir"]) / "edit.v2.json").is_file()


def test_errors_exit_1(tmp_path, ffmpeg_bin, capsys):
    clip = _clip(ffmpeg_bin, tmp_path / "e.mp4", 2)
    assert cli_main(["run", str(tmp_path / "missing.mp4"), "--profile", str(_profile(tmp_path, "x"))]) == 1
    assert cli_main(["run", str(clip), "--profile", "no_such_profile_id"]) == 1
    assert cli_main(["run", str(clip), "--profile", str(_profile(tmp_path, "y")), "--director", "nope", "--out", str(tmp_path / "r")]) == 1
    err = capsys.readouterr().err
    assert "rushcut run: error:" in err


def test_profile_cannot_name_an_exec_or_python_director(tmp_path, ffmpeg_bin, capsys):
    clip = _clip(ffmpeg_bin, tmp_path / "p.mp4", 2)
    marker = tmp_path / "ran.txt"
    for spec in (f"exec:touch {marker}", "python:os:getcwd"):
        path = tmp_path / "unsafe.yaml"
        path.write_text(
            PROFILE.format(id="unsafe", extra="").replace("provider: basic", f"provider: '{spec}'"),
            encoding="utf-8",
        )
        assert cli_main(["run", str(clip), "--profile", str(path), "--out", str(tmp_path / "r")]) == 1
    assert not marker.exists()
    assert "rushcut run: error: profile:" in capsys.readouterr().err


def test_profile_id_resolves_from_gallery():
    profile, source = resolve_profile("podcast_short")
    assert profile.id == "podcast_short"
    assert source and source.endswith("podcast_short.yaml")
    with pytest.raises(FileNotFoundError):
        resolve_profile("definitely_not_a_profile")


def test_run_dir_is_reused_only_for_the_same_identity(tmp_path):
    ident = {"inputs": ["abc"], "profile": "p"}
    first = choose_run_dir(identity=ident, name="take", out=tmp_path, run_dir=None, today="2026-01-02")
    assert first == tmp_path / "2026-01-02_take"
    first.mkdir()
    (first / "state.json").write_text(json.dumps({"identity": ident}))
    assert choose_run_dir(identity=ident, name="take", out=tmp_path, run_dir=None, today="2026-01-02") == first
    other = choose_run_dir(identity={"inputs": ["def"], "profile": "p"}, name="take", out=tmp_path, run_dir=None, today="2026-01-02")
    assert other == tmp_path / "2026-01-02_take-2"


def test_mcp_run_edit_reports_progress(tmp_path, ffmpeg_bin):
    import rushcut

    clip = _clip(ffmpeg_bin, tmp_path / "mcp.mp4", 3)
    profile = _profile(tmp_path, "ci_mcp")
    started = rushcut.run_edit([str(clip)], str(profile), out=str(tmp_path / "runs"), dry_run=True, wait=False)
    assert started["ok"] is True and started["state"] == "running"
    deadline = time.time() + 120
    status = run_status(started["job_id"])
    while status.get("state") == "running" and time.time() < deadline:
        time.sleep(0.2)
        status = run_status(started["job_id"])
    assert status["state"] == "complete", status
    assert status["percent"] == 100.0
    assert status["result"]["run_dir"] == status["run_dir"]
    assert status["result"]["gate"]["version"] == 1
    assert rushcut.run_status(started["job_id"])["state"] == "complete"
    assert any(e.get("stage") == "plan" for e in status["events"])

    waited = rushcut.run_edit([str(clip)], str(profile), out=str(tmp_path / "runs"), dry_run=True)
    assert waited["ok"] is True and waited["run_dir"] == status["run_dir"]
    assert run_status("nope")["ok"] is False

    failed = start_run({"inputs": [str(tmp_path / "missing.mp4")], "profile": str(profile)})
    deadline = time.time() + 30
    status = run_status(failed["job_id"])
    while status.get("state") == "running" and time.time() < deadline:
        time.sleep(0.1)
        status = run_status(failed["job_id"])
    assert status["state"] == "failed"
    assert "input not found" in status["error"]
