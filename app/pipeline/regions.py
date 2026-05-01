"""Detect flooring regions on the finish plan and return measured polygons.

For each finish code we know about (e.g. T-1 porcelain, V-1 vinyl, W-1 wood),
we ask vision to locate every region of that finish on the finish-plan page,
return polygon vertices in normalized image coordinates [0..1], and also
return any printed dimensions on the same drawing that we can use to
calibrate scale (pixels -> feet).

The output of this stage is a list of `FloorRegion`s where each has:
  - finish code
  - polygon in normalized coords
  - room/location label (if visible)
  - source page number

Scale calibration happens in `scale.py`, area computation in `measure.py`.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from app.pipeline.finish_schedule import FinishCode
from app.pipeline.vision import call_vision, parse_json


@dataclass
class FloorRegion:
    finish_code: str            # e.g. "T-1"
    category: str               # tile / vinyl / wood / ...
    page: int
    polygon: list[list[float]]  # [[x,y], ...] in normalized [0..1] image coords
    room_label: str | None = None  # e.g. "SALES AREA 100"
    notes: str = ""
    confidence: float = 0.0
    is_suite: bool = False      # True if polygon is the entire tenant suite outline
    is_default: bool = False    # True if this code fills the suite (carve-outs subtracted)


@dataclass
class ScaleReference:
    """A printed dimension used to calibrate pixels->feet."""
    page: int
    p1: list[float]              # endpoint A in normalized coords
    p2: list[float]              # endpoint B in normalized coords
    feet: float                  # the dimension's value in feet
    label: str                   # e.g. "60'-6 1/2\" lease line"


_REGIONS_PROMPT = """You are reading a FINISH PLAN drawing for a small
retail tenant build-out (Lovesac, ~2,500 SF total tenant suite). Your job
is to identify (a) the OUTLINE of the entire tenant suite, (b) the small
CARVE-OUT regions that use a non-default flooring, and (c) which finish
code is the DEFAULT (the one that fills the rest of the suite).

Known finish codes for this project — use these EXACTLY:
{codes_block}

CRITICAL — FLOOR vs WALL/SOFFIT distinction:
Some "W" codes (engineered hardwood) are applied to WALLS or SOFFITS,
not floors. Look at each finish's location/remarks text:
  - "STAGE", "FLOOR", "FLOORING", "BASE" → it is a FLOOR finish, include it
  - "WALL", "SOFFIT", "DISPLAY WALL", "WAINSCOT", "INTERIOR WALLS" → it is a
    VERTICAL finish, NOT a floor. DO NOT outline display/entry areas
    as wood floor just because a callout shows W-something near them —
    that callout typically points to a wall, not the ground.
A "W2" or similar code with location "interior display/entry walls and
soffit" is a WALL finish — the floor under it is still T1 (or whatever
the dominant flooring is).

The drawing has small CALLOUT bubbles printed on the floor — they look like
a letter+digit ("V 1", "T 1", "W 1") inside an oval or circle, with
an arrow pointing to the area where that finish applies. Use those callouts
PLUS the schedule's location text to decide which are FLOOR finishes.

WHY THIS APPROACH: the dominant flooring (typically the Sales Area tile)
covers a large irregular region that is hard to outline precisely. So
instead we outline the SMALL floor carve-outs (BOH/Toilet vinyl, Stage
wood) and the SUITE BOUNDARY, and compute the dominant area by subtraction.

Step 1 — SUITE BOUNDARY
Return EXACTLY ONE polygon outlining the entire tenant suite (the lease
line / outer wall boundary of this tenant). Use 4-12 vertices.

Step 2 — CARVE-OUT REGIONS
For each NON-DEFAULT FLOOR region inside the suite, return:
- finish_code: EXACTLY as listed above (e.g. "V1", not "V-1"). ONLY use
  codes whose schedule location indicates a FLOOR (not wall/soffit).
- room_label: the room name printed inside the region (e.g.
  "BOH HALLWAY 101A", "TOILET RM 102", "STAGE")
- polygon: ordered [x, y] vertices, normalized [0..1] image coords
- confidence: 0..1
- notes: brief

DO NOT outline regions where:
- the only callout points to a wall or soffit finish (e.g. W2 wall planks)
- the area is exterior to the lease line / outside the tenant suite
- it's a fixture / millwork / display case (those sit ON the floor, not
  replace it)

DO NOT include the dominant flooring (typically T1 sales area) as a
region — it is computed by subtraction.

Display areas (DISPLAY AREA 100A, 100B) are typically FLOORED with T1
tile (the dominant flooring) and have W2 wood applied to interior
display walls. The wood callouts you may see near display areas point
to the WALL finish, not the floor. If unsure whether wood is on the
floor or the wall, prefer treating it as wall finish (do not include).

Step 3 — DEFAULT CODE
Identify the finish code that fills the suite OUTSIDE the carve-outs.
Typically this is T1 (the sales-area floor tile). Return its exact code.

Step 4 — SCALE REFERENCES
Find PRINTED dimension callouts and return at least 2 if visible. For
each, return:
- p1, p2: the two endpoints of the dimension line in normalized coords
- feet: the dimension in decimal feet
- label: the text as printed

Return STRICT JSON ONLY (no prose, no fences):
{{
  "suite_polygon": [[x,y], ...],
  "default_code": "T1",
  "regions": [...],
  "scale_refs": [...]
}}

Coordinate system: (0,0) is top-left, (1,1) is bottom-right of the image
you are viewing.
"""


def detect_regions(
    image_path: str | Path,
    page_num: int,
    finish_codes: list[FinishCode],
) -> tuple[list[FloorRegion], list[ScaleReference], str | None]:
    """Detect suite boundary + carve-out regions + scale refs on a finish plan.

    Returns:
        regions: a list of FloorRegion objects. The first item is the SUITE
                 polygon (is_suite=True). Subsequent items are carve-outs.
        refs: list of scale references.
        default_code: the finish code that fills the suite outside the
                      carve-outs (or None if not identified).
    """
    codes_block = "\n".join(
        f"- {c.code}  ({c.category})  — {c.description[:80]}" for c in finish_codes if c.is_flooring
    ) or "(none extracted)"
    prompt = _REGIONS_PROMPT.format(codes_block=codes_block)

    resp = call_vision(prompt, [image_path], max_tokens=8192)
    parsed = parse_json(resp)

    regions: list[FloorRegion] = []
    refs: list[ScaleReference] = []
    default_code: str | None = None

    if not isinstance(parsed, dict):
        return regions, refs, default_code

    code_categories = {c.code: c.category for c in finish_codes}

    # Suite polygon
    suite_poly = parsed.get("suite_polygon") or []
    if suite_poly and len(suite_poly) >= 3:
        try:
            regions.append(
                FloorRegion(
                    finish_code="SUITE",
                    category="suite",
                    page=page_num,
                    polygon=[[float(v[0]), float(v[1])] for v in suite_poly],
                    room_label="TENANT SUITE (lease line)",
                    notes="overall suite boundary",
                    confidence=0.9,
                    is_suite=True,
                )
            )
        except Exception:
            pass

    default_code = (parsed.get("default_code") or None)
    if default_code:
        default_code = str(default_code).strip()

    for r in parsed.get("regions", []):
        try:
            poly = r.get("polygon") or []
            if not poly or len(poly) < 3:
                continue
            code = str(r.get("finish_code", "")).strip()
            regions.append(
                FloorRegion(
                    finish_code=code,
                    category=code_categories.get(code, "other"),
                    page=page_num,
                    polygon=[[float(v[0]), float(v[1])] for v in poly],
                    room_label=r.get("room_label") or None,
                    notes=str(r.get("notes", "")),
                    confidence=float(r.get("confidence", 0.0) or 0.0),
                )
            )
        except Exception:
            continue

    for s in parsed.get("scale_refs", []):
        try:
            p1, p2 = s.get("p1"), s.get("p2")
            if not (p1 and p2):
                continue
            refs.append(
                ScaleReference(
                    page=page_num,
                    p1=[float(p1[0]), float(p1[1])],
                    p2=[float(p2[0]), float(p2[1])],
                    feet=float(s.get("feet", 0)),
                    label=str(s.get("label", "")),
                )
            )
        except Exception:
            continue

    return regions, refs, default_code


def save_regions(
    regions: list[FloorRegion],
    refs: list[ScaleReference],
    path: Path,
    *,
    default_code: str | None = None,
) -> None:
    path.write_text(json.dumps({
        "default_code": default_code,
        "regions": [asdict(r) for r in regions],
        "scale_refs": [asdict(r) for r in refs],
    }, indent=2))


def load_regions(path: Path) -> tuple[list[FloorRegion], list[ScaleReference], str | None]:
    data = json.loads(path.read_text())
    regions = [FloorRegion(**r) for r in data.get("regions", [])]
    refs = [ScaleReference(**r) for r in data.get("scale_refs", [])]
    return regions, refs, data.get("default_code")
