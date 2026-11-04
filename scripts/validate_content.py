#!/usr/bin/env python3
"""Validator for Markdown content and paths.

Checks empty files, front matter schema, path traversal, overlong titles,
unknown tags, duplicate titles, invalid dates, broken/obfuscated links, and
encoding anomalies. Every finding carries a stable error code, file, field,
line number, human-readable message, and a concrete fix suggestion.

Usage:
    python scripts/validate_content.py --root content
    python scripts/validate_content.py --root . --profile legacy
    python scripts/validate_content.py --path content/guide.md --format json
    python scripts/validate_content.py --root content --json-out docs/generated/validation.json

Exit statuses are grouped by error category (see docs/error-codes.md).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = REPO_ROOT / "config" / "content_rules.json"

# Zero-width / combining characters used to obfuscate legacy URLs.
OBFUSCATION_CHARS = {"\u200b", "\u200c", "\u200d", "\ufeff", "\u2060"}
URL_PATTERN = re.compile(r"""(?i)\b(?:https?://|www\.)[^\s<>"'\]）)]+""")
MD_LINK_PATTERN = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")
REF_DEF_PATTERN = re.compile(r"^\s{0,3}\[([^\]]+)\]:\s*(\S+)\s*$")
REF_USE_PATTERN = re.compile(r"(?<!\!)\[([^\]]+)\]\[([^\]]*)\]")
HEADING_PATTERN = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
FRONTMATTER_DELIM = "---"
INLINE_DATE_PATTERN = re.compile(r"更新时间[：:]\s*(\d{4})年(\d{1,2})月(\d{1,2})日")
UNSAFE_FILENAME_CHARS = set('<>:"|?*\\')

# Stable error codes grouped by exit status.
EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_EMPTY = 3
EXIT_SCHEMA = 4
EXIT_PATH = 5
EXIT_LINK = 6
EXIT_ENCODING = 7
EXIT_DUPLICATE = 8

ERROR_CATEGORIES: dict[str, int] = {
    "E_CONFIG_ERROR": EXIT_CONFIG,
    "E_EMPTY_FILE": EXIT_EMPTY,
    "E_FILE_TOO_LARGE": EXIT_SCHEMA,
    "E_FRONTMATTER_SYNTAX": EXIT_SCHEMA,
    "E_FRONTMATTER_TYPE": EXIT_SCHEMA,
    "E_REQUIRED_FIELD": EXIT_SCHEMA,
    "E_TITLE_TOO_LONG": EXIT_SCHEMA,
    "E_UNKNOWN_TAG": EXIT_SCHEMA,
    "E_INVALID_DATE": EXIT_SCHEMA,
    "E_FUTURE_DATE": EXIT_SCHEMA,
    "E_PATH_TRAVERSAL": EXIT_PATH,
    "E_INVALID_FILENAME": EXIT_PATH,
    "E_BROKEN_LINK": EXIT_LINK,
    "E_INVALID_LINK": EXIT_LINK,
    "E_OBFUSCATED_LINK": EXIT_LINK,
    "E_ENCODING_DECODE": EXIT_ENCODING,
    "E_ENCODING_NUL": EXIT_ENCODING,
    "E_UTF8_BOM": EXIT_ENCODING,
    "E_LINE_ENDINGS": EXIT_ENCODING,
    "E_OBFUSCATED_TEXT": EXIT_ENCODING,
    "E_REPLACEMENT_CHAR": EXIT_ENCODING,
    "E_DUPLICATE_TITLE": EXIT_DUPLICATE,
}


@dataclass(frozen=True)
class ValidationError:
    """A single structured validation finding."""

    code: str
    file: str
    field: str
    line: int
    message: str
    suggestion: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def format(self) -> str:
        return (
            f"[{self.code}] {self.file}:{self.line} ({self.field}): "
            f"{self.message} | Fix: {self.suggestion}"
        )


class ConfigError(Exception):
    """Raised when configuration or CLI inputs are invalid."""


class FrontMatterError(Exception):
    """Raised when front matter cannot be parsed.

    Attributes:
        line: 1-based line number in the file.
        reason: Short machine-readable reason.
        detail: Human-readable explanation.
    """

    def __init__(self, line: int, reason: str, detail: str):
        super().__init__(detail)
        self.line = line
        self.reason = reason
        self.detail = detail


def load_config(config_path: Path | None, profile: str = "strict") -> dict[str, Any]:
    """Load JSON rules, apply a profile overlay, and validate config shape."""
    path = config_path if config_path is not None else DEFAULT_CONFIG
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Cannot read config {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"Config must be a JSON object: {path}")

    profiles = data.get("profiles", {})
    if not isinstance(profiles, dict):
        raise ConfigError("Config 'profiles' must be an object")
    if profile not in ("strict", "legacy") and profile not in profiles:
        raise ConfigError(f"Unknown profile: {profile}")

    base = {k: v for k, v in data.items() if k != "profiles"}
    overlay = profiles.get(profile, {})
    if not isinstance(overlay, dict):
        raise ConfigError(f"Profile '{profile}' must be an object")
    merged = {**base, **overlay}
    if isinstance(base.get("link"), dict) and isinstance(overlay.get("link"), dict):
        merged["link"] = {**base["link"], **overlay["link"]}

    for key in ("encoding", "date_format"):
        if not isinstance(merged.get(key), str) or not merged[key]:
            raise ConfigError(f"Config '{key}' must be a non-empty string")
    for key in ("max_file_bytes", "max_title_chars"):
        if not isinstance(merged.get(key), int) or isinstance(merged[key], bool) or merged[key] < 1:
            raise ConfigError(f"Config '{key}' must be a positive integer")
    if not isinstance(merged.get("allowed_tags"), list) or not all(
        isinstance(t, str) for t in merged["allowed_tags"]
    ):
        raise ConfigError("Config 'allowed_tags' must be a list of strings")
    if merged.get("required_front_matter") is not None and not isinstance(
        merged["required_front_matter"], list
    ):
        raise ConfigError("Config 'required_front_matter' must be a list")
    link_cfg = merged.get("link", {})
    if not isinstance(link_cfg, dict):
        raise ConfigError("Config 'link' must be an object")
    if link_cfg.get("allowed_schemes") is not None and not isinstance(
        link_cfg["allowed_schemes"], list
    ):
        raise ConfigError("Config 'link.allowed_schemes' must be a list or null")
    if link_cfg.get("allowed_hosts") is not None and not isinstance(
        link_cfg["allowed_hosts"], list
    ):
        raise ConfigError("Config 'link.allowed_hosts' must be a list or null")
    return merged


def normalize_obfuscated(text: str) -> str:
    """Fold combining marks and zero-width characters into plain text."""
    decomposed = unicodedata.normalize("NFKD", text)
    cleaned = "".join(ch for ch in decomposed if ch not in OBFUSCATION_CHARS)
    folded = unicodedata.normalize("NFKC", cleaned)
    return "".join(ch for ch in folded if ch not in OBFUSCATION_CHARS)


def has_obfuscation(text: str) -> bool:
    """Return True when text carries zero-width or combining obfuscation marks."""
    return normalize_obfuscated(text) != unicodedata.normalize("NFKC", text)


def parse_filename(name: str) -> str:
    """Extract the title portion of a conventional ``<title>--<source>.md`` name."""
    stem = name[:-3] if name.endswith(".md") else name
    title, _ = stem.rsplit("--", 1) if "--" in stem else (stem, "")
    return title.strip()


def line_of(text: str, index: int) -> int:
    """Convert a 0-based string offset into a 1-based line number."""
    return text.count("\n", 0, index) + 1


def decode_content(raw: bytes, encoding: str) -> tuple[str, list[tuple[str, int, str]]]:
    """Decode raw bytes and return (text, encoding anomalies)."""
    anomalies: list[tuple[str, int, str]] = []
    if raw.startswith(b"\xef\xbb\xbf"):
        anomalies.append(("E_UTF8_BOM", 1, "File starts with a UTF-8 BOM"))
    if b"\r\n" in raw:
        crlf_pos = raw.find(b"\r\n")
        anomalies.append((
            "E_LINE_ENDINGS",
            raw.count(b"\n", 0, crlf_pos) + 1,
            "File uses CRLF line endings",
        ))
    try:
        text = raw.decode(encoding)
    except UnicodeDecodeError as exc:
        anomalies.append((
            "E_ENCODING_DECODE",
            line_of(raw[:exc.start].decode(encoding, errors="replace"), 0),
            f"Cannot decode as {encoding}: {exc.reason} at byte {exc.start}",
        ))
        text = raw.decode(encoding, errors="replace")
    if "\x00" in text:
        anomalies.append((
            "E_ENCODING_NUL",
            line_of(text, text.find("\x00")),
            "File contains NUL byte",
        ))
    if "\ufffd" in text:
        anomalies.append((
            "E_REPLACEMENT_CHAR",
            line_of(text, text.find("\ufffd")),
            "Decoded text contains U+FFFD replacement character",
        ))
    return text, anomalies


def parse_front_matter(text: str) -> tuple[dict[str, Any], dict[str, int], int]:
    """Parse a restricted YAML front matter subset.

    Returns ``(metadata, field_lines, body_start_line)``. ``body_start_line``
    is the 1-based line where the Markdown body begins.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != FRONTMATTER_DELIM:
        raise FrontMatterError(1, "missing_delimiter", "Front matter must start with '---' on line 1")
    end = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == FRONTMATTER_DELIM:
            end = idx
            break
    if end is None:
        raise FrontMatterError(len(lines), "unclosed_delimiter", "Front matter is missing a closing '---' delimiter")
    if end == 1:
        raise FrontMatterError(2, "empty_block", "Front matter block is empty")

    metadata: dict[str, Any] = {}
    field_lines: dict[str, int] = {}
    tag_item_lines: dict[str, int] = {}
    current_list_key: str | None = None
    idx = 1
    while idx < end:
        raw_line = lines[idx]
        line_no = idx + 1
        if "\t" in raw_line:
            raise FrontMatterError(line_no, "tab_indentation", "Tabs are not allowed in front matter")
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            idx += 1
            continue
        if stripped.startswith("- "):
            if current_list_key is None:
                raise FrontMatterError(line_no, "invalid_list", "List item without a parent key")
            item = parse_scalar(stripped[2:].strip(), line_no)
            if not isinstance(item, str):
                raise FrontMatterError(line_no, "invalid_list", "List items must be plain strings")
            metadata[current_list_key].append(item)
            tag_item_lines[item] = line_no
            idx += 1
            continue
