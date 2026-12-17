"""Weekly KPI series for the leadership dashboard (OT, exceptions, coverage by base).

Uses the same ``compute_week_metrics`` as the weekly and monthly reports, so the
figures match them. Runs on the dashboard loader's private copy of the database
(its own engine, disposed before returning), never on the live file.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .fiscal_year import fy_label_year, fy_week1_sunday_containing
from .metrics import (
    BASE_DISPLAY_ORDER,
    ROLE_CAPACITY_PER_WEEK,
    TOTAL_PERSON_SHIFTS,
    compute_role_fill_by_week,
    compute_week_metrics,
    coverages_by_week,
    role_ot_totals,
)
from .models import BaseConfig, WeeklyPersonShift, WeeklyStaffing
from .report_data import load_trend_targets
from .training_days import group_codes, load_training_groups, training_days_by_week


def fiscal_year_of_week(week_start: str) -> int:
    """Fiscal year label (FY2027 = the year ending Sept 2027) for a week's Sunday."""
    return fy_label_year(fy_week1_sunday_containing(date.fromisoformat(week_start)))


def fy_kpi_averages(session: Session) -> list[dict]:
    """Mean weekly OT dependency and shift exception % per fiscal year.

    Over every stored week, not the dashboard's date window, so a year to date
    can sit beside the prior full year. Each year is the plain mean of its
    weekly ratios (the report KPI rule); the newest year is to date.
    """
    rows = session.query(WeeklyStaffing).order_by(WeeklyStaffing.week_start).all()
    if not rows:
        return []
    configs = session.query(BaseConfig).all()
    cov = coverages_by_week(session, [str(r.week_start) for r in rows])
    by_fy: dict[int, list[tuple[float, float]]] = {}
    for row in rows:
        wm = compute_week_metrics(row, cov[str(row.week_start)], configs)
        by_fy.setdefault(fiscal_year_of_week(str(row.week_start)), []).append(
            (wm.ot_dependency, wm.leave_exposure)
        )
    return [
        {
            "fy": fy,
            "weeks": len(vals),
            "ot": round(sum(v[0] for v in vals) / len(vals), 4),
            "exc": round(sum(v[1] for v in vals) / len(vals), 4),
        }
        for fy, vals in sorted(by_fy.items())
    ]


def load_weekly_kpis(db_file: str, from_week: str) -> dict | None:
    """Per-week OT dependency, shift exception % and base coverage counts.

    Returns ``{"weeks": [...], "targets": {...}}`` or None when the database
    predates the tables or columns the metrics need.
    """
    engine = create_engine(f"sqlite:///{db_file}")
    try:
        with Session(engine) as session:
            rows = (
                session.query(WeeklyStaffing)
                .filter(WeeklyStaffing.week_start >= from_week)
                .order_by(WeeklyStaffing.week_start)
                .all()
            )
            if not rows:
                return None
            configs = session.query(BaseConfig).all()
            cov = coverages_by_week(session, [str(r.week_start) for r in rows])
            starts = [str(r.week_start) for r in rows]
            trn = training_days_by_week(session, starts)
            tgroups = load_training_groups(session)
            fill = compute_role_fill_by_week(session, starts)
            has_detail = {
                str(w)
                for (w,) in session.query(WeeklyPersonShift.week_start)
                .filter(WeeklyPersonShift.week_start.in_(starts))
                .distinct()
                .all()
            }
            weeks = []
            for row in rows:
                w = str(row.week_start)
                ot_role = role_ot_totals(row)
                wm = compute_week_metrics(row, cov[str(row.week_start)], configs)
                bm = wm.base_metrics or {}
                weeks.append(
                    {
                        "w": str(row.week_start),
                        "ot": round(wm.ot_dependency, 4),
                        "exc": round(wm.leave_exposure, 4),
                        # Exceptions by type (PFML counts as LOA, like the KPI).
                        "lv": {
                            "AT": int(row.leave_at or 0),
                            "LT": int(row.leave_lt or 0),
                            "SICK": int(row.leave_sick or 0),
                            "LOA": int(row.leave_loa or 0) + int(row.leave_pfml or 0),
                            "JURY": int(row.leave_jury or 0),
                            "BREV": int(row.leave_brev or 0),
                        },
                        "tr": int(row.training_shifts or 0),
                        # Training people-days by code, [RN, Medic, EMT] each;
                        # None for a week without person detail.
                        "trn": (
                            {
                                code: [roles.get(r, 0) for r in ("RN", "MEDIC", "EMT")]
                                for code, roles in group_codes(trn[w], tgroups).items()
                            }
                            if trn.get(w) is not None
                            else None
                        ),
                        # Seats worked and OT shifts per role [RN, Medic, EMT].
                        "rf": (
                            [
                                next(f.worked for f in fill[w] if f.role == r)
                                for r in ("RN", "MEDIC", "EMT")
                            ]
                            if w in has_detail
                            else None
                        ),
                        "otr": [ot_role[r] for r in ("RN", "MEDIC", "EMT")],
                        # [rotor wing staffed, net rotor wing plan, ground staffed]
                        "b": {
                            base: [
                                int(bm.get(base, {}).get("rw_staffed", 0)),
                                int(bm.get(base, {}).get("rw_planned", 0)),
                                int(bm.get(base, {}).get("gr_staffed", 0)),
                            ]
                            for base in BASE_DISPLAY_ORDER
                        },
                    }
                )
            return {
                "weeks": weeks,
                "targets": load_trend_targets(session),
                "fy": fy_kpi_averages(session),
                "capacity": [ROLE_CAPACITY_PER_WEEK[r] for r in ("RN", "MEDIC", "EMT")],
                "seat_shifts": TOTAL_PERSON_SHIFTS,
            }
    except SQLAlchemyError:
        return None
    finally:
        engine.dispose()
