"""Score predicted line items vs the human/gold XLSX.

The gold XLSX has free-text descriptions with codes embedded (e.g. "V-1: 12"x12"
... Vinyl Composition Tile") plus a quantity and unit. We:
  1. Parse rows into a clean list of (code, description, qty, unit).
  2. Match each predicted line item to a gold row using (a) exact code prefix,
     (b) fuzzy description match, (c) unit + category compatibility.
  3. Compute per-row accuracy = max(0, 1 - |pred - gold| / gold).
  4. Compute overall accuracy three ways:
     - SF-only weighted (since SF is the dominant scope)
     - LF-only weighted
     - simple average of per-row accuracies
  5. Write `score_report.md` summarizing matches, misses, extras, and overall %.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from openpyxl import load_workbook
from rapidfuzz import fuzz

from app.pipeline.measure import LineItem


@dataclass
class GoldRow:
    raw_idx: int
    code: str | None
    description: str
    quantity: float
    unit: str


@dataclass
class Match:
    pred: LineItem | None
    gold: GoldRow | None
    accuracy: float          # 0..1
    notes: str = ""


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


_CODE_RE = re.compile(r"^([A-Z]{1,3}-?\d+[A-Z]?)\s*[:\-]")


def _extract_code(desc: str) -> str | None:
    desc = _clean(desc)
    m = _CODE_RE.match(desc)
    if m:
        return _normalize_code(m.group(1))
    return None


def _normalize_code(code: str) -> str:
    """Normalize a finish code so that V1, V-1, V 1, 1V all map to the same key.

    The drawing prints codes like "V1" / "T1" / "W1". The gold spreadsheet
    writes them as "V-1" / "T-1" / "W-1". We canonicalize to "<LETTER><DIGITS>"
    with no separator and no leading digit.
    """
    if not code:
        return ""
    s = re.sub(r"[^A-Za-z0-9]", "", code).upper()
    # if leading digit (e.g. "1V") swap to "V1"
    m = re.match(r"^(\d+)([A-Z]+)(\d*)$", s)
    if m:
        s = m.group(2) + m.group(1) + m.group(3)
    return s


def parse_gold(xlsx_path: Path) -> list[GoldRow]:
    wb = load_workbook(xlsx_path, data_only=True)
    ws = wb.active
    rows: list[GoldRow] = []

    headers: list[str] = []
    header_row_idx: int | None = None
    for i, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if any((c and isinstance(c, str) and c.strip().upper() == "ITEM #") for c in row):
            headers = [str(c or "").strip().upper() for c in row]
            header_row_idx = i
            break
    if header_row_idx is None:
        return rows

    col = {h: idx for idx, h in enumerate(headers)}
    item_col = col.get("ITEM #")
    desc_col = col.get("DESCRIPTION")
    qty_col = col.get("QUANTITY")
    unit_col = col.get("UNIT")

    for ridx, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if ridx <= header_row_idx:
            continue
        if not row:
            continue
        item = row[item_col] if item_col is not None else None
        desc = row[desc_col] if desc_col is not None else None
        qty = row[qty_col] if qty_col is not None else None
        unit = row[unit_col] if unit_col is not None else None
        if not isinstance(item, (int, float)):
            continue
        try:
            q = float(qty) if qty is not None else 0.0
        except (TypeError, ValueError):
            continue
        d = _clean(str(desc or ""))
        u = _clean(str(unit or ""))
        if u.upper() in ("EA", "LS"):
            # skip non-measured general items unless we want to credit them
            pass
        rows.append(GoldRow(raw_idx=int(item), code=_extract_code(d), description=d, quantity=q, unit=u))
    return rows


def _is_floor_unit(u: str) -> bool:
    return u.upper().strip() in ("SF", "SQ FT", "FT", "LF")


def _unit_compatible(pred_unit: str, gold_unit: str) -> bool:
    pu, gu = pred_unit.upper(), gold_unit.upper()
    if pu == gu:
        return True
    if {pu, gu} <= {"FT", "LF"}:
        return True
    return False


def _score(pred_q: float, gold_q: float) -> float:
    if gold_q <= 0:
        return 0.0
    err = abs(pred_q - gold_q) / gold_q
    return max(0.0, 1.0 - err)


def match_items(preds: list[LineItem], gold: list[GoldRow]) -> list[Match]:
    matches: list[Match] = []
    used_gold: set[int] = set()
    used_pred: set[int] = set()

    # Pass 1: exact code match (normalized so V1/V-1/1V all match)
    for pi, p in enumerate(preds):
        pcode = _normalize_code(p.finish_code or "")
        if not pcode:
            continue
        for gi, g in enumerate(gold):
            if gi in used_gold:
                continue
            gcode = _normalize_code(g.code or "")
            if gcode and gcode == pcode and _unit_compatible(p.unit, g.unit):
                matches.append(Match(pred=p, gold=g, accuracy=_score(p.quantity, g.quantity), notes="exact code match"))
                used_gold.add(gi)
                used_pred.add(pi)
                break

    # Pass 2: fuzzy description match within compatible unit
    for pi, p in enumerate(preds):
        if pi in used_pred:
            continue
        best_gi, best_score = -1, 0
        for gi, g in enumerate(gold):
            if gi in used_gold:
                continue
            if not _unit_compatible(p.unit, g.unit):
                continue
            s = fuzz.token_set_ratio(p.description, g.description)
            if s > best_score:
                best_gi, best_score = gi, s
        if best_gi >= 0 and best_score >= 55:
            g = gold[best_gi]
            matches.append(Match(pred=p, gold=g, accuracy=_score(p.quantity, g.quantity), notes=f"fuzzy match ({best_score})"))
            used_gold.add(best_gi)
            used_pred.add(pi)

    # Misses (gold without prediction)
    for gi, g in enumerate(gold):
        if gi in used_gold:
            continue
        # only count missed gold rows that ARE measurement rows (SF/FT/LF)
        if not _is_floor_unit(g.unit):
            continue
        matches.append(Match(pred=None, gold=g, accuracy=0.0, notes="MISSED — predicted nothing"))

    # Extras (predicted with no gold)
    for pi, p in enumerate(preds):
        if pi in used_pred:
            continue
        matches.append(Match(pred=p, gold=None, accuracy=0.0, notes="EXTRA — not in gold"))

    return matches


def summarize(matches: list[Match]) -> dict:
    sf_matches = [m for m in matches if m.gold and m.gold.unit.upper() == "SF" and m.pred]
    lf_matches = [m for m in matches if m.gold and m.gold.unit.upper() in ("FT", "LF") and m.pred]

    def w(items: list[Match]) -> float:
        if not items:
            return 0.0
        wsum = sum(m.gold.quantity for m in items)
        if wsum <= 0:
            return 0.0
        return sum(m.accuracy * m.gold.quantity for m in items) / wsum

    overall_sf = w(sf_matches)
    overall_lf = w(lf_matches)
    all_matched = [m for m in matches if m.pred and m.gold]
    simple_avg = sum(m.accuracy for m in all_matched) / max(1, len(all_matched))

    # Combined: SF dominant since it's the bulk of the scope
    combined = (overall_sf * 0.7) + (overall_lf * 0.3) if (sf_matches or lf_matches) else simple_avg

    return {
        "overall_combined": round(combined * 100, 1),
        "sf_weighted": round(overall_sf * 100, 1),
        "lf_weighted": round(overall_lf * 100, 1),
        "simple_average": round(simple_avg * 100, 1),
        "n_matched": len(all_matched),
        "n_missed": sum(1 for m in matches if m.gold and not m.pred),
        "n_extra": sum(1 for m in matches if m.pred and not m.gold),
        "passes_75": combined >= 0.75,
    }


def write_report(matches: list[Match], summary: dict, out_path: Path) -> Path:
    lines: list[str] = []
    lines.append("# Flooring Takeoff — Score Report\n")
    lines.append(f"**Overall accuracy (combined SF/LF, SF-weighted 70/30):** **{summary['overall_combined']}%**")
    lines.append(f"- SF-weighted accuracy: {summary['sf_weighted']}%")
    lines.append(f"- LF-weighted accuracy: {summary['lf_weighted']}%")
    lines.append(f"- Simple average over matched rows: {summary['simple_average']}%")
    lines.append(f"- Matched: {summary['n_matched']}  ·  Missed: {summary['n_missed']}  ·  Extra: {summary['n_extra']}")
    lines.append(f"- **75% target:** {'PASSED ✅' if summary['passes_75'] else 'NOT REACHED ❌'}\n")

    lines.append("## Matched line items\n")
    lines.append("| Pred Code | Description | Pred Qty | Gold Qty | Unit | Accuracy | Notes |")
    lines.append("|---|---|---:|---:|---|---:|---|")
    for m in matches:
        if m.pred and m.gold:
            lines.append(
                f"| {m.pred.finish_code} | {m.pred.description[:80]} | {m.pred.quantity:.2f} | {m.gold.quantity:.2f} | {m.gold.unit} | {m.accuracy*100:.1f}% | {m.notes} |"
            )

    misses = [m for m in matches if m.gold and not m.pred]
    if misses:
        lines.append("\n## Missed (in gold, not predicted)\n")
        lines.append("| Code | Description | Gold Qty | Unit |")
        lines.append("|---|---|---:|---|")
        for m in misses:
            lines.append(
                f"| {m.gold.code or ''} | {m.gold.description[:80]} | {m.gold.quantity:.2f} | {m.gold.unit} |"
            )

    extras = [m for m in matches if m.pred and not m.gold]
    if extras:
        lines.append("\n## Extra (predicted, not in gold)\n")
        lines.append("| Code | Description | Pred Qty | Unit |")
        lines.append("|---|---|---:|---|")
        for m in extras:
            lines.append(
                f"| {m.pred.finish_code} | {m.pred.description[:80]} | {m.pred.quantity:.2f} | {m.pred.unit} |"
            )

    out_path.write_text("\n".join(lines))
    return out_path


def evaluate(
    preds: list[LineItem],
    gold_xlsx: Path,
    out_dir: Path,
) -> tuple[dict, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    gold = parse_gold(gold_xlsx)
    matches = match_items(preds, gold)
    summary = summarize(matches)

    (out_dir / "score_summary.json").write_text(json.dumps(summary, indent=2))
    report_path = write_report(matches, summary, out_dir / "score_report.md")
    return summary, report_path
