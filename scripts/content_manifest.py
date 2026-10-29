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


def parse_filename(name: str) -> dict[str, str]:
    """Split ``<year> <prefix><title>--<source>.md`` into components."""
    stem = name[:-3] if name.lower().endswith(".md") else name
    if "--" in stem:
        title_part, source = stem.rsplit("--", 1)
    else:
        title_part, source = stem, ""
    match = YEAR_FILENAME_PATTERN.match(title_part.strip())
    return {
        "year": match.group("year") if match else "",
        "title": (match.group("rest") if match else title_part).strip(),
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
        raise InvalidDateError(
            f"invalid published_at: expected date string, got {type(value).__name__}",
            code="invalid_date",
        )
    text = value.strip()
    if not text:
        raise InvalidDateError("empty published_at", code="invalid_date")
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise InvalidDateError(f"invalid published_at: {value!r}", code="invalid_date")


def validate_date(value: Any, schema: dict[str, Any], location: str) -> str:
    """Validate a date field honouring the schema's ``fail_on_invalid_date`` flag."""
    formats = tuple(schema.get("field_rules", {}).get("published_at", {}).get("formats", DATE_FORMATS))
    try:
        return parse_date(value, formats)
    except InvalidDateError as exc:
        if schema.get("fail_on_invalid_date", True):
            raise InvalidDateError(f"{location}: {exc}", code="invalid_date") from exc
        return ""


def normalize_list(value: Any, field: str, location: str) -> list[str]:
    """Normalize a list-of-strings front matter field."""
    if value is None:
        return []
    if isinstance(value, str):
        value = [item.strip() for item in LIST_SPLIT_PATTERN.split(value) if item.strip()]
    if not isinstance(value, list):
        raise ManifestError(
            f"{location}: field '{field}' must be a list of strings",
            code="invalid_field_type",
        )
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ManifestError(
                f"{location}: field '{field}' items must be strings",
                code="invalid_field_type",
            )
        cleaned = item.strip()
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return result


def validate_required_fields(meta: dict[str, Any], schema: dict[str, Any], location: str) -> None:
    """Fail fast when any required front matter field is missing or empty."""
    missing: list[str] = []
    for field in schema.get("required_fields", []):
        value = meta.get(field)
        if value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, list) and not value):
            missing.append(field)
    if missing:
        raise MissingFieldError(
            f"{location}: missing required front matter field(s): {', '.join(missing)}",
            code="missing_field",
        )


def validate_slug(slug: Any, schema: dict[str, Any], location: str) -> str:
    """Validate slug against the schema's pattern and max length."""
    rules = schema.get("field_rules", {}).get("slug", {})
    if not isinstance(slug, str) or not slug.strip():
        raise MissingFieldError(f"{location}: empty slug", code="missing_field")
    text = slug.strip()
    max_length = rules.get("max_length", 72)
    pattern = rules.get("pattern", SLUG_PATTERN.pattern)
    if (max_length and len(text) > max_length) or not re.fullmatch(pattern, text):
        raise ManifestError(
            f"{location}: invalid slug {text!r} (must match {pattern}, max {max_length} chars)",
            code="invalid_slug",
        )
    return text


def infer_legacy_category(title: str, channel: str) -> str:
    """Assign a coarse editorial category from the legacy title and channel."""
    haystack = title.lower()
    if any(word in haystack for word in ("导师", "回血", "带赚", "包赔")):
        return "mentor-programs"
    if any(word in haystack for word in ("下载", "官网", "平台", "软件", "app", "正规", "登录")):
        return "platforms"
    if any(word in haystack for word in ("走势", "规律", "公式", "计算", "技巧", "倍投", "开奖", "预测")):
        return "analysis"
    if channel == "douyin":
        return "social-douyin"
    if channel == "baidu":
        return "social-baidu"
    return "general"


def infer_legacy_region(source: str) -> str:
    """Extract a geographic region from a legacy `<name><suffix>` source label."""
    if not source or source in ("unknown", "头条彩票", "36氪民生"):
        return ""
    if "财经" in source:
        match = REGION_SUFFIX_PATTERN.match(source)
        if match:
            return match.group(1)
        return ""
    return ""


def infer_legacy_keywords(title: str) -> list[str]:
    """Extract normalized keyword hits present in a legacy title."""
    haystack = title.lower()
    return [kw for kw in LEGACY_KEYWORDS if kw.lower() in haystack]


def synthesize_legacy_meta(path: Path, schema: dict[str, Any]) -> dict[str, Any]:
    """Create front matter metadata from a legacy root filename and body."""
    if not schema.get("accept_legacy_filenames", False):
        raise MissingFieldError(
            f"{path.name}: missing YAML front matter",
            code="missing_field",
        )
    parsed = parse_filename(path.name)
    text = path.read_text(encoding=schema.get("encoding", "utf-8"), errors="replace")
    match = TIMESTAMP_PATTERN.search(text)
    if match:
        year, month, day = match.group(1), match.group(2), match.group(3)
        published_at = f"{year}-{month}-{day}"
        if match.group(4):
            published_at += f"T{match.group(4)}:{match.group(5)}:{match.group(6)}"
    else:
        year = parsed["year"] or "2026"
        published_at = f"{year}-01-01"
    title = parsed["title"] or parsed["raw_title"]
    source = parsed["source"] or "unknown"
    slug = slugify(parsed["raw_title"] or title)
    channel = infer_channel(title, source)
    return {
        "title": title,
        "source": source,
        "channel": channel,
        "published_at": published_at,
        "slug": slug,
        "tags": [],
        "keywords": infer_legacy_keywords(title),
        "category": infer_legacy_category(title, channel),
        "region": infer_legacy_region(source),
        "canonical_url": "",
    }


def build_entry(
    path: Path,
    root: Path,
    meta: dict[str, Any],
    schema: dict[str, Any],
    *,
    synthesized: bool = False,
) -> dict[str, Any]:
    """Validate one document's metadata and build its manifest entry."""
    location = str(path.relative_to(root)).replace("\\", "/") if path.is_relative_to(root) else path.name
    validate_required_fields(meta, schema, location)
    slug = validate_slug(meta.get("slug"), schema, location)
    published_at = validate_date(meta.get("published_at"), schema, location)
    title = str(meta.get("title", "")).strip()
    defaults = schema.get("defaults", {})
    category = str(meta.get("category") or defaults.get("category", "uncategorized")).strip()
    region = str(meta.get("region") or defaults.get("region", "unknown")).strip()
    channel = str(meta.get("channel") or defaults.get("channel", "general")).strip()
    keywords = normalize_list(meta.get("keywords"), "keywords", location)
    tags = normalize_list(meta.get("tags"), "tags", location)
    return {
        "slug": slug,
        "title": title,
        "path": location,
        "category": category,
        "region": region,
        "channel": channel,
        "published_at": published_at,
        "source": str(meta.get("source") or "").strip(),
        "keywords": keywords,
        "tags": tags,
        "canonical_url": str(meta.get("canonical_url") or "").strip(),
        "synthesized_front_matter": synthesized,
    }


def build_indexes(entries: list[dict[str, Any]], schema: dict[str, Any]) -> dict[str, dict[str, list[str]]]:
    """Build sorted reverse indexes for categories, regions, channels, keywords."""
    mapping = schema.get("index_fields", {
        "category": "categories",
        "region": "regions",
        "channel": "channels",
        "keywords": "keywords",
    })
    indexes: dict[str, dict[str, list[str]]] = {name: defaultdict(list) for name in mapping.values()}
    for entry in sorted(entries, key=lambda e: (e["published_at"], e["slug"])):
        slug = entry["slug"]
        for field in ("category", "region", "channel"):
            target = mapping.get(field)
            if target:
                indexes[target][entry[field]].append(slug)
        target = mapping.get("keywords")
        if target:
            for keyword in entry["keywords"]:
                indexes[target][keyword].append(slug)
    return {name: dict(sorted(buckets.items())) for name, buckets in indexes.items()}


def discover_files(
    root: Path,
    include_pattern: str = "*.md",
    exclude_patterns: list[str] | None = None,
) -> list[Path]:
    """Return sorted Markdown files under root (or root itself if it is a file)."""
    if root.is_file():
        return [root]
    if not root.is_dir():
        raise ManifestError(f"Content root does not exist: {root}", code="root_missing")
    excludes = exclude_patterns or []
    candidates = sorted(p for p in root.rglob(include_pattern) if p.is_file())
    if not excludes:
        return candidates
    return [
        p for p in candidates
        if not any(p.match(pattern) for pattern in excludes)
    ]


def generate_manifest(root: Path, schema: dict[str, Any]) -> dict[str, Any]:
    """Scan root, validate front matter, and assemble the full manifest."""
    encoding = schema.get("encoding", "utf-8")
    delimiter = schema.get("front_matter_delimiter", "---")
    files = discover_files(root, exclude_patterns=schema.get("exclude_patterns", []))
    entries: list[dict[str, Any]] = []
    seen_slugs: dict[str, str] = {}

    for path in files:
        try:
            text = path.read_text(encoding=encoding)
        except (OSError, UnicodeDecodeError) as exc:
            raise ManifestError(f"Cannot read {path}: {exc}", code="read_error") from exc
        meta, _ = split_front_matter(text, delimiter)
        synthesized = not meta
        if synthesized:
            meta = synthesize_legacy_meta(path, schema)
        entry = build_entry(path, root, meta, schema, synthesized=synthesized)
        if schema.get("fail_on_duplicate_slug", True):
            first = seen_slugs.get(entry["slug"])
            if first is not None:
                raise DuplicateSlugError(
                    f"duplicate slug {entry['slug']!r}: {first} and {entry['path']}",
                    code="duplicate_slug",
                )
        seen_slugs.setdefault(entry["slug"], entry["path"])
        entries.append(entry)

    entries.sort(key=lambda e: (e["published_at"], e["slug"]))
    indexes = build_indexes(entries, schema)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "schema_version": schema.get("version", 1),
        "root": str(root.resolve()),
        "summary": {
            "document_count": len(entries),
            "category_count": len(indexes.get("categories", {})),
            "region_count": len(indexes.get("regions", {})),
            "channel_count": len(indexes.get("channels", {})),
            "keyword_count": len(indexes.get("keywords", {})),
            "synthesized_front_matter_count": sum(1 for e in entries if e["synthesized_front_matter"]),
        },
        "indexes": indexes,
        "entries": entries,
    }


def render_sitemap(manifest: dict[str, Any]) -> str:
    """Render a deterministic sitemap Markdown document from the manifest."""
    summary = manifest["summary"]
    indexes = manifest["indexes"]
    entries = manifest["entries"]
    lines = [
        "# Content Sitemap",
        "",
        f"Generated at: `{manifest['generated_at']}`",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
    ]
    for key, value in summary.items():
        lines.append(f"| {key} | {value} |")

    lines += ["", "## Documents by Category", ""]
    by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        by_category[entry["category"]].append(entry)
    for category in sorted(by_category):
        lines.append(f"### {category}")
        lines.append("")
        lines.append("| Title | Slug | Region | Channel | Published |")
        lines.append("| --- | --- | --- | --- | --- |")
        for entry in by_category[category]:
            title = entry["title"].replace("|", "\\|")
            lines.append(
                f"| {title} | `{entry['slug']}` | {entry['region']} | "
                f"{entry['channel']} | {entry['published_at']} |"
            )
        lines.append("")

    facet_titles = (
        ("categories", "Categories"),
        ("regions", "Regions"),
        ("channels", "Channels"),
        ("keywords", "Keywords"),
    )
    for key, heading in facet_titles:
        buckets = indexes.get(key, {})
        lines += [f"## {heading}", "", "| Value | Documents |", "| --- | ---: |"]
        if buckets:
            for name, slugs in buckets.items():
                value = name.replace("|", "\\|") or "(empty)"
                lines.append(f"| {value} | {len(slugs)} |")
        else:
            lines.append("| (none) | 0 |")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("content"),
                        help="Directory containing Markdown files (or a single file)")
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA_PATH,
                        help="Path to front matter schema JSON")
    parser.add_argument("--index-out", type=Path, default=Path("docs/generated/index.json"),
                        help="Output path for the JSON index")
    parser.add_argument("--sitemap-out", type=Path, default=Path("docs/generated/sitemap.md"),
                        help="Output path for the Markdown sitemap")
    args = parser.parse_args(argv)

    try:
        schema = load_schema(args.schema)
        manifest = generate_manifest(args.root, schema)
        sitemap = render_sitemap(manifest)
        for out in (args.index_out, args.sitemap_out):
            out.parent.mkdir(parents=True, exist_ok=True)
        args.index_out.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        args.sitemap_out.write_text(sitemap, encoding="utf-8")
    except ManifestError as exc:
        label = exc.code or "manifest error"
        print(f"manifest error [{label}]: {exc}", file=sys.stderr)
        return exc.exit_code
    except (OSError, ValueError) as exc:
        print(f"manifest error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    print(f"Indexed {manifest['summary']['document_count']} documents -> "
          f"{args.index_out}, {args.sitemap_out}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
