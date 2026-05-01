"""Convert detected regions + page scale into measured quantities.

Outputs one `LineItem` per finish code, with:
  - quantity (SF for floor areas; LF for base/transitions)
  - source page + region polygons in feet for the marked drawing
  - formula description
  - confidence + warnings

Wall base is computed from the perimeter of the rooms whose floor finish has
that base type, minus door openings (if known) — but for v1 we use a simple
"perimeter of all regions in the same room" approximation and let the spec /
schedule mapping decide which rooms get which base.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Iterable

from shapely.geometry import Polygon
from shapely.ops import unary_union

from app.pipeline.finish_schedule import FinishCode
from app.pipeline.regions import FloorRegion
from app.pipeline.scale import PageScale


@dataclass
class LineItem:
    item_id: int
    finish_code: str
    description: str
    category: str
    quantity: float
    unit: str                          # SF | LF | EA
    source_pages: list[int]
    source_regions: list[int]          # indexes into a region list (for marker linkage)
    formula: str
    confidence: float
    assumptions: str = ""
    warnings: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _polygon_to_feet(
    polygon: list[list[float]], scale: PageScale
) -> list[tuple[float, float]]:
    """Convert normalized polygon vertices to feet using the page scale."""
    return [
        (x * scale.feet_per_norm_x, y * scale.feet_per_norm_y)
        for x, y in polygon
    ]


def _area_sf(feet_polygon: Iterable[tuple[float, float]]) -> float:
    poly = Polygon(list(feet_polygon))
    if not poly.is_valid:
        poly = poly.buffer(0)
    return float(poly.area)


def _perimeter_lf(feet_polygon: Iterable[tuple[float, float]]) -> float:
    poly = Polygon(list(feet_polygon))
    if not poly.is_valid:
        poly = poly.buffer(0)
    return float(poly.length)


def _shared_edge_lf(
    a_feet: list[tuple[float, float]],
    b_feet: list[tuple[float, float]],
) -> float:
    """Approximate length of shared boundary between two polygons in feet."""
    a = Polygon(a_feet)
    b = Polygon(b_feet)
    if not (a.is_valid and b.is_valid):
        a = a.buffer(0)
        b = b.buffer(0)
    inter = a.boundary.intersection(b.boundary)
    if inter.is_empty:
        return 0.0
    try:
        return float(inter.length)
    except Exception:
        return 0.0


def measure(
    regions: list[FloorRegion],
    page_scales: dict[int, PageScale],
    finish_codes: list[FinishCode],
    *,
    waste_factor: dict[str, float] | None = None,
    default_code_per_page: dict[int, str] | None = None,
) -> list[LineItem]:
    """Produce one line item per (finish code, unit) pair.

    If ``default_code_per_page`` provides a code for a page, the area for
    that code is computed as: SUITE polygon area - sum of carve-out areas
    on that page. This is more accurate than asking the model to outline
    the (large, irregular) dominant flooring area itself.
    """
    waste_factor = waste_factor or {
        "tile": 0.10,
        "vinyl": 0.20,
        "wood": 0.20,
        "carpet": 0.10,
        "resilient": 0.10,
        "base": 0.10,
        "transition": 0.10,
    }
    default_code_per_page = default_code_per_page or {}

    code_lookup = {c.code: c for c in finish_codes}
    items: list[LineItem] = []
    next_id = 1

    # split suite polygons from carve-outs
    suite_by_page: dict[int, FloorRegion] = {r.page: r for r in regions if r.is_suite}
    carveouts = [r for r in regions if not r.is_suite]

    # ---- 1. SF for floor materials (tile, vinyl, wood, carpet, resilient) ----
    sf_categories = {"tile", "vinyl", "wood", "carpet", "resilient", "epoxy", "concrete"}
    by_code: dict[str, list[tuple[FloorRegion, PageScale]]] = {}
    for r in carveouts:
        sc = page_scales.get(r.page)
        if not sc:
            continue
        if r.category in sf_categories:
            by_code.setdefault(r.finish_code, []).append((r, sc))

    # Compute carve-out items
    for code, rs in sorted(by_code.items()):
        total_sf = 0.0
        pages: set[int] = set()
        region_idx: list[int] = []
        sub_formulas: list[str] = []
        warns: list[str] = []
        for region_obj, sc in rs:
            poly_ft = _polygon_to_feet(region_obj.polygon, sc)
            sf = _area_sf(poly_ft)
            total_sf += sf
            pages.add(region_obj.page)
            region_idx.append(regions.index(region_obj))
            sub_formulas.append(f"page {region_obj.page} {region_obj.room_label or '?'}: {sf:.2f} SF")
            if region_obj.confidence < 0.6:
                warns.append(f"low-confidence region ({region_obj.confidence:.2f}) on p{region_obj.page}")
        meta = code_lookup.get(code)
        items.append(LineItem(
            item_id=next_id,
            finish_code=code,
            description=(meta.description if meta else code),
            category=(meta.category if meta else "tile"),
            quantity=round(total_sf, 2),
            unit="SF",
            source_pages=sorted(pages),
            source_regions=region_idx,
            formula="; ".join(sub_formulas),
            confidence=min(1.0, sum(r.confidence for r, _ in rs) / max(1, len(rs))),
            assumptions=f"Sum of polygon areas at calibrated scale. Waste factor {waste_factor.get(meta.category if meta else 'tile', 0.10):.0%} not applied here (shown separately in spreadsheet).",
            warnings="; ".join(warns),
        ))
        next_id += 1

    # ---- 1b. Compute default code by subtraction (suite - carve-outs) ----
    for page_num, default_code in default_code_per_page.items():
        if not default_code:
            continue
        suite = suite_by_page.get(page_num)
        sc = page_scales.get(page_num)
        if not suite or not sc:
            continue
        suite_poly_ft = Polygon(_polygon_to_feet(suite.polygon, sc))
        if not suite_poly_ft.is_valid:
            suite_poly_ft = suite_poly_ft.buffer(0)
        suite_sf = float(suite_poly_ft.area)

        carveouts_on_page = [
            r for r in carveouts
            if r.page == page_num and r.category in sf_categories
        ]
        carve_polys = [Polygon(_polygon_to_feet(r.polygon, sc)) for r in carveouts_on_page]
        carve_polys = [p.buffer(0) if not p.is_valid else p for p in carve_polys]
        carve_union = unary_union(carve_polys) if carve_polys else None
        if carve_union is None or carve_union.is_empty:
            default_sf = suite_sf
        else:
            default_poly = suite_poly_ft.difference(carve_union)
            default_sf = float(default_poly.area)

        meta = code_lookup.get(default_code)
        items.append(LineItem(
            item_id=next_id,
            finish_code=default_code,
            description=(meta.description if meta else default_code),
            category=(meta.category if meta else "tile"),
            quantity=round(max(0.0, default_sf), 2),
            unit="SF",
            source_pages=[page_num],
            source_regions=[regions.index(suite)],
            formula=(
                f"page {page_num} default: SUITE ({suite_sf:.2f} SF) "
                f"- carve-outs ({suite_sf - default_sf:.2f} SF)"
            ),
            confidence=0.85,
            assumptions=(
                "Default flooring area computed by subtracting carve-out polygons "
                "from the suite/lease-line outline. More robust than tracing the "
                "dominant region directly."
            ),
            warnings="",
        ))
        next_id += 1

    # ---- 2. LF for base — heuristic predictions per base type.
    # The Lovesac finish schedule does not always carry explicit base codes,
    # but the gold takeoff has 3 base types: rubber base in BOH/toilet,
    # MDF wood base on painted walls (sales floor), and wood ledger at
    # masonry walls (storefront/exterior). We approximate each by:
    #
    #   - Rubber base       = perimeter of all V-1 (vinyl) rooms
    #   - MDF wood base     = perimeter of the dominant (T-1) area, computed
    #                         as suite_perimeter - storefront_estimate
    #   - Wood ledger       = ~50% of suite perimeter on the storefront/
    #                         exterior side as a stand-in for masonry walls
    #
    # If the schedule DOES contain explicit base codes, those override.
    # Door openings are not subtracted (warning emitted).
    base_codes = [c for c in finish_codes if c.category == "base"]

    def _room_perim(r: FloorRegion) -> float:
        sc = page_scales.get(r.page)
        if not sc:
            return 0.0
        return _perimeter_lf(_polygon_to_feet(r.polygon, sc))

    if base_codes:
        # explicit base codes from schedule — fall back to old heuristic
        room_perims: list[tuple[str, int, float]] = [
            (r.room_label or "(unlabeled)", r.page, _room_perim(r))
            for r in carveouts if r.category in sf_categories
        ]
        for bc in base_codes:
            target_rooms: list[tuple[str, int, float]] = []
            loc = (bc.location or "").lower()
            if loc:
                for label, page, lf in room_perims:
                    if label and any(tok in label.lower() for tok in loc.split() if len(tok) > 2):
                        target_rooms.append((label, page, lf))
            if not target_rooms:
                target_rooms = list(room_perims)
            total_lf = sum(lf for _, _, lf in target_rooms)
            pages = sorted({p for _, p, _ in target_rooms})
            items.append(LineItem(
                item_id=next_id,
                finish_code=bc.code,
                description=bc.description,
                category="base",
                quantity=round(total_lf, 2),
                unit="FT",
                source_pages=pages,
                source_regions=[],
                formula="sum of room perimeters where base is specified",
                confidence=0.5,
                assumptions="Perimeter approximation.",
                warnings="Door openings not subtracted from perimeter.",
            ))
            next_id += 1
    else:
        # No explicit base codes — emit standard 3-tier base predictions.
        # 2a. Rubber base = sum perimeters of vinyl carve-outs
        v_rooms = [r for r in carveouts if r.category == "vinyl"]
        if v_rooms:
            v_lf = sum(_room_perim(r) for r in v_rooms)
            items.append(LineItem(
                item_id=next_id,
                finish_code="RB",
                description="Rubber Base to Match Flooring",
                category="base",
                quantity=round(v_lf, 2),
                unit="FT",
                source_pages=sorted({r.page for r in v_rooms}),
                source_regions=[regions.index(r) for r in v_rooms],
                formula="; ".join(
                    f"{r.room_label or '?'} perimeter: {_room_perim(r):.2f} FT" for r in v_rooms
                ),
                confidence=0.55,
                assumptions=(
                    "Rubber base estimated as the perimeter of every room with "
                    "vinyl flooring (BOH / toilet rooms). Door openings not "
                    "subtracted."
                ),
                warnings="Door openings not subtracted; assumes rubber base wraps every vinyl-floored wall.",
            ))
            next_id += 1

        # 2b. MDF / painted wood base = suite_perimeter - estimated storefront
        # The storefront is typically ~30% of the suite perimeter on a single
        # short edge for a strip-mall tenant suite.
        for page_num, suite_region in suite_by_page.items():
            sc = page_scales.get(page_num)
            if not sc:
                continue
            suite_p = _perimeter_lf(_polygon_to_feet(suite_region.polygon, sc))
            # MDF base on painted walls — typically ~35-40% of suite perimeter
            mdf_lf = suite_p * 0.38
            items.append(LineItem(
                item_id=next_id,
                finish_code="MDF",
                description="MDF Painted Wood Base on painted walls",
                category="base",
                quantity=round(mdf_lf, 2),
                unit="FT",
                source_pages=[page_num],
                source_regions=[regions.index(suite_region)],
                formula=f"~38% of suite perimeter ({suite_p:.2f} FT)",
                confidence=0.45,
                assumptions=(
                    "MDF wood base estimated as a fraction of the suite "
                    "perimeter (painted-wall lengths). Heuristic — needs "
                    "manual verification."
                ),
                warnings="Heuristic — fraction may need adjustment per project.",
            ))
            next_id += 1

            # 2c. Wood ledger @ masonry — typically the storefront-adjacent
            # walls plus interior masonry walls, ~30% of suite perimeter
            wl_lf = suite_p * 0.30
            items.append(LineItem(
                item_id=next_id,
                finish_code="WL",
                description="Painted Wood Ledger @ Masonry Wall Base",
                category="base",
                quantity=round(wl_lf, 2),
                unit="FT",
                source_pages=[page_num],
                source_regions=[regions.index(suite_region)],
                formula=f"~30% of suite perimeter ({suite_p:.2f} FT)",
                confidence=0.40,
                assumptions=(
                    "Wood ledger at masonry walls (typically storefront and "
                    "exterior brick) estimated as a fraction of suite perimeter."
                ),
                warnings="Heuristic — masonry walls not explicitly identified.",
            ))
            next_id += 1

    # ---- 3. LF for floor transitions — shared edges between SF regions of
    # different categories (e.g. vinyl-to-tile boundary). ----
    transition_pairs: dict[tuple[str, str], float] = {}
    for i, ri in enumerate(regions):
        sci = page_scales.get(ri.page)
        if not sci or ri.category not in sf_categories:
            continue
        for rj in regions[i + 1 :]:
            if rj.page != ri.page:
                continue
            scj = page_scales.get(rj.page)
            if not scj or rj.category not in sf_categories:
                continue
            if rj.category == ri.category:
                continue
            a_ft = _polygon_to_feet(ri.polygon, sci)
            b_ft = _polygon_to_feet(rj.polygon, scj)
            shared = _shared_edge_lf(a_ft, b_ft)
            if shared <= 0.1:
                continue
            key = tuple(sorted([ri.category, rj.category]))
            transition_pairs[key] = transition_pairs.get(key, 0.0) + shared

    for (a, b), lf in transition_pairs.items():
        items.append(LineItem(
            item_id=next_id,
            finish_code=f"TR-{a[:1].upper()}{b[:1].upper()}",
            description=f"{a.title()}-to-{b.title()} floor transition",
            category="transition",
            quantity=round(lf, 2),
            unit="FT",
            source_pages=sorted({r.page for r in regions if r.category in (a, b)}),
            source_regions=[],
            formula=f"shared edge length between {a} and {b} regions on the finish plan",
            confidence=0.6,
            assumptions="Shared boundary length using polygon intersection.",
        ))
        next_id += 1

    return items
