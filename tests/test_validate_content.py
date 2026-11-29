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

    def test_missing_config_raises(self):
        with self.assertRaises(val.ConfigError):
            val.load_config(FIXTURES / "does-not-exist.json")

    def test_invalid_json_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(val.ConfigError):
                val.load_config(path)

    def test_non_object_and_bad_types_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.json"
            base = strict_rules()
            for invalid in ([], {**base, "max_title_chars": 0}, {**base, "allowed_tags": "finance"},
                            {**base, "encoding": ""}, {**base, "link": []},
                            {**base, "required_front_matter": "title"}):
                path.write_text(json.dumps(invalid), encoding="utf-8")
                with self.assertRaises(val.ConfigError):
                    val.load_config(path)

    def test_unknown_profile_raises(self):
        with self.assertRaises(val.ConfigError):
            val.load_config(ROOT / "config" / "content_rules.json", profile="nonexistent")


class FrontMatterAndSchemaTests(unittest.TestCase):
    def test_parse_front_matter_scalars_and_inline_lists(self):
        text = "---\ntitle: 'A: B'\ndate: 2026-05-20\ntags: [finance, guide]\n---\n\n# A: B\n"
        meta, positions, body_start = val.parse_front_matter(text)
        self.assertEqual(meta["title"], "A: B")
        self.assertEqual(meta["tags"], ["finance", "guide"])
        self.assertEqual(positions["fields"]["date"], 3)
        self.assertEqual(positions["items"]["guide"], 4)
        self.assertEqual(body_start, 6)

    def test_parse_front_matter_block_list(self):
        text = "---\ntags:\n  - finance\n  - guide\n---\n\nbody\n"
        meta, positions, _ = val.parse_front_matter(text)
        self.assertEqual(meta["tags"], ["finance", "guide"])
        self.assertEqual(positions["items"]["guide"], 4)

    def test_parse_front_matter_rejects_bad_syntax(self):
        cases = [
            ("no delimiter\n", "missing_delimiter"),
            ("---\ntitle: x\n", "unclosed_delimiter"),
            ("---\n---\n", "empty_block"),
            ("---\ntitle\tdate: x\n---\n", "tab_indentation"),
            ("---\n- orphan\n---\n", "invalid_list"),
            ("---\ntitle: x\ntitle: y\n---\n", "duplicate_key"),
            ("---\ntitle: |\n  x\n---\n", "unsupported_block"),
            ("---\ntitle: &anchor\n---\n", "unsupported_yaml"),
            ("---\ntitle: {a: b}\n---\n", "invalid_scalar"),
            ("---\ntags:\n---\n", "empty_list"),
            ("---\nnot a mapping\n---\n", "invalid_syntax"),
            ("---\n1bad: value\n---\n", "invalid_key"),
        ]
        for text, reason in cases:
            with self.subTest(reason=reason):
                with self.assertRaises(val.FrontMatterError) as ctx:
                    val.parse_front_matter(text)
                self.assertEqual(ctx.exception.reason, reason)

    def test_valid_fixture_passes_strict(self):
        rules = strict_rules()
        errors = val.validate_files(
            [FIXTURES / "valid" / "article.md", FIXTURES / "valid" / "appendix.md"],
            FIXTURES / "valid", rules, today=TODAY,
        )
        self.assertEqual(errors["status"], "pass", errors["errors"])
        self.assertEqual(errors["error_count"], 0)
        self.assertEqual(errors["files_checked"], 2)

    def test_empty_file_fixture(self):
        rules = strict_rules()
        for name in ("blank.md", "whitespace.md"):
            with self.subTest(name=name):
                path = FIXTURES / "empty" / name
                errors = val.validate_file(path, FIXTURES / "empty", rules, today=TODAY)
                self.assertIn("E_EMPTY_FILE", codes(errors))
                self.assertEqual(errors[0].line, 1)

    def test_invalid_date_fixtures(self):
        rules = strict_rules()
        expectations = {
            "impossible.md": "E_INVALID_DATE",
            "wrong_format.md": "E_INVALID_DATE",
            "future.md": "E_FUTURE_DATE",
        }
        for name, expected in expectations.items():
            with self.subTest(name=name):
                errors = val.validate_file(
                    FIXTURES / "bad_date" / name, FIXTURES / "bad_date", rules, today=TODAY,
                )
                self.assertIn(expected, codes(errors))

    def test_required_fields_and_title_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.md").write_text("---\ntitle: x\n---\nbody\n", encoding="utf-8")
            errors = val.validate_file(root / "a.md", root, strict_rules(), today=TODAY)
            self.assertEqual(codes(errors).count("E_REQUIRED_FIELD"), 2)
            (root / "long.md").write_text(
                "---\ntitle: " + "标" * 90 + "\ndate: 2026-05-20\ntags: [guide]\n---\nbody\n",
                encoding="utf-8",
            )
            errors = val.validate_file(root / "long.md", root, strict_rules(), today=TODAY)
            self.assertIn("E_TITLE_TOO_LONG", codes(errors))

    def test_unknown_tag_and_legacy_type_field(self):
        rules = strict_rules()
        errors = val.validate_file(
            FIXTURES / "bad_schema" / "unknown_tag.md", FIXTURES / "bad_schema", rules, today=TODAY,
        )
        self.assertIn("E_UNKNOWN_TAG", codes(errors))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scalar-tags.md").write_text(
                "---\ntitle: t\ndate: 2026-05-20\ntags: 123\n---\nbody\n", encoding="utf-8"
            )
            errors = val.validate_file(root / "scalar-tags.md", root, rules, today=TODAY)
            self.assertIn("E_FRONTMATTER_TYPE", codes(errors))

    def test_bad_front_matter_fixtures(self):
        rules = strict_rules()
        for name, expected in (("duplicate_key.md", "E_FRONTMATTER_SYNTAX"),
                               ("unclosed.md", "E_FRONTMATTER_SYNTAX")):
            with self.subTest(name=name):
                errors = val.validate_file(
                    FIXTURES / "bad_front_matter" / name,
                    FIXTURES / "bad_front_matter", rules, today=TODAY,
                )
                self.assertIn(expected, codes(errors))

    def test_inline_date_in_legacy_profile(self):
        rules = legacy_rules()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "inline-bad.md").write_text("更新时间：2026年02月30日\n", encoding="utf-8")
            errors = val.validate_file(root / "inline-bad.md", root, rules, today=TODAY)
            self.assertIn("E_INVALID_DATE", codes(errors))
            (root / "inline-future.md").write_text("更新时间：2099年01月01日\n", encoding="utf-8")
            errors = val.validate_file(root / "inline-future.md", root, rules, today=TODAY)
            self.assertIn("E_FUTURE_DATE", codes(errors))

    def test_select_title_precedence(self):
        rules = strict_rules()
        text = "---\ntitle: FM Title\ndate: 2026-05-20\ntags: [guide]\n---\n\n# Heading Title\n"
        positions = {"title": 2}
        self.assertEqual(
            val.select_title(text, {"title": "FM Title"}, positions, "file--src.md", 5, rules),
            ("FM Title", 2),
        )
        rules["title_sources"] = ["heading", "filename", "front_matter"]
        self.assertEqual(
            val.select_title(text, {"title": "FM Title"}, positions, "file--src.md", 5, rules),
            ("Heading Title", 5),
        )


class PathSafetyTests(unittest.TestCase):
    def test_path_traversal_variants(self):
        root = FIXTURES / "valid"
        cases = ["../outside.md", "a/../../outside.md", "/etc/passwd", "C:\\secret.md",
                 "sub\\file.md", "a%2F..%2Fb.md", "bad\x00name.md"]
        for raw in cases:
            with self.subTest(raw=raw):
                errors = val.validate_path_traversal(raw, root)
                self.assertIn("E_PATH_TRAVERSAL", codes(errors))

    def test_safe_relative_path_passes(self):
        errors = val.validate_path_traversal("article.md", FIXTURES / "valid")
        self.assertEqual(errors, [])
        errors = val.validate_path_traversal("nested/article.md", FIXTURES / "valid")
        self.assertEqual(errors, [])

    def test_symlink_escape_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            root.mkdir()
            outside = Path(tmp) / "outside.md"
            outside.write_text("secret", encoding="utf-8")
            (root / "escape.md").symlink_to(outside)
            errors = val.validate_path_traversal("escape.md", root)
            self.assertIn("E_PATH_TRAVERSAL", codes(errors))

    def test_invalid_filename_fixture(self):
        directory = FIXTURES / "bad_filename"
        name = "bad:name?.md"
        target = directory / name
        if target.exists():
            errors = val.validate_file(target, directory, strict_rules(), today=TODAY)
            self.assertIn("E_INVALID_FILENAME", codes(errors))
        else:
            # Windows forbids ':' and '?' in filenames; exercise the same check
            # via a temporary path object without touching the filesystem.
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.assertIn("E_INVALID_FILENAME",
                              codes(val.validate_file(root / name, root, strict_rules(), today=TODAY)))

    def test_collect_files_reports_missing_explicit_path(self):
        files, errors = val.collect_files(FIXTURES / "valid", strict_rules(), ["missing.md"])
        self.assertEqual(files, [])
        self.assertEqual(codes(errors), ["E_PATH_TRAVERSAL"])
        files, errors = val.collect_files(FIXTURES / "nonexistent", strict_rules(), None)
        self.assertEqual(files, [])
        self.assertEqual(codes(errors), ["E_PATH_TRAVERSAL"])


class LinkParsingTests(unittest.TestCase):
    def test_extract_inline_reference_and_bare_links(self):
        text = (
            "See [inline](https://example.com/a) and [ref][docs] and [shortcut].\n"
            "Bare http://example.com/b.\n"
            "[docs]: https://example.com/c\n"
            "[shortcut]: https://example.com/d\n"
        )
        links = val.extract_links(text)
        self.assertIn(("https://example.com/a", 1, "inline"), links)
        self.assertIn(("https://example.com/c", 1, "reference"), links)
        self.assertIn(("https://example.com/d", 1, "reference"), links)
        self.assertIn(("http://example.com/b", 2, "bare"), links)

    def test_extract_unresolved_reference(self):
        links = val.extract_links("[missing][nope]\n")
        self.assertIn(("", 1, "unresolved_ref"), links)

    def test_validate_link_cases(self):
        rules = strict_rules()
        path = FIXTURES / "valid" / "article.md"
        rel = "valid/article.md"
        self.assertEqual(val.validate_link("https://example.com/ok", "inline", 2, rel, path, rules), [])
        self.assertIn("E_BROKEN_LINK", codes(val.validate_link("", "inline", 2, rel, path, rules)))
        self.assertIn("E_BROKEN_LINK", codes(val.validate_link("", "unresolved_ref", 2, rel, path, rules)))
        self.assertIn("E_INVALID_LINK", codes(val.validate_link("ftp://example.com/f", "inline", 2, rel, path, rules)))
        self.assertIn("E_INVALID_LINK", codes(val.validate_link("https://", "bare", 2, rel, path, rules)))
        self.assertIn("E_BROKEN_LINK", codes(val.validate_link(
            "https://disallowed.invalid/x", "inline", 2, rel, path, rules)))
        self.assertIn("E_PATH_TRAVERSAL", codes(val.validate_link(
            "../outside.md", "inline", 2, rel, path, rules)))
        self.assertIn("E_BROKEN_LINK", codes(val.validate_link(
            "missing.md", "inline", 2, rel, path, rules)))
        self.assertEqual(val.validate_link("appendix.md", "inline", 2, rel, path, rules), [])
        self.assertEqual(val.validate_link("#section", "inline", 2, rel, path, rules), [])

    def test_broken_link_fixtures(self):
        rules = strict_rules()
        for name, expected in (
            ("unresolved_ref.md", "E_BROKEN_LINK"),
            ("bad_targets.md", "E_INVALID_LINK"),
            ("local_targets.md", "E_PATH_TRAVERSAL"),
        ):
            with self.subTest(name=name):
                errors = val.validate_file(
                    FIXTURES / "broken_links" / name, FIXTURES / "broken_links", rules, today=TODAY,
                )
                self.assertIn(expected, codes(errors))
                self.assertTrue(all(err.field == "links" for err in errors))

    def test_obfuscated_link_fixture(self):
        rules = strict_rules()
        errors = val.validate_file(
            FIXTURES / "obfuscated_link" / "obfuscated.md",
            FIXTURES / "obfuscated_link", rules, today=TODAY,
        )
        self.assertIn("E_OBFUSCATED_LINK", codes(errors))
        self.assertIn("E_OBFUSCATED_TEXT", codes(errors))
        # Legacy profile tolerates obfuscation in both links and body text.
        legacy_errors = val.validate_file(
            FIXTURES / "obfuscated_link" / "obfuscated.md",
            FIXTURES / "obfuscated_link", legacy_rules(), today=TODAY,
        )
        self.assertNotIn("E_OBFUSCATED_LINK", codes(legacy_errors))

    def test_normalize_obfuscated_helpers(self):
        self.assertEqual(val.normalize_obfuscated("H\u0332F\u0332.C\u0332C\u0332"), "HF.CC")
        self.assertTrue(val.has_obfuscation("https://e\u200bxample.com"))
        self.assertFalse(val.has_obfuscation("https://example.com"))


class EncodingTests(unittest.TestCase):
    def test_decode_bom_crlf_nul_and_invalid_bytes(self):
        raw = b"\xef\xbb\xbf---\r\ntitle: x\r\n---\r\n\x00\xff"
        text, anomalies = val.decode_content(raw, "utf-8")
        found = {code for code, _, _ in anomalies}
        self.assertEqual(found, {
            "E_UTF8_BOM", "E_LINE_ENDINGS", "E_ENCODING_NUL",
            "E_ENCODING_DECODE", "E_REPLACEMENT_CHAR",
        })
        self.assertIn("\ufffd", text)

    def test_oversized_file_flag(self):
        rules = strict_rules()
        rules["max_file_bytes"] = 10
        errors = val.validate_file(FIXTURES / "valid" / "article.md", FIXTURES / "valid", rules, today=TODAY)
        self.assertIn("E_FILE_TOO_LARGE", codes(errors))

    def test_allow_bom_and_crlf_overrides(self):
        rules = strict_rules()
        rules["allow_bom"] = True
        rules["allow_crlf"] = True
        _, anomalies = val.decode_content(b"\xef\xbb\xbfline1\r\n", "utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "a.md"
            target.write_bytes(b"\xef\xbb\xbf---\r\ntitle: x\r\ndate: 2026-05-20\r\ntags: [guide]\r\n---\r\nbody\r\n")
            errors = val.validate_file(target, root, rules, today=TODAY)
        self.assertIn("E_UTF8_BOM", {c for c, _, _ in anomalies})
        self.assertNotIn("E_UTF8_BOM", codes(errors))
        self.assertNotIn("E_LINE_ENDINGS", codes(errors))


class DuplicateTitleTests(unittest.TestCase):
    def test_duplicate_title_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = (FIXTURES / "valid" / "article.md").read_text(encoding="utf-8")
            second = (FIXTURES / "duplicate_title" / "second.md").read_text(encoding="utf-8")
            (root / "first.md").write_text(first, encoding="utf-8")
            (root / "second.md").write_text(second, encoding="utf-8")
            (root / "appendix.md").write_text(
                (FIXTURES / "valid" / "appendix.md").read_text(encoding="utf-8"), encoding="utf-8"
            )
            report = val.validate_files(sorted(root.glob("*.md")), root, strict_rules(), today=TODAY)
            dup = [e for e in report["errors"] if e.code == "E_DUPLICATE_TITLE"]
            self.assertEqual(len(dup), 1)
            self.assertEqual(dup[0].file, "second.md")

    def test_duplicate_scope_none_disables_check(self):
        rules = strict_rules()
        rules["duplicate_title_scope"] = "none"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("a.md", "b.md"):
                (root / name).write_text(
                    "---\ntitle: same\ndate: 2026-05-20\ntags: [guide]\n---\nbody\n", encoding="utf-8"
                )
            report = val.validate_files(sorted(root.glob("*.md")), root, rules, today=TODAY)
            self.assertNotIn("E_DUPLICATE_TITLE", [e["code"] for e in report["errors"]])

    def test_find_primary_title(self):
        rules = strict_rules()
        self.assertEqual(val.find_primary_title(FIXTURES / "valid" / "article.md", rules), "测试文章标题")
        self.assertIsNone(val.find_primary_title(FIXTURES / "empty" / "blank.md", rules))


class ReportRenderTests(unittest.TestCase):
    def test_render_text_pass_and_fail(self):
        self.assertIn("Status: PASS", val.render_text({"status": "pass", "error_counts_by_code": {}, "errors": []}))
        report = val.validate_files(
            [FIXTURES / "empty" / "blank.md"], FIXTURES / "empty", strict_rules(), today=TODAY
        )
        text = val.render_text(report)
        self.assertIn("Status: FAIL", text)
        self.assertIn("E_EMPTY_FILE", text)


class CLITests(unittest.TestCase):
    def test_valid_fixture_exit_zero_json(self):
        proc = run_cli("--root", str(FIXTURES / "valid"), "--format", "json")
        self.assertEqual(proc.returncode, val.EXIT_OK, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["status"], "pass")

    def test_exit_codes_by_fixture(self):
        cases = [
            ("empty", val.EXIT_EMPTY),
            ("bad_date", val.EXIT_SCHEMA),
            ("bad_front_matter", val.EXIT_SCHEMA),
            ("broken_links", val.EXIT_LINK),
            ("obfuscated_link", val.EXIT_LINK),
        ]
        for folder, expected in cases:
            with self.subTest(folder=folder):
                proc = run_cli("--root", str(FIXTURES / folder), "--format", "json")
                self.assertEqual(proc.returncode, expected, proc.stderr)
                self.assertEqual(json.loads(proc.stdout)["status"], "fail")

    def test_boolean_exit_mode(self):
        proc = run_cli("--root", str(FIXTURES / "empty"), "--exit-mode", "boolean", "--quiet")
        self.assertEqual(proc.returncode, val.EXIT_SCHEMA)
        self.assertEqual(proc.stdout, "")

    def test_config_error_exit_code(self):
        proc = run_cli("--config", str(FIXTURES / "missing.json"), "--root", str(FIXTURES / "valid"))
        self.assertEqual(proc.returncode, val.EXIT_CONFIG)
        self.assertIn("configuration error", proc.stderr)

    def test_json_out_and_quiet(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "reports" / "validation.json"
            proc = run_cli("--root", str(FIXTURES / "valid"), "--quiet", "--json-out", str(out))
            self.assertEqual(proc.returncode, val.EXIT_OK, proc.stderr)
            self.assertEqual(proc.stdout, "")
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["status"], "pass")

    def test_explicit_path_and_traversal_exit_code(self):
        proc = run_cli("--root", str(FIXTURES / "valid"),
                       "--path", "../empty/blank.md", "--format", "json")
        self.assertEqual(proc.returncode, val.EXIT_CONFIG)


if __name__ == "__main__":
    unittest.main()
