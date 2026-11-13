"""Common error types and consistent user-facing error formatting."""

from __future__ import annotations

import errno
from pathlib import Path


class ToolError(Exception):
    """Base class for recoverable corpus-tool errors.
