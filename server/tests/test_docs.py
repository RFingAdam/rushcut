"""Doc examples: real CLI paths on synthetic media. No invented commands."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from rushcut.cli import main as cli_main

REPO = Path(__file__).resolve().parents[2]
PROFILES = REPO / "examples" / "profiles"
MAKE_SAMPLES = REPO / "examples" / "media" / "make_samples.py"
GALLERY_IDS = (
    "podcast_short",
    "gaming_short",
    "tutorial_tighten",
    "vlog_longform",
    "talking_head_clean",
    "interview_two_camera",
)
# Subcommands that exist on main. Anything else in a live bash fence is a miss.
LIVE_SUBCOMMANDS = {
    "apply",
    "check",
    "check-media",
    "directors",
    "fits-cap",
    "profile",
    "refine",
    "run",
}
COMING_SOON_SUBCOMMANDS: set[str] = set()
FENCE = re.compile(r"```(?:bash|sh|shell)\n(.*?)```", re.DOTALL | re.IGNORECASE)
RUSHCUT_LINE = re.compile(r"^(?:[A-Z_]+=\S+\s+)*rushcut\s+(\S+)")


def _samples(tmp_path: Path) -> dict:
    dest = tmp_path / "samples"
    proc = subprocess.run(
        [sys.executable, str(MAKE_SAMPLES), "--out", str(dest)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-800:]
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert Path(payload["out"]) == dest.resolve()
    for name in ("talking_head.mp4", "cam_a.mp4", "cam_b.mp4", "talking_head.edit.json"):
        path = dest / name
        assert path.is_file() and path.stat().st_size > 0, name
    return payload


def test_make_samples_and_apply_check(tmp_path, capsys):
    payload = _samples(tmp_path)
    dest = Path(payload["out"])
    edit = dest / "talking_head.edit.json"
    out = dest / "out.mp4"
    assert cli_main(["apply", str(edit), "--output", str(out)]) == 0
    apply_out = capsys.readouterr().out
    applied = json.loads(apply_out)
    assert applied.get("ok") is True
    assert out.is_file() and out.stat().st_size > 0
    sidecar = Path(str(out) + ".edit.json")
    assert sidecar.is_file()

    assert cli_main(["check-media", str(out)]) == 0
    media = json.loads(capsys.readouterr().out)
    duration = float(media["duration_seconds"])
    assert abs(duration - 0.8) <= 0.2

    profile = PROFILES / "talking_head_clean.yaml"
    code = cli_main(["check", str(out), "--profile", str(profile), "--json"])
    checked = json.loads(capsys.readouterr().out)
    assert code in (0, 2), checked
    assert isinstance(checked.get("checks"), list)
    report_path = checked.get("report_path")
    assert report_path and Path(report_path).is_file()

    spec = json.dumps({"segments": [{"in": 0.0, "out": 0.8}]})
    assert cli_main(["fits-cap", spec, "--max", "2"]) == 0


def test_gallery_profiles_validate(capsys):
    found = sorted(p.stem for p in PROFILES.glob("*.yaml"))
    assert found == sorted(GALLERY_IDS)
    for stem in GALLERY_IDS:
        path = PROFILES / f"{stem}.yaml"
        assert cli_main(["profile", "validate", str(path)]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["ok"] is True, result
        assert result["id"] == stem
        dumped = result["profile"]
        assert dumped.get("intent")
        assert dumped.get("schema") == "rushcut.profile/v1"


def _readme_automated_edits() -> str:
    text = (REPO / "README.md").read_text(encoding="utf-8")
    start = text.find("## Automated edits")
    if start < 0:
        return ""
    rest = text[start + len("## Automated edits") :]
    nxt = re.search(r"\n## ", rest)
    return rest if nxt is None else rest[: nxt.start()]


def test_docs_live_commands_exist_on_main():
    """Bash fences in the new docs must not invent commands that are not on main."""
    live: set[str] = set()
    invented: list[str] = []
    pages = {
        REPO / "README.md": _readme_automated_edits(),
        REPO / "docs" / "PROFILES.md": (REPO / "docs" / "PROFILES.md").read_text(encoding="utf-8"),
        REPO / "docs" / "DIRECTORS.md": (REPO / "docs" / "DIRECTORS.md").read_text(encoding="utf-8"),
        REPO / "docs" / "PROMPTS.md": (REPO / "docs" / "PROMPTS.md").read_text(encoding="utf-8"),
        REPO / "docs" / "RUNS.md": (REPO / "docs" / "RUNS.md").read_text(encoding="utf-8"),
    }
    for page, text in pages.items():
        for fence in FENCE.findall(text):
            coming = "coming soon" in fence.lower()
            for raw in fence.splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                match = RUSHCUT_LINE.match(line)
                if not match:
                    continue
                sub = match.group(1)
                if coming or sub in COMING_SOON_SUBCOMMANDS:
                    if not coming and sub in COMING_SOON_SUBCOMMANDS:
                        invented.append(f"{page.name}: `{line}` is not marked coming soon")
                    continue
                if sub not in LIVE_SUBCOMMANDS:
                    invented.append(f"{page.name}: `rushcut {sub}` is not a main CLI command")
                    continue
                live.add(sub)
    assert not invented, "\n".join(invented)
    assert live >= {"profile", "apply", "check", "check-media", "run", "refine"}


def test_sample_generator_is_tracked_not_clips():
    tracked = subprocess.check_output(
        ["git", "ls-files", "examples/media"],
        cwd=REPO,
        text=True,
    )
    files = [line for line in tracked.splitlines() if line]
    assert "examples/media/make_samples.py" in files
    assert not any(name.endswith((".mp4", ".mkv", ".wav", ".webm", ".mov")) for name in files)
