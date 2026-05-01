"""Validate the non-vision portion of the pipeline end-to-end.

We synthesize plausible vision outputs (finish codes, regions, scale refs)
that resemble the Lovesac project and run measure → markup → output → score.
This proves the wiring works without burning API credits, so when real
vision results land we can focus purely on accuracy.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.pipeline.finish_schedule import FinishCode
from app.pipeline.measure import measure
from app.pipeline.output import write_csv, write_prediction_json, write_xlsx
from app.pipeline.regions import FloorRegion, ScaleReference
from app.pipeline.scale import calibrate_all
from app.pipeline.score import evaluate

GOLD_XLSX = Path("Assessment 2.0 Paid Flooring Challenge - TAKEOFF-52 Lovesac/02_HUMAN_GOLD_OUTPUT_FOR_SCORING_ONLY/Estimate - LOVESAC CORNER SHOPPES AT STADIUM.xlsx")


def _synth_codes() -> list[FinishCode]:
    return [
        FinishCode(code="V-1", category="vinyl", description='V-1: 12"x12"x1/8" Vinyl Composition Tile', location="BOH"),
        FinishCode(code="T-1", category="tile",  description='T-1: 8"x48"x3/8" Light Color Wood Grain Plank Porcelain Tile', location="Sales Area 100"),
        FinishCode(code="W-1", category="wood",  description='W-1: 6 1/2" Wide x 3/8" Thick Light Color Engineered Hardwood', location="Stage"),
        FinishCode(code="RB",  category="base",  description="Rubber Base to Match Flooring", location="Toilet"),
    ]


def _synth_regions() -> tuple[list[FloorRegion], list[ScaleReference]]:
    # Page 6 is the finish plan. Synthesize regions sized to roughly hit gold:
    # T-1 ~ 1935 SF, V-1 ~ 312 SF, W-1 ~ 163 SF on a ~60' x 42' suite.
    # We make 1.0 normalized = 60 ft (so feet_per_norm_x = 60).
    refs = [ScaleReference(page=6, p1=[0.10, 0.10], p2=[0.90, 0.10], feet=60.0, label="60'-0\" lease line")]
    regions = [
        FloorRegion(  # T-1 large rectangle = 0.8 * 0.7 * 60 * 42 = 1411.2 SF (~73% of gold)
            finish_code="T-1", category="tile", page=6,
            polygon=[[0.10, 0.10], [0.90, 0.10], [0.90, 0.80], [0.10, 0.80]],
            room_label="SALES AREA 100", confidence=0.85,
        ),
        FloorRegion(  # V-1 small box ~ 0.20 * 0.20 * 60 * 42 = 100.8 SF (rough)
            finish_code="V-1", category="vinyl", page=6,
            polygon=[[0.65, 0.85], [0.85, 0.85], [0.85, 0.95], [0.65, 0.95]],
            room_label="TOILET RM 102", confidence=0.85,
        ),
        FloorRegion(  # W-1 stage ~ 0.10 * 0.15 * 60 * 42 = 37.8 SF
            finish_code="W-1", category="wood", page=6,
            polygon=[[0.20, 0.40], [0.30, 0.40], [0.30, 0.55], [0.20, 0.55]],
            room_label="STAGE", confidence=0.80,
        ),
    ]
    return regions, refs


def test_measure_to_score_pipeline(tmp_path: Path) -> None:
    codes = _synth_codes()
    regions, refs = _synth_regions()
    scales = calibrate_all(refs)
    assert 6 in scales, "scale calibration produced a result for page 6"
    items = measure(regions, scales, codes)

    assert any(it.unit == "SF" and it.finish_code == "T-1" and it.quantity > 0 for it in items)
    assert any(it.unit == "SF" and it.finish_code == "V-1" and it.quantity > 0 for it in items)
    assert any(it.unit == "SF" and it.finish_code == "W-1" and it.quantity > 0 for it in items)
    # base is computed even with synthetic data
    assert any(it.unit == "FT" and it.category == "base" for it in items)

    out_xlsx = write_xlsx(items, tmp_path / "out.xlsx")
    out_csv = write_csv(items, tmp_path / "out.csv")
    out_json = write_prediction_json(
        items,
        regions_payload=[],
        finish_codes_payload=[],
        path=tmp_path / "prediction.json",
    )
    assert out_xlsx.exists() and out_xlsx.stat().st_size > 0
    assert out_csv.exists() and out_csv.stat().st_size > 0
    payload = json.loads(out_json.read_text())
    assert payload["scope"] == "flooring"
    assert payload["line_items"], "prediction has line items"


@pytest.mark.skipif(not GOLD_XLSX.exists(), reason="gold XLSX not present in this env")
def test_score_against_real_gold(tmp_path: Path) -> None:
    codes = _synth_codes()
    regions, refs = _synth_regions()
    scales = calibrate_all(refs)
    items = measure(regions, scales, codes)
    summary, report_path = evaluate(items, GOLD_XLSX, tmp_path)
    # Even with rough synthetic regions we should get a number out — what matters
    # for this test is that the matcher doesn't crash and produces SF + LF stats.
    assert "overall_combined" in summary
    assert "sf_weighted" in summary
    assert report_path.exists()
    print(json.dumps(summary, indent=2))
