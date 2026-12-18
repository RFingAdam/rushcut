"""Errors raised when a director cannot be loaded or fails a call."""
from __future__ import annotations


class DirectorError(RuntimeError):
    """Timeout, crash, invalid JSON/edit, or unknown director spec.

    ``stderr_log`` is the path of the run-dir log that captured the
    director process's stderr, when one exists.
    """

    def __init__(self, message: str, *, stderr_log: str | None = None):
        super().__init__(message)
        self.stderr_log = stderr_log
