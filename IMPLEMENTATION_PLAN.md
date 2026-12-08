# Implementation Plan — 48-Hour Library Claim Agent

## Planning assumptions
- Total actual work target: approximately 19 hours, within the 48-hour window.
- First inspect the provided reference/starter materials; do not assume they match this proposed architecture.
- Reserve time for ground truth, evaluation, demo recording and documentation.
- The core claim packet, evidence provenance and honest uncertainty are more important than polish.

## Milestones

### M0 — Understand the assignment and reference (about 1 hour)
- [ ] Read the full assignment and inspect all supplied assets/reference code.
- [ ] Run the reference/starter locally.
- [ ] Record reusable components and what must be independently implemented.
- [ ] Create a requirement-to-test checklist.
- [ ] Identify any unavailable APIs, credentials or device limitations.

**Exit condition:** working understanding of reference and a validated implementation direction.

### M1 — Ground truth and capture setup (about 1.5 hours)
- [ ] Choose a room with >=60 books, >=2 shelves, >=8 non-book items.
- [ ] Record book count and every legible title.
- [ ] Tape-measure room length, width and ceiling height.
- [ ] Hand-measure 20 spines.
- [ ] Hand-check 15 book prices using a consistent source type.
- [ ] List non-book objects and categories.
- [ ] Identify a metric reference visible during the sweep.
- [ ] Select primary and second pricing countries.

**Exit condition:** ground-truth sheet exists before tuning.

### M2 — Contracts, persistence and API skeleton (about 1.5 hours)
- [x] Define Pydantic schemas matching the assignment output.
- [x] Define SQLite persistence and original-resolution frame storage.
- [x] Implement sweep creation, frame ingestion and the explicit unidentified-book observation requested for M2.
- [x] Add stable IDs and sweep-scoped evidence references.
- [x] Add packet retrieval and count-status endpoints.
- [x] Add schema and validation tests.

**Exit condition:** a valid mostly-empty packet can be created and exported with frame references.

Verified with seven application tests, including a two-process restart, relocation of an extracted ZIP and a byte-for-byte comparison with the submitted frame. The supported observation enters through `POST /books` under the sweep. A general-purpose event stream remains outside this slice.

### M3 — Live camera, voice and sweep guidance (about 3 hours)
- [x] Build minimal camera/microphone interface (desktop Chrome and a physical Android sweep).
- [x] Verify the selected real-time voice API with a minimal test (Windows SDK setup and Android greeting and spoken reply).
- [x] Implement start/stop sweep and country/currency confirmation against the M2 API.
- [ ] Add voice guidance for slow down, move closer, glare/blur and missed shelf.
- [x] Verify blur guidance and same-sweep recapture through Chrome with a simulated voice provider.
- [x] Support spoken interruption of current playback.
- [x] Verify one confirmation-based spoken book exclusion from Chrome through the ZIP with a simulated provider.
- [ ] Repeat blur recapture and a spoken exclusion on the Android handset.
- [x] Verify Android voice and saved-frame retrieval on OnePlus Nord CE5 (CPH2717), sweep `eb15ab6e-b856-4c77-a059-eaf579673c0b`.
- [ ] Stream inventory/status updates to the UI.
- [ ] Keep capture usable if downstream analysis is slow.

**Exit condition:** one continuous sweep can be performed with audible agent interaction and visible live updates.

The earlier Android handset check passed for the greeting, an interruption, a spoken reply and both saved evidence links. Chrome and the Windows provider replay now cover blur guidance and one confirmed exclusion. The corresponding Android test remains open.

### M4 — Frame quality, detection and reconciliation (about 2.5 hours)
- [ ] Sample frames at a practical rate; increase sampling when needed.
- [ ] Run blur/brightness/glare/occlusion checks.
- [ ] Save frames and metadata.
- [x] Detect books, including horizontal stacks (Gemini Vision primary in `claim_agent/vision.py`; YOLOv10n retained for live boxes and explicit fallback).
- [x] Verify first-frame detection and export of a supported non-book category on a desk fixture.
- [x] Verify non-book tracking across staged overlapping frames, late arrivals, separate items of one category, and review for unaligned views.
- [ ] Evaluate non-book detection and counting across the room sweep (on cached+live 3-frame `0c12e6c4` `v2` run before free-tier `429` on frame 4, Gemini Vision recovered `12` lines covering `2` chairs, `2` backpacks, `bottle`, `beverage can`, `mouse pad`, `computer mouse`, `glasses`, `headphones`, `power strip` with `1` unaligned duplicate vs `1/8` baseline YOLO COCO; whole-room quota-complete sweep remains open).
- [x] Reconcile conservatively across translated overlapping frames and queue ambiguous links for review (verified with explicit fixtures and a portable export).
- [x] Recover evidence-linked books across a tested viewpoint and scale change (Android replay counted two of five, with eight observations in review).
- [x] Run reconciliation on End sweep before opening the browser packet and ZIP links.
- [ ] Verify reconciliation on varied shelf views and the whole-room sweep.
- [x] Keep provisional detections separate from reconciled inventory (cached frame analysis, verified packet isolation).

**Exit condition:** stable item candidates with saved evidence references.

### M5 — Spine OCR and identification (about 2 hours)
- [x] Crop reconciled spine regions and retain frame references and both crop bounds.
- [x] Run local OCR in End sweep and preserve raw text in the export.
- [x] Populate supported titles and explicitly labelled author/publisher text (Gemini Vision primary with verbatim grounding + Tesseract fallback; tested with fixtures and `cb676c51` replay recovering `13/13` physical books and `11/13` legible titles across `13` exported lines with `0` duplicates, `0` FPs, `0` misses, and `8` distant specks/slivers/wide-glimpse held in review).
- [ ] Resolve metadata/edition only with supporting evidence.
- [x] Mark unreadable or ambiguous books unidentified and keep export available after an OCR or Vision failure (8 mocked tests in `tests/test_vision.py` and 3 in `tests/test_ocr.py`).
- [ ] Evaluate against the hand-read ground truth.

**Exit condition:** measured title/count metrics are available; no forced guesses.

Bench comparison covers the two previously reconciled Android books. Full-room OCR accuracy and edition resolution remain open.

### M6 — Metric scale and room measurement (about 2 hours)
- [x] Implement manual known-size rectangular calibration for a saved spine frame.
- [x] Verify perspective correction and spine height/thickness on synthetic angled geometry.
- [x] Verify manually marked, calibrated shelf run across levels, with repeat spans counted once.
- [ ] Derive room floor/wall/shelved-wall areas only where geometry is observable.
- [x] Export null spine dimensions and a review reason without usable calibration.
- [x] Verify single-wall width, height and area from a flush reference on a synthetic angled frame through the browser ZIP.
- [x] Verify rectangular-room floor area and gross wall area from two confirmed adjacent wall calibrations on a synthetic fixture.
- [x] Verify calibrated shelved wall area as the union of overlapping footprints on a synthetic fixture.
- [ ] Evaluate shelf run and shelved wall area against the whole-room ground truth.
- [ ] Compare the single-wall estimate against independent tape measurements.
- [ ] Compare two-wall room estimates against independent tape measurements in the evaluation room.
- [ ] Compare against tape measurements and 20-spine sample.

**Exit condition:** method and error are documented; no uncalibrated centimetre claims.

### M7 — Pricing and non-book valuation (about 1.5 hours)
- [x] Implement independent India/INR new and used offer lookups for English print books.
- [x] Verify one sourced primary-market replacement equivalent from the Android sweep and preserve seller, URL, retrieval date, currency, condition and match basis.
- [ ] Establish primary-market coverage for the evaluation inventory and verify used-market prices where available (`price_sweep` now runs bounded concurrent lookups in `15.83 s` on `cb676c51` across all `11` identified books, recovering `INR 1254.00` new + `INR 116.00` used without client timeout).
- [ ] Label converted values; do not silently substitute them for local listings.
- [ ] Retrieve local prices for same 10 books in second country.
  - [Pricing-stage evaluation](benchmarks/pricing-stage/README.md) attempted the same ten hand-read copy IDs in both markets. US coverage was eight new and eight used. IDs 4 and 6 had no verified US-local offer.
- [ ] Route rare/signed/antiquarian books to appraisal.
- [x] Route user-recorded artwork and portraits to appraisal until a print is explicitly confirmed.
- [x] Verify a sourced India/INR non-book range using two comparable mug listings and export it through the browser flow.
- [ ] Evaluate exact and range pricing coverage across the eligible non-book inventory.
- [ ] Compare 15 books with hand-checked prices.

**Exit condition:** every included value has provenance and price evaluation is recorded.

### M8 — Validation, packet, report and checker (about 1.5 hours)
- [ ] Validate all frame references.
- [ ] Validate price provenance and currency/locale metadata.
- [ ] Enforce appraisal exclusions.
- [ ] Validate measurement scale metadata.
- [ ] Compute totals deterministically.
- [ ] Generate JSON and HTML/PDF from the same validated object.
- [ ] Add review queue with reason codes.
- [ ] If core is stable, implement independent checker findings.

**Exit condition:** packet is internally consistent and generated within five minutes after sweep.

### M9 — Evaluation, demo and documentation (about 2.5 hours)
- [ ] Run the full ground-truth evaluation.
- [ ] Report every pass bar, including failures.
- [ ] Measure latency by stage and cost per sweep.
- [ ] Record three worst failures, root causes and next fixes.
- [ ] Write architecture note.
- [ ] Write failure log.
- [ ] Verify README setup under 15 minutes.
- [ ] Verify `.env.example` and remove secrets.
- [ ] Record one-take demo <=6 minutes.
- [ ] Final clean run from documented setup.

**Exit condition:** all six deliverables are ready and claims are supported by recorded evidence.

## Suggested 19-hour budget

| Workstream | Estimate |
|---|---:|
| Reference inspection | 1.0 h |
| Ground truth | 1.5 h |
| Schemas/persistence/API | 1.5 h |
| Live camera/voice/guidance | 3.0 h |
| Quality/detection/reconciliation | 2.5 h |
| OCR/identification | 2.0 h |
| Scale/measurement | 2.0 h |
| Pricing/non-book valuation | 1.5 h |
| Packet/report/checker | 1.5 h |
| Evaluation/demo/docs | 2.5 h |
| **Total** | **19.0 h** |

Treat these as planning estimates, not guarantees. If an API or measurement approach proves infeasible, reduce scope transparently rather than hiding the limitation.

## Priority and cut line
**Never cut:** ground truth, saved evidence, price provenance, deterministic totals, review queue, honest failure reporting, demo and evaluation.

**Cut first if behind:** visual polish, deployment/auth, multi-room support, floor plan, condition grading, smart-glasses integration and checker stretch goal.

## Daily/session update protocol
At the end of each work block update:
- `SESSION_HANDOFF.md`: current state and next action.
- `DECISIONS.md`: material choices and rationale.
- This plan: check only tasks actually completed.
- Add test command and result; do not mark a task done based on code written but not run.
