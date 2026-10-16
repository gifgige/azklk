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

## 3. Duplicate Title / Body Analysis

- **Filename-derived titles**: 0 duplicates. Titles are derived by stripping
  the trailing `--<source>.md` suffix; source suffixes are not unique (445
  distinct values across 500 files), so some sources appear multiple times.
- **Markdown ATX headings**: 0 extracted headings. The corpus uses raw
  `<strong><h1>...</h1></strong>` HTML rather than Markdown heading syntax,
  so heading-based checks are currently a no-op on this corpus.
- **Normalized body SHA-256**: 0 duplicate groups. However, the opening
  promotional block and most body paragraphs are shared verbatim across all
  files; only the first line's keyword slot and the trailing `更新时间`
  slogan differ. A whole-file hash therefore understates near-duplication.
  Future milestones should add shingle/similarity detection.

## 4. External Link Baseline

All 13 distinct links appear in all 500 files:

### Domain-like strings (obfuscated in source; normalized below)

| Normalized form | Raw variants | Occurrence |
| --- | --- | ---: |
| `WWW.95HF.VIP` | `WWW.𝟗𝟓𝐇𝐅.𝐕𝐈𝐏` | 500 |
| `http://www.HF336.cc` | `http://www.𝗛𝗙𝟯𝟯𝟲.𝗰𝗰` | 500 |
| `http://www.96HF.VIP` | `http://www.𝟵𝟲𝗛𝗙.𝗩𝗜𝗣` | 500 |

### Image and image-landing URLs

- `https://i.postimg.cc/rFBwTqYX/666.jpg` → `https://postimg.cc/Xpgbc6bQ`
- `https://i.postimg.cc/1XgyxdGR/888.jpg` → `https://postimg.cc/RJzkKXp2`
- `https://i.postimg.cc/5NPR0Z1j/2222.jpg` → `https://postimg.cc/mtHwppPG`
- `https://i.postimg.cc/02rCtrR9/44444.jpg` → `https://postimg.cc/JGVJ0rzF`
- `https://i.postimg.cc/tTJFTmz1/33333.jpg` → `https://postimg.cc/nj8XS2gZ`

Each of the 8 image-related URLs also occurs in all 500 files. The corpus is
homogeneous with respect to outbound references: there is no link diversity to
preserve, and link rewriting or removal can be treated as a bulk operation.

## 5. Content Contract Observed

Each file follows the same template:

1. First line: a keyword phrase followed by three `信誉平台` / `官网` slots,
   `网址复制浏览器打开...` instruction, and a promotional bonus bracket.
2. `<strong><h1>导师带赚，两期必中: WWW.𝟗𝟓𝐇𝐅.𝐕𝐈𝐏 点击注册即可</h1></strong>`.
3. Two `📢✅` call-to-action lines with obfuscated URLs.
4. Five Markdown image links followed by a shared Chinese promotional body.
5. A `更新时间：YYYY年MM月DD日HH时MM分SS秒【...】` footer line.
6. Three trailing image links.

This contract is documented for migration safety only; the content itself is
not endorsed or verified. See `docs/architecture.md` for the planned directory
layout and `CHANGELOG.md` for migration risks.
