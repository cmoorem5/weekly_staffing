"""Settings > Training groups: combine spelling variants of a training class."""

import os
import sys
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
from staffing_tool.db import session_scope
from staffing_tool.leadership_kpis import load_weekly_kpis
from staffing_tool.models import TrainingGroup, WeeklyPersonShift, WeeklyStaffing
from staffing_tool.training_days import (
    clean_group_name,
    group_codes,
    training_codes_seen,
)
from tests._temp_db import TempDbTestCase

from dashboard import context_processors
from dashboard.views import helpers, settings_views

WEEK = "2026-11-01"


def _shift(day, role, person, raw):
    return WeeklyPersonShift(
        week_start=WEEK,
        person_display=person,
        shift_date=day,
        role=role,
        event_type="training",
        raw_value=raw,
    )


class TrainingGroupTests(TempDbTestCase):
    def setUp(self):
        self.db_path = self.make_temp_db("groups.db")
        with session_scope(self.db_path) as s:
            s.add(WeeklyStaffing(week_start=WEEK, filled_day=0, filled_night=0))
            s.flush()
            s.add_all(
                [
                    _shift("2026-11-02", "RN", "A", "AUDIO"),
                    _shift("2026-11-03", "MEDIC", "B", "AUDIO TEST"),
                    _shift("2026-11-04", "RN", "C", "SIM"),
                ]
            )
        self._patchers = [
            patch.object(target, "DB_PATH", self.db_path)
            for target in (helpers, settings_views, context_processors)
        ]
        for p in self._patchers:
            p.start()
        self.client = Client(HTTP_HOST="localhost")
        self.url = reverse("training_groups_settings")

    def _groups(self):
        with session_scope(self.db_path) as s:
            return {g.code: g.group_name for g in s.query(TrainingGroup).all()}

    def test_page_lists_every_code_with_its_people_days(self):
        body = self.client.get(self.url).content.decode()
        for code in ("AUDIO", "AUDIO TEST", "SIM"):
            self.assertIn(code, body)
        with session_scope(self.db_path) as s:
            self.assertEqual(
                training_codes_seen(s),
                [("AUDIO", 1), ("AUDIO TEST", 1), ("SIM", 1)],
            )

    def test_saving_maps_variants_and_blank_removes(self):
        post = {
            "code_0": "AUDIO",
            "group_0": "Audio",
            "code_1": "AUDIO TEST",
            "group_1": "  Audio ",
            "code_2": "SIM",
            "group_2": "",
        }
        self.assertEqual(self.client.post(self.url, post).status_code, 302)
        self.assertEqual(self._groups(), {"AUDIO": "Audio", "AUDIO TEST": "Audio"})
        # Blank clears a mapping; naming a code as itself is the same as no group.
        self.client.post(
            self.url,
            {
                "code_0": "AUDIO",
                "group_0": "",
                "code_1": "AUDIO TEST",
                "group_1": "Audio",
            },
        )
        self.assertEqual(self._groups(), {"AUDIO TEST": "Audio"})

    def test_dashboard_payload_merges_grouped_codes(self):
        self.client.post(
            self.url,
            {
                "code_0": "AUDIO",
                "group_0": "Audio",
                "code_1": "AUDIO TEST",
                "group_1": "Audio",
            },
        )
        k = load_weekly_kpis(str(self.db_path), "2026-09-27")
        self.assertEqual(k["weeks"][0]["trn"], {"Audio": [1, 1, 0], "SIM": [1, 0, 0]})


class GroupHelperTests(TempDbTestCase):
    def test_group_codes_merges_case_insensitively_and_keeps_unmapped(self):
        out = group_codes(
            {
                "AUDIO": {"RN": 1, "MEDIC": 0, "EMT": 0},
                "Audio Test": {"RN": 0, "MEDIC": 2, "EMT": 0},
                "SIM": {"RN": 3, "MEDIC": 0, "EMT": 0},
            },
            {"AUDIO": "Audio", "AUDIO TEST": "Audio"},
        )
        self.assertEqual(out["Audio"], {"RN": 1, "MEDIC": 2, "EMT": 0})
        self.assertEqual(out["SIM"]["RN"], 3)

    def test_blank_code_joins_a_group_of_the_same_name(self):
        out = group_codes(
            {
                "PHV": {"RN": 1, "MEDIC": 0, "EMT": 0},
                "PHASE V": {"RN": 2, "MEDIC": 0, "EMT": 0},
            },
            {"PHV": "Phase V"},
        )
        self.assertEqual(out, {"Phase V": {"RN": 3, "MEDIC": 0, "EMT": 0}})

    def test_clean_group_name(self):
        self.assertEqual(clean_group_name("  Audio   tests "), "Audio tests")
        self.assertEqual(len(clean_group_name("x" * 100)), 64)
