"""Load a director from an entry point, ``python:pkg.mod:Class``, or ``exec:``."""
from __future__ import annotations

import importlib
import inspect
from importlib import metadata
from typing import Any, Iterable, Mapping

from .errors import DirectorError
from .exec import ExecDirector
from .normalize import as_caps, require_edit, unwrap_score
from .protocol import Director

ENTRY_POINT_GROUP = "rushcut.directors"
DEFAULT_PROVIDER = "basic"

# Directors that ship in this package. Used only when no installed entry point
# has the name (for example a source checkout on PYTHONPATH, not pip-installed).
BUILTIN_DIRECTORS = {
    "basic": "rushcut.directors.basic:BasicDirector",
    "hosted": "rushcut.directors.hosted:HostedDirector",
}


def iter_entry_points() -> Iterable[Any]:
    """Installed ``rushcut.directors`` entry points (overridable in tests)."""
    return metadata.entry_points(group=ENTRY_POINT_GROUP)


class BoundDirector:
    """Adapt a user class/instance to the Director protocol and dict I/O."""

    def __init__(self, inner: Any, *, name: str | None = None, spec: str | None = None) -> None:
        if inspect.isclass(inner):
            inner = inner()
        self._inner = inner
        self.spec = spec or f"python:{type(inner).__module__}:{type(inner).__name__}"
        self.name = str(name or getattr(inner, "name", None) or type(inner).__name__)
        self.stderr_log: str | None = getattr(inner, "stderr_log", None)

    def close(self) -> None:
        close = getattr(self._inner, "close", None)
        if callable(close):
            close()

    def __enter__(self) -> BoundDirector:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def capabilities(self) -> dict[str, Any]:
        caps = as_caps(self._inner.capabilities(), default_name=self.name)
        self.name = str(caps["name"])
        return caps

    def plan(self, ctx: Any, analysis: Any, profile: Any) -> dict[str, Any]:
        return require_edit(self._inner.plan(ctx, analysis, profile), method="plan")

    def refine(self, ctx: Any, edit: Any, feedback: Any) -> dict[str, Any]:
        return require_edit(self._inner.refine(ctx, edit, feedback), method="refine")

    def score(self, ctx: Any, edit: Any, renders: Any) -> dict[str, Any] | None:
        return unwrap_score(self._inner.score(ctx, edit, renders))


def _load_attr(target: str) -> Any:
    if ":" not in target:
        raise DirectorError(
            f"python: spec must be pkg.mod:Class, got {target!r}"
        )
    module_name, _, attr = target.rpartition(":")
    if not module_name or not attr:
        raise DirectorError(f"python: spec must be pkg.mod:Class, got {target!r}")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise DirectorError(f"could not import director {module_name!r}: {exc}") from exc
    try:
        obj = module
        for part in attr.split("."):
            obj = getattr(obj, part)
    except AttributeError as exc:
        raise DirectorError(f"{module_name}:{attr} not found") from exc
    return obj


def _from_entry_point(name: str) -> BoundDirector:
    for ep in iter_entry_points():
        if getattr(ep, "name", None) == name:
            try:
                loaded = ep.load()
            except Exception as exc:
                raise DirectorError(f"entry point {name!r} failed to load: {exc}") from exc
            return BoundDirector(loaded, name=name, spec=f"entry-point:{name}")
    builtin = BUILTIN_DIRECTORS.get(name)
    if builtin is not None:
        return BoundDirector(_load_attr(builtin), name=name, spec=f"builtin:{name}")
    raise DirectorError(f"unknown director {name!r}")


def load_director(
    spec: str | Director | type,
    *,
    run_dir: str | None = None,
    timeout_s: float | None = None,
) -> BoundDirector | ExecDirector:
    """Resolve a director spec.

    * ``python:pkg.mod:Class`` — import and instantiate
    * ``exec:<command>`` — JSON-RPC 2.0 over stdio
    * an installed ``rushcut.directors`` entry-point name
    * an in-process Director instance or class
    """
    if not isinstance(spec, str):
        return BoundDirector(spec)
    text = spec.strip()
    if not text:
        raise DirectorError("director spec is empty")
    lowered = text.lower()
    if lowered.startswith("python:"):
        return BoundDirector(_load_attr(text[7:]), spec=text)
    if lowered.startswith("exec:"):
        return ExecDirector(text[5:], run_dir=run_dir, timeout_s=timeout_s)
    return _from_entry_point(text)


def director_spec_from_profile(profile: Mapping[str, Any] | Any | None) -> str:
    """The director name a profile selects with ``director: {provider: <name>}``.

    No ``director`` block (or no ``provider``) means ``basic``. Only installed
    director names are accepted here: a shared profile file must not be able to
    run ``python:`` or ``exec:`` code, so pass those specs to ``load_director``.
    """
    if profile is None:
        return DEFAULT_PROVIDER
    if hasattr(profile, "model_dump"):
        profile = profile.model_dump(by_alias=True)
    if not isinstance(profile, Mapping):
        raise DirectorError("profile must be a mapping")
    block = profile.get("director")
    if block is None:
        return DEFAULT_PROVIDER
    if isinstance(block, str):
        provider: Any = block
    elif isinstance(block, Mapping):
        provider = block.get("provider")
    else:
        raise DirectorError("director: must be a mapping like {provider: basic}")
    if provider is None:
        return DEFAULT_PROVIDER
    if not isinstance(provider, str):
        raise DirectorError("director.provider must be a string")
    name = provider.strip()
    if not name:
        return DEFAULT_PROVIDER
    if ":" in name:
        raise DirectorError(
            "director.provider must be an installed director name (basic, hosted, ...); "
            "pass python:/exec: specs to load_director instead"
        )
    return name


def load_profile_director(
    profile: Mapping[str, Any] | Any | None,
    *,
    run_dir: str | None = None,
    timeout_s: float | None = None,
) -> BoundDirector | ExecDirector:
    """Load the director a profile selects (``director.provider``, default ``basic``)."""
    return load_director(director_spec_from_profile(profile), run_dir=run_dir, timeout_s=timeout_s)


def list_directors(*, timeout_s: float | None = None) -> list[dict[str, Any]]:
    """Installed entry-point directors and their capabilities."""
    rows: list[dict[str, Any]] = []
    for ep in iter_entry_points():
        name = str(getattr(ep, "name", "") or "")
        value = str(getattr(ep, "value", "") or "")
        row: dict[str, Any] = {
            "name": name,
            "source": "entry-point",
            "group": ENTRY_POINT_GROUP,
            "value": value,
        }
        director: BoundDirector | ExecDirector | None = None
        try:
            loaded = ep.load()
            director = BoundDirector(loaded, name=name, spec=f"entry-point:{name}")
            caps = director.capabilities()
            row.update(caps)
            row["ok"] = True
        except Exception as exc:
            row["ok"] = False
            row["error"] = str(exc)
            row.setdefault("outputs", [])
            row.setdefault("can_refine", False)
            row.setdefault("can_score", False)
        finally:
            if director is not None:
                director.close()
        rows.append(row)
    return rows
