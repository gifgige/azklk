"""Unit and CLI tests for scripts/inventory_content.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "inventory_content.py"


def load_module():
    spec = importlib.util.spec_from_file_location("inventory_content", SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


inv = load_module()


class DecodeBytesTests(unittest.TestCase):
    def test_clean_utf8(self):
        text, issues = inv.decode_bytes("hello\n".encode("utf-8"), "utf-8")
        self.assertEqual(text, "hello\n")
        self.assertEqual(issues, [])

    def test_bom_and_crlf_detected(self):
        raw = b"\xef\xbb\xbfline1\r\nline2\r\n"
        text, issues = inv.decode_bytes(raw, "utf-8")
        self.assertEqual(text, "line1\r\nline2\r\n")
        self.assertEqual(issues, ["crlf_line_endings", "utf8_bom"])

    def test_invalid_bytes_reported(self):
        _, issues = inv.decode_bytes(b"abc\xffdef", "utf-8")
        self.assertIn("decode_error:invalid start byte", issues)
        self.assertIn("replacement_char", issues)

    def test_obfuscated_characters_detected(self):
        raw = "H\u0332F\u033233\u03326\u0332.C\u0332C\u0332".encode("utf-8")
        _, issues = inv.decode_bytes(raw, "utf-8")
        self.assertIn("obfuscated_characters", issues)


class NormalizationTests(unittest.TestCase):
    def test_combining_marks_folded(self):
        obfuscated = "H\u0332F\u033233\u03326\u0332.C\u0332C\u0332"
        self.assertEqual(inv.normalize_obfuscated(obfuscated), "HF336.CC")

    def test_mathematical_glyphs_folded(self):
        self.assertEqual(
            inv.normalize_obfuscated("WWW.\U0001d7d9\U0001d7d5\U0001d405\U0001d405.\U0001d4c9\U0001d413"),
            "WWW.95HF.VIP",
        )

    def test_zero_width_characters_removed(self):
        self.assertEqual(inv.normalize_obfuscated("a\u200bb\u200cc\u200dd\ufeffe"), "abcde")


class ExtractLinksTests(unittest.TestCase):
    def test_raw_and_markdown_links(self):
        text = "visit http://example.com/a and [img](https://i.postimg.cc/x/y.jpg)"
        links = inv.extract_links(text)
        self.assertEqual(links, ["http://example.com/a", "https://i.postimg.cc/x/y.jpg"])

    def test_deduplication_and_trailing_punctuation(self):
        text = "http://a.test. http://a.test, www.b.test"
        self.assertEqual(inv.extract_links(text), ["http://a.test", "www.b.test"])

    def test_empty_input(self):
        self.assertEqual(inv.extract_links(""), [])


class ExtractHeadingsTests(unittest.TestCase):
    def test_atx_headings_and_fence_ignore(self):
        text = "# First\n\n```\n# Not a heading\n```\n\n## Second ##\n"
        self.assertEqual(inv.extract_headings(text), ["First", "Second"])

    def test_html_heading_not_counted(self):
        self.assertEqual(
            inv.extract_headings("<strong><h1>Title</h1></strong>"),
            [],
        )


class ParseFilenameTests(unittest.TestCase):
    def test_with_source(self):
        self.assertEqual(
            inv.parse_filename("2026 简报：测试--信州财经.md"),
            {"title": "2026 简报：测试", "source": "信州财经"},
        )

    def test_without_source(self):
        self.assertEqual(
            inv.parse_filename("README.md"),
            {"title": "README", "source": ""},
        )

    def test_multiple_separators_uses_last(self):
        self.assertEqual(
            inv.parse_filename("a--b--c.md")["source"],
            "c",
        )


class ConfigTests(unittest.TestCase):
    def test_defaults_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = inv.load_config(Path(tmp) / "missing.json")
            self.assertEqual(cfg["include_pattern"], "*.md")
            self.assertEqual(cfg["encoding"], "utf-8")
            self.assertEqual(cfg["max_file_bytes"], 262144)

    def test_override_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.json"
            path.write_text(json.dumps({"max_file_bytes": 10}), encoding="utf-8")
            cfg = inv.load_config(path)
            self.assertEqual(cfg["max_file_bytes"], 10)
            self.assertEqual(cfg["encoding"], "utf-8")

    def test_non_object_config_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.json"
            path.write_text("[1, 2]", encoding="utf-8")
            with self.assertRaises(ValueError):
                inv.load_config(path)


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = inv.load_config(None)

    def tearDown(self):
        self.tmp.cleanup()

    def test_basic_aggregation(self):
        (self.root / "a--src1.md").write_text(
            "# Hello\nhttp://example.com/x\n更新时间：2026年09月06日15时28分20秒\n",
            encoding="utf-8",
        )
        (self.root / "b--src2.md").write_text(
            "# Hello\nhttp://example.com/y\n", encoding="utf-8"
        )
        report = inv.scan(self.root, self.config)
        self.assertEqual(report["summary"]["file_count"], 2)
        self.assertEqual(report["summary"]["unique_external_links"], 2)
        self.assertEqual(report["summary"]["files_without_timestamp"], 1)
        self.assertEqual(report["duplicate_headings"], {"Hello": 2})
        self.assertEqual(report["files"][0]["update_timestamp"], "2026-09-06")

    def test_encoding_issues_counted(self):
        (self.root / "a.md").write_bytes(b"\xef\xbb\xbfhello\r\n")
        report = inv.scan(self.root, self.config)
        self.assertEqual(report["summary"]["files_with_encoding_issues"], 1)
        self.assertEqual(report["encoding_issue_counts"]["utf8_bom"], 1)
        self.assertEqual(report["encoding_issue_counts"]["crlf_line_endings"], 1)

    def test_duplicate_body_detection(self):
        body = "same content\n"
        (self.root / "a.md").write_text(body, encoding="utf-8")
        (self.root / "b.md").write_text(body, encoding="utf-8")
        report = inv.scan(self.root, self.config)
        self.assertEqual(report["summary"]["duplicate_body_groups"], 1)
        self.assertEqual(len(next(iter(report["duplicate_bodies"].values()))), 2)

    def test_oversized_flag(self):
        cfg = dict(self.config, max_file_bytes=5)
        (self.root / "a.md").write_text("0123456789", encoding="utf-8")
        report = inv.scan(self.root, cfg)
        self.assertEqual(report["summary"]["oversized_file_count"], 1)
        self.assertEqual(report["oversized_files"][0]["size_bytes"], 10)

    def test_empty_directory(self):
        report = inv.scan(self.root, self.config)
        self.assertEqual(report["summary"]["file_count"], 0)
        self.assertEqual(report["summary"]["total_bytes"], 0)


class RenderMarkdownTests(unittest.TestCase):
    def test_render_contains_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a--src.md").write_text("# Hi\n", encoding="utf-8")
            report = inv.scan(root, inv.load_config(None))
            md = inv.render_markdown(report)
        for heading in ("## Summary", "## Encoding Anomalies",
                        "## Duplicate Titles", "## External Links",
                        "## File Details"):
            self.assertIn(heading, md)
        self.assertIn("`a--src.md`", md)


class CliTests(unittest.TestCase):
    def test_cli_writes_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "corpus"
            root.mkdir()
            (root / "a.md").write_text("hello\n", encoding="utf-8")
            jout = Path(tmp) / "out" / "inv.json"
            mout = Path(tmp) / "out" / "inv.md"
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--root", str(root),
                 "--json-out", str(jout), "--md-out", str(mout)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(jout.read_text(encoding="utf-8"))
            self.assertEqual(data["summary"]["file_count"], 1)
            self.assertIn("## Summary", mout.read_text(encoding="utf-8"))

    def test_cli_invalid_root_returns_error(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", "definitely_missing_dir_xyz"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("inventory error", result.stderr)


if __name__ == "__main__":
    unittest.main()
