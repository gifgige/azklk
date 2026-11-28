"""Fixed, deterministic fixtures for validator, manifest, and atomic-IO tests.

Fixtures live under ``tests/fixtures/`` as plain files so CLI tests can point
``--root`` / ``--path`` directly at them. Each directory represents one
scenario; ``FIXTURES`` maps scenario names to their relative paths.
"""

from __future__ import annotations

from pathlib import Path

FIXTURES = Path(__file__).resolve().parent

# Canonical valid document (strict profile, LF, UTF-8 without BOM).
VALID_DOC = """---
title: 测试文章标题
date: 2026-05-20
tags: [finance, guide]
---
