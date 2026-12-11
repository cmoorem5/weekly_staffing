"""Overtime spend for the leadership dashboard (plain sqlite3, role totals only).

Reads the tables the Overtime spend page fills (``ot_pay_periods``,
``ot_budgets``, ``ot_person_fy``) from the dashboard's database snapshot and
returns one JSON-safe dict, or None when no payroll workbook has been
imported. Per-person rows are summed in SQL and never leave this module, so a
file emailed from the dashboard carries no names.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date

from .ot_spend import (
    ROLE_LABELS,
    ROLES,
    budget_status,
    fy_for_pay_date,
    fy_pay_dates,
    trend_direction,
)


def _has_table(con: sqlite3.Connection, name: str) -> bool:
    return (
        con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        is not None
    )


def load_ot_spend(db_file: str) -> dict | None:
    con = sqlite3.connect(db_file)
    try:
        if not _has_table(con, "ot_pay_periods"):
            return None
        rows = con.execute(
            "SELECT pay_date, role, total_amount FROM ot_pay_periods"
        ).fetchall()
        if not rows:
            return None
        by_fy: dict[int, dict[date, dict[str, float]]] = defaultdict(
            lambda: defaultdict(dict)
        )
        for pay, role, amt in rows:
            d = date.fromisoformat(pay)
            by_fy[fy_for_pay_date(d)][d][role] = float(amt or 0)
        fy = max(by_fy)
        dates = sorted(by_fy[fy])
        budgets = {}
        if _has_table(con, "ot_budgets"):
            budgets = {
                role: (annual, biweekly)
                for role, annual, biweekly in con.execute(
                    "SELECT role, annual_amount, biweekly_amount FROM ot_budgets WHERE fy=?",
                    (fy,),
                )
            }
        extra: dict[str, float] = {}
        if _has_table(con, "ot_person_fy"):
            extra = {
                role: float(total or 0)
                for role, total in con.execute(
                    "SELECT role, SUM(amount) FROM ot_person_fy WHERE fy=? GROUP BY role",
                    (fy,),
                )
            }
    finally:
        con.close()

    paid = len(dates)
    total_count = len(fy_pay_dates(fy, dates[-1]))
    roles = []
    for role in ROLES:
        series = [by_fy[fy][d].get(role, 0.0) for d in dates]
        total_ot = sum(series)
        annual, biweekly = budgets.get(role, (None, None))
        use_extra = role in extra
        actual = extra[role] if use_extra else total_ot
        st = budget_status(
            actual_to_date=actual,
            biweekly=biweekly,
            annual=annual,
            paid_count=paid,
            total_count=total_count,
        )
        direction, change = trend_direction(series)
        has_budget = bool(annual or biweekly)
        roles.append(
            {
                "role": role,
                "label": ROLE_LABELS[role],
                "total_ot": round(total_ot, 2),
                "actual": round(actual, 2),
                "basis": "extra" if use_extra else "total",
                "has_budget": has_budget,
                "budget_to_date": _r(st.budget_to_date) if has_budget else None,
                "over_under": _r(st.over_under) if has_budget else None,
                "annual": _r(st.annual_budget) if has_budget else None,
                "projected": _r(st.projected_year_end) if has_budget else None,
                "per_remaining": _r(st.remaining_per_pay_date) if has_budget else None,
                "label_status": st.label if has_budget else None,
                "trend": direction,
                "trend_pct": None if change is None else round(change * 100),
                "series": [round(v, 2) for v in series],
            }
        )
    return {
        "fy_name": f"FY{fy % 100:02d}",
        "pay_dates": [d.isoformat() for d in dates],
        "paid": paid,
        "total_count": total_count,
        "total": round(sum(r["total_ot"] for r in roles), 2),
        "last_total": round(sum(r["series"][-1] for r in roles), 2),
        "roles": roles,
    }


def _r(v: float | None) -> float | None:
    return None if v is None else round(v, 2)
