"""Overtime spend: workbook parse, budget math, import idempotence, the page and exports."""

import os
import sys
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bmf_staffing"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "bmf_staffing.settings")

import django

django.setup()

from django.test import Client
from django.urls import reverse
from openpyxl import Workbook
from staffing_tool.db import session_scope
from staffing_tool.models import OtBudget, OtPayPeriod, OtPersonFy, WeeklyStaffing
from staffing_tool.ot_spend import (
    budget_status,
    fy_for_pay_date,
    fy_pay_dates,
    parse_ot_workbook,
    status_label,
    trend_direction,
    work_period_for_pay_date,
)
from staffing_tool.ot_spend_data import apply_workbook, load_fy_view, set_budget
from staffing_tool.ot_spend_report import build_html
from tests._temp_db import TempDbTestCase

PAY_DATES = [datetime(2026, 10, 2), datetime(2026, 10, 16), datetime(2026, 10, 30)]


def make_workbook(path: str, *, extra_pay_dates=PAY_DATES) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Extra Shift $"
    ws["B2"], ws["D2"] = "FY27", "FY26"
    ws["A3"] = "Paramedics"
    ws["A4"], ws["B4"], ws["D4"] = "Alpha", 1000.0, 5000.0
    ws["A5"], ws["B5"], ws["D5"] = "Bravo", 500.0, 0
    ws["B6"], ws["D6"] = 1500.0, 5000.0  # block total: no name, skipped
    ws["A8"] = "Nurses"
    ws["A9"], ws["B9"], ws["D9"] = "Charlie", 2000.0, 7000.0
    bud = wb.create_sheet("Over(Under) Extra Shift$")
    bud["G2"], bud["I2"] = "Paramedics", "Nurses"
    bud["B28"] = "FY 2027"
    bud["B29"], bud["G29"], bud["I29"] = (
        "Budgeted  Shifts for FY 2027 (Bi-weekly)",
        1000.0,
        2000.0,
    )
    bud["B30"], bud["G30"], bud["I30"] = (
        "Budgeted  Shifts for FY 2027 (Annually)",
        26000.0,
        52000.0,
    )
    bud["B32"], bud["G32"] = "Budgeted  Shifts for FY 2027 - Bi-weekly To Date", 9999.0
    pp = wb.create_sheet("Extra pay by PP")
    pp["A1"], pp["C1"] = "EMTs", "Extra Pay Total by PP"
    pp["E1"], pp["G1"] = "Comms", "Extra Pay Total by PP"
    pp["I1"], pp["K1"] = "Paramedics", "Extra Pay Total by PP"
    pp["M1"], pp["O1"] = "Nurses", "Extra Pay Total by PP"
    for i, d in enumerate(extra_pay_dates):
        r = 3 + i
        pp.cell(r, 1, d)
        pp.cell(r, 3, 1000.0 + i)
        pp.cell(r, 7, 777.0)  # Comms: must be ignored
        pp.cell(r, 11, 2000.0 + i)
        pp.cell(r, 15, 3000.0 + i)
    wb.save(path)


class PureTests(unittest.TestCase):
    def test_money_fy_starts_oct_1(self):
        self.assertEqual(fy_for_pay_date(date(2026, 10, 2)), 2027)
        self.assertEqual(fy_for_pay_date(date(2027, 9, 30)), 2027)
        self.assertEqual(fy_for_pay_date(date(2026, 9, 25)), 2026)

    def test_work_period_ends_saturday_before_pay_date(self):
        start, end = work_period_for_pay_date(date(2026, 12, 11))
        self.assertEqual((start, end), (date(2026, 11, 22), date(2026, 12, 5)))
        self.assertEqual(start.weekday(), 6)
        self.assertEqual(end.weekday(), 5)

    def test_fy27_has_26_pay_dates(self):
        dates = fy_pay_dates(2027, date(2026, 12, 11))
        self.assertEqual(len(dates), 26)
        self.assertEqual(dates[0], date(2026, 10, 2))

    def test_budget_status_matches_workbook_figures(self):
        s = budget_status(
            actual_to_date=48936.94,
            biweekly=7642.03,
            annual=198698,
            paid_count=6,
            total_count=26,
        )
        self.assertAlmostEqual(s.budget_to_date, 45852.18, places=2)
        self.assertAlmostEqual(s.over_under, 3084.76, places=2)
        self.assertEqual(s.label, "Monitor")
        self.assertAlmostEqual(s.projected_year_end, 48936.94 / 6 * 26, places=2)

    def test_budget_derives_missing_side(self):
        s = budget_status(
            actual_to_date=0, biweekly=None, annual=2600, paid_count=1, total_count=26
        )
        self.assertEqual(s.budget_to_date, 100)
        s2 = budget_status(
            actual_to_date=0, biweekly=100, annual=None, paid_count=1, total_count=26
        )
        self.assertEqual(s2.annual_budget, 2600)

    def test_no_budget_means_no_status(self):
        s = budget_status(
            actual_to_date=500, biweekly=None, annual=None, paid_count=2, total_count=26
        )
        self.assertIsNone(s.label)
        self.assertIsNone(s.over_under)

    def test_status_wording_never_uses_colors(self):
        for pct in (0.5, 1.0, 1.05, 1.2):
            self.assertIn(status_label(pct), {"On target", "Monitor", "Action needed"})

    def test_trend_needs_six_points(self):
        self.assertEqual(trend_direction([1, 2, 3])[0], "n/a")
        self.assertEqual(trend_direction([1, 1, 1, 2, 2, 2])[0], "up")
        self.assertEqual(trend_direction([2, 2, 2, 1, 1, 1])[0], "down")
        self.assertEqual(trend_direction([100, 100, 100, 101, 101, 101])[0], "flat")


class DbTests(TempDbTestCase):
    def setUp(self):
        self.db_path = self.make_temp_db()
        self.xlsx = os.path.join(os.path.dirname(self.db_path), "ot.xlsx")
        make_workbook(self.xlsx)

    def test_parse_ignores_comms_and_block_totals(self):
        wb = parse_ot_workbook(self.xlsx)
        roles = {r for _d, r in wb.pay_periods}
        self.assertEqual(roles, {"EMT", "MEDIC", "RN"})
        self.assertEqual(wb.pay_periods[(date(2026, 10, 2), "MEDIC")], 2000.0)
        self.assertEqual(
            {k for k in wb.person_fy if k[0] == 2027},
            {
                (2027, "MEDIC", "Alpha"),
                (2027, "MEDIC", "Bravo"),
                (2027, "RN", "Charlie"),
            },
        )
        # "To Date" budget row is not mistaken for the biweekly budget.
        self.assertEqual(wb.budgets[(2027, "MEDIC")]["biweekly_amount"], 1000.0)
        self.assertEqual(wb.budgets[(2027, "RN")]["annual_amount"], 52000.0)

    def test_import_is_idempotent_and_a_newer_file_adds_rows(self):
        with session_scope(self.db_path) as s:
            apply_workbook(s, parse_ot_workbook(self.xlsx))
        with session_scope(self.db_path) as s:
            apply_workbook(s, parse_ot_workbook(self.xlsx))
            self.assertEqual(s.query(OtPayPeriod).count(), 9)
            self.assertEqual(s.query(OtPersonFy).count(), 5)
        newer = os.path.join(os.path.dirname(self.db_path), "ot2.xlsx")
        make_workbook(newer, extra_pay_dates=[*PAY_DATES, datetime(2026, 11, 13)])
        with session_scope(self.db_path) as s:
            apply_workbook(s, parse_ot_workbook(newer))
            self.assertEqual(s.query(OtPayPeriod).count(), 12)

    def test_import_keeps_manually_set_emt_budget(self):
        with session_scope(self.db_path) as s:
            set_budget(s, 2027, "EMT", annual=26000.0, biweekly=None)
            apply_workbook(s, parse_ot_workbook(self.xlsx))
            emt = s.query(OtBudget).filter_by(fy=2027, role="EMT").one()
            self.assertEqual(emt.annual_amount, 26000.0)

    def test_fy_view_budget_basis_and_shift_overlay(self):
        with session_scope(self.db_path) as s:
            apply_workbook(s, parse_ot_workbook(self.xlsx))
            # Work weeks for the 10/2 pay date are 9/13 and 9/20: 4 + 6 RN OT shifts.
            for wk, n in (("2026-09-13", 4), ("2026-09-20", 6)):
                s.add(
                    WeeklyStaffing(week_start=wk, filled_day=0, filled_night=0, ot_rn=n)
                )
        with session_scope(self.db_path) as s:
            v = load_fy_view(s, 2027, "extra")
            medic = v.summaries["MEDIC"]
            self.assertEqual(medic.basis, "extra")
            self.assertEqual(medic.actual, 1500.0)  # extra shift, not the OT total
            self.assertEqual(medic.total_ot_to_date, 2000 + 2001 + 2002)
            self.assertEqual(medic.status.budget_to_date, 3000.0)
            self.assertEqual(v.paid_count, 3)
            first = v.pay_rows[0].roles["RN"]
            self.assertEqual(first.ot_shifts, 10)
            self.assertAlmostEqual(first.per_shift, 300.0)
            self.assertIsNone(v.pay_rows[1].roles["RN"].ot_shifts)
            total = load_fy_view(s, 2027, "total")
            self.assertEqual(total.summaries["MEDIC"].actual, 6003.0)
            self.assertFalse(total.summaries["EMT"].has_budget)

    def test_html_report_has_no_names_and_spec_wording(self):
        with session_scope(self.db_path) as s:
            apply_workbook(s, parse_ot_workbook(self.xlsx))
        with session_scope(self.db_path) as s:
            html = build_html(load_fy_view(s, 2027, "extra"))
        for name in ("Alpha", "Bravo", "Charlie"):
            self.assertNotIn(name, html)
        for word in ("Green", "Yellow", "Red"):
            self.assertNotIn(word, html.replace("Reduction", ""))
        self.assertIn("Overtime Spend", html)
        self.assertIn("No budget set", html)


class PageTests(TempDbTestCase):
    def setUp(self):
        self.db_path = self.make_temp_db()
        self._patchers = getattr(self, "_patchers", [])
        self.xlsx = os.path.join(os.path.dirname(self.db_path), "ot.xlsx")
        make_workbook(self.xlsx)
        import dashboard.views.ot_spend as mod

        for p in (
            patch.object(mod, "DB_PATH", self.db_path),
            patch.object(mod, "backup_staffing_db_before_write", lambda: None),
        ):
            p.start()
            self._patchers.append(p)
        self.client = Client(HTTP_HOST="localhost")

    def test_upload_then_page_exports_and_names_toggle(self):
        with open(self.xlsx, "rb") as fh:
            r = self.client.post(
                reverse("ot_spend_report"),
                {"action": "upload", "workbook": fh},
            )
        self.assertEqual(r.status_code, 302)
        page = self.client.get(reverse("ot_spend_report"))
        self.assertEqual(page.status_code, 200)
        body = page.content.decode()
        self.assertIn("Overtime spend", body)
        self.assertNotIn("Alpha", body)
        self.assertIn(
            "Alpha",
            self.client.get(reverse("ot_spend_report") + "?names=1").content.decode(),
        )
        csv_resp = self.client.get(reverse("ot_spend_export_csv"))
        self.assertEqual(csv_resp.status_code, 200)
        self.assertNotIn(b"Alpha", csv_resp.content)
        html_resp = self.client.get(reverse("ot_spend_download_html"))
        self.assertEqual(html_resp.status_code, 200)
        self.assertNotIn(b"Alpha", html_resp.content)

    def test_staffing_dashboard_shows_role_level_panel(self):
        import importlib

        dash = importlib.import_module("dashboard.views.staffing_dashboard")
        p = patch.object(dash, "DB_PATH", self.db_path)
        p.start()
        self._patchers.append(p)
        dash_url = reverse("staffing_dashboard")
        before = self.client.get(dash_url).content.decode()
        self.assertNotIn("Overtime spend,", before)
        with open(self.xlsx, "rb") as fh:
            self.client.post(
                reverse("ot_spend_report"), {"action": "upload", "workbook": fh}
            )
        body = self.client.get(dash_url).content.decode()
        self.assertIn("Overtime spend, FY27 to date", body)
        self.assertIn("Nurses", body)
        self.assertIn(
            "No budget set".lower(),
            body.lower().replace("no budget set", "no budget set"),
        )
        for name in ("Alpha", "Bravo", "Charlie"):
            self.assertNotIn(name, body)

    def test_bad_upload_is_reported_not_crashed(self):
        r = self.client.post(
            reverse("ot_spend_report"),
            {"action": "upload"},
            follow=True,
        )
        self.assertIn("Choose the overtime workbook", r.content.decode())

    def test_budget_form_saves(self):
        self.client.post(
            reverse("ot_spend_report"),
            {
                "action": "save_budget",
                "fy": "2027",
                "role": "EMT",
                "annual": "$52,000",
                "biweekly": "",
            },
        )
        with session_scope(self.db_path) as s:
            b = s.query(OtBudget).filter_by(fy=2027, role="EMT").one()
            self.assertEqual(b.annual_amount, 52000.0)
            self.assertIsNone(b.biweekly_amount)


if __name__ == "__main__":
    unittest.main()
