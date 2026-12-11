"""Dashboard views package (split from monolithic views.py)."""

from .admin_tools import backup_db, database_backups, restore_db
from .coverage_heatmap import coverage_heatmap
from .daily_export import daily_export_csv, daily_export_page, daily_export_xlsx
from .home import home
from .import_review import import_review
from .import_schedule import import_schedule, import_schedule_manager_export_xlsx
from .leadership_dashboard import leadership_dashboard
from .manager_shifts import (
    manager_requirement_save,
    manager_shifts,
    manager_shifts_export_csv,
    manager_shifts_export_xlsx,
)
from .monthly_report import monthly_report
from .ot_spend import ot_spend_download_html, ot_spend_export_csv, ot_spend_report
from .person_ops import person_ops_export_csv, person_ops_report
from .quarterly_staffing_report import quarterly_staffing_report
from .reports import reports_index
from .settings_views import (
    kpi_thresholds_settings,
    manager_roster_settings,
    settings_index,
    staff_roster_settings,
    training_codes_settings,
    training_groups_settings,
)
from .shift_mix import shift_mix_export_csv, shift_mix_export_xlsx, shift_mix_report
from .staff_exceptions import staff_exceptions_export_csv, staff_exceptions_report
from .staffing_dashboard import (
    staffing_dashboard,
    staffing_dashboard_export_csv,
    staffing_dashboard_export_xlsx,
)
from .training_summary import training_summary_export_csv, training_summary_report
from .week_grid import week_grid
from .weekly_staffing_report import (
    weekly_report_download_html,
    weekly_report_download_pdf,
    weekly_staffing_report,
)
from .weeks import (
    base_totals,
    export_excel,
    week_add,
    week_delete,
    week_edit,
    week_list,
    week_outages,
)

__all__ = [
    "backup_db",
    "database_backups",
    "base_totals",
    "coverage_heatmap",
    "daily_export_csv",
    "daily_export_page",
    "daily_export_xlsx",
    "export_excel",
    "home",
    "import_review",
    "import_schedule",
    "import_schedule_manager_export_xlsx",
    "kpi_thresholds_settings",
    "manager_roster_settings",
    "staff_roster_settings",
    "manager_requirement_save",
    "manager_shifts",
    "manager_shifts_export_csv",
    "manager_shifts_export_xlsx",
    "leadership_dashboard",
    "monthly_report",
    "ot_spend_download_html",
    "ot_spend_export_csv",
    "ot_spend_report",
    "person_ops_export_csv",
    "person_ops_report",
    "quarterly_staffing_report",
    "reports_index",
    "weekly_report_download_html",
    "weekly_report_download_pdf",
    "weekly_staffing_report",
    "restore_db",
    "settings_index",
    "shift_mix_export_csv",
    "shift_mix_export_xlsx",
    "shift_mix_report",
    "staff_exceptions_export_csv",
    "staff_exceptions_report",
    "training_codes_settings",
    "training_groups_settings",
    "staffing_dashboard",
    "staffing_dashboard_export_csv",
    "staffing_dashboard_export_xlsx",
    "training_summary_export_csv",
    "training_summary_report",
    "week_add",
    "week_delete",
    "week_edit",
    "week_grid",
    "week_outages",
    "week_list",
]
