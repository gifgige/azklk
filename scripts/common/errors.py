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


def format_error_hint(exc: OSError, path: Path | str | None = None) -> str:
    """Translate common OS errors into an actionable remediation hint."""
    target = f" '{path}'" if path is not None else ""
    if isinstance(exc, PermissionError) or exc.errno in (errno.EACCES, errno.EPERM):
        return (
            f"check write permissions for{target} (or the parent directory) "
            "and close any application holding the file open"
        )
    if exc.errno in (errno.ENOENT, errno.ENOTDIR):
        return f"verify that the parent directory of{target} exists"
    if exc.errno in (errno.EEXIST, errno.EISDIR):
        return f"remove or rename the conflicting path{target} and retry"
    if exc.errno == errno.ENOSPC:
        return "free disk space in the target volume and retry"
    if exc.errno in (errno.EAGAIN, errno.EBUSY, errno.ETXTBSY):
        return f"the target{target} is locked by another process; retry after it closes"
    return f"inspect the filesystem state for{target} and retry"
