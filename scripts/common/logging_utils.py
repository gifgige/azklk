"""Shared logging for corpus scripts (deterministic, stderr-based)."""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from .errors import ToolError


class LogLevel:
    DEBUG = 10
    INFO = 20
    WARNING = 30
    ERROR = 40
    QUIET = 100

    NAMES = {10: "DEBUG", 20: "INFO", 30: "WARNING", 40: "ERROR"}


class Logger:
    """Small dependency-free logger with level filtering and structured hints."""

