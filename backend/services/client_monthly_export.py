"""Client-wise monthly revenue, cost and margin as an Excel file."""
from __future__ import annotations

import io
from datetime import date
from typing import Any, Dict, List, Optional

import xlsxwriter
from xlsxwriter.utility import xl_range, xl_range_abs, xl_rowcol_to_cell

from backend.services.analytics_service import _month_key, _month_label

METRICS = ("Revenue", "Cost", "Margin", "Margin %")
ALL_CLIENTS = "All clients"
DASH = "–"
# Indian digit grouping (1,23,45,678). Excel allows only two conditions, so
# negatives use ordinary grouping.
INR_FORMAT = r"[>=10000000]##\,##\,##\,##0;[>=100000]##\,##\,##0;#,##0"


def months_to_show(months: List[str], today: Optional[date] = None) -> List[str]:
    """Drop months that have not started yet."""
    current = _month_key(today or date.today())
    return [m for m in months if m <= current]


def build_client_monthly_table(rows: List[Dict[str, Any]], months: List[str]) -> List[Dict[str, Any]]:
    """One entry per client, highest revenue first. Months without business are absent."""
    clients: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        month = row.get("si_month")
        if month not in months:
            continue
        name = " ".join((row.get("client_name") or "").split()) or "—"
        client = clients.setdefault(
            name.casefold(), {"client": name, "revenue": 0.0, "cost": 0.0, "months": {}}
        )
        cell = client["months"].setdefault(month, {"revenue": 0.0, "cost": 0.0})
        for key in ("revenue", "cost"):
            amount = float(row.get(f"{key}_inr") or 0)
            cell[key] = round(cell[key] + amount, 2)
            client[key] = round(client[key] + amount, 2)
    return sorted(clients.values(), key=lambda c: (-c["revenue"], c["client"].casefold()))


def build_client_monthly_workbook(
    rows: List[Dict[str, Any]],
    months: List[str],
    *,
    period: str,
    filters: str = "",
) -> bytes:
    """
    Top block: each client's total for the period. Below it: four columns per month.

    Formulas are written with their results, so previews that do not calculate
    still show the figures.
    """
    table = build_client_monthly_table(rows, months)
    buffer = io.BytesIO()
    book = xlsxwriter.Workbook(buffer, {"in_memory": True})
    sheet = book.add_worksheet("Client monthly")

    title = book.add_format({"bold": True, "font_size": 14})
    note = book.add_format({"font_color": "#6B7280"})
    section = book.add_format({"bold": True, "font_size": 12, "font_color": "#1E3A5F"})
    head = book.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": "#1E3A5F", "border": 1,
                            "border_color": "#D1D5DB", "align": "center", "valign": "vcenter"})

    def body_format(**extra):
        return book.add_format({"border": 1, "border_color": "#D1D5DB", **extra})

    total_look = {"bold": True, "bg_color": "#E8EEF5"}
    styles = {
        is_total: {
            "name": body_format(**look),
            "inr": body_format(num_format=INR_FORMAT, **look),
            "pct": body_format(num_format="0.00%", **look),
            "dash": body_format(align="right", font_color="#9CA3AF", **look),
        }
        for is_total, look in ((False, {}), (True, total_look))
    }

    def write_figures(row, col, revenue_formula, cost_formula, revenue, cost, is_total):
        """Revenue, cost, margin, margin %. Plain amounts are written when there is no formula."""
        style = styles[is_total]
        rev_ref, cost_ref, margin_ref = (xl_rowcol_to_cell(row, col + i) for i in range(3))
        for offset, formula, value in ((0, revenue_formula, revenue), (1, cost_formula, cost)):
            if formula:
                sheet.write_formula(row, col + offset, formula, style["inr"], value)
            else:
                sheet.write_number(row, col + offset, value, style["inr"])
        margin = round(revenue - cost, 2)
        sheet.write_formula(row, col + 2, f"={rev_ref}-{cost_ref}", style["inr"], margin)
        sheet.write_formula(
            row, col + 3, f'=IF({rev_ref}>0,{margin_ref}/{rev_ref},"{DASH}")', style["pct"],
            margin / revenue if revenue > 0 else DASH,
        )

    sheet.write_string(0, 0, "Client-wise monthly revenue, cost and margin", title)
    sheet.write_string(1, 0, f"{period} · Settled jobs only · Amounts in INR", note)
    if filters:
        sheet.write_string(2, 0, filters, note)

    count = len(table)
    top_first = 6
    top_total = top_first + count
    month_first = top_total + 5
    month_total = month_first + count
    last_col = len(months) * len(METRICS)
    metric_row = month_first - 1
    grand = {k: round(sum(c[k] for c in table), 2) for k in ("revenue", "cost")}

    # Totals for the selected period, added up from the monthly columns below.
    sheet.write_string(4, 0, "Total for selected period", section)
    for i, label in enumerate(("Client", *METRICS)):
        sheet.write_string(5, i, label, head)
    metric_labels = xl_range_abs(metric_row, 1, metric_row, last_col)
    for i, client in enumerate([*table, {"client": ALL_CLIENTS, **grand}]):
        row, source, is_total = top_first + i, month_first + i, i == count
        sheet.write_string(row, 0, client["client"], styles[is_total]["name"])
        if is_total:
            formulas = [f"=SUM({xl_range(top_first, c, top_total - 1, c)})" for c in (1, 2)]
        else:
            amounts = xl_range(source, 1, source, last_col)
            formulas = [f'=SUMIF({metric_labels},"{m}",{amounts})' for m in METRICS[:2]]
        write_figures(row, 1, *formulas, client["revenue"], client["cost"], is_total)

    # Month by month.
    sheet.write_string(month_first - 3, 0, "Month by month", section)
    sheet.merge_range(metric_row - 1, 0, metric_row, 0, "Client", head)
    for i, client in enumerate(table):
        sheet.write_string(month_first + i, 0, client["client"], styles[False]["name"])
    sheet.write_string(month_total, 0, ALL_CLIENTS, styles[True]["name"])

    for m, month in enumerate(months):
        col = 1 + m * len(METRICS)
        sheet.merge_range(metric_row - 1, col, metric_row - 1, col + 3, _month_label(month), head)
        for i, label in enumerate(METRICS):
            sheet.write_string(metric_row, col + i, label, head)
        for i, client in enumerate(table):
            cell = client["months"].get(month)
            if cell:
                write_figures(month_first + i, col, None, None, cell["revenue"], cell["cost"], False)
            else:
                for offset in range(len(METRICS)):
                    sheet.write_string(month_first + i, col + offset, DASH, styles[False]["dash"])
        cells = [c["months"][month] for c in table if month in c["months"]]
        sums = [f"=SUM({xl_range(month_first, col + o, month_total - 1, col + o)})" for o in (0, 1)]
        write_figures(
            month_total, col, *sums,
            round(sum(c["revenue"] for c in cells), 2), round(sum(c["cost"] for c in cells), 2), True,
        )

    red = book.add_format({"font_color": "#B91C1C"})
    for first, last, right in ((top_first, top_total, 4), (month_first, month_total, last_col)):
        sheet.conditional_format(first, 1, last, right, {"type": "cell", "criteria": "<", "value": 0, "format": red})

    sheet.set_column(0, 0, 44)
    sheet.set_column(1, max(last_col, 4), 14)
    sheet.freeze_panes(0, 1)
    sheet.set_landscape()
    sheet.fit_to_pages(1, 0)
    book.close()
    return buffer.getvalue()
