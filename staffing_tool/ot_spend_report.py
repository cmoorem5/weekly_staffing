"""Overtime spend: HTML report for sending (Outlook-safe, role level only, no names)."""

from __future__ import annotations

from datetime import date

from .ot_spend import ROLE_LABELS, ROLES
from .ot_spend_data import FyView
from .report_data import STATUS_COLORS, STATUS_TINTS
from .report_html import (
    EM,
    NAVY,
    body_cell,
    chart_img,
    data_table,
    fig_to_png_base64,
    kpi_strip,
    note,
    report_shell,
    section_bar,
)

_LABEL_TO_RAG = {"On target": "Green", "Monitor": "Yellow", "Action needed": "Red"}
ROLE_COLORS = {"RN": "#2A4492", "MEDIC": "#C12126", "EMT": "#8A8896"}
ARROWS = {"up": "&#9650; up", "down": "&#9660; down", "flat": "&#9654; flat", "n/a": EM}


def money(v: float | None) -> str:
    return EM if v is None else f"${v:,.0f}"


def signed_money(v: float | None) -> str:
    if v is None:
        return EM
    return f"{'+' if v >= 0 else '-'}${abs(v):,.0f}"


def fy_name(fy: int) -> str:
    return f"FY{fy % 100:02d}"


def spend_figure(view: FyView):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(7.2, 3.0))
    labels = [r.pay_date.strftime("%m/%d") for r in view.pay_rows]
    xs = list(range(len(labels)))
    bottom = [0.0] * len(labels)
    for role in ROLES:
        vals = [r.roles[role].total for r in view.pay_rows]
        ax.bar(
            xs,
            vals,
            bottom=bottom,
            color=ROLE_COLORS[role],
            label=ROLE_LABELS[role],
            width=0.65,
        )
        bottom = [b + v for b, v in zip(bottom, vals, strict=True)]
    ax.set_xticks(xs, labels)
    ax.set_ylabel("Overtime paid")
    ax.yaxis.set_major_formatter(lambda x, _p: f"${x / 1000:,.0f}k")
    ax.set_title("Overtime paid per pay date", loc="left", fontsize=10, color=NAVY)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(frameon=False, fontsize=8, ncol=3, loc="upper left")
    ax.tick_params(labelsize=8)
    return fig


def build_html(view: FyView, *, generated: date | None = None) -> str:
    generated = generated or date.today()
    fy = fy_name(view.fy)
    thru = view.latest_pay_date.strftime("%b %d, %Y") if view.latest_pay_date else EM
    total_ot = sum(s.total_ot_to_date for s in view.summaries.values())
    last_total = view.pay_rows[-1].total if view.pay_rows else None
    prior_total = view.pay_rows[-2].total if len(view.pay_rows) > 1 else None
    sub = ""
    if last_total is not None and prior_total:
        d = last_total / prior_total - 1
        sub = (
            f"{'&#9650;' if d > 0 else '&#9660;'} {abs(d) * 100:.0f}% vs prior pay date"
        )
    tiles = [
        ("Total overtime, FY to date", money(total_ot)),
        ("Latest pay date", money(last_total), sub),
        ("Pay dates paid", f"{view.paid_count} of {view.total_count}"),
    ]
    parts = [body_cell(kpi_strip(tiles)), section_bar("Overtime paid per pay date")]
    if view.pay_rows:
        parts.append(
            body_cell(
                chart_img(
                    fig_to_png_base64(spend_figure(view)), "Overtime paid per pay date"
                )
            )
        )

    # Pay-date table.
    hdr = ["Pay date"] + [ROLE_LABELS[r] for r in ROLES] + ["Total"]
    rows = [
        [r.pay_date.strftime("%b %d")]
        + [money(r.roles[x].total) for x in ROLES]
        + [money(r.total)]
        for r in view.pay_rows
    ]
    if rows:
        rows.append(
            ["FY to date"]
            + [money(view.summaries[x].total_ot_to_date) for x in ROLES]
            + [money(total_ot)]
        )
        parts.append(
            body_cell(data_table(hdr, rows, right_cols={1, 2, 3, 4}, total_row=True))
        )

    # Budget tracker.
    parts.append(section_bar("Budget"))
    b_hdr = [
        "Role",
        "Spent to date",
        "Budget to date",
        "Over / (under)",
        "Projected year end",
        "Left per pay date",
        "Status",
    ]
    b_rows: list[list[str]] = []
    tints: dict[tuple[int, int], str] = {}
    for i, role in enumerate(ROLES):
        s = view.summaries[role]
        st = s.status
        if not s.has_budget:
            b_rows.append(
                [ROLE_LABELS[role], money(s.actual), EM, EM, EM, EM, "No budget set"]
            )
            continue
        b_rows.append(
            [
                ROLE_LABELS[role],
                money(s.actual),
                money(st.budget_to_date),
                signed_money(st.over_under),
                money(st.projected_year_end),
                money(st.remaining_per_pay_date),
                st.label or EM,
            ]
        )
        rag = _LABEL_TO_RAG.get(st.label or "")
        if rag:
            tints[(i, 6)] = STATUS_TINTS[rag]
            b_rows[-1][6] = (
                f'<span style="color:{STATUS_COLORS[rag]};font-weight:bold;">{st.label}</span>'
            )
    parts.append(
        body_cell(data_table(b_hdr, b_rows, right_cols={1, 2, 3, 4, 5}, cell_bg=tints))
    )
    basis_bits = {s.basis for s in view.summaries.values() if s.has_budget}
    if basis_bits == {"extra"}:
        parts.append(
            body_cell(
                note(
                    "Budget is compared with extra-shift pay only. The pay-date table above is "
                    "all overtime, so it runs higher."
                )
            )
        )
    parts.append(
        body_cell(
            note(
                "Status: On target is at or under budget to date, Monitor is up to 10% over, "
                "Action needed is more than 10% over."
            )
        )
    )

    # Trend.
    t_rows = [
        [
            ROLE_LABELS[r],
            money(view.summaries[r].last_amount),
            money(view.summaries[r].prior_amount),
            ARROWS[view.summaries[r].trend]
            + (
                f" {abs(view.summaries[r].trend_change) * 100:.0f}%"
                if view.summaries[r].trend_change is not None
                else ""
            ),
        ]
        for r in ROLES
    ]
    parts.append(section_bar("Direction"))
    parts.append(
        body_cell(
            data_table(
                ["Role", "Latest", "Prior", "Last 3 vs prior 3 pay dates"],
                t_rows,
                right_cols={1, 2},
            )
        )
    )

    # History.
    h_hdr = ["Fiscal year"] + [f"{ROLE_LABELS[r]} extra shift" for r in ROLES]
    h_rows = []
    for h in view.history:
        h_rows.append(
            [fy_name(h["fy"]) + (" to date" if h["fy"] == view.fy else "")]
            + [money(h["roles"][r]["extra_shift"]) for r in ROLES]
        )
    parts.append(section_bar("History"))
    parts.append(body_cell(data_table(h_hdr, h_rows, right_cols={1, 2, 3})))

    return report_shell(
        title="Overtime Spend",
        subtitle=f"{fy} through pay date {thru}",
        meta=f"Generated {generated.strftime('%b %d, %Y')}",
        body="\n".join(parts),
        doc_title=f"Overtime Spend {fy}",
    )
