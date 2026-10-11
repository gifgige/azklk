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

