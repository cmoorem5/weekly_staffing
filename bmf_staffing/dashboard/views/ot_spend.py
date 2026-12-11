"""Overtime spend: dollars per pay date, budget tracking, history (staff + sendable report)."""

import csv
import io
import os
import tempfile
from datetime import date

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods
from staffing_tool.db import session_scope
from staffing_tool.ot_spend import (
    ROLE_LABELS,
    ROLES,
    fy_for_pay_date,
    parse_ot_workbook,
)
from staffing_tool.ot_spend_data import (
    apply_workbook,
    known_fys,
    load_fy_view,
    person_rows,
    set_budget,
)
from staffing_tool.ot_spend_report import build_html, fy_name

from .helpers import DB_PATH, _ensure_db, backup_staffing_db_before_write


def _parse_money(raw: str | None) -> float | None:
    txt = (raw or "").replace("$", "").replace(",", "").strip()
    if not txt:
        return None
    return float(txt)


def _pick_fy(request, fys: list[int]) -> int:
    raw = (request.GET.get("fy") or request.POST.get("fy") or "").strip()
    if raw.isdigit():
        return int(raw)
    return fys[-1] if fys else fy_for_pay_date(date.today())


def _handle_upload(request) -> None:
    upload = request.FILES.get("workbook")
    if upload is None or not upload.name.lower().endswith((".xlsx", ".xlsm")):
        messages.error(request, "Choose the overtime workbook (.xlsx).")
        return
    fd, tmp = tempfile.mkstemp(suffix=".xlsx")
    try:
        with os.fdopen(fd, "wb") as fh:
            for chunk in upload.chunks():
                fh.write(chunk)
        try:
            parsed = parse_ot_workbook(tmp)
        except ValueError as exc:
            messages.error(request, str(exc))
            return
        if not parsed.pay_periods:
            messages.error(request, "No pay dates found on the 'Extra pay by PP' tab.")
            return
        backup_staffing_db_before_write()
        with session_scope(DB_PATH) as session:
            result = apply_workbook(session, parsed)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    last = parsed.pay_dates[-1].strftime("%b %d, %Y")
    messages.success(
        request,
        f"Imported {result.pay_dates} pay dates through {last}, "
        f"{result.budget_rows} budget lines and {result.person_rows} per-person amounts.",
    )
    for w in parsed.warnings:
        messages.warning(request, w)


def _handle_budget(request) -> None:
    try:
        fy = int(request.POST.get("fy", ""))
        role = request.POST.get("role", "")
        annual = _parse_money(request.POST.get("annual"))
        biweekly = _parse_money(request.POST.get("biweekly"))
    except ValueError:
        messages.error(request, "Enter budget amounts as numbers.")
        return
    if role not in ROLES:
        messages.error(request, "Unknown role.")
        return
    with session_scope(DB_PATH) as session:
        set_budget(session, fy, role, annual=annual, biweekly=biweekly)
    messages.success(request, f"{ROLE_LABELS[role]} budget saved for {fy_name(fy)}.")


@require_http_methods(["GET", "POST"])
def ot_spend_report(request):
    _ensure_db()
    if not DB_PATH:
        raise Http404("Database is not configured (STAFFING_DB_PATH).")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "upload":
            _handle_upload(request)
        elif action == "save_budget":
            _handle_budget(request)
        fy = request.POST.get("fy", "")
        return redirect(f"{request.path}?fy={fy}" if fy.isdigit() else request.path)

    basis = "total" if request.GET.get("basis") == "total" else "extra"
    show_names = request.GET.get("names") == "1"
    with session_scope(DB_PATH) as session:
        fys = known_fys(session)
        fy = _pick_fy(request, fys)
        view = load_fy_view(session, fy, basis)
        people = person_rows(session, fy) if show_names else []
        budget_rows = {
            r: (
                view.summaries[r].status.annual_budget,
                view.summaries[r].status.budget_to_date,
            )
            for r in ROLES
        }
    for h in view.history:
        h["name"] = fy_name(h["fy"])
    fy_options = sorted(set(fys) | {fy}, reverse=True)

    chart = {
        "labels": [r.pay_date.strftime("%m/%d") for r in view.pay_rows],
        "roles": [
            {
                "key": role,
                "label": ROLE_LABELS[role],
                "values": [round(r.roles[role].total, 2) for r in view.pay_rows],
            }
            for role in ROLES
        ],
        "perShift": [
            {
                "label": ROLE_LABELS[role],
                "values": [
                    None
                    if r.roles[role].per_shift is None
                    else round(r.roles[role].per_shift, 2)
                    for r in view.pay_rows
                ],
            }
            for role in ROLES
        ],
    }
    cards = [
        {"role": role, "label": ROLE_LABELS[role], "s": view.summaries[role]}
        for role in ROLES
    ]
    return render(
        request,
        "dashboard/ot_spend.html",
        {
            "fy": fy,
            "fy_name": fy_name(fy),
            "fy_options": [(f, fy_name(f)) for f in fy_options],
            "view": view,
            "cards": cards,
            "basis": basis,
            "chart": chart,
            "show_names": show_names,
            "people": people,
            "role_labels": ROLE_LABELS,
            "budget_rows": budget_rows,
            "total_ot": sum(s.total_ot_to_date for s in view.summaries.values()),
            "has_data": bool(view.pay_rows),
        },
    )


def _view_for_request(request):
    _ensure_db()
    if not DB_PATH:
        raise Http404("Database is not configured (STAFFING_DB_PATH).")
    basis = "total" if request.GET.get("basis") == "total" else "extra"
    with session_scope(DB_PATH) as session:
        fy = _pick_fy(request, known_fys(session))
        return load_fy_view(session, fy, basis)


def ot_spend_export_csv(request):
    view = _view_for_request(request)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(
        ["Pay date", "Work period start", "Work period end"]
        + [f"{ROLE_LABELS[r]} total OT" for r in ROLES]
        + [f"{ROLE_LABELS[r]} OT shifts" for r in ROLES]
        + ["Total"]
    )
    for r in view.pay_rows:
        w.writerow(
            [r.pay_date.isoformat(), r.work_start.isoformat(), r.work_end.isoformat()]
            + [f"{r.roles[x].total:.2f}" for x in ROLES]
            + [
                "" if r.roles[x].ot_shifts is None else r.roles[x].ot_shifts
                for x in ROLES
            ]
            + [f"{r.total:.2f}"]
        )
    resp = HttpResponse(
        out.getvalue().encode("utf-8-sig"), content_type="text/csv; charset=utf-8"
    )
    resp["Content-Disposition"] = (
        f'attachment; filename="overtime_spend_{fy_name(view.fy)}.csv"'
    )
    return resp


def ot_spend_download_html(request):
    view = _view_for_request(request)
    if not view.pay_rows:
        raise Http404("No overtime pay dates imported for this fiscal year.")
    resp = HttpResponse(build_html(view), content_type="text/html; charset=utf-8")
    resp["Content-Disposition"] = (
        f'attachment; filename="overtime_spend_{fy_name(view.fy)}.html"'
    )
    return resp


def ot_spend_panel() -> dict | None:
    """Role-level OT spend for the Staffing dashboard: latest money FY, or None with no data."""
    if not DB_PATH:
        return None
    with session_scope(DB_PATH) as session:
        fys = known_fys(session)
        if not fys:
            return None
        view = load_fy_view(session, fys[-1], "extra")
    if not view.pay_rows:
        return None
    return {
        "fy_name": fy_name(view.fy),
        "fy": view.fy,
        "through": view.latest_pay_date,
        "paid_count": view.paid_count,
        "total_count": view.total_count,
        "total_ot": sum(s.total_ot_to_date for s in view.summaries.values()),
        "last_total": view.pay_rows[-1].total,
        "cards": [
            {"role": r, "label": ROLE_LABELS[r], "s": view.summaries[r]} for r in ROLES
        ],
        "chart": {
            "labels": [r.pay_date.strftime("%m/%d") for r in view.pay_rows],
            "roles": [
                {
                    "key": r,
                    "label": ROLE_LABELS[r],
                    "values": [round(p.roles[r].total, 2) for p in view.pay_rows],
                }
                for r in ROLES
            ],
        },
    }
