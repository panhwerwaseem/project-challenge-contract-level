"""Render PDF pages to PNG and extract text + vector geometry.

We use PyMuPDF (fitz) for both rendering and vector-path extraction so that
later stages (region detection, scale calibration) can reach into the actual
geometry instead of relying on raster only.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import pdfplumber

from app.config import MAX_PAGES, RENDER_DPI


@dataclass
class PageRecord:
    page_num: int                    # 1-indexed
    width_pt: float                  # PDF points (1/72 inch)
    height_pt: float
    image_path: str                  # rendered PNG (full DPI)
    thumb_path: str                  # rendered PNG (low DPI for vision speed)
    text: str
    sheet_id: str | None = None      # e.g. "A101"
    sheet_title: str | None = None   # e.g. "FINISH PLAN"
    drawing_scale: str | None = None # e.g. "1/4\" = 1'-0\""
    classification: str | None = None  # cover / floor_plan / finish_plan / elevation / spec / mep / other
    notes: list[str] = field(default_factory=list)


SHEET_ID_RE = re.compile(r"\b([A-Z]{1,3})[-\s]?(\d{2,4}[A-Z]?)\b")
SCALE_RE = re.compile(r'(\d+\s*/\s*\d+|\d+(?:\.\d+)?)\s*"\s*=\s*\d+\'?\s*-?\s*\d*"?')


def render_pdf(pdf_path: Path, out_dir: Path) -> list[PageRecord]:
    """Render every page of a PDF to PNG (full + thumb) and pull its text."""
    out_dir.mkdir(parents=True, exist_ok=True)
    records: list[PageRecord] = []

    doc = fitz.open(pdf_path)
    n_pages = len(doc) if MAX_PAGES is None else min(len(doc), MAX_PAGES)

    # Try pdfplumber for richer text extraction (it preserves layout slightly better
    # for engineering drawings where fitz sometimes scrambles ordering).
    plumber_pages: list[str] = []
    try:
        with pdfplumber.open(pdf_path) as pl:
            for p in pl.pages[:n_pages]:
                plumber_pages.append(p.extract_text() or "")
    except Exception:
        plumber_pages = [""] * n_pages

    for i in range(n_pages):
        page = doc[i]
        # full-DPI render for marked-drawing output and for vision when needed
        mat = fitz.Matrix(RENDER_DPI / 72.0, RENDER_DPI / 72.0)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        img_path = out_dir / f"page_{i + 1:02d}.png"
        pix.save(img_path)

        # thumb for cheap classification calls
        thumb_mat = fitz.Matrix(110 / 72.0, 110 / 72.0)
        thumb_pix = page.get_pixmap(matrix=thumb_mat, alpha=False)
        thumb_path = out_dir / f"thumb_{i + 1:02d}.png"
        thumb_pix.save(thumb_path)

        text_fitz = page.get_text("text") or ""
        text_plumb = plumber_pages[i] if i < len(plumber_pages) else ""
        # combine — fitz wins for engineering schedules, plumber wins for body specs
        text = text_fitz if len(text_fitz) >= len(text_plumb) else text_plumb

        records.append(
            PageRecord(
                page_num=i + 1,
                width_pt=page.rect.width,
                height_pt=page.rect.height,
                image_path=str(img_path),
                thumb_path=str(thumb_path),
                text=text,
                sheet_id=_guess_sheet_id(text),
                sheet_title=_guess_sheet_title(text),
                drawing_scale=_guess_scale(text),
            )
        )
    doc.close()
    return records


def _guess_sheet_id(text: str) -> str | None:
    """Pull a sheet identifier like 'A101', 'A201', 'M100' from page text."""
    # title block usually puts it near the bottom-right; just scan for the pattern
    candidates = SHEET_ID_RE.findall(text)
    if not candidates:
        return None
    # prefer architectural/finish sheets if present
    flat = [f"{a}{b}" for a, b in candidates]
    for prefer in ("A", "AD", "FP"):
        for c in flat:
            if c.startswith(prefer) and len(c) <= 6:
                return c
    return flat[0] if flat else None


_TITLE_KEYWORDS = [
    ("FINISH SCHEDULE", "finish_schedule"),
    ("FINISH PLAN", "finish_plan"),
    ("FLOOR FINISH", "finish_plan"),
    ("FLOORING PLAN", "finish_plan"),
    ("FLOOR PLAN", "floor_plan"),
    ("REFLECTED CEILING", "rcp"),
    ("DEMOLITION PLAN", "demo_plan"),
    ("DEMO PLAN", "demo_plan"),
    ("STOREFRONT", "elevation"),
    ("ELEVATION", "elevation"),
    ("SECTION", "section"),
    ("MECHANICAL", "mep"),
    ("PLUMBING", "mep"),
    ("ELECTRICAL", "mep"),
    ("LIGHTING", "rcp"),
    ("POWER", "power"),
    ("COVER", "cover"),
    ("RESPONSIBILITY", "schedule"),
    ("SITE PLAN", "site"),
]


def _guess_sheet_title(text: str) -> str | None:
    upper = text.upper()
    for kw, _ in _TITLE_KEYWORDS:
        if kw in upper:
            return kw
    return None


def _guess_scale(text: str) -> str | None:
    m = SCALE_RE.search(text)
    return m.group(0) if m else None


def classify_page_offline(rec: PageRecord) -> str:
    """Fast offline classification using regexes + sheet id heuristics.

    The vision LLM gives a second opinion later, but we use this to avoid
    sending obviously irrelevant pages (e.g. spec text walls) to vision.
    """
    text = rec.text or ""
    upper = text.upper()
    # explicit section spec pages — large body of "SECTION 09 ..." prose
    if "SECTION 0" in upper and len(text) > 8000 and "FINISH" not in upper.split("SECTION")[0][-200:]:
        return "spec"
    for kw, label in _TITLE_KEYWORDS:
        if kw in upper:
            return label
    # fall back on sheet id prefix
    sid = rec.sheet_id or ""
    if sid.startswith(("M", "P", "E")) and not sid.startswith("MP"):
        return "mep"
    if sid.startswith("S"):
        return "structural"
    if sid.startswith("A"):
        return "architectural"
    return "other"


def serialize(records: list[PageRecord], out_path: Path) -> None:
    payload: list[dict[str, Any]] = [asdict(r) for r in records]
    out_path.write_text(json.dumps(payload, indent=2))


def load(out_path: Path) -> list[PageRecord]:
    raw = json.loads(out_path.read_text())
    return [PageRecord(**r) for r in raw]
