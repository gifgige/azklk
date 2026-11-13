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


def _cleanup_stage(stage: Path) -> None:
    try:
        shutil.rmtree(stage)
    except OSError:
        # Best effort: staging files are disposable and never exposed as outputs.
        pass


def _atomic_write_one(staged_file: Path, destination: Path) -> None:
    """Promote a single staged file, preserving mode when destination exists."""
    try:
        previous_mode = destination.stat().st_mode & 0o777 if destination.exists() else None
        os.replace(staged_file, destination)
        if previous_mode is not None:
            try:
                os.chmod(destination, previous_mode)
            except OSError:
                pass
    except OSError as exc:
        cls = PermissionDeniedError if isinstance(exc, PermissionError) else AtomicWriteError
        raise cls(
            f"Cannot replace {destination}: {exc}",
            hint=format_error_hint(exc, destination),
        ) from exc


def atomic_write_bytes(
    destination: Path,
    data: bytes,
    *,
    label: str = "write",
    verify: bool = True,
) -> Path:
    """Write ``data`` to ``destination`` via a sibling temporary directory."""
    with StagedWrites(destination.parent, label=label) as batch:
        batch.add_bytes(data, destination, verify=verify)
    return destination


def atomic_write_text(
    destination: Path,
    text: str,
    *,
    encoding: str = "utf-8",
    newline: str | None = None,
    label: str = "write",
    verify: bool = True,
) -> Path:
    """Write ``text`` to ``destination`` atomically with explicit encoding."""
    data = text.encode(encoding)
    return atomic_write_bytes(destination, data, label=label, verify=verify)


class StagedWrites:
    """Transaction context manager for multi-file atomic output.

    All files are staged in one private temporary directory rooted at ``base``.
    ``commit()`` verifies staged sizes (and optional digests), then promotes each
    file with ``os.replace``. If promotion fails mid-way, previously promoted
    destinations are restored from a backup copy and any in-flight temporary
    directory is removed.
    """

    def __init__(self, base: Path, *, label: str = "output"):
        self.base = Path(base)
        self.label = label
        self._stage: Path | None = None
        self._items: list[tuple[Path, Path, bytes | None, bool]] = []
        self._trees: list[tuple[Path, Path]] = []
        self._backups: list[tuple[Path, Path | None]] = []
        self._retired: list[Path] = []
        self._committed = False

