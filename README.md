# Markdown Corpus Refactoring Project

This repository contains a legacy corpus of 500 root-level Chinese Markdown
files plus the tooling and documentation needed to inventory, validate, and
incrementally refactor them.

> **Notice:** The legacy files are third-party promotional content captured for
> structural analysis. They are retained verbatim as baseline input; nothing in
> this README endorses their claims or outbound links.

## Current Usage

### Run the baseline inventory

```bash
python scripts/inventory_content.py
```

Outputs:

- `docs/generated/inventory.json` — full per-file dataset + aggregate metrics
- `docs/generated/inventory-report.md` — human-readable summary

Options:

```bash
python scripts/inventory_content.py \
  --root . \
  --config config/inventory.json \
  --json-out docs/generated/inventory.json \
  --md-out docs/generated/inventory-report.md
```

### Run tests

```bash
python -m unittest discover -s tests -v
```

### Configuration

`config/inventory.json` controls:

| Key | Default | Meaning |
| --- | --- | --- |
| `include_pattern` | `"*.md"` | Glob applied to `--root` (non-recursive) |
| `encoding` | `"utf-8"` | Codec used to decode content |
| `max_file_bytes` | `262144` | Threshold above which a file is flagged as oversized |

### Baseline at a glance

- 500 files, 1,913,782 bytes, 33,000 lines
- 500 files with CRLF line endings; 239 with obfuscated characters in domains
- 13 distinct outbound URLs, each present in all 500 files
- 0 duplicate titles, 0 duplicate whole-file body hashes

See `docs/content-inventory.md` for the full analysis and `docs/architecture.md`
for the directory contract.

## Directory Structure

| Path | Purpose |
| --- | --- |
| `*.md` | Legacy root corpus (frozen baseline input) |
| `content/` | Destination for normalized/refactored content |
| `config/` | Scanner and pipeline configuration |
| `scripts/` | Inventory and future transformation tools |
| `docs/` | Design docs and baseline findings |
| `docs/generated/` | Reproducible generated reports |
| `tests/` | Unit and CLI tests |

