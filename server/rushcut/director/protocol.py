"""Director Protocol: plan / refine / score plus capability discovery.

``EditDocument`` is the edit.json from :mod:`rushcut.edit.schema` — the only
contract between a director and the renderer. Vendor extensions live under
``x-<name>`` keys and must round-trip.
"""
from __future__ import annotations

from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

DIRECTOR_PROTOCOL = "rushcut.director/v1"

EditDocument = dict[str, Any]
DirectorContext = Mapping[str, Any]
Analysis = Mapping[str, Any]
ProfileMapping = Mapping[str, Any]
Feedback = Mapping[str, Any]
QualityScore = Mapping[str, Any]
RenderRef = Mapping[str, Any]


@runtime_checkable
class Director(Protocol):
    """Turns analysis + profile into an edit.json, then refines and scores it."""

    name: str

    def capabilities(self) -> Mapping[str, Any]:
        """Return outputs this director can plan, plus refine/score flags."""
        ...

    def plan(
        self,
        ctx: DirectorContext,
        analysis: Analysis,
        profile: ProfileMapping,
    ) -> EditDocument:
        """Build an edit.json from analysis and the edit profile."""
        ...

    def refine(
        self,
        ctx: DirectorContext,
        edit: EditDocument,
        feedback: Feedback,
    ) -> EditDocument:
        """Return a new edit.json version from free-text + structured feedback."""
        ...

    def score(
        self,
        ctx: DirectorContext,
        edit: EditDocument,
        renders: Sequence[RenderRef],
    ) -> QualityScore | None:
        """Optional 0-10 score with reasons. ``None`` skips the director gate."""
        ...
