"""
Quarterly staffing PDF report builder (data from staffing.db).

Visual style: staffing_tool/report_style.py + docs/BMF_Visual_Style_Spec.md
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, cast

from reportlab.lib.units import inch
from reportlab.platypus import (
    KeepTogether,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from staffing_tool import report_style as style
from staffing_tool.db import session_scope
from staffing_tool.fiscal_year import (
    fiscal_quarter_windows_for_fy,
    fy_label_year,
    fy_week1_for_label_year,
    fy_week1_sunday_containing,
)
from staffing_tool.leave_grid import EXCEPTION_GRID_COLS
from staffing_tool.metrics import (
    BASE_DISPLAY_ORDER,
    ROLE_CAPACITY_PER_WEEK,
    ROLE_FILL_LABELS,
    TOTAL_PERSON_SHIFTS,
    RoleFill,
    WeekMetrics,
    compute_period_rollups,
    compute_role_fill,
    compute_week_metrics,
    coverages_by_week,
    role_ot_totals,
)
from staffing_tool.models import (
    BaseConfig,
    WeeklyLeaveDetail,
    WeeklyStaffing,
)
from staffing_tool.report_data import kpi_tile_statuses, load_trend_targets
from staffing_tool.report_summary import summary_lines
from staffing_tool.shortfall import (
    analyze_range,
    net_of_hand_corrections,
    reason_table_rows,
)

EM = "n/a"
BASE_ORDER = BASE_DISPLAY_ORDER
RN_PER_WEEK = ROLE_CAPACITY_PER_WEEK["RN"]
MEDIC_PER_WEEK = ROLE_CAPACITY_PER_WEEK["MEDIC"]
EMT_PER_WEEK = ROLE_CAPACITY_PER_WEEK["EMT"]


@dataclass
class QuarterlyReportContext:
    fy_label_year: int
    quarter: int
    period: str
    dates: str
    weeks_count: int
    prepared_date: str
    kpi_data: list[tuple[str, str]]
    weekly_trend: list[tuple[str, float, float, float]]
    leave_breakdown: list[tuple[str, int]]
    period_volumes: list[tuple[str, str, str, str, str, str, str]]
    period_vol_total: tuple[str, str, str, str, str, str, str]
    base_coverage: list[tuple[str, str, str, str, str]]
    weekly_detail: list[tuple[str, str, str, str]]
    # KPI metric name -> green-boundary target (fraction), for trend target lines
    trend_targets: dict[str, float] = field(default_factory=dict)
    # Per-week metrics in week order, for callers that re-bucket the window
    # (the annual report groups these by month).
    week_metrics: list[WeekMetrics] = field(default_factory=list)
    # KPI tile label -> (status line, hex color); see report_data.kpi_tile_statuses
    kpi_status: dict[str, tuple[str, str]] = field(default_factory=dict)
    # "Why coverage fell short" rows (shortfall.reason_table_rows); [] = no detail
    reasons: list[list[str]] = field(default_factory=list)
    # Pooled fill by role over the window (worked vs seat capacity)
    role_fill: list[RoleFill] = field(default_factory=list)
    # Plain-language lines for the top of the report (report_summary)
    summary: list[str] = field(default_factory=list)


def _pct(v: float) -> str:
    return style.pct(v)


def _short_label(iso: str) -> str:
    return style.short_label(iso)


def _format_date_range(start: date, end: date) -> str:
    if start.year == end.year:
        if start.month == end.month:
            return f"{start.strftime('%B %d')} \u2013 {end.day}, {end.year}"
        return f"{start.strftime('%B %d')} \u2013 {end.strftime('%B %d, %Y')}"
    return f"{start.strftime('%B %d, %Y')} \u2013 {end.strftime('%B %d, %Y')}"


def _week_overlaps_quarter(week_start: str, q_start: date, q_end: date) -> bool:
    d = datetime.strptime(week_start, "%Y-%m-%d").date()
    return d <= q_end and d + timedelta(days=6) >= q_start


def _quarter_window(fy_label_year: int, quarter: int) -> tuple[date, date]:
    fy_w1 = fy_week1_for_label_year(fy_label_year)
    if fy_w1 is None:
        raise ValueError(f"No fiscal year found for FY{fy_label_year}.")
    for q, qa, qb in fiscal_quarter_windows_for_fy(fy_w1):
        if q == quarter:
            return qa, qb
    raise ValueError(f"Quarter {quarter} is not valid for FY{fy_label_year}.")


def list_fiscal_quarters(db_path: str) -> list[dict[str, Any]]:
    """Quarters that have at least one week of staffing data."""
    seen: dict[tuple[int, int], dict[str, Any]] = {}
    with session_scope(db_path) as session:
        week_starts = [
            r[0]
            for r in session.query(WeeklyStaffing.week_start)
            .order_by(WeeklyStaffing.week_start)
            .all()
        ]
    for ws in week_starts:
        d = datetime.strptime(ws, "%Y-%m-%d").date()
        fy_w1 = fy_week1_sunday_containing(d)
        lab = fy_label_year(fy_w1)
        for q, qa, qb in fiscal_quarter_windows_for_fy(fy_w1):
            if _week_overlaps_quarter(ws, qa, qb):
                key = (lab, q)
                if key not in seen:
                    seen[key] = {
                        "fy_label_year": lab,
                        "quarter": q,
                        "period": f"FY{lab} Q{q}",
                        "date_start": qa.isoformat(),
                        "date_end": qb.isoformat(),
                    }
    return sorted(
        seen.values(),
        key=lambda x: (x["fy_label_year"], x["quarter"]),
        reverse=True,
    )


def load_quarter_report_data(
    db_path: str,
    fy_label_year: int,
    quarter: int,
) -> QuarterlyReportContext:
    q_start, q_end = _quarter_window(fy_label_year, quarter)
    return load_window_report_data(
        db_path,
        q_start,
        q_end,
        period=f"FY{fy_label_year} Q{quarter}",
        fy_label_year=fy_label_year,
        quarter=quarter,
    )


def load_window_report_data(
    db_path: str,
    q_start: date,
    q_end: date,
    *,
    period: str,
    fy_label_year: int,
    quarter: int,
) -> QuarterlyReportContext:
    """Report context for any date window (a fiscal quarter or a full FY).

    Weeks are included when any of their seven days falls in the window.
    """
    dates = _format_date_range(q_start, q_end)

    with session_scope(db_path) as session:
        all_weeks = [
            r[0]
            for r in session.query(WeeklyStaffing.week_start)
            .order_by(WeeklyStaffing.week_start)
            .all()
        ]
        week_starts = sorted(
            ws for ws in all_weeks if _week_overlaps_quarter(ws, q_start, q_end)
        )
        if not week_starts:
            raise ValueError(
                f"No staffing data for {period} ({q_start.isoformat()} to {q_end.isoformat()})."
            )

        base_configs = session.query(BaseConfig).all()
        metrics_list = []
        weekly_trend: list[tuple[str, float, float, float]] = []
        weekly_detail: list[tuple[str, str, str, str]] = []

        leave_totals = {code: 0 for code in EXCEPTION_GRID_COLS}
        exc_by_role = {"RN": 0, "Medic": 0, "EMT": 0}
        ot_rn = ot_medic = ot_emt = 0
        base_rw: dict[str, int] = {b: 0 for b in BASE_ORDER}
        base_gr: dict[str, int] = {b: 0 for b in BASE_ORDER}
        base_rw_plan: dict[str, int] = {b: 0 for b in BASE_ORDER}

        rows_by_week = {
            str(r.week_start): r
            for r in session.query(WeeklyStaffing)
            .filter(WeeklyStaffing.week_start.in_(week_starts))
            .all()
        }
        cov_by_week = coverages_by_week(session, week_starts)
        leave_by_week: dict[str, list[WeeklyLeaveDetail]] = {}
        for ld in (
            session.query(WeeklyLeaveDetail)
            .filter(WeeklyLeaveDetail.week_start.in_(week_starts))
            .all()
        ):
            leave_by_week.setdefault(str(ld.week_start), []).append(ld)

        for ws in week_starts:
            row = rows_by_week.get(ws)
            if not row:
                continue
            wm = compute_week_metrics(row, cov_by_week.get(ws, []), base_configs)
            metrics_list.append(wm)
            weekly_trend.append(
                (
                    _short_label(ws),
                    wm.staffing_rate * 100,
                    wm.ot_dependency * 100,
                    wm.leave_exposure * 100,
                )
            )
            weekly_detail.append(
                (
                    _short_label(ws),
                    _pct(wm.staffing_rate),
                    _pct(wm.ot_dependency),
                    _pct(wm.leave_exposure),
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

            for ld in leave_by_week.get(ws, []):
                if ld.role in exc_by_role:
                    exc_by_role[ld.role] += int(ld.count)

            bm = wm.base_metrics or {}
            for base in BASE_ORDER:
                m = bm.get(base, {})
                base_rw[base] += int(m.get("rw_staffed", 0))
                base_gr[base] += int(m.get("gr_staffed", 0))
                # Net plan: an aircraft out of service comes off that week's plan.
                base_rw_plan[base] += int(m.get("rw_planned", 0))

        rollups = compute_period_rollups(metrics_list)
        if rollups is None:
            raise ValueError(f"Could not compute rollups for {period}.")

        n = rollups.n_weeks
        leave_breakdown = [(code, leave_totals[code]) for code in EXCEPTION_GRID_COLS]

        rn_cap = str(RN_PER_WEEK * n)
        medic_cap = str(MEDIC_PER_WEEK * n)
        emt_cap = str(EMT_PER_WEEK * n)
        total_cap = str(TOTAL_PERSON_SHIFTS * n)
        period_volumes = [
            (
                ROLE_FILL_LABELS["RN"],
                rn_cap,
                EM,
                rn_cap,
                str(exc_by_role["RN"]),
                str(ot_rn),
                EM,
            ),
            (
                ROLE_FILL_LABELS["MEDIC"],
                EM,
                medic_cap,
                medic_cap,
                str(exc_by_role["Medic"]),
                EM,
                str(ot_medic),
            ),
            (
                ROLE_FILL_LABELS["EMT"],
                EM,
                EM,
                emt_cap,
                str(exc_by_role["EMT"]),
                EM,
                EM,
            ),
        ]
        period_vol_total = (
            "Total",
            EM,
            EM,
            total_cap,
            str(rollups.leave_total),
            str(ot_rn),
            str(ot_medic),
        )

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

        return QuarterlyReportContext(
            fy_label_year=fy_label_year,
            quarter=quarter,
            period=period,
            dates=dates,
            weeks_count=n,
            prepared_date=date.today().strftime("%B %d, %Y"),
            kpi_data=[
                ("Avg Staffing Rate", _pct(rollups.avg_staffing_rate)),
                ("Avg OT Dependency", _pct(rollups.avg_ot_dependency)),
                ("Avg Shift Exception %", _pct(rollups.avg_leave_exposure)),
                ("Avg System RW %", _pct(rollups.avg_system_rw_pct)),
                ("Avg System GR %", _pct(rollups.avg_system_gr_pct)),
                ("Person-Shifts / Week", str(TOTAL_PERSON_SHIFTS)),
            ],
            weekly_trend=weekly_trend,
            leave_breakdown=leave_breakdown,
            period_volumes=period_volumes,
            period_vol_total=period_vol_total,
            base_coverage=base_coverage,
            reasons=reason_table_rows(
                net_of_hand_corrections(
                    session,
                    analyze_range(
                        session,
                        date.fromisoformat(week_starts[0]),
                        date.fromisoformat(week_starts[-1]) + timedelta(days=6),
                        tracked_only=True,
                    ),
                    week_starts,
                )
            ),
            weekly_detail=weekly_detail,
            trend_targets=load_trend_targets(session),
            week_metrics=metrics_list,
            role_fill=compute_role_fill(session, week_starts),
            summary=summary_lines(
                unit="week",
                buckets=weekly_trend,
                avg_staffing=rollups.avg_staffing_rate,
                avg_ot=rollups.avg_ot_dependency,
                targets=load_trend_targets(session),
                base_coverage=base_coverage,
            ),
            kpi_status=kpi_tile_statuses(
                session,
                {
                    "Avg Staffing Rate": rollups.avg_staffing_rate,
                    "Avg OT Dependency": rollups.avg_ot_dependency,
                    "Avg Shift Exception %": rollups.avg_leave_exposure,
                    "Avg System RW %": rollups.avg_system_rw_pct,
                    "Avg System GR %": rollups.avg_system_gr_pct,
                },
            ),
        )


def _leave_rows(ctx: QuarterlyReportContext):
    return style.leave_rows(ctx.leave_breakdown)


def _leave_top2(ctx: QuarterlyReportContext) -> set[str]:
    return style.leave_top2(ctx.leave_breakdown)


def _period_volumes_table(ctx: QuarterlyReportContext):
    headers = [
        "Role",
        "RN Shifts",
        "PM Shifts",
        "Total Shifts",
        "Exceptions",
        "OT RN",
        "OT PM",
    ]
    col_w = style.full_width_col_widths([2.0, 0.9, 0.9, 1.0, 1.0, 0.85, 0.85])
    rows = [headers] + [list(r) for r in ctx.period_volumes]
    rows.append(list(ctx.period_vol_total))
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
                ("ALIGN", (1, 0), (-1, -1), "CENTER"),
                ("BACKGROUND", (0, total_row), (-1, total_row), style.MGRAY),
                (
                    "FONTNAME",
                    (0, total_row),
                    (-1, total_row),
                    style.F("IBMPlexMonoBold"),
                ),
            ]
            + style.num_style_cells([1, 2, 3, 4, 5, 6])
        )
    )
    return t


def _base_coverage_table(ctx: QuarterlyReportContext):
    return style.base_coverage_table(ctx.base_coverage, [1.8, 1.3, 1.3, 1.3, 1.8])


def _build_base_coverage_fig(ctx):
    # Also called with MonthlyReportData by the monthly reports.
    return style.base_coverage_fig(
        ctx.base_coverage, getattr(ctx, "trend_targets", None)
    )


def _weekly_detail_table(ctx: QuarterlyReportContext):
    headers = ["Week", "Staffing Rate", "OT Dependency", "Shift Exception %"]
    col_w = style.full_width_col_widths([1.5, 2.0, 2.0, 2.0])
    rows = [headers] + [list(r) for r in ctx.weekly_detail]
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
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [style.WHITE, style.LGRAY]),
                ("GRID", (0, 0), (-1, -1), 0.5, style.MGRAY),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ALIGN", (1, 0), (-1, -1), "CENTER"),
            ]
            + style.num_style_cells([1, 2, 3])
        )
    )
    return t


def _build_trend_fig(ctx: QuarterlyReportContext):
    return style.trend_fig(
        ctx.weekly_trend,
        # Also called with MonthlyReportData by the monthly PDF.
        targets=getattr(ctx, "trend_targets", None),
    )


def _build_exception_bar_fig(ctx: QuarterlyReportContext):
    return style.exception_bar_fig(ctx.leave_breakdown)


def _summary_flowables(ctx) -> list:
    """SUMMARY section (a bar plus bullets), or nothing when there are no lines."""
    if not ctx.summary:
        return []
    return [
        KeepTogether([style.section_bar("SUMMARY"), style.summary_block(ctx.summary)]),
        Spacer(1, 10),
    ]


def _role_fill_flowables(ctx) -> list:
    """FILL RATE BY ROLE, skipped when no week in the window has per-person rows."""
    if not any(rf.worked for rf in ctx.role_fill):
        return []
    return [
        KeepTogether(
            [
                style.section_bar("FILL RATE BY ROLE"),
                style.role_fill_table(ctx.role_fill),
            ]
        ),
        Spacer(1, 10),
    ]


def _summary_html(ctx) -> str:
    from staffing_tool import report_html as rh

    if not ctx.summary:
        return ""
    return rh.section_bar("SUMMARY") + rh.body_cell(rh.summary_list(ctx.summary))


def _role_fill_html(ctx) -> str:
    from staffing_tool import report_html as rh

    if not any(rf.worked for rf in ctx.role_fill):
        return ""
    return rh.section_bar("FILL RATE BY ROLE") + rh.body_cell(
        rh.data_table(
            style.ROLE_FILL_HEADERS,
            style.role_fill_rows(ctx.role_fill),
            right_cols={1, 2, 3},
        )
        + rh.note(style.ROLE_FILL_NOTE)
    )


def build_pdf(ctx: QuarterlyReportContext, output_path: str) -> str:
    style.register_fonts()
    running_header = f"Quarterly Staffing Report: {ctx.period}"
    on_first, on_later = style.make_page_callbacks(
        footer_short_title=f"Quarterly Staffing {ctx.period}",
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
            f"QUARTERLY STAFFING REPORT: {ctx.period}",
            f"{ctx.dates}  |  {ctx.weeks_count}-Week Period",
            meta_line=f"Prepared {ctx.prepared_date} \u00b7 CONFIDENTIAL",
        ),
        Spacer(1, 10),
        *_summary_flowables(ctx),
        style.section_bar("KEY PERFORMANCE INDICATORS"),
        style.kpi_row(ctx.kpi_data, ctx.kpi_status),
        Spacer(1, 10),
        style.section_bar("WEEKLY TREND"),
        style.chart_to_image(_build_trend_fig(ctx), style.USABLE_W),
        Spacer(1, 10),
        KeepTogether(
            [
                style.section_bar("COVERAGE BY BASE"),
                style.chart_to_image(_build_base_coverage_fig(ctx), style.USABLE_W),
                Spacer(1, 6),
                _base_coverage_table(ctx),
            ]
        ),
        Spacer(1, 10),
        *(
            [KeepTogether(style.reasons_flowables(ctx.reasons)), Spacer(1, 10)]
            if ctx.reasons
            else []
        ),
        KeepTogether(
            [
                style.section_bar("EXCEPTION BREAKDOWN"),
                style.chart_to_image(
                    _build_exception_bar_fig(ctx), style.USABLE_W, 1.8 * inch
                ),
            ]
        ),
        Spacer(1, 10),
        *_role_fill_flowables(ctx),
        KeepTogether([style.section_bar("PERIOD VOLUMES"), _period_volumes_table(ctx)]),
        Spacer(1, 10),
        style.section_bar("WEEKLY DETAIL"),
        _weekly_detail_table(ctx),
        Spacer(1, 10),
    ]

    doc.build(
        story,
        onFirstPage=on_first,
        onLaterPages=on_later,
        canvasmaker=style.NumberedCanvas,
    )
    return output_path


def _output_path(output_dir: str, ctx: QuarterlyReportContext) -> str:
    os.makedirs(output_dir, exist_ok=True)
    yy = str(ctx.fy_label_year)[-2:]
    name = f"BMF_Quarterly_Staffing_FY{yy}Q{ctx.quarter}.pdf"
    return os.path.join(output_dir, name)


def export_quarterly_staffing_pdf(
    db_path: str,
    fy_label_year: int,
    quarter: int,
    output_dir: str,
) -> str:
    ctx = load_quarter_report_data(db_path, fy_label_year, quarter)
    path = _output_path(output_dir, ctx)
    return build_pdf(ctx, path)


# --------------------------------------------------------------------
# HTML export (leadership-ready, same visual family as the weekly report)
# --------------------------------------------------------------------

# KPI label -> whether a higher value is better (for prior-quarter deltas).
_KPI_DIRECTION = {
    "Avg Staffing Rate": True,
    "Avg OT Dependency": False,
    "Avg Shift Exception %": False,
    "Avg System RW %": True,
    "Avg System GR %": True,
}


def _parse_pct(value: str) -> float | None:
    try:
        return float(value.rstrip("%")) / 100.0
    except (ValueError, AttributeError):
        return None


def _kpis_with_deltas(
    ctx: QuarterlyReportContext, prior: QuarterlyReportContext | None
) -> list[tuple[str, str] | tuple[str, str, str]]:
    from staffing_tool import report_html as rh

    prior_by_label = dict(prior.kpi_data) if prior else {}
    kpis: list[tuple[str, str] | tuple[str, str, str]] = []
    for label, value in ctx.kpi_data:
        higher_better = _KPI_DIRECTION.get(label)
        cur = _parse_pct(value)
        prev = _parse_pct(prior_by_label.get(label, ""))
        if higher_better is None or cur is None or prev is None:
            kpis.append((label, value))
        else:
            kpis.append(
                (label, value, rh.delta_html(cur, prev, higher_is_better=higher_better))
            )
    return kpis


def build_html(
    ctx: QuarterlyReportContext,
    output_path: str,
    prior_ctx: QuarterlyReportContext | None = None,
) -> str:
    from staffing_tool import report_html as rh

    trend_b64 = rh.fig_to_png_base64(_build_trend_fig(ctx)) if ctx.weekly_trend else ""
    exc_b64 = rh.fig_to_png_base64(_build_exception_bar_fig(ctx))
    top2 = _leave_top2(ctx)

    kpi_note = (
        rh.note(f"Change shown vs {prior_ctx.period} (percentage points).")
        if prior_ctx
        else ""
    )
    body = _summary_html(ctx)
    body += rh.section_bar("KEY PERFORMANCE INDICATORS: QUARTER AVERAGES")
    body += rh.body_cell(
        rh.kpi_strip(_kpis_with_deltas(ctx, prior_ctx), ctx.kpi_status) + kpi_note
    )

    if trend_b64:
        body += rh.section_bar("WEEKLY TREND THIS QUARTER")
        body += rh.body_cell(rh.chart_img(trend_b64, "Weekly staffing trend"))

    body += rh.section_bar("COVERAGE BY BASE")
    body += rh.body_cell(
        rh.chart_img(
            rh.fig_to_png_base64(_build_base_coverage_fig(ctx)), "Coverage by base"
        )
        + '<div style="height:12px;"></div>'
        + rh.data_table(
            style.BASE_COVERAGE_HEADERS,
            [list(r) for r in ctx.base_coverage],
            right_cols={1, 2, 3, 4},
        )
    )
    body += rh.reasons_block(ctx.reasons)

    top2_note = ", ".join(
        f"{code} ({count})"
        for code, count in sorted(ctx.leave_breakdown, key=lambda r: r[1], reverse=True)
        if code in top2
    )
    grid_label = " &middot; ".join(EXCEPTION_GRID_COLS)
    body += rh.section_bar(f"EXCEPTION BREAKDOWN ({grid_label})")
    body += rh.body_cell(
        rh.chart_img(exc_b64, "Exception breakdown")
        + '<div style="height:12px;"></div>'
        + rh.exception_mix_table(ctx.leave_breakdown, top2)
        + rh.note(f"Top drivers: {top2_note or 'n/a'}.")
    )

    body += _role_fill_html(ctx)

    body += rh.section_bar("PERIOD VOLUMES BY ROLE")
    vol_rows = [list(r) for r in ctx.period_volumes] + [list(ctx.period_vol_total)]
    body += rh.body_cell(
        rh.data_table(
            [
                "Role",
                "RN Shifts",
                "PM Shifts",
                "Total Shifts",
                "Exceptions",
                "OT RN",
                "OT PM",
            ],
            vol_rows,
            right_cols={1, 2, 3, 4, 5, 6},
            total_row=True,
        )
    )

    body += rh.section_bar("WEEK-BY-WEEK DETAIL")
    body += rh.body_cell(
        rh.data_table(
            ["Week", "Staffing Rate", "OT Dependency", "Exception %"],
            [list(r) for r in ctx.weekly_detail],
            right_cols={1, 2, 3},
        )
    )

    html = rh.report_shell(
        title="QUARTERLY STAFFING REPORT",
        subtitle=f"{ctx.period} &nbsp;|&nbsp; {ctx.dates}",
        meta=(
            f"Weeks included: {ctx.weeks_count} &middot; "
            f"Prepared {ctx.prepared_date} &middot; CONFIDENTIAL"
        ),
        body=body,
        doc_title=f"Quarterly Staffing Report: {ctx.period}",
    )
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    return output_path


def _prior_quarter(fy_label_year: int, quarter: int) -> tuple[int, int]:
    return (fy_label_year, quarter - 1) if quarter > 1 else (fy_label_year - 1, 4)


def export_quarterly_staffing_html(
    db_path: str,
    fy_label_year: int,
    quarter: int,
    output_dir: str,
) -> str:
    ctx = load_quarter_report_data(db_path, fy_label_year, quarter)
    prior_ctx = None
    try:
        prior_ctx = load_quarter_report_data(
            db_path, *_prior_quarter(fy_label_year, quarter)
        )
    except ValueError:
        pass  # first quarter with data — no comparison to show
    path = _output_path(output_dir, ctx).removesuffix(".pdf") + ".html"
    return build_html(ctx, path, prior_ctx)
