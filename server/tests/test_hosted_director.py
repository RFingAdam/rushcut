"""Hosted director client (#25) against a local mock service. No network."""
from __future__ import annotations

import json
import logging
import math
import sys
import tomllib
from importlib import metadata
from pathlib import Path

import pytest

from rushcut.director import (
    DirectorError,
    director_spec_from_profile,
    load_director,
    load_profile_director,
)
from rushcut.director.testing import run_conformance
from rushcut.directors.hosted import (
    ENV_KEY,
    ENV_URL,
    HostedDirector,
    HostedError,
)
from rushcut.edit.schema import validate_edit
from rushcut.profile import profile_from_data

_TESTS = Path(__file__).resolve().parent
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))
from hosted_mock import MockHostedService, StorageServer  # noqa: E402

SERVER = _TESTS.parent
API_KEY = "rk_test_9f8e7d6c5b4a39281706f5e4d3c2b1a0"


@pytest.fixture
def service(monkeypatch):
    with MockHostedService(API_KEY, chunk_size=1000) as svc:
        monkeypatch.setenv(ENV_URL, svc.url)
        monkeypatch.setenv(ENV_KEY, API_KEY)
        monkeypatch.delenv("RUSHCUT_HOSTED_TIMEOUT_S", raising=False)
        yield svc


@pytest.fixture
def media(tmp_path) -> Path:
    path = tmp_path / "media" / "take.mp4"
    path.parent.mkdir()
    path.write_bytes(bytes(range(256)) * 18 + b"tail")  # 4612 bytes -> 5 chunks of 1000
    return path


def _director(**kwargs) -> HostedDirector:
    kwargs.setdefault("sleep", lambda _s: None)
    kwargs.setdefault("poll_interval_s", 0.0)
    kwargs.setdefault("backoff_s", 0.0)
    return HostedDirector(**kwargs)


def _ctx(run_dir: Path, media: Path) -> dict:
    return {"run_dir": str(run_dir), "workdir": str(run_dir), "inputs": [str(media)]}


def _analysis(media: Path) -> dict:
    return {
        "schema": "rushcut.analysis/v1",
        "path": str(media),
        "sources": [{"path": str(media), "duration_seconds": 4.0}],
    }


PROFILE = {
    "schema": "rushcut.profile/v1",
    "quality": {"length_s": 3},
    "director": {"provider": "hosted", "options": {"style": "tight"}},
}


def _grep_tree(root: Path, needle: str) -> list[str]:
    hits = []
    for path in root.rglob("*"):
        if path.is_file() and needle.encode() in path.read_bytes():
            hits.append(str(path))
    return hits


# --------------------------------------------------------------------------- config


def test_unset_url_is_a_clear_error(monkeypatch, tmp_path, media):
    monkeypatch.delenv(ENV_URL, raising=False)
    monkeypatch.setenv(ENV_KEY, API_KEY)
    with pytest.raises(DirectorError, match="RUSHCUT_HOSTED_URL is not set"):
        _director().plan(_ctx(tmp_path, media), _analysis(media), PROFILE)


def test_unset_key_is_a_clear_error(monkeypatch, tmp_path, media):
    monkeypatch.setenv(ENV_URL, "https://hosted.invalid")
    monkeypatch.delenv(ENV_KEY, raising=False)
    with pytest.raises(HostedError, match="RUSHCUT_HOSTED_API_KEY is not set") as info:
        _director().plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert info.value.code == "not_configured"


@pytest.mark.parametrize(
    "url",
    ["http://hosted.invalid", "ftp://127.0.0.1", "https://user:pw@hosted.invalid", "https://h.invalid/?a=1"],
)
def test_base_url_must_be_https_without_credentials(monkeypatch, tmp_path, media, url):
    monkeypatch.setenv(ENV_URL, url)
    monkeypatch.setenv(ENV_KEY, API_KEY)
    with pytest.raises(HostedError) as info:
        _director().plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert info.value.code == "not_configured"
    assert API_KEY not in str(info.value)


def test_capabilities_are_offline(monkeypatch):
    monkeypatch.delenv(ENV_URL, raising=False)
    monkeypatch.delenv(ENV_KEY, raising=False)
    caps = HostedDirector().capabilities()
    assert caps["name"] == "hosted"
    assert caps["can_refine"] is True and caps["can_score"] is True
    assert set(caps["outputs"]) >= {"short", "longform"}
    assert caps["configured"] is False


# --------------------------------------------------------------------------- flow


def test_plan_refine_score_round_trip(service, tmp_path, media, caplog):
    caplog.set_level(logging.DEBUG)
    run_dir = tmp_path / "run"
    director = _director()
    edit = director.plan(_ctx(run_dir, media), _analysis(media), PROFILE)

    validate_edit(edit)
    assert edit["version"] == 1
    assert edit["segments"][0]["source"] == str(media)
    hosted = edit["x-hosted"]
    assert hosted["run_id"].startswith("run_")
    assert hosted["media"] == {"m0": str(media)}
    assert hosted["renders"] and Path(hosted["renders"][0]["path"]).is_file()
    assert (run_dir / "hosted" / "v1" / "edit.v1.json").is_file()
    assert (run_dir / "hosted" / "v1" / "out" / "short_01.mp4").is_file()
    assert (run_dir / "hosted" / "v1" / "report.v1.json").is_file()
    assert json.loads((run_dir / "hosted" / "run.json").read_text())["version"] == 1
    assert not list(run_dir.rglob("*.part"))

    # Upload was chunked and the server holds the exact bytes.
    (upload,) = service.uploads.values()
    assert bytes(upload["data"]) == media.read_bytes()
    assert upload["filename"] == "take.mp4"
    puts = [r for r in service.requests if r["method"] == "PUT"]
    assert len(puts) == math.ceil(media.stat().st_size / 1000)

    # No local path leaves the machine; profile and options go as is.
    create = next(r for r in service.requests if r["method"] == "POST" and r["path"] == "/v1/runs")
    sent = json.loads(create["body"])
    assert str(media) not in create["body"].decode()
    assert str(media.parent) not in create["body"].decode()
    assert sent["analysis"]["sources"][0]["path"] == "media:m0"
    assert sent["media"] == [{"id": "m0", "upload_id": upload["upload_id"]}]
    assert sent["profile"]["director"]["options"] == {"style": "tight"}
    assert create["headers"].get("idempotency-key")

    refined = director.refine(
        _ctx(run_dir, media),
        edit,
        {"prompt": f"tighten {media}", "hints": {}, "gate_report": {"ok": False, "checks": []}},
    )
    assert refined["version"] == 2
    assert refined["segments"][0]["source"] == str(media)
    assert refined["segments"][0]["out"] < edit["segments"][0]["out"]
    (run,) = service.runs.values()
    refine_body = json.dumps(run["refines"][0])
    assert str(media) not in refine_body
    assert "x-hosted" not in run["refines"][0]["edit"]
    assert run["refines"][0]["feedback"]["prompt"] == "tighten media:m0"
    assert (run_dir / "hosted" / "v2" / "edit.v2.json").is_file()

    score = director.score(_ctx(run_dir, media), refined, [])
    assert score == {"score": 7.5, "reasons": ["mock reason"]}

    # The key never reaches the run dir or the logs.
    assert _grep_tree(tmp_path, API_KEY) == []
    assert API_KEY not in caplog.text
    # Every request was authenticated with the bearer header.
    assert all(r["headers"].get("authorization") == f"Bearer {API_KEY}" for r in service.requests)


def test_score_none_when_report_has_no_score(service, tmp_path, media):
    service.report_score = None
    director = _director()
    edit = director.plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert director.score(_ctx(tmp_path, media), edit, []) is None


def test_plan_without_run_dir_keeps_edit_in_memory(service, tmp_path, media):
    edit = _director().plan({"inputs": [str(media)]}, _analysis(media), PROFILE)
    assert edit["x-hosted"]["renders"] == []
    assert edit["segments"][0]["source"] == str(media)


def test_url_input_is_sent_as_url(service, tmp_path):
    url = "https://media.invalid/clip.mp4"
    edit = _director().plan({"inputs": [url]}, {"sources": [{"path": url, "duration_seconds": 3}]}, PROFILE)
    assert edit["segments"][0]["source"] == url
    assert not service.uploads
    (run,) = service.runs.values()
    assert run["payload"]["media"] == [{"id": "m0", "url": url}]


def test_conformance_kit_against_mock(service, color_clip, tmp_path):
    report = run_conformance(
        _director(),
        media_path=color_clip,
        profile={"quality": {"length_s": 1.5}, "director": {"provider": "hosted"}},
        run_dir=tmp_path / "conf",
    )
    assert report["ok"], report
    assert _grep_tree(tmp_path, API_KEY) == []


# --------------------------------------------------------------------------- uploads


def test_upload_resumes_after_interruption(service, tmp_path, media):
    service.fail_puts_from = 2
    with pytest.raises(HostedError) as info:
        _director(retries=1).plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert info.value.status == 503
    (upload,) = service.uploads.values()
    assert len(upload["data"]) == 2000 and not upload["complete"]

    service.fail_puts_from = None
    edit = _director().plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert edit["version"] == 1
    assert len(service.uploads) == 1  # same upload resumed, not a new one
    assert bytes(upload["data"]) == media.read_bytes()
    assert service.put_bytes == media.stat().st_size  # no byte sent twice
    assert service.put_offsets == [0, 1000, 2000, 3000, 4000]


def test_lost_chunk_ack_resyncs_offset(service, tmp_path, media):
    service.lose_ack_once = True
    _director().plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    (upload,) = service.uploads.values()
    assert upload["complete"] and bytes(upload["data"]) == media.read_bytes()
    assert service.put_bytes == media.stat().st_size
    assert any(r["method"] == "GET" and r["path"].startswith("/v1/uploads/") for r in service.requests)


def test_completed_upload_is_not_sent_again(service, tmp_path, media):
    director = _director()
    director.plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    before = service.put_bytes
    director.plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert service.put_bytes == before


def test_empty_media_is_refused(service, tmp_path):
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    with pytest.raises(HostedError, match="empty"):
        _director().plan({"inputs": [str(empty)]}, {}, PROFILE)


# --------------------------------------------------------------------------- downloads


def test_corrupt_download_is_retried(service, tmp_path, media):
    service.corrupt_downloads["out/short_01.mp4"] = 1
    _director().plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    data = (tmp_path / "hosted" / "v1" / "out" / "short_01.mp4").read_bytes()
    assert data == b"render-v1-" * 300


def test_corrupt_download_fails_and_leaves_no_file(service, tmp_path, media):
    service.corrupt_downloads["out/short_01.mp4"] = 99
    with pytest.raises(HostedError) as info:
        _director(retries=2).plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert info.value.code == "artifact_mismatch"
    out = tmp_path / "hosted" / "v1" / "out"
    assert not (out / "short_01.mp4").exists()
    assert not list(tmp_path.rglob("*.part"))


def test_redirected_download_does_not_forward_the_key(service, tmp_path, media):
    with StorageServer() as storage:
        service.redirect_renders_to = storage
        _director().plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
        assert storage.seen_headers, "render download should have been redirected"
        assert all("authorization" not in headers for headers in storage.seen_headers)
    assert (tmp_path / "hosted" / "v1" / "out" / "short_01.mp4").read_bytes() == b"render-v1-" * 300


def test_unsafe_artifact_name_is_refused(service, tmp_path, media):
    service.unsafe_artifact_name = True
    with pytest.raises(HostedError, match="unsafe artifact name"):
        _director().plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert not (tmp_path / "escape.txt").exists()


def test_artifact_echoing_the_key_is_refused(service, tmp_path, media):
    service.echo_key_in_edit = True
    with pytest.raises(HostedError, match="contains the API key"):
        _director().plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert _grep_tree(tmp_path, API_KEY) == []


# --------------------------------------------------------------------------- errors


def test_wrong_key_is_unauthorized_and_key_not_in_message(service, monkeypatch, tmp_path, media):
    monkeypatch.setenv(ENV_KEY, "rk_wrong_key_value_123456")
    with pytest.raises(HostedError) as info:
        _director().plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert info.value.code == "unauthorized" and info.value.status == 401
    assert "rk_wrong_key_value_123456" not in str(info.value)


def test_rate_limit_is_retried_with_retry_after(service, tmp_path, media):
    service.status_429_once = True
    waits: list[float] = []
    edit = _director(sleep=waits.append).plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert edit["version"] == 1
    assert 3.0 in waits


def test_failed_run_reports_code(service, tmp_path, media):
    service.fail_run_with = {"code": "invalid_profile", "message": "length_s too short"}
    with pytest.raises(HostedError, match="length_s too short") as info:
        _director().plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert info.value.code == "invalid_profile"


def test_timeout_cancels_the_run(service, tmp_path, media):
    service.never_finish = True
    with pytest.raises(HostedError, match="timed out") as info:
        _director(timeout_s=0.0).plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert info.value.code == "timeout"
    (run,) = service.runs.values()
    assert run["status"] == "cancelled"


def test_unreachable_service(monkeypatch, tmp_path, media):
    with MockHostedService(API_KEY) as svc:
        url = svc.url
    monkeypatch.setenv(ENV_URL, url)  # closed port
    monkeypatch.setenv(ENV_KEY, API_KEY)
    with pytest.raises(HostedError) as info:
        _director(retries=1).plan(_ctx(tmp_path, media), _analysis(media), PROFILE)
    assert info.value.code == "unreachable"
    assert API_KEY not in str(info.value)


def test_refine_needs_a_hosted_edit(service, tmp_path):
    edit = {"schema": "rushcut.edit/v1", "segments": [{"source": "/a.mp4", "in": 0, "out": 1}]}
    with pytest.raises(HostedError, match="x-hosted.run_id"):
        _director().refine({}, edit, {"prompt": "x"})


def test_key_in_profile_is_refused(service, tmp_path, media):
    profile = {"director": {"provider": "hosted", "options": {"auth": API_KEY}}}
    with pytest.raises(HostedError, match="API key appears in the profile"):
        _director().plan(_ctx(tmp_path, media), _analysis(media), profile)
    assert not service.uploads


@pytest.mark.parametrize("key", ["api_key", "token", "password", "authorization", "hosted_api_key"])
def test_profile_model_rejects_secret_keys(key):
    with pytest.raises(ValueError, match="secrets are not allowed"):
        profile_from_data({"director": {"provider": "hosted", "options": {key: "x"}}})


# --------------------------------------------------------------------------- selection


def test_profile_provider_selects_director():
    assert director_spec_from_profile(None) == "basic"
    assert director_spec_from_profile({}) == "basic"
    assert director_spec_from_profile({"director": {"provider": None}}) == "basic"
    assert director_spec_from_profile({"director": {"provider": " hosted "}}) == "hosted"
    assert director_spec_from_profile(profile_from_data({"director": {"provider": "hosted"}})) == "hosted"
    with pytest.raises(DirectorError, match="installed director name"):
        director_spec_from_profile({"director": {"provider": "exec:rm -rf /"}})
    with pytest.raises(DirectorError, match="must be a string"):
        director_spec_from_profile({"director": {"provider": 3}})


def _pyproject_entry_points() -> list[metadata.EntryPoint]:
    data = tomllib.loads((SERVER / "pyproject.toml").read_text(encoding="utf-8"))
    group = data["project"]["entry-points"]["rushcut.directors"]
    return [metadata.EntryPoint(name, value, "rushcut.directors") for name, value in group.items()]


def test_hosted_entry_point_registered_next_to_basic():
    names = {ep.name: ep.value for ep in _pyproject_entry_points()}
    assert names["basic"] == "rushcut.directors.basic:BasicDirector"
    assert names["hosted"] == "rushcut.directors.hosted:HostedDirector"


def test_profile_hosted_loads_through_entry_point(monkeypatch):
    monkeypatch.setattr("rushcut.director.discover.iter_entry_points", _pyproject_entry_points)
    loaded = load_profile_director({"director": {"provider": "hosted"}})
    try:
        assert loaded.name == "hosted"
        assert loaded.spec == "entry-point:hosted"
        assert loaded.capabilities()["name"] == "hosted"
    finally:
        loaded.close()


def test_builtin_fallback_without_installed_metadata(monkeypatch):
    monkeypatch.setattr("rushcut.director.discover.iter_entry_points", lambda: [])
    loaded = load_director("hosted")
    assert loaded.spec == "builtin:hosted"
    assert loaded.capabilities()["name"] == "hosted"
    with pytest.raises(DirectorError, match="unknown director"):
        load_director("no-such-director")

