"""
Monthly staffing report — polished HTML export.

Leadership-level summary for a date range (usually one calendar month): core
staffing KPIs averaged over the period with change vs the prior period,
weekly trend and exception-mix charts, OT by role, base coverage, and a
week-by-week detail table. Same visual family as the weekly and quarterly
HTML reports (see staffing_tool/report_html.py); the Excel export in
monthly_report.py remains the working/analyst format.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

from staffing_tool import report_html as rh
from staffing_tool import report_style as style
from staffing_tool.db import session_scope
from staffing_tool.edu_days import edu_days_by_week
from staffing_tool.leadership_dashboard import load_dashboard_data, summarize_weeks
from staffing_tool.leave_grid import EXCEPTION_GRID_COLS
from staffing_tool.metrics import (
    BASE_DISPLAY_ORDER,
    CURRENT_DEFINITIONS_FROM_WEEK,
    PeriodRollups,
    RoleFill,
    compute_period_rollups,
    compute_role_fill,
    compute_week_metrics,
    coverages_by_week,
    role_ot_totals,
)
from staffing_tool.models import BaseConfig, WeeklyStaffing
from staffing_tool.report_data import kpi_tile_statuses, load_trend_targets
from staffing_tool.report_summary import summary_lines
from staffing_tool.shortfall import (
    analyze_range,
    net_of_hand_corrections,
    reason_table_rows,
)

EM = "n/a"  # empty-cell placeholder (no em dashes in report text)
BASE_ORDER = BASE_DISPLAY_ORDER


def _pct(v: float) -> str:
    return f"{100 * v:.1f}%"


def _short_label(iso: str) -> str:
    d = datetime.strptime(iso, "%Y-%m-%d").date()
    return d.strftime("%b ") + str(d.day)


@dataclass
class MonthlyReportData:
    date_start: str
    date_end: str
    weeks_count: int
    rollups: PeriodRollups
    prior_rollups: PeriodRollups | None
    prior_label: str
    weekly_trend: list[tuple[str, float, float, float]]
    weekly_detail: list[tuple[str, str, str, str, str]]
    leave_breakdown: list[tuple[str, int]]
    ot_by_role: list[tuple[str, int]]
    base_coverage: list[tuple[str, str, str, str, str]]
    role_fill: list[RoleFill]
    # KPI metric name -> green-boundary target (fraction), for trend target lines
    trend_targets: dict[str, float] = field(default_factory=dict)
    # KPI tile label -> (status line, hex color); see report_data.kpi_tile_statuses
    kpi_status: dict[str, tuple[str, str]] = field(default_factory=dict)
    # "Why coverage fell short" rows (shortfall.reason_table_rows); [] = no detail
    reasons: list[list[str]] = field(default_factory=list)
    # Sunday week_start of each weekly_detail row, in the same order
    week_starts: list[str] = field(default_factory=list)
    # Day-by-day vehicle shifts (leadership_dashboard.summarize_weeks); None when
    # no week in the window has saved schedule detail
    vehicle: dict | None = None
    # EDU (paid class) days by role per week; None = week has no person detail
    edu_days: dict[str, dict[str, int] | None] = field(default_factory=dict)


def _vehicle_summary(db_path: str, week_starts: list[str]) -> dict | None:
    """Day-by-day vehicle shifts for the window, or None without schedule detail."""
    from_week = max(CURRENT_DEFINITIONS_FROM_WEEK, min(week_starts))
    try:
        payload = load_dashboard_data(db_path, from_week)
    except (OSError, sqlite3.Error):
        return None  # older database without the schedule detail tables
    return summarize_weeks(payload, week_starts)


def _period_rollups(session, start_s: str, end_s: str) -> PeriodRollups | None:
    """Rollups for weeks whose Sunday week_start falls inside the window."""
    weeks = (
        session.query(WeeklyStaffing)
        .filter(WeeklyStaffing.week_start >= start_s)
        .filter(WeeklyStaffing.week_start <= end_s)
        .order_by(WeeklyStaffing.week_start)
        .all()
    )
    if not weeks:
        return None
    base_configs = session.query(BaseConfig).all()
    cov = coverages_by_week(session, [str(w.week_start) for w in weeks])
    metrics = [
        compute_week_metrics(row, cov[str(row.week_start)], base_configs)
        for row in weeks
    ]
    return compute_period_rollups(metrics)


def load_monthly_report_data(
    db_path: str, date_start: str, date_end: str
) -> MonthlyReportData:
    try:
        ds = datetime.strptime(date_start, "%Y-%m-%d").date()
        de = datetime.strptime(date_end, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("date_start and date_end must be YYYY-MM-DD.") from exc
    if ds > de:
        raise ValueError("date_start must be on or before date_end.")

    with session_scope(db_path) as session:
        week_rows = (
            session.query(WeeklyStaffing)
            .filter(WeeklyStaffing.week_start >= date_start)
            .filter(WeeklyStaffing.week_start <= date_end)
            .order_by(WeeklyStaffing.week_start)
            .all()
        )
        if not week_rows:
            raise ValueError(f"No staffing weeks between {date_start} and {date_end}.")
        base_configs = session.query(BaseConfig).all()

        weekly_trend: list[tuple[str, float, float, float]] = []
        weekly_detail: list[tuple[str, str, str, str, str]] = []
        leave_totals = {code: 0 for code in EXCEPTION_GRID_COLS}
        ot_rn = ot_medic = ot_emt = 0
        base_rw: dict[str, int] = {b: 0 for b in BASE_ORDER}
        base_gr: dict[str, int] = {b: 0 for b in BASE_ORDER}
        base_rw_plan: dict[str, int] = {b: 0 for b in BASE_ORDER}
        metrics_list = []
        cov = coverages_by_week(session, [str(r.week_start) for r in week_rows])

        for row in week_rows:
            wm = compute_week_metrics(row, cov[str(row.week_start)], base_configs)
            metrics_list.append(wm)
            label = _short_label(str(row.week_start))
            weekly_trend.append(
                (
                    label,
                    wm.staffing_rate * 100,
                    wm.ot_dependency * 100,
                    wm.leave_exposure * 100,
                )
            )
            weekly_detail.append(
                (
                    label,
                    _pct(wm.staffing_rate),
                    _pct(wm.ot_dependency),
                    _pct(wm.leave_exposure),
                    str(wm.vacancies),
                )
            )
            ws_row = cast(Any, row)
            leave_totals["AT"] += int(ws_row.leave_at or 0)
            leave_totals["LT"] += int(ws_row.leave_lt or 0)
            leave_totals["SICK"] += int(ws_row.leave_sick or 0)
            leave_totals["LOA"] += int(ws_row.leave_loa or 0) + int(
                ws_row.leave_pfml or 0
            )
            leave_totals["JURY"] += int(ws_row.leave_jury or 0)
            leave_totals["BREV"] += int(ws_row.leave_brev or 0)
            role_ot = role_ot_totals(row)
            ot_rn += role_ot["RN"]
            ot_medic += role_ot["MEDIC"]
            ot_emt += role_ot["EMT"]
            bm = wm.base_metrics or {}
            for base in BASE_ORDER:
                m = bm.get(base, {})
                base_rw[base] += int(m.get("rw_staffed", 0))
                base_gr[base] += int(m.get("gr_staffed", 0))
                # Net plan: an aircraft out of service comes off that week's plan.
                base_rw_plan[base] += int(m.get("rw_planned", 0))

        rollups = compute_period_rollups(metrics_list)
        if rollups is None:
            raise ValueError("Could not compute period rollups.")

        # Prior window of the same length, ending the day before the start.
        window_days = (de - ds).days
        prior_end = ds - timedelta(days=1)
        prior_start = prior_end - timedelta(days=window_days)
        prior_rollups = _period_rollups(
            session, prior_start.isoformat(), prior_end.isoformat()
        )
        prior_label = f"{prior_start:%b %d} to {prior_end:%b %d, %Y}"

        n = rollups.n_weeks
        base_coverage: list[tuple[str, str, str, str, str]] = []
        # Ground is a system target (crews move between bases), so each base
        # shows its share of the ground shifts actually staffed, not a % of a
        # per-base plan.
        gr_total = sum(base_gr.get(b, 0) for b in BASE_ORDER)
        for base in BASE_ORDER:
            rw_cap = base_rw_plan.get(base, 0)
            rw_n = base_rw.get(base, 0)
            gr_n = base_gr.get(base, 0)
            base_coverage.append(
                (
                    base,
                    str(rw_n) if rw_n else EM,
                    _pct(rw_n / rw_cap)
                    if rw_cap and rw_n
                    else (EM if not rw_cap else "0.0%"),
                    str(gr_n) if gr_n else EM,
                    _pct(gr_n / gr_total) if gr_n and gr_total else EM,
                )
            )

        return MonthlyReportData(
            date_start=date_start,
            date_end=date_end,
            weeks_count=n,
            rollups=rollups,
            prior_rollups=prior_rollups,
            prior_label=prior_label,
            weekly_trend=weekly_trend,
            weekly_detail=weekly_detail,
            leave_breakdown=[
                (code, leave_totals[code]) for code in EXCEPTION_GRID_COLS
            ],
            ot_by_role=[("RN", ot_rn), ("Paramedic", ot_medic), ("EMT", ot_emt)],
            base_coverage=base_coverage,
            reasons=reason_table_rows(
                net_of_hand_corrections(
                    session,
                    analyze_range(
                        session,
                        date.fromisoformat(str(week_rows[0].week_start)),
                        date.fromisoformat(str(week_rows[-1].week_start))
                        + timedelta(days=6),
                        tracked_only=True,
                    ),
                    [str(r.week_start) for r in week_rows],
                )
            ),
            role_fill=compute_role_fill(
                session, [str(row.week_start) for row in week_rows]
            ),
            week_starts=[str(row.week_start) for row in week_rows],
            edu_days=edu_days_by_week(session, [str(r.week_start) for r in week_rows]),
            vehicle=_vehicle_summary(db_path, [str(r.week_start) for r in week_rows]),
            trend_targets=load_trend_targets(session),
            kpi_status=kpi_tile_statuses(
                session,
                {
                    "Staffing Rate": rollups.avg_staffing_rate,
                    "OT Dependency": rollups.avg_ot_dependency,
                    "Shift Exception %": rollups.avg_leave_exposure,
                    "System RW %": rollups.avg_system_rw_pct,
                    "System GR %": rollups.avg_system_gr_pct,
                },
            ),
        )


def _headline_kpis(data: MonthlyReportData) -> list[tuple]:
    """KPI cells with change vs the prior period when it has data."""
    r, p = data.rollups, data.prior_rollups
    spec = [
        ("Staffing Rate", r.avg_staffing_rate, "avg_staffing_rate", True),
        ("Day Fill", r.avg_day_staffing_rate, "avg_day_staffing_rate", True),
        ("Night Fill", r.avg_night_staffing_rate, "avg_night_staffing_rate", True),
        ("OT Dependency", r.avg_ot_dependency, "avg_ot_dependency", False),
        ("Shift Exception %", r.avg_leave_exposure, "avg_leave_exposure", False),
        ("System RW %", r.avg_system_rw_pct, "avg_system_rw_pct", True),
        ("System GR %", r.avg_system_gr_pct, "avg_system_gr_pct", True),
    ]
    kpis: list[tuple] = []
    for label, value, attr, higher_better in spec:
        if p is not None:
            kpis.append(
                (
                    label,
                    _pct(value),
                    rh.delta_html(
                        value, getattr(p, attr), higher_is_better=higher_better
                    ),
                )
            )
        else:
            kpis.append((label, _pct(value)))
    return kpis


def _summary(data: MonthlyReportData) -> list[str]:
    """Plain-language lines for the top of the report; facts against targets."""
    r = data.rollups
    lines = summary_lines(
        unit="week",
        buckets=data.weekly_trend,
        avg_staffing=r.avg_staffing_rate,
        avg_ot=r.avg_ot_dependency,
        targets=data.trend_targets,
        base_coverage=data.base_coverage,
    )
    v = data.vehicle
    if v and v["plan"]:
        extra = (
            f", {v['extra']} of them extra vehicles above the daily plan"
            if (v["extra"])
            else ""
        )
        partial = (
            f" ({v['n_weeks']} of {data.weeks_count} weeks have saved schedule detail)"
            if v["n_weeks"] < data.weeks_count
            else ""
        )
        lines.append(
            f"Counted day by day, {v['ins']} of {v['plan']} planned vehicle shifts "
            f"were in service ({_pct(v['ins'] / v['plan'])}){extra}{partial}."
        )
    edu = [c for c in data.edu_days.values() if c is not None]
    if edu:
        total = sum(sum(c.values()) for c in edu)
        partial = (
            f" ({len(edu)} of {data.weeks_count} weeks have schedule detail)"
            if len(edu) < data.weeks_count
            else ""
        )
        lines.append(
            f"{total} EDU days (paid class time), {total / len(edu):.1f} a week"
            f"{partial}."
        )
    return lines


def _missing_weeks(data: MonthlyReportData) -> list[str]:
    """Sundays missing between the first and last week in the report."""
    starts = [date.fromisoformat(w) for w in data.week_starts]
    missing: list[str] = []
    for a, b in zip(starts, starts[1:]):
        cur = a + timedelta(days=7)
        while cur < b:
            missing.append(_short_label(cur.isoformat()))
            cur += timedelta(days=7)
    return missing


def _week_rows(data: MonthlyReportData) -> list[list[str]]:
    """Week-by-week rows: stored rates plus the day-by-day vehicle count."""
    v = data.vehicle
    rows: list[list[str]] = []
    for ws, (label, staffing, ot, exc, vac) in zip(
        data.week_starts, data.weekly_detail
    ):
        day = EM
        w = v["weeks"].get(ws) if v else None
        if w and w["plan"]:
            day = _pct(w["ins"] / w["plan"])
            if w["extra"]:
                day += f" (+{w['extra']} extra)"
        edu = data.edu_days.get(ws)
        rows.append(
            [label, staffing, day, ot, exc, vac, str(sum(edu.values())) if edu else EM]
            if edu is not None
            else [label, staffing, day, ot, exc, vac, EM]
        )
    r = data.rollups
    total_day = _pct(v["ins"] / v["plan"]) if v and v["plan"] else EM
    vacancies = sum(int(row[4]) for row in data.weekly_detail)
    known = [c for c in data.edu_days.values() if c is not None]
    rows.append(
        [
            "Period",
            _pct(r.avg_staffing_rate),
            total_day,
            _pct(r.avg_ot_dependency),
            _pct(r.avg_leave_exposure),
            str(vacancies),
            str(sum(sum(c.values()) for c in known)) if known else EM,
        ]
    )
    return rows


def build_monthly_html(
    data: MonthlyReportData, output_path: str, notes: str = ""
) -> str:
    # Chart builders are shared with the quarterly report; they only read
    # .weekly_trend / .leave_breakdown, so a namespace stand-in works.
    from staffing_tool.quarterly_pdf_report import (
        _build_base_coverage_fig,
        _build_trend_fig,
    )

    ctx = SimpleNamespace(
        weekly_trend=data.weekly_trend, leave_breakdown=data.leave_breakdown
    )
    trend_b64 = rh.fig_to_png_base64(_build_trend_fig(ctx)) if data.weekly_trend else ""

    counts = sorted(data.leave_breakdown, key=lambda r: r[1], reverse=True)
    top2 = {code for code, count in counts[:2] if count > 0}

    body = rh.section_bar("SUMMARY")
    body += rh.body_cell(rh.summary_list(_summary(data) + rh.clean_notes(notes)))

    # Two rows keep the tile labels on one line: coverage first, then the mix.
    tiles = {k[0]: k for k in _headline_kpis(data)}
    top_row = [tiles[n] for n in ("Staffing Rate", "System RW %", "System GR %")]
    mix_row = [
        tiles[n]
        for n in ("Day Fill", "Night Fill", "OT Dependency", "Shift Exception %")
    ]
    kpi_note = (
        rh.note(
            f"Averages for the period. Change shown vs prior period "
            f"({data.prior_label}), in percentage points."
        )
        if data.prior_rollups
        else rh.note("Averages for the period. No prior-period data to compare.")
    )
    body += rh.section_bar("KEY PERFORMANCE INDICATORS")
    body += rh.body_cell(
        rh.kpi_strip(top_row, data.kpi_status)
        + '<div style="height:8px;"></div>'
        + rh.kpi_strip(mix_row, data.kpi_status)
        + kpi_note
    )

    if trend_b64:
        body += rh.section_bar("WEEKLY TREND THIS PERIOD")
        body += rh.body_cell(rh.chart_img(trend_b64, "Weekly staffing trend"))

    body += rh.section_bar("WEEK BY WEEK")
    gaps = _missing_weeks(data)
    week_note = (
        "Staffing Rate is the weekly report figure, capped at 100% for each week and "
        "including corrections entered after the schedule import. Day by day "
        "counts the vehicle shifts in service, each day on its own against the plan "
        "of 12 a day, so an extra vehicle on one day does not offset an open vehicle "
        "on another. EDU days are paid class time (RN, Medic and EMT days)."
        if data.vehicle
        else "Staffing Rate is the weekly report figure."
    )
    if gaps:
        week_note += (
            f" No data for the week of {', '.join(gaps)}; it is left out of the "
            "period figures."
        )
    body += rh.body_cell(
        rh.data_table(
            [
                "Week",
                "Staffing Rate",
                "Day by day",
                "OT Dependency",
                "Exception %",
                "Vacancies",
                "EDU days",
            ],
            _week_rows(data),
            right_cols={1, 2, 3, 4, 5, 6},
            total_row=True,
        )
        + rh.note(week_note)
    )

    body += rh.section_bar("COVERAGE BY BASE")
    body += rh.body_cell(
        rh.chart_img(
            rh.fig_to_png_base64(_build_base_coverage_fig(data)), "Coverage by base"
        )
        + '<div style="height:12px;"></div>'
        + rh.data_table(
            style.BASE_COVERAGE_HEADERS,
            [list(r) for r in data.base_coverage],
            right_cols={1, 2, 3, 4},
        )
    )
    body += rh.reasons_block(data.reasons)

    if any(rf.worked for rf in data.role_fill):
        body += rh.section_bar("FILL RATE BY ROLE")
        body += rh.body_cell(
            rh.data_table(
                ["Role", "Worked", "Capacity", "Fill Rate"],
                [
                    [rf.label, str(rf.worked), str(rf.capacity), _pct(rf.rate)]
                    for rf in data.role_fill
                ],
                right_cols={1, 2, 3},
            )
            + rh.note(
                "Worked = staffed + OT person-shifts from the imported "
                "schedules; capacity is the weekly plan per role &times; weeks."
            )
        )

    ot_total = sum(v for _, v in data.ot_by_role)
    ot_rows = [[label, str(v)] for label, v in data.ot_by_role]
    ot_rows.append(["Total", str(ot_total)])
    body += rh.section_bar("OVERTIME BY ROLE")
    body += rh.body_cell(
        rh.data_table(["Role", "OT Shifts"], ot_rows, right_cols={1}, total_row=True)
    )

    grid_label = ", ".join(EXCEPTION_GRID_COLS)
    top2_note = ", ".join(f"{code} ({count})" for code, count in counts if code in top2)
    body += rh.section_bar(f"EXCEPTIONS ({grid_label})")
    body += rh.body_cell(
        rh.exception_mix_table(data.leave_breakdown, top2)
        + rh.note(f"Top drivers: {top2_note or 'n/a'}.")
    )

    html = rh.report_shell(
        title="MONTHLY STAFFING REPORT",
        subtitle=f"Leadership summary &nbsp;|&nbsp; {data.date_start} to {data.date_end}",
        meta=(
            f"Weeks included: {data.weeks_count} &middot; "
            f"Prepared {date.today():%B %d, %Y} &middot; CONFIDENTIAL"
        ),
        body=body,
        doc_title=f"Monthly Staffing Report, {data.date_start} to {data.date_end}",
    )
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    return output_path


def export_monthly_report_html(
    db_path: str,
    date_start: str,
    date_end: str,
    output_dir: str,
    notes: str = "",
) -> str:
    data = load_monthly_report_data(db_path, date_start, date_end)
    os.makedirs(output_dir, exist_ok=True)
    safe_start = date_start.replace("-", "")
    safe_end = date_end.replace("-", "")
    out_path = os.path.join(
        output_dir, f"Monthly_staffing_{safe_start}_to_{safe_end}.html"
    )
    return build_monthly_html(data, out_path, notes)
