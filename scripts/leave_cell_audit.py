#!/usr/bin/env python3
"""List the schedule cells counted as one leave type for a week (read-only).

Shows, for each counted cell, the date, role, sheet, cell address and the
exact text in the cell, so a count can be checked against the workbook. Names
are never printed. Opens the database read-only: nothing is written.

    python scripts/leave_cell_audit.py --week 2026-11-01
    python scripts/leave_cell_audit.py --week 2026-11-01 --type LT --db archive\\staffing_latest.db
    python scripts/leave_cell_audit.py --edu-scan     # every week, EDU cells stored as leave
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from staffing_tool.paths import staffing_db_path
from staffing_tool.schedule_import import _normalize_cell_value, is_education_value


def audit(db_path: Path, week: str, leave_type: str) -> list[tuple]:
    if not db_path.is_file():
        raise SystemExit(f"Database not found: {db_path}")
    con = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        # Leave types can carry a direction (LT-D, LT-N): match the family.
        return con.execute(
            "SELECT shift_date, role, source_tab, source_cell, raw_value,"
            " leave_type, included_in_aggregates"
            " FROM weekly_person_shifts"
            " WHERE week_start = ? AND event_type = 'leave' AND is_manager_row = 0"
            " AND (leave_type = ? OR leave_type LIKE ?)"
            " ORDER BY shift_date, role, source_cell",
            (week, leave_type, f"{leave_type}-%"),
        ).fetchall()
    finally:
        con.close()


def edu_scan(db_path: Path) -> list[tuple[str, str, int]]:
    """(week, leave type, count) of EDU cells still stored as leave (read-only)."""
    if not db_path.is_file():
        raise SystemExit(f"Database not found: {db_path}")
    con = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT week_start, role, raw_value FROM weekly_person_shifts"
            " WHERE event_type = 'leave' AND is_manager_row = 0"
            " AND upper(raw_value) LIKE '%EDU%' ORDER BY week_start"
        ).fetchall()
    finally:
        con.close()
    counts: Counter = Counter()
    for week, role, raw in rows:
        if is_education_value(_normalize_cell_value(raw)):
            counts[(week, role)] += 1
    return [(w, r, n) for (w, r), n in sorted(counts.items())]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--week", help="Sunday week_start, YYYY-MM-DD")
    parser.add_argument(
        "--edu-scan",
        action="store_true",
        help="list every week with EDU cells still stored as leave",
    )
    parser.add_argument("--type", default="AT", help="leave type (default AT)")
    parser.add_argument("--db", type=Path, default=None, help="staffing database")
    args = parser.parse_args(argv)

    if args.edu_scan:
        found = edu_scan(args.db or staffing_db_path())
        if not found:
            print("No EDU cells are stored as leave in any week.")
            return 0
        print("EDU cells still stored as leave (counted in AT, not training)\n")
        print(f"{'Week':<12}{'Role':<8}Cells")
        for week, role, n in found:
            print(f"{week:<12}{role:<8}{n}")
        print(f"\nWeeks affected: {len({w for w, _r, _n in found})}")
        return 0
    if not args.week:
        parser.error("--week is required unless --edu-scan is used")
    rows = audit(args.db or staffing_db_path(), args.week, args.type.upper())
    if not rows:
        print(f"No {args.type.upper()} cells found for the week of {args.week}.")
        return 0

    print(f"{args.type.upper()} cells counted for the week of {args.week}\n")
    print(f"{'Date':<11}{'Role':<7}{'Cell':<8}{'Text in the cell':<28}Counted as")
    for day, role, _tab, cell, raw, kind, included in rows:
        counted = kind if included else f"{kind} (not in totals)"
        print(f"{day:<11}{role:<7}{cell or '':<8}{str(raw or ''):<28}{counted}")

    print("\nBy role:", dict(Counter(r[1] for r in rows)))
    print("By text:", dict(Counter(str(r[4] or "") for r in rows)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
