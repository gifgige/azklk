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

