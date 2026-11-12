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
