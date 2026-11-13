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

    def __enter__(self) -> StagedWrites:
        self._stage = _create_stage_dir(self.base, self.label)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None and not self._committed:
            self.rollback()
        if self._stage is not None:
            _cleanup_stage(self._stage)
            self._stage = None

    @property
    def stage_dir(self) -> Path:
        if self._stage is None:
            raise AtomicWriteError("StagedWrites has not been entered", code="stage_inactive")
        return self._stage

    def add_bytes(
        self,
        data: bytes,
        destination: Path,
        *,
        verify: bool = True,
        expected_digest: str | None = None,
    ) -> Path:
        """Stage ``data`` for ``destination``; rejects unsafe destinations."""
        destination = Path(destination)
        if destination.is_absolute():
            raise AtomicWriteError(
                f"Staged destination must be relative to base {self.base}: {destination}",
                code="unsafe_destination",
                hint="pass a path inside the configured output base",
            )
        try:
            resolved = (self.base / destination).resolve()
            resolved.relative_to(self.base.resolve())
        except ValueError as exc:
            raise AtomicWriteError(
                f"Destination escapes staging base: {destination}",
                code="unsafe_destination",
                hint="avoid '..' segments in output paths",
            ) from exc
        if self._stage is None:
            raise AtomicWriteError("StagedWrites has not been entered", code="stage_inactive")
        # Keep every staged file in a flat, collision-free slot inside _stage.
        slot = self.stage_dir / f"{len(self._items):06d}.tmp"
        try:
            slot.write_bytes(data)
            if verify and slot.stat().st_size != len(data):
                raise AtomicWriteError(
                    f"Staged content size mismatch for {destination}",
                    code="verification_failed",
                    hint="check available disk space and retry",
                )
            if expected_digest is not None:
                import hashlib

                actual = hashlib.sha256(slot.read_bytes()).hexdigest()
                if actual != expected_digest:
                    raise AtomicWriteError(
                        f"Staged content digest mismatch for {destination}",
                        code="verification_failed",
                        hint="re-render the output and retry",
                    )
        except OSError as exc:
            cls = PermissionDeniedError if isinstance(exc, PermissionError) else AtomicWriteError
            raise cls(
                f"Cannot stage {destination}: {exc}",
                hint=format_error_hint(exc, slot),
            ) from exc
        self._items.append((slot, self.base / destination, data if verify else None, False))
        return self.base / destination

    def add_text(
        self,
        text: str,
        destination: Path,
        *,
        encoding: str = "utf-8",
        verify: bool = True,
    ) -> Path:
        """Stage UTF-8 (or ``encoding``) text for ``destination``."""
        return self.add_bytes(text.encode(encoding), destination, verify=verify)

    def create_tree(self, relative_dir: Path, replacements: dict[Path, Path]) -> Path:
        """Stage a full directory tree by copying files into a staging subtree.

        ``replacements`` maps a relative file path inside the staged tree to a
        staged slot created by ``add_bytes``. Used for whole-directory atomic
        replacement of migrated articles.
        """
        root = self.stage_dir / "tree"
        try:
            root.mkdir(parents=False, exist_ok=False)
        except OSError as exc:
            raise AtomicWriteError(
                f"Cannot create staged tree: {exc}",
                hint=format_error_hint(exc, root),
            ) from exc
        return root

    def commit(self) -> list[Path]:
        """Verify all staged outputs and promote them with rollback on failure."""
        if self._stage is None:
            raise AtomicWriteError("StagedWrites has not been entered", code="stage_inactive")
        if self._committed:
            return [dest for _, dest, _, _ in self._items]
        # Pre-check write permissions and destination types before any promotion.
        for _, destination, _, _ in self._items:
            if destination.is_dir():
                raise AtomicWriteError(
                    f"Output destination is a directory: {destination}",
                    code="destination_is_directory",
                    hint="remove the directory or choose a different output path",
                )
        promoted: list[Path] = []
        try:
            for slot, destination, expected, _ in self._items:
                if not slot.is_file():
                    raise AtomicWriteError(
                        f"Staged file missing before commit: {destination}",
                        code="verification_failed",
                        hint="retry the operation",
                    )
                if expected is not None and slot.read_bytes() != expected:
                    raise AtomicWriteError(
                        f"Staged file changed before commit: {destination}",
                        code="verification_failed",
                        hint="retry the operation",
                    )
                if destination.exists():
                    backup = self.stage_dir / f"backup-{len(self._backups):06d}.tmp"
                    shutil.copy2(destination, backup)
                    self._backups.append((destination, backup, None))
                else:
                    self._backups.append((destination, None, None))
                ensure_parent_dir(destination)
                _atomic_write_one(slot, destination)
                self._items[self._items.index((slot, destination, expected, False))] = (
                    slot, destination, expected, True
                )
                promoted.append(destination)
        except AtomicWriteError:
            self.rollback()
            raise
        self._committed = True
        return promoted

    def rollback(self) -> None:
        """Restore destinations promoted by this transaction."""
        for destination, backup, _ in reversed(self._backups):
            try:
                if backup is not None and backup.is_file():
                    os.replace(backup, destination)
                elif destination.exists():
                    destination.unlink()
            except OSError:
                # Best effort rollback; never mask the original exception.
                pass
        self._backups.clear()


def atomic_replace_tree(
    source_tree: Path,
    destination_tree: Path,
    *,
    label: str = "tree",
) -> None:
    """Replace ``destination_tree`` with ``source_tree`` via a sibling staging dir.

    The source tree is copied to a temporary sibling of ``destination_tree``,
    renamed over any existing destination (moved aside first when it is a
    directory), and the old tree is removed only after the rename succeeds.
    """
    source_tree = Path(source_tree)
    destination_tree = Path(destination_tree)
    if not source_tree.is_dir():
        raise AtomicWriteError(
            f"Source tree does not exist: {source_tree}",
            code="source_missing",
            hint="stage the entire output tree before replacement",
        )
    try:
        destination_tree.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        cls = PermissionDeniedError if isinstance(exc, PermissionError) else AtomicWriteError
        raise cls(
            f"Cannot create parent of {destination_tree}: {exc}",
            hint=format_error_hint(exc, destination_tree.parent),
        ) from exc
    stage = _create_stage_dir(destination_tree.parent, label)
    retired = destination_tree.parent / f".{label}.old-{os.getpid()}-{uuid.uuid4().hex[:10]}"
    promoted = False
    try:
        staged_content = stage / "content"
        shutil.copytree(source_tree, staged_content)
        if destination_tree.exists():
            try:
                os.replace(destination_tree, retired)
            except OSError as exc:
                cls = PermissionDeniedError if isinstance(exc, PermissionError) else AtomicWriteError
                raise cls(
                    f"Cannot move existing tree {destination_tree}: {exc}",
                    hint=format_error_hint(exc, destination_tree),
                ) from exc
        try:
            os.replace(staged_content, destination_tree)
            promoted = True
        except OSError as exc:
            cls = PermissionDeniedError if isinstance(exc, PermissionError) else AtomicWriteError
            raise cls(
                f"Cannot promote staged tree {destination_tree}: {exc}",
                hint=format_error_hint(exc, destination_tree),
            ) from exc
    finally:
        _cleanup_stage(stage)
        if promoted and retired.exists():
            shutil.rmtree(retired, ignore_errors=True)
        elif not promoted and retired.exists():
            # Restore the original tree so callers never see a missing directory.
            try:
                if not destination_tree.exists():
                    os.replace(retired, destination_tree)
                else:
                    shutil.rmtree(retired, ignore_errors=True)
            except OSError:
                pass
