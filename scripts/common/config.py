"""Shared JSON configuration loading with defaults and validation."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .errors import ToolError, format_error_hint


class ConfigError(ToolError):
    """Configuration file is missing, malformed, or invalid."""

    code = "config_error"


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into a copy of ``base`` (dicts merge)."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_json_config(
    config_path: Path | None,
    defaults: dict[str, Any] | None = None,
    *,
    required: bool = False,
    label: str = "config",
) -> dict[str, Any]:
    """Load a JSON object config merged over ``defaults``.

    Raises ``ConfigError`` with a clear hint for unreadable files, invalid
    encodings, malformed JSON, or non-object roots. When ``config_path`` is
    ``None`` or missing and ``required`` is false, only ``defaults`` are returned.
    """
    merged = copy.deepcopy(defaults or {})
    if config_path is None:
        if required:
            raise ConfigError(f"Missing {label} path", hint="pass --config with a JSON file")
        return merged
    path = Path(config_path)
    if not path.is_file():
        if required:
            raise ConfigError(
                f"{label.capitalize()} file not found: {path}",
                hint="create the config file or pass an explicit --config path",
            )
        return merged
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        cls = ConfigError
        hint = format_error_hint(exc, path) if isinstance(exc, OSError) else "save the file as UTF-8"
        raise cls(f"Cannot read {label} {path}: {exc}", hint=hint) from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"Invalid JSON in {label} {path}: {exc}",
            hint=f"fix the JSON syntax at line {exc.lineno}, column {exc.colno}",
        ) from exc
    if not isinstance(data, dict):
        raise ConfigError(
            f"{label.capitalize()} must be a JSON object: {path}",
            hint="wrap the configuration in { ... }",
        )
    return deep_merge(merged, data)
