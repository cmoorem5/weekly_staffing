"""Leadership dashboard: day counting rules, the embedded page, and the CLI."""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from staffing_tool.leadership_dashboard import compute_day, load_dashboard_data
from staffing_tool.leadership_dashboard_html import build_html, build_parts
from tests._temp_db import TempDbTestCase

DAY = date(2026, 11, 2)


FULL_RW = {"RN", "Medic", "PIC"}
FULL_GR = {"RN", "Medic", "EMT"}
RW_UNITS = ["D7B", "D9L", "D11M", "D7P", "D11H", "N7B", "N9L", "N7P"]
GR_DAY, GR_NIGHT = ["GR", "LG", "MG"], ["NG"]


def _staffed(units_roles: dict[str, set[str]]) -> dict:
    return {(DAY, u): roles for u, roles in units_roles.items()}


def _full_day() -> dict:
    out = {u: FULL_RW for u in RW_UNITS}
    out.update({u: FULL_GR for u in GR_DAY + GR_NIGHT})
    return _staffed(out)


class ComputeDayTests(unittest.TestCase):
    def test_every_vehicle_crewed_is_12_of_12(self):
        out = compute_day(DAY, _full_day(), {})
        self.assertEqual(out["D"], [8, 8])
        self.assertEqual(out["N"], [4, 4])
        self.assertEqual(out["x"], [0, 0])
        self.assertEqual(out["short"], [])

    def test_empty_day_plans_12_and_staffs_none(self):
        out = compute_day(DAY, {}, {})
        self.assertEqual((out["D"][0], out["N"][0]), (8, 4))
        self.assertEqual(out["D"][1] + out["N"][1], 0)

    def test_rotor_wing_needs_a_pilot(self):
        roles = _full_day()
        roles[(DAY, "D7B")] = {"RN", "Medic"}
        out = compute_day(DAY, roles, {})
        self.assertEqual(out["D"], [8, 7])
        self.assertEqual(out["short"][0]["m"], ["Pilot"])

    def test_ground_needs_an_emt_not_a_pilot(self):
        roles = _full_day()
        roles[(DAY, "GR")] = {"RN", "Medic", "PIC"}
        out = compute_day(DAY, roles, {})
        self.assertEqual(out["D"], [8, 7])

    def test_marked_out_aircraft_comes_off_the_plan_and_is_never_open(self):
        roles = _full_day()
        del roles[(DAY, "D7P")]
        out = compute_day(DAY, roles, {(DAY, "D7P"): ""})
        self.assertEqual(out["D"], [7, 7])
        self.assertEqual(out["short"], [])
        self.assertEqual([o["u"] for o in out["oos"]], ["D7P"])

    def test_fourth_day_truck_is_an_extra_above_the_plan(self):
        roles = _full_day()
        roles[(DAY, "PG")] = FULL_GR
        out = compute_day(DAY, roles, {})
        self.assertEqual(out["D"], [8, 9])
        self.assertEqual(out["x"], [1, 0])

    def test_extra_vehicle_does_not_cover_an_open_one(self):
        roles = _full_day()
        roles[(DAY, "PG")] = FULL_GR
        roles[(DAY, "D7B")] = {"RN", "Medic"}  # open aircraft, same day
        out = compute_day(DAY, roles, {})
        self.assertEqual(out["D"], [8, 8])  # 7 planned + 1 extra
        self.assertEqual(out["x"], [1, 0])
        self.assertEqual(len(out["short"]), 1)


class PageTests(unittest.TestCase):
    PAYLOAD = {
        "days": [],
        "weeks": [],
        "bases": ["Bedford"],
        "thresholds": {},
        "notes": {
            "from_week": "2026-09-27",
            "missing_weeks": [],
            "no_detail_weeks": [],
            "plan_mismatch": [],
            "snapshot": "2026-12-04 08:00",
        },
    }

    def test_page_is_self_contained(self):
        page = build_html(self.PAYLOAD)
        self.assertNotRegex(page, r'(src|href)\s*=\s*["\']https?://')
        self.assertNotIn("—", page)  # no em dashes in user-facing text

    def test_payload_round_trips_and_closes_script_safely(self):
        payload = dict(self.PAYLOAD, bases=["A</script>B"])
        page = build_html(payload)
        raw = re.search(r"const DATA = (.*?);\nconst GENERATED", page, re.S).group(1)
        self.assertEqual(
            json.loads(raw.replace("<\\/", "</"))["bases"], ["A</script>B"]
        )
        self.assertEqual(page.count("</script>"), 1)

    def test_attachment_features_present(self):
        page = build_html(self.PAYLOAD)
        self.assertIn('<details id="daily-wrap">', page)  # daily table collapsed
        self.assertIn("halo", page)  # labels readable over the plan line
        self.assertIn("Days with every day vehicle in service", page)
        self.assertIn(
            "Targets are for day and night combined", page
        )  # no status on one shift

    def test_trend_and_base_sections_present(self):
        page = build_html(self.PAYLOAD)
        self.assertIn("Exceptions, role fill and training", page)
        self.assertIn("Weekly trends against target", page)
        self.assertIn("Coverage by base", page)

    def test_parts_for_embedding_are_scoped_and_self_contained(self):
        parts = build_parts(self.PAYLOAD)
        self.assertEqual({"style", "body", "script"} <= set(parts), True)
        self.assertIn(".ld", parts["style"])
        self.assertNotIn("<html", parts["body"].lower())
        self.assertNotRegex(
            parts["style"] + parts["body"] + parts["script"],
            r'(src|href)\s*=\s*["\']https?://',
        )
        self.assertNotIn("—", parts["style"] + parts["body"] + parts["script"])


class LoaderAndCliTests(TempDbTestCase):
    def setUp(self):
        self.make_temp_db()

    def test_empty_database_gives_no_days(self):
        self.assertEqual(load_dashboard_data(self.db_path)["days"], [])

    def test_weekly_kpis_carry_exceptions_role_fill_and_edu(self):
        from staffing_tool.db import session_scope
        from staffing_tool.leadership_kpis import load_weekly_kpis
        from staffing_tool.models import WeeklyPersonShift, WeeklyStaffing

        def person(week, day, role, event, raw="", cell="A1"):
            return WeeklyPersonShift(
                week_start=week,
                person_display="X",
                shift_date=day,
                role=role,
                event_type=event,
                raw_value=raw,
                source_tab="RN",
                source_cell=cell,
                unit_code="D7B",
            )

        with session_scope(self.db_path) as s:
            for w in ("2026-10-04", "2026-10-11"):
                s.add(
                    WeeklyStaffing(
                        week_start=w,
                        filled_day=0,
                        filled_night=0,
                        leave_at=3,
                        leave_loa=1,
                        leave_pfml=2,
                        training_shifts=4,
                        ot_rn=5,
                        created_at="x",
                        updated_at="x",
                    )
                )
            s.flush()
            # Person detail only for the first week.
            s.add(person("2026-10-04", "2026-10-05", "RN", "staffed", cell="B2"))
            s.add(person("2026-10-04", "2026-10-06", "RN", "ot", cell="B3"))
            s.add(person("2026-10-04", "2026-10-07", "RN", "leave", "EDU (6H)", "B4"))
            s.add(person("2026-10-04", "2026-10-08", "RN", "training", "SIM", "B5"))
            s.add(person("2026-10-04", "2026-10-09", "MEDIC", "training", "SIM", "C5"))
        k = load_weekly_kpis(str(self.db_path), "2026-09-27")
        w1, w2 = k["weeks"]
        self.assertEqual(w1["lv"]["AT"], 3)
        self.assertEqual(w1["lv"]["LOA"], 3)  # PFML counts as LOA
        self.assertEqual(w1["tr"], 4)
        self.assertEqual(w1["rf"], [2, 0, 0])  # two RN seats worked or on OT
        # Every training code, EDU included though stored as leave.
        self.assertEqual(w1["trn"], {"EDU": [1, 0, 0], "SIM": [1, 1, 0]})
        self.assertEqual(w1["otr"], [5, 0, 0])
        self.assertIsNone(w2["rf"])  # no person detail: not zero
        self.assertIsNone(w2["trn"])
        self.assertEqual(k["capacity"], [84, 84, 49])
        # One fiscal year to date: plain mean of the weekly ratios.
        self.assertEqual([f["fy"] for f in k["fy"]], [2027])
        self.assertEqual(k["fy"][0]["weeks"], 2)
        self.assertAlmostEqual(k["fy"][0]["ot"], (w1["ot"] + w2["ot"]) / 2, places=3)

    def test_fiscal_year_follows_the_week_one_sunday_rule(self):
        from staffing_tool.leadership_kpis import fiscal_year_of_week

        self.assertEqual(fiscal_year_of_week("2025-09-28"), 2026)  # FY26 week 1
        self.assertEqual(fiscal_year_of_week("2025-09-21"), 2025)
        self.assertEqual(fiscal_year_of_week("2026-09-27"), 2027)

    def test_empty_database_has_no_weekly_kpis(self):
        self.assertFalse(load_dashboard_data(self.db_path).get("kpis"))

    def test_loader_never_touches_the_source_file(self):
        before = Path(self.db_path).read_bytes()
        load_dashboard_data(self.db_path)
        self.assertEqual(Path(self.db_path).read_bytes(), before)

    def test_cli_refuses_an_empty_window_and_reports_a_missing_db(self):
        from scripts.build_leadership_dashboard import build

        with tempfile.TemporaryDirectory() as out:
            with self.assertRaises(SystemExit):
                build(Path(self.db_path), Path(out), "2026-09-27")
            with self.assertRaises(FileNotFoundError):
                build(Path(out) / "missing.db", Path(out), "2026-09-27")


if __name__ == "__main__":
    unittest.main()
