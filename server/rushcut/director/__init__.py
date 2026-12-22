"""Pluggable director interface.

A director turns analysis + an edit profile into ``edit.json``, refines that
document from feedback, and optionally scores renders. Rushcut discovers
directors via the ``rushcut.directors`` entry-point group, a
``python:pkg.mod:Class`` spec, or ``exec:<command>`` (JSON-RPC 2.0 over stdio).

See ``docs/DIRECTORS.md``.
"""
from __future__ import annotations

from .discover import (
    BoundDirector,
    ENTRY_POINT_GROUP,
    director_spec_from_profile,
    list_directors,
    load_director,
    load_profile_director,
)
from .errors import DirectorError
from .exec import ExecDirector
from .protocol import (
    DIRECTOR_PROTOCOL,
    Analysis,
    Director,
    DirectorContext,
    EditDocument,
    Feedback,
    QualityScore,
)
from .schemas import (
    analysis_schema,
    capabilities_schema,
    feedback_schema,
    quality_score_schema,
    validate_feedback,
)

__all__ = [
    "DIRECTOR_PROTOCOL",
    "ENTRY_POINT_GROUP",
    "Analysis",
    "BoundDirector",
    "Director",
    "DirectorContext",
    "DirectorError",
    "EditDocument",
    "ExecDirector",
    "Feedback",
    "QualityScore",
    "analysis_schema",
    "capabilities_schema",
    "director_spec_from_profile",
    "feedback_schema",
    "list_directors",
    "load_director",
    "load_profile_director",
    "quality_score_schema",
    "validate_feedback",
]
