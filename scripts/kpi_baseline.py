#!/usr/bin/env python3
"""
Where OT dependency and shift exception % actually sit, to set realistic goals.

Read-only. Prints, per fiscal year and for the last 26 weeks, the mean, median,
best, worst and middle-half range of each weekly figure, how many weeks met the
goal now in Settings -> KPI thresholds, and a suggested goal: the 25th
percentile of the last full run of weeks (a goal the program beats about one
week in four), rounded to a whole percent. Lower is better for both.

Usage:
    python scripts/kpi_baseline.py
    python scripts/kpi_baseline.py --db archive/staffing_latest.db --from-week 2025-09-28
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from staffing_tool.leadership_kpis import load_weekly_kpis
from staffing_tool.paths import staffing_db_path

KPIS = (("ot", "OT Dependency"), ("exc", "Shift Exception %"))


def fiscal_year(week_start: str) -> int:
    """FY runs Oct 1 to Sep 30; the week's Sunday decides."""
    y, m = int(week_start[:4]), int(week_start[5:7])
    return y + 1 if m >= 10 else y


def summarize(values: list[float]) -> dict[str, float]:
    q = statistics.quantiles(values, n=4) if len(values) >= 2 else [values[0]] * 3
    return {
        "n": len(values),
        "mean": statistics.fmean(values),
        "median": statistics.median(values),
        "best": min(values),
        "worst": max(values),
        "p25": q[0],
        "p75": q[2],
    }


def suggested_goal(values: list[float]) -> float:
    """25th percentile, rounded to a whole percent (lower is better)."""
    return round(summarize(values)["p25"] * 100) / 100


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", default=str(staffing_db_path()))
    ap.add_argument("--from-week", default="2000-01-01")
    args = ap.parse_args()

    data = load_weekly_kpis(args.db, args.from_week)
    if not data or not data["weeks"]:
        print("No weeks found.")
        return 1
    weeks = data["weeks"]
    targets = data["targets"]

    for key, label in KPIS:
        goal = targets.get(label)
        print(f"\n{label}  (goal now: {'n/a' if goal is None else f'<= {goal:.0%}'})")
        groups: dict[str, list[float]] = {}
        for w in weeks:
            groups.setdefault(f"FY{fiscal_year(w['w'])}", []).append(w[key])
        groups["Last 26 weeks"] = [w[key] for w in weeks[-26:]]
        print(
            f"  {'Period':<14}{'Weeks':>6}{'Mean':>8}{'Median':>8}{'Best':>8}"
            f"{'Worst':>8}{'Mid half':>14}{'Met goal':>10}"
        )
        for name, vals in groups.items():
            s = summarize(vals)
            met = (
                "n/a" if goal is None else f"{sum(v <= goal for v in vals)}/{len(vals)}"
            )
            print(
                f"  {name:<14}{s['n']:>6}{s['mean']:>8.1%}{s['median']:>8.1%}"
                f"{s['best']:>8.1%}{s['worst']:>8.1%}"
                f"{f'{s["p25"]:.0%}-{s["p75"]:.0%}':>14}{met:>10}"
            )
        print(
            f"  Suggested goal: <= {suggested_goal(groups['Last 26 weeks']):.0%} "
            "(beaten about one week in four over the last 26 weeks)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
