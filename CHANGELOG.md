# Changelog

All notable changes to this repository are documented here. Dates follow the
project's local date (`YYYY-MM-DD`). Releases follow semantic versioning:
`vMAJOR.MINOR.PATCH`, with `v1.0.0` marking the first stable content baseline.

## [Unreleased]

Nothing pending.

## [1.0.0] - 2026-12-20

First stable content baseline (Milestone 8: documentation closeout and stable
release). The 500 root-level legacy Markdown files are frozen verbatim; the
inventory scanner, generated reports, archived legacy path mapping, and
documentation are published as the reproducible baseline.

### Added

- `scripts/inventory_content.py`: read-only baseline scanner for root-level
  Markdown files with UTF-8/CRLF/BOM/obfuscation detection, duplicate title and
  body-hash grouping, external-link extraction (raw and normalized), oversized
  file checks, and JSON + Markdown report generation.
- `config/inventory.json`: configuration for glob pattern, codec, and file-size
  threshold.
- `docs/generated/inventory.json` and `docs/generated/inventory-report.md`:
  generated baseline reports for the 500-file corpus.
- `docs/content-inventory.md`: baseline findings, encoding anomaly breakdown,
  link inventory, and observed content contract.
- `docs/architecture.md`: target directory layout, scanner data flow, module
  responsibilities, and invariants.
- `docs/legacy-path-map.md`: archived mapping of legacy root paths to stable
  baseline identities, retained for traceability after path migrations.
- `README.md`: requirements, directory structure, command and config reference,
  baseline verification, new-article workflow, migration risks, troubleshooting,
  and rollback steps.
- `tests/test_inventory_content.py`: unit and CLI tests for the scanner.
- Scaffold directories `content/`, `docs/generated/`, `scripts/`, `tests/`,
  and `config/`.

### Changed

- Documentation consolidated into a single release baseline; the Unreleased
  pre-1.0 notes are now versioned under `[1.0.0]`.
- No legacy root Markdown files were modified; the corpus remains the frozen
  baseline input (500 files, 1,913,782 bytes, 33,000 lines, 0 duplicate titles,
  0 duplicate whole-file body hashes).

### Removed

- Leftover temporary/scratch artifacts in the repository root (if any were
  present from earlier milestones), so root contains only the frozen corpus
  and top-level project files.

### Migration Risks Recorded

- Obfuscated domains (combining marks / math alphanumerics) in 239 files break
  naive URL matching.
- Uniform CRLF endings and near-identical bodies across 500 files complicate
  hashing-based de-duplication and line-ending normalization.
- Inline `<strong><h1>` markup is invisible to Markdown ATX heading checks.
- Source suffixes derived from filenames are non-unique (445 distinct values
  for 500 files) and must not be used as primary keys.
