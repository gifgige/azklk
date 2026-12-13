# Markdown Corpus Refactoring Project

This repository contains a legacy corpus of 500 root-level Chinese Markdown
files plus the tooling and documentation needed to inventory, validate, and
incrementally refactor them.

> **Notice:** The legacy files are third-party promotional content captured for
> structural analysis. They are retained verbatim as baseline input; nothing in
> this README endorses their claims or outbound links.

## Requirements

- Python 3.9+ (standard library only; no third-party dependencies)
- `python` on `PATH` (or invoke `python3` explicitly on Unix-like systems)

All commands below assume the repository root as the working directory. Paths
are resolved relative to that root unless absolute paths are passed explicitly.

## Directory Structure

| Path | Purpose |
| --- | --- |
| `*.md` | Legacy root corpus (frozen baseline input; 500 files) |
| `content/` | Destination for normalized/refactored content (empty in the stable baseline) |
| `config/` | Scanner and pipeline configuration |
| `config/inventory.json` | Glob, codec, and size-threshold settings |
| `scripts/` | Inventory and transformation tools |
| `scripts/inventory_content.py` | Read-only baseline scanner and report generator |
| `docs/` | Design docs, findings, and release notes |
| `docs/content-inventory.md` | Baseline findings and content contract |
| `docs/architecture.md` | Target layout, data flow, and invariants |
| `docs/legacy-path-map.md` | Archived mapping of legacy paths to baseline identity |
| `docs/generated/` | Reproducible generated reports (derived output) |
| `docs/generated/inventory.json` | Full per-file dataset and aggregate metrics |
| `docs/generated/inventory-report.md` | Human-readable baseline summary |
| `tests/` | Unit and CLI tests (`unittest`) |
| `tests/test_inventory_content.py` | Scanner and CLI test suite |
| `README.md` | Usage, workflows, troubleshooting, rollback |
| `CHANGELOG.md` | Versioned release history |

The `docs/generated/` directory is derived output: never hand-edit files in it.
Regenerate them with the inventory command after any corpus or config change.

## Commands

### Run the baseline inventory

```bash
python scripts/inventory_content.py
```

Outputs:

- `docs/generated/inventory.json` — full per-file dataset + aggregate metrics
- `docs/generated/inventory-report.md` — human-readable summary

The scanner is read-only with respect to the corpus; it only writes the two
generated reports.

Options (all optional; shown with their defaults):

```bash
python scripts/inventory_content.py \
  --root . \
  --config config/inventory.json \
  --json-out docs/generated/inventory.json \
  --md-out docs/generated/inventory-report.md
```

| Flag | Default | Meaning |
| --- | --- | --- |
| `--root` | `.` | Directory scanned non-recursively |
| `--config` | `config/inventory.json` | JSON config file |
| `--json-out` | `docs/generated/inventory.json` | Path for structured report |
| `--md-out` | `docs/generated/inventory-report.md` | Path for Markdown report |

Exit status is `0` on success and non-zero on invalid config, missing root, or
unreadable/undecodable input files. Error messages are written to `stderr`.

### Run tests

```bash
python -m unittest discover -s tests -v
```

Run a single test module:

```bash
python -m unittest tests.test_inventory_content -v
```

### Configuration

`config/inventory.json` controls:

| Key | Default | Meaning |
| --- | --- | --- |
| `include_pattern` | `"*.md"` | Glob applied to `--root` (non-recursive) |
| `encoding` | `"utf-8"` | Codec used to decode content |
| `max_file_bytes` | `262144` | Threshold above which a file is flagged as oversized |

Unknown keys are ignored; invalid types or non-positive `max_file_bytes` cause a
clear configuration error rather than a partial scan.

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

## Migration Risks

1. **Near-duplicate body content:** Whole-file hashes show 0 duplicates, but
   the body paragraphs are nearly identical across all 500 files. Any
   de-duplication based on whole-file hashes will miss this; use shingling or
   template-aware comparison before removing content.
2. **Obfuscated URLs:** 239 files embed combining marks or mathematical
   Unicode glyphs inside domain names. Plain-text URL regexes or naive string
   replacement will fail on these files. Always normalize with
   `normalize_obfuscated()` first.
3. **CRLF line endings:** All files use `\r\n`. Rewriting with LF changes every
   byte and invalidates existing SHA-256 hashes; decide on line-ending policy
   before bulk writes.
4. **Filename collision on title extraction:** `parse_filename()` splits on the
   last `--`; 445 distinct source suffixes for 500 files means sources are not
   unique identifiers. Do not use `<source>` as a primary key.
5. **HTML-in-Markdown:** `<strong><h1>...</h1></strong>` is not parsed by the
   ATX heading detector. Heading-based transformations must account for inline
   HTML.
6. **External link uniformity:** All 13 links occur in every file. Removing or
   rewriting them is a bulk change affecting the entire corpus; validate
   against a backup or git-tracked baseline before committing transformations.
7. **Generated artifacts:** `docs/generated/` is derived output. Regenerate it
   after any corpus change rather than hand-editing.

## Changelog

See `CHANGELOG.md`.
