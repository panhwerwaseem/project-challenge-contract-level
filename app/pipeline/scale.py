"""Compute pixels->feet scale for each finish-plan page.

Two scale sources, in priority order:

1. **Deterministic** — the printed drawing scale (e.g. "1/4\" = 1'-0\"") combined
   with the rendered DPI gives an exact pixels-per-foot conversion. The full
   page width × height in feet is then `image_size_px / pixels_per_foot`. This
   is the most reliable source because it does not depend on the model picking
   pixel-perfect dimension-line endpoints.

2. **Model-detected scale references** — fallback when the drawing scale is
   unreadable. The model returns two endpoints + a feet value; we take the
   median across multiple references to be robust against one-off mistakes.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from statistics import median

from app.pipeline.ingest import PageRecord
from app.pipeline.regions import ScaleReference


@dataclass
class PageScale:
    page: int
    feet_per_norm_x: float
    feet_per_norm_y: float
    n_refs: int
    confidence: float          # 0..1, lower if refs disagree


def _norm_distance(p1: list[float], p2: list[float]) -> tuple[float, float, float]:
    """Return (delta_x, delta_y, distance) all in normalized units."""
    dx = abs(p2[0] - p1[0])
    dy = abs(p2[1] - p1[1])
    d = math.hypot(dx, dy)
    return dx, dy, d


def calibrate_page(refs: list[ScaleReference], page: int) -> PageScale | None:
    """Compute scale for a page from its scale references."""
    page_refs = [r for r in refs if r.page == page and r.feet > 0]
    if not page_refs:
        return None

    # We want feet/normalized-unit. For each reference we compute:
    #   feet / |dx|  (when reference is mostly horizontal)
    #   feet / |dy|  (when reference is mostly vertical)
    # Then take medians per axis.
    fx_estimates: list[float] = []
    fy_estimates: list[float] = []
    diag_estimates: list[float] = []
    for r in page_refs:
        dx, dy, d = _norm_distance(r.p1, r.p2)
        if d == 0:
            continue
        if dx >= dy * 2.5 and dx > 1e-3:
            fx_estimates.append(r.feet / dx)
        elif dy >= dx * 2.5 and dy > 1e-3:
            fy_estimates.append(r.feet / dy)
        else:
            # diagonal — useful only if we don't have axis-aligned refs
            diag_estimates.append(r.feet / d)

    if not fx_estimates and diag_estimates:
        fx_estimates = diag_estimates
    if not fy_estimates and diag_estimates:
        fy_estimates = diag_estimates
    if not fx_estimates and fy_estimates:
        fx_estimates = list(fy_estimates)
    if not fy_estimates and fx_estimates:
        fy_estimates = list(fx_estimates)

    if not fx_estimates and not fy_estimates:
        return None

    fx = median(fx_estimates) if fx_estimates else median(fy_estimates)
    fy = median(fy_estimates) if fy_estimates else median(fx_estimates)

    # Confidence: lower spread = higher confidence
    def spread(arr: list[float]) -> float:
        if len(arr) < 2:
            return 0.0
        m = median(arr)
        if m == 0:
            return 1.0
        return max(abs(v - m) / m for v in arr)

    conf = max(0.0, 1.0 - 0.5 * (spread(fx_estimates) + spread(fy_estimates)))
    return PageScale(
        page=page,
        feet_per_norm_x=fx,
        feet_per_norm_y=fy,
        n_refs=len(page_refs),
        confidence=conf,
    )


def calibrate_all(refs: list[ScaleReference]) -> dict[int, PageScale]:
    pages = {r.page for r in refs}
    out: dict[int, PageScale] = {}
    for p in pages:
        sc = calibrate_page(refs, p)
        if sc:
            out[p] = sc
    return out


# ---- Deterministic calibration from drawing-scale notation -------------------
_SCALE_PATTERN = re.compile(
    r"""
    (?P<num>\d+)?                  # numerator (e.g. 1)
    \s*/\s*
    (?P<den>\d+)?                  # denominator (e.g. 4)
    | (?P<whole>\d+(?:\.\d+)?)     # OR a whole/decimal number
    """,
    re.VERBOSE,
)


def parse_drawing_scale(text: str) -> float | None:
    """Parse a drawing-scale string and return INCHES_ON_PAPER per FOOT in world.

    Examples:
      '1/4" = 1\\'-0"'  → 0.25       (1/4 inch on paper = 1 ft real)
      '3/8" = 1\\'-0"'  → 0.375
      '1/2"=1\\'-0"'   → 0.5
      '6"=1\\'-0"'     → 6.0
    Returns None if parsing fails.
    """
    if not text:
        return None
    # Look for "<number>" before the equals sign
    m = re.search(r"""(\d+\s*/\s*\d+|\d+(?:\.\d+)?)\s*"\s*=""", text)
    if not m:
        return None
    raw = m.group(1).strip()
    if "/" in raw:
        a, b = raw.split("/")
        try:
            return float(a.strip()) / float(b.strip())
        except (ValueError, ZeroDivisionError):
            return None
    try:
        return float(raw)
    except ValueError:
        return None


def deterministic_scale(
    page: PageRecord, render_dpi: int
) -> PageScale | None:
    """Compute scale from the page's printed drawing scale + render DPI.

    The polygon vertices we measure are in image-normalized coords [0..1].
    To convert a polygon span in normalized units to feet:

        pixels = norm * image_size_px
        feet   = pixels * (1 inch / DPI px) * (1 ft / paper_inches_per_foot)

    where paper_inches_per_foot is the value parsed from the drawing scale
    (e.g. 0.25 for 1/4"=1'-0"). Therefore:

        feet_per_norm = image_size_px / DPI / paper_inches_per_foot
                      = image_size_px / (DPI * paper_inches_per_foot)
    """
    inches_per_ft = parse_drawing_scale(page.drawing_scale or "")
    if not inches_per_ft or inches_per_ft <= 0:
        return None

    img_w_in = page.width_pt / 72.0
    img_h_in = page.height_pt / 72.0
    img_w_px = img_w_in * render_dpi
    img_h_px = img_h_in * render_dpi
    feet_per_norm_x = img_w_px / (render_dpi * inches_per_ft)
    feet_per_norm_y = img_h_px / (render_dpi * inches_per_ft)
    return PageScale(
        page=page.page_num,
        feet_per_norm_x=feet_per_norm_x,
        feet_per_norm_y=feet_per_norm_y,
        n_refs=0,
        confidence=0.95,  # high — fully deterministic
    )


def calibrate_pages(
    records: list[PageRecord],
    refs: list[ScaleReference],
    render_dpi: int,
) -> dict[int, PageScale]:
    """Per-page scale calibration.

    Strategy:
      1. Prefer model-detected scale refs when available — they live in the
         same coordinate frame as the model's polygons, so polygon/scale
         errors cancel out for the most part.
      2. Fall back to deterministic (drawing-scale + DPI) when no refs.
      3. Sanity-check the model's scale against deterministic: if the model's
         feet/norm differs from deterministic by >25%, emit a warning by
         keeping the deterministic value (model is probably mis-locating
         dimension endpoints).
    """
    by_num = {r.page_num: r for r in records}
    out: dict[int, PageScale] = {}

    pages_with_refs = {r.page for r in refs}
    for page_num in pages_with_refs | set(by_num):
        model = calibrate_page(refs, page_num)
        det: PageScale | None = None
        if page_num in by_num:
            det = deterministic_scale(by_num[page_num], render_dpi)

        if model and det:
            # sanity check — accept model unless it disagrees wildly
            ratio_x = model.feet_per_norm_x / det.feet_per_norm_x
            ratio_y = model.feet_per_norm_y / det.feet_per_norm_y
            if 0.75 <= ratio_x <= 1.33 and 0.75 <= ratio_y <= 1.33:
                out[page_num] = model
            else:
                out[page_num] = det
        elif model:
            out[page_num] = model
        elif det:
            out[page_num] = det
    return out
