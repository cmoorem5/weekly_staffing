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
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from staffing_tool.models import TrainingGroup, WeeklyPersonShift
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


def clean_group_name(name: str) -> str:
    """Trim and collapse spaces; at most 64 characters."""
    return " ".join((name or "").split())[:64]


def load_training_groups(session: Session) -> dict[str, str]:
    """{CODE (upper case): group name} from Settings > Training groups."""
    try:
        rows = session.query(TrainingGroup.code, TrainingGroup.group_name).all()
    except SQLAlchemyError:  # a database from before the table existed
        session.rollback()
        return {}
    return {
        str(code).strip().upper(): str(group).strip()
        for code, group in rows
        if code and group and str(group).strip()
    }


def group_codes(
    codes: dict[str, dict[str, int]], groups: dict[str, str]
) -> dict[str, dict[str, int]]:
    """Merge one week's ``{code: {role: n}}`` into group names.

    A code with no mapping keeps its own name, unless that name matches a group
    name in any case (PHASE V left blank beside PHV set to "Phase V"), in which
    case it joins that group.
    """
    canon = {name.upper(): name for name in groups.values()}
    out: dict[str, dict[str, int]] = {}
    for code, roles in codes.items():
        key = code.upper()
        name = groups.get(key) or canon.get(key, code)
        slot = out.setdefault(name, dict.fromkeys(ROLES, 0))
        for role, n in roles.items():
            slot[role] = slot.get(role, 0) + n
    return out


def training_codes_seen(session: Session) -> list[tuple[str, int]]:
    """Every training code on file with its total people-days, A to Z.

    Codes are shown as ungrouped (before Settings > Training groups applies).
    """
    weeks = [
        str(w) for (w,) in session.query(WeeklyPersonShift.week_start).distinct().all()
    ]
    totals: dict[str, int] = defaultdict(int)
    for codes in training_days_by_week(session, weeks).values():
        for code, roles in (codes or {}).items():
            totals[code] += sum(roles.values())
    return sorted(totals.items(), key=lambda kv: kv[0].upper())
