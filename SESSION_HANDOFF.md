# Session Handoff — Library Contents Claim Agent

**Project:** Cozmo AI take-home assignment — Library Contents Claim Agent  
**Status:** M2 and the first M3 capture block have automated coverage. M3/M4 now displays provisional per-frame book proposals. Detector accuracy, credentialed voice and physical Android testing remain open.

## M3/M4 desk detection slice

**Follow-up failure investigation.** The exact Scofield PNG reproduced 0-of-6. Every physical spine had a correctly localized raw COCO book proposal below the fixed 0.25 confidence threshold. No integration fix was indicated. A separate pretrained spine detector matched 1/6 upright books with one extra and 1/6 stacked books with 15 extras. The live detector, its threshold, and the separation of provisional observations from claim totals are unchanged. The frozen development set, raw output tables, four overlays, timings and reproduction commands are in the [desk failure analysis](benchmarks/desk/README.md).

Capture takes a first frame when the preview starts and schedules the next eight seconds after each successful upload acknowledgement. Upload and encoding time add to that interval. Failed uploads await retry. The screen now dispatches a separate analysis request after validating the acknowledgement. Slow analyses are processed in submission order. Camera and voice do not await the detector. Closing the page can discard browser-queued requests; saved originals can be replayed via the API.

The detector reads checksum-verified M2 bytes, letterboxes to 640 × 640 for CPU YOLOv10n, filters COCO class 73 at confidence 0.25 and maps boxes back to the original pixels. The latest completed image, boxes, frame-local count and original evidence link appear together. Frame identity and capture time apply to every box in its stored analysis. Successful results persist under a unique frame ID. Failures remain retryable and do not become zero-detection results. No provisional observation writes a claim line.

**Real-photo check.** Pete unseth's [Scofield books](https://commons.wikimedia.org/wiki/File:Scofield_books.png), CC BY-SA 4.0, shows six distinct spines labelled I–VI. The public 500 × 597 rendition contains no people or personal documents. Its SHA-256 is `0eee4ba512bcee9fc0544276607e62c1841659b7a9d93e81804743c955a92801`. Uploaded to an isolated fixture sweep with a synthetic timestamp, it produced **0 detections, 6 misses and 0 extras**. Processing took **550.0 ms** inside the analysis endpoint, including cold model initialization and excluding upload and database persistence. A separate direct detector invocation took 354 ms. No parameter tuning followed this sample.

PowerShell commands used for the direct check and project verification:

```powershell
.venv\Scripts\python.exe -c "import os,time; from pathlib import Path; from claim_agent.detection import detect_books; data=(Path(os.environ['TEMP'])/'cozmo-scofield.png').read_bytes(); start=time.perf_counter(); print(detect_books(data)); print(time.perf_counter()-start)"
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\ruff.exe check claim_agent tests
.venv\Scripts\ruff.exe format --check claim_agent tests
.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests
node --check claim_agent/static/sweep.js
git diff --check
```

The original 12 tests passed before implementation. New API tests simulate boxes or a detector exception to verify restart/replay identity, claim isolation, evidence retention and retry. The browser test uses synthetic camera input and a delayed simulated detector response to check capture progress and display before ending the sweep. These tests measure application behavior. The photo check above used the actual model. During verification, mypy flagged missing ONNX typing metadata and a test annotation, and Playwright rejected a built-in list method as a route handler. Both issues were corrected.

Final verification: all 15 tests passed in 39.663 seconds. The delayed browser check received a second acknowledged upload before releasing the first analysis response. Ruff lint, formatting, mypy (10 Python files), JavaScript syntax and Git whitespace checks passed.

Changed files include `claim_agent/detection.py`, `api.py`, `storage.py`, the capture HTML/JS, `requirements.txt`, `.gitignore`, two test modules, README and the three planning documents. The model weights are installed locally under `models/`; fresh checkouts require the README download. Ground truth, horizontal-stack performance, handset latency and cross-frame reconciliation remain open. The next desk check should compare predictions on another labelled shelf with upright and horizontal books before promoting any proposals into inventory.

**Time constraint:** 48-hour assignment window. The brief estimates 15–20 actual hours.

## Current status
- Assignment requirements, pass bars, output contract, constraints and deliverables have been reviewed.
- Tentative architecture and implementation sequence have been planned.
- Preferred stretch goal: independent checker, only after core requirements work.
- The authoritative DOCX links to the inspected upstream reference. The current Git workspace now contains an independently implemented M2 API, tests and a labelled synthetic export.
- Provisional capture and markets agreed with the user are Android Chrome, India/INR, and US/USD for the same ten books. The exact phone, room and metric reference remain open. The hard cutoff is 48 hours from receipt. The receipt timestamp is unknown.
- Ground truth has not yet been collected.

## Immediate next actions
1. Run the capture screen on port 8000 using the [Windows and Android instructions](README.md#run-locally). On the phone, verify preview, frame detail and an audible interrupted conversation. A short bench check can happen before the evaluation room becomes available.
2. When the room is available, confirm calibration options and collect ground truth before tuning.

## M3 capture and voice verification, 6 December 2026

The root screen confirms country and currency, requests a rear-facing camera and microphone independently, and previews the camera. It captures on startup and eight seconds after each successful upload. The JPEG canvas uses the current videoWidth and videoHeight. An acknowledged M2 response creates the visible link and size. An unconfirmed upload can be retried with the original bytes and ID. End sweep releases media, waits for the current upload, and posts the measured duration to the same sweep. The server accepts a retry of an already saved frame after completion and rejects new frames.

The audio path uses a server-only Gemini key, PCM over a same-origin WebSocket and the reference's playback queue and interruption pattern. The provider receives audio only. A missing key releases the mic while camera capture continues. No credentialed Gemini call or physical phone observation was made in this block.

| Automated check | Observed result |
|---|---|
| Before editing, `.venv\Scripts\python.exe -m unittest discover -s tests -p test_evidence.py -v` | All 7 M2 tests passed. |
| Final PowerShell run with `$env:CAPTURE_TEST_PORT = '8000'` followed by `.venv\Scripts\python.exe -m unittest discover -s tests -v` | 12 passed in 31.818 seconds, including all 7 M2 tests, 3 capture/voice API tests and 2 headless desktop Chrome tests. |
| Browser with simulated camera and mic | Requested the environment camera. With no key, the mic track ended. A forced HTTP 503 left the upload unconfirmed with no saved link. Retry yielded a working link with the stream's exact dimensions. A second automatic upload completed. The ended US/USD test sweep held two frames, an elapsed duration and zero books. |
| Browser with simulated provider messages | Real Web Audio scheduled two output buffers, stopped both on interruption, scheduled the subsequent response, and stopped it on sweep end. The worklet sent microphone PCM chunks. |
| Server with simulated provider session | Sent a locale-aware greeting request and forwarded input PCM. An interrupted provider message containing stale audio emitted only the stop control. Audio from the following turn reached the client. |
| `.venv\Scripts\ruff.exe check claim_agent tests`, `.venv\Scripts\ruff.exe format --check claim_agent tests`, `.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests` | Lint, formatting and type checks passed across 9 Python files. |
| `node --check claim_agent/static/sweep.js`, `node --check claim_agent/static/voice.js`, `node --check claim_agent/static/microphone.js` | All three parsed successfully. |

The initial dependency download was blocked by sandbox networking and succeeded with approved access. Initial lint and type checks found style and test-annotation issues, corrected before the final run. All browser tests used isolated, labelled fixture storage and synthetic media. The API, UI and voice WebSocket shared port 8000 in the browser checks.

**Remaining handset test.** With a Gemini Live key set on Windows, forward phone port 8000 to PC 127.0.0.1:8000 and open http://localhost:8000/ in Android Chrome. Confirm rear-camera selection, focus and frame readability. Interrupt the audible greeting mid-sentence with a new question and listen for queued speech to stop and a relevant answer. Record perceived delay and whether camera frames continue. The automated checks do not measure acoustic echo, handset latency, model access or real speech understanding. Scene-aware guidance, OCR, inventory corrections, pricing and geometry remain deferred.

**Changed files.** `claim_agent/static/` contains the capture screen, styles, voice playback and microphone worklet. `claim_agent/voice.py` contains the Gemini bridge. `api.py`, `storage.py` and `models.py` add capture completion. Tests are in `tests/test_capture.py` and `tests/test_browser_capture.py`, with an optional port parameter in the existing server test helper. Dependency manifests, `.env.example`, README, the M3 checklist, D-012 and this handoff were updated. The reference license is in `third_party/reference-LICENSE`.

## M2 verification, 6 December 2026

Sweep creation, timestamped frame upload/retrieval, explicit unidentified-book observations, inventory counts, JSON retrieval and portable ZIP export are available. Uploading a frame creates zero books. One explicit observation counts as one physical book, adds a reason to review, leaves metadata, dimensions and per-book price amounts null, and contributes zero to included valuations. Storage checks both sweep ownership and saved bytes. Posting an observation requires a specific nonblank review reason.

The end-to-end test creates a sweep, uploads a synthetic image and submits an observation over HTTP. It stops the first Uvicorn process, starts another against the same SQLite database and files, then retrieves and exports. After both servers stop, it moves the extracted folder, checks HTML links, decodes the image and compares its bytes with the upload. Separate tests cover absent/foreign frame references, changed or missing files on disk, invalid input, same-ID retries and conflicts, multiple observations sharing a frame, and the non-book output schema. The fixture source, example files and test databases are independent of the normal data directory.

| Command from repository root | Final result |
|---|---|
| `.venv\Scripts\python.exe -m unittest discover -s tests -v` | 7 passed in 12.041 s, including the real process restart. |
| `.venv\Scripts\ruff.exe check claim_agent tests` | All checks passed. |
| `.venv\Scripts\ruff.exe format --check claim_agent tests` | All 6 Python files formatted. |
| `.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests` | No issues in 6 source files. |

The initial dependency install hit the sandbox's network restriction. The approved download succeeded. The first lint pass reported 9 findings. Import ordering and test literals were corrected, and the temporary ZIP's response-owned lifetime was documented. An initial six-test run passed with a test-client deprecation warning. The final suite uses HTTPX2 and adds the shared-frame case.

The [example packet](examples/m2-fixture/claim_packet.json) was exported from another isolated API run, copied into `examples/m2-fixture/`, reopened at 960 × 540 and checked against the uploaded bytes. Its image SHA-256 is `64a9f737379fb5fe34733f1352e1b58199ea3ec8770c713bd623b8592aac2478`.

Files added for M2 include `claim_agent/{__init__,api,models,storage,packet}.py`, `tests/test_evidence.py`, `requirements.txt`, `requirements-dev.txt`, `.gitignore`, `.env.example`, `README.md` and the three example export files. Planning updates are limited to this handoff, the M2 checklist in `IMPLEMENTATION_PLAN.md` and D-011 in `DECISIONS.md`.

Real-device capture and voice, OCR/detection, metric measurements, sourced pricing, ground truth, pass bars and a timed clean-machine README setup remain unverified. There is no camera UI, generic event feed, autonomous observation creation or pricing stage in M2.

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

### Findings at the time of the reference audit

- Keep the browser media capture, PCM playback/interruption handling, FastAPI WebSocket events and background update patterns as candidates for selective reuse. The reference stores intake sessions in memory, caches its ADK workflow by revision and pins selected photos. Its frontend sends a 512-pixel-wide JPEG every second and the server caps pinned photos at 20. Test full-resolution evidence alongside a lightweight guidance stream. Build durable sweep/frame/item IDs and links in the assignment.
- The reference server checks loopback host and peer for both HTTP and WebSocket traffic. Chrome documents USB port forwarding to phone localhost for a bench test. A walkable connection and simultaneous media permissions require the actual handset. [Chrome Android port forwarding](https://developer.chrome.com/docs/devtools/remote-debugging/local-server) · [Media capture requirements](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia) · [Gemini Live interruption handling](https://ai.google.dev/gemini-api/docs/live-guide)
- Keep the original reference's policy rules, sample records, sketch and avatar out of the library workflow. Build shelf coverage, reconciliation, OCR, calibration, both price markets, appraisal routing, deterministic packet totals and evaluation independently. Record provenance for individual pieces reused. FastAPI/Pydantic ran here. React/TypeScript, durable SQLite evidence storage and the proposed vision/pricing stages have no assignment implementation.
- A planar reference can support measurements on the applicable plane. Room depth, ceiling height and additional walls need their own observable geometry in the same pass. Keep the ground-truth tape measurements out of inference. [OpenCV projective geometry](https://docs.opencv.org/4.x/d9/dab/tutorial_homography.html)
- For one public sample work, Indian and US merchants expose physical offers and condition information. The sample pages describe different formats or ISBNs. Their existence verifies a possible source type only. Automated access, edition-equivalent coverage, availability, speed and 10-book coverage remain untested. Google Books sale data describes the eBookstore. [Bookchor India example](https://www.bookchor.com/book/9789390085545/atomic-habits) · [ThriftBooks US example](https://www.thriftbooks.com/w/atomic-habits-an-easy--proven-way-to-build-good-habits--break-bad-ones_james-clear/19493521/) · [Google Books volume fields](https://developers.google.com/books/docs/v1/reference/volumes)

**Next recommended task when the physical environment is available:** establish ground truth and perform a short Android Chrome trial on the actual shelf with a configured live model. Record an interruption, inspect a spine crop at captured resolution and identify which shelf and room dimensions the sweep can support.
