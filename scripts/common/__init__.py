"""Shared parsing, configuration, logging, and atomic IO for corpus scripts.

Every script in ``scripts/`` imports from this package instead of duplicating
front-matter/filename parsing, JSON config loading, or file writes. All output
is staged in a sibling temporary directory and promoted with ``os.replace`` so
readers never observe half-written artifacts.
"""

from __future__ import annotations
