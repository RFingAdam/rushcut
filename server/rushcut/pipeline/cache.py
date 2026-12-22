"""Content-hash analysis cache shared by every run and every profile.

Keys are a SHA-256 of the media *content* (not its path or mtime), so a
copied or renamed file still hits. Hashing a long recording is the slow
part, so the digest is memoized by (path, size, mtime_ns); a changed file
is rehashed.

Lives under ``RUSHCUT_CACHE_DIR`` or the per-user cache (never the shared
temp folder: cached JSON is fed back into a run).
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

CACHE_VERSION = 1
_CHUNK = 4 * 1024 * 1024


def cache_root() -> Path:
    root = os.environ.get("RUSHCUT_CACHE_DIR")
    if root:
        return Path(root)
    xdg = os.environ.get("XDG_CACHE_HOME", "")
    parent = Path(xdg) if os.path.isabs(xdg) else Path.home() / ".cache"
    return parent / "rushcut"


def analysis_cache_dir() -> Path:
    return cache_root() / "analysis"


def _ensure_private(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not os.environ.get("RUSHCUT_CACHE_DIR"):
        try:
            os.chmod(folder, 0o700)
        except OSError:
            pass


def _write_json_atomic(target: Path, payload: Any) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def content_hash(path: str | os.PathLike[str]) -> str:
    """SHA-256 of the file's bytes, memoized by (abspath, size, mtime_ns)."""
    real = os.path.abspath(os.fspath(path))
    st = os.stat(real)
    memo_key = hashlib.sha256(
        f"{real}\0{st.st_size}\0{st.st_mtime_ns}".encode("utf-8")
    ).hexdigest()
    memo = cache_root() / "hashes" / f"{memo_key}.json"
    try:
        data = json.loads(memo.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("sha256"), str):
            return str(data["sha256"])
    except (OSError, ValueError):
        pass
    digest = hashlib.sha256()
    with open(real, "rb") as fh:
        while True:
            block = fh.read(_CHUNK)
            if not block:
                break
            digest.update(block)
    value = digest.hexdigest()
    try:
        _ensure_private(memo.parent)
        _write_json_atomic(memo, {"sha256": value, "size": st.st_size})
    except OSError:
        pass
    return value


def cache_key(kind: str, media_hash: str, params: dict[str, Any] | None = None) -> str:
    blob = json.dumps(
        {"v": CACHE_VERSION, "kind": kind, "media": media_hash, "params": params or {}},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def cache_get(key: str) -> dict[str, Any] | None:
    target = analysis_cache_dir() / f"{key}.json"
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def cache_put(key: str, payload: dict[str, Any]) -> str | None:
    folder = analysis_cache_dir()
    try:
        _ensure_private(folder)
        target = folder / f"{key}.json"
        _write_json_atomic(target, payload)
        return str(target)
    except OSError:
        return None
