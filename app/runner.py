"""Orchestrate the full takeoff pipeline.

Stages (in order):
  1. ingest           — render PDF pages + extract text
  2. classify         — vision-tag every page (finish_plan, construction_plan...)
  3. finish_schedule  — extract finish codes from finish-plan/legend pages
  4. regions          — detect floor polygons + scale references on the
                        finish plan (and any other relevant pages)
  5. scale            — calibrate pixels->feet per page from scale references
  6. measure          — produce LineItems (SF for floor materials, LF for base
                        and transitions)
  7. markup           — overlay polygons + IDs on the source page images
  8. output           — write XLSX, CSV, prediction.json
  9. score (optional) — evaluate vs gold and write score_report.md

Each stage's output is persisted under outputs/<job_id>/ so a partial run
can be resumed (helpful when iterating on prompts).
"""
from __future__ import annotations

import json
import shutil
import time
from dataclasses import asdict
from pathlib import Path

from PIL import Image

from app.config import OUTPUT_DIR
from app.pipeline import classify as classify_mod
from app.pipeline import finish_schedule as fs
from app.pipeline import ingest as ingest_mod
from app.pipeline import markup as markup_mod
from app.pipeline import measure as measure_mod
from app.pipeline import output as output_mod
from app.pipeline import regions as regions_mod
from app.pipeline import scale as scale_mod
from app.pipeline import score as score_mod


def _crop_plan_area(image_path: str, out_path: Path) -> Path:
    """Crop a finish-plan page image so the schedule (left side) is removed.

    The Lovesac sheet places the schedule on the left ~45% and the plan on
    the right. Region detection should focus on the plan only — sending the
    full page makes the model conflate schedule rows with floor regions.
    """
    img = Image.open(image_path)
    W, H = img.size
    plan = img.crop((int(W * 0.42), 0, W, H))
    plan.save(out_path, optimize=True)
    return out_path


def _crop_schedule_area(image_path: str, out_path: Path) -> Path:
    """Crop the schedule area (left side) of the finish-plan page.

    Anthropic vision auto-resizes images to a max ~1568px on the long side.
    Sending the FULL page at 7920x5280 leaves the schedule text at ~6pt
    after resize — too small to read row codes reliably. Cropping to just
    the schedule columns preserves enough resolution for accurate reads.
    """
    img = Image.open(image_path)
    W, H = img.size
    schedule = img.crop((0, 0, int(W * 0.45), H))
    schedule.save(out_path, optimize=True)
    return out_path


def _denormalize_to_full_page(
    polygons_in_crop: list[list[float]], crop_x0_frac: float
) -> list[list[float]]:
    """Convert polygon coords from crop-normalized [0..1] to full-page-normalized."""
    width_factor = 1.0 - crop_x0_frac
    return [[crop_x0_frac + x * width_factor, y] for x, y in polygons_in_crop]


def _job_dir(job_id: str) -> Path:
    p = OUTPUT_DIR / job_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def _log(job_dir: Path, *parts: object) -> None:
    line = " ".join(str(p) for p in parts)
    print(line)
    with (job_dir / "run.log").open("a") as f:
        f.write(line + "\n")


def run_takeoff(
    pdf_paths: list[Path],
    job_id: str,
    *,
    gold_xlsx: Path | None = None,
    project_name: str = "TAKEOFF-52 Lovesac Corner Shoppes at Stadium",
) -> dict:
    job = _job_dir(job_id)
    pages_dir = job / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    _log(job, f"=== takeoff job {job_id} ===")

    # 1. Ingest
    all_records: list[ingest_mod.PageRecord] = []
    for pdf in pdf_paths:
        _log(job, f"[1/8] ingest {pdf.name}")
        sub_dir = pages_dir / pdf.stem
        recs = ingest_mod.render_pdf(pdf, sub_dir)
        # tag offset so page numbers stay unique across PDFs
        offset = max([r.page_num for r in all_records], default=0)
        for r in recs:
            r.page_num += offset if all_records else 0
            r.classification = ingest_mod.classify_page_offline(r)
        all_records.extend(recs)
    ingest_mod.serialize(all_records, job / "pages.json")
    _log(job, f"  rendered {len(all_records)} pages")

    # 2. Vision-classify
    _log(job, "[2/8] classify pages with vision")
    classifications = classify_mod.classify_pages_with_vision(all_records, batch_size=8)
    classify_mod.apply_classification(all_records, classifications)
    (job / "classifications.json").write_text(json.dumps(classifications, indent=2))
    relevant = classify_mod.select_relevant_pages(all_records, classifications)
    _log(job, f"  flooring-relevant pages: {relevant}")

    # 3. Finish schedule — crop the schedule region from finish-plan pages so
    # the small row text stays readable after API auto-resize.
    _log(job, "[3/8] extract finish schedule")
    schedule_pages = sorted(set(
        relevant.get("finish_plan", []) + relevant.get("schedule_legend", [])
    ))
    page_image_paths = {r.page_num: r.image_path for r in all_records}
    sched_crops_dir = job / "crops"
    sched_crops_dir.mkdir(parents=True, exist_ok=True)
    sched_imgs: list[Path] = []
    for p in schedule_pages:
        if p not in page_image_paths:
            continue
        sched_imgs.append(_crop_schedule_area(
            page_image_paths[p], sched_crops_dir / f"schedule_p{p:02d}.png"
        ))
    finish_codes = fs.extract_finish_schedule(sched_imgs) if sched_imgs else []
    fs.save(finish_codes, job / "finish_codes.json")
    _log(job, f"  {len(finish_codes)} flooring-related codes extracted")

    # 4. Regions — only on finish-plan pages, using a cropped plan-only image
    # so the schedule on the left doesn't confuse the model.
    _log(job, "[4/8] detect regions + scale refs")
    region_pages = sorted(set(relevant.get("finish_plan", [])))
    all_regions: list[regions_mod.FloorRegion] = []
    all_refs: list[regions_mod.ScaleReference] = []
    default_code_per_page: dict[int, str] = {}
    crop_x0_frac = 0.42
    crops_dir = job / "crops"
    crops_dir.mkdir(parents=True, exist_ok=True)
    for p in region_pages:
        if p not in page_image_paths:
            continue
        crop_path = _crop_plan_area(page_image_paths[p], crops_dir / f"plan_p{p:02d}.png")
        regs, refs, default_code = regions_mod.detect_regions(crop_path, p, finish_codes)
        # Region polygons + scale refs come back in CROP-normalized coords.
        # Translate them to FULL-page-normalized coords so the markup overlays
        # land on the correct page and so different pages can share scale.
        for r in regs:
            r.polygon = _denormalize_to_full_page(r.polygon, crop_x0_frac)
        for s in refs:
            s.p1 = _denormalize_to_full_page([s.p1], crop_x0_frac)[0]
            s.p2 = _denormalize_to_full_page([s.p2], crop_x0_frac)[0]
        all_regions.extend(regs)
        all_refs.extend(refs)
        if default_code:
            default_code_per_page[p] = default_code
        suite_str = "SUITE+" if any(r.is_suite for r in regs) else ""
        _log(job, f"  page {p}: {suite_str}{len(regs)} regions, {len(refs)} scale refs, default={default_code}")
    regions_mod.save_regions(
        all_regions, all_refs, job / "regions.json", default_code=str(default_code_per_page)
    )

    # 5. Scale — prefer deterministic calibration from printed drawing scale
    _log(job, "[5/8] calibrate scale (deterministic + model fallback)")
    from app.config import RENDER_DPI
    page_scales = scale_mod.calibrate_pages(all_records, all_refs, RENDER_DPI)
    (job / "scales.json").write_text(json.dumps({
        str(k): asdict(v) for k, v in page_scales.items()
    }, indent=2))
    for k, v in page_scales.items():
        method = "deterministic" if v.n_refs == 0 else f"model ({v.n_refs} refs)"
        _log(job, f"  page {k}: feet/norm = ({v.feet_per_norm_x:.2f}, {v.feet_per_norm_y:.2f}) [{method}, conf={v.confidence:.2f}]")

    # 6. Measure
    _log(job, "[6/8] measure")
    items = measure_mod.measure(
        all_regions, page_scales, finish_codes,
        default_code_per_page=default_code_per_page,
    )
    _log(job, f"  produced {len(items)} line items")
    for it in items:
        _log(job, f"    #{it.item_id} {it.finish_code:8} {it.quantity:>10.2f} {it.unit}  {it.description[:50]}")

    # 7. Markup
    _log(job, "[7/8] markup")
    region_to_item: dict[int, int] = {}
    for it in items:
        for ridx in it.source_regions:
            region_to_item[ridx] = it.item_id
    marked_pngs, marked_pdf = markup_mod.make_markups(
        all_regions, page_image_paths, region_to_item, job / "markup"
    )
    _log(job, f"  marked {len(marked_pngs)} pages -> {marked_pdf}")

    # 8. Output
    _log(job, "[8/8] write outputs")
    xlsx_path = output_mod.write_xlsx(items, job / "flooring_takeoff.xlsx", project_name)
    csv_path = output_mod.write_csv(items, job / "flooring_takeoff.csv")
    pred_json = output_mod.write_prediction_json(
        items,
        regions_payload=[asdict(r) for r in all_regions],
        finish_codes_payload=[asdict(c) for c in finish_codes],
        path=job / "prediction.json",
        project_name=project_name,
    )

    summary: dict = {}
    report_path: Path | None = None
    if gold_xlsx and gold_xlsx.exists():
        _log(job, "[scoring] evaluate vs gold")
        summary, report_path = score_mod.evaluate(items, gold_xlsx, job)
        _log(job, f"  overall={summary['overall_combined']}% sf={summary['sf_weighted']}% lf={summary['lf_weighted']}%")

    elapsed = time.time() - t0
    _log(job, f"=== done in {elapsed:.1f}s ===")

    return {
        "job_id": job_id,
        "elapsed_s": round(elapsed, 1),
        "n_pages": len(all_records),
        "n_regions": len(all_regions),
        "n_items": len(items),
        "items": [it.to_dict() for it in items],
        "xlsx": str(xlsx_path),
        "csv": str(csv_path),
        "prediction_json": str(pred_json),
        "marked_pdf": str(marked_pdf) if marked_pngs else None,
        "marked_pngs": [str(p) for p in marked_pngs],
        "score_summary": summary,
        "score_report": str(report_path) if report_path else None,
    }
