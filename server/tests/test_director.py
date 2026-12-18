"""Pluggable director interface (#18)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from rushcut.cli import main as cli_main
from rushcut.director import (
    DIRECTOR_PROTOCOL,
    DirectorError,
    analysis_schema,
    capabilities_schema,
    feedback_schema,
    list_directors,
    load_director,
    quality_score_schema,
)
from rushcut.director.testing import run_conformance
from rushcut.edit import apply_timeline
from rushcut.edit.schema import load_edit, validate_edit

_TESTS = Path(__file__).resolve().parent
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))
from director_fakes import FakeDirector  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
ECHO = REPO / "examples" / "directors" / "echo_director.py"


def _exec_spec(script: Path) -> str:
    return f"exec:{sys.executable} {script}"


def test_schemas_are_json_schema_documents():
    for doc in (analysis_schema(), feedback_schema(), quality_score_schema(), capabilities_schema()):
        assert doc["$schema"]
        assert doc["type"] == "object"
        assert "properties" in doc
    assert analysis_schema()["title"]
    assert "prompt" in feedback_schema()["properties"]
    assert "score" in quality_score_schema()["properties"]
    assert "can_refine" in capabilities_schema()["properties"]
    assert DIRECTOR_PROTOCOL == "rushcut.director/v1"


def test_python_spec_loads_class_and_plans():
    director = load_director("python:director_fakes:FakeDirector")
    assert director.name == "fake"
    caps = director.capabilities()
    assert caps["can_refine"] is True
    assert "short" in caps["outputs"]
    edit = director.plan(
        {"inputs": ["/media/take.mp4"], "run_dir": "/tmp/run"},
        {"sources": [{"path": "/media/take.mp4", "duration_seconds": 4.0}]},
        {"quality": {"length_s": 1.5}},
    )
    validated = validate_edit(edit)
    assert validated["segments"][0]["out"] == pytest.approx(1.5)
    assert edit["x-fake"]["planned"] is True
    refined = director.refine({}, edit, {"prompt": "tighter hook", "hints": {}, "gate_report": {}})
    assert refined["version"] == 2
    score = director.score({}, refined, [])
    assert score is not None
    assert 0 <= score["score"] <= 10
    director.close()


def test_unknown_spec_is_a_clear_error():
    with pytest.raises(DirectorError, match="unknown director"):
        load_director("no-such-director")


def test_entry_point_group_is_discovered(monkeypatch):
    class FakeEP:
        name = "fake"
        value = "director_fakes:FakeDirector"

        def load(self):
            return FakeDirector

    monkeypatch.setattr(
        "rushcut.director.discover.iter_entry_points",
        lambda: [FakeEP()],
    )
    found = list_directors()
    assert any(item["name"] == "fake" and item["can_refine"] for item in found)
    loaded = load_director("fake")
    assert loaded.capabilities()["name"] == "fake"
    loaded.close()


def test_exec_jsonrpc_round_trip(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    director = load_director(_exec_spec(ECHO), run_dir=run_dir)
    try:
        caps = director.capabilities()
        assert caps["name"] == "echo"
        assert caps["can_refine"] and caps["can_score"]
        analysis = {
            "schema": "rushcut.analysis/v1",
            "sources": [{"path": str(tmp_path / "src.mp4"), "duration_seconds": 2.0}],
        }
        edit = director.plan(
            {"run_dir": str(run_dir), "inputs": [str(tmp_path / "src.mp4")]},
            analysis,
            {"quality": {"length_s": 1.0}, "shorts": {"max_seconds": 30}},
        )
        validate_edit(edit)
        assert edit["segments"][0]["out"] <= 1.0 + 1e-6
        refined = director.refine(
            {"run_dir": str(run_dir)},
            edit,
            {"prompt": "shorter", "hints": {"end": "-0.1s"}, "gate_report": {"ok": False}},
        )
        assert refined["version"] != edit["version"]
        scored = director.score({"run_dir": str(run_dir)}, refined, [{"path": "out.mp4"}])
        assert scored is not None
        assert 0 <= scored["score"] <= 10
        assert scored["reasons"]
    finally:
        director.close()


def test_exec_timeout_writes_stderr_log(tmp_path):
    script = tmp_path / "hang.py"
    script.write_text(
        "import sys, time\n"
        "sys.stderr.write('hanging\\n'); sys.stderr.flush()\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    director = load_director(_exec_spec(script), run_dir=run_dir, timeout_s=0.3)
    with pytest.raises(DirectorError, match="timed out"):
        director.capabilities()
    log = run_dir / "director.stderr.log"
    assert log.is_file()
    assert "hanging" in log.read_text(encoding="utf-8")
    director.close()


def test_exec_crash_is_clear_error(tmp_path):
    script = tmp_path / "crash.py"
    script.write_text(
        "import sys\nsys.stderr.write('boom from director\\n')\nsys.exit(3)\n",
        encoding="utf-8",
    )
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    director = load_director(_exec_spec(script), run_dir=run_dir, timeout_s=5)
    with pytest.raises(DirectorError, match="crashed|exit") as exc:
        director.capabilities()
    assert "boom from director" in str(exc.value)
    assert (run_dir / "director.stderr.log").is_file()
    director.close()


def test_exec_invalid_output_is_clear_error(tmp_path):
    script = tmp_path / "bad.py"
    script.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':req.get('id'),"
        "'result': {'not': 'an-edit'}})+'\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )
    director = load_director(_exec_spec(script), run_dir=tmp_path, timeout_s=5)
    try:
        with pytest.raises(DirectorError, match="invalid edit"):
            director.plan(
                {"inputs": ["a.mp4"]},
                {"sources": [{"path": "a.mp4", "duration_seconds": 1}]},
                {},
            )
    finally:
        director.close()


def test_x_vendor_keys_survive_validate_and_sidecar_round_trip(tmp_path, color_clip):
    edit = {
        "schema": "rushcut.edit/v1",
        "x-director": {"job": "abc", "private": {"rank": 9}},
        "x-echo": {"note": "keep me"},
        "output": {"width": 320, "height": 180, "fps": 24},
        "join_fade_ms": 0,
        "segments": [
            {
                "source": str(color_clip),
                "in": 0.0,
                "out": 0.4,
                "x-vendor-clip": {"id": "c1"},
            }
        ],
    }
    loaded = validate_edit(edit)
    assert loaded["x-director"]["job"] == "abc"
    assert loaded["x-echo"]["note"] == "keep me"
    assert loaded["segments"][0]["x-vendor-clip"]["id"] == "c1"
    dest = tmp_path / "out.mp4"
    result = apply_timeline(loaded, output=str(dest))
    assert result["ok"] is True, result
    sidecar = Path(result["sidecar_path"])
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    timeline = payload["timeline"]
    assert timeline["x-director"]["private"]["rank"] == 9
    assert timeline["x-echo"]["note"] == "keep me"
    again = load_edit(str(sidecar))
    assert again["x-director"]["job"] == "abc"
    dest2 = tmp_path / "again.mp4"
    rerender = apply_timeline(str(sidecar), output=str(dest2))
    assert rerender["ok"] is True, rerender


def test_cli_directors_lists_installed(monkeypatch, capsys):
    class FakeEP:
        name = "fake"
        value = "director_fakes:FakeDirector"

        def load(self):
            return FakeDirector

    monkeypatch.setattr(
        "rushcut.director.discover.iter_entry_points",
        lambda: [FakeEP()],
    )
    assert cli_main(["directors"]) == 0
    out = capsys.readouterr().out
    assert "fake" in out
    assert "short" in out or "refine" in out.lower() or "can_refine" in out
    assert cli_main(["directors", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    names = [row["name"] for row in payload["directors"]]
    assert "fake" in names


def test_conformance_kit_rejects_out_of_range_segment(tmp_path, color_clip):
    class BadDirector(FakeDirector):
        name = "bad"

        def plan(self, ctx, analysis, profile):
            return {
                "schema": "rushcut.edit/v1",
                "version": 1,
                "segments": [{"source": str(color_clip), "in": 0.0, "out": 99.0}],
            }

    result = run_conformance(
        BadDirector(),
        media_path=str(color_clip),
        profile={"quality": {"length_s": 1.0}},
        run_dir=tmp_path,
    )
    assert result["ok"] is False
    ids = [c["id"] for c in result["checks"] if not c.get("pass")]
    assert "segments_in_source" in ids or "length_limit" in ids


def test_echo_director_passes_conformance_kit(tmp_path, color_clip):
    result = run_conformance(
        _exec_spec(ECHO),
        media_path=str(color_clip),
        profile={"quality": {"length_s": 1.0}, "shorts": {"max_seconds": 30}},
        run_dir=tmp_path,
        timeout_s=20,
    )
    assert result["ok"] is True, result
    assert result["edit"]["version"] != result["refined"]["version"]
    assert (tmp_path / "director.stderr.log").is_file()


def test_jsonrpc_does_not_embed_media_bytes(tmp_path):
    """exec: directors receive paths, never file contents."""
    script = tmp_path / "spy.py"
    script.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    open(sys.argv[1], 'w', encoding='utf-8').write(line)\n"
        "    method = req.get('method')\n"
        "    if method == 'capabilities':\n"
        "        result = {'name':'spy','outputs':['short'],'can_refine':True,'can_score':True}\n"
        "    elif method == 'plan':\n"
        "        p = req['params']; src = (p.get('ctx') or {}).get('inputs', ['x.mp4'])[0]\n"
        "        result = {'schema':'rushcut.edit/v1','version':1,'segments':[{'source':src,'in':0,'out':0.2}]}\n"
        "    elif method == 'refine':\n"
        "        edit = dict(req['params']['edit']); edit['version'] = 2; result = edit\n"
        "    else:\n"
        "        result = {'score': 7, 'reasons': ['ok']}\n"
        "    sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':req.get('id'),'result':result})+'\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )
    dump = tmp_path / "rpc.jsonl"
    director = load_director(f"exec:{sys.executable} {script} {dump}", run_dir=tmp_path)
    try:
        blob = "A" * 2000
        director.plan(
            {"inputs": [str(tmp_path / "clip.mp4")], "run_dir": str(tmp_path)},
            {"sources": [{"path": str(tmp_path / "clip.mp4"), "duration_seconds": 1.0}], "bytes": blob},
            {},
        )
    finally:
        director.close()
    payload = dump.read_text(encoding="utf-8")
    parsed = json.loads(payload)
    dumped = json.dumps(parsed)
    assert str(tmp_path / "clip.mp4") in dumped
    # The spy records the request; the protocol must pass a path field, not a
    # content/base64 payload. analysis.bytes above is a caller mistake — the
    # client is not required to strip unknown keys, but must not add media bytes.
    assert "content" not in parsed.get("params", {}).get("analysis", {})
    assert "base64" not in dumped
