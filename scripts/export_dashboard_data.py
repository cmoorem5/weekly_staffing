#!/usr/bin/env python3
"""Export the staffing tables a leadership dashboard needs, with names removed.

Read-only. Opens staffing.db with SQLite's read-only mode (it never writes to
the live file, runs no migrations and creates nothing next to it) and writes
one CSV per table into a single zip.

Columns that hold a person's name, free text a person typed, or the original
cell text (which can be a name) are left out. Everything the dashboard
calculates from (dates, base, unit, role, day or night, OT flag, event type,
staffed flag) is kept.

    python scripts/export_dashboard_data.py
    python scripts/export_dashboard_data.py --db "D:\\path\\staffing.db" --out C:\\temp
"""

from __future__ import annotations

import argparse
import csv
import io
import sqlite3
import sys
import zipfile
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from staffing_tool.paths import staffing_db_path

# table -> columns that are never exported. A column missing from the database
# (older schema) is simply skipped; a column not listed here is exported.
TABLES: dict[str, set[str]] = {
    "base_config": set(),
    "kpi_thresholds": set(),
    "weekly_staffing": {
        "notes",
        "entered_by",
        "unpartnered_note_medic",
        "unpartnered_note_rn",
    },
    "weekly_base_coverage": set(),
    "weekly_daily_detail": set(),
    "weekly_ops_view_days": set(),
    "weekly_ops_view_assignments": {"person_display", "raw_value"},
    "weekly_person_shifts": {
        "person_display",
        "staff_member_id",
        "raw_value",
        "skip_reason",
    },
    "weekly_vehicle_outages": {"note"},
}


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]


def export(db_path: Path, out_dir: Path) -> Path:
    if not db_path.is_file():
        raise SystemExit(f"Database not found: {db_path}")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = out_dir / f"dashboard_export_{stamp}.zip"

    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    notes: list[str] = [f"Exported {datetime.now().isoformat(timespec='seconds')}"]
    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for table, excluded in TABLES.items():
                cols = _columns(conn, table)
                if not cols:
                    notes.append(f"{table}: table not found")
                    continue
                keep = [c for c in cols if c not in excluded]
                quoted = ", ".join(f'"{c}"' for c in keep)
                buf = io.StringIO(newline="")
                writer = csv.writer(buf)
                writer.writerow(keep)
                count = 0
                for row in conn.execute(f'SELECT {quoted} FROM "{table}"'):
                    writer.writerow(row)
                    count += 1
                zf.writestr(f"{table}.csv", buf.getvalue())
                left_out = sorted(set(cols) & excluded)
                notes.append(
                    f"{table}: {count} rows, {len(keep)} columns"
                    + (f", left out: {', '.join(left_out)}" if left_out else "")
                )
            zf.writestr("MANIFEST.txt", "\n".join(notes) + "\n")
    finally:
        conn.close()
    print("\n".join(notes))
    return zip_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="staffing.db to read (default: the live path from staffing_tool.paths)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=PROJECT_ROOT / "output",
        help="folder for the zip (default: output/)",
    )
    args = parser.parse_args(argv)
    zip_path = export(args.db or staffing_db_path(), args.out)
    print(f"\nWrote {zip_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
