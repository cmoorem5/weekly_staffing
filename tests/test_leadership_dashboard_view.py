"""The leadership dashboard served from the app: page, download, and empty states."""

import importlib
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
from tests._temp_db import TempDbTestCase

from dashboard import context_processors
from dashboard.views import helpers

# dashboard.views re-exports the function over the module name, so load the module.
view_module = importlib.import_module("dashboard.views.leadership_dashboard")

PAGE = "<html>dashboard</html>"
PAYLOAD = {"days": [{"d": "2026-11-01"}]}


class LeadershipDashboardViewTests(TempDbTestCase):
    def setUp(self):
        self.db_path = self.make_temp_db("lead.db")
        self._patchers = [
            patch.object(helpers, "DB_PATH", self.db_path),
            patch.object(view_module, "DB_PATH", self.db_path),
            patch.object(context_processors, "DB_PATH", self.db_path),
        ]
        for p in self._patchers:
            p.start()
        self.client = Client(HTTP_HOST="localhost")
        self.url = reverse("leadership_dashboard")

    def test_empty_database_redirects_with_a_message(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], reverse("reports_index"))

    def test_serves_the_page_inline(self):
        with (
            patch(
                "staffing_tool.leadership_dashboard.load_dashboard_data",
                return_value=PAYLOAD,
            ),
            patch(
                "staffing_tool.leadership_dashboard_html.build_html", return_value=PAGE
            ),
        ):
            resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content.decode(), PAGE)
        self.assertNotIn("attachment", resp.get("Content-Disposition", ""))

    def test_download_flag_sends_it_as_a_file(self):
        with (
            patch(
                "staffing_tool.leadership_dashboard.load_dashboard_data",
                return_value=PAYLOAD,
            ),
            patch(
                "staffing_tool.leadership_dashboard_html.build_html", return_value=PAGE
            ),
        ):
            resp = self.client.get(self.url, {"download": "1"})
        self.assertIn("attachment", resp["Content-Disposition"])
        self.assertIn("Clinical_Staffing_Dashboard_", resp["Content-Disposition"])

    def test_reports_hub_links_to_it(self):
        resp = self.client.get(reverse("reports_index"))
        body = resp.content.decode()
        self.assertIn("Leadership dashboard", body)
        self.assertIn(self.url, body)
