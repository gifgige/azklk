"""Atomic output primitives: stage in a temporary directory, then replace.

Writes never touch a final destination directly. ``StagedWrites`` collects all
outputs in a unique sibling temporary directory, verifies them, and only then
promotes them via ``os.replace``. On any failure the entire staging directory is
removed and already-promoted files from the same transaction are rolled back to
their previous contents (or deleted if they did not exist before).
"""

from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

from .errors import ToolError, format_error_hint


class AtomicWriteError(ToolError):
    """A staging, verification, or promotion step failed."""

    code = "atomic_write_error"


class PermissionDeniedError(AtomicWriteError):
    """The process lacks permission to create or replace an output."""

    code = "permission_denied"


class TempConflictError(AtomicWriteError):
    """A temporary staging path collided with an existing filesystem entry."""

    code = "temp_conflict"


def ensure_parent_dir(path: Path) -> None:
    """Create the parent directory of ``path`` with a clear error on failure."""
    parent = path.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        cls = PermissionDeniedError if isinstance(exc, PermissionError) else AtomicWriteError
        raise cls(
            f"Cannot create output directory {parent}: {exc}",
            hint=format_error_hint(exc, parent),
        ) from exc


def _create_stage_dir(base: Path, label: str) -> Path:
    """Create an exclusive temporary directory next to ``base``."""
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        cls = PermissionDeniedError if isinstance(exc, PermissionError) else AtomicWriteError
        raise cls(
            f"Cannot create staging parent {base}: {exc}",
            hint=format_error_hint(exc, base),
        ) from exc
    for _ in range(8):
        candidate = base / f".{label}.tmp-{os.getpid()}-{uuid.uuid4().hex[:10]}"
        try:
            candidate.mkdir(mode=0o700, exist_ok=False)
            return candidate
        except FileExistsError:
            continue
        except OSError as exc:
            cls = PermissionDeniedError if isinstance(exc, PermissionError) else TempConflictError
            raise cls(
                f"Cannot create temporary directory {candidate}: {exc}",
                hint=format_error_hint(exc, candidate),
            ) from exc
    raise TempConflictError(
        f"Cannot allocate a unique temporary directory under {base}",
        hint="remove stale .*.tmp-* directories under the output folder and retry",
    )
