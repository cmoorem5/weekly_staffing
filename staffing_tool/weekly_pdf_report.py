"""
Weekly staffing PDF + HTML report builder (data from staffing.db).

Visual style: staffing_tool/report_style.py + docs/BMF_Visual_Style_Spec.md
"""

from __future__ import annotations

import base64
import os
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any, cast

import matplotlib.pyplot as plt
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from staffing_tool import report_html as rh
from staffing_tool import report_style as style
from staffing_tool.db import session_scope
from staffing_tool.edu_days import edu_days_by_week, edu_text
from staffing_tool.leave_grid import (
    EXCEPTION_COL_BREAKDOWN_KEYS,
    EXCEPTION_GRID_COLS,
    EXCEPTION_GRID_ROLES,
)
from staffing_tool.manager_roster import manager_last_names_upper_from_session
from staffing_tool.metrics import (
    BASE_DISPLAY_ORDER,
    REQUIRED_DAY,
    REQUIRED_NIGHT,
    compute_role_fill,
    compute_week_metrics,
    role_ot_totals,
)
from staffing_tool.models import (
    BaseConfig,
    WeeklyBaseCoverage,
    WeeklyDailyDetail,
    WeeklyLeaveDetail,
    WeeklyStaffing,
)
from staffing_tool.report_data import kpi_tile_statuses, load_trend_targets
from staffing_tool.schedule_import import (
    DailyDetailDay,
    aggregate_week_from_records,
    find_schedule_workbook_for_week,
    parse_ops_view_daily,
    parse_schedule_workbook,
)
from staffing_tool.shortfall import (
    analyze_week,
    net_of_hand_corrections,
    reason_table_rows,
)

EM = "n/a"
BASE_ORDER = BASE_DISPLAY_ORDER
DAILY_CREW_TARGET = REQUIRED_DAY // 7 + REQUIRED_NIGHT // 7  # 12

ROLE_LABELS = {
    "RN": "RN",
    "Medic": "Paramedic",
    "EMT": "EMT",
    "Pilot": "Pilot",
}


@dataclass
class WeeklyReportContext:
    week_start: str
    week_of: str
    week_dates: str
    prepared_date: str
    kpi_data: list[tuple[str, str]]
    daily_data: list[tuple[str, str, str, str, str]]
    daily_totals: tuple[str, str, str, str]  # filled/target, rw, gr, exceptions
    base_coverage: list[tuple[str, str, str, str, str]]
    leave_breakdown: list[tuple[str, int]]
    # label, day, night, total. Day/night are None on legacy weeks, which
    # store per-role OT only in the aggregate columns (see role_ot_totals).
    ot_by_role: list[tuple[str, int | None, int | None, int]]
    ot_total_day: int | None
    ot_total_night: int | None
    exception_by_role: list[tuple[str, int, int, int, int, int, int]]  # label + 6 cols
    exception_col_totals: tuple[int, int, int, int, int, int]
    trend_data: list[tuple[str, float, float, float]] = field(default_factory=list)
    # Day/night staffing split and per-role fill (HTML export sections)
    day_night_fill: list[tuple[str, str, str]] = field(default_factory=list)
    role_fill: list[tuple[str, str, str, str]] = field(default_factory=list)
    # KPI metric name -> green-boundary target (fraction), for trend target lines
    trend_targets: dict[str, float] = field(default_factory=dict)
    # KPI tile label -> (status line, hex color); see report_data.kpi_tile_statuses
    kpi_status: dict[str, tuple[str, str]] = field(default_factory=dict)
    # "Why coverage fell short" rows (shortfall.reason_table_rows); [] = no detail
    reasons: list[list[str]] = field(default_factory=list)
    # EDU (paid class) days by role; None = the week has no person-level rows
    edu_days: dict[str, int] | None = None

    @property
    def has_daily_detail(self) -> bool:
        """Per-day rows exist (weeks imported without them show "— / 12")."""
        return any(not row[1].startswith(EM) for row in self.daily_data)

    @property
    def has_role_exceptions(self) -> bool:
        """Per-role exception counts exist, or the week truly had none.

        A week imported without per-role leave detail has exceptions in its
        totals but zeros by role; printing those zeros reads as real data.
        """
        return any(self.exception_col_totals) or not any(
            count for _code, count in self.leave_breakdown
        )


# Shown in place of a section whose data the week was imported without.
NO_DAILY_DETAIL_NOTE = (
    "Per-day detail isn't available for this week. It fills in when the "
    "week's schedule workbook is imported (Import schedule)."
)
NO_ROLE_EXCEPTIONS_NOTE = (
    "Exceptions by role aren't available for this week: it was imported "
    "without per-role detail. Week totals are in the exception breakdown above."
)


def _pct(v: float) -> str:
    return style.pct(v)


def _short_label(iso: str) -> str:
    return style.short_label(iso)


def _exc_count(
    breakdown: dict[tuple[str, str], int],
    role: str,
    keys: list[str],
) -> int:
    return sum(breakdown.get((role, k), 0) for k in keys)


def _schedule_search_dirs(db_path: str) -> list[str]:
    root = Path(db_path).resolve().parent
    return [str(root / "uploads"), str(root / "archive")]


def _persist_daily_detail_rows(
    session,
    week_start: str,
    daily_detail: list[DailyDetailDay],
) -> None:
    session.query(WeeklyDailyDetail).filter(
        WeeklyDailyDetail.week_start == week_start
    ).delete()
    for day in daily_detail:
        session.add(
            WeeklyDailyDetail(
                week_start=week_start,
                day_date=day.day_date.isoformat(),
                filled=day.filled,
                rw=day.rw,
                gr=day.gr,
                exceptions=day.exceptions,
            )
        )


def _backfill_daily_detail(session, week_start: str, db_path: str) -> bool:
    """Try to rebuild daily detail from a schedule workbook on disk."""
    path = find_schedule_workbook_for_week(week_start, _schedule_search_dirs(db_path))
    if not path:
        return False
    mgr = frozenset(manager_last_names_upper_from_session(session))
    records, _issues, ops_coverage = parse_schedule_workbook(
        path,
        week_start=week_start,
        manager_last_names_upper=mgr,
    )
    if not records:
        return False
    ops_daily = (
        parse_ops_view_daily(path, week_start) if ops_coverage is not None else None
    )
    agg = aggregate_week_from_records(
        week_start,
        records,
        ops_coverage=ops_coverage,
        ops_daily=ops_daily,
    )
    if not agg.daily_detail:
        return False
    _persist_daily_detail_rows(session, week_start, agg.daily_detail)
    session.flush()
    return True


def _daily_row_tuple(
    day_date: date,
    filled: int,
    rw: int,
    gr: int,
    exc: int,
    target: int = DAILY_CREW_TARGET,
) -> tuple[str, str, str, str, str]:
    label = f"{day_date.strftime('%A')} {day_date.month}/{day_date.day}"
    return (
        label,
        f"{filled} / {target}",
        str(rw),
        str(gr),
        str(exc),
    )


def _week_dates(week_start: str) -> list[date]:
    start = datetime.strptime(week_start, "%Y-%m-%d").date()
    return [start + timedelta(days=i) for i in range(7)]


def _load_daily_data(
    session,
    week_start: str,
    db_path: str,
) -> list[tuple[str, str, str, str, str]]:
    rows = (
        session.query(WeeklyDailyDetail)
        .filter(WeeklyDailyDetail.week_start == week_start)
        .order_by(WeeklyDailyDetail.day_date)
        .all()
    )
    if not rows:
        if _backfill_daily_detail(session, week_start, db_path):
            rows = (
                session.query(WeeklyDailyDetail)
                .filter(WeeklyDailyDetail.week_start == week_start)
                .order_by(WeeklyDailyDetail.day_date)
                .all()
            )
    live = analyze_week(session, week_start, tracked_only=True)
    if live is not None and live.days_analyzed:
        # Current weeks: RW and GR come from the saved schedule against the plan
        # (net of vehicles marked "no vehicle"), so a day can never show more
        # aircraft than the plan allows. Exceptions stay as imported.
        exc_by_day = {r.day_date: int(r.exceptions) for r in rows}
        out = []
        for d in _week_dates(week_start):
            rw = live.day_staffed[(d, "RW")]
            gr_all = live.day_staffed_all[(d, "GR")]
            gr_plan = live.day_planned[(d, "GR")]
            out.append(
                _daily_row_tuple(
                    d,
                    rw + min(gr_all, gr_plan),
                    rw,
                    gr_all,
                    exc_by_day.get(d.isoformat(), 0),
                    target=live.day_planned[(d, "RW")] + gr_plan,
                )
            )
        return out
    if rows:
        return [
            _daily_row_tuple(
                datetime.strptime(r.day_date, "%Y-%m-%d").date(),
                int(r.filled),
                int(r.rw),
                int(r.gr),
                int(r.exceptions),
            )
            for r in rows
        ]

    start = datetime.strptime(week_start, "%Y-%m-%d").date()
    placeholder = f"{EM} / {DAILY_CREW_TARGET}"
    return [
        (
            f"{(start + timedelta(days=i)).strftime('%A')} "
            f"{(start + timedelta(days=i)).month}/{(start + timedelta(days=i)).day}",
            placeholder,
            EM,
            EM,
            EM,
        )
        for i in range(7)
    ]


def _week_display(iso: str) -> tuple[str, str]:
    start = datetime.strptime(iso, "%Y-%m-%d").date()
    end = start + timedelta(days=6)
    week_of = start.strftime("%B %d, %Y")
    if start.year == end.year:
        week_dates = f"{start.strftime('%b %d')} \u2013 {end.strftime('%b %d, %Y')}"
    else:
        week_dates = f"{start.strftime('%b %d, %Y')} \u2013 {end.strftime('%b %d, %Y')}"
    return week_of, week_dates


def list_week_starts(db_path: str) -> list[str]:
    with session_scope(db_path) as session:
        rows = (
            session.query(WeeklyStaffing.week_start)
            .order_by(WeeklyStaffing.week_start.desc())
            .all()
        )
        return [r[0] for r in rows]


def load_week_report_data(db_path: str, week_start: str) -> WeeklyReportContext:
    with session_scope(db_path) as session:
        row = (
            session.query(WeeklyStaffing)
            .filter(WeeklyStaffing.week_start == week_start)
            .first()
        )
        if not row:
            raise ValueError(f"No staffing data for week starting {week_start}.")

        coverages = (
            session.query(WeeklyBaseCoverage)
            .filter(WeeklyBaseCoverage.week_start == week_start)
            .all()
        )
        base_configs = session.query(BaseConfig).all()
        metrics = compute_week_metrics(row, coverages, base_configs)
        ws = cast(Any, row)

        leave_breakdown = [
            ("AT", int(ws.leave_at)),
            ("LT", int(ws.leave_lt)),
            ("SICK", int(ws.leave_sick)),
            ("LOA", int(ws.leave_loa) + int(ws.leave_pfml or 0)),
            ("JURY", int(ws.leave_jury)),
            ("BREV", int(ws.leave_brev)),
        ]

        leave_details = (
            session.query(WeeklyLeaveDetail)
            .filter(WeeklyLeaveDetail.week_start == week_start)
            .all()
        )
        detail_breakdown = {(r.role, r.leave_type): int(r.count) for r in leave_details}
        exception_by_role: list[tuple[str, int, int, int, int, int, int]] = []
        for role in EXCEPTION_GRID_ROLES:
            vals = tuple(
                _exc_count(detail_breakdown, role, EXCEPTION_COL_BREAKDOWN_KEYS[col])
                for col in EXCEPTION_GRID_COLS
            )
            exception_by_role.append((ROLE_LABELS.get(role, role), *vals))
        exception_col_totals = tuple(
            sum(
                _exc_count(detail_breakdown, r, EXCEPTION_COL_BREAKDOWN_KEYS[col])
                for r in EXCEPTION_GRID_ROLES
            )
            for col in EXCEPTION_GRID_COLS
        )

        # Day/night split when the week has one; otherwise the legacy per-role
        # totals via role_ot_totals, with day/night shown as unknown. Reading
        # only the split columns reported 0 OT per role on every legacy week
        # while the OT Dependency KPI above it was non-zero.
        split = [
            (ROLE_LABELS["RN"], int(ws.ot_rn_day or 0), int(ws.ot_rn_night or 0)),
            (
                ROLE_LABELS["Medic"],
                int(ws.ot_medic_day or 0),
                int(ws.ot_medic_night or 0),
            ),
            (ROLE_LABELS["EMT"], int(ws.ot_emt_day or 0), int(ws.ot_emt_night or 0)),
        ]
        ot_by_role: list[tuple[str, int | None, int | None, int]]
        if any(day or night for _, day, night in split):
            ot_by_role = [(lab, d, n, d + n) for lab, d, n in split]
            ot_total_day = sum(d for _, d, _ in split)
            ot_total_night = sum(n for _, _, n in split)
        else:
            role_ot = role_ot_totals(row)
            ot_by_role = [
                (ROLE_LABELS[key], None, None, role_ot[metric_key])
                for key, metric_key in (
                    ("RN", "RN"),
                    ("Medic", "MEDIC"),
                    ("EMT", "EMT"),
                )
            ]
            ot_total_day = ot_total_night = None

        cfg_by_name = {b.base_name: b for b in base_configs}
        base_coverage: list[tuple[str, str, str, str, str]] = []
        bm = metrics.base_metrics or {}
        for base in BASE_ORDER:
            if base not in bm and base not in cfg_by_name:
                continue
            m = bm.get(base, {})
            cfg = cfg_by_name.get(base)
            rw_cap = int(cfg.rw_total_unit_days) if cfg else 0
            rw_n = int(m.get("rw_staffed", 0))
            gr_n = int(m.get("gr_staffed", 0))
            # Every aircraft-day marked "no vehicle": nothing to staff, not 100%.
            no_aircraft = bool(rw_cap) and "rw_planned" in m and not m["rw_planned"]
            base_coverage.append(
                (
                    base,
                    str(rw_n) if rw_n else EM,
                    "No aircraft"
                    if no_aircraft
                    else _pct(m["rw_pct"])
                    if rw_cap and rw_n
                    else (EM if not rw_cap else "0.0%"),
                    str(gr_n) if gr_n else EM,
                    _pct(m.get("gr_share", 0.0)) if gr_n else EM,
                )
            )

        trend_weeks = (
            session.query(WeeklyStaffing.week_start)
            .filter(WeeklyStaffing.week_start <= week_start)
            .order_by(WeeklyStaffing.week_start.desc())
            .limit(8)
            .all()
        )
        trend_starts = [w[0] for w in reversed(trend_weeks)]
        # Fetch the trend weeks and their coverage in two queries, not 2 per week.
        trend_rows = {
            r.week_start: r
            for r in session.query(WeeklyStaffing)
            .filter(WeeklyStaffing.week_start.in_(trend_starts))
            .all()
        }
        trend_cov: dict[str, list[WeeklyBaseCoverage]] = defaultdict(list)
        for cov_row in (
            session.query(WeeklyBaseCoverage)
            .filter(WeeklyBaseCoverage.week_start.in_(trend_starts))
            .all()
        ):
            trend_cov[cov_row.week_start].append(cov_row)
        trend_data: list[tuple[str, float, float, float]] = []
        for ws_iso in trend_starts:
            wrow = trend_rows.get(ws_iso)
            if not wrow:
                continue
            wc = trend_cov.get(ws_iso, [])
            wm = compute_week_metrics(wrow, wc, base_configs)
            trend_data.append(
                (
                    _short_label(ws_iso),
                    wm.staffing_rate * 100,
                    wm.ot_dependency * 100,
                    wm.leave_exposure * 100,
                )
            )

        week_of, week_dates = _week_display(week_start)
        daily_data = _load_daily_data(session, week_start, db_path)

        rw_total = str(int(metrics.rw_staffed_unit_days))
        gr_total = str(int(metrics.gr_staffed_unit_days))
        exc_total = str(metrics.leave_total)

        return WeeklyReportContext(
            trend_targets=load_trend_targets(session),
            kpi_status=kpi_tile_statuses(
                session,
                {
                    "Staffing Rate": metrics.staffing_rate,
                    "OT Dependency": metrics.ot_dependency,
                    "Shift Exception %": metrics.leave_exposure,
                    "System RW %": metrics.system_rw_pct,
                    "System GR %": metrics.system_gr_pct,
                },
            ),
            week_start=week_start,
            week_of=week_of,
            week_dates=week_dates,
            prepared_date=date.today().strftime("%B %d, %Y"),
            day_night_fill=[
                (
                    f"Day ({metrics.required_day} required)",
                    f"{metrics.filled_day} / {metrics.required_day}",
                    _pct(metrics.day_staffing_rate),
                ),
                (
                    f"Night ({metrics.required_night} required)",
                    f"{metrics.filled_night} / {metrics.required_night}",
                    _pct(metrics.night_staffing_rate),
                ),
            ],
            role_fill=[
                (rf.label, str(rf.worked), str(rf.capacity), _pct(rf.rate))
                for rf in compute_role_fill(session, [week_start])
            ],
            kpi_data=[
                ("Staffing Rate", _pct(metrics.staffing_rate)),
                ("OT Dependency", _pct(metrics.ot_dependency)),
                ("Shift Exception %", _pct(metrics.leave_exposure)),
                ("System RW %", _pct(metrics.system_rw_pct)),
                ("System GR %", _pct(metrics.system_gr_pct)),
                ("Training Events", str(int(ws.training_shifts or 0))),
            ],
            daily_data=daily_data,
            daily_totals=(
                f"{metrics.filled_total} / {metrics.required_total}",
                rw_total,
                gr_total,
                exc_total,
            ),
            base_coverage=base_coverage,
            leave_breakdown=leave_breakdown,
            ot_by_role=ot_by_role,
            ot_total_day=ot_total_day,
            ot_total_night=ot_total_night,
            exception_by_role=exception_by_role,
            exception_col_totals=exception_col_totals,
            trend_data=trend_data,
            edu_days=edu_days_by_week(session, [week_start])[week_start],
            reasons=reason_table_rows(
                net_of_hand_corrections(
                    session,
                    analyze_week(session, week_start, tracked_only=True),
                    [week_start],
                )
            ),
        )


def _leave_rows(ctx: WeeklyReportContext):
    return style.leave_rows(ctx.leave_breakdown)


def _leave_top2(ctx: WeeklyReportContext) -> set[str]:
    return style.leave_top2(ctx.leave_breakdown)


def _daily_table(ctx: WeeklyReportContext):
    headers = ["Day", "Filled / Target", "RW", "GR", "Exceptions"]
    col_w = style.full_width_col_widths([1.6, 1.2, 0.9, 0.9, 1.0])
    rows = [headers] + [list(r) for r in ctx.daily_data]
    ft, rw, gr, exc = ctx.daily_totals
    rows.append(["Week Total", ft, rw, gr, exc])
    total_row = len(rows) - 1
    t = Table(rows, colWidths=col_w)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), style.NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), style.WHITE),
                ("FONTNAME", (0, 0), (-1, 0), style.F("BarlowBold")),
                ("FONTSIZE", (0, 0), (-1, 0), 8),
                ("FONTNAME", (0, 1), (-1, -1), style.F("BarlowRegular")),
                ("FONTSIZE", (0, 1), (-1, -1), 8),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, total_row - 1),
                    [style.WHITE, style.LGRAY],
                ),
                ("GRID", (0, 0), (-1, -1), 0.5, style.MGRAY),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ALIGN", (0, 0), (0, -1), "LEFT"),
                ("ALIGN", (1, 0), (4, -1), "CENTER"),
                ("BACKGROUND", (0, total_row), (-1, total_row), style.MGRAY),
                (
                    "FONTNAME",
                    (0, total_row),
                    (-1, total_row),
                    style.F("IBMPlexMonoBold"),
                ),
            ]
            + style.num_style_cells([2, 3, 4])
        )
    )
    return t


def _base_coverage_table(ctx: WeeklyReportContext):
    return style.base_coverage_table(ctx.base_coverage, [1.5, 1.25, 1.25, 1.25, 2.25])


def _build_base_coverage_fig(ctx: WeeklyReportContext):
    return style.base_coverage_fig(ctx.base_coverage, ctx.trend_targets)


def _ot_rows(ctx: WeeklyReportContext) -> list[list[str]]:
    """OT-by-role body rows plus a Total row; unknown day/night show an em dash."""

    def cell(v: int | None) -> str:
        return EM if v is None else str(v)

    rows = [
        [label, cell(day), cell(night), str(total)]
        for label, day, night, total in ctx.ot_by_role
    ]
    rows.append(
        [
            "Total",
            cell(ctx.ot_total_day),
            cell(ctx.ot_total_night),
            str(sum(total for *_rest, total in ctx.ot_by_role)),
        ]
    )
    return rows


def _ot_by_role_table(ctx: WeeklyReportContext):
    headers = ["Role", "Day", "Night", "Total"]
    col_w = style.full_width_col_widths([2.5, 1.25, 1.25, 1.25])
    rows = [headers] + _ot_rows(ctx)
    total_row = len(rows) - 1
    t = Table(rows, colWidths=col_w)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), style.NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), style.WHITE),
                ("FONTNAME", (0, 0), (-1, 0), style.F("BarlowBold")),
                ("FONTSIZE", (0, 0), (-1, 0), 8),
                ("FONTNAME", (0, 1), (-1, -1), style.F("BarlowRegular")),
                ("FONTSIZE", (0, 1), (-1, -1), 8),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, total_row - 1),
                    [style.WHITE, style.LGRAY],
                ),
                ("GRID", (0, 0), (-1, -1), 0.5, style.MGRAY),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ALIGN", (0, 0), (0, -1), "LEFT"),
                ("ALIGN", (1, 0), (-1, -1), "CENTER"),
                ("BACKGROUND", (0, total_row), (-1, total_row), style.MGRAY),
                (
                    "FONTNAME",
                    (0, total_row),
                    (-1, total_row),
                    style.F("IBMPlexMonoBold"),
                ),
            ]
            + style.num_style_cells([1, 2, 3])
        )
    )
    return t


def _missing_note(text: str) -> Paragraph:
    return Paragraph(
        text,
        ParagraphStyle(
            "MissingSection",
            fontName=style.F("BarlowRegular"),
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#555555"),
            spaceBefore=4,
        ),
    )


def _exception_by_role_table(ctx: WeeklyReportContext):
    headers = ["Role", *EXCEPTION_GRID_COLS]
    col_w = style.full_width_col_widths([1.35] + [0.85] * len(EXCEPTION_GRID_COLS))
    rows = [headers]
    for label, *vals in ctx.exception_by_role:
        rows.append([label, *[str(v) for v in vals]])
    rows.append(["Total", *[str(v) for v in ctx.exception_col_totals]])
    total_row = len(rows) - 1
    t = Table(rows, colWidths=col_w)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), style.NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), style.WHITE),
                ("FONTNAME", (0, 0), (-1, 0), style.F("BarlowBold")),
                ("FONTSIZE", (0, 0), (-1, 0), 8),
                ("FONTNAME", (0, 1), (-1, -1), style.F("BarlowRegular")),
                ("FONTSIZE", (0, 1), (-1, -1), 8),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, total_row - 1),
                    [style.WHITE, style.LGRAY],
                ),
                ("GRID", (0, 0), (-1, -1), 0.5, style.MGRAY),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ALIGN", (0, 0), (0, -1), "LEFT"),
                ("ALIGN", (1, 0), (-1, -1), "CENTER"),
                ("BACKGROUND", (0, total_row), (-1, total_row), style.MGRAY),
                (
                    "FONTNAME",
                    (0, total_row),
                    (-1, total_row),
                    style.F("IBMPlexMonoBold"),
                ),
            ]
            + style.num_style_cells(list(range(1, len(headers))))
        )
    )
    return t


def _fig_to_png_base64(fig) -> str:
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _build_trend_fig(ctx: WeeklyReportContext):
    return style.trend_fig(
        ctx.trend_data,
        targets=ctx.trend_targets,
    )


def _trend_chart(ctx: WeeklyReportContext):
    return style.chart_to_image(_build_trend_fig(ctx), style.USABLE_W)


def _build_exception_bar_fig(ctx: WeeklyReportContext):
    return style.exception_bar_fig(ctx.leave_breakdown)


def _exception_bar_chart(ctx: WeeklyReportContext):
    return style.chart_to_image(
        _build_exception_bar_fig(ctx), style.USABLE_W, 1.8 * inch
    )


def build_pdf(ctx: WeeklyReportContext, output_path: str) -> str:
    style.register_fonts()
    running_header = f"Weekly Staffing Report: Week of {ctx.week_of}"
    on_first, on_later = style.make_page_callbacks(
        footer_short_title="Weekly Staffing",
        running_header_title=running_header,
    )

    doc = SimpleDocTemplate(
        output_path,
        pagesize=style.PAGE_SIZE,
        leftMargin=style.MARGIN,
        rightMargin=style.MARGIN,
        topMargin=style.MARGIN,
        bottomMargin=style.MARGIN,
    )

    story = [
        style.title_banner(
            "WEEKLY STAFFING REPORT",
            f"Week of {ctx.week_of}  |  Coverage Period: {ctx.week_dates}",
            meta_line=f"Prepared {ctx.prepared_date} \u00b7 CONFIDENTIAL",
        ),
        Spacer(1, 10),
        style.section_bar("KEY PERFORMANCE INDICATORS"),
        style.kpi_row(ctx.kpi_data, ctx.kpi_status),
        Spacer(1, 10),
        # Each heading stays on the page with its content; without this the
        # SCHEDULE EXCEPTIONS / COVERAGE BY BASE headings were left alone at
        # the bottom of a page with their tables on the next.
        KeepTogether([style.section_bar("8-WEEK STAFFING TREND"), _trend_chart(ctx)]),
        Spacer(1, 10),
    ]

    for title, flowable, gap in (
        ("EXCEPTION BREAKDOWN THIS WEEK", _exception_bar_chart(ctx), 8),
        ("OVERTIME BY ROLE", _ot_by_role_table(ctx), 10),
        (
            "SCHEDULE EXCEPTIONS BY ROLE",
            _exception_by_role_table(ctx)
            if ctx.has_role_exceptions
            else _missing_note(NO_ROLE_EXCEPTIONS_NOTE),
            10,
        ),
        (
            "DAILY DETAIL",
            _daily_table(ctx)
            if ctx.has_daily_detail
            else _missing_note(NO_DAILY_DETAIL_NOTE),
            10,
        ),
        (
            "COVERAGE BY BASE",
            [
                style.chart_to_image(_build_base_coverage_fig(ctx), style.USABLE_W),
                Spacer(1, 6),
                _base_coverage_table(ctx),
            ],
            10,
        ),
    ):
        items = flowable if isinstance(flowable, list) else [flowable]
        story.append(KeepTogether([style.section_bar(title), *items]))
        story.append(Spacer(1, gap))

    if ctx.reasons:
        story.append(KeepTogether(style.reasons_flowables(ctx.reasons)))
        story.append(Spacer(1, 10))

    doc.build(
        story,
        onFirstPage=on_first,
        onLaterPages=on_later,
        canvasmaker=style.NumberedCanvas,
    )
    return output_path


def _html_section_bar(title: str, navy: str) -> str:
    return (
        f'<tr><td style="background:{navy};color:#ffffff;padding:8px 24px;'
        f'font-size:11px;font-weight:bold;letter-spacing:0.5px;">{title}</td></tr>'
    )


def _html_data_table(
    headers: list[str],
    rows: list[list[str]],
    *,
    navy: str = rh.NAVY,
    lgray: str = rh.LGRAY,
    mgray: str = rh.MGRAY,
    right_cols: set[int] | None = None,
    total_row: bool = False,
) -> str:
    # Colors are fixed by report_html; the parameters remain for callers
    # that still pass them explicitly.
    del navy, lgray, mgray
    return rh.data_table(headers, rows, right_cols=right_cols, total_row=total_row)


def _summary_lines(ctx: WeeklyReportContext) -> list[str]:
    """Plain-language lines for the top of the report; facts against targets."""
    kpi = dict(ctx.kpi_data)
    targets = ctx.trend_targets
    lines: list[str] = []

    staffing = kpi.get("Staffing Rate")
    if staffing:
        line = f"Staffing was {staffing} for the week"
        target = targets.get("Staffing Rate")
        line += (
            f", against a \u2265 {100 * target:.0f}% target."
            if target is not None
            else "."
        )
        lines.append(line)

    ot = kpi.get("OT Dependency")
    if ot:
        ot_total = sum(row[3] for row in ctx.ot_by_role)
        target = targets.get("OT Dependency")
        target_txt = (
            f" (target \u2264 {100 * target:.0f}%)" if target is not None else ""
        )
        lines.append(f"OT dependency was {ot}{target_txt}, {ot_total} OT shifts.")

    exceptions = sum(count for _code, count in ctx.leave_breakdown)
    drivers = ", ".join(
        f"{code} ({count})"
        for code, count in sorted(
            ctx.leave_breakdown, key=lambda r: r[1], reverse=True
        )[:2]
        if count
    )
    lines.append(
        f"{exceptions} shift exceptions" + (f", mostly {drivers}." if drivers else ".")
    )

    if ctx.edu_days is not None:
        lines.append(f"EDU days (paid class time): {edu_text(ctx.edu_days)}.")

    rw_target = targets.get("System RW Coverage %")
    if rw_target is not None:
        short = [
            f"{row[0]} {_pct(v / 100)}"
            for row in ctx.base_coverage
            if (v := style.pct_value(row[2])) is not None and v < 100 * rw_target
        ]
        lines.append(
            f"Below the rotor wing availability target: {', '.join(short)}."
            if short
            else "Every base met its rotor wing availability target."
        )
    return lines


def build_html(ctx: WeeklyReportContext, output_path: str, notes: str = "") -> str:
    top2 = _leave_top2(ctx)
    navy, lgray, mgray = "#052C47", "#E6E6E6", "#CBC7D1"

    trend_b64 = _fig_to_png_base64(_build_trend_fig(ctx)) if ctx.trend_data else ""

    # Two rows keep the tile labels on one line: coverage first, then the mix.
    tiles = {k[0]: k for k in ctx.kpi_data}
    first = ["Staffing Rate", "System RW %", "System GR %"]
    rows_of_tiles = [
        [tiles[n] for n in first if n in tiles],
        [tiles[n] for n in tiles if n not in first],
    ]
    kpi_html = '<div style="height:8px;"></div>'.join(
        rh.kpi_strip(r, ctx.kpi_status) for r in rows_of_tiles if r
    )

    banner = rh.title_banner(
        title="WEEKLY STAFFING REPORT",
        subtitle=f"Week of {ctx.week_of} &nbsp;|&nbsp; {ctx.week_dates}",
        meta=f"Prepared {ctx.prepared_date} &middot; CONFIDENTIAL",
    )

    grid_label = ", ".join(EXCEPTION_GRID_COLS)

    daily_rows = [list(r) for r in ctx.daily_data]
    ft, rw, gr, exc = ctx.daily_totals
    daily_rows.append(["Week Total", ft, rw, gr, exc])
    daily_table = _html_data_table(
        ["Day", "Filled / Target", "RW", "GR", "Exceptions"],
        daily_rows,
        navy=navy,
        lgray=lgray,
        mgray=mgray,
        right_cols={1, 2, 3, 4},
        total_row=True,
    )

    base_table = _html_data_table(
        style.BASE_COVERAGE_HEADERS,
        [list(r) for r in ctx.base_coverage],
        navy=navy,
        lgray=lgray,
        mgray=mgray,
        right_cols={1, 2, 3, 4},
    )

    ot_table = _html_data_table(
        ["Role", "Day", "Night", "Total"],
        _ot_rows(ctx),
        navy=navy,
        lgray=lgray,
        mgray=mgray,
        right_cols={1, 2, 3},
        total_row=True,
    )

    exc_role_rows = [
        [label, *[str(v) for v in vals]] for label, *vals in ctx.exception_by_role
    ]
    exc_role_rows.append(["Total", *[str(v) for v in ctx.exception_col_totals]])
    exc_role_table = _html_data_table(
        ["Role", *EXCEPTION_GRID_COLS],
        exc_role_rows,
        navy=navy,
        lgray=lgray,
        mgray=mgray,
        right_cols=set(range(1, len(EXCEPTION_GRID_COLS) + 1)),
        total_row=True,
    )
    # Sections the week was imported without show one line, not zeros.
    exc_role_section = (
        exc_role_table + rh.note("Shift counts by role and exception type.")
        if ctx.has_role_exceptions
        else rh.note(NO_ROLE_EXCEPTIONS_NOTE)
    )
    daily_section = (
        daily_table if ctx.has_daily_detail else rh.note(NO_DAILY_DETAIL_NOTE)
    )

    counts = dict(ctx.leave_breakdown)
    top2_note = ", ".join(
        f"{code} ({counts[code]})"
        for code in sorted(top2, key=lambda c: counts[c], reverse=True)
    )

    dn_table = _html_data_table(
        ["Shift", "Filled / Required", "Fill Rate"],
        [list(r) for r in ctx.day_night_fill],
        navy=navy,
        lgray=lgray,
        mgray=mgray,
        right_cols={1, 2},
    )
    over_plan = any(
        (v := style.pct_value(r[2])) is not None and v > 100 for r in ctx.day_night_fill
    )
    dn_note = (
        rh.note("Fill above 100% means vehicles were staffed above the plan.")
        if over_plan
        else ""
    )
    if ctx.role_fill:
        role_table = _html_data_table(
            ["Role", "Worked", "Capacity", "Fill Rate"],
            [list(r) for r in ctx.role_fill],
            navy=navy,
            lgray=lgray,
            mgray=mgray,
            right_cols={1, 2, 3},
        )
        fill_note = rh.note(
            "Worked = staffed + OT person-shifts from the imported schedule; "
            "capacity is the weekly person-shift plan per role."
        )
        fill_section = (
            _html_section_bar("DAY / NIGHT &amp; ROLE FILL", navy)
            + f'<tr><td style="padding:12px 16px;">{dn_table}{dn_note}'
            f'<div style="height:12px;"></div>{role_table}{fill_note}</td></tr>'
        )
    else:
        fill_section = (
            _html_section_bar("DAY / NIGHT FILL", navy)
            + f'<tr><td style="padding:12px 16px;">{dn_table}{dn_note}</td></tr>'
        )

    trend_section = ""
    if trend_b64:
        trend_section = (
            _html_section_bar("8-WEEK STAFFING TREND", navy)
            + f'<tr><td style="padding:12px 16px;">'
            f'<img src="data:image/png;base64,{trend_b64}" alt="8-week staffing trend" '
            f'style="width:100%;max-width:568px;height:auto;display:block;" />'
            f"</td></tr>"
        )

    coverage_chart = rh.chart_img(
        _fig_to_png_base64(_build_base_coverage_fig(ctx)), "Coverage by base"
    )

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Weekly Staffing Report: {ctx.week_of}</title>
</head>
<body style="margin:0;padding:0;background:#f4f4f4;font-family:Arial,Helvetica,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f4f4;">
<tr><td align="center" style="padding:24px 12px;">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="max-width:600px;background:#ffffff;">

{banner}

{_html_section_bar("SUMMARY", navy)}
<tr><td style="padding:12px 16px;">{rh.summary_list(_summary_lines(ctx) + rh.clean_notes(notes))}</td></tr>

{_html_section_bar("KEY PERFORMANCE INDICATORS", navy)}
<tr><td style="padding:12px 16px;">
{kpi_html}
</td></tr>

{trend_section}

{_html_section_bar("DAILY DETAIL", navy)}
<tr><td style="padding:12px 16px;">{daily_section}
</td></tr>

{_html_section_bar("COVERAGE BY BASE", navy)}
<tr><td style="padding:12px 16px;">{coverage_chart}
<div style="height:12px;"></div>{base_table}</td></tr>
{rh.reasons_block(ctx.reasons)}

{fill_section}

{_html_section_bar("OVERTIME BY ROLE", navy)}
<tr><td style="padding:12px 16px;">{ot_table}
{rh.note("OT shift counts by RN, Paramedic, and EMT (day / night).")}
</td></tr>

{_html_section_bar(f"EXCEPTIONS THIS WEEK ({grid_label})", navy)}
<tr><td style="padding:12px 16px;">
{rh.exception_mix_table(ctx.leave_breakdown, top2)}
{rh.note(f"Top drivers: {top2_note or 'n/a'}.")}
<div style="height:12px;"></div>{exc_role_section}
</td></tr>

<tr><td style="padding:16px 24px;font-size:11px;color:#666;border-top:1px solid {mgray};">
Boston MedFlight &middot; Clinical Operations &middot; Confidential
</td></tr>

</table></td></tr></table>
</body></html>"""

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    return output_path


def _output_paths(output_dir: str, week_start: str) -> tuple[str, str]:
    os.makedirs(output_dir, exist_ok=True)
    base = os.path.join(output_dir, f"BMF_Weekly_Staffing_{week_start}")
    return f"{base}.pdf", f"{base}.html"


def export_weekly_staffing_pdf(db_path: str, week_start: str, output_dir: str) -> str:
    ctx = load_week_report_data(db_path, week_start)
    pdf_path, _ = _output_paths(output_dir, week_start)
    return build_pdf(ctx, pdf_path)


def export_weekly_staffing_html(
    db_path: str, week_start: str, output_dir: str, notes: str = ""
) -> str:
    ctx = load_week_report_data(db_path, week_start)
    _, html_path = _output_paths(output_dir, week_start)
    return build_html(ctx, html_path, notes)


def export_weekly_staffing_both(
    db_path: str, week_start: str, output_dir: str
) -> tuple[str, str]:
    ctx = load_week_report_data(db_path, week_start)
    pdf_path, html_path = _output_paths(output_dir, week_start)
    build_pdf(ctx, pdf_path)
    build_html(ctx, html_path)
    return pdf_path, html_path
