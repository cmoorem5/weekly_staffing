"""In-app settings: roster, KPI thresholds, and admin tools hub."""

from django.contrib import messages
from django.db import IntegrityError
from django.shortcuts import redirect, render
from staffing_tool.db import session_scope
from staffing_tool.hire_dates import (
    apply_hire_dates,
    parse_hire_date,
    parse_hire_date_csv,
)
from staffing_tool.models import KpiThreshold, TrainingGroup
from staffing_tool.models import StaffRosterEntry as SaStaffRosterEntry
from staffing_tool.staff_roster import (
    add_roster_entries,
    canonical_display,
    find_roster_duplicate_candidates,
    list_roster_import_weeks,
    merge_roster_entries,
    parse_roster_import_form_key,
    suggest_roster_imports,
)
from staffing_tool.timeutil import utc_now_iso as _utc_now_iso
from staffing_tool.training_days import (
    clean_group_name,
    load_training_groups,
    training_codes_seen,
)

from ..forms import (
    PERCENT_KPI_METRICS,
    KpiThresholdFormSet,
    ManagerRosterAddForm,
    StaffRosterAddForm,
    TrainingCodeAddForm,
)
from ..models import ManagerRosterLastName, StaffRosterEntry
from ..models import TrainingCode as DjangoTrainingCode
from .helpers import (
    DB_PATH,
    FY_AND_PAY_PERIOD_POLICY_NOTE,
    _ensure_db,
    staffing_db_health,
)


def _threshold_to_form_initial(row: KpiThreshold) -> dict[str, object]:
    """Convert DB row to form initial values (percent metrics shown as 0–100)."""
    is_pct = row.metric_name in PERCENT_KPI_METRICS
    scale = 100.0 if is_pct else 1.0

    def _v(val: float | None) -> float | None:
        if val is None:
            return None
        return round(val * scale, 4)

    return {
        "metric_name": row.metric_name,
        "green_min": _v(row.green_min),
        "green_max": _v(row.green_max),
        "yellow_min": _v(row.yellow_min),
        "yellow_max": _v(row.yellow_max),
        "red_min": _v(row.red_min),
        "red_max": _v(row.red_max),
        "higher_is_better": bool(row.higher_is_better),
        "is_percent": is_pct,
    }


def _save_threshold_from_form(form, session) -> None:
    metric = form.cleaned_data["metric_name"]
    is_pct = metric in PERCENT_KPI_METRICS
    scale = 100.0 if is_pct else 1.0

    def _store(key: str) -> float | None:
        val = form.cleaned_data.get(key)
        if val is None or val == "":
            return None
        return float(val) / scale

    row = session.query(KpiThreshold).filter(KpiThreshold.metric_name == metric).first()
    if not row:
        row = KpiThreshold(metric_name=metric)
        session.add(row)
    row.green_min = _store("green_min")
    row.green_max = _store("green_max")
    row.yellow_min = _store("yellow_min")
    row.yellow_max = _store("yellow_max")
    row.red_min = _store("red_min")
    row.red_max = _store("red_max")
    row.higher_is_better = 1 if form.cleaned_data.get("higher_is_better") else 0


def settings_index(request):
    """Settings hub — configuration and database tools."""
    _ensure_db()
    roster_count = 0
    staff_roster_count = 0
    threshold_count = 0
    training_code_count = 0
    if DB_PATH:
        roster_count = ManagerRosterLastName.objects.using("staffing").count()
        staff_roster_count = (
            StaffRosterEntry.objects.using("staffing").filter(active=True).count()
        )
        training_code_count = DjangoTrainingCode.objects.using("staffing").count()
        with session_scope(DB_PATH) as session:
            threshold_count = session.query(KpiThreshold).count()

    setting_cards = [
        {
            "title": "Manager roster",
            "description": (
                "Last names that identify manager rows on imported schedules. "
                "Used for leave exclusion and manager line-shift tracking."
            ),
            "url_name": "manager_roster_settings",
            "meta": f"{roster_count} name{'s' if roster_count != 1 else ''}",
        },
        {
            "title": "Staff roster (RN / Medic / EMT)",
            "description": (
                "Clinical staff on imported schedules. Auto-updated on each "
                "schedule import; deactivate here to stop auto-add."
            ),
            "url_name": "staff_roster_settings",
            "meta": (
                f"{staff_roster_count} active"
                if staff_roster_count
                else "auto-fills on import"
            ),
        },
        {
            "title": "Training codes",
            "description": (
                "Schedule cell values recognized as training/education (EDU, CCT, "
                "Neo Sim, ...) and counted toward each week's training total."
            ),
            "url_name": "training_codes_settings",
            "meta": (
                f"{training_code_count} added"
                if training_code_count
                else "built-ins only"
            ),
        },
        {
            "title": "Training groups",
            "description": (
                "Combine spelling variants of one class (AUDIO and AUDIO TEST) "
                "under a single name in the dashboard's training table."
            ),
            "url_name": "training_groups_settings",
            "meta": "dashboard reporting",
        },
        {
            "title": "KPI thresholds",
            "description": (
                "Green / yellow / red ranges for dashboard RAG status and report targets."
            ),
            "url_name": "kpi_thresholds_settings",
            "meta": f"{threshold_count} metric{'s' if threshold_count != 1 else ''}",
        },
        {
            "title": "Base totals (RW / GR)",
            "description": (
                "Weekly RW and GR unit-day denominators per base. Set once; edit if operational capacity changes."
            ),
            "url_name": "base_totals",
            "meta": "5 bases",
        },
        {
            "title": "Database backups",
            "description": (
                "Browse automatic and manual backups in archive/ and restore any "
                "snapshot with one click (localhost only)."
            ),
            "url_name": "database_backups",
            "meta": "Admin tool",
        },
        {
            "title": "Backup database",
            "description": "Copy staffing.db to archive/ with a timestamp (localhost only).",
            "url_name": "backup_db",
            "meta": "Admin tool",
        },
        {
            "title": "Restore database",
            "description": "Restore staffing.db from a backup in archive/ (localhost only).",
            "url_name": "restore_db",
            "meta": "Admin tool",
        },
    ]

    return render(
        request,
        "dashboard/settings.html",
        {
            "setting_cards": setting_cards,
            "fy_policy_note": FY_AND_PAY_PERIOD_POLICY_NOTE,
            "db_health": staffing_db_health(DB_PATH),
        },
    )


def manager_roster_settings(request):
    """Add or remove manager last names (schedule import roster)."""
    _ensure_db()
    add_form = ManagerRosterAddForm()

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "add":
            add_form = ManagerRosterAddForm(request.POST)
            if add_form.is_valid():
                name = add_form.cleaned_data["last_name"].strip()
                try:
                    ManagerRosterLastName.objects.using("staffing").create(
                        last_name=name
                    )
                    messages.success(request, f"Added {name} to the manager roster.")
                except IntegrityError:
                    messages.error(request, f"{name} is already on the roster.")
                return redirect("manager_roster_settings")
        elif action == "delete":
            raw_id = (request.POST.get("roster_id") or "").strip()
            if raw_id.isdigit():
                deleted, _ = (
                    ManagerRosterLastName.objects.using("staffing")
                    .filter(id=int(raw_id))
                    .delete()
                )
                if deleted:
                    messages.success(request, "Removed name from roster.")
                else:
                    messages.error(request, "Name not found.")
            return redirect("manager_roster_settings")

    roster = list(ManagerRosterLastName.objects.using("staffing").order_by("last_name"))
    return render(
        request,
        "dashboard/manager_roster.html",
        {"roster": roster, "add_form": add_form},
    )


def training_codes_settings(request):
    """Add or remove training/education codes recognized on schedule import."""
    _ensure_db()
    add_form = TrainingCodeAddForm()

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "add":
            add_form = TrainingCodeAddForm(request.POST)
            if add_form.is_valid():
                code = add_form.cleaned_data["code"]
                try:
                    DjangoTrainingCode.objects.using("staffing").create(
                        code=code, created_at=_utc_now_iso()
                    )
                    messages.success(request, f"Added training code {code}.")
                except IntegrityError:
                    messages.error(request, f"{code} is already a training code.")
                return redirect("training_codes_settings")
        elif action == "delete":
            raw_id = (request.POST.get("code_id") or "").strip()
            if raw_id.isdigit():
                deleted, _ = (
                    DjangoTrainingCode.objects.using("staffing")
                    .filter(id=int(raw_id))
                    .delete()
                )
                if deleted:
                    messages.success(request, "Removed training code.")
                else:
                    messages.error(request, "Code not found.")
            return redirect("training_codes_settings")

    codes = list(DjangoTrainingCode.objects.using("staffing").order_by("code"))
    return render(
        request,
        "dashboard/training_codes.html",
        {"codes": codes, "add_form": add_form},
    )


def training_groups_settings(request):
    """Combine spelling variants of a training class under one group name."""
    _ensure_db()
    if request.method == "POST":
        with session_scope(DB_PATH) as session:
            existing = {g.code: g for g in session.query(TrainingGroup).all()}
            changed = 0
            # One spelling per group name, whatever case it was typed in.
            canon = {g.group_name.upper(): g.group_name for g in existing.values()}
            for key, code in request.POST.items():
                if not key.startswith("code_"):
                    continue
                code = code.strip().upper()
                name = clean_group_name(request.POST.get("group_" + key[5:], ""))
                row = existing.get(code)
                if name:
                    name = canon.setdefault(name.upper(), name)
                if name and name != code:
                    if row is None:
                        session.add(TrainingGroup(code=code, group_name=name))
                        changed += 1
                    elif row.group_name != name:
                        row.group_name = name
                        changed += 1
                elif row is not None:
                    session.delete(row)
                    changed += 1
        messages.success(
            request,
            f"Saved training groups ({changed} change{'s' if changed != 1 else ''}).",
        )
        return redirect("training_groups_settings")

    with session_scope(DB_PATH) as session:
        seen = training_codes_seen(session)
        groups = load_training_groups(session)
    rows = [
        {"i": i, "code": code, "total": total, "group": groups.get(code.upper(), "")}
        for i, (code, total) in enumerate(seen)
    ]
    names = sorted({g for g in groups.values()})
    return render(
        request,
        "dashboard/training_groups.html",
        {"rows": rows, "group_names": names, "n_groups": len(names)},
    )


def _staff_roster_import_context(week_start: str | None) -> dict[str, object]:
    """Week list and import suggestions for the staff roster page."""
    if not DB_PATH:
        return {
            "import_weeks": [],
            "selected_import_week": "",
            "import_suggestions": [],
            "import_suggestions_by_role": {"RN": [], "MEDIC": [], "EMT": []},
        }
    with session_scope(DB_PATH) as session:
        weeks = list_roster_import_weeks(session)
        selected = week_start or (weeks[0] if weeks else "")
        suggestions = suggest_roster_imports(session, selected) if selected else []
    by_role: dict[str, list[dict[str, object]]] = {
        "RN": [],
        "MEDIC": [],
        "EMT": [],
    }
    for item in suggestions:
        by_role.setdefault(item.role, []).append(
            {
                "form_key": item.form_key,
                "display": item.display,
                "shift_count": item.shift_count,
            }
        )
    return {
        "import_weeks": weeks,
        "selected_import_week": selected,
        "import_suggestions": suggestions,
        "import_suggestions_by_role": by_role,
    }


def staff_roster_settings(request):
    """Add, deactivate, or reactivate RN / Medic / EMT staff roster entries."""
    _ensure_db()
    add_form = StaffRosterAddForm()
    import_week = (request.GET.get("import_week") or "").strip()

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "import_names":
            import_week = (request.POST.get("import_week") or "").strip()
            import_all = (request.POST.get("import_all") or "").strip() == "1"
            entries: list[tuple[str, str, str]] = []
            if import_all and DB_PATH and import_week:
                with session_scope(DB_PATH) as session:
                    for item in suggest_roster_imports(session, import_week):
                        entries.append((item.role, item.last_name, item.first_name))
            else:
                for key in request.POST.getlist("import_key"):
                    parsed = parse_roster_import_form_key(key)
                    if parsed:
                        entries.append(parsed)
            if not entries:
                messages.warning(
                    request,
                    "No people selected to add. Choose names from the import list.",
                )
            elif not DB_PATH:
                messages.error(request, "Database is not configured.")
            else:
                with session_scope(DB_PATH) as session:
                    added, updated, skipped = add_roster_entries(
                        session,
                        entries,
                        created_at=_utc_now_iso(),
                    )
                if added:
                    messages.success(
                        request,
                        f"Added {added} name{'s' if added != 1 else ''} to the staff roster.",
                    )
                if updated:
                    messages.success(
                        request,
                        f"Filled in the first name on {updated} existing "
                        f"entr{'y' if updated == 1 else 'ies'} instead of adding a duplicate.",
                    )
                if skipped and not added and not updated:
                    messages.warning(
                        request,
                        "Those names are already on the roster.",
                    )
                elif skipped:
                    messages.info(
                        request,
                        f"Skipped {skipped} duplicate name{'s' if skipped != 1 else ''}.",
                    )
            return redirect(
                f"{request.path}?import_week={import_week}"
                if import_week
                else request.path
            )
        if action == "add":
            add_form = StaffRosterAddForm(request.POST)
            if add_form.is_valid():
                last_name = add_form.cleaned_data["last_name"]
                first_name = add_form.cleaned_data["first_name"]
                role = add_form.cleaned_data["role"]
                try:
                    StaffRosterEntry.objects.using("staffing").create(
                        last_name=last_name,
                        first_name=first_name,
                        role=role,
                        active=True,
                        created_at=_utc_now_iso(),
                    )
                    label = f"{last_name}, {first_name}" if first_name else last_name
                    messages.success(
                        request, f"Added {label} ({role}) to the staff roster."
                    )
                except IntegrityError:
                    messages.error(
                        request,
                        f"{last_name} is already on the {role} roster.",
                    )
                return redirect("staff_roster_settings")
        elif action == "deactivate":
            raw_id = (request.POST.get("roster_id") or "").strip()
            if raw_id.isdigit() and DB_PATH:
                entry_id = int(raw_id)
                label = ""
                role = ""
                with session_scope(DB_PATH) as session:
                    row = (
                        session.query(SaStaffRosterEntry)
                        .filter(
                            SaStaffRosterEntry.id == entry_id,
                            SaStaffRosterEntry.active == 1,
                        )
                        .first()
                    )
                    if row:
                        label = canonical_display(row)
                        role = row.role
                        row.active = 0
                if label:
                    messages.success(
                        request,
                        f"Removed {label} ({role}) from the active roster.",
                    )
                else:
                    messages.error(request, "Entry not found or already inactive.")
            elif raw_id.isdigit():
                messages.error(request, "Database is not configured.")
            else:
                messages.error(request, "Invalid roster entry.")
            return redirect("staff_roster_settings")
        elif action == "reactivate":
            raw_id = (request.POST.get("roster_id") or "").strip()
            if raw_id.isdigit() and DB_PATH:
                with session_scope(DB_PATH) as session:
                    updated = (
                        session.query(SaStaffRosterEntry)
                        .filter(
                            SaStaffRosterEntry.id == int(raw_id),
                            SaStaffRosterEntry.active == 0,
                        )
                        .update({SaStaffRosterEntry.active: 1})
                    )
                if updated:
                    messages.success(request, "Reactivated roster entry.")
                else:
                    messages.error(request, "Entry not found.")
            elif raw_id.isdigit():
                messages.error(request, "Database is not configured.")
            return redirect("staff_roster_settings")
        elif action == "import_hire_dates":
            upload = request.FILES.get("hire_date_file")
            if not upload:
                messages.error(request, "Choose a CSV file to upload.")
            elif upload.size > 1_000_000:
                messages.error(request, "That file is too large for a roster CSV.")
            elif not DB_PATH:
                messages.error(request, "Database is not configured.")
            else:
                try:
                    text = upload.read().decode("utf-8-sig")
                except UnicodeDecodeError:
                    text = ""
                    messages.error(
                        request, "Could not read the file. Save it as CSV (UTF-8)."
                    )
                if text:
                    parsed, errors = parse_hire_date_csv(text)
                    for err in errors[:10]:
                        messages.warning(request, err)
                    if len(errors) > 10:
                        messages.warning(request, f"...and {len(errors) - 10} more.")
                    if parsed:
                        with session_scope(DB_PATH) as session:
                            result = apply_hire_dates(session, parsed)
                        messages.success(
                            request,
                            f"Hire dates: {result.updated} updated, "
                            f"{result.unchanged} already current.",
                        )
                        if result.unmatched:
                            messages.warning(
                                request,
                                "Not on the roster ("
                                f"{len(result.unmatched)}): "
                                + "; ".join(result.unmatched[:15])
                                + ("..." if len(result.unmatched) > 15 else ""),
                            )
                        if result.ambiguous:
                            messages.warning(
                                request,
                                "Matched more than one roster entry, skipped ("
                                f"{len(result.ambiguous)}): "
                                + "; ".join(result.ambiguous[:15]),
                            )
            return redirect("staff_roster_settings")
        elif action == "set_hire_date":
            raw_id = (request.POST.get("roster_id") or "").strip()
            raw_date = (request.POST.get("hire_date") or "").strip()
            hired = parse_hire_date(raw_date) if raw_date else None
            if not raw_id.isdigit() or not DB_PATH:
                messages.error(request, "Invalid roster entry.")
            elif raw_date and hired is None:
                messages.error(request, f"Could not read the date '{raw_date}'.")
            else:
                with session_scope(DB_PATH) as session:
                    row = session.get(SaStaffRosterEntry, int(raw_id))
                    if row:
                        row.hire_date = hired.isoformat() if hired else None
                if row:
                    messages.success(request, "Hire date saved.")
                else:
                    messages.error(request, "Entry not found.")
            return redirect("staff_roster_settings")
        elif action == "merge":
            keep_raw = (request.POST.get("keep_id") or "").strip()
            remove_raw = (request.POST.get("remove_id") or "").strip()
            if keep_raw.isdigit() and remove_raw.isdigit() and DB_PATH:
                with session_scope(DB_PATH) as session:
                    ok = merge_roster_entries(
                        session,
                        keep_id=int(keep_raw),
                        remove_id=int(remove_raw),
                    )
                if ok:
                    messages.success(
                        request, "Merged the duplicate into a single roster entry."
                    )
                else:
                    messages.error(request, "Could not merge those entries.")
            elif keep_raw.isdigit() and remove_raw.isdigit():
                messages.error(request, "Database is not configured.")
            else:
                messages.error(request, "Invalid roster entries.")
            return redirect("staff_roster_settings")

    active_rows = list(
        StaffRosterEntry.objects.using("staffing")
        .filter(active=True)
        .order_by("role", "last_name", "first_name")
    )
    inactive_rows = list(
        StaffRosterEntry.objects.using("staffing")
        .filter(active=False)
        .order_by("role", "last_name", "first_name")
    )
    roster_by_role: dict[str, list[dict[str, object]]] = {
        "RN": [],
        "MEDIC": [],
        "EMT": [],
    }
    for row in active_rows:
        roster_by_role.setdefault(row.role, []).append(
            {
                "id": row.id,
                "role": row.role,
                "display": canonical_display(row),
                "last_name": row.last_name,
                "first_name": row.first_name,
                "hire_date": row.hire_date or "",
            }
        )

    duplicate_candidates = []
    if DB_PATH:
        with session_scope(DB_PATH) as session:
            duplicate_candidates = find_roster_duplicate_candidates(session)

    ctx = {
        "add_form": add_form,
        "roster_by_role": roster_by_role,
        "inactive_rows": inactive_rows,
        "active_count": len(active_rows),
        "missing_hire_dates": sum(
            1 for r in active_rows if r.role != "EMT" and not r.hire_date
        ),
        "duplicate_candidates": duplicate_candidates,
    }
    ctx.update(_staff_roster_import_context(import_week or None))
    return render(request, "dashboard/staff_roster.html", ctx)


def kpi_thresholds_settings(request):
    """Edit KPI RAG threshold ranges."""
    _ensure_db()
    if not DB_PATH:
        messages.error(request, "Database is not configured.")
        return redirect("settings_index")

    if request.method == "POST":
        formset = KpiThresholdFormSet(request.POST)
        if formset.is_valid():
            try:
                with session_scope(DB_PATH) as session:
                    for form in formset:
                        if form.cleaned_data.get("metric_name"):
                            _save_threshold_from_form(form, session)
                messages.success(request, "KPI thresholds saved.")
                return redirect("kpi_thresholds_settings")
            except Exception as exc:
                messages.error(request, str(exc))
    else:
        with session_scope(DB_PATH) as session:
            rows = session.query(KpiThreshold).order_by(KpiThreshold.metric_name).all()
        initial = [_threshold_to_form_initial(r) for r in rows]
        formset = KpiThresholdFormSet(initial=initial)

    metric_rows = []
    for form in formset:
        metric_rows.append(
            {
                "form": form,
                "is_percent": form.initial.get("is_percent")
                or form["metric_name"].value() in PERCENT_KPI_METRICS,
            }
        )

    return render(
        request,
        "dashboard/kpi_thresholds.html",
        {"formset": formset, "metric_rows": metric_rows},
    )
