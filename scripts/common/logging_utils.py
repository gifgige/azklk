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

    def __init__(self, name: str, level: int = LogLevel.INFO, *, stream=None):
        self.name = name
        self.level = level
        self.stream = stream if stream is not None else sys.stderr

    def log(self, level: int, message: str, *, hint: str | None = None) -> None:
        if level < self.level:
            return
        label = LogLevel.NAMES.get(level, "INFO")
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        suffix = f" | Fix: {hint}" if hint else ""
        self.stream.write(f"[{stamp}] {label} {self.name}: {message}{suffix}\n")
        self.stream.flush()

    def debug(self, message: str) -> None:
        self.log(LogLevel.DEBUG, message)

    def info(self, message: str) -> None:
        self.log(LogLevel.INFO, message)

    def warning(self, message: str, *, hint: str | None = None) -> None:
        self.log(LogLevel.WARNING, message, hint=hint)

    def error(self, message: str, *, hint: str | None = None) -> None:
        self.log(LogLevel.ERROR, message, hint=hint)

    def exception(self, exc: BaseException) -> None:
        if isinstance(exc, ToolError):
            self.log(LogLevel.ERROR, exc.format(verbose=True), hint=exc.hint)
        else:
            self.log(LogLevel.ERROR, f"{type(exc).__name__}: {exc}")


def get_logger(name: str, level: int = LogLevel.INFO, *, stream=None) -> Logger:
    """Return a configured logger for a script or module."""
    return Logger(name, level=level, stream=stream)
