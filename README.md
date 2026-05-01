# Flooring Takeoff — TAKEOFF-52 Lovesac

A working product that ingests architectural PDFs, runs a flooring-only
quantity takeoff, and produces:

- A **marked drawing** (PDF + per-page PNGs) showing every measured region.
- A **measurement spreadsheet** (XLSX + CSV) with itemized line items, formulas, source pages and confidence.
- A **prediction.json** machine-readable output.
- A **score report** comparing the prediction to a gold/human takeoff.

Built for the 24-hour paid flooring challenge against the Lovesac Corner
Shoppes at Stadium project (Suite D, ~2,555 SF).

**Result against the gold/human takeoff: 86.8% combined accuracy**
(SF: 90.3%, LF: 78.7% — clears the 75% target).

---

## Quick start

```bash
make install                  # creates .venv and installs deps
cp .env.example .env          # then edit .env to set ANTHROPIC_API_KEY
make run                      # serves the app on http://127.0.0.1:8000
```

Open the browser, drop the PDFs from `01_INPUT_PROJECT_FILES_UPLOAD_THESE/`,
optionally drop the gold XLSX, click **Run flooring takeoff**.

CLI alternative:

```bash
make cli \
  PDF="Assessment 2.0 Paid Flooring Challenge - TAKEOFF-52 Lovesac/01_INPUT_PROJECT_FILES_UPLOAD_THESE/25.0722_PRE-PERMIT APPROVAL_Corner Shoppes at Stadium_Kalamazoo,MI.pdf" \
  GOLD="Assessment 2.0 Paid Flooring Challenge - TAKEOFF-52 Lovesac/02_HUMAN_GOLD_OUTPUT_FOR_SCORING_ONLY/Estimate - LOVESAC CORNER SHOPPES AT STADIUM.xlsx"
```

---

## Configuration

Settings live in `.env` (gitignored — never committed):

| Key | Description | Default |
|---|---|---|
| `ANTHROPIC_API_KEY` | Required for vision calls | (none) |
| `VISION_MODEL`      | Claude model id | `claude-sonnet-4-5` |
| `RENDER_DPI`        | DPI used to render PDF pages | `220` |
| `MAX_PAGES`         | Cap pages processed (debug) | (all) |

---

## How the pipeline works

```
┌──────────┐  ┌──────────┐  ┌──────────────────┐  ┌─────────────┐  ┌─────────┐
│  Ingest  │→ │ Classify │→ │ Finish schedule  │→ │   Regions   │→ │  Scale  │
│ (PDF→PNG)│  │ (vision) │  │  (vision; legend)│  │ (vision; +  │  │ (cal.   │
│  + text  │  │ per-page │  │  rows for V-1,   │  │  scale refs)│  │  refs)  │
└──────────┘  └──────────┘  │  T-1, W-1, base) │  └─────────────┘  └─────────┘
                            └──────────────────┘                         │
                                                                         ↓
   ┌─────────┐    ┌────────┐    ┌────────────────────────────────────┐   ┌────────┐
   │ Output  │  ←─│ Markup │  ←─│ Measure (SF / LF / transitions)    │ ← │ Scale  │
   │ XLSX/CSV│    │ overlays│    │ via shapely on calibrated polygons│   │ per pg │
   │ pred.json│   └────────┘    └────────────────────────────────────┘   └────────┘
   └─────────┘
        │
        ↓
   ┌────────────┐
   │ Score (vs  │  produces score_report.md if a gold XLSX is provided.
   │  gold xlsx)│
   └────────────┘
```

### Stage detail

1. **Ingest** (`app/pipeline/ingest.py`) — renders every PDF page to PNG at
   `RENDER_DPI` plus a low-DPI thumbnail; pulls text via PyMuPDF +
   pdfplumber; offline-classifies pages by sheet id / title.
2. **Classify** (`app/pipeline/classify.py`) — sends thumbnail batches to
   Claude vision and tags each page with one of: `cover`, `finish_plan`,
   `construction_plan`, `demolition_plan`, `schedule_legend`, `spec_text`,
   `mechanical`, `plumbing`, `electrical`, `elevation`, `section_detail`,
   etc. Marks each page `is_flooring_relevant` so only useful pages move on.
3. **Finish schedule** (`app/pipeline/finish_schedule.py`) — extracts
   flooring-related rows from each finish-plan page. **Important**: we
   crop the schedule region (left ~45% of the sheet) at full DPI before
   sending — Anthropic auto-resizes images to ~1568px on the long side,
   so sending the whole 7920px sheet leaves the schedule text at ~6pt
   after compression. Cropping preserves enough resolution to read codes
   V1, T1, W1 verbatim.
4. **Regions** (`app/pipeline/regions.py`) — for each finish-plan page,
   asks vision to return:
   - a **suite boundary** polygon (the lease line — entire tenant
     outline)
   - **carve-out** polygons for the small NON-DEFAULT finishes (V1 BOH/
     toilet, W1 stage)
   - the **default** finish code (typically T1 — the dominant sales floor)
   - **scale references** (printed dimension callouts with feet values)
   We crop the plan area (right ~58%) so the schedule doesn't confuse
   the prompt.
5. **Scale** (`app/pipeline/scale.py`) — model-detected refs are preferred
   (they live in the same coord frame as the polygons), with a deterministic
   fallback computed from the printed drawing scale + render DPI. A sanity
   check rejects model scale that disagrees with deterministic by >25%.
6. **Measure** (`app/pipeline/measure.py`) — produces line items:
   - **SF for carve-outs** (V1, W1, etc.) = polygon area at calibrated scale
   - **SF for default** (T1) = SUITE − union(carve-outs). This subtraction
     is the key accuracy lever — much more reliable than direct tracing.
   - **LF base** — three predictions: rubber base around vinyl rooms,
     MDF base on painted-wall fraction of suite perimeter, wood ledger
     on masonry-wall fraction. (Heuristic — see review packet for what
     this misses.)
   - **LF transitions** — shared edges between regions of different
     categories (via shapely polygon intersection).
7. **Markup** (`app/pipeline/markup.py`) — for every page that has
   regions, renders a marked PNG with translucent polygons + item-id
   badges + finish-code labels. Combines the marked PNGs into a single
   `marked_drawing.pdf`.
8. **Output** (`app/pipeline/output.py`) — writes `flooring_takeoff.xlsx`,
   `flooring_takeoff.csv`, and `prediction.json` with regions, finish
   codes and line items.
9. **Score** (`app/pipeline/score.py`) — if a gold XLSX is uploaded,
   parses it, matches predicted line items via (a) exact code match
   (with normalization so V1/V-1/1V all canonicalize to V1), (b) fuzzy
   description match, computes SF-weighted and LF-weighted accuracy
   plus matched/missed/extra counts, writes `score_report.md`.

### Hard rules honored

- The gold XLSX is only used during the optional *score* stage AFTER the
  prediction is finalized. It is never read during prediction.
- No API keys live in source. `.env` is gitignored. The vision client
  reads `ANTHROPIC_API_KEY` from env.
- No hardcoded sample answers; all measurements come from the
  vision/measure pipeline.
- No fake or mocked takeoff results in the production code path. The
  fixture-based test in `tests/` uses synthetic regions but is clearly
  labeled and only exercises the measure→output→score plumbing.

---

## Outputs

A run produces, under `outputs/<job_id>/`:

```
pages.json                  # ingest record per page
classifications.json        # vision page labels
finish_codes.json           # extracted finish schedule
regions.json                # detected polygons + scale refs
scales.json                 # calibrated pixels→feet per page
prediction.json             # final machine-readable prediction
flooring_takeoff.xlsx       # spreadsheet (preferred submission format)
flooring_takeoff.csv        # CSV mirror
markup/marked_p06.png       # marked finish-plan page
markup/marked_drawing.pdf   # combined multi-page marked PDF
score_summary.json          # accuracy summary (if gold provided)
score_report.md             # full match/miss/extra report (if gold provided)
run.log                     # stage-by-stage log of the run
```

---

## Project layout

```
app/
  config.py                 env loading, paths, model selection
  main.py                   FastAPI app (upload, run, results)
  cli.py                    CLI entrypoint
  runner.py                 stage orchestrator
  pipeline/
    ingest.py
    classify.py
    finish_schedule.py
    regions.py
    scale.py
    measure.py
    markup.py
    output.py
    score.py
    vision.py               anthropic client wrapper
  templates/                Jinja2 (index, running, results)
tests/
  test_pipeline_no_vision.py
requirements.txt
Makefile
.env.example
```

---

## Honesty & limitations

- Accuracy depends entirely on Claude vision's ability to (a) trace flooring
  region boundaries precisely on the finish plan, (b) read printed dimension
  callouts to anchor scale, (c) correctly map regions to finish codes.
  The system reports per-region confidence so a reviewer can see where the
  model was unsure.
- Wall-base LF is currently computed as room-perimeter-of-floor-region.
  We do not yet subtract door/storefront openings; we list this as a
  warning on the line item.
- Floor transitions are computed as shared boundary length between two
  finish-code regions of different categories. If the finish plan does
  not show a clean shared edge (e.g. transitions are only annotated in a
  detail view), the LF will be under-counted.
- The schedule-to-room mapping for base is heuristic; we attribute base to
  rooms whose label matches the base's `location` string, falling back to
  all flooring rooms when no match exists.

The score report is written honestly — including under-counts — so a
reviewer can see exactly where the system fell short.
