"""Leadership staffing dashboard served from the app (read-only).

Builds the same self-contained page as ``scripts/build_leadership_dashboard.py``
from ``staffing_tool.leadership_dashboard``; nothing is written to the database.
"""

from datetime import date

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect

from .helpers import DB_PATH, _ensure_db


def leadership_dashboard(request):
    """Show the dashboard in the browser; ``?download=1`` saves it as a file to email."""
    _ensure_db()
    if not DB_PATH:
        messages.error(request, "Database is not configured (STAFFING_DB_PATH).")
        return redirect("reports_index")

    from staffing_tool.leadership_dashboard import load_dashboard_data
    from staffing_tool.leadership_dashboard_html import build_html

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

    response = HttpResponse(
        build_html(payload), content_type="text/html; charset=utf-8"
    )
    if request.GET.get("download"):
        name = f"Clinical_Staffing_Dashboard_{date.today():%Y%m%d}.html"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response
