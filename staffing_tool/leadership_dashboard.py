"""Leadership staffing dashboard: read-only data for one self-contained HTML file.

Everything is counted per day from the saved schedule (``WeeklyOpsViewAssignment``
rows), so each day stands on its own. The plan is 12 vehicle shifts a day: 8 day
(5 rotor wing + 3 ground) and 4 night (3 rotor wing + 1 ground). A vehicle is in
service when it has a nurse (RN), a paramedic (Medic) and a pilot (rotor wing) or
an EMT (ground).

- An aircraft marked out of service always comes off the plan, whether or not a
  crew is still listed on it. A ground truck marked out of service comes off the
  plan only when it has no crew (a full crew can take a spare), which is the rule
  ``shortfall.find_shortfalls`` uses.
- Ground is a system target (3 day + 1 night, any base). A 4th day truck, or a
  second night truck, with a full crew counts as an **extra** vehicle: it is in
  service and raises that day above 100% of its plan. Extras never cover another
  day.
- OT is counted once per scheduled shift (an EMT pair sharing one cell is one
  shift, not two), from the OT mark on the schedule.
- The source database is snapshotted (SQLite backup API, read-only open) into a
  temp folder and only the copy is queried, so the live file is never written.

No Django. The schedule detail is read with plain ``sqlite3`` on the copy; the
weekly KPI series (``leadership_kpis``) use the shared metrics code on the same copy.
"""

from __future__ import annotations

import sqlite3
import tempfile
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from .leadership_kpis import load_weekly_kpis
from .leadership_ot import load_ot_spend
from .metrics import (
    BASE_DISPLAY_ORDER,
    CURRENT_DEFINITIONS_FROM_WEEK,
    EXTRA_UNIT_CODES,
)
from .schedule_import import UNIT_MAP
from .shortfall import (
    GROUND_DAY_PER_DAY,
    GROUND_NIGHT_PER_DAY,
    REASON_LABELS,
    find_shortfalls,
)

SYSTEM = "System"  # ground is a system target, so it carries no base
THRESHOLD_METRICS = ("Staffing Rate", "System RW Coverage %", "System GR Coverage %")

_RW_UNITS = [
    (u, base, dn)
    for u, (base, svc, dn) in UNIT_MAP.items()
    if svc == "RW" and u not in EXTRA_UNIT_CODES
]
_GR_UNITS = {
    dn: [
        u
        for u, (_b, svc, d) in UNIT_MAP.items()
        if svc == "GR" and d == dn and u not in EXTRA_UNIT_CODES
    ]
    for dn in ("D", "N")
}
_GR_EXTRA_UNITS = {
    dn: [
        u
        for u, (_b, svc, d) in UNIT_MAP.items()
        if svc == "GR" and d == dn and u in EXTRA_UNIT_CODES
    ]
    for dn in ("D", "N")
}
_GR_SLOTS = {"D": GROUND_DAY_PER_DAY, "N": GROUND_NIGHT_PER_DAY}


def _complete(service: str, roles: set[str]) -> bool:
    operator = "PIC" if service == "RW" else "EMT"
    return {"RN", "Medic"} <= roles and operator in roles


def compute_day(day: date, roles_map, outages) -> dict:
    """One day's plan and vehicles in service, by shift, base and seat."""
    oos: list[dict] = []
    rw: dict[str, dict[str, list[int]]] = {}
    for unit, base, dn in _RW_UNITS:
        roles = roles_map.get((day, unit), set())
        done = _complete("RW", roles)
        cell = rw.setdefault(base, {"D": [0, 0], "N": [0, 0]})[dn]
        if (day, unit) in outages:
            oos.append({"u": unit, "b": base, "t": "RW", "s": dn, "c": done})
            continue  # no spare aircraft: always off the plan
        cell[0] += 1
        cell[1] += int(done)

    gr: dict[str, list[int]] = {}
    extra = {"D": 0, "N": 0}
    for dn in ("D", "N"):
        in_service = 0
        unavailable = 0
        for unit in _GR_UNITS[dn]:
            done = _complete("GR", roles_map.get((day, unit), set()))
            marked = (day, unit) in outages
            if marked:
                base = UNIT_MAP[unit][0]
                oos.append({"u": unit, "b": base, "t": "GR", "s": dn, "c": done})
            if done:
                in_service += 1
            elif marked:
                unavailable += 1
        plan = min(_GR_SLOTS[dn], len(_GR_UNITS[dn]) - unavailable)
        spare_units = sum(
            1
            for unit in _GR_EXTRA_UNITS[dn]
            if _complete("GR", roles_map.get((day, unit), set()))
            and (day, unit) not in outages
        )
        in_service += spare_units
        gr[dn] = [plan, in_service]
        extra[dn] = max(0, in_service - plan)

    totals = {}
    for dn in ("D", "N"):
        plan = sum(c[dn][0] for c in rw.values()) + gr[dn][0]
        ins = sum(c[dn][1] for c in rw.values()) + gr[dn][1]
        totals[dn] = [plan, ins]

    found = find_shortfalls(roles_map, [day], outages)
    short = []
    for s in found.shortfalls:
        seats = [REASON_LABELS[r] for r in s.missing_crew]
        if s.operator_missing:
            seats.append(REASON_LABELS[s.operator])
        short.append(
            {
                "b": s.base if s.service_type == "RW" else SYSTEM,
                "t": s.service_type,
                "s": s.day_night,
                "m": seats,
            }
        )
    return {
        "d": day.isoformat(),
        "D": totals["D"],
        "N": totals["N"],
        "x": [extra["D"], extra["N"]],
        "rw": rw,
        "gr": gr,
        "oos": oos,
        "short": short,
    }


def summarize_weeks(payload: dict, week_starts: list[str]) -> dict | None:
    """Day-by-day totals for the given weeks, or None when none has schedule detail.

    ``weeks`` maps each week with detail to its plan, in-service, extra and
    added-after-import counts, so a report can show them beside its own rows.
    """
    wanted = set(week_starts)
    rows = [w for w in payload["weeks"] if w["w"] in wanted]
    if not rows:
        return None
    return {
        "weeks": {w["w"]: w for w in rows},
        "plan": sum(w["plan"] for w in rows),
        "ins": sum(w["ins"] for w in rows),
        "extra": sum(w["extra"] for w in rows),
        "n_weeks": len(rows),
    }


def _week_days(week_start: str) -> list[date]:
    start = date.fromisoformat(week_start)
    return [start + timedelta(days=i) for i in range(7)]


def load_dashboard_data(
    db_path: str | Path, from_week: str = CURRENT_DEFINITIONS_FROM_WEEK
) -> dict:
    """Read the schedule detail for weeks on or after ``from_week`` into one dict."""
    source = Path(db_path)
    if not source.is_file():
        raise FileNotFoundError(f"Database not found: {source}")
    snapshot_time = datetime.fromtimestamp(source.stat().st_mtime)
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "staffing_copy.db"
        # SQLite's backup API takes a consistent snapshot even while the app is
        # writing, which a plain file copy does not.
        src = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
        con = sqlite3.connect(str(copy))
        try:
            src.backup(con)
            payload = _load(con, from_week, snapshot_time)
        finally:
            con.close()
            src.close()
        # Weekly KPI series use the shared metrics code (SQLAlchemy) on the copy.
        payload["kpis"] = load_weekly_kpis(str(copy), from_week)
        # Role-level overtime dollars (money FY on pay dates); None before any import.
        payload["ot"] = load_ot_spend(str(copy))
        return payload


def _load(con: sqlite3.Connection, from_week: str, snapshot_time: datetime) -> dict:
    q = con.execute
    staffing = {
        w: (fd, fn)
        for w, fd, fn in q(
            "select week_start, filled_day, filled_night from weekly_staffing"
            " where week_start >= ? order by 1",
            (from_week,),
        )
    }
    weeks_with_rows = {
        w
        for (w,) in q(
            "select distinct week_start from weekly_ops_view_assignments"
            " where week_start >= ?",
            (from_week,),
        )
    }
    weeks = sorted(w for w in staffing if w in weeks_with_rows)

    roles_map: dict[tuple[date, str], set[str]] = defaultdict(set)
    for day_s, unit, role in q(
        "select day_date, unit_code, role from weekly_ops_view_assignments"
        " where is_staffed = 1 and week_start >= ?",
        (from_week,),
    ):
        roles_map[(date.fromisoformat(day_s), unit)].add(role)
    outages = {
        (date.fromisoformat(d), u): ""
        for d, u in q(
            "select day_date, unit_code from weekly_vehicle_outages"
            " where week_start >= ?",
            (from_week,),
        )
    }
    stored_rw_removed = {
        w: n
        for w, n in q(
            "select week_start, sum(rw_planned_removed) from weekly_base_coverage"
            " where week_start >= ? group by 1",
            (from_week,),
        )
    }

    # OT, once per scheduled shift: an EMT pair shares one cell.
    ot: dict[str, dict[str, dict[str, int]]] = defaultdict(
        lambda: defaultdict(lambda: {"D": 0, "N": 0})
    )
    seen: set[tuple] = set()
    for row_id, shift_date, base, dn, role, tab, cell in q(
        "select id, shift_date, base_name, day_night, role, source_tab, source_cell"
        " from weekly_person_shifts where event_type = 'ot' and is_manager_row = 0"
        " and included_in_aggregates = 1 and week_start >= ?",
        (from_week,),
    ):
        key = (shift_date, role, tab, cell) if cell else ("row", row_id)
        if key in seen:
            continue
        seen.add(key)
        if dn in ("D", "N"):
            ot[shift_date][base or "Other"][dn] += 1

    days: list[dict] = []
    week_rows: list[dict] = []
    for w in weeks:
        w_days = [compute_day(d, roles_map, outages) for d in _week_days(w)]
        for rec in w_days:
            rec["w"] = w
            rec["ot"] = {b: dict(v) for b, v in ot.get(rec["d"], {}).items()}
        days.extend(w_days)
        plan_rw = sum(c[dn][0] for r in w_days for c in r["rw"].values() for dn in "DN")
        ins_rw = sum(c[dn][1] for r in w_days for c in r["rw"].values() for dn in "DN")
        plan_gr = sum(r["gr"][dn][0] for r in w_days for dn in "DN")
        ins_gr = sum(r["gr"][dn][1] for r in w_days for dn in "DN")
        spare = sum(r["x"][0] + r["x"][1] for r in w_days)
        plan = plan_rw + plan_gr
        # What the schedule alone supports, capped at the weekly plan the way the
        # stored weekly figures are, to size what was added after the import.
        schedule_only = min(ins_rw, plan_rw) + min(ins_gr - spare, plan_gr)
        fd, fn = staffing[w]
        marks = sum(1 for r in w_days for o in r["oos"] if o["t"] == "RW")
        week_rows.append(
            {
                "w": w,
                "plan": plan,
                "ins": ins_rw + ins_gr,
                "extra": spare,
                "stored": fd + fn,
                "added": max(0, fd + fn - schedule_only),
                "aircraft_marks": marks,
                "stored_removed": int(stored_rw_removed.get(w, 0) or 0),
            }
        )

    thresholds = {}
    for name, green_min, yellow_min in q(
        "select metric_name, green_min, yellow_min from kpi_thresholds"
        f" where metric_name in ({','.join('?' * len(THRESHOLD_METRICS))})",
        THRESHOLD_METRICS,
    ):
        thresholds[name] = {"green": green_min, "yellow": yellow_min}

    all_weeks = sorted(staffing)
    missing: list[str] = []
    if all_weeks:
        cur = date.fromisoformat(all_weeks[0])
        last = date.fromisoformat(all_weeks[-1])
        while cur <= last:
            if cur.isoformat() not in staffing:
                missing.append(cur.isoformat())
            cur += timedelta(days=7)
    return {
        "days": days,
        "weeks": week_rows,
        "bases": list(BASE_DISPLAY_ORDER),
        "thresholds": thresholds,
        "notes": {
            "from_week": from_week,
            "snapshot": snapshot_time.strftime("%Y-%m-%d %H:%M"),
            "missing_weeks": missing,
            "no_detail_weeks": sorted(set(staffing) - weeks_with_rows),
            "plan_mismatch": [
                {
                    "w": r["w"],
                    "marked": r["aircraft_marks"],
                    "stored": r["stored_removed"],
                }
                for r in week_rows
                if r["aircraft_marks"] != r["stored_removed"]
            ],
        },
    }
