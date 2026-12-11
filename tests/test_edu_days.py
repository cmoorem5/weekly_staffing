"""EDU days: paid class time counted from the cell text, by week and role."""

from __future__ import annotations

import unittest

from staffing_tool.db import session_scope
from staffing_tool.edu_days import edu_days_by_week, edu_text
from staffing_tool.models import WeeklyPersonShift, WeeklyStaffing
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


class EduDaysTests(TempDbTestCase):
    def setUp(self):
        db = self.make_temp_db()
        with session_scope(db) as s:
            for w in (W1, W2, W3):
                s.add(WeeklyStaffing(week_start=w, filled_day=0, filled_night=0))
            s.flush()
            s.add_all(
                [
                    # Current form: training
                    _shift(W1, "2026-11-02", "RN", "A", "EDU"),
                    _shift(W1, "2026-11-03", "MEDIC", "B", "EDU:STABLE"),
                    # Legacy form: stored as AT leave before the fix
                    _shift(W1, "2026-11-04", "MEDIC", "C", "EDU8", event="leave"),
                    # Not EDU, manager, and a lookalike
                    _shift(W1, "2026-11-04", "RN", "D", "AT", event="leave"),
                    _shift(W1, "2026-11-05", "RN", "M", "EDU", manager=1),
                    _shift(W1, "2026-11-05", "RN", "E", "EDUCATION CLASS"),
                    # Week 2 has person rows but no EDU
                    _shift(W2, "2026-11-09", "RN", "A", "SIM"),
                ]
            )

    def test_counts_by_role_in_both_stored_forms(self):
        with session_scope(self.db_path) as s:
            out = edu_days_by_week(s, [W1, W2, W3])
        self.assertEqual(out[W1], {"RN": 1, "MEDIC": 2, "EMT": 0})
        self.assertEqual(out[W2], {"RN": 0, "MEDIC": 0, "EMT": 0})

    def test_week_without_person_rows_is_none_not_zero(self):
        with session_scope(self.db_path) as s:
            self.assertIsNone(edu_days_by_week(s, [W3])[W3])

    def test_same_person_same_day_counts_once(self):
        with session_scope(self.db_path) as s:
            s.add(_shift(W1, "2026-11-02", "RN", "A", "EDU"))
        with session_scope(self.db_path) as s:
            self.assertEqual(edu_days_by_week(s, [W1])[W1]["RN"], 1)

    def test_text(self):
        self.assertEqual(edu_text(None), "n/a")
        self.assertEqual(edu_text({"RN": 0, "MEDIC": 0, "EMT": 0}), "0")
        self.assertEqual(
            edu_text({"RN": 5, "MEDIC": 5, "EMT": 0}), "10 (RN 5, Medic 5)"
        )


if __name__ == "__main__":
    unittest.main()
