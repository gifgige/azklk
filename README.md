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

