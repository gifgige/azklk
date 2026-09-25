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


def extract_links(text: str) -> list[str]:
    """Collect unique external URLs from raw text and Markdown link targets."""
    found: set[str] = set()
    for match in URL_PATTERN.finditer(text):
        found.add(match.group(0).rstrip(".,;:!?"))
    for _, target in MD_LINK_PATTERN.findall(text):
        target = target.strip()
        if target.startswith(("http://", "https://", "www.")):
            found.add(target.rstrip(".,;:!?"))
    return sorted(found)


def decode_bytes(raw: bytes, encoding: str) -> tuple[str, list[str]]:
    """Decode file bytes while recording encoding anomalies."""
    issues: list[str] = []
    if raw.startswith(b"\xef\xbb\xbf"):
        issues.append("utf8_bom")
    try:
        text = raw.decode(encoding)
    except UnicodeDecodeError as exc:
        issues.append(f"decode_error:{exc.reason}")
        text = raw.decode(encoding, errors="replace")
    if "\r\n" in text:
        issues.append("crlf_line_endings")
    if "\ufffd" in text:
        issues.append("replacement_char")
    obfuscated = normalize_obfuscated(text)
    if obfuscated != unicodedata.normalize("NFKC", text):
        issues.append("obfuscated_characters")
    return text, sorted(set(issues))


def extract_headings(text: str) -> list[str]:
    """Extract Markdown ATX headings, ignoring code-fence contents."""
    headings: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = HEADING_PATTERN.match(line)
        if match:
            headings.append(match.group(2).strip())
    return headings


def parse_filename(name: str) -> dict[str, str]:
    """Split conventional ``<prefix><title>--<source>.md`` filenames."""
    stem = name[:-3] if name.endswith(".md") else name
    if "--" in stem:
        title, source = stem.rsplit("--", 1)
    else:
        title, source = stem, ""
    return {"title": title.strip(), "source": source.strip()}


@dataclass(frozen=True)
class FileRecord:
    name: str
    size_bytes: int
    sha256: str
    line_count: int
    title: str
    source: str
    headings: list[str]
    encoding_issues: list[str]
    links: list[str]
    normalized_links: list[str]
    update_timestamp: str | None
    content_hash: str
