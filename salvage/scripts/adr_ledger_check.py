#!/usr/bin/env python3
"""adr_ledger_check.py — fail-closed gate against ADR ledger drift.

The master ADR table in `docs/admin/INDEX.md` is hand-maintained, so it drifts
from the ADR files on disk: a new `docs/<discipline>/adrs/ADR-NNN-*.md` gets
written and nobody adds its row (the 035/039/040 gap that motivated this), or a
row survives a file that moved. This is the drift disease in miniature — a
by-construction inconsistency between two planes of "truth."

We do NOT regenerate the table: its Status column carries human-curated nuance
("Accepted (impl deferred)", "Captured, deferred, lawyer-gated") and rows like
ADR-009 (withdrawn → history) and ADR-033 (two disciplines) that a filename
generator would flatten and churn. Instead we CHECK the two planes agree, both
directions, and fail closed so the drift cannot be merged:

  1. every ADR-NNN-*.md under docs/**/adrs/ is registered (has a table row), and
  2. every table row that links an `.../adrs/ADR-*.md` path resolves to a file
     that exists.

Hermetic: pure filesystem + text, no box / secrets / network. Safe for CI.

Usage:
  scripts/adr_ledger_check.py          # human report; exit 1 on drift
  scripts/adr_ledger_check.py --check  # quiet unless drift; exit 1 on drift
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ADR_GLOB = "docs/*/adrs/ADR-*.md"
INDEX = REPO / "docs" / "admin" / "INDEX.md"
INDEX_DIR = INDEX.parent

# `| 001 | Title | disc | Status | [database/adrs/](../database/adrs/ADR-001-...md) |`
_ROW_NUM = re.compile(r"^\|\s*(\d{3})\s*\|")
_LINK_TARGET = re.compile(r"\(([^)]+\.md)\)")
# A filename like ADR-035-oauth-connect-surface.md -> 035
_FILE_NUM = re.compile(r"ADR-(\d{3})-")


def adr_numbers_on_disk() -> dict[str, list[Path]]:
    """{'001': [path, ...]} — a number can appear under >1 discipline (ADR-033)."""
    out: dict[str, list[Path]] = {}
    for p in sorted(REPO.glob(ADR_GLOB)):
        m = _FILE_NUM.search(p.name)
        if m:
            out.setdefault(m.group(1), []).append(p)
    return out


def table_rows() -> dict[str, list[str]]:
    """{'001': [linked .md target, ...]} for each numbered row in the ADR table."""
    rows: dict[str, list[str]] = {}
    for line in INDEX.read_text(encoding="utf-8").splitlines():
        m = _ROW_NUM.match(line)
        if not m:
            continue
        num = m.group(1)
        targets = _LINK_TARGET.findall(line)
        rows.setdefault(num, []).extend(targets)
    return rows


def _dangling(rows: dict[str, list[str]]) -> list[tuple[str, str]]:
    """Rows linking an adrs/ADR-*.md path that does not resolve to a real file."""
    out: list[tuple[str, str]] = []
    for num, targets in rows.items():
        for t in targets:
            if "/adrs/" not in t or "ADR-" not in t:
                continue  # e.g. ADR-009 points at history/, not an adrs/ file
            resolved = (INDEX_DIR / t).resolve()
            if not resolved.is_file():
                out.append((num, t))
    return out


def check() -> tuple[list[str], list[tuple[str, str]]]:
    disk = adr_numbers_on_disk()
    rows = table_rows()
    unregistered = sorted(n for n in disk if n not in rows)
    dangling = _dangling(rows)
    return unregistered, dangling


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fail-closed ADR ledger drift gate.")
    ap.add_argument("--check", action="store_true",
                    help="quiet unless drift is found (for CI).")
    args = ap.parse_args(argv)

    if not INDEX.is_file():
        print(f"FATAL: {INDEX} not found", file=sys.stderr)
        return 2

    unregistered, dangling = check()
    drift = bool(unregistered or dangling)

    if not drift:
        if not args.check:
            disk = adr_numbers_on_disk()
            print(f"ADR ledger OK — {len(disk)} ADR files on disk, all registered "
                  f"in docs/admin/INDEX.md; no dangling rows.")
        return 0

    print("ADR LEDGER DRIFT — docs/admin/INDEX.md is out of sync with disk:\n",
          file=sys.stderr)
    if unregistered:
        disk = adr_numbers_on_disk()
        print("  ON DISK BUT NOT REGISTERED in the INDEX table (add a row):",
              file=sys.stderr)
        for n in unregistered:
            for p in disk[n]:
                print(f"    ADR-{n}  {p.relative_to(REPO)}", file=sys.stderr)
    if dangling:
        print("\n  REGISTERED BUT FILE MISSING (fix or remove the row):",
              file=sys.stderr)
        for n, t in dangling:
            print(f"    ADR-{n}  -> {t}", file=sys.stderr)
    print("\n  Fix: add/repair the row in docs/admin/INDEX.md §2, then re-run.",
          file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
