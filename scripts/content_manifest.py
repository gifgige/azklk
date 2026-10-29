#!/usr/bin/env python3
"""Generate a content manifest and sitemap from front matter.

Reads Markdown files with YAML front matter from ``--root`` (recursively, or a
single file via ``--root path/to/file.md``), validates them against
``config/content_schema.json``, and writes:

* ``docs/generated/index.json`` — structured entries plus category, region,
  channel, and keyword indexes.
* ``docs/generated/sitemap.md`` — deterministic human-readable sitemap grouped
  by category, with index tables for the remaining facets.

Legacy root corpus files without front matter are synthesized into records
(``title``, ``slug``, ``published_at``, ``source``, ``channel``) when the schema
sets ``accept_legacy_filenames`` to true, so the manifest can be generated from
the frozen baseline as well as from migrated content.

Exit codes:
    0  success
    1  validation / configuration / I/O error (details on stderr)
    2  CLI argument error (argparse)
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_SCHEMA_PATH = Path("config/content_schema.json")
FRONT_MATTER_PATTERN = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
YAML_KEY_PATTERN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:")
YEAR_FILENAME_PATTERN = re.compile(r"^(?P<year>(?:19|20)\d{2})\s*(?P<rest>.*)$")
TIMESTAMP_PATTERN = re.compile(
    r"更新时间[：:]\s*(\d{4})年(\d{2})月(\d{2})日(?:\s*(\d{2})时(\d{2})分(\d{2})秒)?"
)
SLUG_PATTERN = re.compile(r"^[a-z0-9\u4e00-\u9fff]+(?:-[a-z0-9\u4e00-\u9fff]+)*$")
LIST_SPLIT_PATTERN = re.compile(r"\s*,\s*")
DATE_FORMATS = ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S")
YAML_RESERVED = frozenset({"yes", "no", "true", "false", "on", "off", "null", "~", "y", "n"})

# Keyword vocabulary used when synthesizing metadata for legacy root files
# that carry no YAML front matter.
LEGACY_KEYWORDS: tuple[str, ...] = (
    "快3", "大发", "导师", "回血", "计划", "大小单双", "彩票", "倍投",
    "官网", "下载", "正规", "开奖", "走势", "规律", "公式", "极速",
    "赛车", "飞艇", "群号", "3d",
)
# Suffixes of legacy source labels that identify a publication channel rather
# than a geographic region.
NON_REGION_SUFFIXES = frozenset(
    {"财经", "文摘", "彩票", "评论", "前沿", "追踪", "经纬", "摄影", "私募",
     "观察", "纵横", "动态", "资讯", "热榜", "政策", "公告", "转载", "博客",
     "视频", "慧眼", "纪实", "测评", "财报", "曲艺", "投稿", "读报", "剪影"}
)
REGION_SUFFIX_PATTERN = re.compile(r"([\u4e00-\u9fff]{2,4})(财经|文摘|彩票|评论|前沿|追踪|经纬|摄影|私募|观察|纵横|动态|资讯|热榜|政策|公告|转载|博客|视频|慧眼|纪实|测评|财报|曲艺|投稿|读报|剪影)$")

EXIT_OK = 0
EXIT_ERROR = 1
# Distinct exit codes for the three required failure classes (all in the 1..125
# POSIX range; main() maps them to stderr messages and a non-zero status).
EXIT_MISSING_FIELD = 10
EXIT_INVALID_DATE = 11
EXIT_DUPLICATE_SLUG = 12

DEFAULT_SCHEMA: dict[str, Any] = {
    "version": 1,
    "front_matter_delimiter": "---",
    "encoding": "utf-8",
    "required_fields": ["title", "slug", "published_at"],
    "optional_fields": [
        "source", "channel", "region", "category", "keywords", "tags",
        "canonical_url", "description",
    ],
    "field_rules": {
        "title": {"type": "string", "min_length": 1},
        "slug": {"type": "string", "pattern": SLUG_PATTERN.pattern, "max_length": 72},
        "published_at": {"type": "date", "formats": list(DATE_FORMATS)},
        "source": {"type": "string"},
        "channel": {"type": "string"},
        "region": {"type": "string"},
        "category": {"type": "string"},
        "keywords": {"type": "list", "item_type": "string"},
        "tags": {"type": "list", "item_type": "string"},
        "canonical_url": {"type": "string"},
        "description": {"type": "string"},
    },
    "index_fields": {
        "category": "categories",
        "region": "regions",
        "channel": "channels",
        "keywords": "keywords",
    },
    "exclude_patterns": [
        "README.md",
        "CHANGELOG.md",
        "docs/**/*.md",
        "content/**/*.md",
    ],
    "defaults": {
        "category": "uncategorized",
        "region": "unknown",
        "channel": "general",
    },
    "accept_legacy_filenames": True,
    "fail_on_duplicate_slug": True,
    "fail_on_invalid_date": True,
}


class ManifestError(Exception):
    """Base error for manifest generation failures."""

    exit_code = EXIT_ERROR

    def __init__(self, message: str, *, code: str | None = None, exit_code: int | None = None):
        super().__init__(message)
        self.code = code
        if exit_code is not None:
            self.exit_code = exit_code


class MissingFieldError(ManifestError):
    """A required front matter field is absent or empty."""

    exit_code = EXIT_MISSING_FIELD


class InvalidDateError(ManifestError):
    """``published_at`` is not a valid calendar date."""

    exit_code = EXIT_INVALID_DATE


class DuplicateSlugError(ManifestError):
    """Two documents resolve to the same slug."""

    exit_code = EXIT_DUPLICATE_SLUG


def load_schema(schema_path: Path | None) -> dict[str, Any]:
    """Load and validate the front matter schema, merged with defaults."""
    schema = copy.deepcopy(DEFAULT_SCHEMA)
    if schema_path is None:
        return schema
    try:
        raw = schema_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"Cannot read schema {schema_path}: {exc}", code="schema_unreadable") from exc
    if not isinstance(data, dict):
        raise ManifestError(f"Schema must be a JSON object: {schema_path}", code="schema_invalid")
    for key, value in data.items():
        if key in ("field_rules", "index_fields", "defaults") and isinstance(value, dict):
            if isinstance(schema.get(key), dict):
                schema[key].update(value)
                continue
        schema[key] = value
    required = schema.get("required_fields")
    if not isinstance(required, list) or not all(isinstance(f, str) for f in required):
        raise ManifestError("required_fields must be a list of strings", code="schema_invalid")
    if not isinstance(schema.get("index_fields"), dict):
        raise ManifestError("index_fields must be an object", code="schema_invalid")
    if not isinstance(schema.get("defaults"), dict):
        raise ManifestError("defaults must be an object", code="schema_invalid")
    return schema


def parse_scalar(value: str) -> Any:
    """Parse a YAML scalar subset: quoted strings, inline lists, numbers, booleans."""
    text = value.strip()
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [parse_scalar(item) for item in LIST_SPLIT_PATTERN.split(inner) if item.strip()]
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        quote = text[0]
        body = text[1:-1]
        if quote == '"':
            body = body.replace('\\"', '"').replace("\\\\", "\\").replace("\\n", "\n")
        else:
            body = body.replace("''", "'")
        return body
    if text.lower() in YAML_RESERVED:
        return None
    if re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", text):
        try:
            return int(text) if re.fullmatch(r"[+-]?\d+", text) else float(text)
        except ValueError:
            return text
    return text


def split_front_matter(text: str, delimiter: str = "---") -> tuple[dict[str, Any], str]:
    """Split YAML front matter (simple scalar/list subset) from the body."""
    pattern = re.compile(
        r"\A" + re.escape(delimiter) + r"[ \t]*\r?\n(.*?)\r?\n" + re.escape(delimiter) +
        r"[ \t]*(?:\r?\n|\Z)",
        re.S,
    )
    match = pattern.match(text)
    if not match:
        return {}, text
    meta: dict[str, Any] = {}
    for line in match.group(1).splitlines():
        kv = YAML_KEY_PATTERN.match(line)
        if not kv:
            continue
        meta[kv.group(1)] = parse_scalar(line[kv.end():])
    return meta, text[match.end():]


def slugify(text: str, max_length: int = 72) -> str:
    """Build a lowercase, URL-safe slug preserving CJK ideographs."""
    normalized = unicodedata.normalize("NFKC", text).strip().lower()
    chars: list[str] = []
    for ch in normalized:
        if re.match(r"[a-z0-9]", ch) or "\u4e00" <= ch <= "\u9fff":
            chars.append(ch)
        else:
            chars.append("-")
    slug = re.sub(r"-{2,}", "-", "".join(chars)).strip("-")
    if len(slug) > max_length:
        slug = slug[:max_length].rstrip("-")
    return slug


def infer_channel(title: str, source: str) -> str:
    """Infer a coarse editorial channel from legacy title/source keywords."""
    haystack = f"{title} {source}".lower()
    rules = (
        ("douyin", ("抖音",)),
        ("baidu", ("百度",)),
        ("lottery-analysis", ("走势", "规律", "公式", "计算", "技巧", "开奖", "计划", "预测")),
        ("platform-review", ("官网", "平台", "软件", "app", "下载", "正规", "下载安装")),
        ("mentor-program", ("导师", "带赚", "回血", "包赔", "一对一", "单带")),
    )
    for channel, keywords in rules:
        if any(keyword.lower() in haystack for keyword in keywords):
            return channel
    return "general"


