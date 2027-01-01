"""Client-wise monthly Excel: grouping, totals and the written workbook (no database)."""
from __future__ import annotations

import io
import re
import unittest
import zipfile
from datetime import date
from xml.etree import ElementTree

from backend.services.client_monthly_export import (
    build_client_monthly_table,
    build_client_monthly_workbook,
    months_to_show,
)

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _row(client, month, revenue, cost):
    return {"client_name": client, "si_month": month, "revenue_inr": revenue, "cost_inr": cost}


ROWS = [
    _row("Small Co", "2026-11", 100.0, 120.0),
    _row("Big Co", "2026-10", 1000.0, 900.0),
    _row("BIG  CO ", "2026-10", 500.0, 450.0),
    _row("Big Co", "2026-11", 2000.0, 1000.0),
]
MONTHS = ["2026-10", "2026-11"]


def _cells(content):
    """{'A1': (formula or None, value)} from the first sheet."""
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        strings = [
            "".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t"))
            for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml"))
        ]
        sheet = ElementTree.fromstring(z.read("xl/worksheets/sheet1.xml"))
    out = {}
    for c in sheet.iter(f"{{{NS['m']}}}c"):
        v, f = c.find("m:v", NS), c.find("m:f", NS)
        value = v.text if v is not None else None
        if c.get("t") == "s":
            value = strings[int(value)]
        elif c.get("t") is None and value is not None:
            value = float(value)
        out[c.get("r")] = (f.text if f is not None else None, value)
    return out


def _rows_labelled(cells, label):
    return sorted(int(ref[1:]) for ref, (_, v) in cells.items() if re.fullmatch(r"A\d+", ref) and v == label)


class TableTests(unittest.TestCase):
    def test_same_client_with_different_spacing_or_case_is_one_client(self):
        table = build_client_monthly_table(ROWS, MONTHS)
        self.assertEqual([c["client"] for c in table], ["Big Co", "Small Co"])
        self.assertEqual(table[0]["months"]["2026-10"], {"revenue": 1500.0, "cost": 1350.0})

    def test_highest_revenue_first(self):
        table = build_client_monthly_table(list(reversed(ROWS)), MONTHS)
        self.assertEqual(table[0]["revenue"], 3500.0)

    def test_month_without_business_is_absent_not_zero(self):
        table = build_client_monthly_table(ROWS, MONTHS)
        self.assertNotIn("2026-10", table[1]["months"])

    def test_rows_outside_the_months_are_ignored(self):
        table = build_client_monthly_table(ROWS, ["2026-10"])
        self.assertEqual([c["client"] for c in table], ["Big Co"])

    def test_future_months_are_left_out(self):
        months = ["2026-11", "2026-12", "2027-01", "2027-02"]
        self.assertEqual(months_to_show(months, date(2026, 12, 5)), ["2026-11", "2026-12"])


class WorkbookTests(unittest.TestCase):
    def setUp(self):
        self.cells = _cells(build_client_monthly_workbook(ROWS, MONTHS, period="Oct 2026 – Nov 2026"))

    def test_top_block_has_each_client_then_all_clients(self):
        top = _rows_labelled(self.cells, "Big Co")[0]
        self.assertEqual(self.cells[f"A{top + 1}"][1], "Small Co")
        self.assertEqual(self.cells[f"A{top + 2}"][1], "All clients")
        self.assertEqual([self.cells[f"{c}{top}"][1] for c in "BCD"], [3500.0, 2350.0, 1150.0])
        self.assertEqual([self.cells[f"{c}{top + 2}"][1] for c in "BCD"], [3600.0, 2470.0, 1130.0])

    def test_margin_pct_uses_totals_not_an_average_of_months(self):
        top = _rows_labelled(self.cells, "All clients")[0]
        self.assertAlmostEqual(self.cells[f"E{top}"][1], 1130.0 / 3600.0)

    def test_each_month_has_its_own_four_columns(self):
        row = _rows_labelled(self.cells, "Big Co")[1]
        self.assertEqual([self.cells[f"{c}{row}"][1] for c in "BCD"], [1500.0, 1350.0, 150.0])
        self.assertEqual([self.cells[f"{c}{row}"][1] for c in "FGH"], [2000.0, 1000.0, 1000.0])
        self.assertAlmostEqual(self.cells[f"I{row}"][1], 0.5)

    def test_totals_and_margins_are_formulas(self):
        top = _rows_labelled(self.cells, "Big Co")[0]
        total = _rows_labelled(self.cells, "All clients")[1]
        for ref in (f"B{top}", f"D{top}", f"E{top}", f"B{total}", f"D{total}", f"I{total}"):
            self.assertIsNotNone(self.cells[ref][0], ref)

    def test_month_without_business_shows_dashes(self):
        row = _rows_labelled(self.cells, "Small Co")[1]
        self.assertEqual([self.cells[f"{c}{row}"][1] for c in "BCDE"], ["–"] * 4)

    def test_client_name_is_never_run_as_a_formula(self):
        cells = _cells(build_client_monthly_workbook(
            [_row("=1+1", "2026-10", 10.0, 5.0)], ["2026-10"], period="Oct 2026"))
        self.assertTrue(_rows_labelled(cells, "=1+1"))


if __name__ == "__main__":
    unittest.main()
