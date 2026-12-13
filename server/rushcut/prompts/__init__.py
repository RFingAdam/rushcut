"""Public, editable prompt templates for the basic director."""
from __future__ import annotations

from importlib import resources


def load_prompt(name: str) -> str:
    """Return a packaged markdown template (``basic_plan.md``, ``basic_refine.md``)."""
    return resources.files("rushcut.prompts").joinpath(name).read_text(encoding="utf-8")
