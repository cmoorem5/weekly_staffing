"""Weekly KPI series for the leadership dashboard (OT, exceptions, coverage by base).

Uses the same ``compute_week_metrics`` as the weekly and monthly reports, so the
figures match them. Runs on the dashboard loader's private copy of the database
(its own engine, disposed before returning), never on the live file.
"""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .metrics import (
    BASE_DISPLAY_ORDER,
    compute_week_metrics,
    coverages_by_week,
)
from .models import BaseConfig, WeeklyStaffing
from .report_data import load_trend_targets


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
            weeks = []
            for row in rows:
                wm = compute_week_metrics(row, cov[str(row.week_start)], configs)
                bm = wm.base_metrics or {}
                weeks.append(
                    {
                        "w": str(row.week_start),
                        "ot": round(wm.ot_dependency, 4),
                        "exc": round(wm.leave_exposure, 4),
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
            return {"weeks": weeks, "targets": load_trend_targets(session)}
    except SQLAlchemyError:
        return None
    finally:
        engine.dispose()
