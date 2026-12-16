"""export_timeline(fmt=...): FCP7 XML, markers, chapters, live-NLE snapshot (#15)."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

from rushcut import tools
from rushcut.backends import create_backend, reset_backend
from rushcut.backends.ffmpeg import FfmpegBackend
from rushcut.output_policy import OUTSIDE_ROOTS
from rushcut.profile import profile_from_data
from rushcut.render.sidecar import write_sidecar


def _otio() -> None:
    reset_backend(create_backend("otio"))


def _ffmpeg(monkeypatch) -> FfmpegBackend:
    monkeypatch.setenv("DIRECTOR_EDITOR", "ffmpeg")
    backend = FfmpegBackend()
    reset_backend(backend)
    return backend


def _marked_timeline(tmp_path: Path) -> None:
    _otio()
    tools.new_project(discard_unsaved=True)
    tools.set_project_video(1920, 1080, 30)
    tools.add_track("video", "V1")
    tools.add_track("audio", "A1")
    tools.add_video_event(0, str(tmp_path / "a.mp4"), 0.0, 10.0)
    tools.add_video_event(0, str(tmp_path / "b.mp4"), 10.0, 10.0)
    tools.trim_event(0, 1, take_offset_seconds=5.0)
    tools.add_audio_event(1, str(tmp_path / "a.mp4"), 0.0, 10.0)
    tools.add_marker(12.5, "Boss fight")
    tools.add_marker(0.0, "Intro")
    tools.add_marker(65.0, "Late")


def _xmeml_root(path: Path) -> ET.Element:
    text = path.read_text(encoding="utf-8")
    assert "<!DOCTYPE xmeml>" in text
    xml = text.split("\n", 1)[1] if text.startswith("<?xml") else text
    root = ET.fromstring(xml)
    assert root.tag == "xmeml" and root.get("version") == "5"
    return root


def test_export_timeline_xmeml_fmt_writes_schema(tmp_path: Path):
    _marked_timeline(tmp_path)
    dest = tmp_path / "cut.xmeml"
    result = tools.export_timeline(str(dest), fmt="xmeml")
    assert result["ok"] is True, result
    assert result["format"] == "xmeml"
    assert result["markers"] == 3
    assert Path(result["path"]) == dest

    seq = _xmeml_root(dest).find("sequence")
    assert seq is not None
    assert seq.findtext("duration") == "600"
    assert seq.findtext("rate/timebase") == "30"
    assert seq.findtext("rate/ntsc") == "FALSE"
    assert seq.findtext("media/video/format/samplecharacteristics/width") == "1920"
    clips = seq.findall("media/video/track/clipitem")
    placed = [(c.findtext("start"), c.findtext("end"), c.findtext("in"), c.findtext("out")) for c in clips]
    assert placed == [("0", "300", "0", "300"), ("300", "600", "150", "450")]
    markers = [(m.findtext("name"), m.findtext("in"), m.findtext("out")) for m in seq.findall("marker")]
    assert markers == [("Intro", "0", "-1"), ("Boss fight", "375", "-1"), ("Late", "1950", "-1")]


def test_export_timeline_fmt_appends_extension(tmp_path: Path):
    _marked_timeline(tmp_path)
    dest = tmp_path / "cut"
    result = tools.export_timeline(str(dest), fmt="xmeml")
    assert result["ok"] is True, result
    written = Path(result["path"])
    assert written.name == "cut.xmeml"
    assert written.is_file()
    assert _xmeml_root(written).find("sequence") is not None


def test_export_timeline_unknown_fmt(tmp_path: Path):
    _otio()
    tools.new_project(discard_unsaved=True)
    bad = tools.export_timeline(str(tmp_path / "out"), fmt="premiere")
    assert bad["ok"] is False
    assert "xmeml" in bad["error"]


def test_export_timeline_markers_in_each_native_format(tmp_path: Path):
    _marked_timeline(tmp_path)

    otio = tools.export_timeline(str(tmp_path / "m"), fmt="otio")
    names = [m["name"] for m in json.loads(Path(otio["path"]).read_text(encoding="utf-8"))["tracks"]["markers"]]
    assert names == ["Intro", "Boss fight", "Late"]

    fcp = tools.export_timeline(str(tmp_path / "m"), fmt="fcpxml")
    clips = ET.parse(fcp["path"]).getroot().findall(".//spine/asset-clip")
    first = [m.get("value") for m in clips[0].findall("chapter-marker")]
    second = [m.get("value") for m in clips[1].findall("chapter-marker")]
    assert first == ["Intro"]
    assert second == ["Boss fight"]

    mlt = tools.export_timeline(str(tmp_path / "m"), fmt="mlt")
    tractor = ET.parse(mlt["path"]).getroot().find("tractor")
    assert tractor is not None
    block = tractor.find("properties[@name='shotcut:markers']")
    assert block is not None
    texts = [p.text for p in block.findall("properties/property[@name='text']")]
    assert texts == ["Intro", "Boss fight", "Late"]

    txt = tools.export_timeline(str(tmp_path / "m"), fmt="chapters.txt")
    assert Path(txt["path"]).read_text(encoding="utf-8") == "00:00 Intro\n00:12 Boss fight\n01:05 Late\n"

    srt = tools.export_timeline(str(tmp_path / "m"), fmt="chapters.srt")
    assert "Boss fight" in Path(srt["path"]).read_text(encoding="utf-8")


def test_export_timeline_from_edit_json(tmp_path: Path, color_clip: Path):
    _otio()
    edit = {
        "schema": "rushcut.edit/v1",
        "output": {"preset": "hd_30"},
        "segments": [
            {"source": str(color_clip), "in": 0.0, "out": 0.8, "label": "hook"},
            {"source": str(color_clip), "in": 1.0, "out": 1.6},
        ],
        "chapters": [
            {"t_sec": 0.0, "title": "Open"},
            {"t_sec": 0.8, "title": "Punch"},
        ],
    }
    dest = tmp_path / "from-edit.xmeml"
    result = tools.export_timeline(str(dest), fmt="xmeml", timeline=edit)
    assert result["ok"] is True, result
    seq = _xmeml_root(dest).find("sequence")
    assert seq is not None
    assert seq.findtext("media/video/format/samplecharacteristics/width") == "1920"
    assert seq.findtext("media/video/format/samplecharacteristics/height") == "1080"
    clips = seq.findall("media/video/track/clipitem")
    placed = [(c.findtext("start"), c.findtext("end"), c.findtext("in"), c.findtext("out")) for c in clips]
    assert placed == [("0", "24", "0", "24"), ("24", "42", "30", "48")]
    markers = [(m.findtext("name"), m.findtext("in")) for m in seq.findall("marker")]
    assert markers == [("Open", "0"), ("Punch", "24")]


def test_export_timeline_from_sidecar_roundtrip(tmp_path: Path, color_clip: Path):
    edit = {
        "schema": "rushcut.edit/v1",
        "output": {"width": 320, "height": 180, "fps": 24},
        "segments": [{"source": str(color_clip), "in": 0.0, "out": 0.5}],
        "chapters": [{"t_sec": 0.0, "title": "Start"}],
    }
    sidecar = write_sidecar(str(tmp_path / "out.mp4"), {"length": 0.5}, timeline=edit)
    dest = tmp_path / "from-sidecar.xmeml"
    result = tools.export_timeline(str(dest), fmt="xmeml", timeline=sidecar["sidecar_path"])
    assert result["ok"] is True, result
    seq = _xmeml_root(dest).find("sequence")
    assert seq is not None
    assert seq.findtext("rate/timebase") == "24"
    assert seq.findtext("marker/name") == "Start"


def test_export_timeline_snapshots_live_nle_state(fake_session, tmp_path: Path):
    clip_a = str(tmp_path / "a.mp4")
    clip_b = str(tmp_path / "b.mp4")

    def handler(method, params):
        if method == "project.get_state":
            return {
                "ok": True,
                "width": 1920,
                "height": 1080,
                "fps": 30,
                "project_name": "Live cut",
                "tracks": [
                    {"index": 0, "type": "video", "name": "V1"},
                    {"index": 1, "type": "audio", "name": "A1"},
                ],
                "events": [
                    {
                        "track_index": 0,
                        "event_index": 0,
                        "start_seconds": 0.0,
                        "length_seconds": 4.0,
                        "take_offset_seconds": 1.0,
                        "media_path": clip_a,
                    },
                    {
                        "track_index": 0,
                        "event_index": 1,
                        "start_seconds": 4.0,
                        "length_seconds": 6.0,
                        "take_offset_seconds": 2.0,
                        "media_path": clip_b,
                    },
                    {
                        "track_index": 1,
                        "event_index": 0,
                        "start_seconds": 0.0,
                        "length_seconds": 4.0,
                        "take_offset_seconds": 1.0,
                        "media_path": clip_a,
                    },
                ],
            }
        if method.startswith("marker."):
            return {"ok": False, "unsupported": True, "error": "VEGAS markers are not in the current host"}
        raise AssertionError(method)

    fake_session(handler)
    reset_backend(create_backend("vegas"))
    dest = tmp_path / "live.xmeml"
    result = tools.export_timeline(str(dest), fmt="xmeml")
    assert result["ok"] is True, result
    seq = _xmeml_root(dest).find("sequence")
    assert seq is not None
    assert seq.findtext("name") == "Live cut"
    clips = seq.findall("media/video/track/clipitem")
    placed = [(c.findtext("start"), c.findtext("end"), c.findtext("in"), c.findtext("out")) for c in clips]
    assert placed == [("0", "120", "30", "150"), ("120", "300", "60", "240")]
    urls = [el.text for el in seq.iter("pathurl")]
    assert urls[0] == "file://" + clip_a if clip_a.startswith("/") else urls[0].endswith("a.mp4")


def test_ffmpeg_capabilities_list_xmeml(monkeypatch):
    _ffmpeg(monkeypatch)
    caps = tools.editor_capabilities()
    assert "xmeml" in caps["export_formats"]
    assert "chapters.txt" in caps["export_formats"]
    assert "chapters.srt" in caps["export_formats"]


def test_export_timeline_honors_output_roots(tmp_path: Path, monkeypatch):
    _otio()
    tools.new_project(discard_unsaved=True)
    tools.add_track("video", "V1")
    tools.add_video_event(0, str(tmp_path / "a.mp4"), 0.0, 1.0)
    allowed = tmp_path / "edits"
    allowed.mkdir()
    profile = profile_from_data({"schema": "rushcut.profile/v1", "id": "t", "output_roots": [str(allowed)]})
    from rushcut.output_policy import set_active_profile

    set_active_profile(profile)
    refused = tools.export_timeline(str(tmp_path / "outside.xmeml"), fmt="xmeml")
    assert refused["ok"] is False
    assert refused["error"] == OUTSIDE_ROOTS
    ok = tools.export_timeline(str(allowed / "inside.xmeml"), fmt="xmeml")
    assert ok["ok"] is True, ok
    assert Path(ok["path"]).is_file()


def test_export_timeline_is_registered_mcp_tool():
    import rushcut

    assert callable(rushcut.export_timeline)
    assert rushcut.export_timeline.__name__ == "export_timeline"
