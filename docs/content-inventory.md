# Content Inventory Baseline

This document is generated from `docs/generated/inventory.json` (produced by
`python scripts/inventory_content.py`). Re-run the script to refresh both the
JSON dataset and `docs/generated/inventory-report.md`.

## 1. Corpus Summary

| Metric | Baseline value |
| --- | ---: |
| Root Markdown files | 500 |
| Total bytes | 1,913,782 |
| Total lines | 33,000 |
| Distinct `--<source>` suffixes | 445 |
| Raw external links | 13 |
| Normalized external links | 13 |
| Files with encoding anomalies | 500 |
| Duplicate filename titles | 0 |
| Duplicate normalized body hashes | 0 |
| Oversized files (> 262,144 bytes) | 0 |
| Files missing `更新时间` stamp | 0 |

Every file is between 3,791 and 3,872 bytes, so there are no size outliers
under the current threshold. All 500 files share the same single `更新时间`
value, indicating a bulk-generated snapshot rather than organically dated
content.

