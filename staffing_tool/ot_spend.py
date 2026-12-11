"""Overtime spend: payroll-workbook parsing and budget math (pure, no Django).

Money fiscal year runs on **pay dates**: FY27 is every pay date from
Oct 1 2026 to Sep 30 2027, which is how the payroll workbook and its budget
tab count. That differs from the schedule-side FY (week 1 is the Sunday on or
before Sep 28), so a pay date's *work* period is derived separately and used
only to line dollars up against the weekly OT shift counts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import load_workbook

ROLES = ("RN", "MEDIC", "EMT")
ROLE_LABELS = {"RN": "Nurses", "MEDIC": "Paramedics", "EMT": "EMTs"}
_SHEET_ROLE = {"nurses": "RN", "paramedics": "MEDIC", "emts": "EMT"}

PAY_PERIOD_DAYS = 14
# Pay date is the Friday after the pay period ends on Saturday.
PAY_LAG_DAYS = 6
PAY_PERIODS_PER_YEAR = 26

# Budget status wording follows the report spec (never Green/Yellow/Red).
MONITOR_ABOVE = 1.00
ACTION_ABOVE = 1.10

SHEET_PER_PP = "Extra pay by PP"
SHEET_BUDGET = "Over(Under) Extra Shift$"
SHEET_PERSON = "Extra Shift $"


def fy_for_pay_date(d: date) -> int:
    """Money FY label (year the FY ends); the FY starts Oct 1."""
    return d.year + 1 if d.month >= 10 else d.year


def fy_bounds(fy: int) -> tuple[date, date]:
    return date(fy - 1, 10, 1), date(fy, 9, 30)


def work_period_for_pay_date(pay_date: date) -> tuple[date, date]:
    """Sunday..Saturday, 14 days, that the pay date pays for."""
    end = pay_date - timedelta(days=PAY_LAG_DAYS)
    return end - timedelta(days=PAY_PERIOD_DAYS - 1), end


def fy_pay_dates(fy: int, known_pay_date: date) -> list[date]:
    """Every biweekly pay date inside the money FY, on the grid through ``known_pay_date``."""
    start, end = fy_bounds(fy)
    offset = (known_pay_date - start).days % PAY_PERIOD_DAYS
    first = start + timedelta(days=offset)
    out: list[date] = []
    cur = first
    while cur <= end:
        out.append(cur)
        cur += timedelta(days=PAY_PERIOD_DAYS)
    return out


# --------------------------------------------------------------------- parsing


@dataclass
class OtWorkbook:
    pay_periods: dict[tuple[date, str], float] = field(default_factory=dict)
    budgets: dict[tuple[int, str], dict[str, float]] = field(default_factory=dict)
    person_fy: dict[tuple[int, str, str], float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def pay_dates(self) -> list[date]:
        return sorted({d for d, _ in self.pay_periods})


def _num(v) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def _as_date(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return None


def _role_from_header(v) -> str | None:
    return _SHEET_ROLE.get(str(v or "").strip().lower())


def _parse_per_pp(ws, out: OtWorkbook) -> None:
    """Header row: a role name, with its dollar column two to the right of it."""
    header_row = next(
        (r for r in range(1, 6) if any(_role_from_header(c.value) for c in ws[r])),
        None,
    )
    if header_row is None:
        out.warnings.append(f"{SHEET_PER_PP}: no role headings found.")
        return
    cols: dict[int, str] = {}
    for c in ws[header_row]:
        role = _role_from_header(c.value)
        if role:
            # The dollar column is the one headed "Extra Pay Total by PP" after the role.
            amt_col = c.column + 2
            cols[amt_col] = role
    for row in ws.iter_rows(min_row=header_row + 1):
        pay = _as_date(row[0].value) if row else None
        if pay is None:
            continue
        for amt_col, role in cols.items():
            amt = _num(ws.cell(row[0].row, amt_col).value)
            if amt is not None:
                out.pay_periods[(pay, role)] = round(amt, 2)


_FY_HEAD = re.compile(r"^FY\s*(\d{4})$", re.I)


def _parse_budget(ws, out: OtWorkbook) -> None:
    role_cols: dict[int, str] = {}
    for row in ws.iter_rows(min_row=1, max_row=4):
        for c in row:
            role = _role_from_header(c.value)
            if role:
                role_cols[c.column] = role
    if not role_cols:
        out.warnings.append(f"{SHEET_BUDGET}: no role headings found.")
        return
    fy: int | None = None
    for row in ws.iter_rows(min_row=3):
        label = str(row[1].value or "").strip() if len(row) > 1 else ""
        m = _FY_HEAD.match(label)
        if m:
            fy = int(m.group(1))
            continue
        if fy is None or not label:
            continue
        low = " ".join(label.lower().split())
        if "to date" in low or not low.startswith("budgeted"):
            continue
        if "bi-weekly" in low:
            key = "biweekly_amount"
        elif "annually" in low or low.endswith(f"fy {fy}"):
            key = "annual_amount"
        else:
            continue
        for col, role in role_cols.items():
            v = _num(ws.cell(row[0].row, col).value)
            if v is not None:
                out.budgets.setdefault((fy, role), {})[key] = round(v, 2)


def _parse_person(ws, out: OtWorkbook) -> None:
    fy_cols: dict[int, int] = {}
    for c in ws[2]:
        txt = str(c.value or "").strip()
        m2 = re.fullmatch(r"FY\s*(\d{2}|\d{4})", txt, re.I)
        if m2:
            n = int(m2.group(1))
            fy_cols[n if n > 99 else 2000 + n] = c.column
    if not fy_cols:
        out.warnings.append(f"{SHEET_PERSON}: no FY columns found.")
        return
    role: str | None = None
    for row in ws.iter_rows(min_row=3):
        a = row[0].value
        r = _role_from_header(a)
        if r:
            role = r
            continue
        name = str(a or "").strip()
        if not name or role is None:
            continue
        for fy, col in fy_cols.items():
            v = _num(ws.cell(row[0].row, col).value)
            if v:
                out.person_fy[(fy, role, name)] = round(v, 2)


def parse_ot_workbook(path: str | Path) -> OtWorkbook:
    wb = load_workbook(path, data_only=True, read_only=False)
    out = OtWorkbook()
    names = {n.strip().lower(): n for n in wb.sheetnames}
    if SHEET_PER_PP.lower() not in names:
        raise ValueError(
            f"This does not look like the overtime workbook: no '{SHEET_PER_PP}' tab."
        )
    _parse_per_pp(wb[names[SHEET_PER_PP.lower()]], out)
    if SHEET_BUDGET.lower() in names:
        _parse_budget(wb[names[SHEET_BUDGET.lower()]], out)
    else:
        out.warnings.append(f"No '{SHEET_BUDGET}' tab: budgets were not updated.")
    if SHEET_PERSON.lower() in names:
        _parse_person(wb[names[SHEET_PERSON.lower()]], out)
    else:
        out.warnings.append(
            f"No '{SHEET_PERSON}' tab: per-person detail was not updated."
        )
    return out


# ------------------------------------------------------------------------ math


@dataclass(frozen=True)
class BudgetStatus:
    budget_to_date: float | None
    actual_to_date: float
    over_under: float | None
    pct_of_budget: float | None
    annual_budget: float | None
    projected_year_end: float | None
    remaining_budget: float | None
    remaining_per_pay_date: float | None
    paid_count: int
    total_count: int
    label: str | None

    @property
    def under_by(self) -> float | None:
        return None if self.over_under is None else -self.over_under


def status_label(pct_of_budget: float | None) -> str | None:
    if pct_of_budget is None:
        return None
    if pct_of_budget <= MONITOR_ABOVE:
        return "On target"
    if pct_of_budget <= ACTION_ABOVE:
        return "Monitor"
    return "Action needed"


def budget_status(
    *,
    actual_to_date: float,
    biweekly: float | None,
    annual: float | None,
    paid_count: int,
    total_count: int,
) -> BudgetStatus:
    if biweekly is None and annual is not None and total_count:
        biweekly = annual / total_count
    if annual is None and biweekly is not None:
        annual = biweekly * total_count
    budget_to_date = biweekly * paid_count if biweekly is not None else None
    over_under = actual_to_date - budget_to_date if budget_to_date is not None else None
    pct = actual_to_date / budget_to_date if budget_to_date else None
    projected = actual_to_date / paid_count * total_count if paid_count else None
    remaining = annual - actual_to_date if annual is not None else None
    left = total_count - paid_count
    per_left = remaining / left if remaining is not None and left > 0 else None
    return BudgetStatus(
        budget_to_date=budget_to_date,
        actual_to_date=actual_to_date,
        over_under=over_under,
        pct_of_budget=pct,
        annual_budget=annual,
        projected_year_end=projected,
        remaining_budget=remaining,
        remaining_per_pay_date=per_left,
        paid_count=paid_count,
        total_count=total_count,
        label=status_label(pct),
    )


def trend_direction(values: list[float], window: int = 3) -> tuple[str, float | None]:
    """Compare the latest ``window`` pay dates with the ``window`` before them.

    Returns (``up`` | ``down`` | ``flat`` | ``n/a``, percent change). Flat is
    within 3%.
    """
    if len(values) < window * 2:
        return "n/a", None
    recent = sum(values[-window:]) / window
    prior = sum(values[-2 * window : -window]) / window
    if prior <= 0:
        return "n/a", None
    change = recent / prior - 1
    if abs(change) < 0.03:
        return "flat", change
    return ("up" if change > 0 else "down"), change
