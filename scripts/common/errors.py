"""Common error types and consistent user-facing error formatting."""

from __future__ import annotations

import errno
from pathlib import Path


class ToolError(Exception):
    """Base class for recoverable corpus-tool errors.

    Subclasses may set ``exit_code`` and ``code`` to expose a stable machine
    readable label and a scriptable process status.
    """

    code: str = "tool_error"
    exit_code: int = 1

    def __init__(self, message: str, *, code: str | None = None, hint: str | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code
        self.hint = hint

    def format(self, *, verbose: bool = False) -> str:
        """Render a single-line diagnostic with an actionable fix hint."""
        suffix = f" | Fix: {self.hint}" if self.hint else ""
        return f"{self.code}: {self}{suffix}"


