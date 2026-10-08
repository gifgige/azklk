# Changelog

All notable changes to this repository are documented here. Dates follow the
project's local date (`YYYY-MM-DD`).

## [Unreleased] - 2026-10-23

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
- `README.md`: usage instructions, configuration reference, baseline summary,
  and migration risks.
- `tests/test_inventory_content.py`: unit and CLI tests for the scanner.
- Scaffold directories `content/`, `docs/generated/`, `scripts/`, `tests/`,
  and `config/`.

