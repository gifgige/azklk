"""Shared parsing, configuration, logging, and atomic IO for corpus scripts.

Every script in ``scripts/`` imports from this package instead of duplicating
front-matter/filename parsing, JSON config loading, or file writes. All output
is staged in a sibling temporary directory and promoted with ``os.replace`` so
readers never observe half-written artifacts.
"""

from __future__ import annotations

from .atomic import (
    AtomicWriteError,
    PermissionDeniedError,
    StagedWrites,
    TempConflictError,
    atomic_replace_tree,
    atomic_write_bytes,
    atomic_write_text,
    ensure_parent_dir,
)
from .config import ConfigError, deep_merge, load_json_config
from .errors import ToolError, format_error_hint
from .logging_utils import LogLevel, Logger, get_logger
from .parsing import (
    CHANNEL_KEYWORDS,
    DATE_FORMATS,
    DEFAULT_CHANNEL,
    FRONT_MATTER_PATTERN,
    LIST_SPLIT_PATTERN,
    SLUG_PATTERN,
    TIMESTAMP_PATTERN,
    YAML_KEY_PATTERN,
    YAML_RESERVED,
    YEAR_FILENAME_PATTERN,
    infer_channel,
    parse_date,
    parse_filename,
    parse_published_at,
    parse_scalar,
    slugify,
    split_front_matter,
    yaml_scalar,
)

__all__ = [
    "AtomicWriteError",
    "CHANNEL_KEYWORDS",
    "ConfigError",
    "DATE_FORMATS",
    "DEFAULT_CHANNEL",
    "FRONT_MATTER_PATTERN",
    "LIST_SPLIT_PATTERN",
    "LogLevel",
    "Logger",
    "PermissionDeniedError",
    "SLUG_PATTERN",
    "StagedWrites",
    "TempConflictError",
    "TIMESTAMP_PATTERN",
    "ToolError",
    "YAML_KEY_PATTERN",
    "YAML_RESERVED",
    "YEAR_FILENAME_PATTERN",
    "atomic_replace_tree",
    "atomic_write_bytes",
    "atomic_write_text",
    "deep_merge",
    "ensure_parent_dir",
    "format_error_hint",
    "get_logger",
    "infer_channel",
    "load_json_config",
    "parse_date",
    "parse_filename",
    "parse_published_at",
    "parse_scalar",
    "slugify",
    "split_front_matter",
    "yaml_scalar",
]
