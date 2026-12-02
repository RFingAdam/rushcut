"""Caller-supplied strings must not become ffmpeg filters or tesseract arguments."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from rushcut.analysis import screen
from rushcut.analysis.ffmpeg_util import filter_path

ASS = """[Script Info]
ScriptType: v4.00+

[Events]
Format: Layer, Start, End, Style, Text
"""


@pytest.mark.skipif(shutil.which("ffmpeg") is None or os.name == "nt", reason="needs ffmpeg and POSIX names")
@pytest.mark.parametrize(
    "name",
    ["it's.ass", "a:b,c;d[e].ass", "back\\slash.ass", "x',drawbox=color=red,ass='y.ass", "two words.ass"],
)
def test_filter_path_opens_the_file_it_names(tmp_path: Path, name: str) -> None:
    subs = tmp_path / name
    subs.write_text(ASS)
    done = subprocess.run(
        ["ffmpeg", "-v", "verbose", "-f", "lavfi", "-i", "color=s=64x36:d=0.1",
         "-vf", f"scale=64:36,ass={filter_path(str(subs))}", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    assert done.returncode == 0, done.stderr
    assert "drawbox @" not in done.stderr


@pytest.mark.parametrize(
    "extra",
    [{"whitelist": "0 -c x=y"}, {"whitelist": "0\n1"}, {"whitelist": "a'b"}, {"whitelist": 'a"b'},
     {"whitelist": "a\\b"}, {"psm": 14}, {"psm": -1}],
)
def test_region_specs_refuse_tesseract_arguments(extra: dict) -> None:
    got = screen._region_specs([{"name": "n", "rect": {"x": 0, "y": 0, "w": 10, "h": 10}, **extra}], 100, 100)
    assert isinstance(got, dict) and got["ok"] is False, got


def test_default_cache_is_per_user_and_private(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("RUSHCUT_CACHE_DIR", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert screen.cache_dir() == tmp_path / "rushcut" / "screen"
    (tmp_path / "rushcut").mkdir(mode=0o777)
    assert screen._cache_put("k", {"ok": True})
    if os.name != "nt":
        for folder in (tmp_path / "rushcut", tmp_path / "rushcut" / "screen"):
            assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    monkeypatch.delenv("XDG_CACHE_HOME")
    assert screen.cache_dir() == Path.home() / ".cache" / "rushcut" / "screen"
