"""Shared JSON configuration loading with defaults and validation."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .errors import ToolError, format_error_hint


class ConfigError(ToolError):
    """Configuration file is missing, malformed, or invalid."""
