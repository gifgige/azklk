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


def normalize_target(target: str, redirect_map: dict[str, str]) -> tuple[str, bool]:
    """Rewrite a relative link target to its migrated destination.

    External URLs, anchors, mailto/tel/data links and absolute site paths are
    left untouched. Legacy root ``*.md`` targets and wikilinks are looked up in
    ``redirect_map``; query strings and fragments are preserved.
    """
    stripped = target.strip()
    if not stripped or stripped.startswith(("http://", "https://", "//", "#", "/", "mailto:", "tel:", "data:")):
        return target, False
    path_part, sep, suffix = stripped.partition("?")
    fragment = ""
    if "#" in suffix:
        suffix, _, fragment = suffix.partition("#")
    path_part, _, hash_fragment = path_part.partition("#")
    if hash_fragment:
        fragment = hash_fragment + ("#" + fragment if fragment else "")
    decoded = unquote(path_part)
    key = decoded if decoded.startswith(("content/", "docs/")) else decoded
    if key in redirect_map:
        rebuilt = redirect_map[key] + (f"?{suffix}" if sep else "") + (f"#{fragment}" if fragment else "")
        return rebuilt, True
    # Wiki-style "Some Title" or "Some Title.md" reference resolved by filename stem.
    stem_key = decoded[:-3] if decoded.lower().endswith(".md") else decoded
    for legacy, new in redirect_map.items():
        legacy_stem = Path(legacy).stem
        if legacy_stem == stem_key or legacy_stem.lower() == stem_key.lower():
            rebuilt = new + (f"?{suffix}" if sep else "") + (f"#{fragment}" if fragment else "")
            return rebuilt, True
    return target, False


def rewrite_relative_links(body: str, redirect_map: dict[str, str]) -> tuple[str, int]:
    """Replace legacy relative Markdown/HTML links and wikilinks in ``body``."""
    count = 0

    def replace_md(match: re.Match[str]) -> str:
        nonlocal count
        prefix, target = match.group(1), match.group(2)
        new_target, changed = normalize_target(target, redirect_map)
        if changed:
            count += 1
        return f"{prefix}({new_target})"

    def replace_html(match: re.Match[str]) -> str:
        nonlocal count
        attr, quote_char, target = match.group(1), match.group(2), match.group(3)
        new_target, changed = normalize_target(target, redirect_map)
        if changed:
            count += 1
        return f"{attr}={quote_char}{new_target}{quote_char}"

    def replace_wiki(match: re.Match[str]) -> str:
        nonlocal count
        target = match.group(1).strip()
        new_target, changed = normalize_target(target, redirect_map)
        if changed:
            count += 1
            return f"[{match.group(0).split('|', 1)[-1].rstrip(']')}]({quote(new_target)})" if "|" in match.group(0) else f"[{Path(new_target).stem}]({quote(new_target)})"
        return match.group(0)

    body = MD_LINK_PATTERN.sub(replace_md, body)
    body = HTML_LINK_PATTERN.sub(replace_html, body)
    body = WIKILINK_PATTERN.sub(replace_wiki, body)
    return body, count


def build_redirect_map(
    entries: list[dict[str, Any]],
    *,
    content_root: str = "content/articles",
    year_folder: str = "2026",
) -> dict[str, str]:
    """Map legacy root-relative paths to new content paths."""
    mapping: dict[str, str] = {}
    for entry in entries:
        legacy = entry["legacy_path"]
        new = entry["new_path"]
        mapping[legacy] = new
        content_prefix = f"{content_root.strip('/')}/{year_folder}/"
        if new.startswith(content_prefix):
            mapping[f"{content_prefix}{Path(new).name}"] = new
    return mapping


def build_canonical_url(base_url: str, new_path: str) -> str:
    """Build a canonical URL from a site-relative prefix or absolute origin."""
    base = base_url.rstrip("/")
    path = new_path.replace("\\", "/").lstrip("/")
    if base.startswith(("http://", "https://")):
        return f"{base}/{path}"
    base = base.lstrip("/")
    return f"/{base}/{path}" if base else f"/{path}"


def collect_sources(
    source_root: Path,
    *,
    year_folder: str,
    encoding: str,
    redirects_path: Path,
    content_root: str,
    canonical_base_url: str,
    default_tags: list[str],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Read and validate every legacy Markdown file into staging records."""
    if not source_root.is_dir():
        raise MigrationError(f"Source root does not exist: {source_root}")
    if redirects_path.is_dir():
        raise MigrationError(f"Redirects path is a directory: {redirects_path}")

    candidates = sorted(p for p in source_root.glob("*.md") if p.is_file())
    for path in candidates:
        if path.resolve() == redirects_path.resolve():
            raise MigrationError("Redirects file must not be inside the scanned root")
    # Reject any file that already has front matter to avoid double migration.
    for path in candidates:
        raw = path.read_bytes()
        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, LookupError) as exc:
            raise MigrationError(f"Cannot decode {path.name}: {exc}") from exc
        if FRONT_MATTER_PATTERN.match(text):
            raise MigrationError(f"Already has front matter: {path}")

    staged: list[dict[str, Any]] = []
    used_slugs: set[str] = set()
    for path in candidates:
        meta = parse_filename(path.name)
        raw = path.read_bytes()
        text = raw.decode(encoding)
        existing_meta, body = split_front_matter(text)
        title = existing_meta.get("title") or meta["title"]
        if not title:
            raise MigrationError(f"Empty title in {path.name}")
        source = existing_meta.get("source") or meta["source"] or "unknown"
        published_at, note = parse_published_at(body, meta["year"], year_folder)
        if not published_at:
            raise MigrationError(f"Missing published_at in {path.name}: {note}")
        slug = slugify(existing_meta.get("slug") or meta["raw_title"])
        if slug in used_slugs:
            raise MigrationError(f"Duplicate slug detected: {slug}")
        used_slugs.add(slug)
        legacy_path = path.name
        new_path = f"{content_root.strip('/')}/{year_folder}/{slug}.md"
        entry = {
            "legacy_path": legacy_path,
            "new_path": new_path,
            "title": title,
            "source": source,
            "channel": infer_channel(title, source),
            "published_at": published_at,
            "slug": slug,
            "tags": list(default_tags),
            "canonical_url": build_canonical_url(canonical_base_url, new_path),
            "body": body,
            "line_ending": "\r\n" if "\r\n" in raw.decode(encoding) else "\n",
            "timestamp_note": note,
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        staged.append(entry)

    redirect_map = build_redirect_map(
        staged, content_root=content_root, year_folder=year_folder
    )
    return staged, redirect_map


def render_migrated(entry: dict[str, Any], body: str, line_ending: str) -> str:
    """Compose front matter plus rewritten body with a consistent line ending."""
    meta = ArticleMeta(
        title=entry["title"],
        source=entry["source"],
        channel=entry["channel"],
        published_at=entry["published_at"],
        slug=entry["slug"],
        tags=tuple(entry["tags"]),
        canonical_url=entry["canonical_url"],
        legacy_path=entry["legacy_path"],
        new_path=entry["new_path"],
        body_sha256=entry["sha256"],
        rewritten_links=0,
    )
    eol = "\r\n" if line_ending == "crlf" else "\n"
    content = render_front_matter(meta) + eol + eol + body.lstrip("\r\n")
    content = content.replace("\r\n", "\n")
    return content.replace("\n", eol) if eol == "\r\n" else content


def migrate(
    source_root: Path,
    *,
    config: dict[str, Any] | None = None,
    dry_run: bool = False,
    move: bool = False,
    canonical_base_url: str | None = None,
) -> dict[str, Any]:
    """Execute the migration and return a structured report."""
    cfg = load_migration_config(config and Path(config.get("_config_path", "")) or None)
    if config:
        cfg.update({k: v for k, v in config.items() if not k.startswith("_")})
    if canonical_base_url is not None:
        cfg["canonical_base_url"] = canonical_base_url

    repo_root = source_root if config is None else Path(config.get("_root", source_root))
    content_root = cfg["content_root"].strip("/")
    year_folder = str(cfg["year_folder"])
    target_dir = repo_root / content_root / year_folder
    redirects_path = repo_root / cfg["redirects_path"]

    staged, redirect_map = collect_sources(
        source_root,
        year_folder=year_folder,
        encoding=cfg["encoding"],
        redirects_path=redirects_path,
        content_root=content_root,
        canonical_base_url=cfg["canonical_base_url"],
        default_tags=list(cfg["default_tags"]),
    )

    records: list[ArticleMeta] = []
    total_rewrites = 0
    written: list[tuple[Path, str]] = []
    for entry in staged:
        rewritten_body, rewrites = rewrite_relative_links(entry["body"], redirect_map)
        total_rewrites += rewrites
        rendered = render_migrated(entry, rewritten_body, cfg["line_ending"])
        dest = repo_root / entry["new_path"]
        if not dry_run:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(rendered.encode(cfg["encoding"]))
            written.append((dest, entry["sha256"]))
        records.append(
            ArticleMeta(
                title=entry["title"],
                source=entry["source"],
                channel=entry["channel"],
                published_at=entry["published_at"],
                slug=entry["slug"],
                tags=tuple(entry["tags"]),
                canonical_url=entry["canonical_url"],
                legacy_path=entry["legacy_path"],
                new_path=entry["new_path"],
                body_sha256=entry["sha256"],
                rewritten_links=rewrites,
            )
        )

    redirects_doc = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "version": 1,
        "content_root": content_root,
        "year_folder": year_folder,
        "summary": {
            "article_count": len(records),
            "redirect_count": len(redirect_map),
            "rewritten_links": total_rewrites,
            "channels": dict(
                sorted(
                    (channel, sum(1 for r in records if r.channel == channel))
                    for channel in {r.channel for r in records}
                )
            ),
        },
        "redirects": [
            {"from": old, "to": new}
            for old, new in sorted(redirect_map.items())
        ],
        "articles": [asdict(r) for r in records],
    }

    if not dry_run:
        # Verify all targets before removing any legacy files on --move.
        for dest, _ in written:
            if not dest.is_file() or dest.stat().st_size == 0:
                raise MigrationError(f"Verification failed for written target: {dest}")
        redirects_path.parent.mkdir(parents=True, exist_ok=True)
        redirects_path.write_text(
            json.dumps(redirects_doc, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        if move:
            for entry in staged:
                (source_root / entry["legacy_path"]).unlink()

    return {
        "dry_run": dry_run,
        "moved": move and not dry_run,
        "target_dir": str(target_dir),
        "redirects_path": str(redirects_path),
        "summary": redirects_doc["summary"],
        "redirects": redirect_map,
        "articles": [asdict(r) for r in records],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Migrate root Markdown files into content/articles/<year>/ with front matter."
    )
    parser.add_argument("--root", default=".", help="Directory containing legacy root Markdown files")
    parser.add_argument("--config", default="config/migration.json", help="Migration config JSON")
    parser.add_argument("--canonical-base", default=None, help="Override canonical URL base")
    parser.add_argument("--dry-run", action="store_true", help="Validate and report without writing")
    parser.add_argument(
        "--move",
        action="store_true",
        help="Remove legacy sources after targets and redirect map are verified",
    )
    parser.add_argument("--report-out", default=None, help="Optional path for JSON migration report")
    args = parser.parse_args(argv)

    try:
        root = Path(args.root)
        cfg_path = Path(args.config)
        cfg = load_migration_config(cfg_path)
        if args.config and cfg_path.is_file():
            cfg["_config_path"] = str(cfg_path)
        cfg["_root"] = root
        result = migrate(root, config=cfg, dry_run=args.dry_run, move=args.move,
                         canonical_base_url=args.canonical_base)
    except (MigrationError, OSError, ValueError) as exc:
        print(f"migration error: {exc}", file=sys.stderr)
        return 1

    if args.report_out:
        out = Path(args.report_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = result["summary"]
    print(
        f"migration {'simulated' if args.dry_run else 'complete'}: "
        f"{summary['article_count']} articles, {summary['redirect_count']} redirects, "
        f"{summary['rewritten_links']} links rewritten"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
