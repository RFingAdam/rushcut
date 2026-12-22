"""Every shell command in the docs runs here, on synthetic media.

Each ``bash`` / ``sh`` / ``shell`` fence in ``DOC_PAGES`` is split into
commands (``\\`` continuations joined, ``#`` comments dropped) and every
command runs in document order, in one fresh working directory per page.
A command is one of:

- **run**: ``rushcut ...``, ``python ...`` and ``python -c ...`` lines.
  ``rushcut`` runs as ``python -m rushcut.cli`` (the console script's
  target), ``python`` as this interpreter.
- **setup**: installing and entering the checkout (``git clone``, ``cd``,
  ``python -m venv``, ``source``, ``pip install``, ``make verify``). CI does
  these itself before the suite runs.
- **excluded**: every command in a fence whose first line is
  ``# needs: <what>`` (an NLE, a non-installed extra, an MCP client).
  Excluded commands are listed in ``EXPECTED_EXCLUDED`` and printed, never
  skipped silently.

Exit codes: ``1`` is always a failure. Commands that report a gate
(``GATE_COMMANDS``) may exit ``0`` (passed) or ``2`` (ran, with failing
checks: for example ``rushcut run`` without a transcript, so no captions).
Everything else must exit ``0``.

Placeholder files (``PLACEHOLDERS``) are made before a page's first
command, from ``examples/media/make_samples.py`` output:

- ``input.mp4`` is ``takes.mp4`` and ``mic.wav`` its mic track.
- ``runs/2026-12-15_take`` is a finished run of ``takes.mp4`` with
  ``takes.words.json`` and ``tutorial_tighten`` (four clips, so ``drop=c2``
  and ``--clip c3`` exist).
- ``edit.json`` / ``cuts.json`` are that run's ``edit.json``,
  ``out/render.mp4`` its render, ``transcript.json`` the word list,
  ``envelope.json`` the mic's dBFS envelope, ``edit_profile.yaml`` the
  ``talking_head_clean`` gallery profile.
- ``approved.mp4`` / ``candidate.mp4`` are copies of the render,
  ``out/short.mp4`` the 1.2 s ``talking_head.mp4`` (a seamless loop).
- ``rec1.mkv`` .. ``rec4.mkv`` are remuxes of ``talking_head.mp4``.
- ``source.mkv`` is a 720 s 64x36 test pattern, ``render.mkv`` a stream
  copy of it and ``window.mkv`` a stream copy of 600-720 s.

Absolute ``/tmp/...`` paths in the docs are moved under the working
directory. ``examples/`` is copied in, and each gallery profile gets a
``render.output`` override (320x180, or 180x320 for Shorts) so renders stay
CI-fast; ``test_docs.py`` validates the unmodified gallery files.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pytest

REPO = Path(__file__).resolve().parents[2]
SERVER = REPO / "server"
DOC_PAGES = (
    "README.md",
    "docs/PROFILES.md",
    "docs/DIRECTORS.md",
    "docs/PROMPTS.md",
    "docs/RUNS.md",
)
SETUP_PREFIXES = (
    ("git", "clone"),
    ("cd",),
    ("python", "-m", "venv"),
    ("source",),
    ("pip", "install"),
    ("make", "verify"),
)
GATE_COMMANDS = {
    "run",
    "refine",
    "check",
    "check-media",
    "check-loop",
    "check-seams",
    "snap-cuts",
    "verify-sync",
}
# (page, command) for every command in a `# needs:` fence. Change deliberately.
EXPECTED_EXCLUDED = {
    ("README.md", "DIRECTOR_EDITOR=ffmpeg rushcut-mcp"): "an MCP client on stdin",
    (
        "README.md",
        "claude mcp add rushcut --env DIRECTOR_EDITOR=ffmpeg -- "
        "/path/to/rushcut/server/.venv/bin/python -m rushcut",
    ): "the Claude Code CLI",
}
FENCE = re.compile(
    r"^[ \t]*```(bash|sh|shell)[ \t]*\n(.*?)^[ \t]*```", re.DOTALL | re.MULTILINE | re.IGNORECASE
)
NEEDS = re.compile(r"^#\s*needs:\s*(.+?)\s*(?:\(.*\))?$", re.IGNORECASE)
ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
TMP_PATH = re.compile(r"(?<![\w.])/tmp/")
COMMAND_TIMEOUT_S = 300


@dataclass
class DocCommand:
    page: str
    line: int
    text: str
    argv: list[str]
    env: dict[str, str] = field(default_factory=dict)
    kind: str = "run"  # run | setup | excluded
    reason: str = ""

    @property
    def subcommand(self) -> str:
        return self.argv[1] if len(self.argv) > 1 and self.argv[0] == "rushcut" else ""


def _logical_lines(body: str, first_line: int) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    pending = ""
    start = first_line
    for offset, raw in enumerate(body.splitlines()):
        line = raw.rstrip()
        if not pending:
            start = first_line + offset
        if line.endswith("\\"):
            pending += line[:-1] + " "
            continue
        out.append((start, (pending + line).strip()))
        pending = ""
    if pending:
        out.append((start, pending.strip()))
    return out


def _is_setup(argv: list[str]) -> bool:
    return any(tuple(argv[: len(prefix)]) == prefix for prefix in SETUP_PREFIXES)


def extract(page: str) -> list[DocCommand]:
    text = (REPO / page).read_text(encoding="utf-8")
    commands: list[DocCommand] = []
    for match in FENCE.finditer(text):
        body = match.group(2)
        first_line = text.count("\n", 0, match.start(2)) + 1
        needs = ""
        for idx, (line_no, line) in enumerate(_logical_lines(body, first_line)):
            if not line:
                continue
            if line.startswith("#"):
                found = NEEDS.match(line)
                if found and idx == 0:
                    needs = found.group(1).strip()
                continue
            tokens = shlex.split(line, comments=True)
            if not tokens:
                continue
            env: dict[str, str] = {}
            while tokens and ENV_ASSIGN.match(tokens[0]):
                key, _, value = tokens.pop(0).partition("=")
                env[key] = value
            display = shlex.join([f"{k}={v}" for k, v in env.items()] + tokens)
            cmd = DocCommand(page=page, line=line_no, text=display, argv=tokens, env=env)
            if needs:
                cmd.kind, cmd.reason = "excluded", needs
            elif _is_setup(tokens):
                cmd.kind, cmd.reason = "setup", "installs or enters the checkout"
            commands.append(cmd)
    return commands


def all_commands() -> list[DocCommand]:
    return [cmd for page in DOC_PAGES for cmd in extract(page)]


# --------------------------------------------------------------------------- fixtures


def _ffmpeg(*args: str) -> None:
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-v", "error", "-y", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-800:]


def _env(world: Path, cwd: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("RUSHCUT_LLM_", "RUSHCUT_PROFILE", "RUSHCUT_OUTPUT_ROOTS", "RUSHCUT_WORK_ROOTS"))
        and key != "DIRECTOR_EDITOR"
    }
    env["RUSHCUT_CACHE_DIR"] = str(world / "cache")
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(SERVER), os.environ.get("PYTHONPATH", "")) if part
    )
    # `exec:python ...` director specs resolve `python` on PATH.
    env["PATH"] = os.pathsep.join((str(world / "bin"), os.environ.get("PATH", "")))
    env.update(extra or {})
    return env


def _copy_examples(dest: Path) -> None:
    examples = dest / "examples"
    for name in ("media", "directors"):
        shutil.copytree(
            REPO / "examples" / name,
            examples / name,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    profiles = examples / "profiles"
    profiles.mkdir(parents=True)
    for src in sorted((REPO / "examples" / "profiles").glob("*.yaml")):
        text = src.read_text(encoding="utf-8")
        vertical = re.search(r"^shorts:", text, re.MULTILINE) is not None
        size = "{width: 180, height: 320, fps: 24}" if vertical else "{width: 320, height: 180, fps: 24}"
        (profiles / src.name).write_text(
            text.rstrip("\n") + f"\n\n# doc test only: tiny renders\nrender:\n  output: {size}\n",
            encoding="utf-8",
        )


@dataclass
class World:
    root: Path
    samples: Path
    run_dir: Path  # relative path "runs/2026-12-15_take" under root
    long_source: Path | None = None


def _rushcut(world_root: Path, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "rushcut.cli", *args],
        cwd=cwd,
        env=_env(world_root, cwd),
        capture_output=True,
        text=True,
        timeout=COMMAND_TIMEOUT_S,
        check=False,
    )


@pytest.fixture(scope="module")
def world(tmp_path_factory) -> World:
    root = tmp_path_factory.mktemp("doc_world")
    bin_dir = root / "bin"
    bin_dir.mkdir()
    shim = bin_dir / "python"
    shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    samples = root / "samples"
    proc = subprocess.run(
        [sys.executable, str(REPO / "examples" / "media" / "make_samples.py"), "--out", str(samples)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-800:]
    _copy_examples(root)
    run_dir = Path("runs") / "2026-12-15_take"
    made = _rushcut(
        root,
        root,
        "run",
        str(samples / "takes.mp4"),
        "--profile",
        "tutorial_tighten",
        "--transcript",
        str(samples / "takes.words.json"),
        "--run-dir",
        str(run_dir),
        "--quiet",
    )
    assert made.returncode in (0, 2), made.stdout[-800:] + made.stderr[-800:]
    edit = json.loads((root / run_dir / "edit.json").read_text(encoding="utf-8"))
    assert len(edit["segments"]) == 4, edit["segments"]
    return World(root=root, samples=samples, run_dir=run_dir)


def _long_source(world: World) -> Path:
    if world.long_source is None:
        dest = world.root / "source.mkv"
        _ffmpeg(
            "-f", "lavfi", "-i", "testsrc=s=64x36:r=10:d=720",
            "-f", "lavfi", "-i", "anoisesrc=c=pink:r=16000:d=720:a=0.3",
            "-shortest", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
            "-c:a", "aac", str(dest),
        )
        world.long_source = dest
    return world.long_source


def _sample(name: str) -> Callable[[World, Path], None]:
    def build(world: World, dest: Path) -> None:
        shutil.copy2(world.samples / name, dest)

    return build


def _run_dir(world: World, dest: Path) -> None:
    shutil.copytree(world.root / world.run_dir, dest)


def _run_file(name: str) -> Callable[[World, Path], None]:
    def build(world: World, dest: Path) -> None:
        shutil.copy2(world.root / world.run_dir / name, dest)

    return build


def _profile(world: World, dest: Path) -> None:
    shutil.copy2(world.root / "examples" / "profiles" / "talking_head_clean.yaml", dest)


def _envelope(world: World, dest: Path) -> None:
    from rushcut.analysis.audio import envelope_from_media

    loaded = envelope_from_media(str(world.samples / "mic.wav"), hop_seconds=0.05)
    assert loaded["ok"], loaded
    samples = [{"at_seconds": s["at_seconds"], "dbfs": s["dbfs"]} for s in loaded["samples"]]
    dest.write_text(json.dumps(samples) + "\n", encoding="utf-8")


def _remux(world: World, dest: Path) -> None:
    _ffmpeg("-i", str(world.samples / "talking_head.mp4"), "-c", "copy", str(dest))


def _source_copy(world: World, dest: Path) -> None:
    _ffmpeg("-i", str(_long_source(world)), "-c", "copy", str(dest))


def _source_window(world: World, dest: Path) -> None:
    _ffmpeg("-i", str(_long_source(world)), "-ss", "600", "-t", "120", "-c", "copy", str(dest))


PLACEHOLDERS: dict[str, Callable[[World, Path], None]] = {
    "input.mp4": _sample("takes.mp4"),
    "mic.wav": _sample("mic.wav"),
    "runs/2026-12-15_take": _run_dir,
    "edit.json": _run_file("edit.json"),
    "cuts.json": _run_file("edit.json"),
    "out/render.mp4": _run_file("out/takes.mp4"),
    "approved.mp4": _run_file("out/takes.mp4"),
    "candidate.mp4": _run_file("out/takes.mp4"),
    "out/short.mp4": _sample("talking_head.mp4"),
    "transcript.json": _sample("takes.words.json"),
    "envelope.json": _envelope,
    "edit_profile.yaml": _profile,
    "rec1.mkv": _remux,
    "rec2.mkv": _remux,
    "rec3.mkv": _remux,
    "rec4.mkv": _remux,
    "source.mkv": _source_copy,
    "render.mkv": _source_copy,
    "window.mkv": _source_window,
}


def _prepare(world: World, cwd: Path, commands: list[DocCommand]) -> None:
    _copy_examples(cwd)
    wanted: list[str] = []
    for cmd in commands:
        for token in cmd.argv:
            if token in PLACEHOLDERS and token not in wanted:
                wanted.append(token)
    for name in wanted:
        dest = cwd / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        PLACEHOLDERS[name](world, dest)


def _argv(cmd: DocCommand, cwd: Path) -> list[str]:
    moved = [TMP_PATH.sub(f"{cwd.as_posix()}/tmp/", token) for token in cmd.argv]
    head, rest = moved[0], moved[1:]
    if head == "rushcut":
        return [sys.executable, "-m", "rushcut.cli", *rest]
    if head in ("python", "python3"):
        return [sys.executable, *rest]
    raise AssertionError(f"{cmd.page}:{cmd.line}: no runner for `{cmd.text}`")


def _allowed(cmd: DocCommand) -> set[int]:
    return {0, 2} if cmd.subcommand in GATE_COMMANDS else {0}


# --------------------------------------------------------------------------- tests


def test_doc_command_inventory():
    """Every command is classified, and only the expected ones are excluded."""
    commands = all_commands()
    unknown = [
        f"{c.page}:{c.line}: `{c.text}`"
        for c in commands
        if c.kind == "run" and c.argv[0] not in ("rushcut", "python", "python3")
    ]
    assert not unknown, "add a runner, a setup prefix or a `# needs:` fence for:\n" + "\n".join(unknown)
    excluded = {(c.page, c.text): c.reason for c in commands if c.kind == "excluded"}
    assert excluded == EXPECTED_EXCLUDED
    run = [c for c in commands if c.kind == "run"]
    setup = [c for c in commands if c.kind == "setup"]
    print(f"\ndoc commands: {len(run)} run, {len(setup)} setup, {len(excluded)} excluded")
    for (page, text), reason in sorted(excluded.items()):
        print(f"  excluded {page}: `{text}` (needs {reason})")
    for c in setup:
        print(f"  setup    {c.page}:{c.line}: `{c.text}`")
    assert {c.subcommand for c in run} >= {"run", "refine", "check", "apply", "profile", "directors"}


@pytest.mark.parametrize("page", DOC_PAGES)
def test_doc_commands_run(page, world, tmp_path):
    commands = [c for c in extract(page) if c.kind == "run"]
    if not commands:
        pytest.fail(f"{page} has no runnable shell commands; drop it from DOC_PAGES")
    cwd = tmp_path / "work"
    cwd.mkdir()
    _prepare(world, cwd, commands)
    failures: list[str] = []
    for cmd in commands:
        argv = _argv(cmd, cwd)
        proc = subprocess.run(
            argv,
            cwd=cwd,
            env=_env(world.root, cwd, cmd.env),
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_S,
            check=False,
        )
        if proc.returncode not in _allowed(cmd):
            failures.append(
                f"{page}:{cmd.line}: `{cmd.text}` exited {proc.returncode} "
                f"(allowed {sorted(_allowed(cmd))})\n{proc.stdout[-600:]}\n{proc.stderr[-600:]}"
            )
    assert not failures, "\n\n".join(failures)
    if page == "README.md":
        # The README lists what lands in the run dir; check it on its own example.
        take = cwd / "tmp" / "rushcut-runs" / "take"
        for name in ("edit.v1.json", "out", "report.json", "report.md", "log.jsonl", "profile.resolved.yaml"):
            assert (take / name).exists(), name
