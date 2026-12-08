# Session Handoff — Library Contents Claim Agent

**Project:** Cozmo AI take-home assignment — Library Contents Claim Agent  
**Status:** Audited sweep `9e29d1db` (`D-029`): resolved frame-selection coverage gaps, unidentified partial duplicate inflation, wrongly held adjacent spines, and double-exclusion in `reconciliation.py`; integrated Gemini Live `Behavior.NON_BLOCKING` `record_observation` tool calling with strict saved `frame_id` validation, SQLite `live_observations` persistence, and conservative post-sweep corroboration (`Packet.live_observations`).

## Sweep `9e29d1db` coverage/reconciliation fixes & Live `record_observation` (`D-029`)

1. **Sweep `9e29d1db` (`68` frames, `9` -> `15` confirmed books, `8/8` Vision frames in `53.23 s`):**
   - Contact-sheet (`contact_9e29d1db.jpg`) and `vision_cache` audit showed Bucket 1 (`1d259ffe`) starved flat-stack close-up `#14` (`18888348`), `85fbf7ba` hit `503` at `err_limit=4`, `620c89ec` (`raw_text="eleven minutes"`, `title=None`) skipped duplicate flagging, `575a246a` (`3c59f618` left thin blue spine) was held via same-frame affine neighbor projection, and a partial `unidentified` match poisoned `seen_named`.
   - Fixed `_frame_clarity_score` / `select_representative_frames` (`GEMINI_VISION_MAX_FRAMES=8` in `.env`/`.env.example`, dead-frame `sharpness > 1.0` filter, balanced YOLO/sharpness scaling, `preferred_frame_ids` boost from live observations, `503` `err_limit = 3`), guarded wide-view holds against same-frame co-observations (`< 1.25x`), excluded partial `unidentified` title duplicates without poisoning `seen_named`, and verified isolated `9e29d1db` replay (`data/claims.sqlite3` baseline untouched) recovered `8/8` frames cleanly (`15` confirmed books + `3` duplicate candidates excluded, `53.23 s` reconcile).
2. **Gemini Live `record_observation` (`claim_agent/models.py`, `storage.py`, `voice.py`, `reconciliation.py`):**
   - Snapshot telemetry now includes explicit `saved_frame_id=<uuid>`; `open_session` registers `record_observation` (`Behavior.NON_BLOCKING`, `FunctionResponseScheduling.SILENT`); `VoiceGuide.handle_tool_call` validates `frame_id` against the current sweep, rejects unknown/closed/stale IDs (never attributing delayed calls to the latest frame), persists to SQLite `live_observations`, corroborates/enriches tracks conservatively during reconciliation without inventing boxes, and routes unlocalized/ambiguous calls to `review_queue` while exporting `Packet.live_observations`.

## Sweep `036ae9be` `5/6` failure audit, `thinking_config` fix, and `503` resilience (`D-028`)

1. **Exact causes of `036ae9be-dd65-4a71-97e9-c9ba72935c8c` (`37` frames, `158.037 s` capture) failing `5/6` frames:**
   - Frame `F06` (`bfd6d0b4`) succeeded in `21.906 s` (`3,265` tok -> `12` books, `8` identified titles, `3` non-book items), then two fast concurrent `503 UNAVAILABLE` errors hit `gemini-3.1-flash-lite` and tripped `consecutive_errors >= 2`, blacklisting it permanently for all remaining 5 frames.
   - Fallback #1 (`gemini-3.5-flash-lite`) failed with `ClientError (HTTP 400)` because `_thinking_config()` passed `thinking_budget=0` instead of `ThinkingLevel.MINIMAL`, and `gemini-3.7-flash` had the inverse `MINIMAL` `400` bug (`task-2437`). Fallback #2 (`gemini-3.6-flash`) was `429 RESOURCE_EXHAUSTED`.
   - `_frame_clarity_score()` capped sharpness at `600.0` and `yolo_count` at `5`, tying `F06` (`sharp=761.2`) with `F08` (`yolo=11`) and `F09` (`sharp=1858.5`).
2. **Fixes applied (`claim_agent/vision.py`, `.env`, `.env.example`, `tests/test_vision.py`):**
   - Fixed `_thinking_config()` (`3.5-flash-lite`/`3.6` -> `MINIMAL`; `3.5-flash`/`2.5`/`3.7` -> `budget=0`), tracked `model_successes` so proven/concurrent models require `max(4, workers * 2)` errors before tripping and retry fast `503`s (`< 8 s`) up to `3` times with `2–4 s` backoff, updated `_frame_clarity_score()` (`sharpness * 0.35` up to `2000`, `yolo_count` up to `12`, `-400.0` overlap penalty -> selects `F09` `1858.5` & `F26` `965.9` on `036ae9be`), disabled capture prewarm contention (`PREWARM=false`), and expanded fallbacks to `gemini-3.5-flash-lite,gemini-3.7-flash,gemini-3.8-flash`.

## Sweep `ee98d410` post-sweep latency audit & `< 120 s` hardening (`D-027`)

1. **Exact measured timings on `ee98d410-4ce7-4f5b-806e-624f1fee69d4` (`39` frames, `160.767 s` capture):**
   - Total post-sweep live time: **`~184–188 s`** (`> 3 min`, pushing session total `~346 s` near `6 min` recording cap).
   - **Critical path (`~91%`, `~166–168 s` inside `/reconcile`):** primary `gemini-3.6-flash` hit `429` (`~1–2 s`), `load_bytes` `0.850 s`, `select_representative_frames` (`6/39`) `1.356 s`, then `gemini-3.1-flash-lite` ran **serially (`concurrency=1`) at `4.0 RPM` (`15 s` interval)** under a `50 s` timeout and `160 s` deadline. `F00` (`7.026 s`), `F09` (`504` + retry `29.655 s` = `85.61 s` gap), and `F16` (`504` + retry `3.860 s` = `54.16 s` gap) left `< 9 s`; `F22` then sent a clamped `~2 s` request (`ClientError HTTP 400`), skipping `F28` and `F38`.
   - **Downstream stages (`~24.9 s` live / `9.16 s` cached local):** local reconciliation `~4.69 s`, `/identify` `0.007 s`, `/price` **`15.741 s` live** (`6.871 s` cached), `/detect-items` `2.009 s`, `/price-items` `0.046 s`, `/packet` `0.111 s`, `/summary` `0.104 s`.
2. **Fixes applied (`claim_agent/vision.py`, `api.py`, `.env`, `.env.example`, `tests/test_vision.py`):**
   - Added `vision_rpm_for_model` (`12.0 RPM` for Flash-Lite vs automatic `4.0 RPM` cap on heavier fallback models), thread-safe `state_lock` writes for `concurrency=2`, an `8.0 s` minimum viable deadline guard preventing doomed tail `HTTP 400` calls, and bounded background `schedule_capture_prewarm` (`GEMINI_VISION_PREWARM=true`, max `3` sharp frames `>= 35 s` apart, deduplicated against `_PREWARM_FUTURES`).
   - Updated `.env` and `.env.example` to `gemini-3.1-flash-lite` primary, `gemini-3.5-flash-lite,gemini-3.6-flash` fallback, `concurrency=2`, `12 RPM`, `35 s` timeout, and `85 s` Vision deadline (**typical projected live post-sweep latency `~48–65 s`, `< 112 s` bounded worst-case**).

## Sweep `e3a14703` reconciliation, duplicate count separation, and verified pricing (`D-026`)

1. **Priority 1 — Reconciliation & duplicate count separation (`claim_agent/reconciliation.py`, `models.py`, `packet.py`, `static/sweep.js`):**
   - Baseline `e3a14703-15eb-44cb-9e0a-da4a305c8a88` (`50` frames, `6/6` cached `gemini-3.1-flash-lite` frames, `14` GT books) had `24` books (`17` identified, `7` unidentified, `6` `duplicate_review_excluded`) because `_order_consistent` rejected horizontal shelf alignments (`View 3 -> View 0`, `View 3 -> View 2`) on vertical center shifts and Pass-2 discarded 5-pair matches when 1 moved stack outlier (`Comparative Politics`) inverted order.
   - Updated `_order_consistent` via `_pair_inversions` to validate along the shelf's dominant axis (matching `_anchor_order_matches`) and added `_filter_consistent_anchors` to prune minority contradictory Pass-2 outliers while keeping confirmed geometric anchors untouched.
   - Separated confirmed physical counts (`Totals.book_count`, `Totals.books_identified`, `Totals.books_unidentified`) from `duplicate_candidates_excluded` (`exclude_if=0`), reporting both clearly in `report_html`, `final_summary`, and `sweep.js` while retaining all `Book` entries, evidence, and duplicate-review warnings.
2. **Priority 2 — Retailer matching & SQLite sourced offer cache (`claim_agent/india_sources.py`, `storage.py`, `pricing.py`, `.env.example`):**
   - Audited Bookscape (`The Secret`, `The Psychology of Money`, `Eleven Minutes`, `The Alchemist`) and Bookchor (`How to Win Friends & Influence People`) failures: Bookscape previously aborted with `Too many matching listings to verify` because regional translations and mismatched authors inflated slug lists, whereas `author` was ignored by `matches_book`. Meanwhile `The Secret` (`Simon & Schuster`, `REVISED EDITION`) and `How to Win Friends & Influence People` (`FP Classics` vs Bookchor `9788193883433` unbranded/non-`FP Classics` reprint) were honestly excluded by strict edition/publisher rules.
   - Added pre-cap filtering on Bookscape (`English`/`Eng`, `Available`, physical `Casing`, `author`, `publisher`) requiring a compatible contributor when `author` is given, added Bookchor search-card author filtering + `author` validation in `matches_book`, and implemented persistent SQLite `offer_cache` (`PRICING_OFFER_CACHE_TTL_S=86400.0`) enforcing `market == "IN"`, `currency == "INR"`, matching `condition`, freshness TTL, and full `select()` verification.
3. **Offline cached `e3a14703` replay (`data/claims.sqlite3` baseline untouched, `0` Gemini calls):**
   - Baseline -> After: reconciled physical books **`24` -> `14`** (`11` identified, `3` unidentified, **`0` duplicates**), non-book items **`9`**, verified replacement total **`INR 0.00` -> `INR 1926.00`** (`The Psychology of Money` INR `288.00` Bookscape Jaico `9789390166268`; `Eleven Minutes` INR `1638.00` Bookscape HarperCollins `9780060589288`), stage latency **`33.86 s`** (`reconcile 9.24 s`, `identify 0.02 s`, `price 17.48 s`, `detect-items 6.82 s`).

## Sweep `1e11aab1` `429` outage recovery, `gemini-3.1-flash-lite` benchmark, and readiness probe (`D-025`)

1. **Exact `429` root cause & model quota audit (`1e11aab1-7bc6-4337-b703-d6aec93f4a19`):**
   - Server log (`task-1806.log`) and `1`-token `generateContent` error JSON proved both `gemini-3.6-flash` (`429`) and `gemini-3.5-flash` (`429`) hit `GenerateRequestsPerDayPerProjectPerModel-FreeTier` (`limit: 20`, `quotaDimensions.model = "gemini-3.6-flash"`, `retryDelay = 76,602 s`), confirming `3.5-flash` shares the exhausted `20 RPD` pool with `3.6-flash` (NOT RPM or TPM).
   - `gemini-2.5-flash-lite` returned `404 NOT_FOUND`, whereas both `gemini-3.1-flash-lite` (`0.46 s`) and `gemini-3.5-flash-lite` (`0.86 s`, `1M` in / `65k` out) returned active quota on separate free-tier buckets.
   - Controlled 2-frame benchmark of `gemini-3.1-flash-lite` on privacy-safe `1e11aab1` `F07` (`55f9132a`) and `F12` (`f1e976c3`): `6.83 s` (`1559` in / `791` out = `2,350` tok) and `7.65 s` (`1559` in / `933` out = `2,492` tok), `12` accurate book boxes (`9` exact identified titles + `3` conservatively unidentified), `4` accurate non-book items (including `SNITCH`), `0` hallucinations.
2. **Bounded fallback chain & cached readiness probe (`claim_agent/vision.py`, `api.py`, `static/index.html`, `static/sweep.js`, `.env`, `.env.example`, `Start-LibraryClaimAgent.ps1`):**
   - Added configurable `GEMINI_VISION_FALLBACK_MODELS=gemini-3.1-flash-lite,gemini-3.5-flash-lite` (keeping `GEMINI_VISION_FALLBACK_MODEL=gemini-3.1-flash-lite` backward-compatible), per-model `RateLimiter` instances, cache isolation, per-observation `model` tracking, zero retries against exhausted models, and explicit partial/fallback warnings.
   - Added `probe_vision_model`, `check_vision_readiness` (cached `300 s` via `GEMINI_VISION_READINESS_TTL_S`), `GET /api/vision/readiness`, and compact `#vision-readiness` setup readout on Screen 1.
3. **Isolated `1e11aab1` replay (`data/claims.sqlite3` baseline untouched):**
   - `/api/vision/readiness` reported `fallback_available` (`gemini-3.1-flash-lite`). Primary `3.6-flash` hit `429` once (`0.43 s`), transitioned cleanly to `gemini-3.1-flash-lite`, processed `6/6` frames (recovering cleanly from one `504`), and completed the full live pipeline in **`161.440 s`** (`reconcile = 136.084 s`, `identify = 0.019 s`, `price = 15.296 s`, `detect_items = 9.308 s`, `price_items = 0.143 s`, `packet = 0.090 s`, `summary = 0.086 s`, `export = 0.414 s`).
   - Baseline (`Tesseract/YOLO`) -> Replay After (`gemini-3.1-flash-lite`): exported books `5` -> **`12`**, identified titles `0` -> **`9`**, duplicates `0` -> **`0`**, FPs `0` -> **`0`**, non-book items `2` (`bottle`) -> **`13`** (`Gemini Vision`), priced totals `INR 0.00` -> **`INR 1254.00`** new (`Bookscape`) / **`INR 116.00`** used (`Bookchor`), review items `73` -> **`52`** with explicit fallback + `"Incomplete inventory warning"`.

## Reviewer onboarding & reproducibility audit

1. **Documentation & `.env.example` (`README.md`, `.env.example`):**
   - Documented exact Python `3.12` (`3.12.16` tested), `git`, `curl`, optional Google AI Studio key, optional Tesseract `eng` OCR fallback, YOLOv10n ONNX weights (`SHA-256 a77dd863933f184a19e84361c64b788228a7c7dacc2c78939239a96ad3efca3b`), Windows setup (verified) vs macOS/Linux commands (untested here; avoids `--env-file` because `python-dotenv` is not in `requirements.txt`), reviewer phone HTTPS setup (`cloudflared tunnel`, `ngrok`, own Tailscale Serve, or Android USB forwarding), model quotas/thinking-budget fallback table, and troubleshooting.
2. **Verification on fresh clone & clean DB (`git ls-files`, empty SQLite smoke check):**
   - Audited all git-tracked files (`0` secrets, `0` personal capture files, `0` local `Users/` paths or private hostnames).
   - Verified fresh clone install in an isolated folder (`~256 s` total before smoke test) and clean startup against an empty `LIBRARY_CLAIM_DATA` directory (`startup_s = 4.73 s`, HTTP `200`, `Cache-Control: no-store`, `POST /api/sweeps` + empty `GET /packet` `books=0`, `items=0`, `sqlite_created=True`).

## Final submission polish (`D-024` — Duplicate financial protection & `< 240 s` latency)

1. **Duplicate elimination & safe financial exclusion (`claim_agent/models.py`, `vision.py`, `reconciliation.py`, `pricing.py`, `packet.py`):**
   - Merged overlapping intra-frame same-title detections in `validate_frame_inventory` (`_same_frame_duplicate_book`: `IoU >= 0.35` or containment `>= 0.55` when normalized titles match, while preserving side-by-side identical books at `IoU = 0.0`).
   - Tightened `_titles_same_work` in `reconciliation.py` so short single-word titles (like `'INFLUENCE'`) match only leading title prefixes or `>= 0.70` token overlap rather than arbitrary multi-word subsets (`'How to Win Friends & Influence People'`).
   - Added `Book.duplicate_review_excluded` for unlinked cross-frame matching-title sightings that share zero observed `frame_ref`s: preserves every `Book` and its evidence, emits a duplicate-review warning, skips redundant retailer lookups, and excludes uncertain duplicate value from `Totals`.
2. **CPU latency optimization (`claim_agent/alignment.py`, `vision.py`, `reconciliation.py`, `items.py`):**
   - `cProfile` identified `57` full-res `1080x1920` SIFT calls consuming `91.7%` (`51.517 s` of `56.149 s`) of cached `reconcile + detect_items` CPU time. Downscaled `alignment.features` inputs >`960` px (mapping keypoints back into original pixels), replaced SIFT inside `select_representative_frames` with `192 px` FFT thumbnail correlation (`_thumb_overlaps`), switched `_chain_project` callers to lazy `frame_bytes` loading, and bounded non-book YOLO fallback to `8` frames with an explicit incomplete-coverage review note.
3. **Measured cached `d5579853` replay (`5` cached Vision frames + simulated observed `504` on `0992d6fb`, real Bookscape/Bookchor pricing, baseline `data/claims.sqlite3` untouched):**
   - Exported books: `17` → **`13`** (`8` identified distinct titles + `5` unidentified IGNOU/occluded spines, `0` duplicates, `0` false positives); non-book items: `9` `Gemini Vision` items; review entries: `59` (with explicit `"Incomplete inventory warning"`).
   - Corrected totals: `books_replacement_cost = INR 1254.00` (down from `3762.00`), `books_used_value = INR 116.00`, `excluded_from_totals = 20`; `0` missing evidence refs in `export.zip` (`claim_packet.json`, `report.html`, `49` frames).
   - Stage timings (cached replay total **`33.688 s`** vs `~311.6 s` previous live replay): `reconcile = 11.602 s`, `identify = 0.021 s`, `price = 15.215 s`, `detect_items = 5.847 s`, `price_items = 0.099 s`, `packet = 0.140 s`, `summary = 0.132 s`, `export = 0.632 s` (projected live pipeline ~`194–200 s` with `~160 s` Vision API calls, inside existing `sweep.js` timeouts `210 s` / `110 s` / `45 s` and well below `240 s` / `300 s`).
   - Added 3 regression tests in `tests/test_vision.py`; `84/84` full `unittest` suite passed in `140.503 s`.

## Sweep `d5579853` timeout recovery, isolated replay, and Live `record_observation` probe (`D-023`)

1. **Root-cause audit (`d5579853-fdea-426a-b408-d13b3d0cbe34`, `49` frames, `14` GT books):**
   - Server logs (`task-1453.log`) established `/voice` (`gemini-3.8-live`) closed on `/complete` before `POST /reconcile`. Isolated `3e128194` probes with no active Live session confirmed unbounded default thinking (`58–61 s`, `504 DEADLINE_EXCEEDED` / `ReadTimeout`) against the previous `35 s` `HttpOptions.timeout` across `gemini-3.6-flash`, `gemini-3.8-flash`, and `gemini-3.5-flash`.
   - Minimizing thinking resolved latency while preserving `5/5` book recognition on `3e128194`: `gemini-3.6-flash` (`ThinkingLevel.MINIMAL`) `33.78 s` (`2,194` tokens); `gemini-3.5-flash` (`thinking_budget=0`) `28.76 s` (`2,194` tokens). `gemini-3.8-flash` rejected `MINIMAL` (`400`) and timed out at `LOW` (`49.87 s`, `504`), so `GEMINI_VISION_FALLBACK_MODEL` switched to `gemini-3.5-flash`.
   - `/reconcile` dropped to YOLOv10n because `504`/`ReadTimeout` did not trigger single-hop fallback, and `/detect-items` re-ran uncached `analyze_sweep_with_vision`, exceeding `sweep.js` `45 s` timeout so `/price-items`, `/packet`, and `/export` completed before the orphaned worker wrote `5` `Gemini Vision` items from `8316190a` to SQLite (`0` items exported live).
2. **Code changes (`claim_agent/vision.py`, `items.py`, `packet.py`, `static/index.html`, `static/sweep.js`, `.env.example`, `README.md`, `tests/test_vision.py`):**
   - Configured `_thinking_config`, `DEFAULT_VISION_FALLBACK_MODEL = "gemini-3.5-flash"`, `DEFAULT_REQUEST_TIMEOUT_S = 50.0`, `DEFAULT_DEADLINE_S = 160.0`, and extended single-hop fallback to consecutive `ReadTimeout`/`503`/`504` and `401`/`403`/`404` while keeping `429` handling, separate per-model `RateLimiter` instances, cached results, and overall deadline.
   - Added `cache_only=already_reconciled` in `detect_sweep_items` so `/detect-items` reuses `/reconcile`'s Vision results without re-calling failing APIs; added explicit `"Incomplete inventory warning"` in `final_summary(packet)` and the Screen 4 `"Incomplete assessment"` badge/banner.
3. **Isolated 49-frame replay (`d5579853`, pre-seeded only cached `8316190a`, original `data/claims.sqlite3` untouched):**
   - `5` live `gemini-3.6-flash` calls (`25.005 s`, `36.975 s`, `40.445 s`, `44.757 s` OK; `0992d6fb` `12.385 s` `504`), processing `5/6` representative frames cleanly before `160 s` deadline; `/detect-items` made `0` Gemini Vision API calls.
   - Stage timings: `reconcile = 221.707 s`, `identify = 0.023 s`, `price = 32.040 s`, `detect_items = 56.781 s`, `price_items = 0.101 s`, `packet = 0.153 s`, `summary = 0.145 s`, `export = 0.673 s`.
   - Before (baseline DB/export) -> Isolated Replay After: exported book lines `4` -> `17` (`12` identified covering `8` distinct titles + `5` unidentified preserving IGNOU verbatim text `MPS-001 BOOK-1` and `International Relations Theory and Problems`; `4` cross-view/cached duplicates; `0` non-book FPs as books); priced totals `INR 0.00` -> `INR 3762.00` new (`Bookscape`, 3x `The Secret`) / `INR 116.00` used (`Bookchor`, `How to Win Friends`); exported non-book items `0` (`5` orphaned in DB) -> `9` `Gemini Vision` items (`headphones`, `backpack`, `bottle` x2, `beverage can`, `cup`, `shopping bag`, `power strip` x2; `2` duplicates); review entries `99` (DB) -> `71` with explicit `"Incomplete inventory warning"`.
4. **Gemini Live `record_observation` probe (`gemini-3.8-live`):** Verified `Behavior.NON_BLOCKING` function calling works alongside `Modality.AUDIO`, `SpeechConfig(language_code="en-US")`, and `send_client_content` JPEG frames (`record_observation` tool call emitted; deferred rewrite for user sign-off).

## Four-screen mobile-first insurance UI (`claim_agent/static/`)

1. **Design system & layout (`index.html`, `sweep.css`, `sweep.js`, `voice.js`):**
   - Built on the existing HTML/CSS/ES-module stack with zero build tools or external runtime dependencies using Midnight Navy (`#101828`), Royal Blue (`#2563EB`), Soft White (`#F8FAFC`), Emerald (`#059669`), and Amber (`#D97706`), `44px+` interactive targets, `100dvh` + `env(safe-area-inset-bottom)`, `prefers-reduced-motion` support, and compatible `/measure` & `/shelving` styling.
   - **Screen 1 (Setup):** Minimal `Library Claim` header, country/currency inputs, camera/microphone and privacy guidance, and prominent `Start assessment` CTA.
   - **Screen 2 (Live Assessment):** Dark camera-first viewport without cropping saved evidence, real elapsed timer, sharp/blurred quality badge, upload timing telemetry, dedicated AI Guide panel wired to live WebAudio/WebSocket states (`connecting`, `listening`, `speaking`, `disconnected`, `unavailable`), provisional detection overlay + horizontal frame strip, expandable calibration/voice tips, and sticky `Mic | End sweep` thumb dock.
   - **Screen 3 (Processing):** Real API-driven 5-stage pipeline (`Capture complete`, `Reconciliation & visual analysis`, `Spine identification`, `Book & item pricing lookup`, `Packet validation & summary`), elapsed timer (no fake percentage bars), surfaced `review_queue` warnings, duplicate-submit lock, and `Retry reconciliation` recovery keeping saved frames intact.
   - **Screen 4 (Assessment Report):** Verified totals & counts (clearly distinguishing unknown/uncalibrated/`Unavailable`/`Unpriced` from zero), executive summary with synchronous `Play spoken summary`, prominent `Download claim packet` CTA, directly accessible measurement links (`Measure book spines`, `Measure room walls`, `Measure shelving`), and expandable Book Inventory, Non-Book Inventory, Room & Shelving Measurements, and Review & Exceptions sections with source URLs, retrieval dates, and frame provenance.
2. **Verification (`test_browser_capture.py`):**
   - Added `test_four_screen_workflow_responsive_failure_recovery_and_partial_report` verifying `360px`, `390px`, `412px`, `768px`, and `1280px` layouts (`0` horizontal overflow, `>= 44px` interactive controls), unavailable voice fallback, `503` reconciliation retry recovery, and partial/unidentified/priced report rendering (`7/7` browser capture tests + `79/79` full suite passing cleanly).

## Physical sweep 68b3e4c8 recovery (`D-022`)

1. **P0 — Reconciliation failure root cause & fix (`claim_agent/vision.py`, `reconciliation.py`, `static/sweep.js`):**
   - Inspected `68b3e4c8-0fe4-4ef6-83f4-0e3ddd9ed926` (`34` saved frames preserved intact): `gemini-3.6-flash` hit `429` on Frame 1, transitioned to `gemini-3.8-flash`, and `gemini-3.8-flash` returned HTTP `503 ServerError` on Frames 1–3 (`15 s`-spaced retries) and `ClientError` on Frame 4, consuming the `110 s` deadline before running 34-frame SIFT/ORB fallback (~`15–20 s`). Both `End sweep` and `Retry reconciliation` aborted at `sweep.js` `120 s` client timeout.
   - Added a consecutive-error / `4xx` circuit breaker (`consecutive_errors >= 2` or `401/403/404` trips immediate fallback), logged provider HTTP status codes, added a per-`sweep_id` lock in `reconcile_sweep`, and increased `sweep.js` `/reconcile` fetch timeout to `210 s`.
2. **P0 — Live visual awareness (`claim_agent/voice.py`):**
   - Verified `gemini-3.8-live` ignored `send_realtime_input(video=...)` / `media=...` (`"No image"`), whereas `send_client_content(turns=..., turn_complete=False)` with a downscaled JPEG (`<= 768 px`) + local telemetry delivered visual context silently without unrequested speech. Updated `VoiceGuide.update_view` (throttled `>= 3.5 s` under `send_lock`) and removed `"You receive audio only"`.
3. **P0 — Final spoken summary & P1 — English-only speech (`claim_agent/static/voice.js`, `sweep.js`, `index.html`, `packet.py`, `voice.py`):**
   - Unlocked `AudioContext(24000)` synchronously in `End sweep` / `Play spoken summary` tap gestures, kept `#final-summary` text and `#play-summary` visible when audio is blocked/unavailable, surfaced partial/fallback notes in `final_summary(packet)`, spoke explicit error notices on failure, and configured `SpeechConfig(language_code="en-US")` + explicit English-only prompts.

## 4.0 RPM pacing and bounded fallback model (`gemini-3.8-flash`)

1. **Free-tier quota configuration & rate-limit enforcement:**
   - Google AI Studio confirmed `gemini-3.6-flash` and `gemini-3.8-flash` share `5` RPM / `20` RPD limits (vs `15` RPM / `500` RPD for `gemini-3.5-flash-lite`, which previously hallucinated on `F17`). Updated `.env`, `.env.example`, `README.md`, `Start-LibraryClaimAgent.ps1`, and `claim_agent/vision.py` defaults to `GEMINI_VISION_MODEL=gemini-3.6-flash`, `GEMINI_VISION_FALLBACK_MODEL=gemini-3.8-flash`, `GEMINI_VISION_RPM=4.0`, `GEMINI_VISION_MAX_FRAMES=6`, `GEMINI_VISION_CONCURRENCY=1`.
   - Configured `types.HttpRetryOptions(attempts=1)` on `genai.Client` so SDK internal retries cannot bypass `RateLimiter`, moved `limiter.acquire(deadline)` inside every attempt/retry (`>= 15.0 s` spacing at `4.0` RPM), maintained independent per-model `RateLimiter` instances and `(sha256, model, prompt_version)` SQLite cache keys, reused cached fallback entries across `/detect-items`, allowed one bounded transition from exhausted primary to fallback while preserving primary observations and avoiding retries against any exhausted model, and recorded `model` on every `FrameBookBox`, `SpineReading`, and `Item`.
2. **Fallback verification (`0c12e6c4` `F12` + mocked suite):**
   - `client.models.get(model="gemini-3.8-flash")` confirmed availability (`supported_actions=['generateContent', 'countTokens', 'createCachedContent', 'batchGenerateContent']`, `1048576` input / `65536` output tokens). A live single-frame structured request on privacy-safe `0c12e6c4` `F12` (`8539e963`) returned HTTP `503 UNAVAILABLE` ("currently experiencing high demand"). No additional credentialed requests were run to preserve demo quota.
   - Mocked unit tests (`test_vision.py`, `14` tests) verified `4.0` RPM retry spacing (`[0.0, 15.0, 30.0]`), single bounded transition with separate rate limiters and per-observation `model` fields, cache reuse across `/detect-items`, and dual-exhaustion warning + primary preservation.

## Physical book deduplication, Gemini Vision v2 non-book recognition, and concurrent pricing

1. **Physical book deduplication (`claim_agent/reconciliation.py`):**
   - Audited all `28` lines exported at `ec323c7` on cached `cb676c51` (`13` GT books across `F02, F04, F07, F11, F19, F20`): `13` confirmed distinct books, `5` distant zero-text specks in `F02`, `2` border-clipped zero-text slivers in `F04`, `1` wide-view glimpse overlapping close-up books, and `7` unaligned cropped/fuzzy duplicates (`L09/L24`, `L10/L25`, `L11/L16`, `L14`, `L15`, `L26`, `L28`).
   - Added `_unresolved_hold_reason` (holds zero-text edge slivers and distant tiny specks in `review_queue`, plus holds unlinked low-detail wide glimpses overlapping `>= 40%` with close-up identified books without discarding genuine legible books), stopword-filtered & prefix token comparison (`_STOPWORDS`, `_content_tokens`), verbatim anchor co-occurrence still requiring `>= 2` ordered neighbors (`existing_anchors + new_anchor_pairs`), prioritized `require_text` 1-to-1 secondary matching, clipped ORB projection & `_projection_clashes`, and dominant-axis stack tolerance in `_order_consistent` (which also fixed the `F12 <-> F13` split in `0c12e6c4`).
   - **Measured `cb676c51` result (cached `v1`, `0` extra Gemini API calls):** Before (`ec323c7`): `28` exported lines, `13/13` physical matches, `15` duplicates/unheld specks (`+15` count error), `0` misses, `0` FPs, `11/13` titles identified -> After: **`13` exported lines, `13/13` physical matches (`0` misses, `0` duplicates, `0` FPs, `0` raw count error), `11/13` legible titles identified** (`2` unidentified: `MPS-001 BOOK-2`, `MPS-004`), `7` specks/slivers + `1` overlapping glimpse held in `review_queue` (`49` total review entries across stages).
   - **Measured `0c12e6c4` result (cached+live `v2` across privacy-safe `F04, F12, F13` before free-tier `429` on `F21`):** Exported books dropped from `9` (before `_order_consistent` fix) to `7` (`HOW TO WIN FRIENDS`, `CAPF`, and `THE HOUSEMAID` each merged `obs=2` across `F12` & `F13`, while `F04` singleton remains separate per the anti-singleton-dedup rule).
2. **Gemini Vision `v2` non-book recognition (`claim_agent/vision.py`, `models.py`, `storage.py`, `items.py`):**
   - Bumped `PROMPT_VERSION` (`v2-...`) to return structured non-book items alongside books in one full-frame API request without invalidating `v1` book cache (`Storage.cached_vision_legacy`, `GEMINI_VISION_REUSE_V1_CACHE`). Validates normalized boxes, normalizes categories (`Item.category_source = "Gemini Vision"`), rejects `IoU >= 0.65` book overlaps and structural/red-divider false positives, routes artwork/portraits/collectibles to `needs_appraisal`, never infers dimensions or prices, and preserves `YOLOv10n COCO` fallback on `detect_sweep_items`.
   - **Measured non-book evaluation on `0c12e6c4` (`3/6` privacy-safe frames `F04, F12, F13` before `429` on `F21`):** Baseline YOLO COCO recovered `1/8` (`chair`). Gemini Vision `v2` exported `12` non-book lines covering `2` distinct `chair`s (task chair + foreground armchair), `2` distinct `backpack`s, `bottle`, `beverage can`, `mouse pad`, `computer mouse`, `glasses`, `headphones`, and `power strip` (`2` unaligned sightings = `1` duplicate), with `0` divider FPs and `0` book-as-item FPs.
3. **Concurrent pricing throughput (`claim_agent/pricing.py`, `india_sources.py`, `static/sweep.js`, `.env.example`, `Start-LibraryClaimAgent.ps1`):**
   - Added bounded concurrent `value_book` execution (`PRICING_CONCURRENCY=3`), `PRICING_PER_ITEM_TIMEOUT_S=20`, configurable `PRICING_DEADLINE_S=90`, sweep-scoped thread-safe `offer_cache`, gentle per-host request spacing (`PRICING_HOST_MIN_INTERVAL_S=0.2`), deterministic ordering, and `110 s` browser fetch timeout on `/price` (`45 s` on `/detect-items`).
   - **Measured `cb676c51` throughput (`13` books, `11` identified):** `/price` dropped from `30.63 s` (timing out after book 1 with `INR 116.00` used only) to **`15.83 s` total** (`total = 93.16 s` whole pipeline, well under the `5 min` budget), recovering **`INR 1254.00` new (`#13 The Secret`) + `INR 116.00` used (`#1 How to Win Friends`)** with all `11` identified lookups completed.
4. **Remaining known limitations:**
   - Free-tier Gemini `429 RESOURCE_EXHAUSTED` quota interrupted `0c12e6c4` `v2` at frame 4 (`F21`), triggering clean `partial_vision` preservation; a full 6-frame `0c12e6c4` `v2` run remains open once quota resets.
   - Isolated far-view singletons (`F04` in `0c12e6c4`) and unaligned duplicate `power strip` observations across wide orientation jumps still stay separate unless visual/neighborhood evidence links them.

## Gemini Multimodal Vision integration (`claim_agent/vision.py`)

1. **Phase 1 — Model feasibility & free-tier constraints:**
   - Probed `google-genai` `3.7.0` with configured `.env` `GOOGLE_API_KEY`: `gemini-2.5-flash` and `gemini-2.0-flash` returned HTTP `404` ("no longer available to new users"). `gemini-3.6-flash`, `gemini-3.5-flash`, and `gemini-3.5-flash-lite` succeeded with multimodal `ResponseSchema` JSON.
   - `gemini-3.5-flash-lite` hallucinated an author (`Morgan Housel` onto `MPS-003`) and a subtitle on `cb676c51` `F17`; **`gemini-3.6-flash`** is the default `GEMINI_VISION_MODEL` (independent of `GEMINI_LIVE_MODEL`).
   - Free-tier data handling & rate limits: Google's free tier allows human review and model-improvement use of submitted inputs/outputs (do not submit frames with people or personal documents) and enforces ~5–6 RPM burst limits on `gemini-3.6-flash`. Defaults are set to `GEMINI_VISION_MAX_FRAMES=6`, `GEMINI_VISION_CONCURRENCY=1`, `GEMINI_VISION_RPM=6.0`, cached in SQLite `vision_cache` by `(sha256, model, prompt_version)`.
2. **Phase 2 — Controlled 8-frame benchmark (`cb676c51` F05/F08/F15/F17/F20 + `0c12e6c4` F04/F13/F23):**
   - Existing YOLOv10n + Tesseract on the same 8 frames: `26` raw overlapping/multi-book/desk-divider boxes, `0` cleanly separated adjacent books, `0` legible titles (`0%` title accuracy), `~329–500 ms/frame`.
   - `gemini-3.6-flash` on the same 8 full frames: `~39/41` (`~95%`) visible book recall including stacked and narrow upright spines, `0` non-book false positives (desktop chair, red dividers, Coca-Cola can, thermos, and tablet ignored), `18/18` legible spine/cover reads accurate, `1` overconfident partial/blurry read on curved `MPS-004` in `F17` (addressed via explicit verbatim-text grounding checks and prompt rules), `6.9–27.8 s/frame` (`~11.2 s` mean, `~1369` prompt tokens + `~580` output tokens).
3. **Phase 3–4 — Architecture, `cb676c51` full 22-frame replay, and limitations:**
   - Implemented `claim_agent/vision.py` (strict JSON schema, `[ymin, xmin, ymax, xmax]` `0..1000` -> original-pixel conversion, rejecting malformed/OOB/degenerate/`>=85%` background boxes, title-vs-verbatim grounding, duplicate intra-frame suppression at `IoU >= 0.85`, appraisal routing, rate limiter, bounded concurrency/deadline, and `429`/timeout/missing-key fallback).
   - Adapted `reconciliation.py` (`_reconcile_vision_sweep`) with ORB translation/affine matching, short intermediate saved-frame homography chaining (`<= 6` hops), and `>= 2` co-occurring ordered-neighbor registration across unaligned zoom jumps (preserving distinct physical copies of identical titles), plus exclusion matching against live YOLO boxes. `identify_spines` in `ocr.py` preserves `Gemini Vision` readings without running Tesseract over them and retains Tesseract for YOLO fallback books.
   - **Full 22-frame `cb676c51` replay (13 GT books, 6 representative frames selected at `RPM=6.0, concurrency=1`, `0` `429` errors):**
     - Timings: `analysis=7.17 s`, `reconcile+vision=66.54 s`, `identify=0.03 s`, `price=30.1 s`, `detect-items=4.64 s`, `total=108.7 s`.
     - Results before (baseline `c840f2b` / `4074522` YOLOv10n+Tesseract) -> after (Gemini Vision): correct distinct physical books **`2/13` -> `13/13`** (every physical book captured), fully identified legible titles **`0/13` -> `11/13`** (`MPS-001 BOOK-2` partial text and `MPS-004` faded spine kept `unidentified`), exported lines `3` (or `5` baseline) -> `28` (`13` identified, `15` unidentified across unlinked wide/cropped duplicate angles), non-book items `1/8` (`chair`), `0` red-divider false positives, spoken `summary` matches validated `Packet` totals (`INR 0.00` new / `INR 116.00` used for `#1`; remaining books timed out after `price_sweep` 30 s budget or lacked INR match).
     - **Remaining known limitation:** Wide-to-close zoom jumps (`>4x` scale change without ORB links or `>= 2` shared legible neighbors, plus distant wide shots `F02/F03`) still split repeated sightings (`28` lines for `13` GT books) rather than falsely deduplicating singletons. Do **not** deduplicate solely by title.

## Sweep 0c12e6c4 investigation, cache-control, capture timing and anchor fallback

1. **Why sweep `0c12e6c4-4f59-4c08-9b04-5a14e8f0ae30` ran 8.26 s intervals:**
   - The port-8000 Uvicorn process (`PID 15844`) had been running since `10:17:47` (`GET /api/sweeps/.../summary` returned HTTP `404`), and `uvicorn-https-20261207-101747.out.log` showed no `GET /` or `GET /static/sweep.js` requests for `0c12e6c4`, only `/static/measure.js` (`200`) and `/static/sweep.css` (`304`). FastAPI `StaticFiles` also omitted `Cache-Control`, so Android Chrome executed the cached pre-`213ee16` `sweep.js` (`8000` ms / `4000` ms blur; server-logged `dt = 8.22–8.39 s` normal and `4.61–4.73 s` on blur, showing ~270 ms upload/encode overhead rather than slow uploads).
   - Added `Cache-Control: no-store` for `/`, `/static/*`, `/measure`, and `/shelving` in `claim_agent/api.py`, and instrumented `#upload` and `window.__lastCaptureTiming` in `claim_agent/static/sweep.js` with `uploadMs` and `nextIntervalMs` (`4000` / `2500` ms).
2. **Poor initial anchor (`F04`, `365a8b46`) and attempted fallback (reverted):**
   - `F04` (`[154,402,304,852]` divider + `[271,492,386,820]` distant pile, confidences `0.303`, `0.300`) was the first frame with admitted boxes, so `reconcile_sweep` locked `anchor = F04`. Because zero later frames aligned with `F04`, all 32 remaining observations were held (`30` unverified overlap, `2` same-frame duplicate), leaving `2` exported false-positive lines and `0` correct matches.
   - Commit `43d5438` tested retrying from the earliest subsequent view with the most aligned peers when `aligned_views == 0`. On `0c12e6c4`, that held `F04` and unlocked `7` aligned views starting at `F08` (`55826543`), but exported `3` YOLOv10n multi-book boxes (`F08#1`, `F08#2`, `F09#1`) — increasing false positives from `2` to `3` with `0` correct distinct physical books (`31` held: `19` unverified, `10` ambiguous, `2` same-frame duplicate).
   - **Disposition:** Reverted the anchor fallback and its regression test (`test_isolated_initial_anchor_falls_back_to_aligned_cluster`). Confirmed `0c12e6c4` returns to `2` exported books (`F04`), `32` held observations (`30` unverified overlap, `2` same-frame duplicate), `0` correct physical books, and `1` non-book item (`chair`). Cache prevention (`Cache-Control: no-store`) and capture timing instrumentation (`4.0 s` / `2.5 s`) are preserved.

## Sweep cb676c51 validation, OCR crop selection, capture interval and final summary

1. **Reconciliation validation (`cb676c51-8a25-46d7-9094-e0b1a7957394`, 22 frames, 13 GT books, 8 GT non-book items):**
   - Audited baseline (before `a340514`): 5 exported book lines = 2 correct distinct books (*The Psychology of Money*, *The Alchemist*), 1 duplicate (*The Alchemist* in frame 15 at IoU 0.944, created because baseline had no same-frame duplicate gate and only matched against prior frames), 2 invalid multi-book boxes (frames 3 and 17), 0 fully correct title lines, 1/8 non-book items (`chair`).
   - Current patch (`a340514` + stale-track `supports_context` / `corroborate_link`): 3 exported book lines = 2 correct distinct books (*The Psychology of Money*, *The Alchemist*), 0 duplicates (frame 15 IoU 0.944 box held as likely duplicate), 1 invalid multi-book box (frame 3; frame 17 held as duplicate, and frame 20 *Eleven Minutes* false link to *The Alchemist* blocked because `corroborate_link` checks surrounding context inliers from `track.last_seen` frame 15), 11 misses, 38 held book proposals (26 unverified frame overlap, 8 ambiguous cross-frame match, 4 same-frame duplicate), 1/8 non-book items (`chair`).
   - **Frames 5 and 6 (*Influence*) investigation:** Within `F05 -> F06`, `5[2]` and `6[1]` (*Influence*) link cleanly (60 SIFT inliers, IoU 0.664, `supports_link=True`, `supports_context=True`), while multi-book boxes `5[0], 5[1], 6[0]` do not (`IoU <= 0.242`). However, promoting unaligned held pairs globally in `reconcile_sweep` is unsafe without bridging frames: held pairs can come from an already-visited shelf that failed to align with a stale anchor (proven in `cb676c51` by `F09 -> F10`, which links via translation, duplicates *The Psychology of Money*, and promotes multi-book box `9[0]+10[0]` at IoU 0.824 unless bridged via `F14`), and wide-to-close zoom (>4x) prevents alignment (`F03 -> F05`, `F03 -> F09`).
2. **Sharpest valid OCR crop selection (`claim_agent/ocr.py`):** `identify_spines` loads all frames referenced by a book's observations and `select_observation` scores valid in-bounds inner crops by normalized Laplacian variance (480 px max edge). On `cb676c51`, *The Psychology of Money* moved from tiny frame 14 (`95x602`, `norm_lap=171.1`) to frame 15 (`255x1557`, `norm_lap=461.5`), improving raw OCR from `'Te Psychology y Money @ worcan nouse\n. Ge'` to `'The Psvchology of Nioney - MORGAN HOUSEL f'` while preserving `book.frame_ref`, `spine_reading.frame_ref`, and conservative `title=None`.
3. **Capture interval (`claim_agent/static/sweep.js`):** Reduced default interval from `8000` ms to `4000` ms (and blur recapture from `4000` ms to `2500` ms). Frame analysis runs ~185–325 ms asynchronously so capture/voice remain non-blocking, while `dt ~ 4.7s` intervals in `cb676c51` (`F09->F10`, `F15->F16`) already aligned cleanly compared to `8.2s` jumps.
4. **Spoken final summary & area units (`claim_agent/packet.py`, `api.py`, `voice.py`, `sweep.js`, `measure.js`):** Added deterministic `final_summary(packet)`, `GET /api/sweeps/{sweep_id}/summary`, and `WS /api/sweeps/{sweep_id}/summary-voice` (24 kHz PCM via `open_session` when keyed; graceful text fallback when unkeyed), and updated `measure.js` to display both `m²` and `ft²`.

## India and US pricing-stage evaluation

The separate evaluation used the ten supplied hand-read copy IDs `1, 2, 3, 4, 6, 7, 8, 10, 11, 13`. Comparable offers covered 10 new and 6 used books in India (6 with both), and 8 new and 8 used in the US (8 with both). India used offers were unverified for IDs 3, 4, 6 and 13. Both US offer types were unverified for IDs 4 and 6. All 40 slots are recorded, including blank prices and their review reasons. Every accepted offer is a work-level replacement equivalent in the local currency. Captured edition, ISBN and binding remain unknown. The evaluation leaves automatic sweep metrics and claim totals independent. [Pricing-stage report](benchmarks/pricing-stage/README.md) · [Offer evidence](benchmarks/pricing-stage/offers.csv)

The CSV check confirmed the exact ten IDs in all four market-and-condition combinations, checked currency, date, positive amounts, source URLs, condition and ISBN checksums where supplied, and recalculated the coverage above. The command `.venv\Scripts\python.exe -m unittest discover -s tests -v` passed all 58 tests in 134.466 s. The DOM and indexed results were checked on 2026-12-07. Some direct retailer requests returned an access error, so the comparison includes offers verified from indexed retailer pages and does not claim checkout availability.

## Thirteen-book desk sweep replay

The local replay sent all 11 original frames through the FastAPI frame, analysis, completion, reconciliation and ZIP routes in temporary storage. YOLOv10n ONNX, 640 × 640 input and confidence 0.25 were fixed. All 11 book proposals matched the saved detector boxes and scores. Every exported evidence frame in both ZIPs matched its original SHA-256. The original sweep was left intact.

| Book result against 13 physical books | Before | After |
| --- | ---: | ---: |
| Correct physical matches | 1 | 1 |
| Misses | 12 | 12 |
| Duplicate inventory lines | 1 | 0 |
| False-positive inventory lines | 1 | 0 |
| Exported book count | 3 | 1 |

Frame 3 had two proposals for the same outer book with IoU 0.837. Reconciliation now retains the first confidence-ranked proposal and reviews overlapping same-frame proposals at IoU 0.70 or higher. Broad proposals dominated by a connected, saturated, low-detail surface also go to evidence-linked review. This caught the divider proposals in frames 3 and 5. The remaining book has evidence from both frames and its title stays null. The surface check is a heuristic and can hold a genuine plain, saturated cover. Narrow spines and edge-on stacks are exempt from that check.

Frame 9 had a distinct box for the top stacked book and frame 10 had a distinct box for a new upright spine. Both remain held because cross-frame overlap could not be verified. Frame 10 also had a valid repeat of the already counted book. The other ten missed books lacked a verified standalone box. Five later proposals remain held for overlap and one redundant stack-wide proposal now goes to same-frame duplicate review.

```powershell
.venv\Scripts\python.exe data\pilot-13\replay.py before
.venv\Scripts\python.exe data\pilot-13\replay.py after
.venv\Scripts\python.exe -m unittest discover -s tests -p test_reconciliation.py -v
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\ruff.exe check claim_agent tests
.venv\Scripts\ruff.exe format --check claim_agent tests
.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests
git diff --cached --check
```

Measured reconciliation time was 2.99 s before and 4.36 s after. The after run shared the machine with tests, so these are individual timings. The focused reconciliation suite passed all five tests, and all 58 tests passed in 147.356 s. Ruff lint and formatting and mypy passed. A separate synthetic check confirmed that an exclusion recorded against a suppressed duplicate still removes its surviving inventory line. The private frames, manual labels, replay script, scored holds and ZIPs remain under ignored `data/pilot-13/`.

## Live blur recapture and spoken exclusions

Saved frames now carry a blur clue based on the variance of a Laplacian on grayscale at a maximum edge of 480 px. The first frame of the saved five-book desk pilot scored 179.68 with contrast 74.28, and the other ten scored 282.65–598.44. The desk starting thresholds are sharpness below 220 and grayscale standard deviation at least 18. The client moves the next capture to four seconds after the blur cue and throttles repeated cues to at most one per 12 seconds. Both source and follow-up stay saved, and the detected blur is a recapture cue for this setup.

The latest analyzed view numbers the books. The voice route accepts a directional or numbered exclusion and asks which number when the candidates' horizontal centres are too close. It saves only after a separate spoken confirmation. The correction is keyed to the acknowledged frame and exact detector box. Reconciliation keeps the raw observation and removes the one inventory track it supports. The ZIP records the correction and its evidence even when tracking cannot uniquely resolve it. Raw input transcriptions are used in memory; the export stores the selection and confirmation time.

Chrome with a simulated provider played nonzero PCM from its guidance path. It saved and analyzed the early follow-up in the same synthetic sweep. The ambiguous left request prompted clarification at five books. Choosing a number and sending an unfinished transcript left the count at five. A confirmed exclusion changed the visible count to four, including the repeated view. The normal End sweep ZIP counted four books, kept the original evidence bytes and recorded one exclusion.

The Windows replay used the real Gemini route, original pilot snapshots in isolated storage and locally synthesized speech. It received greeting PCM and blur-guidance PCM. Diagnostics showed that the configured Gemini model can omit `Transcription.finished`; the app then uses the turn-complete boundary only for text with no explicit unfinished flag. One updated attempt persisted the correction but hit the HTTP client's short reconciliation timeout. Another timed out awaiting confirmation. The final run received the confirmation prompt, saved its exclusion and verified the ZIP. That replay had one reconciled candidate before exclusion, so the exported count was zero. The real detector's sparse output is recorded separately from the five staged proposals. The earlier Android voice/capture result stands. `adb devices` listed no handset for this run, so neither new behavior was verified on Android. [Windows replay ZIP](data/desk-live-voice/real-provider-replay.zip)

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p test_live_guidance.py -v
.venv\Scripts\python.exe data\desk-live-voice\check_real_voice.py
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\ruff.exe check claim_agent tests
.venv\Scripts\ruff.exe format --check claim_agent tests
.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests
node --check claim_agent/static/voice.js
node --check claim_agent/static/sweep.js
git diff --cached --check
```

All 57 tests passed in 126.858 seconds on the final run. Earlier full runs exposed a fake microphone startup race and a Windows log-file cleanup lock. The interruption fixture now uses a local tone through the browser audio worklet, and the test harness keeps its log file handle out of the Uvicorn process. Ruff lint and formatting, mypy, JavaScript syntax and staged whitespace checks passed.

## Calibrated shelf run and shelved wall area

After End sweep, **Measure shelving** reuses a wall calibration on its exact saved frame. The operator marks two horizontal endpoints per shelf level, two opposite corners per rectangular footprint, and confirms the marks lie on the wall plane. The app retains each wall slot, source frame, reference, selected points, method and measured spans. Shelf run adds the horizontal span of each physical shelf once. Endpoint pairs at the same level and within 2 cm at both span ends count once. Ambiguous same-level overlaps go to review. Wall coverage is the union of the marked rectangles after perspective correction. Across-wall totals cover the annotated walls, and the app requires confirmed adjacency to combine two walls. Changing the calibration invalidates the corresponding saved estimates.

The angled fixture has 2.00 m and 1.50 m shelf spans on separate levels and includes a reverse-order repeat of the first span. Its two 3.00 m² footprints overlap by 1.00 m². Exact marks produced **3.50 m shelf run** and **5.00 m² shelved wall area**. Chrome End sweep and manual shelving clicks produced **3.4983 m** and **4.9894 m²**. Its ZIP kept the frame byte-for-byte and linked it from the report. The uncalibrated wall selection exported null totals and an evidence-linked review reason. Focused API tests also verified invalid footprint boundaries, stable retries, two-wall aggregation and invalidation after recalibration. [Calibrated fixture ZIP](data/shelving-calibration/shelving-fixture.zip) · [Missing-scale fixture ZIP](data/shelving-calibration/missing-scale-fixture.zip)

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p test_shelving.py -v
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\ruff.exe check claim_agent tests
.venv\Scripts\ruff.exe format --check claim_agent tests
.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests
node --check claim_agent/static/shelving.js
node --check claim_agent/static/sweep.js
git diff --cached --check
```

All 56 tests passed in 106.550 seconds. Ruff lint and formatting, mypy, the JavaScript syntax checks and the staged whitespace check passed. Physical shelf spans and coverage still need comparison with independent ground truth. A front edge extending away from the wall uses a different plane and needs separate calibration.

## Rectangular-room areas from two walls

After End sweep, **Measure room walls** uses the same reference and corner picker for two wall faces. The app saves both frame IDs, links, reference dimensions and wall corners. It asks the operator to confirm rectangular shape and that the walls meet at a corner. Changing either saved selection clears the pair confirmation. A legacy single wall stays available in its original packet field.

The longer wall width is the room length. The other is the room width. The app uses the average ceiling height when the measured heights differ by at most **0.10 m**, inclusive. Floor area is length × width. Gross wall area is 2 × (length + width) × mean height and includes doors and windows. The ZIP reports both areas in m² and ft². The area estimate relies on the operator's shape and adjacency confirmations and has low qualitative confidence. Shelf run and shelved-wall area remain unknown.

| Verification | Floor area | Gross wall area |
|---|---:|---:|
| Exact points, synthetic 4.20 × 3.60 × 2.70 m room | 15.1200 m² | 42.1200 m² |
| Chrome End sweep, manual clicks, confirmation and ZIP | 15.2551 m² | 42.3753 m² |
| Missing second wall or 0.210 m height difference | null | null |

The Chrome ZIP contained both original saved JPEGs byte-for-byte and the HTML linked both. The focused tests also covered an inclusive 0.100 m difference, declined shape or adjacency confirmations, two marks on the same wall in one frame, retries, and reading a prior single-wall database. No physical room comparison was run. [Synthetic API ZIP](data/room-geometry/synthetic-rectangular-room.zip) · [Extracted report](data/room-geometry/export/report.html)

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p test_wall_measurement.py -v
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\ruff.exe check claim_agent tests
.venv\Scripts\ruff.exe format --check claim_agent tests
.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests
node --check claim_agent/static/measure.js
node --check claim_agent/static/sweep.js
git diff --cached --check
```

All six focused geometry tests passed. The full suite passed all 52 tests in 99.801 seconds, along with Ruff lint and formatting, mypy, both JavaScript syntax checks and the staged whitespace check.

## Single-wall geometry

**Measure one wall** is available after End sweep for any sweep with a saved frame. The shared calibration screen takes a rectangle flush with the wall and all four visible wall corners in that same frame. The homography estimates wall width, height and area by averaging opposing rectified edges. The ZIP records `room.wall_measurement` with the source frame ID and relative link, the reference size, the pixel corners, the measured edges, the method and a qualitative confidence. An unusable selection saves null dimensions and an evidence-linked reason. Whole-room dimensions, floor area, total wall area and shelf run remain unknown.

The angled fixture used a known 110 × 80 cm reference and an independently generated 4.20 × 2.70 m wall. Direct API points recovered **4.2000 m × 2.7000 m and 11.3400 m²**. The geometry and evidence check took 11.79 ms on the local example. The focused desktop Chrome run at a 900-pixel viewport went from Start and End sweep through manual clicks to ZIP and estimated **4.1776 m × 2.6887 m and 11.2324 m²** (0.95% area error). The ZIP frame matched the saved JPEG byte-for-byte. An initial 390-pixel viewport run measured 11.9753 m² (5.60% area error), outside that test's 0.50 m² tolerance. The wider viewport reduces click quantization on this fixture. The initial full run also hit the known Windows fixture log handle lock, so test cleanup now stops the launcher and its child. [Synthetic API ZIP](data/wall-calibration/synthetic-wall.zip) · [Extracted report](data/wall-calibration/export/report.html)

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p test_wall_measurement.py -v
.venv\Scripts\python.exe -m unittest discover -s tests -p test_browser_capture.py -k wall -v
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\ruff.exe check claim_agent tests
.venv\Scripts\ruff.exe format --check claim_agent tests
.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests
node --check claim_agent/static/measure.js
node --check claim_agent/static/sweep.js
git diff --cached --check
```

All 48 tests passed in 93.493 seconds. Ruff lint and formatting, mypy, both JavaScript syntax checks and the staged whitespace check passed. No tape-measured wall was available for comparison. For the physical check, capture a frame showing the full wall and a flush reference. Use only the reference dimensions as app inputs and keep the independent wall tape measurements in the evaluation sheet.

## Non-book tracking across saved frames

The existing YOLOv10n frame analysis now runs once per saved frame for both books and eligible non-book categories. Tracking uses the existing translation and local-feature alignment, then matches by category and projected overlap. It keeps the first evidence-linked ID, stores supporting boxes and frame references, and exports unresolved proposals for review. A disjoint same-category sighting stays in review when a previous item of that category has no verified current match. Replays reuse saved tracks. A cached analysis from before this change gains item proposals while preserving its original book results. An existing first-frame valuation is kept when the same stable item is recovered.

| Run | Found / missed / duplicated / held | End sweep to ZIP |
|---|---|---:|
| Staged browser, mocked detections and retailer | 3 / 0 / 0 / 1. The repeated mug had two evidence boxes. The second mug and later bottle each had one. The third frame's unaligned cup proposal went to review. | 722.63 ms focused, 726.96 ms in full suite |
| Real browser, five privacy-safe crops from Android pilot frames 4–8 | 1 / 3 / 0 / 0. The detector found the remote in frame 5. The desk, chair and headset had no exported detections. Headsets are outside the model allowlist. | 1,431.52 ms |

The staged ZIP kept stable IDs after restart and counted the one accepted mock mug range of INR 129.25–399.15 once, even though the line had two observations. The real detector produced one non-book proposal across the five views. The remote control's price stayed null because its compatibility was unverified. Real tracking took 24.73 ms with per-frame analysis already saved, and the shared frame detector took 2,071.00 ms summed during capture. The real ZIP images matched the uploaded crop bytes. The End-to-ZIP timings exclude capture and subsequent user confirmation of mug pricing. [Real replay ZIP](data/non-book-tracking/real-desk.zip) · [Real replay per-frame results](data/non-book-tracking/real-results.json)

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p test_item_tracking.py -v
.venv\Scripts\python.exe data\non-book-tracking\verify_real_browser.py
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\ruff.exe check claim_agent tests
.venv\Scripts\ruff.exe format --check claim_agent tests
.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests
node --check claim_agent/static/sweep.js
git diff --cached --check
```

All 45 tests passed in 86.879 seconds. Ruff lint and formatting, mypy, JavaScript syntax and staged whitespace checks passed. The real replay verified later-frame inclusion. Only one view yielded an item detection, so real repeated-view deduplication and whole-room coverage remain unverified.

## India/INR non-book valuation

Desktop Chrome completed End sweep on an isolated public-photo fixture. YOLOv10n detected a cup and a table. The operator confirmed the visible cup as a plain white ceramic mug, and the app retrieved two new single-unit listings from IKEA India at about 06:46 IST on 7 December 2026. Both were comparable everyday white porcelain drinking mugs. IKEA 365+ (24 cl) was **INR 129.00** and OFANTLIGT (31 cl) was **INR 399.00**. The range covers the listed mug prices before delivery. The pages reported in-stock status in the India product markup. Local postcode stock and delivery were not checked. The browser valuation request took 4,454.09 ms, with zero provider cost. [IKEA 365+](https://www.ikea.com/in/en/p/ikea-365-mug-white-00282943/) · [OFANTLIGT](https://www.ikea.com/in/en/p/ofantligt-mug-white-20319021/)

The ZIP retained each offer's seller, URL, retrieval timestamp, currency, new condition and match basis. It reported a non-book subtotal of INR 129.00–399.00. The mug's brand/model, material field and dimensions remained null. The table stayed unpriced and out of the subtotal. The browser opened the cup's evidence link from the extracted report and the ZIP frame matched the uploaded bytes. The desk remote was also replayed through the API and stayed unpriced because its compatibility and model could not be verified. [Valued ZIP](data/non-book-valuation/browser-mug-valued.zip) · [Unpriced remote ZIP](data/non-book-valuation/remote-unpriced.zip)

Fixture image “A white mug filled with warm coffee” by Shixart1985 (Nenad Stojković), resized and re-encoded for this development check, CC BY 2.0. [Original photo](https://commons.wikimedia.org/wiki/File:A_white_mug_filled_with_warm_coffee.jpg) · [License](https://creativecommons.org/licenses/by/2.0/)

The exact path is fixture-tested against a matching confirmed article number. Unknown articles, fewer than two comparables and lookup failures leave null amounts with a review reason. The packet computes both totals from accepted offer metadata and excludes appraisal items. A failed lookup followed by export passed. The only live category profile checked in this slice is a plain white ceramic mug.

```powershell
.venv\Scripts\python.exe data\non-book-valuation\verify_browser.py
.venv\Scripts\python.exe -m unittest discover -s tests -p test_item_pricing.py -v
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\ruff.exe check claim_agent tests
.venv\Scripts\ruff.exe format --check claim_agent tests
.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests
node --check claim_agent/static/sweep.js
git diff --cached --check
```

All four focused tests passed in 1.324 seconds. The full suite passed all 42 tests in 67.831 seconds. Ruff lint and formatting, mypy, JavaScript syntax and staged whitespace checks passed.

## Non-book inventory and appraisal

End sweep runs local YOLOv10n on the earliest saved frame using the existing 640 × 640 input and a 0.25 confidence threshold. The non-book allowlist covers common COCO household categories. SQLite stores stable IDs keyed to the frame, category and box. The JSON keeps original-pixel coordinates and confidence, the HTML links to the saved frame, and unpriced items are excluded from financial totals. One-frame scope limits duplicates across views and can miss objects shown later.

The real detector used a privacy-safe 795 × 1030 crop of pilot frame `ed2ef607-4623-46ea-b757-2d5479d711c2`, with people and documents outside the crop. Desktop Chrome ran End sweep against isolated storage with the cropped JPEG supplied as fixture media. The detector found one visible remote control, score 0.379, box `[270, 284, 452, 356]`. It exported no category for the other visible desk objects. Detection and persistence took 354.09 ms, with zero provider cost. The packet had null material, brand/model, dimensions and price for the remote. Its evidence link opened in the extracted HTML and the image matched the uploaded bytes. [Desk overlay](data/non-book-desk/desk-overlay.png) · [Browser ZIP](data/non-book-desk/browser-desk.zip)

The evidence-linked synthetic portrait entered appraisal with no price. An explicit Boolean print confirmation updated the same item and survived a retry that omitted confirmation. The confirmed print remained unpriced. The totals function excluded a supplied range for unconfirmed artwork. Other fixtures covered unrelated frames, out-of-bounds boxes, stable detected-item IDs, persistence and export after detector failure. This slice accepts artwork observations and confirmation through the API.

```powershell
.venv\Scripts\python.exe data\non-book-desk\verify_browser.py
.venv\Scripts\python.exe -m unittest discover -s tests -p test_items.py -v
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\ruff.exe check claim_agent tests
.venv\Scripts\ruff.exe format --check claim_agent tests
.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests
node --check claim_agent/static/sweep.js
git diff --cached --check
```

All three focused tests passed. The full suite passed all 38 tests in 50.417 seconds. Ruff lint and formatting, mypy, the browser script syntax check and the staged whitespace check passed. Sourced non-book pricing, automatic artwork detection and whole-room item coverage remain open.

## Five-book pilot diagnosis

Pilot sweep `1f7d2184-4f85-40cf-925d-fe84c3767b7f` saved 11 original 1080 × 1920 frames. `adb pull /sdcard/Download/sweep-1f7d2184-4f85-40cf-925d-fe84c3767b7f.zip data/pilot-diagnosis/original-app.zip` retrieved the original Android download. The archive passed its CRC check. All 11 frame files matched the packet's SHA-256 digests and the bytes on disk. Full ZIP SHA-256 `93b4cb8d5b03f515c91cef2135beb45826a8525b07b8efc90a125659782a0d60`. Private captures and diagnosis artifacts are under ignored `data/`.

The port-8000 Uvicorn process could not resolve Tesseract. The portable install has `eng`. The Windows launcher passed its executable path to Uvicorn and OCR then ran through End sweep's actual `POST /identify` path in 906.14 ms. The retained first-frame crop gave noisy text, with no supported title, author or publisher. The original phone ZIP keeps the before state. The Windows database now has the updated OCR review for this pilot.

```powershell
.\data\ocr-tools\portable\tesseract.exe --list-langs
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-LibraryClaimAgent.ps1
Invoke-RestMethod 'http://127.0.0.1:8000/api/sweeps/1f7d2184-4f85-40cf-925d-fe84c3767b7f/identify' -Method Post
.venv\Scripts\python.exe -m unittest discover -s tests -v
git diff --cached --check
```

Fresh isolated replay through `/frames`, `/analysis/{frame_id}`, `/complete`, `/reconcile`, `/identify` and `/export` reproduced all 17 stored boxes with whole-frame YOLOv10n, 640 × 640 input and confidence 0.25. Detection took 3,496.70 ms summed over 11 frames. Replay OCR took 1,973.76 ms. Before and after, the packet had one unidentified book and 16 overlap holds. The B labels below follow visible shelf order, left to right and then top to bottom for the stack. Boxes spanning multiple books were treated as group proposals. [Box matches](data/pilot-diagnosis/box-matches.json) · [Overlay](data/pilot-diagnosis/box-details.jpg) · [Replay results](data/pilot-diagnosis/replay.json)

| Book | Box evidence | Inventory outcome |
|---|---|---|
| B01, orange CAPF upright | Nine individual proposals | One counted from frame 1, eight repeated views held |
| B02, thin MPS-003 upright | Included in five B02+B03 proposals and a mixed region | No individual detection |
| B03, rightmost illustrated upright | Individual box in frame 11, plus group proposals | Individual proposal held for overlap |
| B04, light-blue upper stacked book | Shared stack proposal in frame 7 and mixed region in frame 6 | No individual detection |
| B05, dark lower stacked book | Shared stack proposal in frame 7 and mixed region in frame 6 | No individual detection |

The 16 holds consist of eight repeat B01 boxes, one individual B03 box and seven multi-book proposals. The next diagnostic is to inspect alignment for frame 11's B03 box and separately evaluate individual-book detection on group proposals.

The first full test run hit a missing microphone fixture chunk and a Windows `server.log` cleanup lock. The unchanged serial rerun passed all 35 tests in 54.264 seconds. The launcher syntax and staged whitespace checks passed.

### Pilot crop specialist experiment closed

Replayed all seven saved multi-book proposals offline, on six distinct frames. Each crop used 10% padding per axis, with a 24-pixel minimum per side and clipping at the original frame boundaries. Manually marked visible spine faces on the raw crops before running inference. Used the existing pretrained YOLOv8n spine checkpoint with CPU inference, 640 × 640 input, confidence 0.25 and NMS IoU 0.70. Kept the saved YOLOv10n baseline boxes and its 0.25 threshold. Scored in descending confidence with one prediction per spine at IoU ≥ 0.50. A prediction covering at least half of two manual boxes did not qualify as distinct. [Frozen annotations](data/pilot-specialist/manual.json) · [Per-crop predictions and runtime](data/pilot-specialist/results.json)

| Target | Valid specialist boxes / annotated crops | Evidence |
|---|---:|---|
| B02 | 1 / 7 | Frame 9, IoU 0.504. The box covers only the lower part of the visible spine. |
| B04 | 0 / 2 | Frame 7 produced a partial box at IoU 0.400, counted as extra. |
| B05 | 0 / 2 | No distinct match. The frame 7 extra also crossed into this spine. |

The seven original group regions had zero distinct matches on these crops. The specialist returned three predictions. Two matched, including a B03 box on frame 7, and one was extra. No specialist prediction covered at least half of two manual boxes, and no pair of specialist boxes within a crop reached IoU 0.50. Five crops returned no boxes. Warm CPU inference took 2,138.32 ms across seven crops, ranging from 196.77 to 679.73 ms. Model load took 746.30 ms and first inference took 6,493.27 ms. API cost was zero. [Stack overlay](data/pilot-specialist/crop-04-overlay.jpg) · [B02 overlay](data/pilot-specialist/crop-06-overlay.jpg)

```powershell
$env:YOLO_CONFIG_DIR = Join-Path (Get-Location).Path 'data\mixed-shelf-benchmark\ultralytics'
& "$env:TEMP\cozmo-desk-spine\Scripts\python.exe" data\pilot-specialist\compare_crops.py "$env:TEMP\cozmo-spine.pt"
```

The crop approach did not recover the stacked books or reliably recover B02. Keep it offline and close crop tuning on this pilot. Continue with the outstanding assignment features, including the non-book appraisal path and whole-room evaluation when the room is available.

## M6 manual spine calibration

After End sweep, open **Measure book spines** for a sweep with books. Select a saved frame linked to a book and mark the reference and spine corners. The operator supplies the rectangle's width and height and confirms that its face is flush with the spine. The app uses an OpenCV planar homography and averages the two corrected lengths for each dimension. SQLite persists the original frame ID and reference, rectangle dimensions, selected corners, edge endpoints and lengths, method, confidence and processing time. The JSON and HTML are included in the existing ZIP. Without usable calibration, the dimensions remain null and review is linked to the saved frame.

The synthetic reference measured 10 × 6 cm in the scene before projection. The synthetic spine was 12 cm high and 3 cm thick. The API recovered **12.00 × 3.00 cm** and the saved result survived reopening the app against the same storage. The Chrome test used a 390-pixel viewport, clicked the original corners through the scaled canvas, reloaded the page and downloaded the ZIP. Both dimensions were within 0.15 cm on that fixture, and the exported PNG matched the uploaded bytes. The manual browser check used desktop Chrome. The API rejects frames outside the book's evidence, and accepts alternate linked observations. The no-reference export and unusable corner selections produced nulls and review reasons. [Synthetic ZIP](data/calibrated-spine-fixture/claim-packet.zip) · [Extracted report](data/calibrated-spine-fixture/export/report.html)

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\ruff.exe check claim_agent tests
.venv\Scripts\ruff.exe format --check claim_agent tests
.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests
node --check claim_agent/static/measure.js
node --check claim_agent/static/sweep.js
git diff --cached --check
```

All 35 tests passed in 83.916 seconds. Ruff lint and format checks, mypy, both JavaScript syntax checks and the staged Git whitespace check passed. One synthetic API export recorded 7.22 ms for frame-byte verification and geometry, with zero provider cost. The initial test case for reversed points was corrected to rotate the starting edge by one corner. Reversing the points while still starting across the thickness is valid.

The physical check still needs the Android camera, a tape-measured rectangle and spines in a shared plane at several angles and distances. Check manual selection repeatability, lens distortion and sensitivity to depth offsets before reporting physical error. Shelf run and room geometry remain open.

## India/INR pricing

The saved Android sweep `eb15ab6e-b856-4c77-a059-eaf579673c0b` retained two inventory lines. At 02:22 IST on 7 December 2026, the live lookup retrieved an available English paperback for **INR 775.00** from Bookscape. Its exact listing covers the CAPF Assistant Commandants guide for Papers I and II, which matches the saved spine reading. The offer lists ISBN 9789394987715 for the replacement equivalent. The captured copy's edition and ISBN remain null. The amount is the listed book price, with any delivery charges determined separately. [Bookscape product](https://bookscape.com/product-details/comprehensive-guide-to-capf-assistant-commandants-examination-paper-1-2-9789394987715)

The independent Bookchor lookup returned no verified used listing for the CAPF work. Its used amount stayed null, and the unreadable line has two null amounts. The review queue records both results. The actual saved-sweep lookup took 5,660.84 ms. Totals were INR 775.00 for new replacement and INR 0.00 for accepted used offers, with one line excluded from all financial totals. [Saved valuation](data/india-pricing/sweep-valuation.json) · [Used-book source](https://www.bookchor.com/search/)

Chrome End sweep ran the real lookup and downloaded a two-book ZIP from the byte-identical wide and close frame pair. Pricing there took 4,122.98 ms. The report links to the Bookscape offer, and both JPEGs match the saved originals. Deterministic tests cover independent new and used offers, ambiguous listings, missing used value, appraisal for signed and high-value books, retailer parsing and export after lookup failure. The appraisal threshold is INR 10,000 for this slice. [Priced browser ZIP](data/india-pricing/browser-priced-pair.zip)

```powershell
$env:TESSERACT_CMD = (Resolve-Path data/ocr-tools/portable/tesseract.exe).Path
.venv\Scripts\python.exe data\replay_android_reconciliation.py --ocr --price
.venv\Scripts\python.exe data\check_browser_reconciliation.py
.venv\Scripts\python.exe -m unittest discover -s tests -p test_pricing.py -v
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

All seven pricing tests passed in 3.248 seconds. The full suite passed all 30 tests in 63.805 seconds. Ruff lint and formatting, mypy, the JavaScript syntax check and the staged Git whitespace check passed. Used-market coverage beyond the tested source, whole-room pricing evaluation and the US comparison remain open.

## M5 spine reading

The two reconciled Android books were hand-transcribed before OCR. [Frozen transcription](data/android-spine-reading/manual.json) · [Wide crop](data/android-spine-reading/book-1.png) · [Close crop](data/android-spine-reading/book-2.png)

| Primary frame | Original box | OCR window | Verified OCR outcome |
|---|---|---|---|
| `9e21cb29-8275-485f-90f3-57f1b569d922` | `[340, 855, 734, 985]` | `[372, 884, 702, 972]` | Raw text empty. Unidentified with a crop-linked review reason. |
| `ba837d0e-be44-483a-a466-cd352dcf9ca1` | `[41, 870, 1047, 1052]` | `[121, 910, 967, 1034]` | Main title recovered. Low-confidence subtitle and imprint left for review. |

The hand transcription read the main title and **Paper-I & Paper-II** on the pink spine, with a Drishti Publications mark. The blue strip above belongs to a different book. The bottom crop's raw OCR lines follow.

```text
2 A Comprehensive Guide to CAPF =
2 Assistant Commandants (ACs) Examination
Ke) Paper-l & Paper-ll a
```

The packet accepted **A Comprehensive Guide to CAPF Assistant Commandants (ACs) Examination**. It left author, publisher, edition and ISBN null. The parser requires explicit role text for author and publisher. Dimensions and prices remain null. Full Android replay OCR took 969.91 ms across the two reconciled lines (352.11 ms wide, 608.47 ms close), with zero API cost. [Saved OCR results](data/android-spine-reading/sweep-reading.json)

An isolated Chrome run exercised End sweep with the original bytes of the wide and close images and the real detector and Tesseract. It downloaded a two-book ZIP with the unreadable line retained for review. Both frame links resolve inside the ZIP, and each JPEG matches its source bytes. Automated OCR tests separately cover explicit title, author and publisher labels, an unreadable crop, and a timeout that still permits export. [Browser ZIP](data/android-spine-reading/browser-ocr-pair.zip)

```powershell
$env:TESSERACT_CMD = (Resolve-Path data/ocr-tools/portable/tesseract.exe).Path
.venv\Scripts\python.exe data\replay_android_reconciliation.py --ocr
.venv\Scripts\python.exe data\check_browser_reconciliation.py
.venv\Scripts\python.exe -m unittest discover -s tests -p test_ocr.py -v
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Local OCR used Tesseract 5.5.3.20260724 and English tessdata_fast 4.1.0. The Windows installer was cancelled, so the executable was extracted into ignored workspace storage and the English data was placed beside it. The latest Chrome End sweep OCR stage took 1,407.85 ms. Both HTML evidence links resolved and the bundled JPEGs decoded. The serial suite passed 23 tests in 43.906 seconds. A parallel rerun hit the existing Windows temporary server log cleanup error after its test assertions passed. Ruff lint and formatting, mypy, JavaScript syntax and staged whitespace checks passed. Whole-room OCR metrics and edition resolution remain open.

## Cross-frame reconciliation

The feature-alignment follow-up used the frozen wide/close Android pair before enabling new associations. The warped overlay aligned shelf lettering and showed some cover parallax. The accepted shelf-region affine fit had 40 inliers from 80 mutual SIFT matches. The projected wide top box had IoU 0.620 with the close top box and 0.018 with the bottom box. Eleven local top-cover matches supported the link and 39 inliers supported the distinct bottom box. The matcher still holds uncertain links for review. [Inspected alignment overlay](data/android-alignment/verified-wide-to-close.jpg)

The full 15-frame replay reproduced all 13 detector boxes and confidences exactly. Two distinct physical books were detected, and the reconciled packet held two correct lines and zero duplicate lines. The top book retained its wide evidence and linked a second wide view. The bottom book used close frame `ba837d0e-be44-483a-a466-cd352dcf9ca1` with box `[41, 870, 1047, 1052]` and linked two subsequent views. Four observations were held for ambiguous links and four for unverified overlap. The three middle volumes remain detector misses. Reconciliation took 8,953.13 ms. [Previous replay](data/android-reconciliation/translation-only.json) · [Feature-aligned replay](data/android-reconciliation/replay.json)

Before this change, End sweep only ended capture and exposed the packet JSON. It now waits for analysis, resumes any missing analysis and reconciles before showing the JSON and ZIP links. The Chrome integration check used the byte-identical wide and close originals as browser upload fixtures. It clicked End sweep and downloaded an actual ZIP with one top line linked across both frames and one bottom line linked to the close frame. The images in the ZIP matched the originals. [Browser-exported ZIP](data/android-alignment/browser-reconciled-pair.zip)

Commands for the alignment and browser checks:

```powershell
uv pip install --python .venv\Scripts\python.exe opencv-python-headless==4.13.0.92
.venv\Scripts\python.exe data\inspect_android_alignment.py
.venv\Scripts\python.exe data\replay_android_reconciliation.py
.venv\Scripts\python.exe data\check_browser_reconciliation.py
node --check claim_agent/static/sweep.js
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

All 21 tests passed in 42.411 seconds, including the scaled-feature fixture and the browser download check. Ruff lint and formatting, mypy and the JavaScript syntax check passed.

### Translation-only baseline

The API now supports an explicit post-capture `POST /api/sweeps/{sweep_id}/reconcile` after all saved frames have detector results. The matcher checks grayscale frame alignment under translation, then uses one-to-one spatial overlap. A unique IoU of at least 0.50 can link a box to an existing line. Competing boxes or unverifiable overlap go to review with their source frame and box. Inventory lines retain their primary evidence and linked observations. Repeated uploads, frame analyses and reconciliation reuse saved results.

The three synthetic application tests passed. One shifted repeat counted once, two adjacent copies with the same synthetic title counted twice, and a box spanning both copies entered review without raising the count. The fixture export reopened after moving the extracted directory. Attached images decoded and matched the submitted bytes. Titles and dimensions were null and every price field was null. [Synthetic fixture report](data/reconciled-fixture-export/report.html) · [Fixture packet ZIP](data/reconciled-fixture-export/claim-packet.zip)

The Android replay used all 15 original frames from sweep `eb15ab6e-b856-4c77-a059-eaf579673c0b`, in timestamp order and in separate storage. The real YOLOv10n detector at 0.25 produced 13 boxes in seven frames. The frozen wide and close scores still matched the top book and, in the close view, the bottom book. Manual inspection across all seven detection-positive frames found top-cover and bottom-book proposals, with one near-identical top-box duplicate and some boxes extending over neighboring spines. The three middle books never received individual boxes. These are detector misses.

Reconciliation retained the first top-book line. Alignment rejected all six later detection-positive frames, so 12 boxes went to review, including seven top-cover proposals and five bottom-book proposals. The bottom book was detected but withheld by reconciliation. The output count was 1 of 5, with no duplicate inventory lines or false merges in this replay. Reconciliation took 374.70 ms including saved-evidence loading and persistence. Replaying a detection-positive frame preserved the count. The original sweep and live detector were left as they were. [Replay details](data/android-reconciliation/replay.json) · [Detection-positive frames](data/android-reconciliation/positive-frame-review.jpg)

PowerShell commands used for the fixture, real replay and export:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p test_reconciliation.py -v
.venv\Scripts\python.exe data\replay_android_reconciliation.py
.venv\Scripts\python.exe data\export_reconciled_fixture.py
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\ruff.exe check claim_agent tests
.venv\Scripts\ruff.exe format --check claim_agent tests
.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests
git diff --check
```

The full suite passed all 20 tests in 59.345 seconds, including three focused reconciliation tests and three browser tests. Ruff lint and formatting, mypy and the Git whitespace check passed.

The next reconciliation check should address viewpoint and scale changes on evidence-linked proposals. The specialist remains offline.

## Android voice, capture and detector benchmark

The user confirmed the bench check passed on OnePlus Nord CE5 (CPH2717), sweep `eb15ab6e-b856-4c77-a059-eaf579673c0b`. The greeting played, interruption cut it off, the next reply answered the question, and both evidence links checked by the user opened.

The wide and close benchmark frames show the same five stacked books. Both originals are 1080 × 1920. Evidence requests returned HTTP 200 and matched the original bytes and the packet's SHA-256. One manual box per visible book was frozen before inference in [manual.json](data/eb15ab6e-b856-4c77-a059-eaf579673c0b/benchmark/manual.json). Boxes use original image pixels and follow the stack from top to bottom. The first box includes the visible top cover.

| View | Frame ID | Matched | Missed | Extra | Median CPU time |
|---|---|---:|---:|---:|---:|
| Wide | `9e21cb29-8275-485f-90f3-57f1b569d922` | 1 | 4 | 0 | 196.12 ms |
| Close | `ba837d0e-be44-483a-a466-cd352dcf9ca1` | 2 | 3 | 0 | 180.01 ms |

Ran `.venv\Scripts\python.exe data\benchmark_android_books.py` offline with the current YOLOv10n COCO detector, 640 × 640 input and confidence 0.25. The scorer assigned each prediction to at most one manual box at IoU ≥ 0.50 in descending confidence order. The top book matched in both views and the bottom book matched in the close view. Some boxes overlapped neighboring books. Timings are medians of three warm runs per image. [Scores and timings](data/eb15ab6e-b856-4c77-a059-eaf579673c0b/benchmark/baseline.json) · [Wide overlay](data/eb15ab6e-b856-4c77-a059-eaf579673c0b/benchmark/9e21cb29-8275-485f-90f3-57f1b569d922-baseline.jpg) · [Close overlay](data/eb15ab6e-b856-4c77-a059-eaf579673c0b/benchmark/ba837d0e-be44-483a-a466-cd352dcf9ca1-baseline.jpg)

The sweep packet still has zero books and zero book valuation. Annotations, scores and images stay in ignored local storage. Whole-room ground truth and reconciliation remain open.

The offline .25 versus .05 comparison on the two desk and two Android frames recovered eight additional matches at .05. The desk stack still had six misses and the Android close frame had three extras, all overlapping books that already had matched detections. The close frame returned seven boxes for five physical books. Keep .25 for live capture. The proposed next comparison uses overlapping full-width crops at .25 to retain context for horizontal books while increasing their pixel size at model input. [Scores, overlays and crop comparison plan](data/book-threshold-benchmark/README.md)

The follow-up crop comparison at .25 recovered two more matches in each Android frame. The wide view went from 1/5 to 3/5 and the close view from 2/5 to 4/5. Fixed IoU 0.60 suppression removed one duplicate per view and preserved all matches. The first crop cut through the top book in the close view, and the second crop contained and detected it in full. The desk stack remained at 0/6. Crop plus merge time was 1,563.35 ms wide and 1,146.35 ms close, roughly 6.0× and 4.8× the respective whole-frame times. Keep this result offline pending broader evidence. [Crop scores, overlay inspection and timings](data/book-crop-benchmark/README.md)

A fresh mixed-shelf development scene held 34 upright and four stacked books, annotated and frozen before inference. Whole-frame YOLOv10n matched 12 upright and zero stacked books, with one upright extra. The pretrained YOLOv8 spine specialist matched 31 upright and all four stacked books, with 18 upright extras. Every specialist extra overlapped an already-matched upright book most closely. Warm CPU medians were 159.49 ms and 227.89 ms, respectively, at zero API cost. The specialist remains offline because it returned 49 upright boxes for 34 books. The scene and overlays are separate from the whole-room evaluation. [Fresh benchmark and multi-book overlays](data/mixed-shelf-benchmark/README.md)

## Gemini Live handshake

The Windows voice client passed on port 8000 after starting Uvicorn with the replacement GOOGLE_API_KEY loaded from the workspace .env. The port was vacant before startup. The route delivered ready and greeting PCM, and the server logged one single-slash /ws/ outbound request, zero retries and zero voice failures. Uvicorn was left listening on 127.0.0.1:8000 (PID 11872) with normal project storage for the Android USB-forwarded check at http://localhost:8000/.

On 7 December a Windows client reached the already-running Uvicorn route on port 8000. It received the availability event followed by an error before ready, with no greeting PCM. That process's shell and outbound request were not available for instrumentation. A separate instrumented loopback Uvicorn process on port 8011 used the workspace configuration, observed the actual /ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent request path inside the server, and returned greeting PCM before and after the retry change.

The app retries InvalidMessage once during Gemini connection/setup, with a 15-second limit per attempt. Seven focused API tests passed, including first rejection followed by a greeting and two rejections followed by a successful upload and byte-identical retrieval. A Chrome browser fixture used the real Uvicorn voice route with two injected HTTP/1.0 400 responses and synthetic media. The microphone path reached the terminal voice error, the camera track stayed live, two frames were acknowledged, and ending the sweep returned HTTP 200. The diagnostic launch command is `.venv\Scripts\python.exe data\check_uvicorn_voice.py serve --port 8011` in the PowerShell window with the key. A second window can run `.venv\Scripts\python.exe data\check_uvicorn_voice.py check --port 8011`. The harness isolates fixture storage and omits credential and raw response fields.

The focused browser interruption test still timed out at the five-second Voice connected assertion in both runs, including the retry outside the sandbox. The capture screen was still waiting for the synthetic camera to start. The first run also hit a Windows test-server log cleanup error. Browser interruption remains unverified in these runs.

Applied the python-genai #3426 workaround in the app's Live HttpOptions. The Gemini Developer API base URL has no trailing slash and the API version remains v1beta. Three sequential runs of `.venv\Scripts\python.exe data\compare_gemini_live.py --dotenv --app-only` observed a single-slash /ws/ path at the WebSocket transport, completed app session setup and received greeting PCM. These tests used a synthetic greeting and did not exercise Android. [Upstream workaround](https://github.com/googleapis/python-genai/issues/3426)

After an Android-triggered outbound HTTP/1.0 400, two Windows comparisons ran the app's open_session and the standalone probe back to back in one Python process from PowerShell. Both paths completed setup and received PCM in both pairs. The effective endpoint, API version, API-key authentication, credential value and transport matched. The SDK sent the same double-slash path in both cases. The comparison used the workspace configuration and did not reproduce the intermittent 400, so it did not require a second-network run. The local command is `.venv\Scripts\python.exe data\compare_gemini_live.py --dotenv`. Omit the flag to use the environment already set in Uvicorn's PowerShell.

The app and local probe now share the sanitized parser diagnostic in `claim_agent/live_diagnostics.py`. A synthetic HTTP/1.0 503 upgrade response verified the warning through the sweep voice route, including parser line, fixed reason, protocol and status, with request and response details omitted. Restart Uvicorn in the PowerShell window that already has the key and run one Android sweep to capture the device-triggered result.

The user later reproduced three failures at websockets/http11.py:250, where the HTTP response status line must specify HTTP/1.1. The local probe now reports an allowlisted rejected protocol and a three-digit status token when available. Six synthetic cases verified the classification and redaction while preserving parser rejection. One updated live run on the current Windows network completed setup and received PCM, so it yielded no rejected status line to classify. If the failure recurs, use the probe from Uvicorn's PowerShell to distinguish an HTTP error status from a protocol mismatch that needs network-path investigation.

Follow-up to the intermittent Android-side report of InvalidMessage with a ValueError cause. Three sequential Windows runs of `.venv\Scripts\python.exe data\probe_gemini_live.py --dotenv --audio` each completed v1beta setup and received PCM for the synthetic greeting. The exact parser line for the reported failure remains unknown. The local probe now prints WebSocket parser locations and fixed descriptions for recognized websockets 15.0.1 checks. Synthetic responses verified that lines 248, 250 and 352 can each produce InvalidMessage with a ValueError cause and that the probe omits their contents. The evidence supports a diagnostic change only.

The user reported HTTP 200 for Android frame upload and retrieval, followed by an accepted browser voice socket and an outbound voice failure logged as InvalidMessage. The original log captured only the exception type. The Windows probe used the local key and the application's session function. With google-genai 3.7.0, websockets 15.0.1 and model gemini-3.8-live, the SDK default route (v1) returned InvalidStatus, HTTP 404, with no cause or context. The original handset exception's cause remains unknown.

Selecting v1beta on generativelanguage.googleapis.com completed provider setup. After pinning that version in the Live session config, the probe also received PCM for a synthetic greeting. The application logs exception class, immediate cause class and HTTP status when available. Restart Uvicorn from the configured PowerShell and retry Android playback, interruption and a reply to microphone input. [Provider WebSocket reference](https://aistudio.google.com/api-reference/live)

Windows verification used the local probe (`.venv\Scripts\python.exe data\probe_gemini_live.py --dotenv --audio`). The final `.venv\Scripts\python.exe -m unittest discover -s tests -v` run passed 16 tests in 70.769 seconds. Earlier runs hit a playback timing assertion and one Windows test-server log cleanup error. The mock now sends a longer final audio chunk so the end-sweep assertion still has queued audio to stop. Ruff lint and formatting, mypy and the Git whitespace check passed.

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
- Capture was verified in Android Chrome on OnePlus Nord CE5 (CPH2717). The agreed pricing markets are India/INR and US/USD for the same ten books. The evaluation room and metric reference remain open. The hard cutoff is 48 hours from receipt. The receipt timestamp is unknown.
- Ground truth has not yet been collected.

## Immediate next actions
- When the evaluation room is available, confirm calibration options and collect ground truth before tuning.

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

**Handset follow-up.** The later Android run passed greeting, interruption, reply and evidence retrieval as recorded above. Acoustic echo, handset latency, scene-aware guidance, OCR, inventory corrections, pricing and geometry remain open.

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
