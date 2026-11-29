"""Unit and CLI tests for scripts/validate_content.py.

Covers schema validation, slug/title uniqueness, path safety, link parsing,
error codes/exit statuses, and fixed fixtures under tests/fixtures/.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "validate_content.py"
FIXTURES = ROOT / "tests" / "fixtures"
TODAY = date(2026, 12, 8)


def load_module():
    spec = importlib.util.spec_from_file_location("validate_content", SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


val = load_module()


def strict_rules() -> dict:
    return val.load_config(ROOT / "config" / "content_rules.json", profile="strict")


def legacy_rules() -> dict:
    return val.load_config(ROOT / "config" / "content_rules.json", profile="legacy")


def codes(errors) -> list[str]:
    return [e.code for e in errors]


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


class ErrorCategoryTests(unittest.TestCase):
    def test_every_error_code_has_category(self):
        self.assertEqual(set(val.ERROR_CATEGORIES), {
            "E_CONFIG_ERROR", "E_EMPTY_FILE", "E_FILE_TOO_LARGE",
            "E_FRONTMATTER_SYNTAX", "E_FRONTMATTER_TYPE", "E_REQUIRED_FIELD",
            "E_TITLE_TOO_LONG", "E_UNKNOWN_TAG", "E_INVALID_DATE", "E_FUTURE_DATE",
            "E_PATH_TRAVERSAL", "E_INVALID_FILENAME", "E_BROKEN_LINK",
            "E_INVALID_LINK", "E_OBFUSCATED_LINK", "E_ENCODING_DECODE",
            "E_ENCODING_NUL", "E_UTF8_BOM", "E_LINE_ENDINGS",
            "E_OBFUSCATED_TEXT", "E_REPLACEMENT_CHAR", "E_DUPLICATE_TITLE",
        })

    def test_error_format_and_dict(self):
        err = val.error_for("E_INVALID_DATE", "a.md", "date", 3, "bad date", "use YYYY-MM-DD")
        self.assertEqual(err.line, 3)
        self.assertIn("[E_INVALID_DATE] a.md:3 (date)", err.format())
        self.assertIn("Fix: use YYYY-MM-DD", err.format())
        self.assertEqual(err.to_dict()["code"], "E_INVALID_DATE")

    def test_error_line_clamped_to_one(self):
        self.assertEqual(val.error_for("E_X", "a.md", "f", -5, "m", "s").line, 1)

    def test_compute_exit_code_categories_and_boolean(self):
        errors = [
            val.error_for("E_EMPTY_FILE", "a.md", "content", 1, "m", "s"),
            val.error_for("E_BROKEN_LINK", "a.md", "links", 4, "m", "s"),
        ]
        report = {"status": "fail", "errors": [e.to_dict() for e in errors]}
        self.assertEqual(val.compute_exit_code(report, [], "group"), val.EXIT_LINK)
        self.assertEqual(val.compute_exit_code(report, [], "boolean"), val.EXIT_SCHEMA)
        self.assertEqual(val.compute_exit_code(report, errors, "group"), val.EXIT_CONFIG)
        self.assertEqual(val.compute_exit_code({"status": "pass", "errors": []}, [], "group"), val.EXIT_OK)


class ConfigTests(unittest.TestCase):
    def test_load_default_profiles(self):
        strict = strict_rules()
        legacy = legacy_rules()
        self.assertTrue(strict["require_front_matter"])
        self.assertFalse(legacy["require_front_matter"])
        self.assertTrue(legacy["allow_crlf"])
        self.assertIsNone(legacy["link"]["allowed_hosts"])
        self.assertEqual(strict["link"]["allowed_schemes"], ["http", "https", "mailto"])
