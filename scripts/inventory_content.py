#!/usr/bin/env python3
"""Baseline inventory for root-level Markdown content.

Scans root-level ``*.md`` files and produces a deterministic JSON report plus a
human-readable Markdown summary. The scanner is read-only with respect to the
content corpus: it never edits or removes source documents.

Usage:
    python scripts/inventory_content.py
    python scripts/inventory_content.py --root . --config config/inventory.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

URL_PATTERN = re.compile(r"""(?i)\b(?:https?://|www\.)[^\s<>"'\]）)]+""")
MD_LINK_PATTERN = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")
HEADING_PATTERN = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
TIMESTAMP_PATTERN = re.compile(r"更新时间[：:]\s*(\d{4})年(\d{2})月(\d{2})日")

# Zero-width / format characters inserted to break plain-text matching.
OBFUSCATION_CHARS = {"​", "‌", "‍", "﻿", "⁠"}
# Mathematical Alphanumeric Symbols (U+1D400..U+1D7FF) fold to ASCII under NFKC.
MATH_ALNUM_START, MATH_ALNUM_END = 0x1D400, 0x1D800


def load_config(config_path: Path | None) -> dict[str, Any]:
    """Load optional JSON configuration, falling back to defaults."""
    defaults: dict[str, Any] = {
        "include_pattern": "*.md",
        "max_file_bytes": 262144,
        "encoding": "utf-8",
    }
    if config_path is None or not config_path.is_file():
        return defaults
    raw = config_path.read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Config must be a JSON object: {config_path}")
    defaults.update(data)
    return defaults


def normalize_obfuscated(text: str) -> str:
    """Fold combining marks and mathematical alphanumerics into plain ASCII."""
    decomposed = unicodedata.normalize("NFKD", text)
    cleaned = "".join(ch for ch in decomposed if ch not in OBFUSCATION_CHARS)
    folded = unicodedata.normalize("NFKC", cleaned)
    return "".join(ch for ch in folded if ch not in OBFUSCATION_CHARS)


