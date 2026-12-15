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

### Verify the stable baseline

After any change, confirm both that the tests pass and that the generated
reports match the committed baseline:

```bash
python -m unittest discover -s tests -v
python scripts/inventory_content.py
git diff --exit-code -- docs/generated/
```

A clean `git diff` on `docs/generated/` proves the corpus and scanner are
unchanged relative to the published baseline.

## Adding or Replacing an Article

Only the baseline inventory is frozen. To add a new article to a refactored
branch (never edit the 500 root-level baseline files in place):

1. **Create a topic branch** from `main`:
   ```bash
   git checkout -b content/<short-topic>
   ```
2. **Stage the raw article** in a scratch directory outside `--root` (for
   example `.work/incoming/`), so the inventory does not accidentally pick it
   up as a 501st baseline file.
3. **Inspect encoding and obfuscation** before writing any transformation:
   run the scanner against the scratch directory with temporary output paths,
   and check `obfuscated_characters`, `line_endings`, and normalized URLs.
   Normalize domain obfuscation with `normalize_obfuscated()` before matching
   URLs; see `scripts/inventory_content.py` and `docs/content-inventory.md`.
4. **Choose a stable identifier**: do not key on `<source>` from the filename
   (445 distinct suffixes for 500 files) or on whole-file hashes (bodies are
   near-duplicates). Use the normalized title plus a content fingerprint, or an
   explicit ID recorded in `docs/legacy-path-map.md` for legacy articles.
5. **Write the normalized article** under `content/` using a single agreed
   line-ending policy (LF); keep the original UTF-8 bytes in `.git` history.
   Preserve an untouched copy of the original for rollback.
6. **Re-run verification** (`tests` + inventory + `git diff` on generated
   reports when the root corpus changed). If a config key changed, update
   `config/inventory.json`, `README.md`, and `CHANGELOG.md` in the same commit.
7. **Open a PR** listing added/removed paths, encoding decisions, and any
   outbound-link changes. Do not commit scratch files or temporary reports.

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
