## Upwork Contract and Payment

- You will receive this challenge through an Upwork contract/invitation.
- The $100 payment is prepaid through Upwork to help cover AI credits/tools for this challenge.
- The 24-hour timer starts when you receive the Upwork contract/invitation and project files/instructions.
- We are inviting a small group of finalists and plan to select the best developers for the next phase.
- We may review submissions as they arrive, so early working submissions have an advantage.

## How To Submit

Submit everything back through the Upwork message/contract thread unless we explicitly give you another submission channel.

- [ ]  Loom link showing the product working end-to-end.
- [ ]  GitHub repo link or ZIP with source code.
- [ ]  Google Sheet link or spreadsheet file with the measurements.
- [ ]  Marked-up drawing/PDF/image output with measurement markers/regions.
- [ ]  prediction.json or equivalent machine-readable output.
- [ ]  score/evaluation report comparing your output to the human/gold takeoff.
- [ ]  Short review packet explaining what works, what fails, accuracy result, assumptions, and limitations.

## Assigned Challenge Project Files

Project: TAKEOFF-52 — Lovesac Corner Shoppes at Stadium. This is a real completed flooring takeoff project selected to make the challenge achievable and fair.

[Open the Google Drive challenge folder](https://drive.google.com/drive/folders/1ksZz9ClJufE5wmRX5KnEX4wJNRuysDDF?usp=sharing)

- Folder 01_INPUT_PROJECT_FILES_UPLOAD_THESE: upload these construction/project PDFs into your app.
- Folder 02_HUMAN_GOLD_OUTPUT_FOR_SCORING_ONLY: human/gold estimate and markup files. Use these only after your app creates its prediction, for scoring/comparison.
- Your app must read the PDFs using vision/OCR/layout extraction. Do not manually copy the human output into your prediction.

## Goal

Build a working product/app that lets a reviewer upload the assigned construction project files, runs a flooring takeoff, and outputs the final deliverables: a marked-up drawing with measurement markers and a Google Sheet/spreadsheet with the flooring measurements.

We are looking for at least 75% accuracy compared to the human/gold takeoff, with clear proof of how the quantities were produced.

## Required Product Flow

1. Open the app/product from a clean state.
2. Upload the assigned project/drawing files into the app.
3. Start the flooring takeoff run.
4. The app identifies the flooring scope and measures flooring-related items only.
5. The app outputs a marked-up drawing/PDF/image with measurement markers, regions, polygons, labels, or coordinates.
6. The app outputs a Google Sheet or spreadsheet with the measured flooring quantities.
7. The app/report compares results against the gold/human takeoff and shows whether it reached the 75% accuracy target.

## Accuracy Requirement

- Target: at least 75% accuracy versus the provided human/gold takeoff.
- Accuracy must be proven, not just claimed. Include a comparison report showing matched items, missed items, extra items, and quantity differences.
- If you cannot reach 75%, still submit honestly. Explain exactly why, where the system failed, and what would be needed to improve it.
- We will value honest proof over fake confidence.

## What Counts as Proof

- Loom video showing the full workflow: upload files → run takeoff → marked drawing output → Google Sheet/spreadsheet output → comparison against gold/human takeoff.
- Marked-up drawing/PDF/image showing where each measured quantity came from.
- Google Sheet/spreadsheet with itemized measurements and formulas/calculations.
- Score/evaluation report comparing your output to the human/gold takeoff.
- Repo/ZIP with source code so we can inspect how it works.

## Loom Requirements

The Loom is mandatory. It must show the actual product working. Do not send only slides, screenshots, or a verbal explanation.

1. Show the app/product before uploading files.
2. Upload the assigned project files live in the Loom.
3. Start the flooring takeoff run.
4. Show the generated marked-up drawing with measurement markers/regions.
5. Show the generated Google Sheet/spreadsheet with measurements.
6. Show the comparison against the human/gold takeoff and the accuracy result.
7. Walk through 2–3 line items from source drawing → marker/region → formula → spreadsheet quantity.

## Flooring Takeoff Scope

- Focus only on flooring-related work unless another item is necessary for context.
- Detect and measure flooring types where present: tile, VCT/resilient, LVT/LVP, carpet, epoxy/resinous, polished concrete, wood flooring, stone flooring, base, transitions, and flooring accessories.
- Use SF for floor areas, LF/FT for base or transitions, and EA only for count-based flooring items.
- Each line item should include description, quantity, unit, flooring type/category, source sheet/page, source marker/region, formula/calculation, confidence, assumptions, and warnings.
- If a quantity is estimated instead of measured, label it clearly and explain why.

## Spreadsheet Requirements

- One row per flooring line item or measured area.
- Columns should include: item id, description, flooring type, quantity, unit, source sheet/page, source marker/region, formula/calculation, confidence, assumptions/warnings.
- The sheet should be easy for a human estimator to audit.
- Google Sheet is preferred. CSV/XLSX is acceptable if Google Sheet publishing is not practical, but the Loom must still open the spreadsheet output.

## Marked Drawing Requirements

- The marked drawing must visually show where the measurements came from.
- Use markers, polygons, highlighted rooms/areas, labels, bbox/region overlays, or coordinates.
- Markers should connect back to line items in the spreadsheet when possible.
- If direct PDF overlay is difficult, export page images with overlays or include a clear evidence file with coordinates/regions.

## Hard Rules

- Do not use the gold/manual output during prediction. Use it only after prediction for evaluation/scoring.
- No hardcoded sample answers.
- No fake or mocked takeoff results. If anything is mocked, label it clearly and expect it to score poorly.
- No API keys, tokens, passwords, or credentials in the repo, ZIP, logs, screenshots, or Loom.
- No local-only paths that prevent us from running the project.
- No submission without code. We must be able to inspect the repo/ZIP.
- No submission without Loom proof of the product running.
- No broad construction takeoff. This challenge is flooring-specific.

## Evaluation Rubric — 100 pts

- Working product flow — 20 pts: upload → run takeoff → outputs generated.
- Flooring accuracy — 25 pts: target 75%+ vs human/gold takeoff, correct units, reasonable formulas.
- Marked drawing evidence — 20 pts: visual markers/regions clearly support the measurements.
- Spreadsheet deliverable — 15 pts: Google Sheet/CSV/XLSX is structured, itemized, and auditable.
- Backend/code quality — 10 pts: clean repo, setup instructions, reproducible run path.
- Honesty and judgment — 10 pts: limitations are clear, no fake confidence, no hidden manual work.

## What Will Win

- A simple working product that actually runs.
- Clear marked drawings plus a clear measurement sheet.
- At least 75% accuracy with proof against the human/gold takeoff.
- A repo we can inspect and continue building from.
- Honest limitations and clean engineering judgment.

## What Will Fail

- Slides only.
- A Loom that does not show upload → processing → marked drawing → spreadsheet output → comparison to gold/human takeoff.
- Only a backend script with no product flow or output proof.
- Only generic document summarization.
- Broad construction takeoff instead of flooring takeoff.
- No repo/ZIP.
- No marked drawing.
- No measurement spreadsheet.
- Hardcoded answers or gold leakage.