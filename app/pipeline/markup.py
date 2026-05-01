"""Generate marked-up drawing artifacts.

Outputs:
- `marked_<page>.png` — high-DPI render of each annotated page with polygon
  overlays, region labels, and item-id markers tied back to the spreadsheet.
- `marked_drawing.pdf` — multi-page PDF combining all marked pages.

We use Pillow for the overlays so that the result looks identical regardless
of platform / fitz version.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.pipeline.regions import FloorRegion

# Stable color palette per category
_CATEGORY_COLORS: dict[str, tuple[int, int, int]] = {
    "tile": (220, 80, 60),
    "vinyl": (80, 130, 220),
    "wood": (160, 110, 60),
    "carpet": (140, 80, 200),
    "resilient": (60, 180, 140),
    "base": (240, 160, 40),
    "transition": (220, 60, 220),
    "epoxy": (60, 200, 60),
    "concrete": (130, 130, 130),
    "other": (120, 120, 120),
}


def _pick_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Return a TrueType font if one is available; fall back to default."""
    candidates = [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()


def mark_page(
    image_path: str | Path,
    regions: list[FloorRegion],
    line_item_ids: dict[int, int],   # region_index -> spreadsheet item id
    out_path: Path,
) -> Path:
    """Draw filled polygons + labels for the given regions onto image_path."""
    img = Image.open(image_path).convert("RGBA")
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    W, H = img.size

    label_font = _pick_font(max(18, int(min(W, H) * 0.022)))
    badge_font = _pick_font(max(22, int(min(W, H) * 0.028)))

    for idx, r in enumerate(regions):
        color = _CATEGORY_COLORS.get(r.category, _CATEGORY_COLORS["other"])
        fill = (*color, 80)
        outline = (*color, 230)
        pts = [(p[0] * W, p[1] * H) for p in r.polygon]
        if len(pts) < 3:
            continue
        draw.polygon(pts, fill=fill, outline=outline)
        # outline a second time slightly thicker for visibility
        draw.line(pts + [pts[0]], fill=outline, width=4)

        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)

        item_id = line_item_ids.get(idx)
        badge_text = f"#{item_id}" if item_id is not None else r.finish_code
        # white pill behind the badge
        bw = max(60, len(badge_text) * 22)
        bh = 36
        draw.rectangle(
            (cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2),
            fill=(255, 255, 255, 230),
            outline=outline,
            width=3,
        )
        try:
            tw = draw.textlength(badge_text, font=badge_font)
        except Exception:
            tw = bw / 2
        draw.text(
            (cx - tw / 2, cy - bh / 2 + 4),
            badge_text,
            fill=(20, 20, 20, 255),
            font=badge_font,
        )

        # secondary label below badge: finish code + room
        sub = r.finish_code
        if r.room_label:
            sub += f"  ·  {r.room_label[:40]}"
        try:
            sw = draw.textlength(sub, font=label_font)
        except Exception:
            sw = len(sub) * 9
        draw.rectangle(
            (cx - sw / 2 - 6, cy + bh / 2 + 4, cx + sw / 2 + 6, cy + bh / 2 + 30),
            fill=(255, 255, 255, 200),
            outline=(*color, 200),
            width=2,
        )
        draw.text(
            (cx - sw / 2, cy + bh / 2 + 6),
            sub,
            fill=(40, 40, 40, 255),
            font=label_font,
        )

    out = Image.alpha_composite(img, overlay).convert("RGB")
    out.save(out_path, "PNG", optimize=True)
    return out_path


def build_marked_pdf(image_paths: list[Path], out_pdf: Path) -> Path:
    """Combine marked PNGs into a single multi-page PDF."""
    if not image_paths:
        raise ValueError("no marked images to combine")
    imgs = [Image.open(p).convert("RGB") for p in image_paths]
    imgs[0].save(out_pdf, save_all=True, append_images=imgs[1:], format="PDF")
    return out_pdf


def make_markups(
    regions: list[FloorRegion],
    page_image_paths: dict[int, str],
    line_item_region_map: dict[int, int],   # region_index -> item_id
    out_dir: Path,
) -> tuple[list[Path], Path]:
    """Group regions by page, mark each page, return image paths + combined PDF."""
    out_dir.mkdir(parents=True, exist_ok=True)
    by_page: dict[int, list[tuple[int, FloorRegion]]] = defaultdict(list)
    for idx, r in enumerate(regions):
        by_page[r.page].append((idx, r))

    paths: list[Path] = []
    for page, idx_regions in sorted(by_page.items()):
        if page not in page_image_paths:
            continue
        regs = [r for _, r in idx_regions]
        # remap item ids to local region order (so badges still point to correct line)
        local_map = {
            local_i: line_item_region_map.get(global_i)
            for local_i, (global_i, _) in enumerate(idx_regions)
        }
        out_png = out_dir / f"marked_p{page:02d}.png"
        mark_page(page_image_paths[page], regs, local_map, out_png)
        paths.append(out_png)

    pdf = out_dir / "marked_drawing.pdf"
    if paths:
        build_marked_pdf(paths, pdf)
    return paths, pdf
