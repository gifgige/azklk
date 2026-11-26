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

        current_list_key = None
        if ":" not in stripped:
            raise FrontMatterError(line_no, "invalid_syntax", "Expected 'key: value' mapping line")
        key, _, value = stripped.partition(":")
        key = key.strip()
        if not key or not re.fullmatch(r"[A-Za-z0-9_.-]+", key):
            raise FrontMatterError(line_no, "invalid_key", f"Invalid front matter key: {key!r}")
        if key in metadata:
            raise FrontMatterError(line_no, "duplicate_key", f"Duplicate front matter key: {key}")
        value = value.strip()
        if value in ("|", ">"):
            raise FrontMatterError(line_no, "unsupported_block", "Block scalars are not supported")
        if value == "":
            # A block list follows on subsequent indented '- ' lines.
            metadata[key] = []
            current_list_key = key
        elif value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            items = [parse_scalar(part.strip(), line_no) for part in inner.split(",")] if inner else []
            if not all(isinstance(item, str) for item in items):
                raise FrontMatterError(line_no, "invalid_list", "Inline list items must be plain strings")
            metadata[key] = [item.strip() for item in items if item.strip()]
        elif value.startswith("{") or value.startswith("&") or value.startswith("*"):
            raise FrontMatterError(line_no, "unsupported_yaml", "Nested mappings and anchors are not supported")
        else:
            parsed = parse_scalar(value, line_no)
            if not isinstance(parsed, str):
                raise FrontMatterError(line_no, "invalid_scalar", "Scalar value must be plain text or quoted string")
            metadata[key] = parsed
        field_lines[key] = line_no
        idx += 1

    if current_list_key is not None and not metadata[current_list_key]:
        raise FrontMatterError(
            field_lines[current_list_key], "empty_list", f"Key '{current_list_key}' has an empty list value"
        )
    return metadata, {"fields": field_lines, "items": tag_item_lines}, end + 2


def parse_scalar(value: str, line_no: int) -> str | None:
    """Parse a single quoted or unquoted scalar, rejecting YAML collection syntax."""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    if value.startswith(("{", "[", "- ")) or value in ("null", "~"):
        raise FrontMatterError(line_no, "invalid_scalar", f"Unsupported scalar value: {value!r}")
    return value


def error_for(code: str, rel_file: str, field: str, line: int, message: str, suggestion: str) -> ValidationError:
    return ValidationError(code=code, file=rel_file, field=field, line=max(1, line), message=message, suggestion=suggestion)


def validate_path_traversal(raw_path: str, root: Path) -> list[ValidationError]:
    """Validate a user-supplied relative path against traversal outside root."""
    errors: list[ValidationError] = []
    if "\x00" in raw_path:
        errors.append(error_for(
            "E_PATH_TRAVERSAL", raw_path, "path", 1,
            "Path contains a NUL byte",
            "Remove NUL bytes and pass a normal relative path.",
        ))
        return errors
    normalized = unquote(raw_path)
    parts = re.split(r"[/\\]+", normalized)
    if (
        ".." in parts
        or raw_path.startswith(("/", "\\"))
        or re.match(r"^[A-Za-z]:", raw_path)
        or "\\" in raw_path
    ):
        errors.append(error_for(
            "E_PATH_TRAVERSAL", raw_path, "path", 1,
            "Path escapes the content root or uses unsupported absolute/backslash notation",
            "Use a relative POSIX path inside the root without '..' segments.",
        ))
        return errors
    try:
        candidate = (root / normalized).resolve()
        root_resolved = root.resolve()
        if not candidate.is_relative_to(root_resolved):
            errors.append(error_for(
                "E_PATH_TRAVERSAL", raw_path, "path", 1,
                "Resolved path lies outside the content root (symlink escape)",
                "Remove symlinks pointing outside the root or relocate the file inside it.",
            ))
    except OSError as exc:
        errors.append(error_for(
            "E_PATH_TRAVERSAL", raw_path, "path", 1,
            f"Cannot resolve path: {exc}",
            "Provide an existing path with no symlink loops.",
        ))
    return errors


def extract_links(text: str) -> list[tuple[str, int, str]]:
    """Return ``(target, line, kind)`` for Markdown, reference, and bare links."""
    found: list[tuple[str, int, str]] = []
    ref_defs: dict[str, str] = {}
    body_lines = text.splitlines()
    for line in body_lines:
        for match in REF_DEF_PATTERN.finditer(line):
            ref_defs[match.group(1).casefold()] = match.group(2)
    for line_no, line in enumerate(body_lines, start=1):
        for _, target in MD_LINK_PATTERN.findall(line):
            found.append((target.strip(), line_no, "inline"))
        for label, ref in REF_USE_PATTERN.findall(line):
            key = (ref or label).casefold()
            target = ref_defs.get(key)
            if target is None:
                found.append(("", line_no, "unresolved_ref"))
            else:
                found.append((target.strip(), line_no, "reference"))
    for match in URL_PATTERN.finditer(text):
        target = match.group(0).rstrip(".,;:!?")
        found.append((target, line_of(text, match.start()), "bare"))
    return found


def validate_link(
    target: str,
    kind: str,
    line: int,
    rel_file: str,
    file_path: Path,
    rules: dict[str, Any],
) -> list[ValidationError]:
    """Validate one link target for syntax, obfuscation, traversal, and existence."""
    link_rules = rules.get("link", {})
    errors: list[ValidationError] = []
    field = "links"
    if kind == "unresolved_ref":
        return [error_for(
            "E_BROKEN_LINK", rel_file, field, line,
            "Reference-style link has no matching '[label]: url' definition",
            "Add a reference definition or convert it to an inline link.",
        )]
    if not target:
        return [error_for(
            "E_INVALID_LINK", rel_file, field, line,
            "Link target is empty",
            "Remove the empty link or supply a valid URL/path.",
        )]
    if link_rules.get("check_obfuscated_hosts", True) and has_obfuscation(target):
        return [error_for(
            "E_OBFUSCATED_LINK", rel_file, field, line,
            f"Link uses obfuscated Unicode characters: {target!r}",
            "Normalize the link with NFKD/NFKC folding and remove combining or zero-width marks.",
        )]
    clean_target = normalize_obfuscated(target)
    if clean_target.startswith(("http://", "https://", "mailto:", "ftp://")):
        parsed = urlsplit(clean_target)
        schemes = link_rules.get("allowed_schemes")
        if schemes is not None and parsed.scheme.lower() not in {s.lower() for s in schemes}:
            return [error_for(
                "E_INVALID_LINK", rel_file, field, line,
                f"Unsupported link scheme '{parsed.scheme}' in {clean_target!r}",
                f"Use one of: {', '.join(schemes)}.",
            )]
        host = (parsed.hostname or "").lower()
        if not host:
            return [error_for(
                "E_INVALID_LINK", rel_file, field, line,
                f"URL has no host: {clean_target!r}",
                "Supply a complete URL with a valid hostname.",
            )]
        hosts = link_rules.get("allowed_hosts")
        if hosts is not None:
            allowed = {str(h).lower() for h in hosts}
            if host not in allowed:
                return [error_for(
                    "E_BROKEN_LINK", rel_file, field, line,
                    f"Link host '{host}' is not in the allowed host list",
                    f"Replace with an allowed host ({', '.join(sorted(allowed))}) or update config/content_rules.json.",
                )]
        return []

    if clean_target.startswith("#"):
        return []
    decoded_target = unquote(clean_target.split("#", 1)[0].split("?", 1)[0])
    parts = re.split(r"[/\\]+", decoded_target)
    if (
        ".." in parts
        or decoded_target.startswith(("/", "\\"))
        or re.match(r"^[A-Za-z]:", decoded_target)
        or "\x00" in decoded_target
    ):
        return [error_for(
            "E_PATH_TRAVERSAL", rel_file, field, line,
            f"Local link escapes the content root: {target!r}",
            "Use a relative POSIX path within the content root without '..' segments.",
        )]
    if not link_rules.get("allow_relative_links", True):
        return [error_for(
            "E_INVALID_LINK", rel_file, field, line,
            f"Relative link is not permitted: {target!r}",
            "Convert to an allowed absolute URL inside allowed_hosts.",
        )]
    if link_rules.get("require_local_targets", True):
        candidate = (file_path.parent / decoded_target).resolve() if decoded_target else file_path.parent.resolve()
        if not candidate.exists():
            return [error_for(
                "E_BROKEN_LINK", rel_file, field, line,
                f"Local link target does not exist: {target!r}",
                "Create the target file or fix the relative path so it resolves inside the content root.",
            )]
    return []


def select_title(
    text: str,
    front_matter: dict[str, Any],
    field_lines: dict[str, int],
    filename: str,
    body_start: int,
    rules: dict[str, Any],
) -> tuple[str, int]:
    """Select the primary title (and its 1-based line) per configured precedence."""
    lines = text.splitlines()
    heading: tuple[str, int] | None = None
    for line_no, line in enumerate(lines, start=1):
        if line_no < body_start:
            continue
        match = HEADING_PATTERN.match(line)
        if match:
            heading = (match.group(2).strip(), line_no)
            break
    filename_title = parse_filename(filename)
    candidates: dict[str, tuple[str, int]] = {
        "front_matter": (str(front_matter["title"]).strip(), field_lines.get("title", 1))
        if front_matter.get("title") else ("", 1),
        "heading": heading or ("", 1),
        "filename": (filename_title, 1) if filename_title else ("", 1),
    }
    for source in rules.get("title_sources", ["front_matter", "heading", "filename"]):
        title, line_no = candidates.get(source, ("", 1))
        if title:
            return title, line_no
    return ("", 1)


def validate_file(
    file_path: Path,
    root: Path,
    rules: dict[str, Any],
    today: date | None = None,
) -> list[ValidationError]:
    """Validate a single Markdown file and return all findings."""
    today = today or date.today()
    rel_file = file_path.relative_to(root).as_posix() if file_path.is_relative_to(root) else file_path.name
    errors: list[ValidationError] = []

    if file_path.name != "." and any(ch in UNSAFE_FILENAME_CHARS or ord(ch) < 32 for ch in file_path.name):
        errors.append(error_for(
            "E_INVALID_FILENAME", rel_file, "filename", 1,
            f"Filename contains unsafe characters: {file_path.name!r}",
            "Rename the file using only safe Unicode letters, digits, spaces, '-' and '_'.",
        ))

    try:
        raw = file_path.read_bytes()
    except OSError as exc:
        return [error_for(
            "E_PATH_TRAVERSAL", rel_file, "file", 1,
            f"Cannot read file: {exc}",
            "Check the path and file permissions before re-running validation.",
        )]
    if len(raw) > rules["max_file_bytes"]:
        errors.append(error_for(
            "E_FILE_TOO_LARGE", rel_file, "size", 1,
            f"File exceeds {rules['max_file_bytes']} bytes ({len(raw)} bytes)",
            "Split oversized content into smaller documents or raise max_file_bytes in config.",
        ))
    if not raw.strip():
        errors.append(error_for(
            "E_EMPTY_FILE", rel_file, "content", 1,
            "File is empty or contains only whitespace",
            "Add valid front matter and body content, or remove the empty file.",
        ))
        return errors

    text, anomalies = decode_content(raw, rules["encoding"])
    for code, line, message in anomalies:
        if code == "E_UTF8_BOM" and rules.get("allow_bom", False):
            continue
        if code == "E_LINE_ENDINGS" and rules.get("allow_crlf", False):
            continue
        if code == "E_OBFUSCATED_TEXT" and rules.get("allow_obfuscated_characters", False):
            continue
        suggestions = {
            "E_UTF8_BOM": "Save the file without a UTF-8 BOM.",
            "E_LINE_ENDINGS": "Normalize line endings to LF.",
            "E_ENCODING_DECODE": f"Re-encode the file as {rules['encoding']}.",
            "E_ENCODING_NUL": "Remove NUL bytes from the file.",
            "E_REPLACEMENT_CHAR": "Repair invalid byte sequences so no U+FFFD characters remain.",
            "E_OBFUSCATED_TEXT": "Strip combining marks and zero-width characters.",
        }
        errors.append(error_for(code, rel_file, "encoding", line, message, suggestions[code]))

    if not rules.get("allow_obfuscated_characters", False):
        for line_no, line in enumerate(text.splitlines(), start=1):
            if has_obfuscation(line):
                errors.append(error_for(
                    "E_OBFUSCATED_TEXT", rel_file, "encoding", line_no,
                    "Line contains obfuscated or zero-width Unicode characters",
                    "Apply NFKD/NFKC normalization and strip zero-width/combining marks.",
                ))
                break

    body_start = 1
    front_matter: dict[str, Any] = {}
    field_lines: dict[str, int] = {}
    item_lines: dict[str, int] = {}
    if rules.get("require_front_matter", True):
        try:
            front_matter, positions, body_start = parse_front_matter(text)
            field_lines = positions["fields"]
            item_lines = positions["items"]
        except FrontMatterError as exc:
            code = {
                "missing_delimiter": "E_FRONTMATTER_SYNTAX",
                "unclosed_delimiter": "E_FRONTMATTER_SYNTAX",
                "empty_block": "E_FRONTMATTER_SYNTAX",
                "invalid_syntax": "E_FRONTMATTER_SYNTAX",
                "invalid_key": "E_FRONTMATTER_SYNTAX",
                "tab_indentation": "E_FRONTMATTER_SYNTAX",
                "unsupported_block": "E_FRONTMATTER_SYNTAX",
                "unsupported_yaml": "E_FRONTMATTER_SYNTAX",
                "invalid_list": "E_FRONTMATTER_TYPE",
                "invalid_scalar": "E_FRONTMATTER_TYPE",
                "duplicate_key": "E_FRONTMATTER_SYNTAX",
                "empty_list": "E_FRONTMATTER_TYPE",
            }.get(exc.reason, "E_FRONTMATTER_SYNTAX")
            errors.append(error_for(
                code, rel_file, "front_matter", exc.line, exc.detail,
                "Use a YAML front matter block delimited by '---' with plain 'key: value' lines.",
            ))
    elif text.startswith("---\n"):
        try:
            front_matter, positions, body_start = parse_front_matter(text)
            field_lines = positions["fields"]
            item_lines = positions["items"]
        except FrontMatterError as exc:
            errors.append(error_for(
                "E_FRONTMATTER_SYNTAX", rel_file, "front_matter", exc.line, exc.detail,
                "Fix the front matter delimiters and mapping lines, or remove the leading '---'.",
            ))

    for field in rules.get("required_front_matter", []):
        if field not in front_matter or front_matter[field] in ("", [], None):
            errors.append(error_for(
                "E_REQUIRED_FIELD", rel_file, str(field), 1,
                f"Required front matter field '{field}' is missing or empty",
                f"Add '{field}: ...' to the front matter block at the top of the file.",
            ))

    max_title = rules["max_title_chars"]
    chosen_title, chosen_line = select_title(text, front_matter, field_lines, file_path.name, body_start, rules)

    if len(chosen_title) > max_title:
        errors.append(error_for(
            "E_TITLE_TOO_LONG", rel_file, "title", chosen_line,
            f"Title has {len(chosen_title)} characters (limit {max_title})",
            f"Shorten the title to {max_title} characters or fewer.",
        ))

    allowed_tags = {str(tag).strip().casefold() for tag in rules.get("allowed_tags", [])}
    raw_tags = front_matter.get("tags", [])
    if isinstance(raw_tags, str):
        tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
    elif isinstance(raw_tags, list):
        tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    else:
        tags = []
        errors.append(error_for(
            "E_FRONTMATTER_TYPE", rel_file, "tags", field_lines.get("tags", 1),
            "Field 'tags' must be a list of strings or comma-separated string",
            "Use 'tags: [finance, guide]' or a YAML '- tag' list.",
        ))
    for tag in tags:
        if tag.casefold() not in allowed_tags:
            errors.append(error_for(
                "E_UNKNOWN_TAG", rel_file, "tags", item_lines.get(tag, field_lines.get("tags", 1)),
                f"Tag '{tag}' is not in allowed_tags",
                f"Replace with an allowed tag ({', '.join(sorted(allowed_tags))}) or update config/content_rules.json.",
            ))

    date_value = front_matter.get("date")
    if date_value is not None:
        date_line = field_lines.get("date", 1)
        parsed_date = None
        if isinstance(date_value, date) and not isinstance(date_value, datetime):
            parsed_date = date_value
        elif isinstance(date_value, str):
            try:
                parsed_date = datetime.strptime(date_value.strip(), rules["date_format"]).date()
            except ValueError:
                parsed_date = None
        if parsed_date is None:
            errors.append(error_for(
                "E_INVALID_DATE", rel_file, "date", date_line,
                f"Date {date_value!r} does not match '{rules['date_format']}' or is not a calendar date",
                f"Use a valid calendar date formatted as '{rules['date_format']}'.",
            ))
        elif not rules.get("allow_future_dates", False) and parsed_date > today:
            errors.append(error_for(
                "E_FUTURE_DATE", rel_file, "date", date_line,
                f"Date {parsed_date.isoformat()} is in the future (today: {today.isoformat()})",
                "Set 'date' to the actual publication date or enable allow_future_dates.",
            ))
    elif rules.get("check_inline_date", False):
        for line_no, line in enumerate(text.splitlines(), start=1):
            match = INLINE_DATE_PATTERN.search(line)
            if match:
                y, m, d = (int(part) for part in match.groups())
                try:
                    inline_date = date(y, m, d)
                except ValueError:
                    errors.append(error_for(
                        "E_INVALID_DATE", rel_file, "date", line_no,
                        f"Inline date '{match.group(0)}' is not a valid calendar date",
                        "Correct the year/month/day in the 更新时间 marker.",
                    ))
                else:
                    if not rules.get("allow_future_dates", False) and inline_date > today:
                        errors.append(error_for(
                            "E_FUTURE_DATE", rel_file, "date", line_no,
                            f"Inline date {inline_date.isoformat()} is in the future",
                            "Correct the 更新时间 marker to a date on or before today.",
                        ))
                break

    for target, line_no, kind in extract_links(text):
        errors.extend(validate_link(target, kind, line_no, rel_file, file_path, rules))

    return errors


def validate_files(
    paths: list[Path],
    root: Path,
    rules: dict[str, Any],
    today: date | None = None,
    path_errors: list[ValidationError] | None = None,
) -> dict[str, Any]:
    """Validate a list of files, including cross-file duplicate title checks."""
    today = today or date.today()
    all_errors: list[ValidationError] = []
    seen_titles: dict[str, tuple[str, str]] = {}
    for path in paths:
        file_errors = validate_file(path, root, rules, today=today)
        if rules.get("duplicate_title_scope") == "primary":
            key = find_primary_title(path, rules)
            if key:
                if key in seen_titles:
                    first_file, first_title = seen_titles[key]
                    line = next((e.line for e in file_errors if e.field == "title"), 1)
                    all_errors.append(error_for(
                        "E_DUPLICATE_TITLE", path.relative_to(root).as_posix()
                        if path.is_relative_to(root) else path.name,
                        "title", line,
                        f"Title {first_title!r} duplicates {first_file}",
                        "Make each document title unique or set duplicate_title_scope to 'none'.",
                    ))
                else:
                    seen_titles[key] = (
                        path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name,
                        key,
                    )
        all_errors.extend(file_errors)
    all_errors.sort(key=lambda e: (e.file, e.line, e.code, e.field))
    by_code: dict[str, int] = {}
    for err in all_errors:
        by_code[err.code] = by_code.get(err.code, 0) + 1
    if path_errors:
        all_errors = list(path_errors) + all_errors
        for err in path_errors:
            by_code[err.code] = by_code.get(err.code, 0) + 1
    report: dict[str, Any] = {
        "status": "pass" if not all_errors else "fail",
        "files_checked": len(paths),
        "error_count": len(all_errors),
        "error_counts_by_code": dict(sorted(by_code.items())),
        "errors": [e.to_dict() for e in all_errors],
    }
    return report


def find_primary_title(path: Path, rules: dict[str, Any]) -> str | None:
    """Compute the normalized primary title used for duplicate detection."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    text, _ = decode_content(raw, rules["encoding"])
    front_matter: dict[str, Any] = {}
    field_lines: dict[str, int] = {}
    body_start = 1
    if text.startswith("---\n"):
        try:
            front_matter, positions, body_start = parse_front_matter(text)
            field_lines = positions["fields"]
        except FrontMatterError:
            pass
    title, _ = select_title(text, front_matter, field_lines, path.name, body_start, rules)
    key = " ".join(title.split()).casefold()
    return key or None


def render_text(report: dict[str, Any]) -> str:
    """Render a deterministic human-readable validation report."""
    lines = [
        "# Validation Report",
        "",
        f"Status: {report['status'].upper()}",
        f"Files checked: {report['files_checked']}",
        f"Errors: {report['error_count']}",
        "",
    ]
    if report["error_counts_by_code"]:
        lines += ["## Counts by Code", ""]
        for code, count in report["error_counts_by_code"].items():
            lines.append(f"- {code}: {count}")
        lines += ["", "## Findings", ""]
        for err in report["errors"]:
            lines.append(
                f"[{err['code']}] {err['file']}:{err['line']} ({err['field']}): "
                f"{err['message']} | Fix: {err['suggestion']}"
            )
    return "\n".join(lines) + "\n"


def collect_files(root: Path, rules: dict[str, Any], explicit: list[str] | None) -> tuple[list[Path], list[ValidationError]]:
    """Resolve target files and collect path-level errors."""
    errors: list[ValidationError] = []
    if explicit:
        files: list[Path] = []
        for raw in explicit:
            errors.extend(validate_path_traversal(raw, root))
            candidate = root / raw
            if candidate.is_file():
                files.append(candidate)
            else:
                errors.append(error_for(
                    "E_PATH_TRAVERSAL", raw, "path", 1,
                    "Target file does not exist",
                    "Pass a path to an existing Markdown file inside the root.",
                ))
        return sorted(set(files), key=lambda p: p.as_posix()), errors
    if not root.is_dir():
        errors.append(error_for(
            "E_PATH_TRAVERSAL", str(root), "path", 1,
            f"Root directory does not exist: {root}",
            "Create the root directory or pass an existing --root.",
        ))
        return [], errors
    return sorted(root.glob(rules["include_pattern"])), errors


def compute_exit_code(report: dict[str, Any], errors: list[ValidationError], mode: str) -> int:
    """Compute a scriptable process exit status."""
    if errors:
        return EXIT_CONFIG
    if mode == "boolean":
        return EXIT_SCHEMA if report["status"] == "fail" else EXIT_OK
    codes = [
        ERROR_CATEGORIES.get(
            entry.get("code") if isinstance(entry, dict) else entry.code,
            EXIT_SCHEMA,
        )
        for entry in report["errors"]
    ]
    return max(codes) if codes else EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Markdown content against config/content_rules.json")
    parser.add_argument("--root", default=".", help="Content root directory (default: current directory)")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="Rules JSON file")
    parser.add_argument("--profile", default="strict", choices=["strict", "legacy"], help="Rules profile")
    parser.add_argument("--path", action="append", default=[], help="Explicit relative file path(s) to validate")
    parser.add_argument("--format", default="text", choices=["text", "json"], help="Report format on stdout")
    parser.add_argument("--json-out", type=Path, default=None, help="Write JSON report to this file")
    parser.add_argument(
        "--exit-mode", default="group", choices=["group", "boolean"],
        help="'group' returns the category exit code; 'boolean' returns 4 for any validation failure",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress stdout report (JSON output still written)")
    args = parser.parse_args(argv)

    try:
        rules = load_config(args.config, profile=args.profile)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    root = Path(args.root)
    files, path_errors = collect_files(root, rules, args.path or None)
    report = validate_files(files, root, rules, path_errors=path_errors)

    if args.json_out is not None:
        try:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"output error: {exc}", file=sys.stderr)
            return EXIT_CONFIG

    if not args.quiet:
        output = json.dumps(report, ensure_ascii=False, indent=2) if args.format == "json" else render_text(report)
        print(output, end="")
    return compute_exit_code(report, path_errors, args.exit_mode)


if __name__ == "__main__":
    sys.exit(main())
