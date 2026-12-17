"""Smoke tests for the monthly and quarterly HTML report exports."""

import os
import tempfile
import unittest
from pathlib import Path

from staffing_tool import report_html as rh
from staffing_tool.db import init_db, session_scope
from staffing_tool.leadership_dashboard import summarize_weeks
from staffing_tool.metrics import compute_role_fill
from staffing_tool.models import WeeklyPersonShift, WeeklyStaffing
from staffing_tool.monthly_html_report import (
    _summary,
    _week_rows,
    export_monthly_report_html,
    load_monthly_report_data,
)
from staffing_tool.monthly_pdf_report import export_monthly_report_pdf
from staffing_tool.quarterly_pdf_report import export_quarterly_staffing_html
from staffing_tool.weekly_pdf_report import export_weekly_staffing_html
from tests._temp_db import TempDbTestCase


class HtmlReportExportTests(TempDbTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        self.out_dir = os.path.join(self.tmp.name, "output")
        init_db(self.db_path)
        with session_scope(self.db_path) as session:
            # Two months so the December monthly report has a prior period.
            for ws, filled in [
                ("2025-11-02", 48),
                ("2025-11-09", 47),
                ("2025-12-07", 50),
                ("2025-12-14", 52),
            ]:
                session.add(
                    WeeklyStaffing(
                        week_start=ws,
                        filled_day=filled,
                        filled_night=20,
                        ot_rn=2,
                        ot_medic=1,
                        ot_emt=0,
                        leave_at=3,
                        leave_sick=1,
                    )
                )
            session.commit()
            # Person shifts for role fill (worked = staffed + ot).
            for i in range(20):
                session.add(
                    WeeklyPersonShift(
                        week_start="2025-12-07",
                        person_display=f"Person {i}",
                        shift_date="2025-12-08",
                        role="RN" if i < 12 else "MEDIC",
                        event_type="staffed" if i % 4 else "ot",
                        included_in_aggregates=1,
                    )
                )
            session.commit()

    def test_monthly_report_data_includes_prior_period(self):
        data = load_monthly_report_data(self.db_path, "2025-12-01", "2025-12-31")
        self.assertEqual(data.weeks_count, 2)
        self.assertIsNotNone(data.prior_rollups)
        self.assertEqual(len(data.weekly_detail), 2)

    def test_monthly_html_export(self):
        path = export_monthly_report_html(
            self.db_path, "2025-12-01", "2025-12-31", self.out_dir
        )
        self.assertTrue(os.path.isfile(path))
        html = Path(path).read_text(encoding="utf-8")
        self.assertIn("MONTHLY STAFFING REPORT", html)
        self.assertIn("KEY PERFORMANCE INDICATORS", html)
        self.assertIn("data:image/png;base64,", html)  # embedded charts
        self.assertIn("pts</span>", html)  # prior-period delta rendered

    def test_monthly_html_leads_with_summary_and_has_no_em_dash(self):
        path = export_monthly_report_html(
            self.db_path, "2025-12-01", "2025-12-31", self.out_dir
        )
        html = Path(path).read_text(encoding="utf-8")
        self.assertLess(html.index("SUMMARY"), html.index("KEY PERFORMANCE"))
        self.assertIn("WEEK BY WEEK", html)
        # The exception chart repeated the table beneath it, so only the table stays.
        self.assertNotIn('alt="Exception breakdown"', html)
        self.assertNotIn("\u2014", html)  # no em dashes in report text

    def test_monthly_week_rows_add_day_by_day_and_period_row(self):
        data = load_monthly_report_data(self.db_path, "2025-12-01", "2025-12-31")
        data.vehicle = {
            "weeks": {
                data.week_starts[0]: {"plan": 84, "ins": 80, "extra": 2},
            },
            "plan": 84,
            "ins": 80,
            "extra": 2,
            "n_weeks": 1,
        }
        rows = _week_rows(data)
        self.assertEqual(rows[0][2], "95.2% (+2 extra)")
        self.assertEqual(rows[1][2], "n/a")  # week without schedule detail
        self.assertEqual(rows[-1][0], "Period")
        self.assertEqual(rows[-1][2], "95.2%")
        summary = " ".join(_summary(data))
        self.assertIn("80 of 84 planned vehicle shifts", summary)
        self.assertIn("1 of 2 weeks have saved schedule detail", summary)

    def test_summarize_weeks_keeps_only_requested_weeks(self):
        payload = {
            "weeks": [
                {"w": "2026-10-04", "plan": 84, "ins": 75, "extra": 1},
                {"w": "2026-10-11", "plan": 84, "ins": 82, "extra": 3},
            ]
        }
        out = summarize_weeks(payload, ["2026-10-11", "2026-10-18"])
        self.assertEqual((out["plan"], out["ins"], out["extra"]), (84, 82, 3))
        self.assertEqual(out["n_weeks"], 1)
        self.assertIsNone(summarize_weeks(payload, ["2026-11-01"]))

    def test_monthly_pdf_export(self):
        path = export_monthly_report_pdf(
            self.db_path, "2025-12-01", "2025-12-31", self.out_dir
        )
        self.assertTrue(os.path.isfile(path))
        self.assertTrue(path.endswith(".pdf"))
        self.assertGreater(os.path.getsize(path), 0)
        with open(path, "rb") as f:
            self.assertEqual(f.read(5), b"%PDF-")

    def test_monthly_html_rejects_empty_range(self):
        with self.assertRaises(ValueError):
            export_monthly_report_html(
                self.db_path, "2020-01-01", "2020-01-31", self.out_dir
            )

    def test_compute_role_fill_counts_staffed_and_ot(self):
        with session_scope(self.db_path) as session:
            fill = {rf.role: rf for rf in compute_role_fill(session, ["2025-12-07"])}
        self.assertEqual(fill["RN"].worked, 12)
        self.assertEqual(fill["RN"].capacity, 84)
        self.assertEqual(fill["MEDIC"].worked, 8)
        self.assertEqual(fill["EMT"].worked, 0)

    def test_compute_role_fill_excludes_extra_bedford_units(self):
        with session_scope(self.db_path) as session:
            session.add(
                WeeklyPersonShift(
                    week_start="2025-12-07",
                    person_display="Required Line",
                    shift_date="2025-12-08",
                    role="EMT",
                    event_type="staffed",
                    unit_code="NG",
                    included_in_aggregates=1,
                )
            )
            for unit_code in ("GR2", "NG2"):
                session.add(
                    WeeklyPersonShift(
                        week_start="2025-12-07",
                        person_display="Extra Ambulance",
                        shift_date="2025-12-08",
                        role="EMT",
                        event_type="staffed",
                        unit_code=unit_code,
                        included_in_aggregates=1,
                    )
                )
            session.commit()
            fill = {rf.role: rf for rf in compute_role_fill(session, ["2025-12-07"])}
        self.assertEqual(fill["EMT"].worked, 1)

    def test_compute_role_fill_counts_emt_pair_cell_once(self):
        # EMT partner rows list two people for one grid cell;
        # weekly_person_shift_mappings writes one row per person. The seat
        # was worked once, so role fill must count the cell, not the rows.
        with session_scope(self.db_path) as session:
            for person in ("Chatigny, Aaron", "Belliveau, Kelly"):
                session.add(
                    WeeklyPersonShift(
                        week_start="2025-12-07",
                        person_display=person,
                        shift_date="2025-12-08",
                        role="EMT",
                        event_type="staffed",
                        unit_code="GR",
                        source_tab="EMT",
                        source_cell="C3",
                        included_in_aggregates=1,
                    )
                )
            session.commit()
            fill = {rf.role: rf for rf in compute_role_fill(session, ["2025-12-07"])}
        self.assertEqual(fill["EMT"].worked, 1)

    def test_compute_role_fill_pair_cell_once_end_to_end(self):
        from datetime import date

        from openpyxl import Workbook
        from staffing_tool.schedule_import import (
            _parse_grid,
            weekly_person_shift_mappings,
        )

        wb = Workbook()
        ws = wb.active
        ws.title = "EMT"
        ws["C1"] = date(2025, 12, 7)
        ws["D1"] = date(2025, 12, 8)
        ws["A3"] = "1-Chatigny, Aaron"
        ws["B3"] = "Belliveau, Kelly"
        ws["C3"] = "GR"
        ws["D3"] = "NG"
        records, issues = _parse_grid(
            ws=ws,
            header_row_idx=1,
            first_row_idx=3,
            last_row_idx=3,
            role="EMT",
            sheet_label="EMT",
            week_start_date=date(2025, 12, 7),
            week_end_date=date(2025, 12, 13),
        )
        self.assertEqual(issues, [])
        rows = weekly_person_shift_mappings("2025-12-07", records)
        # Two people per staffed cell → four person rows for two seat-days.
        self.assertEqual(len(rows), 4)
        with session_scope(self.db_path) as session:
            session.bulk_insert_mappings(WeeklyPersonShift, rows)
            session.commit()
            fill = {rf.role: rf for rf in compute_role_fill(session, ["2025-12-07"])}
        self.assertEqual(fill["EMT"].worked, 2)

    def test_monthly_html_has_day_night_and_role_fill(self):
        path = export_monthly_report_html(
            self.db_path, "2025-12-01", "2025-12-31", self.out_dir
        )
        html = Path(path).read_text(encoding="utf-8")
        self.assertIn("Day Fill", html)
        self.assertIn("Night Fill", html)
        self.assertIn("FILL RATE BY ROLE", html)

    def test_weekly_html_has_day_night_fill_without_role_fill(self):
        path = export_weekly_staffing_html(self.db_path, "2025-12-07", self.out_dir)
        html = Path(path).read_text(encoding="utf-8")
        self.assertIn("DAY / NIGHT FILL", html)
        self.assertIn("Day (56 required)", html)
        # Slimmed down: the per-role worked/capacity table is not in the weekly.
        self.assertNotIn("ROLE FILL", html)
        self.assertNotIn("Capacity", html)

    def test_weekly_html_exceptions_are_a_chart_of_what_occurred(self):
        path = export_weekly_staffing_html(self.db_path, "2025-12-07", self.out_dir)
        html = Path(path).read_text(encoding="utf-8")
        self.assertIn('alt="Exceptions this week"', html)
        self.assertNotIn("Top drivers", html)
        self.assertNotIn("EXCEPTIONS THIS WEEK (", html)

    def test_weekly_ot_and_exception_tiles_show_a_goal_not_a_status(self):
        from staffing_tool import weekly_pdf_report as W

        out = W._goal_only_tiles(
            {
                "OT Dependency": ("Action needed \u00b7 \u2264 8%", "#C00000"),
                "Shift Exception %": ("Monitor \u00b7 \u2264 20%", "#E0A000"),
                "Staffing Rate": ("On target \u00b7 \u2265 94%", "#2E7D32"),
            },
            {"OT Dependency": 0.08, "Shift Exception %": 0.2},
        )
        self.assertEqual(out["OT Dependency"], ("Goal \u2264 8%", W.GOAL_COLOR))
        self.assertEqual(out["Shift Exception %"], ("Goal \u2264 20%", W.GOAL_COLOR))
        self.assertEqual(out["Staffing Rate"][0], "On target \u00b7 \u2265 94%")

    def test_exception_chart_leaves_off_types_that_did_not_occur(self):
        from staffing_tool import weekly_pdf_report as W

        ctx = W.load_week_report_data(self.db_path, "2025-12-07")
        occurred = W._occurred_exceptions(ctx)
        self.assertTrue(all(n > 0 for _c, n in occurred))

    def test_weekly_html_header_embeds_logo(self):
        path = export_weekly_staffing_html(self.db_path, "2025-12-07", self.out_dir)
        html = Path(path).read_text(encoding="utf-8")
        self.assertIn('alt="Boston MedFlight"', html)
        # Inline data URI, so the logo survives being pasted into an email.
        self.assertIn('<img src="data:image/png;base64,', html)

    def test_share_bars_use_email_safe_table_cells(self):
        # Outlook drops CSS backgrounds on <div>, so the Share column bars
        # have to be table cells carrying the bgcolor attribute.
        path = export_monthly_report_html(
            self.db_path, "2025-12-01", "2025-12-31", self.out_dir
        )
        html = Path(path).read_text(encoding="utf-8")
        # One bar color, matching the exception chart; no red "bad" bars.
        self.assertIn(f'<td bgcolor="{rh.BLUE}"', html)
        self.assertNotIn(f'<td bgcolor="{rh.RED}"', html)
        self.assertIn(f'<td bgcolor="{rh.LGRAY}"', html)  # unfilled track
        self.assertNotIn('<div style="background:#E6E6E6;height:14px', html)

    def test_share_bar_zero_and_full(self):
        empty = rh.share_bar(0, rh.RED)
        self.assertNotIn(rh.RED, empty)
        self.assertEqual(empty.count("<td"), 1)  # track only
        full = rh.share_bar(100, rh.RED)
        self.assertEqual(full.count("<td"), 1)  # fill only, no 0%-wide cell
        self.assertIn(f'bgcolor="{rh.RED}"', full)
        partial = rh.share_bar(40, rh.BLUE)
        self.assertIn('width="40%"', partial)
        self.assertIn('width="60%"', partial)

    def test_monthly_and_quarterly_headers_share_the_banner(self):
        monthly = Path(
            export_monthly_report_html(
                self.db_path, "2025-12-01", "2025-12-31", self.out_dir
            )
        ).read_text(encoding="utf-8")
        quarterly = Path(
            export_quarterly_staffing_html(self.db_path, 2026, 2, self.out_dir)
        ).read_text(encoding="utf-8")
        for html in (monthly, quarterly):
            self.assertIn('alt="Boston MedFlight"', html)
            self.assertIn("CLINICAL OPERATIONS", html)

    def test_quarterly_html_export(self):
        path = export_quarterly_staffing_html(self.db_path, 2026, 2, self.out_dir)
        self.assertTrue(os.path.isfile(path))
        self.assertTrue(path.endswith(".html"))
        html = Path(path).read_text(encoding="utf-8")
        self.assertIn("QUARTERLY STAFFING REPORT", html)
        self.assertIn("FY2026 Q2", html)
        self.assertIn("PERIOD VOLUMES BY ROLE", html)
        self.assertIn("data:image/png;base64,", html)


if __name__ == "__main__":
    unittest.main()


class NotesTests(unittest.TestCase):
    def test_clean_notes_escapes_and_caps(self):
        from staffing_tool.report_html import NOTES_MAX_LINES, clean_notes

        out = clean_notes("- Mansfield OOS 11/4-TBD\n\n  <b>x</b> & y \n\u2022 third")
        self.assertEqual(
            out, ["Mansfield OOS 11/4-TBD", "&lt;b&gt;x&lt;/b&gt; &amp; y", "third"]
        )
        self.assertEqual(clean_notes(None), [])
        self.assertEqual(len(clean_notes("\n".join(["n"] * 20))), NOTES_MAX_LINES)
