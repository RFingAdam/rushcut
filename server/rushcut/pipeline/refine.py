"""``rushcut refine``: change a finished run from feedback, re-render only what changed.

::

    run dir (edit.vN.json shipped) + prompt / --hint / --set
      -> director.refine(ctx, edit, feedback)      (skipped for profile-only changes)
      -> edit.v{M+1}.json + diff.vN-v{M+1}.json
      -> render steps whose fingerprint changed (others reused from earlier versions)
      -> quality gate -> out/ (unchanged files keep their mtime) -> report.md history

Analysis and planning never run again: ``analysis.json`` and the stage
fingerprints in ``state.json`` from ``rushcut run`` are reused. ``--undo``
goes back to the version the last refine started from, re-rendering only
if that version's renders are gone.
"""
from __future__ import annotations

import copy
import datetime as _dt
import difflib
import os
import re
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..directors.basic import EDIT_HINTS, apply_edit_hints, clip_ids, clip_index
from .run import (
    Progress,
    RunError,
    _canon,
    _caption_config,
    _fp,
    _Pipeline,
    _read_json,
    _render_view,
    _RunLock,
    _State,
    _write_json,
    caption_style,
)

DIFF_SCHEMA = "rushcut.edit-diff/v1"
# Profile sections the run reads before planning. Refine never re-analyzes
# or re-plans, so changing these only affects later `rushcut run`s.
_NOT_RERUN = {"sources", "transcript", "lexicon", "director", "outputs", "intent", "shorts"}
_GATE_KEYS = ("ok", "passed", "gate", "checks", "failures", "warnings", "feedback", "director", "version", "error")
_DELTA = re.compile(r"^([+-]?)(\d+(?:\.\d+)?)\s*(ms|s)?$")
_NUMBER = re.compile(r"^([+-]?)(\d+(?:\.\d+)?)(%?)$")
_EDIT_FILE = re.compile(r"^edit\.v(\d+)\.json$")


# ---------------------------------------------------------------- parsing


def parse_pairs(items: Any, what: str) -> dict[str, Any]:
    """``["k=v", ...]`` (or a mapping) to an ordered dict. ``what`` names the flag in errors."""
    if items is None:
        return {}
    if isinstance(items, Mapping):
        return {str(k).strip(): v for k, v in items.items()}
    if isinstance(items, str):
        items = [items]
    out: dict[str, Any] = {}
    for raw in items:
        text = str(raw)
        key, sep, value = text.partition("=")
        key = key.strip()
        if not sep or not key:
            raise RunError(f"{what} {text!r}: use key=value")
        out[key] = value.strip()
    return out


def parse_delta(raw: Any, what: str) -> float:
    """``+1.5s``, ``-2s``, ``500ms``, ``1.5`` -> seconds."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    match = _DELTA.match(str(raw).strip().lower())
    if not match:
        raise RunError(f"{what}={raw}: use seconds like +1.5s or -2s")
    value = float(match.group(2)) * (-1.0 if match.group(1) == "-" else 1.0)
    return value / 1000.0 if match.group(3) == "ms" else value


def _yaml_value(raw: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    import yaml

    try:
        return yaml.safe_load(raw) if raw.strip() else ""
    except yaml.YAMLError:
        return raw


def _get_path(data: Mapping[str, Any], key: str) -> Any:
    node: Any = data
    for part in key.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return None
        node = node[part]
    return node


def _set_path(data: dict[str, Any], key: str, value: Any) -> None:
    parts = key.split(".")
    node: dict[str, Any] = data
    for depth, part in enumerate(parts[:-1]):
        child = node.get(part)
        if not isinstance(child, dict):
            here = ".".join(parts[: depth + 1])
            if here == "captions" and child in (None, True):
                child = {}
            elif here == "captions" and isinstance(child, str):
                child = {"style": child}
            elif here == "captions" and child is False:
                child = {"enabled": False}
            elif child is None:
                child = {}
            else:
                raise RunError(f"{key}: {here} is {child!r}, not a section")
            node[part] = child
        node = child
    node[parts[-1]] = value


def _caption_default(profile_map: Mapping[str, Any], key: str) -> Any:
    from ..analysis.captions import STYLE_PRESETS

    cfg = _caption_config(dict(profile_map)) or {}
    preset = STYLE_PRESETS.get(caption_style(cfg).lower(), STYLE_PRESETS["default"])
    return preset.get(key)


def _numeric_change(base: Any, raw: Any, key: str) -> Any:
    """``+10%`` / ``-4`` change ``base``; a bare number or anything else sets it."""
    text = str(raw).strip()
    match = _NUMBER.match(text)
    if not match:
        return _yaml_value(raw)
    sign, number, pct = match.group(1), float(match.group(2)), match.group(3)
    if not sign and not pct:
        return int(number) if number.is_integer() else number
    if isinstance(base, bool) or not isinstance(base, (int, float)):
        raise RunError(f"--hint {key}={raw}: {key} has no current number to change")
    direction = -1.0 if sign == "-" else 1.0
    value = base * (1.0 + direction * number / 100.0) if pct else base + direction * number
    if isinstance(base, int):
        return max(0, int(round(value))) if key.endswith("size") else int(round(value))
    return round(value, 4)


# ------------------------------------------------------------------- diff


def _seg_key(seg: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        os.path.abspath(str(seg.get("source") or "")),
        round(float(seg.get("in") or 0.0), 3),
        round(float(seg.get("out") or 0.0), 3),
        _canon(seg.get("effects") or []),
        seg.get("audio_source"),
    )


def _length(edit: Mapping[str, Any]) -> float:
    from ..edit.apply import expected_duration

    try:
        return float(expected_duration(dict(edit)))
    except (KeyError, TypeError, ValueError):
        return sum(
            max(0.0, float(s.get("out") or 0) - float(s.get("in") or 0)) for s in edit.get("segments") or []
        )


def _overlap(a: Mapping[str, Any], b: Mapping[str, Any]) -> float:
    if os.path.abspath(str(a.get("source"))) != os.path.abspath(str(b.get("source"))):
        return 0.0
    lo = max(float(a["in"]), float(b["in"]))
    hi = min(float(a["out"]), float(b["out"]))
    return max(0.0, hi - lo)


def _signed(value: float) -> str:
    return f"{value:+.2f} s"


def edit_diff(
    old: Mapping[str, Any],
    new: Mapping[str, Any],
    *,
    profile_changes: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """What changed between two edit versions, as data plus one line per change."""
    a = [dict(s) for s in old.get("segments") or []]
    b = [dict(s) for s in new.get("segments") or []]
    ids_a, ids_b = clip_ids(a), clip_ids(b)
    matcher = difflib.SequenceMatcher(a=[_seg_key(s) for s in a], b=[_seg_key(s) for s in b], autojunk=False)
    kept: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    added: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            kept += [{"from": ids_a[i], "to": ids_b[j]} for i, j in zip(range(i1, i2), range(j1, j2))]
            continue
        free = list(range(j1, j2))
        for i in range(i1, i2):
            best = max(free, key=lambda j: _overlap(a[i], b[j]), default=None)
            if best is None or _overlap(a[i], b[best]) <= 0:
                removed.append(
                    {"id": ids_a[i], "source": a[i].get("source"), "in": a[i]["in"], "out": a[i]["out"]}
                )
                continue
            free.remove(best)
            row: dict[str, Any] = {"from": ids_a[i], "to": ids_b[best]}
            for field in ("in", "out"):
                if round(float(a[i][field]), 3) != round(float(b[best][field]), 3):
                    row[field] = [a[i][field], b[best][field]]
            if _canon(a[i].get("effects") or []) != _canon(b[best].get("effects") or []):
                row["effects"] = True
            if a[i].get("audio_source") != b[best].get("audio_source"):
                row["audio_source"] = [a[i].get("audio_source"), b[best].get("audio_source")]
            changed.append(row)
        for j in free:
            added.append({"id": ids_b[j], "source": b[j].get("source"), "in": b[j]["in"], "out": b[j]["out"]})
    edit_fields = [
        name
        for name in ("output", "effects", "join_fade_ms", "chapters")
        if _canon(old.get(name)) != _canon(new.get(name))
    ]
    before, after = _length(old), _length(new)
    summary: list[str] = []
    for row in removed:
        summary.append(
            f"dropped {row['id']} ({float(row['in']):.2f}-{float(row['out']):.2f} s, "
            f"{float(row['out']) - float(row['in']):.2f} s)"
        )
    for row in changed:
        name = row["from"] if row["from"] == row["to"] else f"{row['from']} (now {row['to']})"
        for field, label in (("in", "start"), ("out", "end")):
            if field in row:
                x, y = float(row[field][0]), float(row[field][1])
                summary.append(f"{name}: {label} {x:.2f} -> {y:.2f} s ({_signed(y - x)})")
        if row.get("effects"):
            summary.append(f"{name}: effects changed")
        if "audio_source" in row:
            summary.append(f"{name}: audio source changed")
    for row in added:
        summary.append(f"added {row['id']} ({float(row['in']):.2f}-{float(row['out']):.2f} s)")
    for name in edit_fields:
        summary.append(f"edit {name} changed")
    changes = [dict(c) for c in profile_changes]
    for change in changes:
        summary.append(f"{change['key']}: {change.get('from')!r} -> {change.get('to')!r}")
    if round(before, 3) != round(after, 3):
        summary.append(f"length {before:.2f} -> {after:.2f} s ({_signed(after - before)})")
    if not summary:
        summary.append("no change")
    cut_changed = _render_view(dict(old)) != _render_view(dict(new))
    return {
        "segments": {"kept": kept, "removed": removed, "added": added, "changed": changed},
        "edit_fields": edit_fields,
        "length_seconds": [round(before, 3), round(after, 3)],
        "profile": changes,
        "cut_changed": cut_changed,
        "summary": summary,
    }


# ------------------------------------------------------------- the refine


def _edit_versions(run_dir: Path) -> dict[int, Path]:
    out: dict[int, Path] = {}
    for path in run_dir.iterdir():
        match = _EDIT_FILE.match(path.name)
        if match:
            out[int(match.group(1))] = path
    return out


class _Refine:
    def __init__(self, run_dir: str | os.PathLike[str], *, director: str | None, progress: Progress | None) -> None:
        self.pipe = _Pipeline.for_run_dir(run_dir, director=director, progress=progress)
        self.run_dir = self.pipe.run_dir
        self.started_at = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        self.report: dict[str, Any] = {}

    # ---------------------------------------------------------- loading

    def load(self) -> int:
        pipe = self.pipe
        pipe.state = _State(self.run_dir / "state.json", fresh=False)
        analysis = _read_json(self.run_dir / "analysis.json")
        if not isinstance(analysis, dict):
            raise RunError(f"{self.run_dir}: analysis.json is missing; run `rushcut run` again")
        pipe.analysis = analysis
        pipe.analysis_fp = str((pipe.state.stages.get("analyze") or {}).get("fp") or "")
        report = _read_json(self.run_dir / "report.json")
        self.report = report if isinstance(report, dict) else {}
        self.versions = _edit_versions(self.run_dir)
        if not self.versions:
            raise RunError(f"{self.run_dir}: no edit.v<N>.json; run `rushcut run` first")
        shipped = (self.report.get("shipped") or {}).get("version")
        current = pipe.state.data.get("current") or shipped or max(self.versions)
        current = int(current)
        if current not in self.versions:
            raise RunError(f"{self.run_dir}: edit.v{current}.json is missing")
        return current

    def edit(self, version: int) -> dict[str, Any]:
        pipe = self.pipe
        if version not in pipe.edits:
            data = _read_json(self.versions.get(version) or self.run_dir / f"edit.v{version}.json")
            if not isinstance(data, dict):
                raise RunError(f"edit.v{version}.json is missing or unreadable")
            pipe.edits[version] = data
            pipe.edit_fps[version] = _fp(data)
        return pipe.edits[version]

    def gate_report(self) -> dict[str, Any]:
        return {k: self.report[k] for k in _GATE_KEYS if k in self.report}

    def use_profile(self, data: Any, source: str) -> None:
        """Validate ``data`` with the profile model and make it the pipeline's profile."""
        from ..profile import profile_from_data

        if isinstance(data, str):
            import yaml

            try:
                data = yaml.safe_load(data)
            except yaml.YAMLError as exc:
                raise RunError(f"{source}: {exc}") from exc
        try:
            profile = profile_from_data(data, source=source)
        except ValueError as exc:
            raise RunError(str(exc)) from exc
        self.pipe.profile = profile
        self.pipe.profile_map = profile.model_dump(by_alias=True, mode="json")

    # -------------------------------------------------- render + finish

    def ship(self, version: int) -> tuple[dict[str, Any], dict[str, Any], list[str], list[str]]:
        """Render (reusing every step it can), gate and deliver ``version``."""
        pipe = self.pipe
        ran: list[str] = []
        changed: list[str] = []
        outputs: dict[str, Any] = {}
        if pipe.dry_run or pipe.editor != "ffmpeg":
            best = pipe.gate(version, media=None)
            if not pipe.dry_run:
                outputs = pipe.build_in_editor(version)
        else:
            render = pipe.render_version(version)
            ran = list(render.get("ran") or [])
            best = pipe.gate(version, media=render["final"])
            outputs = pipe.deliver(version)
            changed = list((pipe.state.data.get("delivered") or {}).get("changed") or [])
        shipped_edit = dict(pipe.edits[version])
        shipped_edit["applied_features"] = list((best.get("x-run") or {}).get("applied_features") or [])
        _write_json(self.run_dir / "edit.json", shipped_edit)
        pipe.state.data["current"] = version
        pipe.state.save()
        return best, outputs, ran, changed

    def finish(
        self,
        best: dict[str, Any],
        version: int,
        outputs: dict[str, Any],
        *,
        title: str,
        last: dict[str, Any],
    ) -> dict[str, Any]:
        return self.pipe._finish(
            best, version, outputs, self.report.get("refine"), self.started_at, title=title, last_refine=last
        )

    # --------------------------------------------------------- refine

    def refine(
        self,
        prompt: str,
        *,
        clip: str | None,
        hints: dict[str, Any],
        sets: dict[str, Any],
    ) -> dict[str, Any]:
        pipe = self.pipe
        base = self.load()
        base_edit = self.edit(base)
        segments = list(base_edit.get("segments") or [])
        names = clip_ids(segments)
        span = f"{names[0]}..{names[-1]}" if names else "none"
        if clip is not None and clip_index(segments, clip) is None:
            raise RunError(f"--clip {clip}: no such clip in edit.v{base}.json (clips {span})")
        edit_hints = {k: v for k, v in hints.items() if not k.startswith("captions.")}
        caption_hints = {k: v for k, v in hints.items() if k.startswith("captions.")}
        for key in ("start", "end"):
            if key in edit_hints:
                parse_delta(edit_hints[key], f"--hint {key}")
        if "drop" in edit_hints:
            refs = [r.strip() for r in str(edit_hints["drop"]).split(",") if r.strip()]
            missing = [r for r in refs if clip_index(segments, r) is None]
            if not refs or missing:
                raise RunError(f"--hint drop={edit_hints['drop']}: no such clip (clips {span})")
            if len({clip_index(segments, r) for r in refs}) >= len(segments):
                raise RunError(f"--hint drop={edit_hints['drop']}: cannot drop every clip")

        # Profile changes for the new version, validated by the profile model.
        snapshot = pipe.work_dir / f"v{base}" / "profile.yaml"
        if not snapshot.is_file():
            pipe.write_profile(version=base)
        new_map = copy.deepcopy(pipe.profile_map)
        changes: list[dict[str, Any]] = []
        for key, given in sets.items():
            before = _get_path(new_map, key)
            value = _yaml_value(given)
            _set_path(new_map, key, value)
            changes.append({"key": key, "from": before, "to": value, "via": "set"})
        for key, given in caption_hints.items():
            current = _get_path(new_map, key)
            field = key.split(".", 1)[1]
            if current is None:
                current = _caption_default(new_map, field)
            value = _numeric_change(current, given, key)
            _set_path(new_map, key, value)
            changes.append({"key": key, "from": current, "to": value, "via": "hint", "hint": str(given)})
        for change in changes:
            root = change["key"].split(".", 1)[0]
            if root in _NOT_RERUN:
                pipe.warn(f"{change['key']} is read before planning; refine keeps the plan, start a new run to use it")
            if change["key"] in {"captions.style", "captions.preset"}:
                from ..analysis.captions import STYLE_PRESETS

                if str(change["to"]).lower() not in STYLE_PRESETS:
                    known = ", ".join(sorted(STYLE_PRESETS))
                    raise RunError(f"{change['key']}={change['to']}: unknown caption preset (known: {known})")
        base_profile_text = snapshot.read_text(encoding="utf-8")
        if changes:
            self.use_profile(new_map, "--set/--hint")

        feedback: dict[str, Any] = {
            "prompt": prompt,
            "hints": dict(hints),
            "gate_report": self.gate_report(),
        }
        from ..quality.refine import feedback_from_result

        feedback["checks"] = feedback_from_result(feedback["gate_report"])["checks"]
        if clip is not None:
            feedback["clip"] = str(clip)
        if changes:
            feedback["profile_changes"] = changes
        from ..director import validate_feedback

        problems = validate_feedback(feedback)
        if problems:
            raise RunError("feedback does not match feedback.schema.json: " + "; ".join(problems))

        new = max(self.versions) + 1
        started = pipe._begin("refine", new, base=base, prompt=prompt or None)
        asks_director = bool(prompt.strip()) or bool(edit_hints) or clip is not None
        mode = "profile"
        raw: Any
        if asks_director:
            caps = pipe.caps()
            if caps.get("can_refine") is False:
                if prompt.strip() or not (set(edit_hints) <= set(EDIT_HINTS)):
                    raise RunError(f"director {pipe.director_spec!r} cannot refine (can_refine: false)")
                raw = copy.deepcopy(base_edit)
                raw["segments"] = apply_edit_hints(list(raw.get("segments") or []), edit_hints, clip=clip)
                mode = "hints"
            else:
                try:
                    raw = pipe.director().refine(pipe.ctx(), copy.deepcopy(base_edit), feedback)
                except RunError:
                    raise
                except Exception as exc:  # noqa: BLE001 - director code is third-party
                    raise RunError(f"refine v{new}: director {pipe.director_spec!r} failed: {exc}") from exc
                if isinstance(raw, dict) and isinstance(raw.get("edit"), dict) and "segments" not in raw:
                    raw = raw["edit"]
                mode = "director"
        else:
            raw = copy.deepcopy(base_edit)
        if not isinstance(raw, dict):
            raise RunError(f"refine v{new}: director returned {type(raw).__name__}, not an edit")
        new_edit = pipe._normalize_edit(raw, new)
        new_edit["version"] = new
        edit_path = pipe._save_edit(new, new_edit)
        diff = edit_diff(base_edit, new_edit, profile_changes=changes)
        diff_path = self.run_dir / f"diff.v{base}-v{new}.json"
        note = ", ".join(f"{c['key']}={c['to']}" for c in changes) or None
        made: list[Path] = [edit_path, diff_path]
        try:
            pipe.write_profile(version=new, note=note)
            diff_doc = {
                "schema": DIFF_SCHEMA,
                "from": base,
                "to": new,
                "prompt": prompt,
                "hints": dict(hints),
                "clip": clip,
                "set": dict(sets),
                "director": pipe.director_spec if mode == "director" else None,
                "mode": mode,
                **diff,
            }
            _write_json(diff_path, diff_doc)
            pipe._end("refine", started, "done", version=new, mode=mode)
            best, outputs, ran, changed = self.ship(new)
        except BaseException:
            for path in made:
                try:
                    path.unlink()
                except OSError:
                    pass
            (self.run_dir / "profile.resolved.yaml").write_text(base_profile_text, encoding="utf-8")
            raise
        steps = ["timeline", "captions", "audio"]
        reused = [s for s in steps if s not in ran and (pipe.state.stages.get(f"render.v{new}.{s}") or {}).get("fp")]
        diff_doc["rerendered"] = ran
        diff_doc["reused"] = reused
        diff_doc["out_changed"] = changed
        _write_json(diff_path, diff_doc)
        if not diff["cut_changed"] and not changes:
            pipe.warn(
                "the refine did not change the edit"
                + ("" if mode != "director" else f" (director {pipe.director_spec!r} returned the same cut)")
            )
        summary = list(diff["summary"])
        detail = []
        if pipe.editor == "ffmpeg" and not pipe.dry_run:
            detail.append("re-rendered: " + (", ".join(ran) if ran else "nothing"))
            if reused:
                detail.append("reused from earlier versions: " + ", ".join(reused))
            detail.append("out/ files rewritten: " + (", ".join(changed) if changed else "none"))
        status, code = pipe._status(best)
        history = pipe.state.data.setdefault("refine_history", [])
        history.append(
            {
                "version": new,
                "base": base,
                "prompt": prompt,
                "hints": dict(hints),
                "set": dict(sets),
                "clip": clip,
                "mode": mode,
                "summary": summary,
                "rerendered": ran,
                "out_changed": changed,
                "diff": diff_path.name,
                "status": status,
                "exit_code": code,
                "at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
            }
        )
        pipe.state.save()
        last = {"title": f"v{base} -> v{new}", "from": base, "to": new, "summary": summary + detail, "diff": diff_path.name}
        result = self.finish(best, new, outputs, title="rushcut refine", last=last)
        result.update(
            {
                "version": new,
                "base_version": base,
                "diff_path": str(diff_path),
                "changes": summary,
                "rerendered": ran,
                "reused": reused,
                "out_changed": changed,
                "mode": mode,
            }
        )
        return result

    # ----------------------------------------------------------- undo

    def undo(self) -> dict[str, Any]:
        pipe = self.pipe
        current = self.load()
        history = pipe.state.data.get("refine_history") or []
        entry = next(
            (h for h in reversed(history) if int(h.get("version") or 0) == current and not h.get("undone")),
            None,
        )
        if entry is None:
            raise RunError(f"nothing to undo: v{current} was not made by rushcut refine")
        base = int(entry["base"])
        if base not in self.versions:
            raise RunError(f"cannot undo: edit.v{base}.json is missing")
        snapshot = pipe.work_dir / f"v{base}" / "profile.yaml"
        if not snapshot.is_file():
            raise RunError(f"cannot undo: {snapshot} is missing")
        text = snapshot.read_text(encoding="utf-8")
        self.use_profile(text, str(snapshot))
        (self.run_dir / "profile.resolved.yaml").write_text(text, encoding="utf-8")
        self.edit(base)
        started = pipe._begin("refine", base, undo=current)
        best, outputs, ran, changed = self.ship(base)
        pipe._end("refine", started, "undone", version=base, rerendered=ran or None)
        entry["undone"] = True
        entry["undone_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        pipe.state.save()
        summary = [f"restored v{base} (undid v{current}: {'; '.join(entry.get('summary') or []) or 'no change'})"]
        if pipe.editor == "ffmpeg" and not pipe.dry_run:
            if ran:
                summary.append("re-rendered (renders were missing): " + ", ".join(ran))
            else:
                summary.append(f"nothing re-rendered: v{base}'s renders were still there")
            summary.append("out/ files rewritten: " + (", ".join(changed) if changed else "none"))
        last = {"title": f"undo v{current} -> v{base}", "from": current, "to": base, "summary": summary}
        result = self.finish(best, base, outputs, title="rushcut refine --undo", last=last)
        result.update(
            {
                "version": base,
                "undone_version": current,
                "rerendered": ran,
                "out_changed": changed,
                "changes": summary,
            }
        )
        return result


def refine_run(
    run_dir: str | os.PathLike[str],
    prompt: str | None = None,
    *,
    clip: str | None = None,
    hints: Any = None,
    sets: Any = None,
    undo: bool = False,
    director: str | None = None,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Refine a finished run. Returns the run summary plus ``version``, ``diff_path``, ``changes``.

    ``hints`` are ``key=value`` strings (or a mapping): ``start=+1.5s``,
    ``end=-2s``, ``drop=c2``, ``captions.size=+10%``. ``sets`` change profile
    keys for the new version (``captions.preset=boxed``). ``undo`` restores
    the version the last refine started from. ``exit_code`` is 0 when the
    gate passed, 2 when the version shipped with warnings or failures, and 1
    (``ok: false``) on an error.
    """
    if not run_dir:
        return {"ok": False, "status": "error", "exit_code": 1, "error": "run_dir is required", "run_dir": None}
    try:
        hint_map = parse_pairs(hints, "--hint")
        set_map = parse_pairs(sets, "--set")
        text = str(prompt or "").strip()
        if undo and (text or hint_map or set_map or clip):
            raise RunError("--undo takes no prompt, --hint, --set or --clip")
        if not undo and not (text or hint_map or set_map):
            raise RunError('nothing to refine: give a prompt, --hint key=value, --set key=value, or --undo')
        job = _Refine(run_dir, director=director, progress=progress)
    except RunError as exc:
        return {
            "ok": False,
            "status": "error",
            "exit_code": 1,
            "error": str(exc),
            "run_dir": str(Path(run_dir).resolve()) if run_dir else None,
        }
    pipe = job.pipe
    try:
        with _RunLock(pipe.run_dir):
            try:
                if undo:
                    return job.undo()
                return job.refine(text, clip=clip, hints=hint_map, sets=set_map)
            except RunError as exc:
                pipe.log.event("refine", "error", error=str(exc))
                raise
            except Exception as exc:  # noqa: BLE001 - report any tool crash as a refine error
                message = f"{type(exc).__name__}: {exc}"
                pipe.log.event("refine", "error", error=message)
                raise RunError(message) from exc
            finally:
                pipe.close()
    except RunError as exc:
        return {
            "ok": False,
            "status": "error",
            "exit_code": 1,
            "error": str(exc),
            "run_dir": str(pipe.run_dir.resolve()),
            "warnings": list(pipe.warnings),
        }
