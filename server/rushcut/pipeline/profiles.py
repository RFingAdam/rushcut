"""Resolve ``--profile <id|path>`` to a validated EditProfile."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..profile import EditProfile, load_profile, profile_from_data

_SUFFIXES = (".yaml", ".yml", ".json")


def profile_search_dirs() -> list[Path]:
    """Where a bare profile id is looked up, in order.

    ``RUSHCUT_PROFILE_PATH`` (os.pathsep-separated), ``./profiles``,
    ``./examples/profiles``, then the gallery in a source checkout.
    """
    dirs: list[Path] = []
    env = os.environ.get("RUSHCUT_PROFILE_PATH")
    if env:
        dirs.extend(Path(part) for part in env.split(os.pathsep) if part.strip())
    cwd = Path.cwd()
    dirs.append(cwd / "profiles")
    dirs.append(cwd / "examples" / "profiles")
    checkout = Path(__file__).resolve().parents[3] / "examples" / "profiles"
    dirs.append(checkout)
    seen: set[str] = set()
    out: list[Path] = []
    for folder in dirs:
        key = str(folder.resolve()) if folder.exists() else str(folder)
        if key in seen:
            continue
        seen.add(key)
        out.append(folder)
    return out


def _peek_id(path: Path) -> str | None:
    try:
        profile = load_profile(path)
    except (OSError, ValueError):
        return None
    return profile.id


def resolve_profile(spec: Any) -> tuple[EditProfile, str | None]:
    """Return ``(profile, source_path)``.

    ``spec`` is an EditProfile, a mapping, a file path, or a profile id
    found in :func:`profile_search_dirs` (by file stem first, then by the
    ``id:`` inside each file).
    """
    if spec is None:
        raise ValueError("a profile is required (--profile <id|path>)")
    if isinstance(spec, EditProfile):
        return spec, None
    if isinstance(spec, dict):
        return profile_from_data(spec, source="profile"), None
    text = os.fspath(spec).strip()
    if not text:
        raise ValueError("profile is empty")
    path = Path(text)
    if path.is_file():
        return load_profile(path), str(path.resolve())
    looks_like_path = (
        os.sep in text
        or (os.altsep is not None and os.altsep in text)
        or path.suffix.lower() in _SUFFIXES
    )
    if looks_like_path:
        raise FileNotFoundError(f"profile not found: {text}")
    dirs = profile_search_dirs()
    for folder in dirs:
        for suffix in _SUFFIXES:
            candidate = folder / f"{text}{suffix}"
            if candidate.is_file():
                return load_profile(candidate), str(candidate.resolve())
    for folder in dirs:
        if not folder.is_dir():
            continue
        for candidate in sorted(folder.iterdir()):
            if candidate.suffix.lower() in _SUFFIXES and _peek_id(candidate) == text:
                return load_profile(candidate), str(candidate.resolve())
    searched = ", ".join(str(d) for d in dirs)
    raise FileNotFoundError(
        f"profile {text!r} not found as a file or an id in: {searched}. "
        "Pass a path, or set RUSHCUT_PROFILE_PATH."
    )
