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

# 测试文章标题

正文内容，参考 https://example.com/docs/guide 。

[本地附录](appendix.md)
"""

# Valid companion target for the relative link in VALID_DOC.
APPENDIX_DOC = """---
title: 本地附录
date: 2026-05-20
tags: [guide]
---

# 本地附录

附录正文。
"""

# Strict-valid manifest document (schema requires title, slug, published_at).
MANIFEST_DOC = """---
title: 清单样例文档
slug: manifest-sample-doc
published_at: 2026-05-20
category: guide
region: unknown
channel: general
keywords: [sample, docs]
tags: [guide]
---

# 清单样例文档

正文。
"""

# Manifest document with identical slug to MANIFEST_DOC (duplicate-slug case).
MANIFEST_DUPLICATE_SLUG_DOC = """---
title: 另一个标题不同的文档
slug: manifest-sample-doc
published_at: 2026-05-21
---

# 另一个标题不同的文档

正文。
"""

# Manifest document with identical title to VALID_DOC (duplicate-title case).
VALID_DOC_DUPLICATE_TITLE = """---
title: 测试文章标题
date: 2026-05-21
tags: [news]
---

# 测试文章标题

不同正文，相同标题。
"""


def fixture_path(*parts: str) -> Path:
    """Return an absolute path inside ``tests/fixtures``."""
    return FIXTURES.joinpath(*parts)


def write_fixture(directory: Path, files: dict[str, str | bytes]) -> Path:
    """Materialize a scenario directory with deterministic UTF-8 or raw bytes."""
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8", newline="\n")
    return directory
