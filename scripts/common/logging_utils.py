"""Shared logging for corpus scripts (deterministic, stderr-based)."""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from .errors import ToolError


