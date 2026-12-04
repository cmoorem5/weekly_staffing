"""Training people-days by code and role: every training code, EDU grouped."""

from __future__ import annotations

from staffing_tool.db import session_scope
from staffing_tool.models import WeeklyPersonShift, WeeklyStaffing
from staffing_tool.training_days import training_days_by_week
from tests._temp_db import TempDbTestCase

W1, W2, W3 = "2026-11-01", "2026-11-08", "2026-11-15"


def _shift(week, day, role, person, raw, event="training", manager=0):
    return WeeklyPersonShift(
        week_start=week,
        person_display=person,
        shift_date=day,
        role=role,
        event_type=event,
        raw_value=raw,
        is_manager_row=manager,
    )


class TrainingDaysTests(TempDbTestCase):
    def setUp(self):
        db = self.make_temp_db()
        with session_scope(db) as s:
            for w in (W1, W2, W3):
                s.add(WeeklyStaffing(week_start=w, filled_day=0, filled_night=0))
            s.flush()
            s.add_all(
                [
                    _shift(W1, "2026-11-02", "RN", "A", "SIM"),
                    _shift(W1, "2026-11-03", "MEDIC", "B", "SIM"),
                    _shift(W1, "2026-11-03", "EMT", "C", "CCT"),
                    # EDU in both stored forms, grouped under one code.
                    _shift(W1, "2026-11-04", "RN", "D", "EDU:STABLE"),
                    _shift(W1, "2026-11-04", "MEDIC", "E", "EDU8", event="leave"),
                    # Same person, same day, same code counts once.
                    _shift(W1, "2026-11-02", "RN", "A", "SIM"),
                    # Not training, and a manager.
                    _shift(W1, "2026-11-05", "RN", "F", "AT", event="leave"),
                    _shift(W1, "2026-11-05", "RN", "M", "SIM", manager=1),
                    _shift(W1, "2026-11-06", "RN", "G", ""),
                    # Week 2 has person rows but no training.
                    _shift(W2, "2026-11-09", "RN", "A", "D7B", event="staffed"),
                ]
            )
        self.db = db

    def test_every_code_by_role_with_edu_grouped(self):
        with session_scope(self.db) as s:
            out = training_days_by_week(s, [W1, W2, W3])
        self.assertEqual(
            out[W1],
            {
                "SIM": {"RN": 1, "MEDIC": 1, "EMT": 0},
                "CCT": {"RN": 0, "MEDIC": 0, "EMT": 1},
                "EDU": {"RN": 1, "MEDIC": 1, "EMT": 0},
                "Unspecified": {"RN": 1, "MEDIC": 0, "EMT": 0},
            },
        )

    def test_week_without_training_is_empty_and_without_detail_is_none(self):
        with session_scope(self.db) as s:
            out = training_days_by_week(s, [W1, W2, W3])
        self.assertEqual(out[W2], {})
        self.assertIsNone(out[W3])
