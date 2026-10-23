#!/usr/bin/env python3
"""Migrate legacy root-level Markdown files into year folders.

The migration is driven by explicit configuration (``config/migration.json``)
and produces three artifacts:

* ``<content_root>/<year>/*.md`` — migrated files with YAML front matter
  (``title``, ``source``, ``channel``, ``published_at``, ``slug``, ``tags``,
  ``canonical_url``) and rewritten relative links.
* ``<redirects_path>`` — legacy path -> new path mapping table plus per-entry
  metadata and aggregate statistics.
* Optional JSON migration report for verification.

The source corpus is never modified: files are *copied* into the year folder
(``--move`` deletes originals only after every target is written and verified).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

TIMESTAMP_PATTERN = re.compile(
    r"更新时间[：:]\s*(\d{4})年(\d{2})月(\d{2})日(?:\s*(\d{2})时(\d{2})分(\d{2})秒)?"
)
FRONT_MATTER_PATTERN = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
MD_LINK_PATTERN = re.compile(r"(!?\[[^\]]*\])\(([^)]+)\)")
HTML_LINK_PATTERN = re.compile(r"""(?i)\b(href|src)\s*=\s*(["'])([^"']+)\2""")
YAML_KEY_PATTERN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:")
WIKILINK_PATTERN = re.compile(r"!?\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")
YEAR_FILENAME_PATTERN = re.compile(r"^(?P<year>(?:19|20)\d{2})\s*(?P<rest>.*)$")

SLUG_MAX_LENGTH = 72
CHANNEL_FILENAME_PATTERN = re.compile(r"^(?P<prefix>抖音|百度|官方|科普|专题|正式)\b?")

# Channel vocabulary derived from legacy filename prefixes / source suffixes.
CHANNEL_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("douyin", ("抖音",)),
    ("baidu", ("百度",)),
    ("lottery-analysis", ("走势", "规律", "公式", "计算", "技巧", "开奖", "计划", "预测")),
    ("platform-review", ("官网", "平台", "软件", "app", "下载", "正规", "下载安装")),
    ("mentor-program", ("导师", "带赚", "回血", "包赔", "一对一", "单带")),
)
DEFAULT_CHANNEL = "general"

YAML_RESERVED = frozenset(
    {"yes", "no", "true", "false", "on", "off", "null", "~", "y", "n"}
)


class MigrationError(Exception):
    """Raised when migration input or configuration is invalid."""


@dataclass(frozen=True)
class ArticleMeta:
    """Normalized front matter fields plus provenance."""

    title: str
    source: str
    channel: str
    published_at: str
    slug: str
    tags: tuple[str, ...]
    canonical_url: str
    legacy_path: str
    new_path: str
    body_sha256: str
    rewritten_links: int


def load_migration_config(config_path: Path | None) -> dict[str, Any]:
    """Load migration config with safe defaults; reject non-object JSON."""
    defaults: dict[str, Any] = {
        "source_root": ".",
        "content_root": "content/articles",
        "year_folder": "2026",
        "encoding": "utf-8",
        "line_ending": "crlf",
        "redirects_path": "docs/redirects.json",
        "canonical_base_url": "/articles",
        "default_tags": ["legacy-corpus", "migrated"],
    }
    if config_path is None or not config_path.is_file():
        return defaults
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MigrationError(f"Cannot read config {config_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise MigrationError(f"Config must be a JSON object: {config_path}")
    defaults.update(data)
    if defaults["line_ending"] not in ("crlf", "lf"):
        raise MigrationError(f"Unsupported line_ending: {defaults['line_ending']}")
    if not str(defaults["year_folder"]).isdigit() or len(str(defaults["year_folder"])) != 4:
        raise MigrationError(f"Invalid year_folder: {defaults['year_folder']}")
    return defaults


def parse_filename(name: str) -> dict[str, str]:
    """Split ``<year> <prefix><title>--<source>.md`` into components."""
    stem = name[:-3] if name.lower().endswith(".md") else name
    if "--" in stem:
        title_part, source = stem.rsplit("--", 1)
    else:
        title_part, source = stem, ""
    match = YEAR_FILENAME_PATTERN.match(title_part.strip())
    year = match.group("year") if match else ""
    title = match.group("rest").strip() if match else title_part.strip()
    return {
        "year": year,
        "title": title,
        "source": source.strip(),
        "raw_title": title_part.strip(),
    }


def parse_published_at(text: str, filename_year: str, fallback_year: str) -> tuple[str, str | None]:
    """Return ``(published_at, error_reason)`` from body timestamp or filename year."""
    match = TIMESTAMP_PATTERN.search(text)
    if match:
        year, month, day = match.group(1), match.group(2), match.group(3)
        if not (1 <= int(month) <= 12 and 1 <= int(day) <= 31):
            return "", "invalid_timestamp"
        date = f"{year}-{month}-{day}"
        if match.group(4):
            return f"{date}T{match.group(4)}:{match.group(5)}:{match.group(6)}", None
        return date, None
    year = filename_year or fallback_year
    if not year.isdigit():
        return "", "missing_published_at"
    return f"{year}-01-01", "inferred_from_filename"


def slugify(text: str, max_length: int = SLUG_MAX_LENGTH) -> str:
    """Build a lowercase, URL-safe slug preserving CJK ideographs."""
    normalized = unicodedata.normalize("NFKC", text).strip().lower()
    chars: list[str] = []
    for ch in normalized:
        if re.match(r"[a-z0-9]", ch):
            chars.append(ch)
        elif "\u4e00" <= ch <= "\u9fff":
            chars.append(ch)
        else:
            chars.append("-")
    slug = re.sub(r"-{2,}", "-", "".join(chars)).strip("-")
    if len(slug) > max_length:
        slug = slug[:max_length].rstrip("-")
    if not slug:
        raise MigrationError("Cannot derive a non-empty slug from title")
    return slug


def infer_channel(title: str, source: str) -> str:
    """Pick a coarse editorial channel from title/source keywords."""
    haystack = f"{title} {source}".lower()
    for channel, keywords in CHANNEL_KEYWORDS:
        if any(keyword.lower() in haystack for keyword in keywords):
            return channel
    return DEFAULT_CHANNEL


def split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """Split existing YAML front matter (simple scalar/list subset) from body."""
    match = FRONT_MATTER_PATTERN.match(text)
    if not match:
        return {}, text
    meta: dict[str, Any] = {}
    for line in match.group(1).splitlines():
        kv = YAML_KEY_PATTERN.match(line)
        if not kv:
            continue
        key, raw = kv.group(1), line[kv.end():].strip()
        if raw.startswith("[") and raw.endswith("]"):
            meta[key] = [item.strip().strip("'\"") for item in raw[1:-1].split(",") if item.strip()]
        else:
            meta[key] = raw.strip("'\"")
    return meta, text[match.end():]


def yaml_scalar(value: str) -> str:
    """Quote a YAML string when it could be misinterpreted by a parser."""
    text = str(value)
    needs_quotes = (
        not text
        or text != text.strip()
        or text.lower() in YAML_RESERVED
        or bool(re.match(r"^[-?:,\[\]{}#&*!|>'\"%@`]", text))
        or ": " in text
        or " #" in text
        or any(ch in text for ch in ("\r", "\n", '"', "'"))
        or bool(re.match(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$", text))
    )
    if needs_quotes:
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    return text


def render_front_matter(meta: ArticleMeta) -> str:
    """Render canonical YAML front matter for an article."""
    tags = ", ".join(yaml_scalar(tag) for tag in meta.tags)
    lines = [
        "---",
        f"title: {yaml_scalar(meta.title)}",
        f"source: {yaml_scalar(meta.source)}",
        f"channel: {yaml_scalar(meta.channel)}",
        f"published_at: {yaml_scalar(meta.published_at)}",
        f"slug: {yaml_scalar(meta.slug)}",
        f"tags: [{tags}]",
        f"canonical_url: {yaml_scalar(meta.canonical_url)}",
        "---",
    ]
    return "\n".join(lines)


