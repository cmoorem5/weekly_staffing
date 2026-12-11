"""
SQLAlchemy ORM models for staffing.db (system of record).
"""

from sqlalchemy import (
    Column,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


class BaseConfig(Base):
    """Per-base RW/GR total unit-days per week (denominators)."""

    __tablename__ = "base_config"

    base_name = Column(String(64), primary_key=True)
    rw_total_unit_days = Column(Integer, nullable=False, default=0)
    gr_total_unit_days = Column(Integer, nullable=False, default=0)
    updated_at = Column(String(32), nullable=True)

    def __repr__(self) -> str:
        return f"BaseConfig(base_name={self.base_name!r}, rw={self.rw_total_unit_days}, gr={self.gr_total_unit_days})"


class KpiThreshold(Base):
    """Effective thresholds for RAG evaluation. Supports higher-is-better and lower-is-better."""

    __tablename__ = "kpi_thresholds"

    metric_name = Column(String(128), primary_key=True)
    green_min = Column(Float, nullable=True)
    green_max = Column(Float, nullable=True)
    yellow_min = Column(Float, nullable=True)
    yellow_max = Column(Float, nullable=True)
    red_min = Column(Float, nullable=True)
    red_max = Column(Float, nullable=True)
    higher_is_better = Column(
        Integer, nullable=False, default=1
    )  # 1 = higher is better, 0 = lower

    def __repr__(self) -> str:
        return f"KpiThreshold(metric_name={self.metric_name!r})"


class ManagerRosterLastName(Base):
    """Last names that identify manager rows on the schedule (cols A–B tokens)."""

    __tablename__ = "manager_roster_last_name"

    id = Column(Integer, primary_key=True, autoincrement=True)
    last_name = Column(String(128), nullable=False, unique=True)

    def __repr__(self) -> str:
        return f"ManagerRosterLastName(last_name={self.last_name!r})"


class TrainingCode(Base):
    """Admin-added training/education codes (Settings > Training codes).

    Additive on top of the built-in SKIP_TRAINING_VALUES in schedule_cells.py --
    lets new class names (e.g. a code we haven't seen before) be recognized
    as training without a code change.
    """

    __tablename__ = "training_code"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(64), nullable=False, unique=True)
    created_at = Column(String(32), nullable=True)

    def __repr__(self) -> str:
        return f"TrainingCode(code={self.code!r})"


class TrainingGroup(Base):
    """Reporting group for a training code (Settings > Training groups).

    Spelling variants of one class (AUDIO, AUDIO TEST) map to one group name so
    reports count them together. Display only: it never changes how a cell is
    classified on import.
    """

    __tablename__ = "training_group"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(64), nullable=False, unique=True)  # upper-case cell text
    group_name = Column(String(64), nullable=False)

    def __repr__(self) -> str:
        return f"TrainingGroup(code={self.code!r}, group_name={self.group_name!r})"


STAFF_ROSTER_ROLES: tuple[str, ...] = ("RN", "MEDIC", "EMT")


class StaffRosterEntry(Base):
    """Controlled roster for RN, Medic, and EMT schedule import and ops reports."""

    __tablename__ = "staff_roster_entry"
    __table_args__ = (
        UniqueConstraint(
            "role",
            "last_name",
            "first_name",
            name="uq_staff_roster_role_name",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    last_name = Column(String(128), nullable=False)
    first_name = Column(String(128), nullable=False, default="")
    role = Column(String(16), nullable=False)
    active = Column(Integer, nullable=False, default=1)
    created_at = Column(String(32), nullable=True)
    notes = Column(Text, nullable=True)
    # ISO date (YYYY-MM-DD); drives years of service for the shift-mix report.
    hire_date = Column(String(10), nullable=True)

    def __repr__(self) -> str:
        return (
            f"StaffRosterEntry(role={self.role!r}, "
            f"last_name={self.last_name!r}, first_name={self.first_name!r})"
        )


class ScheduleImport(Base):
    """Audit row for each schedule workbook import (one per week_start)."""

    __tablename__ = "schedule_imports"

    id = Column(Integer, primary_key=True, autoincrement=True)
    week_start = Column(
        String(10),
        ForeignKey("weekly_staffing.week_start", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    source_filename = Column(String(512), nullable=False, default="")
    imported_at = Column(String(32), nullable=False)
    file_path = Column(String(1024), nullable=False, default="")
    file_hash = Column(String(64), nullable=False, default="")
    parser_version = Column(String(8), nullable=False, default="1")
    record_count = Column(Integer, nullable=False, default=0)
    issue_count = Column(Integer, nullable=False, default=0)
    person_event_count = Column(Integer, nullable=False, default=0)
    raw_cell_count = Column(Integer, nullable=False, default=0)


class WeeklyPersonShift(Base):
    """Per-person shift row from schedule import (staffed, leave, OT, or skipped)."""

    __tablename__ = "weekly_person_shifts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    week_start = Column(
        String(10),
        ForeignKey("weekly_staffing.week_start", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    schedule_import_id = Column(
        Integer,
        ForeignKey("schedule_imports.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    person_display = Column(String(256), nullable=False, default="", index=True)
    staff_member_id = Column(
        Integer,
        ForeignKey("staff_roster_entry.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    shift_date = Column(String(10), nullable=False, index=True)
    role = Column(String(16), nullable=False)
    event_type = Column(String(16), nullable=False)  # staffed, leave, ot, skipped
    base_name = Column(String(64), nullable=False, default="")
    service_type = Column(String(8), nullable=False, default="")
    day_night = Column(String(1), nullable=False, default="")
    unit_code = Column(String(32), nullable=False, default="")
    leave_type = Column(String(32), nullable=True)
    overtime = Column(Integer, nullable=False, default=0)
    raw_value = Column(String(64), nullable=False, default="")
    source_tab = Column(String(128), nullable=False, default="")
    source_cell = Column(String(16), nullable=False, default="")
    excel_row = Column(Integer, nullable=False, default=0)
    excel_col = Column(Integer, nullable=False, default=0)
    is_manager_row = Column(Integer, nullable=False, default=0)
    included_in_aggregates = Column(Integer, nullable=False, default=1)
    skip_reason = Column(String(32), nullable=True)


class ScheduleRawCell(Base):
    """Optional raw grid archive for schedule replay (sheet, row, col, value)."""

    __tablename__ = "schedule_raw_cells"
    __table_args__ = (
        UniqueConstraint(
            "week_start",
            "sheet_name",
            "row_idx",
            "col_idx",
            name="uq_schedule_raw_cell",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    week_start = Column(
        String(10),
        ForeignKey("weekly_staffing.week_start", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sheet_name = Column(String(128), nullable=False)
    row_idx = Column(Integer, nullable=False)
    col_idx = Column(Integer, nullable=False)
    value_text = Column(String(512), nullable=False, default="")


class WeeklyOpsViewDay(Base):
    """OPS View staffed unit-days per calendar day and base."""

    __tablename__ = "weekly_ops_view_days"

    week_start = Column(
        String(10),
        ForeignKey("weekly_staffing.week_start", ondelete="CASCADE"),
        primary_key=True,
    )
    day_date = Column(String(10), primary_key=True)
    base_name = Column(String(64), primary_key=True)
    rw_count = Column(Integer, nullable=False, default=0)
    gr_count = Column(Integer, nullable=False, default=0)


class WeeklyOpsViewAssignment(Base):
    """OPS View name-level cell: one staffed or open slot per unit/role/day."""

    __tablename__ = "weekly_ops_view_assignments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    week_start = Column(
        String(10),
        ForeignKey("weekly_staffing.week_start", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    day_date = Column(String(10), nullable=False, index=True)
    unit_code = Column(String(32), nullable=False)
    role = Column(String(16), nullable=False)
    excel_row = Column(Integer, nullable=False, default=0)
    person_display = Column(String(256), nullable=False, default="")
    raw_value = Column(String(128), nullable=False, default="")
    is_staffed = Column(Integer, nullable=False, default=0)


class WeeklyVehicleOutage(Base):
    """A vehicle (aircraft or truck) out of service for one day.

    Entered by hand after a schedule import. Not a staffing problem, so the
    shortfall report lists it separately and never counts it against staffing.
    Not cleared by a schedule re-import (the import only replaces parsed detail).
    """

    __tablename__ = "weekly_vehicle_outages"
    __table_args__ = (
        UniqueConstraint("day_date", "unit_code", name="uq_vehicle_outage_day_unit"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    week_start = Column(
        String(10),
        ForeignKey("weekly_staffing.week_start", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    day_date = Column(String(10), nullable=False, index=True)
    unit_code = Column(String(32), nullable=False)
    note = Column(String(200), nullable=True)
    created_at = Column(String(32), nullable=False, default="")


class UnitCodeMapping(Base):
    """Persisted raw unit cell text -> replacement (dashboard Apply, bulk backfill)."""

    __tablename__ = "unit_code_mappings"
    __table_args__ = (UniqueConstraint("raw_code", name="uq_unit_code_mapping_raw"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    raw_code = Column(String(64), nullable=False)
    maps_to = Column(String(64), nullable=False)
    source = Column(String(32), nullable=False, default="dashboard")
    created_at = Column(String(32), nullable=False)
    updated_at = Column(String(32), nullable=False)


class ScheduleParseIssue(Base):
    """Parser issues (unknown units, missing sheets) retained per import."""

    __tablename__ = "schedule_parse_issues"

    id = Column(Integer, primary_key=True, autoincrement=True)
    week_start = Column(
        String(10),
        ForeignKey("weekly_staffing.week_start", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sheet = Column(String(128), nullable=False, default="")
    cell = Column(String(32), nullable=False, default="")
    raw_value = Column(String(128), nullable=False, default="")
    issue_type = Column(String(32), nullable=False, default="")
    message = Column(Text, nullable=False, default="")


class WeeklyManagerShift(Base):
    """Manager schedule events from import: line shifts and AOC admin days."""

    __tablename__ = "weekly_manager_shifts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    week_start = Column(
        String(10),
        ForeignKey("weekly_staffing.week_start", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    person_display = Column(String(256), nullable=False, default="")
    role = Column(String(16), nullable=False)
    # Indexed: the manager shifts report filters every query on a shift_date
    # range, and again on event_type for the leave/AOC pay-period credits.
    shift_date = Column(String(10), nullable=False, index=True)
    # line_shift | aoc | leave
    event_type = Column(String(16), nullable=False, default="line_shift", index=True)
    base_name = Column(String(64), nullable=False)
    service_type = Column(String(8), nullable=False)
    day_night = Column(String(1), nullable=False)
    unit_code = Column(String(32), nullable=False, default="")
    overtime = Column(Integer, nullable=False, default=0)
    raw_value = Column(String(64), nullable=False, default="")
    source_tab = Column(String(128), nullable=False, default="")
    source_cell = Column(String(16), nullable=False, default="")
    # Set only when event_type == "leave" (AT/LT/SICK/LOA/JURY/BREV).
    leave_type = Column(String(32), nullable=True)


class ManagerRequirement(Base):
    """Per-manager override of the annual line-shift requirement.

    Absent a row here, a manager's requirement defaults to
    ``manager_shifts.MANAGER_MIN_SHIFTS_PER_FY`` (52) with no leave credit.

    ``annual_leave_credit_shifts`` is the manually entered reduction for that
    manager's leave/LT entitlement. It is manual on purpose: schedule workbooks
    do not carry manager leave reliably, and each manager's annual LT differs,
    so the imported ``event_type == "leave"`` rows are informational only and
    never adjust the target on their own.
    """

    __tablename__ = "manager_requirements"

    person_display = Column(String(256), primary_key=True)
    annual_shift_requirement = Column(Integer, nullable=False, default=52)
    annual_leave_credit_shifts = Column(Integer, nullable=False, default=0)
    leave_credit_note = Column(String(256), nullable=True)

    def __repr__(self) -> str:
        return (
            f"ManagerRequirement(person_display={self.person_display!r}, "
            f"annual_shift_requirement={self.annual_shift_requirement!r}, "
            f"annual_leave_credit_shifts={self.annual_leave_credit_shifts!r})"
        )


class WeeklyStaffing(Base):
    """Weekly staffing record (one row per week)."""

    __tablename__ = "weekly_staffing"

    # week_start represents the first day of the week (now Sunday, YYYY-MM-DD).
    week_start = Column(String(10), primary_key=True)
    day_target = Column(Integer, nullable=False, default=8)
    night_min = Column(Integer, nullable=False, default=4)
    filled_day = Column(Integer, nullable=False)
    filled_night = Column(Integer, nullable=False)

    # OT is tracked separately by role; ot_shifts stores the total for compatibility.
    ot_shifts = Column(Integer, nullable=False, default=0)
    ot_rn = Column(Integer, nullable=False, default=0)
    ot_medic = Column(Integer, nullable=False, default=0)
    ot_emt = Column(Integer, nullable=False, default=0)
    # Day / Night split by role (shift counts, not hours).
    ot_rn_day = Column(Integer, nullable=False, default=0)
    ot_rn_night = Column(Integer, nullable=False, default=0)
    ot_medic_day = Column(Integer, nullable=False, default=0)
    ot_medic_night = Column(Integer, nullable=False, default=0)
    ot_emt_day = Column(Integer, nullable=False, default=0)
    ot_emt_night = Column(Integer, nullable=False, default=0)

    leave_at = Column(Integer, nullable=False, default=0)
    leave_lt = Column(Integer, nullable=False, default=0)
    leave_sick = Column(Integer, nullable=False, default=0)
    leave_loa = Column(Integer, nullable=False, default=0)
    leave_jury = Column(Integer, nullable=False, default=0)
    leave_brev = Column(Integer, nullable=False, default=0)
    # leave_pfml is retained for legacy data but treated as part of LOA in practice.
    leave_pfml = Column(Integer, nullable=False, default=0)
    # Training/education shift count (EDU, CCT, Neo Sim, Clinical/PER, ...):
    # not staffing, not leave -- tracked separately, weekly total only.
    training_shifts = Column(Integer, nullable=False, default=0)

    overnights_below = Column(Integer, nullable=False, default=0)
    pilot_vacancies = Column(Integer, nullable=False, default=0)
    # Ground trucks planned for the week (3 day + 1 night a day = 28), less any
    # truck-days taken off the plan for "no vehicle" (week_targets). NULL = 28.
    gr_target_planned = Column(Integer, nullable=True)
    # Of the planned vehicle-days taken off this week's plan for "no vehicle"
    # (rotor wing ``rw_planned_removed`` plus ground below 28), how many were
    # night vehicles. The rest were day vehicles. Lets the day and night fill
    # rates use the same net plan the staffing rate does (week_targets).
    plan_removed_night = Column(Integer, nullable=False, default=0)
    # CEO report: manually entered unpartnered staff counts (not derived from schedule import).
    medic_unpartnered = Column(Integer, nullable=False, default=0)
    rn_unpartnered_staff = Column(Integer, nullable=False, default=0)
    unpartnered_note_medic = Column(String(200), nullable=True)
    unpartnered_note_rn = Column(String(200), nullable=True)
    notes = Column(Text, nullable=True)
    entered_by = Column(String(128), nullable=True)
    created_at = Column(String(32), nullable=True)
    updated_at = Column(String(32), nullable=True)

    base_coverages = relationship(
        "WeeklyBaseCoverage", back_populates="week", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"WeeklyStaffing(week_start={self.week_start!r}, filled_day={self.filled_day}, filled_night={self.filled_night})"


class WeeklyBaseCoverage(Base):
    """Per-week, per-base staffed RW/GR unit-days."""

    __tablename__ = "weekly_base_coverage"

    week_start = Column(
        String(10),
        ForeignKey("weekly_staffing.week_start", ondelete="CASCADE"),
        primary_key=True,
    )
    base_name = Column(
        String(64), ForeignKey("base_config.base_name"), primary_key=True
    )
    rw_staffed_unit_days = Column(Integer, nullable=False, default=0)
    gr_staffed_unit_days = Column(Integer, nullable=False, default=0)
    # Day/night split (optional; when all zero, report uses totals as RW/D and GR/D only)
    rw_staffed_day = Column(Integer, nullable=False, default=0)
    rw_staffed_night = Column(Integer, nullable=False, default=0)
    gr_staffed_day = Column(Integer, nullable=False, default=0)
    gr_staffed_night = Column(Integer, nullable=False, default=0)
    # Planned RW unit-days taken off this base's plan because the aircraft was
    # out of service with no crew on shift ("no vehicle": not a staffing problem).
    rw_planned_removed = Column(Integer, nullable=False, default=0)

    week = relationship("WeeklyStaffing", back_populates="base_coverages")

    def __repr__(self) -> str:
        return f"WeeklyBaseCoverage(week_start={self.week_start!r}, base={self.base_name!r}, rw={self.rw_staffed_unit_days}, gr={self.gr_staffed_unit_days})"


class WeeklyDailyDetail(Base):
    """Per-day staffing summary for weekly PDF/HTML daily detail table."""

    __tablename__ = "weekly_daily_detail"

    week_start = Column(
        String(10),
        ForeignKey("weekly_staffing.week_start", ondelete="CASCADE"),
        primary_key=True,
    )
    day_date = Column(String(10), primary_key=True)  # YYYY-MM-DD (Sunday–Saturday)
    filled = Column(Integer, nullable=False, default=0)
    rw = Column(Integer, nullable=False, default=0)
    gr = Column(Integer, nullable=False, default=0)
    exceptions = Column(Integer, nullable=False, default=0)

    def __repr__(self) -> str:
        return (
            f"WeeklyDailyDetail(week={self.week_start!r}, day={self.day_date!r}, "
            f"filled={self.filled}, rw={self.rw}, gr={self.gr}, exc={self.exceptions})"
        )


class WeeklyLeaveDetail(Base):
    """Per-week, per-role, per-leave-type: count for absence grid (columns = leave types, rows = RN, Medic, EMT, Pilot)."""

    __tablename__ = "weekly_leave_detail"

    week_start = Column(
        String(10),
        ForeignKey("weekly_staffing.week_start", ondelete="CASCADE"),
        primary_key=True,
    )
    role = Column(String(16), primary_key=True)  # RN, Medic, EMT, Pilot
    leave_type = Column(
        String(16), primary_key=True
    )  # AT, LT-D, LT-N, SICK, LOA, JURY, etc.
    count = Column(Integer, nullable=False, default=0)

    def __repr__(self) -> str:
        return f"WeeklyLeaveDetail(week={self.week_start!r}, role={self.role!r}, {self.leave_type!r}={self.count})"


class VehicleSlot(Base):
    """One row in the CEO position grid: vehicle/shift and which positions (RN, Medic, Pilot, EMT) it has."""

    __tablename__ = "vehicle_slots"

    vehicle_id = Column(String(32), primary_key=True)  # e.g. BR-D, BG-N
    base_name = Column(String(64), nullable=False)
    shift_label = Column(String(32), nullable=False)  # e.g. 7a-7p, 7p-7a
    vehicle_type = Column(String(16), nullable=False)  # RW, GR, or combined
    has_rn = Column(Integer, nullable=False, default=1)
    has_medic = Column(Integer, nullable=False, default=1)
    has_pilot = Column(Integer, nullable=False, default=0)
    has_emt = Column(Integer, nullable=False, default=0)

    def __repr__(self) -> str:
        return f"VehicleSlot(vehicle_id={self.vehicle_id!r}, base={self.base_name!r})"


class WeeklyStaffingDetail(Base):
    """Per-week, per-vehicle, per-position: cell value = '1' (filled) or reason (sick, LOA, AT, LT, vacant, etc.)."""

    __tablename__ = "weekly_staffing_detail"

    week_start = Column(
        String(10),
        ForeignKey("weekly_staffing.week_start", ondelete="CASCADE"),
        primary_key=True,
    )
    vehicle_id = Column(
        String(32), ForeignKey("vehicle_slots.vehicle_id"), primary_key=True
    )
    position = Column(String(16), primary_key=True)  # RN, Medic, Pilot, EMT
    value = Column(
        String(32), nullable=False, default="1"
    )  # "1" or "sick", "LOA", "AT", "LT", "vacant", etc.

    def __repr__(self) -> str:
        return f"WeeklyStaffingDetail(week={self.week_start!r}, vehicle={self.vehicle_id!r}, {self.position}={self.value!r})"


class OtPayPeriod(Base):
    """Total overtime dollars paid on one pay date for one role (RN/MEDIC/EMT).

    One row per (pay_date, role), taken from the payroll workbook's "Extra pay
    by PP" tab. ``total_amount`` is all overtime (late call plus extra shift);
    the split is not on that tab. The work period a pay date covers is derived
    (``ot_spend.work_period_for_pay_date``), not stored.
    """

    __tablename__ = "ot_pay_periods"
    __table_args__ = (UniqueConstraint("pay_date", "role", name="uq_ot_pay_period"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    pay_date = Column(String(10), nullable=False, index=True)
    role = Column(String(16), nullable=False)
    total_amount = Column(Float, nullable=False, default=0.0)
    updated_at = Column(String(32), nullable=True)


class OtBudget(Base):
    """Extra-shift budget for one role and fiscal year (FY label = year of FY end).

    ``biweekly_amount`` is per pay date; ``annual_amount`` is the full year.
    Either may be NULL (EMTs have no budget until one is set).
    """

    __tablename__ = "ot_budgets"
    __table_args__ = (UniqueConstraint("fy", "role", name="uq_ot_budget"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    fy = Column(Integer, nullable=False)
    role = Column(String(16), nullable=False)
    annual_amount = Column(Float, nullable=True)
    biweekly_amount = Column(Float, nullable=True)
    updated_at = Column(String(32), nullable=True)


class OtPersonFy(Base):
    """Extra-shift dollars per person per fiscal year (staff-only drill-down).

    From the workbook's "Extra Shift $" tab. Never included in a sent report.
    The role total for a year is the sum of these rows.
    """

    __tablename__ = "ot_person_fy"
    __table_args__ = (UniqueConstraint("fy", "role", "person", name="uq_ot_person_fy"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    fy = Column(Integer, nullable=False)
    role = Column(String(16), nullable=False)
    person = Column(String(128), nullable=False)
    amount = Column(Float, nullable=False, default=0.0)
