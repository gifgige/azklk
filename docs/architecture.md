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

