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


def build_record(path: Path, encoding: str) -> FileRecord:
    raw = path.read_bytes()
    text, issues = decode_bytes(raw, encoding)
    normalized = normalize_obfuscated(text)
    filename_meta = parse_filename(path.name)
    headings = extract_headings(text)
    ts_match = TIMESTAMP_PATTERN.search(text)
    body_hash = hashlib.sha256(normalized.strip().encode("utf-8")).hexdigest()
    return FileRecord(
        name=path.name,
        size_bytes=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
        line_count=len(text.splitlines()),
        title=filename_meta["title"],
        source=filename_meta["source"],
        headings=headings,
        encoding_issues=issues,
        links=extract_links(text),
        normalized_links=extract_links(normalized),
        update_timestamp=(
            f"{ts_match.group(1)}-{ts_match.group(2)}-{ts_match.group(3)}"
            if ts_match else None
        ),
        content_hash=body_hash,
    )


def scan(root: Path, config: dict[str, Any]) -> dict[str, Any]:
    """Scan root Markdown files and assemble the full inventory report."""
    files = sorted(root.glob(config["include_pattern"]))
    records = [build_record(p, config["encoding"]) for p in files]

    issue_counter: Counter[str] = Counter()
    link_counter: Counter[str] = Counter()
    normalized_link_counter: Counter[str] = Counter()
    title_counter: Counter[str] = Counter()
    heading_counter: Counter[str] = Counter()
    source_counter: Counter[str] = Counter()
    content_groups: dict[str, list[str]] = defaultdict(list)

    for rec in records:
        issue_counter.update(rec.encoding_issues)
        link_counter.update(rec.links)
        normalized_link_counter.update(rec.normalized_links)
        title_counter.update([rec.title])
        heading_counter.update(rec.headings)
        if rec.source:
            source_counter.update([rec.source])
        content_groups[rec.content_hash].append(rec.name)

    oversized = [
        {"name": r.name, "size_bytes": r.size_bytes}
        for r in records if r.size_bytes > config["max_file_bytes"]
    ]
    duplicate_titles = {
        title: count for title, count in sorted(title_counter.items()) if count > 1
    }
    duplicate_headings = {
        heading: count for heading, count in sorted(heading_counter.items()) if count > 1
    }
    duplicate_bodies = {
        hash_: names for hash_, names in sorted(content_groups.items())
        if len(names) > 1
    }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": str(root.resolve()),
        "config": config,
        "summary": {
            "file_count": len(records),
            "total_bytes": sum(r.size_bytes for r in records),
            "total_lines": sum(r.line_count for r in records),
            "unique_sources": len(source_counter),
            "unique_external_links": len(link_counter),
            "unique_normalized_links": len(normalized_link_counter),
            "files_with_encoding_issues": sum(1 for r in records if r.encoding_issues),
            "duplicate_title_count": len(duplicate_titles),
            "duplicate_heading_count": len(duplicate_headings),
            "duplicate_body_groups": len(duplicate_bodies),
            "oversized_file_count": len(oversized),
            "files_without_timestamp": sum(1 for r in records if not r.update_timestamp),
        },
        "encoding_issue_counts": dict(sorted(issue_counter.items())),
        "duplicate_titles": duplicate_titles,
        "duplicate_headings": duplicate_headings,
        "duplicate_bodies": duplicate_bodies,
        "external_links": dict(sorted(link_counter.items())),
        "normalized_external_links": dict(sorted(normalized_link_counter.items())),
        "source_counts": dict(sorted(source_counter.items())),
        "oversized_files": oversized,
        "files": [asdict(r) for r in records],
    }


def render_markdown(report: dict[str, Any]) -> str:
    """Render a concise human-readable inventory report."""
    s = report["summary"]
    lines = [
        "# Content Inventory Baseline",
        "",
        f"Generated at: `{report['generated_at']}`",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
    ]
    for key, value in s.items():
        lines.append(f"| {key} | {value} |")
    lines += [
        "",
        "## Encoding Anomalies",
        "",
        "| Issue | Count |",
        "| --- | ---: |",
    ]
    for issue, count in report["encoding_issue_counts"].items():
        lines.append(f"| `{issue}` | {count} |")
    if not report["encoding_issue_counts"]:
        lines.append("| (none) | 0 |")

    lines += ["", "## Duplicate Titles", ""]
    if report["duplicate_titles"]:
        for title, count in report["duplicate_titles"].items():
            lines.append(f"- `{title}` ({count} files)")
    else:
        lines.append("None detected.")

    lines += ["", "## Duplicate Body Hashes", ""]
    if report["duplicate_bodies"]:
        for digest, names in report["duplicate_bodies"].items():
            lines.append(f"- `{digest[:12]}`: {', '.join(names)}")
    else:
        lines.append("None detected.")

    lines += ["", "## External Links (top 25 by frequency)", "", "| Link | Files |", "| --- | ---: |"]
    for link, count in sorted(
        report["external_links"].items(), key=lambda kv: (-kv[1], kv[0])
    )[:25]:
        lines.append(f"| `{link}` | {count} |")
    if not report["external_links"]:
        lines.append("| (none) | 0 |")

    lines += ["", "## Oversized Files", ""]
    if report["oversized_files"]:
        for item in report["oversized_files"]:
            lines.append(f"- `{item['name']}` ({item['size_bytes']} bytes)")
    else:
        lines.append("None detected.")

    lines += ["", "## File Details", "", "| File | Bytes | Lines | Source | Issues | Links |", "| --- | ---: | ---: | --- | --- | ---: |"]
    for rec in report["files"]:
        issues = ", ".join(rec["encoding_issues"]) or "-"
        lines.append(
            f"| `{rec['name']}` | {rec['size_bytes']} | {rec['line_count']} | "
            f"{rec['source'] or '-'} | {issues} | {len(rec['links'])} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."),
                        help="Directory containing root Markdown files")
    parser.add_argument("--config", type=Path, default=Path("config/inventory.json"),
                        help="Optional JSON configuration file")
    parser.add_argument("--json-out", type=Path, default=Path("docs/generated/inventory.json"),
                        help="Output path for JSON report")
    parser.add_argument("--md-out", type=Path, default=Path("docs/generated/inventory-report.md"),
                        help="Output path for Markdown report")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        if not args.root.is_dir():
            raise ValueError(f"Root directory does not exist: {args.root}")
        report = scan(args.root, config)
        for out in (args.json_out, args.md_out):
            out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        args.md_out.write_text(render_markdown(report), encoding="utf-8")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"inventory error: {exc}", file=sys.stderr)
        return 1

    print(f"Scanned {report['summary']['file_count']} files -> "
          f"{args.json_out}, {args.md_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
