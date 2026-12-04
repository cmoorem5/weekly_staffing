"""Training people-days per week, by code and role (all training, not only EDU).

Pure read of ``WeeklyPersonShift``; no Django. A training cell is any cell the
import classified as training (``SIM``, ``SM (LIVE)``, ``CCT``, admin-added
codes from Settings, ``EDU`` and so on). Counts people-days: one person on one
date under one code. RN, Medic and EMT; managers are left out. EDU cells are
grouped under ``EDU`` whatever their qualifier, and are found by the cell text
as well as the stored event type, so weeks imported before EDU became training
(still stored as AT leave) count correctly. A week with no person-level rows
has no figure (None), never zero. A training row with no cell text is
counted under ``Unspecified`` so totals still reconcile.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import or_
from sqlalchemy.orm import Session

from staffing_tool.models import WeeklyPersonShift
from staffing_tool.schedule_import import _normalize_cell_value, is_education_value

ROLES = ("RN", "MEDIC", "EMT")


def training_days_by_week(
    session: Session, week_starts: list[str]
) -> dict[str, dict[str, dict[str, int]] | None]:
    """{week: {code: {role: people_days}}} for weeks with person detail, else None."""
    if not week_starts:
        return {}
    has_detail = {
        str(w)
        for (w,) in session.query(WeeklyPersonShift.week_start)
        .filter(WeeklyPersonShift.week_start.in_(week_starts))
        .distinct()
        .all()
    }
    rows = (
        session.query(
            WeeklyPersonShift.week_start,
            WeeklyPersonShift.role,
            WeeklyPersonShift.shift_date,
            WeeklyPersonShift.person_display,
            WeeklyPersonShift.raw_value,
            WeeklyPersonShift.event_type,
        )
        .filter(WeeklyPersonShift.week_start.in_(week_starts))
        .filter(WeeklyPersonShift.is_manager_row == 0)
        .filter(
            or_(
                WeeklyPersonShift.event_type == "training",
                WeeklyPersonShift.raw_value.ilike("%EDU%"),
            )
        )
        .all()
    )
    seen: dict[str, set[tuple[str, str, str, str]]] = defaultdict(set)
    for week, role, day, person, raw, event in rows:
        if role not in ROLES:
            continue
        text = _normalize_cell_value(raw)
        if is_education_value(text):
            if event not in ("training", "leave", "skipped"):
                continue
            code = "EDU"
        elif event == "training":
            code = text or "Unspecified"
        else:
            continue
        seen[str(week)].add((code, str(role), str(day), str(person)))
    out: dict[str, dict[str, dict[str, int]] | None] = {}
    for w in week_starts:
        if w not in has_detail:
            out[w] = None
            continue
        codes: dict[str, dict[str, int]] = {}
        for code, role, _day, _person in seen.get(w, ()):
            codes.setdefault(code, dict.fromkeys(ROLES, 0))[role] += 1
        out[w] = codes
    return out
