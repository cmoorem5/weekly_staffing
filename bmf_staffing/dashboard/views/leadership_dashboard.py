"""Leadership staffing dashboard inside the app (read-only).

Uses the same data and page as ``scripts/build_leadership_dashboard.py``
(``staffing_tool.leadership_dashboard``); nothing is written to the database.
"""

from datetime import date

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect, render

from .helpers import DB_PATH, _ensure_db


def leadership_dashboard(request):
    """Interactive page in the app; ``?download=1`` saves one file to email."""
    _ensure_db()
    if not DB_PATH:
        messages.error(request, "Database is not configured (STAFFING_DB_PATH).")
        return redirect("reports_index")

    from staffing_tool.leadership_dashboard import load_dashboard_data
    from staffing_tool.leadership_dashboard_html import build_html, build_parts

    try:
        payload = load_dashboard_data(DB_PATH)
    except FileNotFoundError as exc:
        messages.error(request, str(exc))
        return redirect("reports_index")
    if not payload["days"]:
        messages.error(
            request,
            "No weeks with saved schedule detail are in the database yet, "
            "so there is nothing to show.",
        )
        return redirect("reports_index")

    if request.GET.get("download"):
        response = HttpResponse(
            build_html(payload), content_type="text/html; charset=utf-8"
        )
        name = f"Clinical_Staffing_Dashboard_{date.today():%Y%m%d}.html"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        return response
    return render(request, "dashboard/leadership_dashboard.html", build_parts(payload))
