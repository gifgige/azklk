# Architecture & Directory Contract

## Layout

```
.
├── *.md                          # Legacy root-level content corpus (500 files, read-only baseline)
├── content/                      # Target home for normalized / migrated content
├── config/
│   └── inventory.json            # Scanner parameters (glob, encoding, size threshold)
├── docs/
│   ├── content-inventory.md      # Human-readable baseline findings
│   ├── architecture.md           # This document
│   └── generated/                # Machine-generated, reproducible reports
│       ├── inventory.json        # Full structured baseline dataset
│       └── inventory-report.md   # Generated Markdown summary
├── scripts/
│   └── inventory_content.py      # Read-only Python 3 scanner + report generator
└── tests/
    └── test_inventory_content.py # Unit + CLI tests for the scanner
```

## Data Flow

```
root *.md ──► scripts/inventory_content.py ──► docs/generated/inventory.json
                    ▲                       └──► docs/generated/inventory-report.md
                    └── config/inventory.json
```

`scan()` is pure with respect to the filesystem: it takes a `Path` root and a
config dict and returns a JSON-serializable dict. Only `main()` writes output.
This makes the core logic directly unit-testable with temporary fixture
directories.

## Key Modules and Responsibilities (`scripts/inventory_content.py`)

| Symbol | Responsibility |
| --- | --- |
| `load_config()` | Merge JSON config with defaults; reject non-object config. |
| `normalize_obfuscated()` | NFKD/NFKC fold + strip combining/zero-width marks. |
| `extract_links()` | Unique URLs from raw text and Markdown link targets. |
| `decode_bytes()` | UTF-8 decode with anomaly detection (`utf8_bom`, `crlf_line_endings`, `obfuscated_characters`, `decode_error`, `replacement_char`). |
| `extract_headings()` | ATX heading extraction with code-fence awareness. |
| `parse_filename()` | Split `<title>--<source>.md`. |
| `build_record()` | Build an immutable `FileRecord` for one file. |
| `scan()` | Aggregate records into counts, duplicates, links, sizes. |
| `render_markdown()` | Deterministic Markdown report rendering. |
| `main()` | CLI argument handling, error reporting, file output. |

## Invariants

- Reports are deterministic apart from `generated_at` (UTC ISO-8601).
- The scanner never modifies any `*.md` in the scanned root.
- Config and root errors exit with status `1` and a message on stderr.
- Both JSON and Markdown outputs are written only after `scan()` succeeds.

## Migration Direction

The root corpus is treated as a frozen legacy input. Subsequent milestones
will introduce transformation and validation modules under `scripts/` (or a
package) that read from the root corpus and emit sanitized artifacts into
`content/`, while keeping `docs/generated/` as the audit trail. Any move of
root files must be accompanied by updates to `config/inventory.json` and
regeneration of the baseline report.
