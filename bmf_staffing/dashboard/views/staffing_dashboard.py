"""Staffing dashboard page and CSV/XLSX exports."""

import csv
import io
import json
from collections import defaultdict
from datetime import date, timedelta
from typing import cast

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from openpyxl import Workbook
from sqlalchemy import func
from staffing_tool.data_quality import leave_detail_mismatch
from staffing_tool.db import session_scope
from staffing_tool.fiscal_year import (
    fy_label_year,
    fy_week1_sunday_containing,
    pay_periods_for_fy,
)
from staffing_tool.leave_grid import EXCEPTION_COL_BREAKDOWN_KEYS
from staffing_tool.metrics import (
    BASE_DISPLAY_ORDER,
    ROLE_CAPACITY_PER_WEEK,
    ROLE_FILL_LABELS,
    compute_period_rollups,
    compute_role_fill_by_week,
    compute_week_metrics,
    role_ot_totals,
)
from staffing_tool.models import (
    BaseConfig,
    KpiThreshold,
    WeeklyBaseCoverage,
    WeeklyLeaveDetail,
    WeeklyManagerShift,
    WeeklyStaffing,
)
from staffing_tool.rag import green_boundary
from staffing_tool.shortfall import (
    analyze_range,
    net_of_hand_corrections,
    reason_table_rows,
)
from staffing_tool.time_buckets import bucket_label, buckets_for_range
from staffing_tool.timeutil import utc_now_iso as _utc_now_iso

from .dashboard_filters import (
    fy_choice_rows,
    resolve_fy_date_window,
    serialize_filters_query,
    serialize_filters_query_from_parts,
)
from .helpers import DB_PATH, FY_AND_PAY_PERIOD_POLICY_NOTE, _ensure_db
from .ot_spend import ot_spend_panel


def _exception_type_key_map() -> dict[str, list[str]]:
    """
    UI exception types -> WeeklyLeaveDetail.leave_type keys.
    Includes an ALL pseudo-option.
    """
    # Keep names aligned with the exception grid columns where possible.
    base = {k: list(v) for k, v in EXCEPTION_COL_BREAKDOWN_KEYS.items()}
    base["ALL"] = sorted({t for keys in base.values() for t in keys})
    return base


# Exception chart/table series order (matches leave grid columns + Other for unmapped).
EXC_BREAKDOWN_SERIES_ORDER = ["LT", "LOA", "SICK", "AT", "JURY", "BREV", "Other"]


def _exc_breakdown_groups() -> dict[str, list[str]]:
    """
    Exception breakdown series for the staffing dashboard chart/export.

    Keys are display series names; values are WeeklyLeaveDetail.leave_type keys that
    roll up into that series. Any leave_type not covered here is treated as "Other".
    """
    return {
        "LT": EXCEPTION_COL_BREAKDOWN_KEYS["LT"],
        "LOA": EXCEPTION_COL_BREAKDOWN_KEYS["LOA"],
        "SICK": EXCEPTION_COL_BREAKDOWN_KEYS["SICK"],
        "AT": EXCEPTION_COL_BREAKDOWN_KEYS["AT"],
        "JURY": EXCEPTION_COL_BREAKDOWN_KEYS["JURY"],
        "BREV": EXCEPTION_COL_BREAKDOWN_KEYS["BREV"],
    }


# Reverse map (leave_type -> series), built once: the grouping is static and
# this is called for every WeeklyLeaveDetail row on each dashboard request.
_EXC_GROUP_BY_LEAVE_TYPE: dict[str, str] = {
    key.upper(): group
    for group, keys in _exc_breakdown_groups().items()
    for key in keys
}


def _exc_group_for_leave_type(leave_type: str) -> str:
    lt = (leave_type or "").strip().upper()
    return _EXC_GROUP_BY_LEAVE_TYPE.get(lt, "Other")


# Trend charts that get a dashed target line: chart key -> KpiThreshold metric_name.
_CHART_TARGET_METRICS = {
    "staffing_rate": "Staffing Rate",
    "ot_dependency": "OT Dependency",
    "shift_exception": "Shift Exception %",
    "system_rw": "System RW Coverage %",
    "system_gr": "System GR Coverage %",
}


def _chart_targets(session) -> dict[str, float]:
    """Green-threshold boundary per trend chart, in percent.

    Same boundary the board summary's Target column shows: ``green_min`` for
    higher-is-better metrics, ``green_max`` for lower-is-better ones. Charts
    with no configured threshold get no line.
    """
    thresholds = {t.metric_name: t for t in session.query(KpiThreshold).all()}
    out: dict[str, float] = {}
    for key, metric in _CHART_TARGET_METRICS.items():
        bound = green_boundary(thresholds.get(metric))
        if bound is not None:
            out[key] = round(100.0 * float(bound), 2)
    return out


def _build_staffing_dashboard_context(request) -> dict[str, object]:
    """Build context for staffing dashboard and export endpoints (single source)."""
    _ensure_db()
    if not DB_PATH:
        raise Http404("Database is not configured (STAFFING_DB_PATH).")

    today = date.today()
    win = resolve_fy_date_window(request, today)
    fy_start, fy_end, fy_label = win.fy_start, win.fy_end, win.fy_label
    is_current_fy, default_end = win.is_current_fy, win.default_end
    date_start, date_end = win.date_start, win.date_end
    fy_choices = fy_choice_rows(fy_label_year(fy_week1_sunday_containing(today)))

    granularity = (request.GET.get("granularity") or "pay_period").strip().lower()
    if granularity not in {"quarter", "month", "pay_period", "week"}:
        granularity = "pay_period"

    buckets = buckets_for_range(granularity, date_start, date_end)
    labels: list[str] = []
    staffing_rate_series: list[float] = []
    ot_dependency_series: list[float] = []
    shift_exception_series: list[float] = []
    system_rw_series: list[float] = []
    system_gr_series: list[float] = []
    table_rows: list[dict[str, object]] = []

    # Manager line shifts (counts) + exceptions (counts)
    manager_line_shifts_total_series: list[int] = []
    manager_line_shifts_breakdown_series: dict[str, list[int]] = {}
    manager_line_shifts_breakdown_order: list[str] = []
    manager_line_shifts_table: list[dict[str, object]] = []
    exc_total_series: list[int] = []
    exc_breakdown_series: dict[str, list[int]] = {
        k: [] for k in EXC_BREAKDOWN_SERIES_ORDER
    }
    exc_table_rows: list[dict[str, object]] = []

    # Vehicle / base coverage (RW %, GR %) and role fill (RN/Medic/EMT), by bucket.
    base_coverage_table: list[dict[str, object]] = []
    role_fill_table: list[dict[str, object]] = []

    # Additional KPIs already computed per week but not otherwise surfaced in this
    # export: day/night staffing rate split, overnights below coverage, pilot
    # vacancies, per-role OT, and unpartnered counts.
    extra_kpi_table: list[dict[str, object]] = []

    # Data quality panel: expected week_start Sundays that fall in the selected date range.
    expected_week_starts: list[str] = []
    first_sun = date_start + timedelta(days=(6 - date_start.weekday()) % 7)
    cur = first_sun
    while cur <= date_end:
        expected_week_starts.append(cur.isoformat())
        cur += timedelta(days=7)

    # Preset ranges for dashboard buttons (no DB access required).
    periods = pay_periods_for_fy(fy_start)
    end_anchor = default_end
    closed = [p for p in periods if p.end <= end_anchor]
    last6 = closed[-6:] if len(closed) >= 6 else closed
    last6_start = last6[0].start if last6 else fy_start
    last6_end = last6[-1].end if last6 else end_anchor
    last12w_start = max(fy_start, end_anchor - timedelta(days=83))
    preset_links = {
        "fy_ytd": {
            "label": "FY YTD (last closed PP)",
            "qs": serialize_filters_query_from_parts(
                {
                    "fy": str(fy_label),
                    "granularity": "pay_period",
                    "date_start": fy_start.isoformat(),
                    "date_end": end_anchor.isoformat(),
                }
            ),
        },
        "fy_ytd_weekly": {
            "label": "FY YTD, one row per week",
            "qs": serialize_filters_query_from_parts(
                {
                    "fy": str(fy_label),
                    "granularity": "week",
                    "date_start": fy_start.isoformat(),
                    "date_end": end_anchor.isoformat(),
                }
            ),
        },
        "last_6_pp": {
            "label": "Last 6 pay periods",
            "qs": serialize_filters_query_from_parts(
                {
                    "fy": str(fy_label),
                    "granularity": "pay_period",
                    "date_start": last6_start.isoformat(),
                    "date_end": last6_end.isoformat(),
                }
            ),
        },
        "last_12_weeks": {
            "label": "Last 12 weeks",
            "qs": serialize_filters_query_from_parts(
                {
                    "fy": str(fy_label),
                    "granularity": "week",
                    "date_start": last12w_start.isoformat(),
                    "date_end": end_anchor.isoformat(),
                }
            ),
        },
        "full_fy": {
            "label": "Full FY",
            "qs": serialize_filters_query_from_parts(
                {
                    "fy": str(fy_label),
                    "granularity": "quarter",
                    "date_start": fy_start.isoformat(),
                    "date_end": fy_end.isoformat(),
                }
            ),
        },
    }

    with session_scope(DB_PATH) as session:
        weeks = (
            session.query(WeeklyStaffing)
            .filter(WeeklyStaffing.week_start >= date_start.isoformat())
            .filter(WeeklyStaffing.week_start <= date_end.isoformat())
            .order_by(WeeklyStaffing.week_start.asc())
            .all()
        )
        latest_week_start = weeks[-1].week_start if weeks else None
        latest_updated_at = getattr(weeks[-1], "updated_at", None) if weeks else None

        # Best-effort "last schedule import applied": use the most recently updated row that
        # looks like it came from the schedule import flow.
        imported = (
            session.query(WeeklyStaffing)
            .filter(
                (WeeklyStaffing.entered_by == "import")
                | (WeeklyStaffing.notes.ilike("imported from schedule%"))
            )
            .order_by(
                WeeklyStaffing.updated_at.desc(), WeeklyStaffing.week_start.desc()
            )
            .first()
        )
        last_import_week_start = (
            getattr(imported, "week_start", None) if imported else None
        )
        last_import_updated_at = (
            getattr(imported, "updated_at", None) if imported else None
        )

        # Data quality: missing week_start rows and missing schedule-import markers.
        staff_by_week: dict[str, tuple[str | None, str | None]] = {}
        if expected_week_starts:
            staff_rows = (
                session.query(
                    WeeklyStaffing.week_start,
                    WeeklyStaffing.entered_by,
                    WeeklyStaffing.notes,
                )
                .filter(WeeklyStaffing.week_start.in_(expected_week_starts))
                .all()
            )
            staff_by_week = {
                str(ws): (cast(str | None, entered_by), cast(str | None, notes))
                for ws, entered_by, notes in staff_rows
            }
            mgr_weeks = (
                session.query(WeeklyManagerShift.week_start)
                .filter(WeeklyManagerShift.week_start.in_(expected_week_starts))
                .distinct()
                .all()
            )
            mgr_week_set = {str(ws) for (ws,) in mgr_weeks}
        else:
            mgr_week_set = set()

        data_quality_rows: list[dict[str, str]] = []
        for ws in expected_week_starts:
            if ws not in staff_by_week:
                data_quality_rows.append(
                    {"week_start": ws, "issue": "Weekly staffing row missing"}
                )
                continue
            entered_by, notes = staff_by_week.get(ws, (None, None))
            notes_s = (notes or "").strip().lower()
            imported_marker = (
                ws in mgr_week_set
                or (entered_by or "").strip().lower() == "import"
                or notes_s.startswith("imported from schedule")
            )
            if not imported_marker:
                data_quality_rows.append(
                    {
                        "week_start": ws,
                        "issue": "No schedule import marker (manual week or incomplete import)",
                    }
                )
        # Leave detail (drives the exception chart) vs the weekly leave columns
        # (drive Shift exception %): flag weeks where the two disagree.
        if weeks:
            details_by_week: dict[str, list[WeeklyLeaveDetail]] = defaultdict(list)
            for d in (
                session.query(WeeklyLeaveDetail)
                .filter(WeeklyLeaveDetail.week_start.in_([w.week_start for w in weeks]))
                .all()
            ):
                details_by_week[str(d.week_start)].append(d)
            for w in weeks:
                mismatch = leave_detail_mismatch(
                    w, details_by_week.get(w.week_start, [])
                )
                if mismatch:
                    data_quality_rows.append(
                        {
                            "week_start": w.week_start,
                            "issue": (
                                f"Exception detail totals {mismatch[0]} but the "
                                f"week's leave columns total {mismatch[1]}; the "
                                "exception chart and Shift exception % disagree "
                                "for this week. Re-import the week, or check "
                                "and save its exception grid on the week edit "
                                "page (that saves both together)."
                            ),
                        }
                    )
            data_quality_rows.sort(key=lambda r: r["week_start"])
        if not weeks:
            return {
                "fy_label": fy_label,
                "fy_choices": fy_choices,
                "fy_start": fy_start.isoformat(),
                "fy_end": fy_end.isoformat(),
                "granularity": granularity,
                "date_start": date_start.isoformat(),
                "date_end": date_end.isoformat(),
                "data_through": default_end.isoformat(),
                "is_current_fy": is_current_fy,
                "latest_week_start": latest_week_start,
                "latest_updated_at": latest_updated_at,
                "last_import_week_start": last_import_week_start,
                "last_import_updated_at": last_import_updated_at,
                "labels_json": "[]",
                "staffing_rate_series_json": "[]",
                "ot_dependency_series_json": "[]",
                "shift_exception_series_json": "[]",
                "system_rw_series_json": "[]",
                "system_gr_series_json": "[]",
                "weeks_per_bucket_json": "[]",
                "chart_targets_json": "{}",
                "base_color_order_json": "[]",
                "table_rows": [],
                "filters_qs": serialize_filters_query(
                    fy_label, granularity, date_start, date_end
                ),
                "manager_line_shifts_total_series_json": "[]",
                "manager_line_shifts_breakdown_order": [],
                "manager_line_shifts_breakdown_series_json": "{}",
                "manager_line_shifts_table": [],
                "exc_breakdown_order": EXC_BREAKDOWN_SERIES_ORDER,
                "exc_total_series_json": "[]",
                "exc_breakdown_series_json": "{}",
                "exc_table_rows": [],
                "base_coverage_breakdown_order": BASE_DISPLAY_ORDER,
                "base_coverage_table": [],
                "reasons_rows": [],
                "role_fill_breakdown_order": list(ROLE_CAPACITY_PER_WEEK),
                "role_fill_table": [],
                "extra_kpi_table": [],
                "no_data": True,
                "data_quality_rows": data_quality_rows,
                "expected_week_starts_count": len(expected_week_starts),
                "preset_links": preset_links,
            }

        week_starts = [w.week_start for w in weeks]

        # Role fill (RN/Medic/EMT worked vs. seat capacity), per individual week so
        # buckets can pool (sum worked / sum capacity) across whichever weeks they cover.
        role_fill_by_week: dict[str, dict[str, tuple[int, int]]] = {
            ws: {rf.role: (rf.worked, rf.capacity) for rf in fills}
            for ws, fills in compute_role_fill_by_week(session, week_starts).items()
        }

        cov_rows = (
            session.query(WeeklyBaseCoverage)
            .filter(WeeklyBaseCoverage.week_start.in_(week_starts))
            .all()
        )
        coverages_by_week: dict[str, list[WeeklyBaseCoverage]] = defaultdict(list)
        for c in cov_rows:
            coverages_by_week[c.week_start].append(c)

        bases = list(session.query(BaseConfig).all())
        chart_targets = _chart_targets(session)

        # Precompute weekly metrics objects.
        weekly_metrics: list[tuple[date, object]] = []
        for w in weeks:
            m = compute_week_metrics(w, coverages_by_week[w.week_start], bases)
            weekly_metrics.append((date.fromisoformat(w.week_start), m))

        # Per-role OT (raw shift counts, day+night) and unpartnered counts: these
        # live only on the raw WeeklyStaffing row, not on WeekMetrics, so pull them
        # here while the row is still session-attached. role_ot_totals falls back
        # to the legacy per-role columns for weeks imported before the day/night
        # split, the same chain compute_week_metrics uses for total OT.
        raw_extra_by_week: dict[str, dict[str, int]] = {}
        for w in weeks:
            role_ot = role_ot_totals(w)
            raw_extra_by_week[w.week_start] = {
                "ot_rn": role_ot["RN"],
                "ot_medic": role_ot["MEDIC"],
                "ot_emt": role_ot["EMT"],
                "medic_unpartnered": int(w.medic_unpartnered or 0),
                "rn_unpartnered": int(w.rn_unpartnered_staff or 0),
            }

        # Exceptions: weekly totals from WeeklyLeaveDetail by leave_type, rolled up into groups.
        exc_by_week_by_group: dict[str, dict[str, int]] = defaultdict(
            lambda: defaultdict(int)
        )
        exc_total_by_week: dict[str, int] = defaultdict(int)
        # Why coverage fell short over the selected dates (nurse / paramedic /
        # pilot / EMT), from the stored schedule detail.
        window_weeks = [
            w
            for (w,) in session.query(WeeklyStaffing.week_start)
            .filter(WeeklyStaffing.week_start >= date_start.isoformat())
            .filter(WeeklyStaffing.week_start <= date_end.isoformat())
            .all()
        ]
        reasons_rows = reason_table_rows(
            net_of_hand_corrections(
                session,
                analyze_range(session, date_start, date_end, tracked_only=True),
                window_weeks,
            )
        )
        exc_q = (
            session.query(
                WeeklyLeaveDetail.week_start,
                WeeklyLeaveDetail.leave_type,
                func.sum(WeeklyLeaveDetail.count),
            )
            .filter(WeeklyLeaveDetail.week_start >= date_start.isoformat())
            .filter(WeeklyLeaveDetail.week_start <= date_end.isoformat())
            .group_by(WeeklyLeaveDetail.week_start, WeeklyLeaveDetail.leave_type)
            .all()
        )
        for ws, lt, total in exc_q:
            n = int(total or 0)
            ws_s = str(ws)
            group = _exc_group_for_leave_type(str(lt or ""))
            exc_by_week_by_group[ws_s][group] += n
            exc_total_by_week[ws_s] += n

        # Manager line shifts: counted per bucket by the shift's week_start, the
        # same rule the KPIs and exceptions use, so a week spanning a month or
        # quarter boundary lands in one period on every panel (bucketing by
        # shift_date split it across two). Breakdown is by base_name.
        mgr_total_by_week: dict[str, int] = defaultdict(int)
        mgr_by_week_by_base: dict[str, dict[str, int]] = defaultdict(
            lambda: defaultdict(int)
        )
        mgr_rows = (
            session.query(
                WeeklyManagerShift.week_start,
                WeeklyManagerShift.base_name,
                func.count(WeeklyManagerShift.id),
            )
            .filter(WeeklyManagerShift.week_start >= date_start.isoformat())
            .filter(WeeklyManagerShift.week_start <= date_end.isoformat())
            .filter(
                (WeeklyManagerShift.event_type == "line_shift")
                | (WeeklyManagerShift.event_type.is_(None))
                | (WeeklyManagerShift.event_type == "")
            )
            .group_by(WeeklyManagerShift.week_start, WeeklyManagerShift.base_name)
            .all()
        )
        base_names: set[str] = set()
        for mws, base_name, n in mgr_rows:
            ws_s = str(mws)
            base_s = str(base_name or "").strip() or "(Unknown)"
            base_names.add(base_s)
            nn = int(n or 0)
            mgr_total_by_week[ws_s] += nn
            mgr_by_week_by_base[ws_s][base_s] += nn

        # Known bases in report order, then anything unexpected alphabetically.
        manager_line_shifts_breakdown_order = [
            b for b in BASE_DISPLAY_ORDER if b in base_names
        ] + sorted(
            (b for b in base_names if b not in BASE_DISPLAY_ORDER),
            key=lambda s: s.lower(),
        )
        manager_line_shifts_breakdown_series = {
            b: [] for b in manager_line_shifts_breakdown_order
        }

    # Aggregate into buckets (simple arithmetic mean of week-level metrics).
    for b_start, b_end in buckets:
        in_bucket = [(d0, m) for d0, m in weekly_metrics if b_start <= d0 <= b_end]
        if not in_bucket:
            continue
        bucket_metrics = [m for _d0, m in in_bucket]
        rollups = compute_period_rollups(bucket_metrics)
        assert rollups is not None
        n = rollups.n_weeks
        avg_staffing = rollups.avg_staffing_rate
        avg_ot = rollups.avg_ot_dependency
        avg_exc = rollups.avg_leave_exposure
        avg_rw = rollups.avg_system_rw_pct
        avg_gr = rollups.avg_system_gr_pct

        week_start_min = min(d0 for d0, _m in in_bucket)
        week_start_max = max(d0 for d0, _m in in_bucket)
        week_start_range_label = (
            week_start_min.isoformat()
            if week_start_min == week_start_max
            else f"{week_start_min.isoformat()}–{week_start_max.isoformat()}"
        )

        label = bucket_label(
            granularity,
            b_start,
            b_end,
            fy_week1=fy_start,
        )
        labels.append(label)
        staffing_rate_series.append(round(100.0 * avg_staffing, 2))
        ot_dependency_series.append(round(100.0 * avg_ot, 2))
        shift_exception_series.append(round(100.0 * avg_exc, 2))
        system_rw_series.append(round(100.0 * avg_rw, 2))
        system_gr_series.append(round(100.0 * avg_gr, 2))

        drill_qs = serialize_filters_query_from_parts(
            {
                "fy": str(fy_label),
                "granularity": granularity,
                "date_start": b_start.isoformat(),
                "date_end": b_end.isoformat(),
            }
        )
        table_rows.append(
            {
                "label": label,
                "bucket_start": b_start.isoformat(),
                "bucket_end": b_end.isoformat(),
                "weeks_included": n,
                "week_start_min": week_start_min.isoformat(),
                "week_start_max": week_start_max.isoformat(),
                "week_start_range_label": week_start_range_label,
                "staffing_rate_pct": round(100.0 * avg_staffing, 2),
                "ot_dependency_pct": round(100.0 * avg_ot, 2),
                "shift_exception_pct": round(100.0 * avg_exc, 2),
                "system_rw_coverage_pct": round(100.0 * avg_rw, 2),
                "system_gr_coverage_pct": round(100.0 * avg_gr, 2),
                "staffing_rate_pooled_pct": round(
                    100.0 * rollups.pooled_staffing_rate, 2
                ),
                "ot_dependency_pooled_pct": round(
                    100.0 * rollups.pooled_ot_dependency, 2
                ),
                "shift_exception_pooled_pct": round(
                    100.0 * rollups.pooled_leave_exposure, 2
                ),
                "system_rw_coverage_pooled_pct": round(
                    100.0 * rollups.pooled_system_rw_pct, 2
                ),
                "system_gr_coverage_pooled_pct": round(
                    100.0 * rollups.pooled_system_gr_pct, 2
                ),
                "drill_qs": drill_qs,
            }
        )

        # Additional KPIs per bucket: day/night staffing rate is averaged (same
        # convention as the blended staffing rate above); overnights below coverage,
        # per-role OT, and unpartnered counts are period totals (occurrences summed
        # across the bucket's weeks); pilot vacancies is a snapshot-style count, so
        # it's averaged rather than summed.
        overnights_below_total = sum(bm.overnights_below for _d0, bm in in_bucket)
        pilot_vacancies_avg = (
            sum(bm.pilot_vacancies for _d0, bm in in_bucket) / n if n else 0.0
        )
        ot_rn_total = 0
        ot_medic_total = 0
        ot_emt_total = 0
        medic_unpartnered_total = 0
        rn_unpartnered_total = 0
        for d0, _bm in in_bucket:
            extra = raw_extra_by_week.get(d0.isoformat(), {})
            ot_rn_total += extra.get("ot_rn", 0)
            ot_medic_total += extra.get("ot_medic", 0)
            ot_emt_total += extra.get("ot_emt", 0)
            medic_unpartnered_total += extra.get("medic_unpartnered", 0)
            rn_unpartnered_total += extra.get("rn_unpartnered", 0)
        extra_kpi_table.append(
            {
                "label": label,
                "bucket_start": b_start.isoformat(),
                "bucket_end": b_end.isoformat(),
                "day_staffing_rate_pct": round(
                    100.0 * rollups.avg_day_staffing_rate, 2
                ),
                "night_staffing_rate_pct": round(
                    100.0 * rollups.avg_night_staffing_rate, 2
                ),
                "overnights_below_total": overnights_below_total,
                "pilot_vacancies_avg": round(pilot_vacancies_avg, 2),
                "ot_rn_total": ot_rn_total,
                "ot_medic_total": ot_medic_total,
                "ot_emt_total": ot_emt_total,
                "medic_unpartnered_total": medic_unpartnered_total,
                "rn_unpartnered_total": rn_unpartnered_total,
            }
        )

        # Vehicle / base coverage per bucket: average each base's weekly RW % across
        # the weeks in this bucket (same "avg" convention as staffing rate above).
        # Ground is a system target (crews move between bases), so each base shows
        # its pooled share of the ground shifts staffed in the bucket instead.
        base_coverage_row: dict[str, dict[str, float]] = {}
        gr_by_base: dict[str, float] = dict.fromkeys(BASE_DISPLAY_ORDER, 0.0)
        for _d0, bm in in_bucket:
            for base_name in BASE_DISPLAY_ORDER:
                entry = (bm.base_metrics or {}).get(base_name)
                if entry:
                    gr_by_base[base_name] += entry.get("gr_staffed", 0.0)
        gr_all = sum(gr_by_base.values())
        for base_name in BASE_DISPLAY_ORDER:
            rw_sum = 0.0
            for _d0, bm in in_bucket:
                entry = (bm.base_metrics or {}).get(base_name)
                if entry:
                    rw_sum += entry.get("rw_pct", 0.0)
            base_coverage_row[base_name] = {
                "rw_pct": round(100.0 * (rw_sum / n), 2) if n else 0.0,
                "gr_share": (
                    round(100.0 * gr_by_base[base_name] / gr_all, 2) if gr_all else 0.0
                ),
            }
        base_coverage_table.append(
            {
                "label": label,
                "bucket_start": b_start.isoformat(),
                "bucket_end": b_end.isoformat(),
                "base_coverage": base_coverage_row,
                "base_coverage_list": [
                    base_coverage_row[b] for b in BASE_DISPLAY_ORDER
                ],
            }
        )

        # Role fill per bucket: pooled (sum worked / sum capacity) across the weeks
        # in this bucket, same pooling convention as the other pooled rates above.
        role_fill_row: dict[str, dict[str, float]] = {}
        for role in ROLE_CAPACITY_PER_WEEK:
            worked = 0
            capacity = 0
            for d0, _bm in in_bucket:
                w, c = role_fill_by_week.get(d0.isoformat(), {}).get(role, (0, 0))
                worked += w
                capacity += c
            role_fill_row[role] = {
                "worked": worked,
                "capacity": capacity,
                "rate_pct": round(100.0 * worked / capacity, 2) if capacity else 0.0,
            }
        role_fill_table.append(
            {
                "label": label,
                "bucket_start": b_start.isoformat(),
                "bucket_end": b_end.isoformat(),
                "role_fill": role_fill_row,
                "role_fill_list": [
                    role_fill_row[role] for role in ROLE_CAPACITY_PER_WEEK
                ],
            }
        )

        # Manager line shifts per bucket: weeks whose week_start is in the bucket.
        mgr_bucket_total = 0
        mgr_bucket_by_base: dict[str, int] = {
            b: 0 for b in manager_line_shifts_breakdown_order
        }
        for mws, n_mgr in mgr_total_by_week.items():
            if not (b_start <= date.fromisoformat(mws) <= b_end):
                continue
            mgr_bucket_total += n_mgr
            by_base = mgr_by_week_by_base.get(mws, {})
            for b in manager_line_shifts_breakdown_order:
                mgr_bucket_by_base[b] += int(by_base.get(b, 0))
        manager_line_shifts_total_series.append(mgr_bucket_total)
        for b in manager_line_shifts_breakdown_order:
            manager_line_shifts_breakdown_series[b].append(
                int(mgr_bucket_by_base.get(b, 0))
            )
        manager_line_shifts_table.append(
            {
                "label": label,
                "bucket_start": b_start.isoformat(),
                "bucket_end": b_end.isoformat(),
                "manager_line_shifts_total": mgr_bucket_total,
                "manager_line_shifts_by_base": mgr_bucket_by_base,
                "manager_line_shifts_by_base_list": [
                    int(mgr_bucket_by_base.get(b, 0))
                    for b in manager_line_shifts_breakdown_order
                ],
                "drill_manager_shifts_qs": serialize_filters_query_from_parts(
                    {
                        "fy": str(fy_label),
                        "date_start": b_start.isoformat(),
                        "date_end": b_end.isoformat(),
                    }
                ),
            }
        )

        # Exceptions per bucket: sum weekly totals where week_start falls in bucket
        totals = {k: 0 for k in EXC_BREAKDOWN_SERIES_ORDER}
        total_all = 0
        for ws, _m in [(d0.isoformat(), m) for d0, m in weekly_metrics]:
            d_ws = date.fromisoformat(ws)
            if not (b_start <= d_ws <= b_end):
                continue
            total_all += int(exc_total_by_week.get(ws, 0))
            by_group = exc_by_week_by_group.get(ws, {})
            for k in EXC_BREAKDOWN_SERIES_ORDER:
                totals[k] += int(by_group.get(k, 0))

        exc_total_series.append(int(total_all))
        for k in EXC_BREAKDOWN_SERIES_ORDER:
            exc_breakdown_series[k].append(int(totals[k]))
        exc_table_rows.append(
            {
                "label": label,
                "bucket_start": b_start.isoformat(),
                "bucket_end": b_end.isoformat(),
                "exceptions_total": int(total_all),
                "exceptions_lt": int(totals["LT"]),
                "exceptions_loa": int(totals["LOA"]),
                "exceptions_sick": int(totals["SICK"]),
                "exceptions_at": int(totals["AT"]),
                "exceptions_jury": int(totals["JURY"]),
                "exceptions_brev": int(totals["BREV"]),
                "exceptions_other": int(totals["Other"]),
                "drill_qs": drill_qs,
            }
        )

    return {
        "fy_label": fy_label,
        "fy_choices": fy_choices,
        "fy_start": fy_start.isoformat(),
        "fy_end": fy_end.isoformat(),
        "granularity": granularity,
        "date_start": date_start.isoformat(),
        "date_end": date_end.isoformat(),
        "data_through": default_end.isoformat(),
        "is_current_fy": is_current_fy,
        "latest_week_start": latest_week_start,
        "latest_updated_at": latest_updated_at,
        "last_import_week_start": last_import_week_start,
        "last_import_updated_at": last_import_updated_at,
        "labels_json": json.dumps(labels),
        "staffing_rate_series_json": json.dumps(staffing_rate_series),
        "ot_dependency_series_json": json.dumps(ot_dependency_series),
        "shift_exception_series_json": json.dumps(shift_exception_series),
        "system_rw_series_json": json.dumps(system_rw_series),
        "system_gr_series_json": json.dumps(system_gr_series),
        "weeks_per_bucket_json": json.dumps([r["weeks_included"] for r in table_rows]),
        "chart_targets_json": json.dumps(chart_targets),
        "base_color_order_json": json.dumps(BASE_DISPLAY_ORDER),
        "table_rows": table_rows,
        "manager_line_shifts_total_series_json": json.dumps(
            manager_line_shifts_total_series
        ),
        "manager_line_shifts_breakdown_order": manager_line_shifts_breakdown_order,
        "manager_line_shifts_breakdown_series_json": json.dumps(
            manager_line_shifts_breakdown_series
        ),
        "manager_line_shifts_table": manager_line_shifts_table,
        "exc_breakdown_order": EXC_BREAKDOWN_SERIES_ORDER,
        "exc_total_series_json": json.dumps(exc_total_series),
        "exc_breakdown_series_json": json.dumps(exc_breakdown_series),
        "exc_table_rows": exc_table_rows,
        "base_coverage_breakdown_order": BASE_DISPLAY_ORDER,
        "base_coverage_table": base_coverage_table,
        "reasons_rows": reasons_rows,
        "role_fill_breakdown_order": list(ROLE_CAPACITY_PER_WEEK),
        "role_fill_table": role_fill_table,
        "extra_kpi_table": extra_kpi_table,
        "filters_qs": serialize_filters_query(
            fy_label, granularity, date_start, date_end
        ),
        "no_data": False,
        "preset_links": preset_links,
        "data_quality_rows": data_quality_rows,
        "expected_week_starts_count": len(expected_week_starts),
    }


def staffing_dashboard(request):
    """
    Staffing dashboard with Quarter / Month / derived biweekly buckets and FY presets.
    """
    try:
        ctx = _build_staffing_dashboard_context(request)
    except Http404 as exc:
        messages.error(request, str(exc))
        return redirect("home")
    ctx["ot_spend"] = ot_spend_panel()
    return render(request, "dashboard/staffing_dashboard.html", ctx)


def staffing_dashboard_export_csv(request):
    """Export the currently-selected staffing dashboard summary as CSV."""
    ctx = _build_staffing_dashboard_context(request)
    rows = cast(list[dict[str, object]], ctx.get("table_rows") or [])
    mgr_rows = cast(list[dict[str, object]], ctx.get("manager_line_shifts_table") or [])
    mgr_order = cast(list[str], ctx.get("manager_line_shifts_breakdown_order") or [])
    exc_rows = cast(list[dict[str, object]], ctx.get("exc_table_rows") or [])
    extra_kpi_rows = cast(list[dict[str, object]], ctx.get("extra_kpi_table") or [])
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Metadata"])
    writer.writerow(["Generated (UTC)", _utc_now_iso()])
    writer.writerow(["FY label", f"FY{ctx.get('fy_label')}"])
    writer.writerow(["PP#1 week-1 Sunday (FY start)", ctx.get("fy_start")])
    writer.writerow(["FY end (inclusive)", ctx.get("fy_end")])
    writer.writerow(["FY / pay period policy", FY_AND_PAY_PERIOD_POLICY_NOTE])
    writer.writerow(["Granularity", ctx.get("granularity")])
    writer.writerow(["Date start", ctx.get("date_start")])
    writer.writerow(["Date end", ctx.get("date_end")])
    writer.writerow(["Data through (default)", ctx.get("data_through")])
    writer.writerow(["Latest week in DB", ctx.get("latest_week_start")])
    writer.writerow(["Last schedule import applied", ctx.get("last_import_week_start")])
    writer.writerow([])
    writer.writerow(
        [
            "Period",
            "Period start",
            "Period end",
            "Weeks included",
            "Week starts included",
            "Staffing rate (%)",
            "Staffing rate pooled (%)",
            "OT dependency (%)",
            "OT dependency pooled (%)",
            "Shift exception (%)",
            "Shift exception pooled (%)",
            "System RW coverage (%)",
            "System RW coverage pooled (%)",
            "System GR coverage (%)",
            "System GR coverage pooled (%)",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r.get("label"),
                r.get("bucket_start"),
                r.get("bucket_end"),
                r.get("weeks_included"),
                r.get("week_start_range_label"),
                r.get("staffing_rate_pct"),
                r.get("staffing_rate_pooled_pct"),
                r.get("ot_dependency_pct"),
                r.get("ot_dependency_pooled_pct"),
                r.get("shift_exception_pct"),
                r.get("shift_exception_pooled_pct"),
                r.get("system_rw_coverage_pct"),
                r.get("system_rw_coverage_pooled_pct"),
                r.get("system_gr_coverage_pct"),
                r.get("system_gr_coverage_pooled_pct"),
            ]
        )

    # Manager line shifts section
    writer.writerow([])
    writer.writerow(["Manager line shifts"])
    writer.writerow(
        ["Period", "Period start", "Period end", "Total (count)"]
        + [f"{b} (count)" for b in mgr_order]
    )
    for r in mgr_rows:
        by_base = cast(dict[str, int], r.get("manager_line_shifts_by_base") or {})
        writer.writerow(
            [
                r.get("label"),
                r.get("bucket_start"),
                r.get("bucket_end"),
                r.get("manager_line_shifts_total"),
            ]
            + [by_base.get(b, 0) for b in mgr_order]
        )

    # Exceptions section
    writer.writerow([])
    writer.writerow(["Shift exceptions (counts)"])
    writer.writerow(
        [
            "Period",
            "Period start",
            "Period end",
            "Exceptions total (count)",
            "LT (count)",
            "LOA (count)",
            "SICK/SL (count)",
            "AT (count)",
            "JURY (count)",
            "BREV (count)",
            "Other (count)",
        ]
    )
    for r in exc_rows:
        writer.writerow(
            [
                r.get("label"),
                r.get("bucket_start"),
                r.get("bucket_end"),
                r.get("exceptions_total"),
                r.get("exceptions_lt"),
                r.get("exceptions_loa"),
                r.get("exceptions_sick"),
                r.get("exceptions_at"),
                r.get("exceptions_jury"),
                r.get("exceptions_brev"),
                r.get("exceptions_other"),
            ]
        )

    # Additional KPIs section
    writer.writerow([])
    writer.writerow(["Additional KPIs"])
    writer.writerow(
        [
            "Period",
            "Period start",
            "Period end",
            "Day staffing rate (%, avg)",
            "Night staffing rate (%, avg)",
            "Overnights below coverage (total)",
            "Pilot vacancies (avg)",
            "RN OT (shifts, total)",
            "Medic OT (shifts, total)",
            "EMT OT (shifts, total)",
            "Medic unpartnered (total)",
            "RN unpartnered (total)",
        ]
    )
    for r in extra_kpi_rows:
        writer.writerow(
            [
                r.get("label"),
                r.get("bucket_start"),
                r.get("bucket_end"),
                r.get("day_staffing_rate_pct"),
                r.get("night_staffing_rate_pct"),
                r.get("overnights_below_total"),
                r.get("pilot_vacancies_avg"),
                r.get("ot_rn_total"),
                r.get("ot_medic_total"),
                r.get("ot_emt_total"),
                r.get("medic_unpartnered_total"),
                r.get("rn_unpartnered_total"),
            ]
        )

    # Vehicle / base coverage section
    base_cov_rows = cast(list[dict[str, object]], ctx.get("base_coverage_table") or [])
    base_order = cast(list[str], ctx.get("base_coverage_breakdown_order") or [])
    writer.writerow([])
    writer.writerow(
        ["Vehicle / base coverage (RW % avg across weeks; GR = share of ground shifts)"]
    )
    header = ["Period", "Period start", "Period end"]
    for b in base_order:
        header += [f"{b} RW (%)", f"{b} GR share (%)"]
    writer.writerow(header)
    for r in base_cov_rows:
        bc = cast(dict[str, dict[str, float]], r.get("base_coverage") or {})
        row = [r.get("label"), r.get("bucket_start"), r.get("bucket_end")]
        for b in base_order:
            entry = bc.get(b, {})
            row += [entry.get("rw_pct", 0.0), entry.get("gr_share", 0.0)]
        writer.writerow(row)

    # Role fill section (worked vs. seat capacity, pooled)
    role_rows = cast(list[dict[str, object]], ctx.get("role_fill_table") or [])
    role_order = cast(list[str], ctx.get("role_fill_breakdown_order") or [])
    writer.writerow([])
    writer.writerow(["Role fill — worked vs. seat capacity (pooled)"])
    header = ["Period", "Period start", "Period end"]
    for role in role_order:
        label_r = ROLE_FILL_LABELS.get(role, role)
        header += [
            f"{label_r} worked",
            f"{label_r} capacity",
            f"{label_r} fill (%)",
        ]
    writer.writerow(header)
    for r in role_rows:
        rf = cast(dict[str, dict[str, float]], r.get("role_fill") or {})
        row = [r.get("label"), r.get("bucket_start"), r.get("bucket_end")]
        for role in role_order:
            entry = rf.get(role, {})
            row += [
                entry.get("worked", 0),
                entry.get("capacity", 0),
                entry.get("rate_pct", 0.0),
            ]
        writer.writerow(row)

    csv_bytes = output.getvalue().encode("utf-8-sig")
    filename = f"staffing_dashboard_{ctx.get('granularity')}_{ctx.get('date_start')}_to_{ctx.get('date_end')}.csv"
    response = HttpResponse(csv_bytes, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def staffing_dashboard_export_xlsx(request):
    """Export the currently-selected staffing dashboard summary as XLSX."""
    ctx = _build_staffing_dashboard_context(request)
    rows = cast(list[dict[str, object]], ctx.get("table_rows") or [])
    mgr_rows = cast(list[dict[str, object]], ctx.get("manager_line_shifts_table") or [])
    mgr_order = cast(list[str], ctx.get("manager_line_shifts_breakdown_order") or [])
    exc_rows = cast(list[dict[str, object]], ctx.get("exc_table_rows") or [])
    extra_kpi_rows = cast(list[dict[str, object]], ctx.get("extra_kpi_table") or [])
    base_cov_rows = cast(list[dict[str, object]], ctx.get("base_coverage_table") or [])
    base_order = cast(list[str], ctx.get("base_coverage_breakdown_order") or [])
    role_rows = cast(list[dict[str, object]], ctx.get("role_fill_table") or [])
    role_order = cast(list[str], ctx.get("role_fill_breakdown_order") or [])

    wb = Workbook()
    ws_meta = wb.active
    ws_meta.title = "Metadata"
    ws_meta.append(["Key", "Value"])
    ws_meta.append(["Generated (UTC)", _utc_now_iso()])
    ws_meta.append(["FY label", f"FY{ctx.get('fy_label')}"])
    ws_meta.append(["PP#1 week-1 Sunday (FY start)", ctx.get("fy_start")])
    ws_meta.append(["FY end (inclusive)", ctx.get("fy_end")])
    ws_meta.append(["FY / pay period policy", FY_AND_PAY_PERIOD_POLICY_NOTE])
    ws_meta.append(["Granularity", ctx.get("granularity")])
    ws_meta.append(["Date start", ctx.get("date_start")])
    ws_meta.append(["Date end", ctx.get("date_end")])
    ws_meta.append(["Data through (default)", ctx.get("data_through")])
    ws_meta.append(["Latest week in DB", ctx.get("latest_week_start")])
    ws_meta.append(["Latest updated at", ctx.get("latest_updated_at")])
    ws_meta.append(
        ["Last schedule import week_start", ctx.get("last_import_week_start")]
    )
    ws_meta.append(
        ["Last schedule import updated at", ctx.get("last_import_updated_at")]
    )

    ws = wb.create_sheet("Summary", 1)
    ws.append(
        [
            "Period",
            "Period start",
            "Period end",
            "Weeks included",
            "Week starts included",
            "Staffing rate (%)",
            "Staffing rate pooled (%)",
            "OT dependency (%)",
            "OT dependency pooled (%)",
            "Shift exception (%)",
            "Shift exception pooled (%)",
            "System RW coverage (%)",
            "System RW coverage pooled (%)",
            "System GR coverage (%)",
            "System GR coverage pooled (%)",
        ]
    )
    for r in rows:
        ws.append(
            [
                r.get("label"),
                r.get("bucket_start"),
                r.get("bucket_end"),
                r.get("weeks_included"),
                r.get("week_start_range_label"),
                r.get("staffing_rate_pct"),
                r.get("staffing_rate_pooled_pct"),
                r.get("ot_dependency_pct"),
                r.get("ot_dependency_pooled_pct"),
                r.get("shift_exception_pct"),
                r.get("shift_exception_pooled_pct"),
                r.get("system_rw_coverage_pct"),
                r.get("system_rw_coverage_pooled_pct"),
                r.get("system_gr_coverage_pct"),
                r.get("system_gr_coverage_pooled_pct"),
            ]
        )

    ws_mgr = wb.create_sheet("Manager line shifts")
    ws_mgr.append(
        ["Period", "Period start", "Period end", "Total (count)"]
        + [f"{b} (count)" for b in mgr_order]
    )
    for r in mgr_rows:
        by_base = cast(dict[str, int], r.get("manager_line_shifts_by_base") or {})
        ws_mgr.append(
            [
                r.get("label"),
                r.get("bucket_start"),
                r.get("bucket_end"),
                r.get("manager_line_shifts_total"),
            ]
            + [by_base.get(b, 0) for b in mgr_order]
        )

    ws_exc = wb.create_sheet("Exceptions")
    ws_exc.append(
        [
            "Period",
            "Period start",
            "Period end",
            "Exceptions total (count)",
            "LT (count)",
            "LOA (count)",
            "SICK/SL (count)",
            "AT (count)",
            "JURY (count)",
            "BREV (count)",
            "Other (count)",
        ]
    )
    for r in exc_rows:
        ws_exc.append(
            [
                r.get("label"),
                r.get("bucket_start"),
                r.get("bucket_end"),
                r.get("exceptions_total"),
                r.get("exceptions_lt"),
                r.get("exceptions_loa"),
                r.get("exceptions_sick"),
                r.get("exceptions_at"),
                r.get("exceptions_jury"),
                r.get("exceptions_brev"),
                r.get("exceptions_other"),
            ]
        )

    ws_extra = wb.create_sheet("Additional KPIs")
    ws_extra.append(
        [
            "Period",
            "Period start",
            "Period end",
            "Day staffing rate (%, avg)",
            "Night staffing rate (%, avg)",
            "Overnights below coverage (total)",
            "Pilot vacancies (avg)",
            "RN OT (shifts, total)",
            "Medic OT (shifts, total)",
            "EMT OT (shifts, total)",
            "Medic unpartnered (total)",
            "RN unpartnered (total)",
        ]
    )
    for r in extra_kpi_rows:
        ws_extra.append(
            [
                r.get("label"),
                r.get("bucket_start"),
                r.get("bucket_end"),
                r.get("day_staffing_rate_pct"),
                r.get("night_staffing_rate_pct"),
                r.get("overnights_below_total"),
                r.get("pilot_vacancies_avg"),
                r.get("ot_rn_total"),
                r.get("ot_medic_total"),
                r.get("ot_emt_total"),
                r.get("medic_unpartnered_total"),
                r.get("rn_unpartnered_total"),
            ]
        )

    ws_base = wb.create_sheet("Vehicle-Base coverage")
    header = ["Period", "Period start", "Period end"]
    for b in base_order:
        header += [f"{b} RW (%)", f"{b} GR (%)"]
    ws_base.append(header)
    for r in base_cov_rows:
        bc = cast(dict[str, dict[str, float]], r.get("base_coverage") or {})
        row = [r.get("label"), r.get("bucket_start"), r.get("bucket_end")]
        for b in base_order:
            entry = bc.get(b, {})
            row += [entry.get("rw_pct", 0.0), entry.get("gr_share", 0.0)]
        ws_base.append(row)

    ws_role = wb.create_sheet("Role fill")
    header = ["Period", "Period start", "Period end"]
    for role in role_order:
        label_r = ROLE_FILL_LABELS.get(role, role)
        header += [f"{label_r} worked", f"{label_r} capacity", f"{label_r} fill (%)"]
    ws_role.append(header)
    for r in role_rows:
        rf = cast(dict[str, dict[str, float]], r.get("role_fill") or {})
        row = [r.get("label"), r.get("bucket_start"), r.get("bucket_end")]
        for role in role_order:
            entry = rf.get(role, {})
            row += [
                entry.get("worked", 0),
                entry.get("capacity", 0),
                entry.get("rate_pct", 0.0),
            ]
        ws_role.append(row)

    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    filename = f"staffing_dashboard_{ctx.get('granularity')}_{ctx.get('date_start')}_to_{ctx.get('date_end')}.xlsx"
    response = HttpResponse(
        out.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
