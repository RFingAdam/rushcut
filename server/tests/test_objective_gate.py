"""Objective quality-gate checks (#22): fail and pass on synthetic media."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from rushcut.cli import check_output, main as cli_main
from rushcut.profile import profile_from_data
from rushcut.quality import (
    check_av_offset,
    check_black_frozen,
    check_caption_safe_area,
    check_chapters,
    check_clipped_audio,
    check_dead_air,
    check_director_score,
    check_duration,
    check_first_speech,
    check_loudness,
    feedback_from_result,
    refine_until_pass,
    run_checks,
    write_report,
)


def _ff(ffmpeg_bin: str, args: list[str]) -> None:
    proc = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-y", *args],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-800:])


def _av(
    ffmpeg_bin: str,
    dest: Path,
    *,
    duration: float = 2.0,
    color: str = "red",
    video: str | None = None,
    audio: str | None = None,
    extra: list[str] | None = None,
) -> Path:
    vsrc = video or f"color=c={color}:s=160x90:r=30:d={duration}"
    asrc = audio or f"sine=frequency=440:sample_rate=48000:duration={duration}"
    cmd = [
        "-f",
        "lavfi",
        "-i",
        vsrc,
        "-f",
        "lavfi",
        "-i",
        asrc,
        "-shortest",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "aac",
    ]
    if extra:
        cmd.extend(extra)
    cmd.append(str(dest))
    _ff(ffmpeg_bin, cmd)
    return dest


def _shape(check: dict) -> None:
    assert "id" in check and "pass" in check and "value" in check and "limit" in check
    assert "at_s" in check


def test_profile_quality_gate_fields_roundtrip():
    profile = profile_from_data(
        {
            "quality": {
                "gate": "strict",
                "min_score": 8.0,
                "max_refine_passes": 2,
                "length_s": 15.0,
                "pacing": {"max_dead_air_s": 0.8, "hook_within_s": 2.5},
                "loudness": {"target_lufs": -14.0, "true_peak_limit": -1.5},
            }
        }
    )
    assert profile.quality.min_score == 8.0
    assert profile.quality.max_refine_passes == 2
    assert profile.quality.length_s == 15.0
    assert profile.quality.pacing.max_dead_air_s == 0.8
    assert profile.quality.pacing.hook_within_s == 2.5
    assert profile.quality.loudness.target_lufs == -14.0
    assert profile.quality.loudness.true_peak_limit == -1.5


def test_duration_fail_and_pass(tmp_path, ffmpeg_bin):
    clip = _av(ffmpeg_bin, tmp_path / "dur.mp4", duration=2.0)
    fail = check_duration(str(clip), length_s=1.0)
    ok = check_duration(str(clip), length_s=3.0)
    _shape(fail)
    _shape(ok)
    assert fail["id"] == "duration"
    assert fail["pass"] is False
    assert fail["value"] > fail["limit"]
    assert ok["pass"] is True


def test_av_offset_70ms_fails_insync_passes(tmp_path, ffmpeg_bin):
    src = _av(ffmpeg_bin, tmp_path / "sync.mp4", duration=1.2, video="testsrc=s=160x90:r=30:d=1.2")
    delayed = tmp_path / "delay.mp4"
    _ff(
        ffmpeg_bin,
        [
            "-i",
            str(src),
            "-itsoffset",
            "0.070",
            "-i",
            str(src),
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c",
            "copy",
            str(delayed),
        ],
    )
    bad = check_av_offset(str(delayed))
    good = check_av_offset(str(src))
    _shape(bad)
    _shape(good)
    assert bad["id"] == "av_offset"
    assert bad["pass"] is False
    assert abs(float(bad["value"])) >= bad["limit"]
    assert good["pass"] is True


def test_loudness_minus_30_fails_target_passes(tmp_path, ffmpeg_bin):
    quiet = tmp_path / "quiet.wav"
    _ff(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=3,volume=0.005",
            "-c:a",
            "pcm_s16le",
            str(quiet),
        ],
    )
    loud = tmp_path / "loud.wav"
    _ff(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=3,volume=2.5",
            "-c:a",
            "pcm_s16le",
            str(loud),
        ],
    )
    fail = check_loudness(str(quiet), target_lufs=-14.0, tolerance_lu=1.0, true_peak_limit=-1.0)
    ok = check_loudness(str(loud), target_lufs=-14.0, tolerance_lu=1.0, true_peak_limit=0.0)
    _shape(fail)
    _shape(ok)
    assert fail["id"] == "loudness"
    assert fail["pass"] is False
    assert fail["value"] <= -20
    assert ok["pass"] is True
    assert abs(float(ok["value"]) - (-14.0)) <= 1.0


def test_black_stretch_2s_fails_motion_passes(tmp_path, ffmpeg_bin):
    black = tmp_path / "black.mp4"
    _ff(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=s=160x90:r=24:d=0.4",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x90:r=24:d=2.0",
            "-f",
            "lavfi",
            "-i",
            "testsrc=s=160x90:r=24:d=0.4",
            "-filter_complex",
            "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
            "-map",
            "[v]",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(black),
        ],
    )
    motion = tmp_path / "motion.mp4"
    _ff(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=s=160x90:r=24:d=1.5",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(motion),
        ],
    )
    fail = check_black_frozen(str(black), max_stretch_s=0.5)
    ok = check_black_frozen(str(motion), max_stretch_s=0.5)
    _shape(fail)
    _shape(ok)
    assert fail["id"] == "black_frozen"
    assert fail["pass"] is False
    assert fail["value"] >= 1.5
    assert fail.get("at_s") is not None
    assert ok["pass"] is True


def test_freeze_insert_fails_still_and_motion_pass(tmp_path, ffmpeg_bin):
    frozen = tmp_path / "freeze_eof.mp4"
    _ff(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=s=160x90:r=24:d=0.6",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=160x90:r=24:d=1.5",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(frozen),
        ],
    )
    still = tmp_path / "still.mp4"
    _ff(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=160x90:r=24:d=1.2",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(still),
        ],
    )
    fail = check_black_frozen(str(frozen), max_stretch_s=0.5)
    ok = check_black_frozen(str(still), max_stretch_s=0.5)
    _shape(fail)
    _shape(ok)
    assert fail["id"] == "black_frozen"
    assert fail["pass"] is False
    assert fail["value"] >= 0.5
    assert fail.get("at_s") is not None
    assert ok["pass"] is True


def test_dead_air_fail_and_pass():
    words = [{"start_seconds": 0.0, "end_seconds": 0.3, "word": "hi"}]
    fail = check_dead_air(words, duration_seconds=3.0, max_dead_air_s=0.8)
    ok = check_dead_air(
        [
            {"start_seconds": 0.0, "end_seconds": 0.4, "word": "hi"},
            {"start_seconds": 0.5, "end_seconds": 0.9, "word": "there"},
        ],
        duration_seconds=1.0,
        max_dead_air_s=0.8,
    )
    _shape(fail)
    _shape(ok)
    assert fail["id"] == "dead_air"
    assert fail["pass"] is False
    assert fail["value"] >= 0.8
    assert fail.get("at_s") is not None
    assert ok["pass"] is True


def test_first_speech_fail_and_pass_shorts():
    late = [{"start_seconds": 4.0, "end_seconds": 4.4, "word": "hey"}]
    early = [{"start_seconds": 0.4, "end_seconds": 0.8, "word": "hey"}]
    fail = check_first_speech(late, hook_within_s=2.0)
    ok = check_first_speech(early, hook_within_s=2.0)
    _shape(fail)
    _shape(ok)
    assert fail["id"] == "first_speech"
    assert fail["pass"] is False
    assert fail["value"] > fail["limit"]
    assert fail.get("at_s") == 4.0
    assert ok["pass"] is True


def test_caption_safe_area_fail_and_pass(tmp_path):
    play = (1080, 1920)
    bad = tmp_path / "low.ass"
    bad.write_text(
        "[Script Info]\nPlayResX: 1080\nPlayResY: 1920\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Arial,64,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,"
        "0,0,0,0,100,100,0,0,1,6,2,2,0,0,0,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,too low\n",
        encoding="utf-8",
    )
    good = tmp_path / "safe.ass"
    good.write_text(
        "[Script Info]\nPlayResX: 1080\nPlayResY: 1920\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Arial,64,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,"
        "0,0,0,0,100,100,0,0,1,6,2,2,40,40,400,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,safe\n",
        encoding="utf-8",
    )
    fail = check_caption_safe_area(str(bad), play_res=play)
    ok = check_caption_safe_area(str(good), play_res=play)
    _shape(fail)
    _shape(ok)
    assert fail["id"] == "caption_safe_area"
    assert fail["pass"] is False
    assert ok["pass"] is True


def test_clipped_audio_fail_and_pass(tmp_path, ffmpeg_bin):
    clipped = tmp_path / "clip.wav"
    _ff(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=1,volume=20dB",
            "-c:a",
            "pcm_s16le",
            str(clipped),
        ],
    )
    clean = tmp_path / "clean.wav"
    _ff(
        ffmpeg_bin,
        [
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=1,volume=0.1",
            "-c:a",
            "pcm_s16le",
            str(clean),
        ],
    )
    fail = check_clipped_audio(str(clipped))
    ok = check_clipped_audio(str(clean))
    _shape(fail)
    _shape(ok)
    assert fail["id"] == "clipped_audio"
    assert fail["pass"] is False
    assert ok["pass"] is True


def test_chapters_fail_and_pass():
    fail = check_chapters(
        [{"t_sec": 1.0, "title": "Late"}, {"t_sec": 5.0, "title": "Short"}],
        total_seconds=12.0,
    )
    ok = check_chapters(
        [
            {"t_sec": 0.0, "title": "Intro"},
            {"t_sec": 12.0, "title": "Middle"},
            {"t_sec": 24.0, "title": "End"},
        ],
        total_seconds=40.0,
    )
    _shape(fail)
    _shape(ok)
    assert fail["id"] == "chapters"
    assert fail["pass"] is False
    assert ok["pass"] is True


def test_director_score_fail_and_pass():
    fail = check_director_score(7, min_score=8, reason="hook is late")
    ok = check_director_score(8.5, min_score=8, reason="tight")
    _shape(fail)
    _shape(ok)
    assert fail["id"] == "director_score"
    assert fail["pass"] is False
    assert fail["value"] == 7
    assert fail["limit"] == 8
    assert ok["pass"] is True


def test_gate_pass_requires_objectives_and_min_score(tmp_path):
    edit = tmp_path / "edit.json"
    edit.write_text(
        json.dumps(
            {
                "segments": [{"start_seconds": 0.0, "end_seconds": 1.0, "path": "local.mp4"}],
                "applied_features": ["captions"],
                "chapters": [
                    {"t_sec": 0.0, "title": "Intro"},
                    {"t_sec": 12.0, "title": "Middle"},
                    {"t_sec": 24.0, "title": "End"},
                ],
            }
        ),
        encoding="utf-8",
    )
    profile = {
        "required_features": ["captions"],
        "quality": {
            "gate": "strict",
            "min_score": 8,
            "speech_boundary": {"mode": "off"},
            "loudness": {"mode": "off"},
        },
    }
    low = run_checks(
        target=str(edit),
        profile=profile,
        director_score=6,
        director_reason="thin hook",
        version="v0",
    )
    assert low["ok"] is False
    ids = {c["id"]: c for c in low["checks"]}
    assert ids["director_score"]["pass"] is False
    high = run_checks(
        target=str(edit),
        profile=profile,
        director_score=9,
        director_reason="solid",
        version="v1",
    )
    assert high["ok"] is True
    assert high["director"]["score"] == 9
    assert high["version"] == "v1"


def test_report_json_and_md_include_director_and_version(tmp_path):
    result = {
        "ok": False,
        "passed": False,
        "gate": "strict",
        "target": str(tmp_path / "out.mp4"),
        "version": "v2",
        "director": {"score": 7, "reason": "dead air", "pass": False, "limit": 8},
        "checks": [
            {
                "id": "dead_air",
                "pass": False,
                "value": 2.1,
                "limit": 0.8,
                "at_s": 4.0,
            }
        ],
    }
    json_path = write_report(result, tmp_path)
    assert json_path
    payload = json.loads(Path(json_path).read_text(encoding="utf-8"))
    assert payload["version"] == "v2"
    assert payload["director"]["score"] == 7
    assert payload["director"]["reason"] == "dead air"
    assert payload["checks"][0]["at_s"] == 4.0
    md = Path(tmp_path) / "report.md"
    assert md.is_file()
    text = md.read_text(encoding="utf-8")
    assert "FAIL" in text
    assert "director" in text.lower()
    assert "v2" in text
    assert "dead_air" in text


def test_gate_modes_warn_and_off(tmp_path):
    words = [{"start_seconds": 0.0, "end_seconds": 0.2, "word": "hi"}]
    warn = run_checks(
        transcript={"words": words},
        cuts=[{"start_seconds": 0.0, "end_seconds": 4.0}],
        mode="warn",
        profile={"quality": {"pacing": {"max_dead_air_s": 0.5}, "speech_boundary": {"mode": "off"}}},
    )
    assert warn["ok"] is True
    assert warn["gate"] == "warn"
    dead = next(c for c in warn["checks"] if c["id"] == "dead_air")
    assert dead["pass"] is False
    assert dead["warned"] is True
    report_path = write_report(warn, tmp_path / "warn-report.json")
    payload = json.loads(Path(report_path).read_text(encoding="utf-8"))
    reported = next(c for c in payload["checks"] if c["id"] == "dead_air")
    assert reported["pass"] is False
    assert reported["warned"] is True
    off = run_checks(
        transcript={"words": words},
        cuts=[{"start_seconds": 0.0, "end_seconds": 4.0}],
        mode="off",
        profile={"quality": {"pacing": {"max_dead_air_s": 0.5}, "speech_boundary": {"mode": "off"}}},
    )
    assert off["ok"] is True
    assert off["gate"] == "off"


def test_feedback_lists_failing_ids_and_values():
    result = {
        "ok": False,
        "checks": [
            {"id": "loudness", "pass": False, "value": -30.0, "limit": 1.0, "at_s": None},
            {"id": "dead_air", "pass": False, "value": 2.0, "limit": 0.8, "at_s": 1.5},
            {"id": "duration", "pass": True, "value": 10.0, "limit": 15.0},
        ],
        "director": {"score": 6, "reason": "thin", "pass": False, "limit": 8},
    }
    fb = feedback_from_result(result)
    ids = [c["id"] for c in fb["checks"]]
    assert ids == ["loudness", "dead_air"]
    assert fb["checks"][1]["at_s"] == 1.5
    assert fb["director"]["score"] == 6


def test_refine_until_pass_keeps_best_and_stops_without_gain(tmp_path):
    states = [
        {"fail": 3, "score": 5},
        {"fail": 1, "score": 7},
        {"fail": 1, "score": 7},
        {"fail": 0, "score": 9},
    ]
    seen: list[int] = []

    def produce(feedback, version):
        idx = 0 if version is None else int(str(version).lstrip("v")) + 1
        idx = min(idx, len(states) - 1)
        seen.append(idx)
        state = states[idx]
        checks = [
            {
                "id": f"c{i}",
                "pass": i >= state["fail"],
                "value": i,
                "limit": 0,
                "at_s": None,
            }
            for i in range(3)
        ]
        passed = state["fail"] == 0
        return {
            "ok": passed,
            "passed": passed,
            "gate": "strict",
            "version": f"v{idx}",
            "checks": checks,
            "director": {
                "score": state["score"],
                "reason": "iter",
                "pass": state["score"] >= 8,
                "limit": 8,
            },
        }

    result = refine_until_pass(produce, max_passes=4, min_score=8, dest=tmp_path)
    assert result["stop_reason"] == "no_improvement"
    assert result["best"]["version"] == "v1"
    assert result["attempts"] == 3
    assert [c["id"] for c in result["feedback"]["checks"]]
    best_report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert best_report["version"] == "v1"


def test_refine_until_pass_stops_on_pass():
    def produce(feedback, version):
        n = 0 if version is None else 1
        passed = n >= 1
        return {
            "ok": passed,
            "passed": passed,
            "gate": "strict",
            "version": f"v{n}",
            "checks": [{"id": "duration", "pass": passed, "value": 20 if not passed else 10, "limit": 15}],
            "director": {"score": 9, "reason": "ok", "pass": True, "limit": 8},
        }

    result = refine_until_pass(produce, max_passes=3, min_score=8)
    assert result["ok"] is True
    assert result["best"]["version"] == "v1"
    assert result["stop_reason"] == "passed"
    assert result["attempts"] == 2


def test_run_checks_profile_wires_objective_media_checks(tmp_path, ffmpeg_bin):
    clip = _av(ffmpeg_bin, tmp_path / "obj.mp4", duration=1.0, video="testsrc=s=160x90:r=30:d=1.0")
    result = run_checks(
        target=str(clip),
        profile={
            "quality": {
                "gate": "warn",
                "length_s": 5.0,
                "loudness": {"mode": "off"},
            }
        },
    )
    ids = {c["id"] for c in result["checks"]}
    assert {"av_offset", "black_frozen", "clipped_audio", "duration"} <= ids
    assert result["ok"] is True
    plain = run_checks(target=str(clip), mode="warn")
    plain_ids = {c["id"] for c in plain["checks"]}
    assert {"av_offset", "black_frozen", "clipped_audio", "loudness"} <= plain_ids
    assert "duration" not in plain_ids
    loud = next(c for c in plain["checks"] if c["id"] == "loudness")
    assert loud["pass"] is False
    assert loud["warned"] is True
    assert plain["ok"] is True


def test_cli_check_and_check_output_mcp(tmp_path):
    edit = tmp_path / "edit.json"
    edit.write_text(
        json.dumps(
            {
                "segments": [{"start_seconds": 0.0, "end_seconds": 1.0, "path": "local.mp4"}],
                "applied_features": ["captions"],
            }
        ),
        encoding="utf-8",
    )
    profile = tmp_path / "edit_profile.yaml"
    profile.write_text(
        "schema: rushcut.profile/v1\nrequired_features: [captions]\n"
        "quality:\n  gate: strict\n  min_score: 8\n  speech_boundary:\n    mode: \"off\"\n",
        encoding="utf-8",
    )
    code = cli_main(
        [
            "check",
            str(edit),
            "--profile",
            str(profile),
            "--director-score",
            "9",
            "--director-reason",
            "tight",
            "--version",
            "v0",
        ]
    )
    assert code == 0
    mcp = check_output(
        target=str(edit),
        profile=str(profile),
        director_score=5,
        director_reason="thin",
        version="v0",
    )
    assert mcp["ok"] is False
    assert any(c["id"] == "director_score" for c in mcp["checks"])
    assert (tmp_path / "report.md").is_file() or Path(mcp.get("report_path") or "").with_suffix(".md").is_file()
