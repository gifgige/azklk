"""Shared Markdown front matter, filename, date, and metadata parsing."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from typing import Any

from .errors import ToolError

FRONT_MATTER_PATTERN = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
YAML_KEY_PATTERN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:")
YEAR_FILENAME_PATTERN = re.compile(r"^(?P<year>(?:19|20)\d{2})\s*(?P<rest>.*)$")
TIMESTAMP_PATTERN = re.compile(
    r"更新时间[：:]\s*(\d{4})年(\d{2})月(\d{2})日(?:\s*(\d{2})时(\d{2})分(\d{2})秒)?"
)
SLUG_PATTERN = re.compile(r"^[a-z0-9\u4e00-\u9fff]+(?:-[a-z0-9\u4e00-\u9fff]+)*$")
LIST_SPLIT_PATTERN = re.compile(r"\s*,\s*")
DATE_FORMATS = ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S")
SLUG_MAX_LENGTH = 72

YAML_RESERVED = frozenset(
    {"yes", "no", "true", "false", "on", "off", "null", "~", "y", "n"}
)

# Channel vocabulary derived from legacy filename prefixes / source suffixes.
CHANNEL_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("douyin", ("抖音",)),
    ("baidu", ("百度",)),
    ("lottery-analysis", ("走势", "规律", "公式", "计算", "技巧", "开奖", "计划", "预测")),
    ("platform-review", ("官网", "平台", "软件", "app", "下载", "正规", "下载安装")),
    ("mentor-program", ("导师", "带赚", "回血", "包赔", "一对一", "单带")),
)
DEFAULT_CHANNEL = "general"


class ParseError(ToolError):
    """A parsing or normalization step failed."""

    code = "parse_error"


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


def split_front_matter(
    text: str,
    delimiter: str = "---",
    *,
    scalar_parser=parse_scalar,
) -> tuple[dict[str, Any], str]:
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
        meta[kv.group(1)] = scalar_parser(line[kv.end():])
    return meta, text[match.end():]


def slugify(text: str, max_length: int = SLUG_MAX_LENGTH, *, strict: bool = False) -> str:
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
    if not slug and strict:
        raise ParseError("Cannot derive a non-empty slug from title", code="empty_slug")
    return slug


def infer_channel(title: str, source: str) -> str:
    """Pick a coarse editorial channel from title/source keywords."""
    haystack = f"{title} {source}".lower()
    for channel, keywords in CHANNEL_KEYWORDS:
        if any(keyword.lower() in haystack for keyword in keywords):
            return channel
    return DEFAULT_CHANNEL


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


def parse_date(value: Any, formats: tuple[str, ...] = DATE_FORMATS) -> str:
    """Validate ``published_at`` and return a normalized ISO date (``YYYY-MM-DD``)."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        raise ParseError(
            f"invalid published_at: expected date string, got {type(value).__name__}",
            code="invalid_date",
        )
    text = value.strip()
    if not text:
        raise ParseError("empty published_at", code="invalid_date")
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise ParseError(
        f"invalid published_at: {text!r} (expected one of {', '.join(formats)})",
        code="invalid_date",
    )


def parse_published_at(text: str, filename_year: str, fallback_year: str) -> tuple[str, str | None]:
    """Return ``(published_at, error_reason)`` from body timestamp or filename year."""
    match = TIMESTAMP_PATTERN.search(text)
    if match:
        year, month, day = match.group(1), match.group(2), match.group(3)
        if not (1 <= int(month) <= 12 and 1 <= int(day) <= 31):
            return "", "invalid_timestamp"
        parsed = f"{year}-{month}-{day}"
        if match.group(4):
            return f"{parsed}T{match.group(4)}:{match.group(5)}:{match.group(6)}", None
        return parsed, None
    year = filename_year or fallback_year
    if not year.isdigit():
        return "", "missing_published_at"
    return f"{year}-01-01", "inferred_from_filename"
