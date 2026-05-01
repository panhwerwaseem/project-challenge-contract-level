"""Write spreadsheet (XLSX + CSV), prediction.json and review packet."""
from __future__ import annotations

import csv
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.pipeline.measure import LineItem


_HEADERS = [
    "ITEM #",
    "FINISH CODE",
    "DESCRIPTION",
    "FLOORING TYPE",
    "QUANTITY",
    "UNIT",
    "WASTE %",
    "QTY w/ WASTE",
    "SOURCE PAGES",
    "FORMULA / CALC",
    "CONFIDENCE",
    "ASSUMPTIONS",
    "WARNINGS",
]


_WASTE = {
    "tile": 0.10,
    "vinyl": 0.20,
    "wood": 0.20,
    "carpet": 0.10,
    "resilient": 0.10,
    "base": 0.10,
    "transition": 0.10,
    "epoxy": 0.05,
    "concrete": 0.05,
}


def _waste_for(category: str) -> float:
    return _WASTE.get(category, 0.10)


def write_xlsx(items: list[LineItem], path: Path, project_name: str = "") -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "FLOORING TAKEOFF"

    title = Font(bold=True, size=14)
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="D9E1F2")
    cat_fill = PatternFill("solid", fgColor="F2F2F2")

    ws["A1"] = "PROJECT:"
    ws["A1"].font = bold
    ws["B1"] = project_name or "TAKEOFF-52 Lovesac Corner Shoppes at Stadium"
    ws["B1"].font = title
    ws["A2"] = "SCOPE:"
    ws["A2"].font = bold
    ws["B2"] = "FLOORING"
    ws["A3"] = "GENERATED:"
    ws["A3"].font = bold
    ws["B3"] = datetime.now().strftime("%Y-%m-%d %H:%M")

    # header row
    head_row = 5
    for i, h in enumerate(_HEADERS, start=1):
        c = ws.cell(row=head_row, column=i, value=h)
        c.font = bold
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # group items by category for readability
    by_cat: dict[str, list[LineItem]] = {}
    for it in items:
        by_cat.setdefault(it.category, []).append(it)

    r = head_row + 1
    for cat in ["tile", "vinyl", "wood", "carpet", "resilient", "epoxy", "concrete", "base", "transition"]:
        if cat not in by_cat:
            continue
        # category header row
        ws.cell(row=r, column=1, value=cat.upper()).font = bold
        for c in range(1, len(_HEADERS) + 1):
            ws.cell(row=r, column=c).fill = cat_fill
        r += 1
        for it in by_cat[cat]:
            waste = _waste_for(it.category)
            qty = it.quantity
            qty_w = round(qty * (1 + waste))
            row_vals = [
                it.item_id,
                it.finish_code,
                it.description[:200],
                it.category,
                qty,
                it.unit,
                round(waste * 100, 1),
                qty_w,
                ", ".join(f"p{p}" for p in it.source_pages),
                it.formula[:300],
                round(it.confidence, 2),
                it.assumptions,
                it.warnings,
            ]
            for ci, val in enumerate(row_vals, start=1):
                ws.cell(row=r, column=ci, value=val)
            r += 1

    # column widths
    widths = [8, 12, 50, 12, 12, 8, 10, 12, 18, 50, 12, 36, 36]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    wb.save(path)
    return path


def write_csv(items: list[LineItem], path: Path) -> Path:
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(_HEADERS)
        for it in items:
            waste = _waste_for(it.category)
            qty = it.quantity
            qty_w = round(qty * (1 + waste))
            w.writerow([
                it.item_id,
                it.finish_code,
                it.description,
                it.category,
                qty,
                it.unit,
                round(waste * 100, 1),
                qty_w,
                ",".join(f"p{p}" for p in it.source_pages),
                it.formula,
                round(it.confidence, 2),
                it.assumptions,
                it.warnings,
            ])
    return path


def write_prediction_json(
    items: list[LineItem],
    regions_payload: list[dict],
    finish_codes_payload: list[dict],
    path: Path,
    project_name: str = "",
) -> Path:
    payload = {
        "project": project_name or "TAKEOFF-52 Lovesac Corner Shoppes at Stadium",
        "scope": "flooring",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "finish_codes": finish_codes_payload,
        "regions": regions_payload,
        "line_items": [it.to_dict() for it in items],
    }
    path.write_text(json.dumps(payload, indent=2))
    return path
