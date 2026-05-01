"""Vision-based page classification.

The text-based classifier in `ingest.py` is fast but noisy. We send a small
batch of low-DPI thumbnails to Claude vision and ask it to label each page
into one of a fixed taxonomy. The result drives which pages we send to the
expensive region-detection step.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.pipeline.ingest import PageRecord
from app.pipeline.vision import call_vision, parse_json

LABELS = [
    "cover",                # cover sheet, project info, no drawing
    "responsibility",       # responsibility schedule
    "site_plan",            # site or building outline
    "demolition_plan",      # existing-to-be-removed
    "construction_plan",    # walls, partitions, room labels (no finishes)
    "finish_plan",          # color/hatch flooring callouts on a floor plan + finish legend
    "fixture_plan",         # furniture / fixture layout
    "rcp",                  # reflected ceiling / lighting
    "power_plan",           # power outlets / electrical-on-floor
    "elevation",            # vertical elevations (interior or storefront)
    "section_detail",       # wall sections, transition details, large-scale details
    "schedule_legend",      # door/window/fixture/finish schedule pages
    "spec_text",            # text-heavy specification body
    "mechanical",
    "plumbing",
    "electrical",
    "structural",
    "other",
]

_CLASSIFY_PROMPT = """You are reviewing pages of a construction document set.
Classify each numbered page into EXACTLY ONE of these labels:

{labels}

Definitions:
- finish_plan: a floor plan that shows where each finish material goes
  (flooring callouts like 1T, 1W, V-1, T-1, color-coded regions, hatching for
  different floor materials). May include a finish legend on the same sheet.
- construction_plan: a floor plan showing wall layout, partitions, room names,
  doors but no finish material callouts.
- demolition_plan: shows existing items to be removed.
- schedule_legend: a sheet that is mostly tables (door schedule, finish
  schedule, fixture schedule) with little or no plan drawing.
- spec_text: pages that are primarily specification body text (paragraphs,
  numbered sections like "SECTION 09 3000").

Return STRICT JSON only:
{{"pages": [{{"page": <int>, "label": "<label>", "is_flooring_relevant": <bool>, "confidence": <0..1>}}]}}

Mark `is_flooring_relevant: true` for any page that helps measure flooring
(finish_plan, construction_plan, finish-schedule legend pages, transition
details, base details, demolition plans showing existing flooring).
"""


def classify_pages_with_vision(
    records: list[PageRecord], *, batch_size: int = 6
) -> list[dict[str, Any]]:
    """Send batches of thumbnails to vision; return one classification per page."""
    out: list[dict[str, Any]] = []
    for batch_start in range(0, len(records), batch_size):
        batch = records[batch_start : batch_start + batch_size]
        prompt = _CLASSIFY_PROMPT.format(labels=", ".join(LABELS))
        prompt += "\n\nPages in this batch (in order):\n"
        for r in batch:
            prompt += f"- Page {r.page_num} (sheet id hint: {r.sheet_id or 'unknown'})\n"
        prompt += (
            "\nReturn classifications for ALL pages in this batch, in order. "
            "JSON only, no prose."
        )
        imgs = [r.thumb_path for r in batch]
        resp = call_vision(prompt, imgs, max_tokens=2048)
        parsed = parse_json(resp)
        if isinstance(parsed, dict) and "pages" in parsed:
            out.extend(parsed["pages"])
    # post-pad if vision missed any (safety)
    seen = {p["page"] for p in out if isinstance(p, dict) and "page" in p}
    for r in records:
        if r.page_num not in seen:
            out.append({
                "page": r.page_num,
                "label": "other",
                "is_flooring_relevant": False,
                "confidence": 0.0,
            })
    return sorted(out, key=lambda p: p["page"])


def apply_classification(records: list[PageRecord], classifications: list[dict[str, Any]]) -> None:
    """Mutate records with the vision label."""
    by_page = {c["page"]: c for c in classifications}
    for r in records:
        c = by_page.get(r.page_num)
        if c:
            r.classification = c.get("label", "other")
            r.notes.append(
                f"vision_relevant={c.get('is_flooring_relevant')} conf={c.get('confidence')}"
            )


def select_relevant_pages(
    records: list[PageRecord],
    classifications: list[dict[str, Any]],
) -> dict[str, list[int]]:
    """Group flooring-relevant pages by label for downstream stages."""
    rel: dict[str, list[int]] = {}
    for c in classifications:
        if not c.get("is_flooring_relevant"):
            continue
        rel.setdefault(c["label"], []).append(c["page"])
    return rel
