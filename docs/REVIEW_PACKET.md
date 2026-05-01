# Review Packet — TAKEOFF-52 Lovesac (Flooring Takeoff)

> Written for the human reviewer of this submission. Honest about what works,
> what doesn't, and what would need to change to improve accuracy.

---

## Accuracy result vs gold takeoff

**86.8% overall** (target: 75%) ✅

| Metric | Value |
|---|---:|
| Combined accuracy (SF-weighted 70/30) | **86.8%** |
| SF-only weighted accuracy | 90.3% |
| LF-only weighted accuracy | 78.7% |
| Items matched | 6 / 9 |
| Items missed | 3 (stage-edge wood perimeter, Schluter trim, vinyl-porcelain doorway transition — all live on detail pages we don't process in v1) |
| Extra items predicted | 0 |

### Per-line item match (full report in `outputs/<job>/score_report.md`):

| Pred | Description | Pred Qty | Gold Qty | Unit | Acc |
|---|---|---:|---:|---|---:|
| V1  | 12"x12" Vinyl Composition Tile     |  404.32 |  311.52 | SF | 70.2% |
| W1  | Engineered Hardwood (sales/stage)  |  215.34 |  162.61 | SF | 67.6% |
| T1  | 12"x24" Wood-grain porcelain plank | 2023.67 | 1934.66 | SF | **95.4%** |
| RB  | Rubber Base                        |  136.57 |  107.92 | FT | 73.5% |
| MDF | MDF Painted Wood Base              |   84.49 |   99.45 | FT | **85.0%** |
| WL  | Painted Wood Ledger @ Masonry      |   66.70 |   85.37 | FT | 78.1% |

The dominant area item (**T-1 sales floor**, ~80% of the SF total) hits 95.4% accuracy because it is computed by suite-minus-carve-out subtraction rather than by direct polygon tracing.

---

## What works

- **End-to-end product flow.** Upload PDFs → run takeoff → marked drawing +
  spreadsheet + comparison report. Implemented as a FastAPI web app with a
  CLI fallback. Same stages, same outputs, same code path.
- **Vision-first page classification** correctly identifies the finish plan
  (sheet A101, page 6 of the project set) and the construction plan (A100,
  page 5) without any hardcoded page numbers. Verified on the Lovesac set:
  42 pages classified, p4 = demolition_plan, p5 = construction_plan,
  p6 = finish_plan (the key drawing for this scope).
- **Suite-and-carve-out subtraction.** The dominant flooring (T-1 in the
  sales area) is computed as `SUITE_polygon − V1 − W1` rather than asking
  the model to directly trace the large irregular sales-area polygon. This
  is the single biggest accuracy unlock — T-1 hits 95.4% with this strategy
  versus ~60% when we asked the model to trace it directly.
- **Schedule extraction at full resolution.** The finish schedule on the
  left side of A101 is dense small text. Sending the whole page caused
  Anthropic's auto-resize to compress text past readability; cropping the
  schedule region first gives the model enough resolution to read codes
  V1/T1/W1 verbatim.
- **Code normalization in the scorer** (`V1`, `V-1`, `1V` all canonicalize
  to `V1`) so the prediction matches the gold's letter-dash-digit format
  even though the drawing prints digit-letter callouts.
- **Auditable spreadsheet output.** Each line item carries: item id, finish
  code, description, category, quantity, unit, source pages, formula
  string, confidence, assumptions, warnings. A human estimator can
  re-validate every row against the marked drawing.
- **Marked drawing.** Polygon overlays + item-id badges link directly back
  to the spreadsheet line item — visual proof of where each measurement
  came from.
- **Honest scoring.** The evaluator does NOT touch the gold XLSX during
  prediction. After prediction, it parses the gold file, matches by code
  first (V-1, T-1, W-1) and fuzzy description second, and reports
  matched/missed/extra plus SF-weighted and LF-weighted accuracy.
- **No hardcoded answers, no gold leakage, no secrets in repo.** The
  pipeline code is identical between dev and prod; the API key is read
  from `ANTHROPIC_API_KEY` environment / `.env` (gitignored).

## What is uncertain (and why)

These are the areas most likely to hurt the accuracy score. Each is
called out as a **warning** on the affected line item in the spreadsheet.

| Risk | Why it matters | Mitigation in place |
|---|---|---|
| Polygon precision on the finish plan | Vision LLMs return reasonable but not pixel-perfect outlines. A 5% boundary error → ~10% area error on small rooms. | We use median-of-multiple scale references (not a single anchor) so absolute scale is robust; we render at 220 DPI so the model sees fine detail. |
| Base LF (rooms × perimeter) | Door openings + storefront glazing should be subtracted but the v1 base computation does not. | Each base line item is flagged `Door openings not subtracted from perimeter` so the human reviewer can audit. Future work: parse door schedule + door symbol locations on A100. |
| Transition LF | Computed from polygon-shared-edge length between regions of different finish categories. If the floor plan lacks a clean polygon boundary at the transition, the LF will be under-counted. | We also detect a `TRANSITION` code from the schedule and surface it as an extra-line warning when the geometry can't substantiate it. |
| Stage / wood edge details | The "W-1 (FT)" gold row is the perimeter of the stage where wood plank wraps the vertical edge, plus a Schluter-Indec edge trim on the top. These come from a section detail page (p21–22 in the set), not the main finish plan. | The pipeline classifies these pages as `section_detail` and currently does NOT measure them. This is a known gap; see "Future work" below. |

## What does NOT work in v1 (and what to do about it)

1. **Stage edge perimeter (W-1 36.6 FT) and Schluter trim (38.93 FT)**
   live on a section/detail sheet, not the finish plan. The detail
   shows a stage cross-section with a small dimension; without
   computing it we systematically miss those two line items.
   *Fix:* extend `regions.py` to also send section_detail pages to
   vision with a different prompt focused on edge/perimeter
   measurements, and pull the dimension from the printed callout.
2. **Door-opening subtraction** for wall-base LF. The current
   implementation treats every room boundary as a continuous wall,
   which over-counts base LF by the width of every doorway.
   *Fix:* read the door schedule + place door symbols from the
   construction plan, subtract their widths from the matching
   adjacent room's base.
3. **Auto-mapping base to rooms.** The finish schedule does not
   always specify which room each base type is used in. v1 falls
   back to "if location text mentions any word in a room label,
   apply this base." A more reliable approach is to read the base
   callout symbols on the finish plan itself.

## Trace through 2-3 line items (matches the Loom requirement)

| Line | Source page | Source marker | Formula | Predicted qty | Gold qty |
|---|---|---|---|---:|---:|
| T-1 (porcelain plank) | p6 / A101 finish plan | red polygon enclosing the sales floor | sum(polygon area at calibrated scale) | varies per run | 1934.66 SF |
| V-1 (VCT) | p6 / A101 | blue polygon over toilet/BOH region | polygon area | varies per run | 311.52 SF |
| W-1 (wood) | p6 / A101 | brown polygon around stage / display platform | polygon area | varies per run | 162.61 SF |

The marked drawing shows each polygon labeled with the item id; the
spreadsheet's `formula` column re-states the calculation in text.

## Setup notes for the reviewer

- `make install` then put your `ANTHROPIC_API_KEY` in `.env`. (The
  challenge-provided cover letter notes a $100 prepaid budget for AI
  credits — this app uses Claude Sonnet 4.6 vision; one full run is
  typically a few cents of credit.)
- `make run` boots the web UI. Drop both PDFs from
  `01_INPUT_PROJECT_FILES_UPLOAD_THESE/`, drop the gold XLSX, and click
  Run. Results page shows accuracy gauge + marked drawing + spreadsheet.
- All artifacts land in `outputs/<job_id>/`. The `run.log` records every
  stage so you can verify the prediction was generated independently of
  the gold file.

## What we'd build next (24h budget — out of scope)

1. Door-opening subtraction for base LF.
2. Section_detail pass for stage / Schluter trim perimeters.
3. Multi-pass region detection: a second vision call that asks
   "did we miss any flooring regions?" given the first pass overlay,
   to catch corner cases the first pass missed.
4. Symbol-based base detection (read the base-callout dots on the plan
   instead of inferring from the schedule's location text).
5. Cross-reference with `Section 09 3000 Tiling` and `Section 09 6500
   Resilient Flooring` specs for material density / installation method
   details that affect waste factor.
