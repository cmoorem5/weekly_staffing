"""EDU days per week: paid class time (people teaching or attending a class).

Pure read of ``WeeklyPersonShift``; no Django. EDU is training, never leave, but
weeks imported before that fix stored EDU cells as AT leave, so the count goes
by the cell text rather than the stored event type and is right either way.
Counts people-days (one person on one date), RN, Medic and EMT; managers are
left out. A week with no person-level rows has no figure, never zero.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy.orm import Session

from staffing_tool.models import WeeklyPersonShift
from staffing_tool.schedule_import import _normalize_cell_value, is_education_value

ROLES = ("RN", "MEDIC", "EMT")
ROLE_LABELS = {"RN": "RN", "MEDIC": "Medic", "EMT": "EMT"}


def edu_days_by_week(
    session: Session, week_starts: list[str]
) -> dict[str, dict[str, int] | None]:
    """{week: {role: days}} for weeks with person detail, None for weeks without."""
    if not week_starts:
        return {}
    has_detail = {
        str(w)
        for (w,) in session.query(WeeklyPersonShift.week_start)
        .filter(WeeklyPersonShift.week_start.in_(week_starts))
        .distinct()
        .all()
    }
    seen: dict[str, set[tuple[str, str, str]]] = defaultdict(set)
    rows = (
        session.query(
            WeeklyPersonShift.week_start,
            WeeklyPersonShift.role,
            WeeklyPersonShift.shift_date,
            WeeklyPersonShift.person_display,
            WeeklyPersonShift.raw_value,
        )
        .filter(WeeklyPersonShift.week_start.in_(week_starts))
        .filter(WeeklyPersonShift.is_manager_row == 0)
        .filter(WeeklyPersonShift.event_type.in_(("training", "leave", "skipped")))
        .filter(WeeklyPersonShift.raw_value.ilike("%EDU%"))
        .all()
    )
    for week, role, day, person, raw in rows:
        if role in ROLES and is_education_value(_normalize_cell_value(raw)):
            seen[str(week)].add((str(role), str(day), str(person)))
    out: dict[str, dict[str, int] | None] = {}
    for w in week_starts:
        if w not in has_detail:
            out[w] = None
            continue
        counts = dict.fromkeys(ROLES, 0)
        for role, _day, _person in seen.get(w, ()):
            counts[role] += 1
        out[w] = counts
    return out


def edu_text(counts: dict[str, int] | None) -> str:
    """'10 (RN 5, Medic 5)' or 'n/a' for a week with no person detail."""
    if counts is None:
        return "n/a"
    total = sum(counts.values())
    if not total:
        return "0"
    parts = ", ".join(f"{ROLE_LABELS[r]} {counts[r]}" for r in ROLES if counts[r])
    return f"{total} ({parts})"
