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


