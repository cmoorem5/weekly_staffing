"""Leadership dashboard: the role-level overtime spend panel and its data."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from staffing_tool.db import session_scope
from staffing_tool.leadership_dashboard import load_dashboard_data
from staffing_tool.leadership_dashboard_html import build_html, build_parts
from staffing_tool.leadership_ot import load_ot_spend
from staffing_tool.ot_spend import OtWorkbook
from staffing_tool.ot_spend_data import apply_workbook
from tests._temp_db import TempDbTestCase, dispose_temp_db

PAY = [date(2026, 10, 2), date(2026, 10, 16), date(2026, 10, 30)]


def workbook() -> OtWorkbook:
    wb = OtWorkbook()
    for i, d in enumerate(PAY):
        wb.pay_periods[(d, "MEDIC")] = 2000.0 + i
        wb.pay_periods[(d, "RN")] = 3000.0 + i
        wb.pay_periods[(d, "EMT")] = 1000.0 + i
    wb.budgets[(2027, "MEDIC")] = {"annual_amount": 26000.0, "biweekly_amount": 1000.0}
    wb.person_fy[(2027, "MEDIC", "Alphabet")] = 1000.0
    wb.person_fy[(2027, "MEDIC", "Bravura")] = 500.0
    return wb


class LoaderTests(TempDbTestCase):
    def setUp(self):
        self.make_temp_db()

    def test_none_before_any_import(self):
        self.assertIsNone(load_ot_spend(self.db_path))
        self.assertIsNone(load_dashboard_data(self.db_path)["ot"])

    def test_none_on_a_database_from_before_the_tables_existed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "old.db")
            sqlite3.connect(path).close()
            self.assertIsNone(load_ot_spend(path))

    def test_role_totals_budget_and_no_names(self):
        with session_scope(self.db_path) as s:
            apply_workbook(s, workbook())
        ot = load_ot_spend(self.db_path)
        self.assertEqual(ot["fy_name"], "FY27")
        self.assertEqual((ot["paid"], ot["total_count"]), (3, 26))
        roles = {r["role"]: r for r in ot["roles"]}
        medic = roles["MEDIC"]
        self.assertEqual(medic["total_ot"], 6003.0)
        self.assertEqual(medic["actual"], 1500.0)  # extra shift, as the budget tab
        self.assertEqual(medic["budget_to_date"], 3000.0)
        self.assertEqual(medic["label_status"], "On target")
        self.assertFalse(roles["EMT"]["has_budget"])
        self.assertIsNone(roles["EMT"]["label_status"])
        self.assertEqual(roles["RN"]["basis"], "total")
        blob = json.dumps(ot)
        for name in ("Alphabet", "Bravura"):
            self.assertNotIn(name, blob)
        self.assertEqual(ot["total"], 6003.0 + 9003.0 + 3003.0)


class PageTests(unittest.TestCase):
    def payload(self, ot):
        return {
            "days": [],
            "weeks": [],
            "bases": ["Bedford"],
            "thresholds": {},
            "ot": ot,
            "notes": {
                "from_week": "2026-09-27",
                "missing_weeks": [],
                "no_detail_weeks": [],
                "plan_mismatch": [],
                "snapshot": "2026-12-04 08:00",
            },
        }

    def test_page_with_the_panel_is_self_contained_and_name_free(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "t.db")
            from staffing_tool.db import init_db

            init_db(db)
            with session_scope(db) as s:
                apply_workbook(s, workbook())
            ot = load_ot_spend(db)
            dispose_temp_db(db)  # Windows cannot delete a file an engine holds
        page = build_html(self.payload(ot))
        self.assertIn("Overtime spend", page)
        self.assertIn("renderOtSpend", page)
        self.assertNotIn("Alphabet", page)
        self.assertNotIn("—", page)
        self.assertNotRegex(page, r'(src|href)\s*=\s*["\']https?://')
        parts = build_parts(self.payload(ot))
        self.assertIn('id="ots-card"', parts["body"])
        self.assertNotIn("Green", parts["script"].replace("Greenfield", ""))

    def test_page_builds_without_overtime_data(self):
        self.assertIn("ots-card", build_html(self.payload(None)))


if __name__ == "__main__":
    unittest.main()
