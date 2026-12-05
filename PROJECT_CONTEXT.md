# Project Context — Cozmo AI Library Contents Claim Agent

## Purpose
Build a live voice-and-vision insurance claim agent that inventories and values a home library in one continuous camera sweep. The output is an evidence-linked inventory, room measurements, sourced valuations, review queue, JSON claim packet and readable report.

This is a 48-hour take-home assignment, estimated by the brief at 15–20 hours of actual work. Optimize for measured accuracy, pricing integrity, evidence provenance, honest uncertainty and a credible live demo—not visual polish.

## User / collaboration context
- User is a BITS Pilani graduate with about one year of software development experience.
- Stronger in JavaScript, TypeScript, React and Node.js; less confident in Python.
- Prior Cozmo assessment: FieldCapture, a hands-free field-inspection prototype using Android/Kotlin/Jetpack Compose, FastAPI, Gemini extraction, ML Kit OCR, Room/SQLite and WorkManager for offline evidence and sync.
- FieldCapture experience is relevant as a field-evidence workflow, but this assignment is a distinct product and should not be represented as already implemented.
- ChatGPT is the strategy partner: requirement analysis, brainstorming, architecture, HLD/LLD, implementation planning, trade-offs, debugging discussions and code review.
- Codex is the coding partner: repository edits, commands, tests, refactors and implementation.

## Core user journey
1. User starts a sweep, selects the primary country/currency and grants camera/microphone permission.
2. User walks through the room once while the agent gives voice guidance.
3. Agent notices poor capture quality, missed/occluded shelves and asks for corrections.
4. Inventory is updated live, with provisional items reconciled across frames to avoid duplicates.
5. Agent accepts voice interruptions/corrections.
6. After the sweep, slower identification, measurement and pricing stages complete.
7. The system validates evidence, uncertainty, appraisal rules and arithmetic.
8. User receives `claim_packet.json`, a readable report and a review queue.

## Functional requirements from the assignment
### Live sweep
- Real-time voice input and output.
- Camera capture in browser or phone.
- Agent actively directs capture and gives feedback for blur, glare, occlusion and missed shelves.
- Inventory updates during sweep.
- User can interrupt or correct by voice.

### Books
- Detect/count books from spines, including horizontal stacks.
- Read title, author and publisher only when visible.
- Resolve work/edition only when supported.
- Measure spine height/thickness in cm and total shelf run in metres.
- Explain the metric scale method; do not present uncalibrated model estimates as measurements.
- Unreadable spines remain unidentified, with supported dimensions if possible.

### Pricing
- Local-country replacement cost and used value per book.
- Every price includes source, retrieval date and assumed condition.
- If no local price exists, disclose and label converted values.
- No price means disclose and exclude from total.
- Rare, signed, antiquarian or high-value books go to appraisal.
- Demonstrate the same 10 books priced in a second country to prove locale handling.

### Non-book contents
- Detect/classify shelving, furniture, appliances, lamps, portraits/art, rugs, electronics and decor.
- Capture visible category/material/dimensions and brand/model only when legible.
- Provide local replacement cost with a source or sourced range when exact brand/model is unknown.
- Art defaults to appraisal unless the user confirms it is a print.

### Room
- Floor area and total wall area in m² and ft².
- Length, width and ceiling height.
- Explain treatment of non-rectangular rooms.
- Shelved wall area separately.
- Derive from the same sweep, not a separate measuring pass.

### Claim packet
- JSON plus readable report.
- Review queue for low-confidence results with reasons.
- Totals must add up from line items.
- Every number must trace to a frame and, for prices, a price source.

## Required ground truth
Use a real enclosed room containing:
- At least 60 books.
- At least 2 shelving units.
- At least 8 non-book items.

Before tuning:
- Count all books.
- Hand-read every human-legible title.
- Tape-measure room dimensions.
- Hand-measure 20 book spines.
- Hand-check prices for 15 books.
- Record the non-book item list.

## Pass bars
| Metric | Required result |
|---|---:|
| Book count | Within 5% |
| Title identification | At least 70% of human-legible spines correct |
| Confidently wrong titles | No more than 3% |
| Spine dimensions | Within 15% on 20 hand-measured books |
| Book prices | Within 25% on 15 hand-checked books, same source type |
| Non-book detection | At least 80% found with correct category |
| Floor area | Within 10% of tape measurement |
| Wall area | Within 15% |
| Packet generation | Under 5 minutes after sweep |

## Output contract
The packet must contain:
- `sweep`: id, captured_at, device, duration_s, country, currency
- `room`: length_m, width_m, height_m, floor_area_m2, wall_area_m2, shelved_wall_area_m2, scale_method, confidence
- `books[]`: id, shelf, position, frame_ref, status, title, author, edition, isbn, spine_height_cm, spine_thickness_cm, id_confidence, replacement_cost, used_value
- `items[]`: id, category, description, brand_model, frame_ref, dimensions_cm, status, replacement_cost
- `totals`: book_count, books_identified, books_unidentified, shelf_run_m, books_replacement_cost, books_used_value, items_replacement_cost_low/high, excluded_from_totals
- `review_queue[]`: ref_id, reason

Each price object should preserve amount, currency, source, URL where available, retrieval timestamp, conversion flag and condition assumption as appropriate. Empty/unknown is preferable to unsupported content. `frame_ref` must resolve to a saved frame or timestamp. Totals are computed in code, not by an LLM.

## Constraints and prohibitions
- Do not ask users to scan barcodes, type ISBNs, pull books or photograph books one by one.
- Do not use a hardcoded catalogue, price list or room dimensions.
- Do not let an LLM invent prices from memory.
- Do not guess unreadable titles.
- Do not auto-price rare/signed copies or artwork that has not been confirmed as a print.
- Do not report accuracy only on shelves that worked.
- Do not fork a reference implementation and merely change its prompt.
- Use pretrained models/APIs/libraries and AI coding tools freely, but disclose them.
- Separate identification, pricing and measurement into independently testable stages.
- Report cost per sweep and latency per stage.
- Do not capture people or personal documents; get permission for spaces not owned.
- Do not spend time on authentication, deployment or visual polish unless the core is complete.
- Do not train a model from scratch.
- Submit only code the user can explain.

## Tentative technical direction (validate before committing)
- Frontend: React + TypeScript.
- Backend: FastAPI.
- Real-time voice provider: choose only after verifying current SDK/API support and latency.
- Vision: pretrained detection/vision model plus OCR; preserve frame crops and references.
- Persistence: SQLite and saved frame files.
- Measurement: explicit metric calibration using a visible known reference or confirmed known dimension in the same sweep; otherwise mark unavailable/low confidence.
- Pricing: retrieval adapters for local replacement and used-market sources.
- Validation: deterministic Pydantic/domain checks and code-calculated totals.
- Report: JSON and HTML/PDF generated from the same validated packet.

## Highest-risk technical issue
Metric scale and room geometry. A monocular camera stream does not inherently provide centimetres. A known reference can calibrate a relevant plane, but a known shelf width does not automatically reveal room depth or every wall dimension. Do not claim measurement accuracy without a defensible scale and ground-truth validation. Mark unobservable dimensions unknown or for review.

## Proposed data flow
Camera/microphone → live voice/session controller → frame quality checks → saved evidence frames → live provisional detections → cross-frame association/reconciliation → book/object detection → OCR/identification → metric measurement → local pricing retrieval → validation/checker → packet/report.

Keep capture responsive: slower identification and pricing should run asynchronously and must not block voice guidance.

## Suggested persistence entities
`sweeps`, `frames`, `shelves`, `books`, `items`, `prices`, `review_queue`, `processing_runs`.

## Suggested API surface
- `POST /api/sweeps`
- `POST /api/sweeps/{id}/frames`
- `POST /api/sweeps/{id}/events`
- `POST /api/sweeps/{id}/complete`
- `GET /api/sweeps/{id}/inventory`
- `GET /api/sweeps/{id}/status`
- `GET /api/sweeps/{id}/packet`
- `GET /api/sweeps/{id}/report`

Use SSE or WebSocket for live updates if justified by the chosen architecture.

## Preferred stretch goal
Independent checker that flags duplicate items, evidence/text mismatches, unsupported prices, appraisal-rule violations, scale problems, broken frame references and arithmetic inconsistencies. It must report findings rather than silently overwrite the primary result. Build only after the core works.

## Assignment deliverables
1. Private GitHub repository, README runnable in under 15 minutes, `.env.example`, no secrets.
2. One-take unedited demo video of at most 6 minutes, audible voice, live inventory and final packet.
3. Claim packet JSON, readable report and referenced saved frames.
4. Ground-truth spreadsheet and results against every pass bar.
5. One-page architecture note: pipeline, model responsibilities, metric scale and pricing source.
6. One-page failure log: three worst errors, root causes, proposed changes, cost/sweep and latency/stage.

## Important distinction
The architecture above is a proposal, not a statement about completed code. Revisit it after inspecting and running the provided reference/starter materials and confirming available APIs, device constraints and the room's calibration options.
