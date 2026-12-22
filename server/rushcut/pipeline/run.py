"""``rushcut run``: video in, edited video out, everything in one run dir.

::

    ingest/probe -> analyze (content-hash cache) -> director.plan -> validate
      -> apply_timeline + captions + audio master
      -> quality gate (+ director.score) -> director.refine while it fails
      -> thumbnails, exports, chapters -> runs/<date>_<name>/

Every step is an existing tool; this module only wires them together,
fingerprints each stage, and records what it did. A stage whose inputs did
not change is skipped on the next run in the same directory, so a crashed
run resumes and a captions-only profile change re-renders without
re-planning. See ``docs/RUNS.md`` for the directory layout.
"""
from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..edit.schema import EditError, validate_edit
from .analyze import analyze_inputs, parse_input
from .cache import content_hash
from .profiles import resolve_profile

RUN_SCHEMA = "rushcut.run/v1"
STATE_SCHEMA = "rushcut.run-state/v1"
EDITORS = ("ffmpeg", "vegas", "resolve", "otio")
DEFAULT_DIRECTOR = "basic"
BUILTIN_DIRECTORS = {"basic": "python:rushcut.directors.basic:BasicDirector"}
# Profile sections that change how a cut is rendered or delivered but not
# which cut is made. Editing only these never re-plans.
RENDER_ONLY_KEYS = frozenset(
    {
        "captions",
        "exports",
        "thumbnail",
        "thumbnails",
        "label",
        "review",
        "frame_check_dir",
        "output_roots",
        "work_roots",
        "render",
    }
)
_CAPTION_KWARGS = (
    "style",
    "size",
    "max_chars",
    "max_words",
    "max_gap",
    "extend_seconds",
    "split_on_punctuation",
    "uppercase",
    "outline",
    "shadow",
    "margin_v",
    "active_word",
    "fix_map",
    "mask_words",
)
_TIMELINE_EXPORTS = {"otio", "fcpxml", "mlt", "kdenlive", "xmeml", "chapters.srt"}
_ACTIVE_DIRS: set[str] = set()
_ACTIVE_LOCK = threading.Lock()

Progress = Callable[[dict[str, Any]], None]


class RunError(RuntimeError):
    """A run could not finish. The message names the stage."""


# --------------------------------------------------------------- helpers


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))


def _fp(*parts: Any) -> str:
    return hashlib.sha256(_canon(list(parts)).encode("utf-8")).hexdigest()


def _slug(text: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")
    return slug[:60] or "run"


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _render_view(edit: dict[str, Any]) -> dict[str, Any]:
    """What the renderer reads: no version, no ``x-*`` extensions."""
    out = {k: v for k, v in edit.items() if k != "version" and not str(k).startswith("x-")}
    segs = []
    for seg in out.get("segments") or []:
        if isinstance(seg, dict):
            segs.append({k: v for k, v in seg.items() if not str(k).startswith("x-")})
        else:
            segs.append(seg)
    out["segments"] = segs
    return out


def _flat_paths(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [p for v in value.values() for p in _flat_paths(v)]
    if isinstance(value, (list, tuple)):
        return [p for v in value for p in _flat_paths(v)]
    return []


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_if_changed(src: str | os.PathLike[str], dest: Path) -> bool:
    """Copy ``src`` over ``dest`` unless the bytes are the same. True when copied."""
    source = Path(src)
    if dest.is_file():
        try:
            if source.resolve() == dest.resolve():
                return False
            if source.stat().st_size == dest.stat().st_size and _file_digest(source) == _file_digest(dest):
                return False
        except OSError:
            pass
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.copyfile(source, tmp)
    os.replace(tmp, dest)
    return True


def _same_sidecar(old: bytes, new: bytes) -> bool:
    try:
        a = json.loads(old.decode("utf-8"))
        b = json.loads(new.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return False
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    a.pop("written_at", None)
    b.pop("written_at", None)
    return a == b


def _md_cell(text: Any) -> str:
    return str(text if text not in (None, "") else "-").replace("|", "\\|").replace("\n", " ")


def _history_table(history: list[dict[str, Any]], *, current: int) -> list[str]:
    """report.md rows: one per `rushcut refine` (version, from, prompt, what changed)."""
    lines = [
        "",
        "## Refine history",
        "",
        "| Version | From | Prompt / hints | What changed | Gate |",
        "|---|---|---|---|---|",
    ]
    for row in history:
        version = row.get("version")
        tag = f"v{version}"
        if row.get("undone"):
            tag += " (undone)"
        elif version == current:
            tag += " (current)"
        asks = [str(row.get("prompt") or "")] if row.get("prompt") else []
        asks += [f"{k}={v}" for k, v in (row.get("hints") or {}).items()]
        asks += [f"--set {k}={v}" for k, v in (row.get("set") or {}).items()]
        if row.get("clip"):
            asks.append(f"--clip {row['clip']}")
        changed = "; ".join(row.get("summary") or []) or "no change"
        lines.append(
            f"| {_md_cell(tag)} | v{row.get('base')} | {_md_cell(', '.join(asks))} | "
            f"{_md_cell(changed)} | {_md_cell(row.get('status'))} |"
        )
    return lines


def _caption_config(profile_map: dict[str, Any]) -> dict[str, Any] | None:
    raw = profile_map.get("captions")
    required = {str(f).strip().lower() for f in profile_map.get("required_features") or []}
    wanted = bool(required & {"captions", "caption", "srt", "ass", "subtitle", "subtitles"})
    if raw is False or (isinstance(raw, dict) and raw.get("enabled") is False):
        return None
    if isinstance(raw, dict):
        return dict(raw)
    if raw is True or raw is not None or wanted:
        return {} if not isinstance(raw, str) else {"style": raw}
    return None


def caption_style(cap_cfg: dict[str, Any]) -> str:
    """The caption style preset: ``captions.preset`` (wins), else ``captions.style``."""
    return str(cap_cfg.get("preset") or cap_cfg.get("style") or "default")


def _audio_config(profile_map: dict[str, Any]) -> dict[str, Any]:
    raw = profile_map.get("audio")
    return dict(raw) if isinstance(raw, dict) else {}


# ------------------------------------------------------------ run state


class _Log:
    def __init__(self, path: Path, progress: Progress | None) -> None:
        self.path = path
        self.progress = progress
        self._lock = threading.Lock()

    def event(self, stage: str, event: str, **fields: Any) -> None:
        row = {
            "ts": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds"),
            "stage": stage,
            "event": event,
        }
        row.update({k: v for k, v in fields.items() if v is not None})
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, default=str) + "\n")
        if self.progress is not None:
            try:
                self.progress(dict(row))
            except Exception:  # noqa: BLE001 - a progress sink must not kill the run
                pass


class _State:
    def __init__(self, path: Path, *, fresh: bool) -> None:
        self.path = path
        data = None if fresh else _read_json(path)
        if not isinstance(data, dict) or data.get("schema") != STATE_SCHEMA:
            data = {"schema": STATE_SCHEMA, "stages": {}}
        self.data: dict[str, Any] = data
        self.stages: dict[str, Any] = data.setdefault("stages", {})

    def hit(self, key: str, fp: str) -> dict[str, Any] | None:
        entry = self.stages.get(key)
        if not isinstance(entry, dict) or entry.get("fp") != fp:
            return None
        for path in (entry.get("files") or []):
            if not os.path.exists(str(path)):
                return None
        return entry

    def record(self, key: str, fp: str, *, files: list[str] | None = None, **extra: Any) -> dict[str, Any]:
        entry = {"fp": fp, "files": [str(f) for f in files or [] if f], "at": time.time()}
        entry.update(extra)
        self.stages[key] = entry
        self.save()
        return entry

    def save(self) -> None:
        _write_json(self.path, self.data)

    def reuse(self, pattern: str, fp: str) -> dict[str, Any] | None:
        """Any finished stage whose key matches ``pattern`` with this fingerprint.

        Lets a later version reuse an earlier version's render step when its
        inputs are the same (a refine that only touched captions keeps the
        cut, so the timeline render is reused, not redone).
        """
        regex = re.compile(pattern)
        for key, entry in self.stages.items():
            if not regex.fullmatch(key) or not isinstance(entry, dict) or entry.get("fp") != fp:
                continue
            files = [str(f) for f in entry.get("files") or []]
            if files and all(os.path.exists(f) for f in files):
                return entry
        return None


class _RunLock:
    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.key = str(run_dir.resolve())
        self.path = run_dir / ".lock"

    def __enter__(self) -> _RunLock:
        with _ACTIVE_LOCK:
            if self.key in _ACTIVE_DIRS:
                raise RunError(f"another run is using {self.run_dir}")
            if os.name == "posix" and self.path.is_file():
                try:
                    pid = int(self.path.read_text(encoding="utf-8").strip() or 0)
                except (OSError, ValueError):
                    pid = 0
                if pid and pid != os.getpid():
                    try:
                        os.kill(pid, 0)
                    except OSError:
                        pid = 0
                    if pid:
                        raise RunError(f"another run (pid {pid}) is using {self.run_dir}")
            _ACTIVE_DIRS.add(self.key)
        self.path.write_text(str(os.getpid()), encoding="utf-8")
        return self

    def __exit__(self, *exc: object) -> None:
        with _ACTIVE_LOCK:
            _ACTIVE_DIRS.discard(self.key)
        try:
            self.path.unlink()
        except OSError:
            pass


# ---------------------------------------------------------- the pipeline


def choose_run_dir(
    *,
    identity: dict[str, Any],
    name: str,
    out: str | os.PathLike[str] | None,
    run_dir: str | os.PathLike[str] | None,
    today: str | None = None,
) -> Path:
    """``run_dir`` as given, else ``<out>/<YYYY-MM-DD>_<name>``.

    An existing directory is reused (resumed) only when it was made for the
    same inputs (content hash) and profile id; otherwise ``-2``, ``-3``, ...
    """
    if run_dir:
        return Path(run_dir)
    root = Path(out) if out else Path("runs")
    base = f"{today or _dt.date.today().isoformat()}_{_slug(name)}"
    candidate = root / base
    n = 2
    while candidate.exists():
        state = _read_json(candidate / "state.json")
        if isinstance(state, dict) and state.get("identity") == identity:
            break
        if not any(candidate.iterdir()):
            break
        candidate = root / f"{base}-{n}"
        n += 1
    return candidate


def _load_director(spec: str, run_dir: Path) -> Any:
    from ..director import DirectorError, load_director

    try:
        return load_director(spec, run_dir=str(run_dir))
    except DirectorError as exc:
        fallback = BUILTIN_DIRECTORS.get(spec.strip().lower())
        if fallback is None or "unknown director" not in str(exc):
            raise
        # A source checkout run without `pip install -e .` has no entry points.
        director = load_director(fallback, run_dir=str(run_dir))
        director.name = spec.strip().lower()
        return director


class _Pipeline:
    def __init__(
        self,
        *,
        inputs: list[str],
        profile: Any,
        director: str | None,
        editor: str,
        out: str | None,
        run_dir: str | None,
        name: str | None,
        dry_run: bool,
        no_cache: bool,
        transcript: Any,
        max_refine_passes: int | None,
        seed: int | None,
        progress: Progress | None,
    ) -> None:
        if not inputs:
            raise RunError("at least one input is required")
        self.inputs = [parse_input(spec) for spec in inputs]
        for path, _role in self.inputs:
            if not os.path.isfile(path):
                raise RunError(f"input not found: {path}")
        editor_name = (editor or "ffmpeg").strip().lower()
        if editor_name not in EDITORS:
            raise RunError(f"unknown editor {editor!r}; use {', '.join(EDITORS)}")
        self.editor = editor_name
        try:
            self.profile, self.profile_source = resolve_profile(profile)
        except (OSError, ValueError) as exc:
            raise RunError(f"profile: {exc}") from exc
        self.profile_map: dict[str, Any] = self.profile.model_dump(by_alias=True, mode="json")
        if director:
            self.director_spec = str(director)
        else:
            # A profile names an installed director only; python:/exec: specs
            # from a shared profile file are refused (see director_spec_from_profile).
            from ..director import DirectorError, director_spec_from_profile

            try:
                self.director_spec = director_spec_from_profile(self.profile_map)
            except DirectorError as exc:
                raise RunError(f"profile: {exc}") from exc
        self.dry_run = bool(dry_run)
        self.no_cache = bool(no_cache)
        self.transcript_arg = transcript
        self.max_refine_passes = (
            self.profile.quality.max_refine_passes if max_refine_passes is None else max(0, int(max_refine_passes))
        )
        self.seed = seed
        hashes = [content_hash(path) for path, _ in self.inputs]
        self.identity = {
            "inputs": hashes,
            "profile": self.profile.id or self.profile_source or "inline",
        }
        stem = Path(self.inputs[0][0]).stem
        self.name = _slug(name or stem)
        self.run_dir = choose_run_dir(identity=self.identity, name=self.name, out=out, run_dir=run_dir)
        self.out_dir = self.run_dir / "out"
        self.work_dir = self.run_dir / "work"
        self.progress = progress
        self.log = _Log(self.run_dir / "log.jsonl", progress)
        self.state: _State
        self.warnings: list[str] = []
        self.stage_status: dict[str, str] = {}
        self._director: Any = None
        self._caps: dict[str, Any] | None = None
        self.analysis: dict[str, Any] = {}
        self.analysis_fp = ""
        self.edits: dict[int, dict[str, Any]] = {}
        self.edit_fps: dict[int, str] = {}
        self.renders: dict[int, dict[str, Any]] = {}
        self.gate_results: dict[int, dict[str, Any]] = {}
        self.max_passes = 1

    @classmethod
    def for_run_dir(
        cls,
        run_dir: str | os.PathLike[str],
        *,
        director: str | None = None,
        progress: Progress | None = None,
    ) -> _Pipeline:
        """A pipeline for an existing run dir (``rushcut refine``): no probe, no hashing.

        Inputs, director, editor and name come from ``state.json`` (``config``),
        else ``report.json``; the profile from ``profile.resolved.yaml``. The
        caller takes the run lock and loads ``state`` / ``analysis``.
        """
        from ..profile import load_profile

        root = Path(run_dir)
        state = _read_json(root / "state.json")
        if not isinstance(state, dict) or state.get("schema") != STATE_SCHEMA:
            raise RunError(f"{root} is not a rushcut run directory (no state.json from rushcut run)")
        report = _read_json(root / "report.json")
        report = report if isinstance(report, dict) else {}
        run_block: dict[str, Any] = report["run"] if isinstance(report.get("run"), dict) else {}
        config: dict[str, Any] = state["config"] if isinstance(state.get("config"), dict) else {}
        inputs: list[tuple[str, str | None]]
        if config.get("inputs"):
            inputs = [(str(p), str(r)) for p, r in config["inputs"]]
        else:
            inputs = [(str(i.get("path")), str(i.get("role") or "main")) for i in run_block.get("inputs") or []]
        if not inputs:
            raise RunError(f"{root}: cannot tell the run's inputs (state.json has no config)")
        profile_path = root / "profile.resolved.yaml"
        try:
            profile = load_profile(profile_path)
        except (OSError, ValueError) as exc:
            raise RunError(f"{profile_path}: {exc}") from exc
        director_block: dict[str, Any] = (
            run_block["director"] if isinstance(run_block.get("director"), dict) else {}
        )
        profile_block: dict[str, Any] = run_block["profile"] if isinstance(run_block.get("profile"), dict) else {}
        self = cls.__new__(cls)
        self.inputs = inputs
        self.editor = str(config.get("editor") or run_block.get("editor") or "ffmpeg")
        self.profile = profile
        source = config.get("profile_source") or profile_block.get("source")
        self.profile_source = str(source) if source else None
        self.profile_map = profile.model_dump(by_alias=True, mode="json")
        self.director_spec = str(director or config.get("director") or director_block.get("spec") or DEFAULT_DIRECTOR)
        self.dry_run = bool(config.get("dry_run", run_block.get("dry_run", False)))
        self.no_cache = False
        self.transcript_arg = None
        self.max_refine_passes = 0
        self.seed = config.get("seed")
        self.identity = dict(state.get("identity") or {})
        self.name = str(config.get("name") or run_block.get("name") or _slug(Path(inputs[0][0]).stem))
        self.run_dir = root
        self.out_dir = root / "out"
        self.work_dir = root / "work"
        self.progress = progress
        self.log = _Log(root / "log.jsonl", progress)
        self.warnings = []
        self.stage_status = {}
        self._director = None
        self._caps = None
        self.analysis = {}
        self.analysis_fp = ""
        self.edits = {}
        self.edit_fps = {}
        self.renders = {}
        self.gate_results = {}
        self.max_passes = 1
        return self

    # ---------------------------------------------------------- plumbing

    def _percent(self, stage: str, version: int = 1) -> float:
        if stage == "analyze":
            return 2.0
        if stage == "plan":
            return 15.0
        if stage in {"render", "gate", "refine"} or stage.startswith("render."):
            span = 60.0 / max(1, self.max_passes)
            base = 25.0 + span * (version - 1)
            step = {"render.timeline": 0.4, "render.captions": 0.55, "render.audio": 0.7, "gate": 0.8}
            return round(base + span * step.get(stage, 0.0), 1)
        if stage == "deliver":
            return 88.0
        return 97.0

    def _begin(self, stage: str, version: int | None = None, **fields: Any) -> float:
        self.log.event(stage, "start", version=version, percent=self._percent(stage, version or 1), **fields)
        return time.monotonic()

    def _end(self, stage: str, started: float, status: str, version: int | None = None, **fields: Any) -> None:
        key = stage if version is None else f"{stage}.v{version}"
        self.stage_status[key] = status
        self.log.event(
            stage,
            status,
            version=version,
            seconds=round(time.monotonic() - started, 3),
            percent=self._percent(stage, version or 1),
            **fields,
        )

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)
            self.log.event("run", "warning", message=message)

    def director(self) -> Any:
        if self._director is None:
            try:
                self._director = _load_director(self.director_spec, self.run_dir)
                self._caps = dict(self._director.capabilities())
            except Exception as exc:  # noqa: BLE001 - DirectorError, import errors
                raise RunError(f"director {self.director_spec!r}: {exc}") from exc
        return self._director

    def caps(self) -> dict[str, Any]:
        self.director()
        return self._caps or {}

    def ctx(self, **extra: Any) -> dict[str, Any]:
        ctx: dict[str, Any] = {
            "run_dir": str(self.run_dir.resolve()),
            "workdir": str(self.work_dir.resolve()),
            "inputs": [s["path"] for s in self.analysis.get("sources") or []],
            "roles": {s["path"]: s["role"] for s in self.analysis.get("sources") or []},
            "profile": self.profile_map,
            "analysis": self.analysis,
        }
        if self.seed is not None:
            ctx["seed"] = int(self.seed)
        ctx.update(extra)
        return ctx

    def close(self) -> None:
        if self._director is not None:
            close = getattr(self._director, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass

    # ------------------------------------------------------------ stages

    def stage_analyze(self) -> None:
        started = self._begin("analyze")
        transcript_hash = None
        if self.transcript_arg is not None:
            if isinstance(self.transcript_arg, (str, os.PathLike)) and os.path.isfile(self.transcript_arg):
                transcript_hash = content_hash(self.transcript_arg)
            else:
                transcript_hash = _fp(self.transcript_arg)
        fp = _fp(
            "analyze",
            self.identity["inputs"],
            [role for _p, role in self.inputs],
            [s.model_dump() for s in self.profile.sources],
            self.profile.transcript.model_dump(),
            self.profile.lexicon.model_dump(),
            [t.model_dump() for t in self.profile.audio.tracks],
            transcript_hash,
        )
        analysis_path = self.run_dir / "analysis.json"
        transcript_path = self.run_dir / "transcript.json"
        hit = self.state.hit("analyze", fp)
        if hit is not None:
            data = _read_json(analysis_path)
            if isinstance(data, dict):
                self.analysis = data
                self.analysis_fp = fp
                self._end("analyze", started, "skipped")
                return
        try:
            self.analysis = analyze_inputs(
                self.inputs,
                self.profile,
                transcript=self.transcript_arg,
                no_cache=self.no_cache,
            )
        except (OSError, ValueError) as exc:
            raise RunError(f"analyze: {exc}") from exc
        for note in (self.analysis.get("x-run") or {}).get("notes") or []:
            self.warn(note)
        _write_json(analysis_path, self.analysis)
        tr = self.analysis.get("transcript") or {}
        _write_json(
            transcript_path,
            {
                "available": bool(tr.get("available")),
                "source": tr.get("source"),
                "path": tr.get("path"),
                "words": tr.get("words") or [],
                "speech_spans": tr.get("speech_spans") or [],
            },
        )
        self.analysis_fp = fp
        self.state.record("analyze", fp, files=[str(analysis_path), str(transcript_path)])
        hits = (self.analysis.get("x-run") or {}).get("cache_hits") or []
        self._end("analyze", started, "done", cache_hits=hits)

    def _normalize_edit(self, raw: dict[str, Any], version: int) -> dict[str, Any]:
        edit = copy.deepcopy(dict(raw))
        edit.setdefault("schema", "rushcut.edit/v1")
        edit["version"] = int(version)
        render_cfg = self.profile_map.get("render")
        override = render_cfg.get("output") if isinstance(render_cfg, dict) else None
        sources = self.analysis.get("sources") or []
        main = sources[0] if sources else {}
        if isinstance(override, dict) and override:
            edit["output"] = dict(override)
        elif not isinstance(edit.get("output"), dict) and main.get("width") and main.get("height"):
            edit["output"] = {
                "width": int(main["width"]) // 2 * 2,
                "height": int(main["height"]) // 2 * 2,
                "fps": float(main.get("fps") or 30.0),
            }
        mic = next((s for s in sources if s.get("role") == "mic" and s.get("has_audio")), None)
        audio_cfg = _audio_config(self.profile_map)
        program = str(audio_cfg.get("program_source") or "mic").lower()
        if mic is not None and program == "mic" and main:
            offset = float(mic.get("offset_seconds") or 0.0)
            changed = False
            for seg in edit.get("segments") or []:
                if not isinstance(seg, dict) or seg.get("audio_source"):
                    continue
                src = seg.get("source") or seg.get("path")
                if src and os.path.abspath(str(src)) == main.get("path"):
                    seg["audio_source"] = mic["path"]
                    take = float(seg.get("in", seg.get("start", 0.0)) or 0.0) + offset
                    seg["audio_offset"] = round(max(0.0, take), 6)
                    changed = True
            if changed:
                extra = dict(edit.get("x-run") or {})
                extra["audio_source"] = {"role": "mic", "path": mic["path"], "offset_seconds": offset}
                edit["x-run"] = extra
        try:
            validate_edit(edit)
        except EditError as exc:
            raise RunError(f"edit.v{version}.json is invalid: {exc}") from exc
        return edit

    def _save_edit(self, version: int, edit: dict[str, Any]) -> Path:
        path = self.run_dir / f"edit.v{version}.json"
        _write_json(path, edit)
        self.edits[version] = edit
        self.edit_fps[version] = _fp(edit)
        return path

    def stage_plan(self) -> None:
        started = self._begin("plan", director=self.director_spec)
        plan_view = {k: v for k, v in self.profile_map.items() if k not in RENDER_ONLY_KEYS}
        fp = _fp("plan", self.analysis_fp, plan_view, self.director_spec, self.seed)
        path = self.run_dir / "edit.v1.json"
        if self.state.hit("plan", fp) is not None:
            data = _read_json(path)
            if isinstance(data, dict):
                self.edits[1] = data
                self.edit_fps[1] = _fp(data)
                self._end("plan", started, "skipped")
                return
        director = self.director()
        try:
            raw = director.plan(self.ctx(), self.analysis, self.profile_map)
        except RunError:
            raise
        except Exception as exc:  # noqa: BLE001 - director code is third-party
            raise RunError(f"plan: director {self.director_spec!r} failed: {exc}") from exc
        edit = self._normalize_edit(raw, int(raw.get("version") or 1) if isinstance(raw, dict) else 1)
        edit["version"] = 1
        self._save_edit(1, edit)
        self.state.record("plan", fp, files=[str(path)], director=getattr(director, "name", None))
        self._end("plan", started, "done", segments=len(edit.get("segments") or []))

    # -- render one version: timeline -> captions -> audio master

    def _words_output_time(self, edit: dict[str, Any]) -> list[dict[str, Any]]:
        from ..directors.heuristics import remap_words, words_from

        words = words_from(self.analysis)
        if not words:
            return []
        main = (self.analysis.get("sources") or [{}])[0].get("path")
        segments = []
        for seg in validate_edit(edit)["segments"]:
            src = os.path.abspath(str(seg["source"]))
            if src == main:
                segments.append(seg)
            else:
                # Another camera: keep the timing slot, no words.
                segments.append({"source": src, "in": -1e9, "out": -1e9 + (seg["out"] - seg["in"])})
        return remap_words(words, segments)

    def _stage_entry(self, version: int, step: str, fp: str) -> dict[str, Any] | None:
        """This version's finished step, else an earlier version's with the same inputs."""
        key = f"render.v{version}.{step}"
        entry = self.state.hit(key, fp)
        if entry is not None:
            return entry
        entry = self.state.reuse(rf"render\.v\d+\.{re.escape(step)}", fp)
        if entry is not None:
            entry = self.state.record(key, fp, files=list(entry.get("files") or []), reused=True)
        return entry

    def render_version(self, version: int) -> dict[str, Any]:
        from ..analysis.captions import burn_captions, generate_captions
        from ..analysis.loudness import master_audio
        from ..edit.apply import apply_edit

        edit = self.edits[version]
        vdir = self.work_dir / f"v{version}"
        vdir.mkdir(parents=True, exist_ok=True)
        applied: list[str] = []
        files: dict[str, Any] = {}
        ran: list[str] = []
        reused: list[str] = []
        started = self._begin("render", version)

        # 1. timeline
        timeline_fp = _fp("timeline", _render_view(edit), self.editor)
        timeline_path = vdir / "timeline.mp4"
        entry = self._stage_entry(version, "timeline", timeline_fp)
        if entry is None:
            result = apply_edit(edit, str(timeline_path), backend="ffmpeg")
            if not result.get("ok"):
                field = result.get("field")
                where = f"{field}: " if field else ""
                raise RunError(f"render v{version}: apply_timeline failed: {where}{result.get('error') or result}")
            self.state.record(f"render.v{version}.timeline", timeline_fp, files=[str(timeline_path)])
            ran.append("timeline")
            self.log.event(
                "render",
                "timeline",
                version=version,
                path=str(timeline_path),
                percent=self._percent("render.timeline", version),
            )
        else:
            timeline_path = Path(entry["files"][0])
            if entry.get("reused"):
                reused.append("timeline")
        current = timeline_path
        current_fp = timeline_fp

        # 2. captions
        cap_cfg = _caption_config(self.profile_map)
        if cap_cfg is not None:
            words = self._words_output_time(edit)
            if not words:
                self.warn(
                    "captions requested but there is no transcript; install the whisper "
                    "extra or pass --transcript"
                )
            else:
                cap_fp = _fp("captions", current_fp, cap_cfg, words)
                srt = vdir / f"{self.name}.srt"
                ass = vdir / f"{self.name}.ass"
                burn = cap_cfg.get("burn", True) is not False
                burned = vdir / "captioned.mp4"
                need = [str(srt), str(ass)] + ([str(burned)] if burn else [])
                entry = self._stage_entry(version, "captions", cap_fp)
                if entry is None:
                    kwargs = {k: cap_cfg[k] for k in _CAPTION_KWARGS if k in cap_cfg}
                    kwargs.pop("style", None)
                    style = caption_style(cap_cfg)
                    caps = generate_captions(
                        None, None, words, str(vdir), style, True, stem=self.name, **kwargs
                    )
                    if not caps.get("ok"):
                        raise RunError(f"captions v{version}: {caps.get('error')}")
                    if burn:
                        burned_res = burn_captions(str(current), str(caps["ass_path"]), str(burned))
                        if not burned_res.get("ok"):
                            raise RunError(f"burn captions v{version}: {burned_res.get('error')}")
                    self.state.record(f"render.v{version}.captions", cap_fp, files=need)
                    ran.append("captions")
                    self.log.event(
                        "render",
                        "captions",
                        version=version,
                        cues=caps.get("cue_count"),
                        percent=self._percent("render.captions", version),
                    )
                else:
                    got = [Path(f) for f in entry.get("files") or []]
                    srt, ass = got[0], got[1]
                    if burn and len(got) > 2:
                        burned = got[2]
                    if entry.get("reused"):
                        reused.append("captions")
                files["srt"] = str(srt)
                files["ass"] = str(ass)
                applied.append("captions")
                if burn:
                    current = burned
                current_fp = cap_fp

        # 3. audio master
        audio_cfg = _audio_config(self.profile_map)
        has_audio = any(s.get("has_audio") for s in self.analysis.get("sources") or [])
        if audio_cfg.get("master", True) is not False and has_audio:
            loud = self.profile.quality.loudness
            master_fp = _fp("master", current_fp, loud.target_lufs, loud.true_peak_limit)
            mastered = vdir / "mastered.mp4"
            entry = self._stage_entry(version, "audio", master_fp)
            if entry is None:
                res = master_audio(
                    str(current),
                    output_path=str(mastered),
                    target_i=float(loud.target_lufs),
                    target_tp=float(loud.true_peak_limit),
                )
                if not res.get("ok"):
                    self.warn(f"master_audio v{version}: {res.get('error')}; shipping unmastered audio")
                    mastered = Path("")
                else:
                    self.state.record(f"render.v{version}.audio", master_fp, files=[str(mastered)])
                    ran.append("audio")
                    self.log.event(
                        "render", "audio", version=version, percent=self._percent("render.audio", version)
                    )
            else:
                mastered = Path(entry["files"][0])
                if entry.get("reused"):
                    reused.append("audio")
            if str(mastered):
                current = mastered
                current_fp = master_fp
                applied.append("loudness_normalize")

        if (edit.get("chapters")):
            applied.append("chapters")
        render = {"final": str(current), "fp": current_fp, "applied": applied, "ran": ran, **files}
        self.renders[version] = render
        self._end(
            "render",
            started,
            "done" if ran else "skipped",
            version=version,
            output=str(current),
            steps=ran or None,
            reused=reused or None,
        )
        return render

    def gate(self, version: int, *, media: str | None) -> dict[str, Any]:
        from ..quality import run_checks

        edit = self.edits[version]
        render = self.renders.get(version) or {}
        transcript_doc = _read_json(self.run_dir / "transcript.json") or {}
        transcript_arg = {
            "words": transcript_doc.get("words") or [],
            "speech_spans": transcript_doc.get("speech_spans") or [],
        }
        applied = list(render.get("applied") or [])
        if media is None:
            applied = self._planned_features(edit)
        quality_view = self.profile_map.get("quality")
        fp = _fp(
            "gate",
            render.get("fp") or _render_view(edit),
            quality_view,
            self.profile_map.get("required_features"),
            self.profile_map.get("source_preference"),
            self.profile_map.get("shorts"),
            self.profile_map.get("sources"),
            applied,
            self.director_spec,
            edit.get("version"),
        )
        key = f"gate.v{version}"
        gate_path = (self.work_dir / f"v{version}" / "gate.json") if media else (self.run_dir / "gate.edit.json")
        started = self._begin("gate", version)
        hit = self.state.hit(key, fp)
        if hit is not None:
            cached = _read_json(gate_path)
            if isinstance(cached, dict):
                self._end("gate", started, "skipped", version=version, ok=cached.get("ok"))
                return cached
        score: dict[str, Any] | None = None
        if self.caps().get("can_score"):
            renders = [{"path": media, "kind": "render", "version": version}] if media else []
            try:
                score = self.director().score(self.ctx(), edit, renders)
            except Exception as exc:  # noqa: BLE001
                self.warn(f"director score v{version} failed: {exc}")
        score_value = None if not score else score.get("score")
        reason = None
        if score:
            reason = "; ".join(str(r) for r in (score.get("reasons") or [])) or None
        chapters = edit.get("chapters") or None
        try:
            result = run_checks(
                target=media,
                profile=self.profile,
                edit=edit,
                transcript=transcript_arg,
                applied_features=applied,
                chapters=chapters,
                captions=render.get("ass") if media else None,
                director_score=score_value,
                director_reason=reason,
                version=version,  # type: ignore[arg-type]
            )
        except (OSError, ValueError) as exc:
            raise RunError(f"gate v{version}: {exc}") from exc
        result = dict(result)
        result["version"] = version
        result["x-run"] = {
            "edit": str(self.run_dir / f"edit.v{version}.json"),
            "render": media,
            "director_score": score,
            "applied_features": applied,
        }
        _write_json(gate_path, result)
        if score is not None:
            _write_json(
                self.run_dir / "director.json",
                {"score": score_value, "reason": reason, "version": version, "detail": score},
            )
        self.state.record(key, fp, files=[str(gate_path)])
        self._end("gate", started, "done", version=version, ok=result.get("ok"))
        return result

    def _planned_features(self, edit: dict[str, Any]) -> list[str]:
        planned: list[str] = []
        words = (self.analysis.get("transcript") or {}).get("words")
        if _caption_config(self.profile_map) is not None and words:
            planned.append("captions")
        has_audio = any(s.get("has_audio") for s in self.analysis.get("sources") or [])
        if _audio_config(self.profile_map).get("master", True) is not False and has_audio:
            planned.append("loudness_normalize")
        if edit.get("chapters"):
            planned.append("chapters")
        return planned

    def refine(self, version: int, feedback: dict[str, Any]) -> int:
        """Ask the director for version+1 from the gate feedback. Returns it."""
        nxt = version + 1
        # Versions made by `rushcut refine` are never overwritten by the run's loop.
        taken = {int(h.get("version") or 0) for h in self.state.data.get("refine_history") or []}
        while nxt in taken:
            nxt += 1
        prev = self.edits[version]
        fb = {
            "prompt": "",
            "hints": {},
            "gate_report": feedback,
            "checks": feedback.get("checks") or [],
        }
        fp = _fp("refine", self.edit_fps[version], fb, self.director_spec)
        key = f"refine.v{nxt}"
        path = self.run_dir / f"edit.v{nxt}.json"
        started = self._begin("refine", nxt)
        if self.state.hit(key, fp) is not None:
            data = _read_json(path)
            if isinstance(data, dict):
                self.edits[nxt] = data
                self.edit_fps[nxt] = _fp(data)
                self._end("refine", started, "skipped", version=nxt)
                return nxt
        try:
            raw = self.director().refine(self.ctx(), copy.deepcopy(prev), fb)
        except Exception as exc:  # noqa: BLE001
            raise RunError(f"refine v{nxt}: director {self.director_spec!r} failed: {exc}") from exc
        edit = self._normalize_edit(raw, nxt)
        self._save_edit(nxt, edit)
        self.state.record(key, fp, files=[str(path)])
        self._end("refine", started, "done", version=nxt)
        return nxt

    def deliver(self, version: int) -> dict[str, Any]:
        """Thumbnails, chapters and exports for ``version``, then sync ``out/``.

        Everything is built under ``work/v<N>/deliver/`` (reused when an
        earlier version had the same render and edit), then copied into
        ``out/``. A file in ``out/`` whose bytes would not change is left
        alone, so its mtime shows it was not re-rendered.
        """
        from ..tools import export_timeline

        render = self.renders[version]
        edit = self.edits[version]
        thumb_cfg = self.profile_map.get("thumbnail")
        if thumb_cfg is None:
            thumb_cfg = self.profile_map.get("thumbnails")
        exports = [str(x).strip().lower() for x in (self.profile_map.get("exports") or [])]
        fp = _fp("deliver", render.get("fp"), _render_view(edit), thumb_cfg, exports, edit.get("chapters"))
        started = self._begin("deliver", version)
        key = f"deliver.v{version}"
        stage = self.work_dir / f"v{version}" / "deliver"
        staged: dict[str, Any] | None = None
        entry = self.state.hit(key, fp) or self.state.reuse(r"deliver\.v\d+", fp)
        if entry is not None and isinstance(entry.get("staged"), dict):
            staged = dict(entry["staged"])
            built = False
        else:
            built = True
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
            stage.mkdir(parents=True, exist_ok=True)
            staged = {}
            if edit.get("chapters"):
                res = export_timeline(str(stage / f"{self.name}.chapters.txt"), "chapters.txt", timeline=edit)
                if res.get("ok"):
                    staged["chapters"] = res.get("path")
                else:
                    self.warn(f"chapters export: {res.get('error')}")
            if thumb_cfg is not False:
                staged.update(self._thumbnails(str(render["final"]), thumb_cfg, stage))
            exported: dict[str, str] = {}
            for fmt in exports:
                if fmt in {"mp4", "srt", "edit_json", "edit.json", "chapters", "chapters.txt"}:
                    continue
                if fmt in _TIMELINE_EXPORTS:
                    res = export_timeline(str(stage / f"{self.name}.{fmt}"), fmt, timeline=edit)
                    if res.get("ok"):
                        exported[fmt] = str(res.get("path"))
                    else:
                        self.warn(f"export {fmt}: {res.get('error')}")
                else:
                    self.warn(f"export {fmt!r} is not supported by rushcut run")
            if exported:
                staged["exports"] = exported
        files = [p for p in _flat_paths(staged)]
        self.state.record(key, fp, files=files, staged=staged)

        outputs, changed = self._sync_out(version, render, edit, staged)
        if "srt" in exports and "srt" not in outputs:
            self.warn("exports lists srt but no captions were made")
        if {"chapters", "chapters.txt"} & set(exports) and "chapters" not in outputs:
            self.warn("exports lists chapters but the edit has none")
        self.state.data["delivered"] = {"version": version, "changed": changed}
        self.state.save()
        status = "done" if built or changed else "skipped"
        self._end("deliver", started, status, version=version, changed=changed or None)
        return outputs

    def _sync_out(
        self,
        version: int,
        render: dict[str, Any],
        edit: dict[str, Any],
        staged: dict[str, Any],
    ) -> tuple[dict[str, Any], list[str]]:
        """Copy the version's files into ``out/``; return (outputs, changed names)."""
        from ..render.sidecar import write_sidecar

        self.out_dir.mkdir(parents=True, exist_ok=True)
        plan: dict[str, str] = {}
        outputs: dict[str, Any] = {}
        final = self.out_dir / f"{self.name}.mp4"
        plan[final.name] = str(render["final"])
        outputs["render"] = str(final)
        for kind in ("srt", "ass"):
            if render.get(kind) and os.path.isfile(render[kind]):
                dest = self.out_dir / f"{self.name}.{kind}"
                plan[dest.name] = str(render[kind])
                outputs[kind] = str(dest)
        if staged.get("chapters"):
            dest = self.out_dir / Path(staged["chapters"]).name
            plan[dest.name] = str(staged["chapters"])
            outputs["chapters"] = str(dest)
        if staged.get("thumbnails"):
            thumbs = []
            for src in staged["thumbnails"]:
                rel = f"thumbnails/{Path(src).name}"
                plan[rel] = str(src)
                thumbs.append(str(self.out_dir / rel))
            outputs["thumbnails"] = thumbs
        if staged.get("thumbnail"):
            plan["thumbnail.png"] = str(staged["thumbnail"])
            outputs["thumbnail"] = str(self.out_dir / "thumbnail.png")
        if isinstance(staged.get("exports"), dict) and staged["exports"]:
            exported = {}
            for fmt, src in staged["exports"].items():
                dest = self.out_dir / Path(src).name
                plan[dest.name] = str(src)
                exported[fmt] = str(dest)
            outputs["exports"] = exported

        changed: list[str] = []
        sidecar_name = f"{final.name}.edit.json"
        keep = set(plan) | {sidecar_name}
        for path in sorted(self.out_dir.rglob("*"), reverse=True):
            rel = path.relative_to(self.out_dir).as_posix()
            if path.is_file() and rel not in keep:
                path.unlink()
                changed.append(rel)
            elif path.is_dir() and not any(path.iterdir()):
                path.rmdir()
        for rel, src in plan.items():
            if _copy_if_changed(src, self.out_dir / rel):
                changed.append(rel)

        sidecar_path = self.out_dir / sidecar_name
        before = sidecar_path.read_bytes() if sidecar_path.is_file() else None
        before_stat = sidecar_path.stat() if before is not None else None
        sidecar = write_sidecar(
            str(final),
            {"length_seconds": None, "template": "rushcut run"},
            extra={"run_dir": str(self.run_dir.resolve()), "version": version},
            timeline=edit,
        )
        if sidecar.get("sidecar_path"):
            outputs["edit_json"] = sidecar["sidecar_path"]
            if before is not None and before_stat is not None and _same_sidecar(before, sidecar_path.read_bytes()):
                # Only written_at differs: keep the old file and its mtime.
                sidecar_path.write_bytes(before)
                os.utime(sidecar_path, ns=(before_stat.st_atime_ns, before_stat.st_mtime_ns))
            else:
                changed.append(sidecar_name)
        return outputs, sorted(set(changed))

    def _thumbnails(self, media: str, cfg: Any, dest_dir: Path) -> dict[str, Any]:
        from ..analysis.thumbnails import pick_thumbnail_frames
        from ..edit.frames import compose_thumbnail

        cfg_map = cfg if isinstance(cfg, dict) else {}
        try:
            count = max(1, min(12, int(cfg_map.get("count") or 3)))
        except (TypeError, ValueError):
            count = 3
        thumb_dir = dest_dir / "thumbnails"
        picked = pick_thumbnail_frames(media, count, output_dir=str(thumb_dir), min_gap_seconds=1.0)
        if not picked.get("ok"):
            self.warn(f"thumbnails: {picked.get('error')}")
            return {}
        pngs = [str(f.get("png") or f.get("path")) for f in picked.get("frames") or [] if f.get("png") or f.get("path")]
        out: dict[str, Any] = {"thumbnails": pngs}
        layout = str(cfg_map.get("layout") or "").lower()
        if layout and pngs:
            frames: list[str] = pngs[:2] if layout == "split" else pngs[:1]
            if layout == "split" and len(frames) < 2:
                frames = frames * 2
            texts = cfg_map.get("texts") if isinstance(cfg_map.get("texts"), list) else None
            size = str(cfg_map.get("size") or "1280x720")
            res = compose_thumbnail(
                frames if len(frames) > 1 else frames[0],
                str(dest_dir / "thumbnail.png"),
                layout="split" if layout == "split" else "single",
                texts=texts,
                size=size,
            )
            if res.get("ok"):
                out["thumbnail"] = str(dest_dir / "thumbnail.png")
            else:
                self.warn(f"compose_thumbnail: {res.get('error')}")
        return out

    def build_in_editor(self, version: int) -> dict[str, Any]:
        """Non-FFmpeg editors: build the timeline (or write the interchange file)."""
        from ..edit.apply import apply_edit
        from ..tools import export_timeline

        edit = self.edits[version]
        self.out_dir.mkdir(parents=True, exist_ok=True)
        started = self._begin("deliver", version, editor=self.editor)
        outputs: dict[str, Any] = {}
        if self.editor == "otio":
            res = export_timeline(str(self.out_dir / f"{self.name}.otio"), "otio", timeline=edit)
            if not res.get("ok"):
                raise RunError(f"otio export: {res.get('error')}")
            outputs["timeline"] = res.get("path")
        else:
            res = apply_edit(edit, str(self.out_dir / f"{self.name}.mp4"), backend=self.editor)
            if not res.get("ok"):
                raise RunError(f"{self.editor}: apply_timeline failed: {res.get('error')}")
            outputs["editor_timeline"] = {k: v for k, v in res.items() if k in {"ok", "backend", "events", "notes", "expected_duration"}}
            self.warn(
                f"timeline built in {self.editor}; render it there, then run "
                f"`rushcut check` on the file (the media gate did not run)"
            )
        if edit.get("chapters"):
            res = export_timeline(str(self.out_dir / f"{self.name}.chapters.txt"), "chapters.txt", timeline=edit)
            if res.get("ok"):
                outputs["chapters"] = res.get("path")
        self._end("deliver", started, "done", version=version)
        return outputs

    # ------------------------------------------------------------- run

    def write_profile(self, *, version: int | None = None, note: str | None = None) -> str:
        """Write ``profile.resolved.yaml``; with ``version`` also ``work/v<N>/profile.yaml``."""
        try:
            import yaml
        except ImportError as exc:  # pragma: no cover - pyyaml is a dependency
            raise RunError("PyYAML is required to write profile.resolved.yaml") from exc
        header = "# Resolved edit profile for this run (defaults filled in).\n"
        if self.profile_source:
            header += f"# Source: {self.profile_source}\n"
        if version is not None:
            header += f"# Version: v{version}" + (f" ({note})" if note else "") + "\n"
        text = header + yaml.safe_dump(self.profile_map, sort_keys=False, allow_unicode=True)
        (self.run_dir / "profile.resolved.yaml").write_text(text, encoding="utf-8")
        if version is not None:
            snap = self.work_dir / f"v{version}" / "profile.yaml"
            snap.parent.mkdir(parents=True, exist_ok=True)
            snap.write_text(text, encoding="utf-8")
        return text

    def config(self) -> dict[str, Any]:
        """What `rushcut refine` needs to pick this run up again."""
        return {
            "inputs": [[path, role] for path, role in self.inputs],
            "director": self.director_spec,
            "editor": self.editor,
            "name": self.name,
            "dry_run": self.dry_run,
            "seed": self.seed,
            "profile_source": self.profile_source,
        }

    def execute(self) -> dict[str, Any]:
        from ..output_policy import check_output_path

        refused = check_output_path(str(self.run_dir / "out" / "x.mp4"), profile=self.profile)
        if refused:
            raise RunError(f"run dir {self.run_dir} is outside the allowed output roots {refused.get('roots')}")
        self.run_dir.mkdir(parents=True, exist_ok=True)
        with _RunLock(self.run_dir):
            self.state = _State(self.run_dir / "state.json", fresh=self.no_cache)
            self.state.data["identity"] = self.identity
            self.state.data["config"] = self.config()
            self.state.save()
            started_at = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
            self.log.event(
                "run",
                "start",
                run_dir=str(self.run_dir),
                inputs=[p for p, _ in self.inputs],
                profile=self.profile.id or self.profile_source,
                director=self.director_spec,
                editor=self.editor,
                dry_run=self.dry_run,
            )
            try:
                return self._execute(started_at)
            except RunError as exc:
                self.log.event("run", "error", error=str(exc))
                self._write_error_report(str(exc), started_at)
                raise
            except Exception as exc:  # noqa: BLE001 - report any tool crash as a run error
                message = f"{type(exc).__name__}: {exc}"
                self.log.event("run", "error", error=message)
                self._write_error_report(message, started_at)
                raise RunError(message) from exc
            finally:
                self.close()

    def _execute(self, started_at: str) -> dict[str, Any]:
        from ..quality import refine_until_pass

        self.write_profile()
        self.stage_analyze()
        self.stage_plan()
        can_refine = False
        if not self.dry_run and self.editor == "ffmpeg" and self.max_refine_passes > 0:
            can_refine = bool(self.caps().get("can_refine"))
        self.max_passes = 1 + (self.max_refine_passes if can_refine else 0)

        outputs: dict[str, Any] = {}
        refine_info: dict[str, Any] | None = None
        if self.dry_run or self.editor != "ffmpeg":
            best = self.gate(1, media=None)
            shipped = 1
            if not self.dry_run:
                outputs = self.build_in_editor(1)
        else:
            state = {"version": 1}

            def produce(feedback: dict[str, Any] | None, version: Any) -> dict[str, Any]:
                if feedback is None:
                    n = 1
                else:
                    prev = int(version or state["version"])
                    n = self.refine(prev, feedback)
                    if _render_view(self.edits[n]) == _render_view(self.edits[prev]):
                        self.log.event("refine", "unchanged", version=n)
                        same = dict(self.gate_results[prev])
                        same["version"] = n
                        same["x-run"] = dict(same.get("x-run") or {}, unchanged_from=prev)
                        self.renders[n] = self.renders[prev]
                        self.gate_results[n] = same
                        state["version"] = n
                        return same
                state["version"] = n
                render = self.render_version(n)
                result = self.gate(n, media=render["final"])
                self.gate_results[n] = result
                return result

            refined = refine_until_pass(produce, max_passes=self.max_passes)
            best = refined["best"]
            shipped = int(best.get("version") or 1)
            refine_info = {
                "attempts": refined["attempts"],
                "stop_reason": refined["stop_reason"],
                "max_passes": self.max_passes,
                "versions": [
                    {
                        "version": r.get("version"),
                        "ok": bool(r.get("ok")),
                        "failures": [c.get("id") for c in r.get("failures") or []],
                        "warnings": [c.get("id") for c in r.get("warnings") or [] if not c.get("skipped")],
                        "director_score": (r.get("director") or {}).get("score"),
                        "unchanged_from": (r.get("x-run") or {}).get("unchanged_from"),
                    }
                    for r in refined["history"]
                ],
            }
            outputs = self.deliver(shipped)

        shipped_edit = dict(self.edits[shipped])
        # So `rushcut check <run dir>` sees what the render applied.
        shipped_edit["applied_features"] = list(
            (best.get("x-run") or {}).get("applied_features") or []
        )
        _write_json(self.run_dir / "edit.json", shipped_edit)
        self.state.data["current"] = shipped
        self.state.save()
        return self._finish(best, shipped, outputs, refine_info, started_at)

    # ------------------------------------------------------------ report

    def _status(self, best: dict[str, Any]) -> tuple[str, int]:
        checks = [c for c in best.get("checks") or [] if not c.get("skipped")]
        failed = [c for c in checks if not c.get("pass") and not c.get("warned")]
        warned = [c for c in checks if c.get("warned")]
        if best.get("ok") and not failed and not warned and not best.get("error"):
            status = "passed"
            code = 0
        elif best.get("ok") and not failed:
            status = "shipped_with_warnings"
            code = 2
        else:
            status = "shipped_with_failures"
            code = 2
        if self.dry_run:
            status = f"dry_run_{status}" if status != "passed" else "dry_run_passed"
        return status, code

    def _finish(
        self,
        best: dict[str, Any],
        shipped: int,
        outputs: dict[str, Any],
        refine_info: dict[str, Any] | None,
        started_at: str,
        *,
        title: str = "rushcut run",
        last_refine: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from ..quality import format_report, write_report

        status, code = self._status(best)
        history = list(self.state.data.get("refine_history") or [])
        report_path = self.run_dir / "report.json"
        write_report(best, report_path)
        payload = _read_json(report_path) or {}
        gate_summary = {
            "ok": bool(best.get("ok")),
            "passed": bool(best.get("passed")),
            "gate": best.get("gate"),
            "version": shipped,
            "failures": [c.get("id") for c in best.get("failures") or []],
            "warnings": [c.get("id") for c in best.get("warnings") or [] if not c.get("skipped")],
            "director": best.get("director"),
            "media_checked": bool((best.get("x-run") or {}).get("render")),
        }
        run_block = {
            "run_dir": str(self.run_dir.resolve()),
            "name": self.name,
            "status": status,
            "exit_code": code,
            "dry_run": self.dry_run,
            "editor": self.editor,
            "inputs": [
                {
                    "path": s.get("path"),
                    "role": s.get("role"),
                    "content_hash": s.get("content_hash"),
                    "duration_seconds": s.get("duration_seconds"),
                }
                for s in self.analysis.get("sources") or []
            ],
            "profile": {"id": self.profile.id, "source": self.profile_source},
            "director": {
                "spec": self.director_spec,
                "name": getattr(self._director, "name", None),
                "capabilities": self._caps,
            },
            "started_at": started_at,
            "finished_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
            "stages": self.stage_status,
            "analysis_cache_hits": (self.analysis.get("x-run") or {}).get("cache_hits") or [],
        }
        payload.update(
            {
                "schema": RUN_SCHEMA,
                "run": run_block,
                "gate_summary": gate_summary,
                "shipped": {
                    "version": shipped,
                    "edit": str(self.run_dir / f"edit.v{shipped}.json"),
                },
                "outputs": outputs,
                "refine": refine_info,
                "refine_history": history,
                "last_refine": last_refine,
                "warnings": list(self.warnings),
            }
        )
        _write_json(report_path, payload)
        lines = [
            f"# {title}: {status} (exit {code})",
            "",
            f"- run dir: `{self.run_dir}`",
            f"- profile: {self.profile.id or self.profile_source or 'inline'}",
            f"- director: {self.director_spec}   editor: {self.editor}",
            f"- shipped: edit.v{shipped}.json" + (f" -> `{outputs.get('render')}`" if outputs.get("render") else ""),
        ]
        if refine_info:
            lines.append(
                f"- auto-refine (run): {refine_info['attempts']} attempt(s), stop: {refine_info['stop_reason']}"
            )
        for warning in self.warnings:
            lines.append(f"- warning: {warning}")
        if last_refine:
            lines += ["", f"## Last refine: {last_refine.get('title')}", ""]
            lines += [f"- {line}" for line in last_refine.get("summary") or []]
        if history:
            lines += _history_table(history, current=shipped)
        lines += ["", "```text", format_report(best).rstrip(), "```", ""]
        (self.run_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
        self.log.event("run", "done", status=status, exit_code=code, percent=100.0)
        return {
            "ok": True,
            "status": status,
            "exit_code": code,
            "run_dir": str(self.run_dir.resolve()),
            "report_path": str(report_path),
            "report_md": str(self.run_dir / "report.md"),
            "shipped_version": shipped,
            "edit_path": str(self.run_dir / f"edit.v{shipped}.json"),
            "outputs": outputs,
            "gate": gate_summary,
            "refine": refine_info,
            "refine_history": history,
            "last_refine": last_refine,
            "stages": self.stage_status,
            "warnings": list(self.warnings),
        }

    def _write_error_report(self, error: str, started_at: str) -> None:
        payload = {
            "schema": RUN_SCHEMA,
            "ok": False,
            "passed": False,
            "error": error,
            "checks": [],
            "run": {
                "run_dir": str(self.run_dir.resolve()),
                "status": "error",
                "exit_code": 1,
                "started_at": started_at,
                "stages": self.stage_status,
            },
            "warnings": list(self.warnings),
        }
        _write_json(self.run_dir / "report.json", payload)
        (self.run_dir / "report.md").write_text(
            f"# rushcut run: error (exit 1)\n\n{error}\n", encoding="utf-8"
        )


def run_edit(
    inputs: list[str] | str,
    profile: Any,
    *,
    director: str | None = None,
    editor: str | None = None,
    out: str | None = None,
    run_dir: str | None = None,
    name: str | None = None,
    dry_run: bool = False,
    no_cache: bool = False,
    transcript: Any = None,
    max_refine_passes: int | None = None,
    seed: int | None = None,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Run the whole pipeline. Returns the run summary.

    ``exit_code`` is 0 when every gate check passed, 2 when the edit shipped
    with gate warnings or failures, and 1 (with ``ok: false``) on an error.
    """
    if isinstance(inputs, str):
        inputs = [inputs]
    try:
        pipeline = _Pipeline(
            inputs=list(inputs),
            profile=profile,
            director=director,
            editor=editor or "ffmpeg",
            out=out,
            run_dir=run_dir,
            name=name,
            dry_run=dry_run,
            no_cache=no_cache,
            transcript=transcript,
            max_refine_passes=max_refine_passes,
            seed=seed,
            progress=progress,
        )
    except RunError as exc:
        return {"ok": False, "status": "error", "exit_code": 1, "error": str(exc), "run_dir": None}
    try:
        return pipeline.execute()
    except RunError as exc:
        return {
            "ok": False,
            "status": "error",
            "exit_code": 1,
            "error": str(exc),
            "run_dir": str(pipeline.run_dir.resolve()),
            "report_path": str(pipeline.run_dir / "report.json"),
            "warnings": list(pipeline.warnings),
        }
