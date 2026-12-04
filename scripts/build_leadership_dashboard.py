#!/usr/bin/env python3
"""Build the leadership staffing dashboard as one self-contained HTML file.

Read-only: the database is copied to a temp folder and only the copy is opened.
The page has no network use (data embedded, charts inline SVG), so it can be
emailed as an attachment and opened offline.

    python scripts/build_leadership_dashboard.py
    python scripts/build_leadership_dashboard.py --db archive\\staffing_latest.db --out C:\\temp
    python scripts/build_leadership_dashboard.py --from-week 2026-09-27
"""

from __future__ import annotations

import argparse
import sys
import webbrowser
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from staffing_tool.leadership_dashboard import load_dashboard_data
from staffing_tool.leadership_dashboard_html import build_html
from staffing_tool.metrics import CURRENT_DEFINITIONS_FROM_WEEK
from staffing_tool.paths import OUTPUT_DIR, staffing_db_path


def build(db_path: Path, out_dir: Path, from_week: str) -> Path:
    payload = load_dashboard_data(db_path, from_week)
    if not payload["days"]:
        raise SystemExit(
            f"No weeks with saved schedule detail on or after {from_week} in {db_path}."
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"Clinical_Staffing_Dashboard_{date.today():%Y%m%d}.html"
    out.write_text(build_html(payload), encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=None, help="staffing database")
    parser.add_argument("--out", type=Path, default=OUTPUT_DIR, help="output folder")
    parser.add_argument(
        "--from-week",
        default=CURRENT_DEFINITIONS_FROM_WEEK,
        help="first Sunday to include (default: start of the current definitions)",
    )
    parser.add_argument(
        "--open", action="store_true", help="open the file in the default browser"
    )
    args = parser.parse_args(argv)
    try:
        out = build(args.db or staffing_db_path(), args.out, args.from_week)
    except FileNotFoundError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"Dashboard written to {out}")
    if args.open:
        webbrowser.open(out.resolve().as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
