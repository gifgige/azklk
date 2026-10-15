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

## 2. Encoding Anomalies

| Issue | Files | Interpretation |
| --- | ---: | --- |
| `crlf_line_endings` | 500 | Windows `\r\n` line endings throughout the corpus. |
| `obfuscated_characters` | 239 | Combining diacritical marks (e.g. `H̲F̲3̲3̲6̲.̲C̲C̲`) or mathematical bold/sans-serif glyphs (`𝟗𝟓𝐇𝐅.𝐕𝐈𝐏`) inserted into domain strings to defeat naive URL matching. |

No `utf8_bom`, `decode_error`, or `replacement_char` conditions were observed;
all 500 files decode cleanly as UTF-8. The `normalize_obfuscated()` helper in
`scripts/inventory_content.py` folds these glyphs via NFKD/NFKC before link
extraction so that obfuscated domains are still countable.

