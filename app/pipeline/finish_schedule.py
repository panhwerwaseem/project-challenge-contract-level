"""Extract the finish schedule legend from the finish-plan page(s).

The finish schedule on page 6 (sheet A101) lists every finish code (V-1, T-1,
W-1, 1T, 1W, 2W, etc.) with its description, manufacturer, color and
location/remarks. We pass the schedule region of the page to vision and ask
for STRICT JSON describing each row, focusing on flooring-relevant codes.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.pipeline.vision import call_vision, parse_json


@dataclass
class FinishCode:
    code: str                     # e.g. "1T", "V-1", "T-1", "W-1"
    category: str                 # tile / vinyl / wood / base / transition / paint / other
    description: str
    manufacturer: str | None = None
    color: str | None = None
    location: str | None = None   # e.g. "Sales Floor", "Toilet Room"
    is_flooring: bool = True
    notes: str = ""


_PROMPT = """You are reading a FINISH SCHEDULE table from an architectural
drawing. Each row of the table looks like:

  [KEY-in-oval]   FINISH/MATERIAL   COLOR/STYLE   FINISH   MANUFACTURER   LOCATION/REMARKS

The KEY is a SHORT identifier printed inside a small rounded rectangle or
oval at the leftmost column. Typical formats you will see on this project:

  W1   W2     (wood — letter then digit, no dash)
  V1   V2     (vinyl)
  T1   T2     (tile)
  M1   M2     (metal — usually NOT flooring)
  P1 ... P6   (paint — NOT flooring)
  1SW  2SW    (special wall finish — NOT flooring)

CRITICAL RULES — failure to follow these will fail the takeoff:
1. READ THE KEY EXACTLY AS PRINTED. Do not invent prefixes. If the cell
   shows "W1", return "W1" — NOT "WT-1", NOT "W-1", NOT "1W".
2. Each KEY appears EXACTLY ONCE in its category. If you can't read a
   KEY clearly, set the code field to "" but still return the row.
3. If the LOCATION column says "NOT USED", set is_flooring=false but
   still return the row so we know it exists. Otherwise is_flooring=true
   for the categories below.
4. Do NOT make up rows that aren't visible. The schedule on this page
   typically has at most 2-3 rows per flooring category.

Extract every row whose category is one of these (these go in the result):
- TILE     → category: "tile"
- VINYL    → category: "vinyl"
- WOOD     → category: "wood"   (engineered hardwood plank flooring)
- CARPET   → category: "carpet"
- RESILIENT/RUBBER → "resilient"
- BASE / WALL BASE / RB / MDF BASE → "base"
- TRANSITION / EDGE / SCHLUTER → "transition"
- WALK-OFF MAT → "accessory"

Skip rows in these categories entirely (do NOT include them):
- PAINT, METAL, GLAZING, MILLWORK, SIGNAGE, GYPSUM, CEILING,
  any wall finish that isn't a floor base.

Return STRICT JSON ONLY (no prose, no code fences):
{
  "codes": [
    {
      "code": "<KEY exactly as printed, e.g. W1>",
      "category": "tile|vinyl|wood|carpet|resilient|base|transition|accessory",
      "description": "<full material description from FINISH/MATERIAL column>",
      "manufacturer": "<from MANUFACTURER column, or null>",
      "color": "<from COLOR/STYLE column, or null>",
      "location": "<LOCATION/REMARKS text exactly as printed, or null>",
      "is_flooring": true,
      "notes": "<anything important the reviewer should know>"
    }
  ]
}
"""


_NON_FLOOR_LOCATION_TOKENS = (
    "wall", "soffit", "wainscot", "ceiling", "fascia", "column",
    "headboard", "header", "cornice", "vertical face",
)


def _looks_like_floor(location: str | None) -> bool:
    """Conservative check: a finish whose location text is dominated by walls
    / soffits / vertical surfaces is NOT a floor finish even if the schedule
    extractor flagged it as one."""
    if not location:
        return True  # ambiguous — default to True; region detection will judge
    lower = location.lower()
    if any(tok in lower for tok in _NON_FLOOR_LOCATION_TOKENS):
        # but if it ALSO mentions explicit floor terms, keep it
        if any(tok in lower for tok in ("floor", "flooring", "stage")):
            return True
        return False
    return True


def extract_finish_schedule(image_paths: list[str | Path]) -> list[FinishCode]:
    resp = call_vision(_PROMPT, images=image_paths, max_tokens=4096)
    parsed = parse_json(resp)
    rows = parsed.get("codes", []) if isinstance(parsed, dict) else []
    out: list[FinishCode] = []
    for r in rows:
        try:
            location = (r.get("location") or None)
            is_floor_claim = bool(r.get("is_flooring", True))
            # Override: location text trumps the model's is_flooring claim
            is_floor = is_floor_claim and _looks_like_floor(location)
            out.append(
                FinishCode(
                    code=str(r.get("code", "")).strip(),
                    category=str(r.get("category", "other")).strip().lower(),
                    description=str(r.get("description", "")).strip(),
                    manufacturer=(r.get("manufacturer") or None),
                    color=(r.get("color") or None),
                    location=location,
                    is_flooring=is_floor,
                    notes=str(r.get("notes", "")).strip(),
                )
            )
        except Exception:
            continue
    return out


def save(codes: list[FinishCode], path: Path) -> None:
    path.write_text(json.dumps([asdict(c) for c in codes], indent=2))


def load(path: Path) -> list[FinishCode]:
    raw = json.loads(path.read_text())
    return [FinishCode(**r) for r in raw]
