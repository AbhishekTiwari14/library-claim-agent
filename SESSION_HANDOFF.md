# Session Handoff — Library Contents Claim Agent

**Project:** Cozmo AI take-home assignment — Library Contents Claim Agent  
**Status:** Assignment and upstream reference inspected. Library-agent implementation awaits approval.  
**Time constraint:** 48-hour assignment window. The brief estimates 15–20 actual hours.

## Current status
- Assignment requirements, pass bars, output contract, constraints and deliverables have been reviewed.
- Tentative architecture and implementation sequence have been planned.
- Preferred stretch goal: independent checker, only after core requirements work.
- **No implementation has started.**
- The assignment document is the supplied DOCX, confirmed by the user. Its embedded link identifies the upstream reference. The workspace contains five Markdown documents and the DOCX, with no application, tests, media, or Git metadata.
- Provisional capture and markets agreed with the user are Android Chrome, India/INR, and US/USD for the same ten books. The exact phone, room and metric reference remain open. The hard cutoff is 48 hours from receipt. The receipt timestamp is unknown.
- Ground truth has not yet been collected.

## Immediate next actions
1. Obtain approval of the audit and sequence. Confirm the receipt time, physical room, phone, accessible live credentials and calibration options.
2. Collect ground truth before tuning and test the unmodified reference on the phone. Select the same ten book IDs for local searches in both countries.
3. After approval, build the first vertical slice. A captured frame should survive a restart, appear in live inventory and resolve from the exported packet. Record stage timings from the start.

## Proposed architecture (not validated)
React + TypeScript frontend; FastAPI backend; real-time voice provider to be selected after a feasibility test; vision/OCR for detection and spine reading; SQLite and saved frame files; explicit metric calibration; retrieval-only pricing; deterministic validation/totals; JSON and HTML/PDF outputs.

Capture must remain responsive while deeper identification and pricing run asynchronously.

## Non-negotiable rules
- Never invent titles, authors, editions, ISBNs, dimensions, room measurements, brands, models or prices.
- Unreadable books remain unidentified.
- Every item/measurement points to a saved frame or timestamp.
- Every price has source, retrieval date, currency and condition assumption; preserve URL where available.
- Prices come from retrieval, not model memory. Label conversions; second-country demo should use local sources for the same 10 books where possible.
- Rare/signed/antiquarian books and unconfirmed artwork go to appraisal.
- Do not claim centimetre accuracy from uncalibrated monocular video.
- Unknown values stay empty/null and are excluded from totals.
- Totals are computed in code.
- Do not ask for barcodes, typed ISBNs, book removal or individual book photos.
- Do not hardcode catalogues, prices or room dimensions.
- Include failures in evaluation; report latency per stage and cost per sweep.
- Do not capture people or personal documents.

## Priorities
**P0:** live camera/voice guidance, book count and identification, evidence provenance, pricing integrity, review queue, deterministic packet, ground truth/evaluation and one-take demo.

**P1:** calibrated spine/room measurements and non-book inventory and valuation. Both are required capabilities with scored pass bars. The independent checker is optional.

**P2:** floor plan, condition grading, multi-room, smart glasses, polish/auth/deployment.

Cut P2 first. Do not cut ground truth, provenance, evaluation or failure analysis.

## Preferred stretch goal
An independent checker that flags duplicates, evidence/text mismatches, unsupported prices, appraisal-rule violations, measurement-scale problems, broken frame references and arithmetic errors. It reports findings; it must not silently overwrite primary results.

## Deliverables
- [ ] Private GitHub repo, README setup under 15 minutes, `.env.example`, no secrets.
- [ ] One unedited demo video <=6 minutes with audible voice, live inventory and final packet.
- [ ] Claim packet JSON, readable report and saved referenced frames.
- [ ] Ground-truth spreadsheet and results against all pass bars.
- [ ] One-page architecture note.
- [ ] One-page failure log with three worst errors, root causes, fixes, cost/sweep and latency/stage.

## Collaboration
ChatGPT is the strategic partner for brainstorming, architecture, planning, trade-offs, debugging discussions and code review. Codex is the implementation partner for repository edits, commands, tests and refactors.

The user is strongest in JS/TS/React/Node and less confident in Python. Keep explanations practical and concise. Clearly distinguish proposed, implemented and tested behavior.

## Open questions
- Which Android model is available, and what camera detail, focus, voice interruption latency and capture route can it sustain?
- What known reference or confirmed dimension can be visible during the same sweep?
- Which physical-book sources can be queried reproducibly in India and the US, within the sweep budget?
- Which real room will be used for ground truth?

## Update after each major session
Record what was implemented and committed, exact tests/commands and results, known failures, decisions and next action.

## Assignment acceptance checklist

All product and submission checks below await project evidence. The original Word document is authoritative.

- [ ] Start with the linked insurance reference. Run it before writing assignment code and explain in the README what was retained, adapted and discarded. Attribute reused components and disclose all pretrained models, APIs, libraries and AI coding tools. Choose any provider/framework. A prompt-only fork is disallowed.
- [ ] Use one enclosed, permitted room with at least 60 books across at least two shelving units and at least eight non-book items. Keep people and documents with personal data out of the sweep.
- [ ] Before tuning, independently record true count, all human-legible titles, both dimensions of 20 spines, 15 hand-checked prices with comparable source types, the full non-book list and tape-measured room geometry. Keep this sheet separate from runtime inputs.
- [ ] Greet the user, confirm country/currency, explain the sweep in one or two sentences. Capture all shelves, walls and floor in one continuous pass, targeting under three minutes. A specific shelf or corner may be revisited within that pass.
- [ ] Support real-time camera and bidirectional voice. Say what is being logged, identify blur, glare, occlusion and missed shelves in time to recover, and ask for slower or closer views. Ask short questions about unseen facts. Show inventory updates while walking and apply spoken interruptions, corrections and exclusions to the correct lines.
- [ ] Count individual upright, flat and stacked spines. Read title, author and publisher when visible, resolve the work, and assign edition/ISBN only with evidence. Keep unreadable books counted and unidentified, with dimensions where supported.
- [ ] Report spine height/thickness in cm and total shelf run in m. Explain scale and its scope. The brief permits LiDAR, a known object or shelf dimension, or supported standard book formats. Preserve evidence, method and confidence for measurements.
- [ ] Price each identified ordinary book for new/equivalent replacement and used value in the primary market. Preserve the retrievable source, URL, retrieval date, currency and assumed condition. If local lookup fails, disclose it and label any foreign-market conversion. If no price exists, explain and exclude. Set an appraisal threshold and route rare, signed, antiquarian or above-threshold books to human appraisal without assigning an automatic price.
- [ ] Demonstrate local pricing in the second country for the same ten books. Record attempts, matches, conditions, conversion status and misses for each ID in both markets. Evidence of local coverage is distinct from a currency conversion.
- [ ] Inventory all non-book contents, including shelving, furniture, appliances such as coffee machines, lamps, portraits/framed art, rugs, electronics and decor. Record category, visible material, supported approximate dimensions, legible brand/model and a frame. Give local sourced replacement cost or a sourced range for uncertain models. Ask whether artwork is a print and default to appraisal until confirmed.
- [ ] Derive length, width, ceiling height, floor and total wall areas from this sweep. Report areas in m² and ft², state the treatment of irregular shapes, and report shelved wall area separately. No separate measuring pass for inference.
- [ ] Finish slower identification, pricing and measurement after capture as needed. Within five minutes of sweep end, read a summary aloud and deliver one JSON packet plus an HTML or PDF report generated from it. Include each uncertain line in the review queue with a reason.
- [ ] Preserve every required contract field below, even when its value is empty. Every figure traces to its source lines and openable frame or timestamp. Monetary figures also trace to a retrievable price URL and date. Generate and validate totals in application code. Explain unsupported measurements/values and list exclusions.

| Contract section | Required fields in the brief |
|---|---|
| `sweep` | `id, captured_at, device, duration_s, country, currency` |
| `room` | `length_m, width_m, height_m, floor_area_m2, wall_area_m2, shelved_wall_area_m2, scale_method, confidence` |
| `books[]` | `id, shelf, position, frame_ref, status, title, author, edition, isbn, spine_height_cm, spine_thickness_cm, id_confidence, replacement_cost, used_value`. Status values are `identified, unidentified, needs_appraisal`. |
| Book prices | Replacement requires `amount, source, url, retrieved_at, converted`. Used requires `amount, source, url, retrieved_at, condition_assumed`. Carry condition, currency and conversion information for both as required by the prose. |
| `items[]` | `id, category, description, brand_model, frame_ref, dimensions_cm, status, replacement_cost, confidence`. Dimensions have `w, h, d`. Status values are `priced, range, needs_appraisal`. Cost has `low, high, source, url, retrieved_at`. |
| `totals` | `book_count, books_identified, books_unidentified, shelf_run_m, books_replacement_cost, books_used_value, items_replacement_cost_low, items_replacement_cost_high, excluded_from_totals` |
| `review_queue[]` | `ref_id, reason` |

The brief permits additional fields. Publisher, material, square feet, measurement evidence, conditions and the comparison market need explicit representation to satisfy the prose. An ordinary item with no source can retain an empty status with a review reason. Declare the treatment of appraisal items in the count breakdown and the meaning of the numeric exclusion field.

### Evaluation, conduct and submission

- [ ] Evaluate the complete room, including missed shelves, without selecting successful frames. Report count within 5%, at least 70% of human-legible titles correct, and at most 3% confidently wrong. Define denominators and the confidence rule before evaluating.
- [ ] Report spine dimension errors against the 20 measured books (within 15%), price errors on the 15 hand-checked books (within 25%, same source type), and at least 80% of non-books found with the correct category. Show individual results and missing outputs so the aggregation is auditable.
- [ ] Report floor area within 10% and total wall area within 15% against tape. Record strictly under five minutes from sweep end to packet. Report actual pass/fail, latency per stage and cost per sweep.
- [ ] Separate identification, pricing and measurement into testable stages with individual outputs. State assumptions. Avoid barcode scans, ISBN typing, removing books, individual item photos, hardcoded catalogues/prices/dimensions, model-memory prices, guessed titles and automatic valuations of appraisal items. No training from scratch. Justify any fine-tuning. Keep the code explainable line by line.
- [ ] Deliver a private GitHub repo shared with the reviewers, a README verified from a clean setup in under 15 minutes, an `.env.example` and no committed secrets.
- [ ] Record the entire sweep, audible agent, updating inventory and final packet in one unedited take of at most six minutes. No speeding up, stitching or editing. The sum of actual sweep and waiting time must fit the video.
- [ ] Deliver the same run's `claim_packet.json`, readable report and all referenced frames. Deliver the ground-truth spreadsheet with system results beside each pass bar.
- [ ] Deliver a one-page architecture note with a pipeline diagram, model responsibilities, metric scale and price sources. Deliver a one-page failure log with the three worst errors, root causes, what was tried, proposed changes, cost/sweep and latency/stage. Show a measured fix for at least one failure for the strong rubric, and state what two more weeks would enable.
- [ ] Reply to the original email by receipt + 48 hours with the repo link, video link and four accompanying deliverable groups. A missing deliverable scores zero for its rubric part. The brief reserves ownership to the applicant and use to evaluation. Late submissions are noted.
- [ ] Prepare for a 60-minute review with a 15-minute architecture walkthrough, a live unseen shelf and room compared with reviewers' count and tape, then questions on code and failures. Rubric weights are accuracy 30%, pricing integrity 20%, live sweep 20%, engineering 15% and failure analysis 15%.

Optional only after core evaluation: a floor plan, condition grading feeding used values, multi-room merging, an independent checker that reports disagreements, or head-worn capture. The brief gives no credit for polish, authentication, deployment or a policy database.

## Verified reference run, 6 December 2026

Inspected the DOCX text, tables and hyperlink relationships, all five local Markdown files, and the [linked reference at the inspected commit](https://github.com/Shubhamsaboo/awesome-llm-apps/tree/6927eee5c8d460b17bf44c05915d15ca9bd94098/voice_ai_agents/insurance_claim_live_agent_team). The reference contains the README, Apache-2.0 repository license, dependency and environment files, ADK graph, intake schemas/rules, mock policy directory, examples, FastAPI server and live tools, HTML/CSS/JS client, optional avatar, notebook screenshot, three Python test modules and two Node test scripts. The reference was run in a temporary sparse checkout outside the assignment folder.

| Command or request | Observed result |
|---|---|
| `rg --files --hidden --no-ignore -g '!.git'` and `git rev-parse --show-toplevel` in the assignment folder | Six files. Git reported this is not a repository. There is no assignment app, dependency manifest, lint/type-check config or test suite to run. |
| `git clone --filter=blob:none --depth 1 --sparse https://github.com/Shubhamsaboo/awesome-llm-apps.git "$env:TEMP\cozmo-library-reference-audit"`, then `git sparse-checkout set voice_ai_agents/insurance_claim_live_agent_team` in the clone | Initial network attempt failed. Approved network access succeeded. Inspected commit `6927eee5c8d460b17bf44c05915d15ca9bd94098`. |
| `py -0p`, `uv venv --python 3.12 "$env:TEMP\cozmo-ref-venv"`, then `uv pip install --python "$env:TEMP\cozmo-ref-venv\Scripts\python.exe" -r requirements.txt` | The Windows launcher reported no registered Python. A temporary uv-managed Python 3.12.16 environment installed all 53 resolved packages. A SQLite in-memory `SELECT 1` returned 1. |
| `python -m unittest discover -s tests -p 'test_*.py'` | 55 passed in 2.717 s. Python commands here use the temporary environment's interpreter. |
| `node tests/client-regressions.cjs` and `node tests/avatar-player.cjs` | 18 client and 7 avatar tests passed on Node 24.11.1. Devices and model calls are mocked in the suites. |
| `python -m uvicorn live_demo.server:app --host 127.0.0.1 --port 4177` | Server started. GET / and /api/health, POST /api/sessions, GET the created session and its packet, and DELETE of the audit session all returned HTTP 200. The empty intake ZIP opened and contained `claim.md` and `evidence.json`. |
| WebSocket /ws/live for that session | Connection accepted, then the server reported a Google API key was required. Health reported `has_api_key=false`. No credentialed call, real-device camera, audible speech or physical sweep was verified. |

### Implications for implementation

- Keep the browser media capture, PCM playback/interruption handling, FastAPI WebSocket events and background update patterns as candidates for selective reuse. The reference stores intake sessions in memory, caches its ADK workflow by revision and pins selected photos. Its frontend sends a 512-pixel-wide JPEG every second and the server caps pinned photos at 20. Test full-resolution evidence alongside a lightweight guidance stream. Build durable sweep/frame/item IDs and links in the assignment.
- The reference server checks loopback host and peer for both HTTP and WebSocket traffic. Chrome documents USB port forwarding to phone localhost for a bench test. A walkable connection and simultaneous media permissions require the actual handset. [Chrome Android port forwarding](https://developer.chrome.com/docs/devtools/remote-debugging/local-server) · [Media capture requirements](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia) · [Gemini Live interruption handling](https://ai.google.dev/gemini-api/docs/live-guide)
- Keep the original reference's policy rules, sample records, sketch and avatar out of the library workflow. Build shelf coverage, reconciliation, OCR, calibration, both price markets, appraisal routing, deterministic packet totals and evaluation independently. Record provenance for individual pieces reused. FastAPI/Pydantic ran here. React/TypeScript, durable SQLite evidence storage and the proposed vision/pricing stages have no assignment implementation.
- A planar reference can support measurements on the applicable plane. Room depth, ceiling height and additional walls need their own observable geometry in the same pass. Keep the ground-truth tape measurements out of inference. [OpenCV projective geometry](https://docs.opencv.org/4.x/d9/dab/tutorial_homography.html)
- For one public sample work, Indian and US merchants expose physical offers and condition information. The sample pages describe different formats or ISBNs. Their existence verifies a possible source type only. Automated access, edition-equivalent coverage, availability, speed and 10-book coverage remain untested. Google Books sale data describes the eBookstore. [Bookchor India example](https://www.bookchor.com/book/9789390085545/atomic-habits) · [ThriftBooks US example](https://www.thriftbooks.com/w/atomic-habits-an-easy--proven-way-to-build-good-habits--break-bad-ones_james-clear/19493521/) · [Google Books volume fields](https://developers.google.com/books/docs/v1/reference/volumes)

**Next recommended task after approval:** establish ground truth and perform a short Android Chrome trial on the actual shelf with a configured live model. Record an interruption, inspect a spine crop at captured resolution and identify which shelf and room dimensions the sweep can support. Keep the exact device, room and calibration method open until there is physical evidence.
