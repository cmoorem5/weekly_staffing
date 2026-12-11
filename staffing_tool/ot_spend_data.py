"""Overtime spend: storage and the numbers behind the page (SQLAlchemy, no Django)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.orm import Session

from .metrics import role_ot_totals
from .models import OtBudget, OtPayPeriod, OtPersonFy, WeeklyStaffing
from .ot_spend import (
    ROLES,
    BudgetStatus,
    OtWorkbook,
    budget_status,
    fy_bounds,
    fy_for_pay_date,
    fy_pay_dates,
    trend_direction,
    work_period_for_pay_date,
)
from .timeutil import utc_now_iso


@dataclass
class ImportResult:
    pay_dates: int
    pay_rows: int
    budget_rows: int
    person_rows: int
    person_fys: list[int]


def apply_workbook(session: Session, wb: OtWorkbook) -> ImportResult:
    """Upsert the parsed workbook. Re-importing the same file changes nothing."""
    now = utc_now_iso()
    for (pay, role), amount in wb.pay_periods.items():
        row = (
            session.query(OtPayPeriod)
            .filter_by(pay_date=pay.isoformat(), role=role)
            .one_or_none()
        )
        if row is None:
            session.add(
                OtPayPeriod(
                    pay_date=pay.isoformat(),
                    role=role,
                    total_amount=amount,
                    updated_at=now,
                )
            )
        else:
            row.total_amount = amount
            row.updated_at = now
    for (fy, role), vals in wb.budgets.items():
        set_budget(
            session,
            fy,
            role,
            annual=vals.get("annual_amount"),
            biweekly=vals.get("biweekly_amount"),
            keep_missing=True,
        )
    person_fys = sorted({fy for fy, _r, _n in wb.person_fy})
    for fy in person_fys:
        session.query(OtPersonFy).filter(OtPersonFy.fy == fy).delete()
    for (fy, role, name), amount in wb.person_fy.items():
        session.add(OtPersonFy(fy=fy, role=role, person=name, amount=amount))
    session.flush()
    return ImportResult(
        pay_dates=len(wb.pay_dates),
        pay_rows=len(wb.pay_periods),
        budget_rows=len(wb.budgets),
        person_rows=len(wb.person_fy),
        person_fys=person_fys,
    )


def set_budget(
    session: Session,
    fy: int,
    role: str,
    *,
    annual: float | None,
    biweekly: float | None,
    keep_missing: bool = False,
) -> None:
    """Create or update one budget row. ``keep_missing`` leaves a blank field as stored."""
    row = session.query(OtBudget).filter_by(fy=fy, role=role).one_or_none()
    if row is None:
        row = OtBudget(fy=fy, role=role)
        session.add(row)
    if annual is not None or not keep_missing:
        row.annual_amount = annual
    if biweekly is not None or not keep_missing:
        row.biweekly_amount = biweekly
    row.updated_at = utc_now_iso()


def known_fys(session: Session) -> list[int]:
    fys = {
        fy_for_pay_date(date.fromisoformat(d))
        for (d,) in session.query(OtPayPeriod.pay_date).distinct()
    }
    return sorted(fys)


@dataclass
class RolePeriod:
    total: float
    ot_shifts: int | None
    per_shift: float | None


@dataclass
class PayDateRow:
    pay_date: date
    work_start: date
    work_end: date
    roles: dict[str, RolePeriod]
    total: float


def _ot_shifts_for_work_period(
    weeks: dict[str, WeeklyStaffing], work_start: date
) -> dict[str, int] | None:
    """OT shifts by role over the two Sunday weeks a pay date covers, or None if either is missing."""
    rows = [
        weeks.get(work_start.isoformat()),
        weeks.get((work_start + timedelta(days=7)).isoformat()),
    ]
    if any(r is None for r in rows):
        return None
    out = dict.fromkeys(ROLES, 0)
    for r in rows:
        for role, n in role_ot_totals(r).items():  # type: ignore[arg-type]
            out[role] += n
    return out


@dataclass
class RoleSummary:
    role: str
    basis: str
    actual: float
    status: BudgetStatus
    total_ot_to_date: float
    extra_shift_to_date: float | None
    trend: str
    trend_change: float | None
    last_amount: float | None
    prior_amount: float | None
    has_budget: bool


@dataclass
class FyView:
    fy: int
    pay_rows: list[PayDateRow]
    summaries: dict[str, RoleSummary]
    paid_count: int
    total_count: int
    history: list[dict]
    latest_pay_date: date | None
    basis_requested: str


def load_fy_view(session: Session, fy: int, basis: str = "extra") -> FyView:
    start, end = fy_bounds(fy)
    pp = (
        session.query(OtPayPeriod)
        .filter(
            OtPayPeriod.pay_date >= start.isoformat(),
            OtPayPeriod.pay_date <= end.isoformat(),
        )
        .all()
    )
    by_date: dict[date, dict[str, float]] = defaultdict(dict)
    for r in pp:
        by_date[date.fromisoformat(str(r.pay_date))][str(r.role)] = float(
            r.total_amount or 0
        )
    dates = sorted(by_date)

    wk_lo = work_period_for_pay_date(dates[0])[0].isoformat() if dates else "9999-01-01"
    weeks = {
        str(w.week_start): w
        for w in session.query(WeeklyStaffing)
        .filter(WeeklyStaffing.week_start >= wk_lo)
        .all()
    }

    pay_rows: list[PayDateRow] = []
    for d in dates:
        ws, we = work_period_for_pay_date(d)
        shifts = _ot_shifts_for_work_period(weeks, ws)
        roles: dict[str, RolePeriod] = {}
        for role in ROLES:
            amt = by_date[d].get(role, 0.0)
            n = shifts[role] if shifts else None
            roles[role] = RolePeriod(
                total=amt,
                ot_shifts=n,
                per_shift=(amt / n) if n else None,
            )
        pay_rows.append(
            PayDateRow(d, ws, we, roles, sum(r.total for r in roles.values()))
        )

    paid_count = len(dates)
    total_count = len(fy_pay_dates(fy, dates[-1])) if dates else 26

    budgets = {
        str(b.role): b for b in session.query(OtBudget).filter(OtBudget.fy == fy).all()
    }
    person_totals: dict[str, float] = defaultdict(float)
    for role, amt in (
        session.query(OtPersonFy.role, OtPersonFy.amount)
        .filter(OtPersonFy.fy == fy)
        .all()
    ):
        person_totals[str(role)] += float(amt or 0)

    summaries: dict[str, RoleSummary] = {}
    for role in ROLES:
        total_ot = sum(by_date[d].get(role, 0.0) for d in dates)
        extra = person_totals.get(role) if role in person_totals else None
        use_extra = basis != "total" and extra is not None
        actual = extra if use_extra and extra is not None else total_ot
        b = budgets.get(role)
        series = [by_date[d].get(role, 0.0) for d in dates]
        direction, change = trend_direction(series)
        summaries[role] = RoleSummary(
            role=role,
            basis="extra" if use_extra else "total",
            actual=actual,
            status=budget_status(
                actual_to_date=actual,
                biweekly=b.biweekly_amount if b else None,
                annual=b.annual_amount if b else None,
                paid_count=paid_count,
                total_count=total_count,
            ),
            total_ot_to_date=total_ot,
            extra_shift_to_date=extra,
            trend=direction,
            trend_change=change,
            last_amount=series[-1] if series else None,
            prior_amount=series[-2] if len(series) > 1 else None,
            has_budget=bool(b and (b.annual_amount or b.biweekly_amount)),
        )

    return FyView(
        fy=fy,
        pay_rows=pay_rows,
        summaries=summaries,
        paid_count=paid_count,
        total_count=total_count,
        history=load_history(session, fy),
        latest_pay_date=dates[-1] if dates else None,
        basis_requested=basis,
    )


def load_history(session: Session, current_fy: int, years: int = 4) -> list[dict]:
    """Extra-shift dollars and budget per FY per role, newest ``years`` FYs through ``current_fy``."""
    fys = list(range(current_fy - years + 1, current_fy + 1))
    totals: dict[tuple[int, str], float] = defaultdict(float)
    for fy, role, amt in (
        session.query(OtPersonFy.fy, OtPersonFy.role, OtPersonFy.amount)
        .filter(OtPersonFy.fy.in_(fys))
        .all()
    ):
        totals[(int(fy), str(role))] += float(amt or 0)
    budgets = {
        (int(b.fy), str(b.role)): b
        for b in session.query(OtBudget).filter(OtBudget.fy.in_(fys)).all()
    }
    out = []
    for fy in fys:
        row: dict = {"fy": fy, "roles": {}}
        for role in ROLES:
            b = budgets.get((fy, role))
            row["roles"][role] = {
                "extra_shift": totals.get((fy, role)),
                "budget": b.annual_amount if b else None,
            }
        out.append(row)
    return out


def person_rows(session: Session, fy: int) -> list[dict]:
    """Staff-only: extra-shift dollars per person for ``fy``, largest first."""
    rows = (
        session.query(OtPersonFy)
        .filter(OtPersonFy.fy == fy, OtPersonFy.amount > 0)
        .order_by(OtPersonFy.amount.desc())
        .all()
    )
    return [
        {"person": r.person, "role": r.role, "amount": float(r.amount)} for r in rows
    ]
