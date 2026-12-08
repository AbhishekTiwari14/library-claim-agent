# Decision Log — Library Contents Claim Agent

Use this file to record decisions actually made. Entries below are current planning recommendations and remain **provisional** until validated against the starter/reference, APIs and room setup.

## D-001 — Separate live capture from expensive processing
**Status:** Proposed  
**Decision:** Keep the voice/camera capture loop responsive; run deeper identification, pricing and report generation asynchronously.  
**Reason:** Slow model or web calls should not prevent the agent from guiding the sweep.  
**Trade-off:** More state management and processing status to maintain.  
**Revisit if:** The selected real-time platform offers a simpler reliable integrated pipeline.

## D-002 — Use deterministic packet construction and totals
**Status:** Proposed  
**Decision:** LLMs may interpret evidence, but application code validates the packet and computes all totals.  
**Reason:** Financial outputs must be auditable and arithmetic must be reproducible.  
**Trade-off:** More explicit schemas and validation code.  
**Revisit if:** Never relax the deterministic totals requirement.

## D-003 — Unknown is an acceptable result
**Status:** Required by assignment  
**Decision:** Leave unsupported title, edition, dimension or price fields empty/null and add a review reason.  
**Reason:** Unsupported certainty is worse than incomplete but honest evidence.  
**Trade-off:** Lower apparent completion rate, higher integrity.  
**Revisit if:** Never.

## D-004 — Metric scale must be explicit
**Status:** Manual spine calibration implemented and tested on a synthetic angled image. Physical verification is open.

**Decision:** Use the four corners of a known-size rectangle to rectify a single saved frame with an OpenCV planar homography. The operator confirms that the reference and spine faces share a plane and marks the spine corners. Store both corrected edge lengths for each dimension and leave dimensions null when the reference or edges are unusable.

**Reason:** Monocular video alone does not yield centimetres. A known shelf dimension does not automatically reveal room depth.

**Trade-off:** Manual picks and planar alignment affect accuracy. Shelf run and room geometry still need supporting measurements.

**Revisit if:** Ground-truth trials demonstrate a better method with comparable effort.

## D-005 — Retrieval-only pricing
**Status:** Required by assignment  
**Decision:** Never ask a model to recall or invent prices. Retrieve local replacement/used prices and preserve source, URL, date, currency and condition assumption.  
**Reason:** Claim values need traceable market evidence.  
**Trade-off:** Provider coverage and rate limits may leave some items unpriced.  
**Revisit if:** Provider choice changes; integrity rule does not.

## D-006 — Second-country comparison uses local sources
**Status:** Required by assignment  
**Decision:** Price the same 10 books using local listings in the second country. Label conversions only when local prices are unavailable.  
**Reason:** Currency conversion alone does not prove locale-aware pricing.  
**Trade-off:** Additional lookup work.  
**Revisit if:** Never silently replace this with conversion-only evidence.

## D-007 — Appraisal exclusions for exceptional items
**Status:** Required by assignment  
**Decision:** Rare, signed and antiquarian books are not automatically priced. Artwork defaults to appraisal unless confirmed as a print.  
**Reason:** These items need specialist assessment or confirmation.  
**Trade-off:** Some value is excluded from totals.  
**Revisit if:** User confirms an artwork is a print or reliable assignment-compliant evidence supports a permitted valuation.

## D-008 — Independent checker as stretch goal
**Status:** Preferred stretch; defer until core works  
**Decision:** Add a checker that flags duplicate items, evidence/text mismatches, unsupported prices, appraisal violations, scale issues, broken frame refs and arithmetic inconsistencies. It must not silently overwrite results.  
**Reason:** Reinforces evidence integrity and reviewability.  
**Trade-off:** Additional model/API calls and engineering time.  
**Revisit if:** Core requirements are not stable; drop it rather than compromising P0.

## D-009 — Proposed stack
**Status:** Provisional  
**Decision:** React + TypeScript frontend, FastAPI backend, SQLite and local frame storage, Pydantic contracts, OCR/vision provider adapters.  
**Reason:** Familiar frontend stack and a lightweight backend suitable for a time-boxed prototype.  
**Trade-off:** Python implementation may require extra ramp-up; selected live voice provider still needs feasibility testing.  
**Revisit if:** Starter/reference already provides a sound stack or a provider integration is materially easier elsewhere.

## D-010 — No claims without evaluation
**Status:** Required by assignment  
**Decision:** Report results against the full ground-truth set, including failures, and report latency per stage and cost per sweep.  
**Reason:** The assignment explicitly tests accuracy and honest failure analysis.  
**Trade-off:** Evaluation takes time that might otherwise go to features.  
**Revisit if:** Never omit failures; reduce feature scope instead.

## D-011 — M2 evidence persistence and export

The approved M2 slice uses FastAPI and Pydantic with SQLite metadata and immutable original JPEG/PNG files. A frame upload and a book observation are separate requests. Each book has its own ID and a composite foreign key to the frame in the same sweep, allowing multiple explicit observations to share evidence. Callers can supply UUIDs for retries. The server rejects conflicting content for an existing ID.

The portable ZIP holds the JSON, its derived HTML report, and the sweep's frames at the same relative paths used by both documents. Frame metadata records the UTC capture instant, pixel dimensions and SHA-256. The API checks the stored bytes when a book claims a frame and before serving evidence or exporting a packet. The sweep capture timestamp is its earliest supplied frame timestamp. Duration and unmeasured dimensions remain null.

For M2, `excluded_from_totals` counts inventory lines with no included valuation. An unidentified book contributes to the physical count and carries null price amounts. Financial subtotals sum eligible lines in code. Synthetic examples use isolated temporary storage, a visible image label and `sweep.data_kind = "fixture"`. See [the restart and evidence tests](tests/test_evidence.py).

## D-012 — Browser capture and voice for the first M3 block

FastAPI serves a small HTML/JavaScript screen, the M2 HTTP API and a sweep-scoped voice WebSocket on one origin. This allows one USB port forward and requires no frontend build. Full-size JPEG evidence goes directly to M2. The server's acknowledgement supplies the displayed dimensions and relative frame link. A failed upload retains the original bytes, timestamp and UUID for retry. Capture completion is stored separately so earlier M2 sweeps retain their unknown durations.

The live guide uses the reference's Gemini Live provider and interruption pattern. The browser streams mono 16 kHz PCM over a separate WebSocket. The server holds the provider key. When the provider reports interruption, the browser stops scheduled 24 kHz sources and resets the playback clock. Evidence images stay local to the capture service in this block. Provider choice is provisional pending an audible Android conversation.
The Gemini Developer API connection explicitly selects v1beta for Live. The installed SDK's default v1 route returned HTTP 404 in the Windows probe. The documented v1beta route completed setup and returned greeting audio with the same key and model.

## D-013 — Frame-local book proposals

The browser submits the acknowledged M2 frame ID to a separate detection request. Local CPU YOLOv10n inference runs outside SQLite transactions and the camera/voice loops. SQLite retains one successful analysis per frame ID. The result contains pixel boxes and confidence under shared frame evidence. These proposals remain outside claim lines. The model is a desk baseline pending whole-room evaluation.

## D-014 — Explicit reconciliation after capture

An ended sweep with a cached analysis for each frame can publish one reconciliation snapshot through the API. SQLite saves the snapshot atomically. A sweep uses either this snapshot or the existing manual book entry path so the same evidence cannot contribute two kinds of inventory lines. A linked line retains its original frame and all admitted source boxes. Ambiguous proposals carry their own evidence in the review queue and contribute zero books.

The matcher first checks translation and then uses mutual SIFT matches and a RANSAC affine fit for shelf views that differ in scale or viewpoint. A unique spatial match also needs local feature support on this fallback. New lines need inlier features within their own boxes. Unverified links stay in review. Reconciliation happens after capture, and the browser calls it before making the export available.

## D-015 — Local OCR from reconciled frame evidence

End sweep calls a separate Tesseract stage after reconciliation. OCR selects the sharpest valid saved observation for each book (normalized inner-crop Laplacian variance), reads its inner text window, and records the exact observation `frame_ref`, original box, inner text window, rotation and raw text in `spine_reading` while leaving `book.frame_ref` on the primary reconciled frame. A conservative text filter leaves unsupported fields empty and attaches a review reason. A blank, failed or timed-out read preserves the inventory line and export. The stage stores a separate snapshot with the same inventory IDs and observations.

## D-016 — First India/INR book valuation

The first valuation stage uses independent Bookscape new and Bookchor used lookups. It reads current product offers and accepts only available English print listings with explicit condition and India/INR provenance. Matching uses the title and supported qualifiers. Multiple qualifying ISBN or binding variants without a resolved match go to review. Offer identifiers never fill the captured edition or ISBN.

Existing appraisal flags, collectible text markers and verified offers at or above INR 10,000 exclude both prices. The threshold is a provisional review policy for this slice. A missing offer changes only its own amount. The packet sums accepted offers independently and End sweep still exposes export when lookup fails.

## D-017 — Deterministic final summary and spoken readback

After End sweep finishes downstream stages, `GET /api/sweeps/{sweep_id}/summary` generates a deterministic spoken summary strictly from the validated `Packet` (`totals`, `room`, `items`, `review_queue`), explicitly stating excluded lines and unmeasured/unknown room or shelf dimensions. When a server Gemini key is configured, `WS /api/sweeps/{sweep_id}/summary-voice` streams 24 kHz PCM playback of that exact summary over the same origin (`wss://` over Tailscale Serve), while unkeyed runs keep the written summary visible without blocking packet download.

## D-018 — Reject isolated-anchor fallback after measured evaluation on `0c12e6c4`

**Status:** Experiment rejected and reverted
**Observation:** In sweep `0c12e6c4-4f59-4c08-9b04-5a14e8f0ae30`, the initial detection-positive frame `F04` (`365a8b46`) had zero aligned follow-up frames and exported 2 false-positive boxes. A fallback (commit `43d5438`) that re-anchored on the subsequent view with the most aligned peers (`F08`, 6 peers) passed synthetic tests but increased false-positive inventory lines on `0c12e6c4` from 2 to 3 (`F08#1`, `F08#2`, `F09#1`, all multi-book YOLOv10n proposals) without recovering any correct physical book.
**Decision:** Reverted the anchor fallback and kept sequential single-anchor reconciliation (`reconcile_sweep`). Do not retain reconciliation heuristics whose real-sweep evaluation increases false positives without true-positive gain. Keep `Cache-Control: no-store` on HTML/static UI assets and capture timing instrumentation (`4.0 s` / `2.5 s`) so live sweeps capture denser overlapping close-ups.

## D-019 — Gemini multimodal vision as primary book recognition engine

**Observation:** On the 13-book sweeps (`cb676c51` and `0c12e6c4`), YOLOv10n + Tesseract recovered only 0–2/13 physical books and 0/13 fully correct titles, merging adjacent narrow spines, triggering on the red desk divider, and blocking cross-frame alignment. In Phase 1 feasibility checks (`google-genai` 3.7.0 against the configured project key), `gemini-2.5-flash` and `gemini-2.0-flash` returned HTTP `404` ("no longer available to new users"), whereas `gemini-3.6-flash`, `gemini-3.5-flash`, and `gemini-3.5-flash-lite` succeeded. On `cb676c51` `F17`, `gemini-3.5-flash-lite` hallucinated an author (`Morgan Housel`) onto `MPS-003` and a subtitle onto `MPS-004`, while `gemini-3.6-flash` returned `0` hallucinated titles across an 8-frame controlled benchmark (~95% visible book recall, `0` non-book false positives vs `0` legible titles for YOLOv10n + Tesseract). On free-tier bursts at `10` RPM (`concurrency=2`), `gemini-3.6-flash` hit `429 RESOURCE_EXHAUSTED` on frame 7, whereas `6` RPM (`concurrency=1`, `max_frames=6`) completed without `429` errors.
**Decision:** Add `claim_agent/vision.py` using `gemini-3.6-flash` (configurable via `GEMINI_VISION_MODEL`, independent of `GEMINI_LIVE_MODEL`) as the primary book recognition engine inside `reconcile_sweep`, selecting up to `6` sharp, non-blurred representative frames (`GEMINI_VISION_MAX_FRAMES`), validating normalized `[ymin, xmin, ymax, xmax]` boxes, requiring verbatim text grounding for claimed titles, routing rare/signed/antiquarian text to `needs_appraisal`, caching responses in SQLite `vision_cache` by `(sha256, model, prompt_version)`, and preserving YOLOv10n for fast live capture guidance and explicit fallback on disabled/unkeyed/quota/error paths (`tests/test_vision.py`). Adapt reconciliation (`_reconcile_vision_sweep`) with intermediate saved-frame ORB chaining and `>=2`-book ordered shelf-neighborhood correspondence while never deduplicating solely by title or author. Do not send frames containing people or personal documents on the free tier.

## D-020 — Physical book deduplication, Gemini Vision v2 non-book recognition, and concurrent pricing throughput

**Observation:**
1. On `cb676c51` (13 GT books), cached Gemini Vision `v1` achieved `13/13` physical recall and `11/13` legible titles, but exported `28` inventory lines (`+15` count error): `5` distant zero-text specks in `F02`, `2` border-clipped zero-text slivers in `F04`, `1` wide-view glimpse overlapping close-up identified books, and `7` unaligned cropped/fuzzy cross-frame duplicates caused by English stopwords/prefix variants (`Indian` vs `India`), excluding already-linked track anchors when fitting 2-anchor shelf transforms, clipped ORB projections across wide zoom jumps, and strict perpendicular jitter filtering on horizontal book stacks (which also split `F12<->F13` in `0c12e6c4`).
2. Local YOLOv10n COCO only recovered `1/8` non-book items (`chair`) on both `cb676c51` and `0c12e6c4`.
3. `price_sweep` ran `value_book` sequentially against Bookscape/Bookchor with unbounded cumulative time, causing client `45 s` aborts after the first `1–2` books (`30.63 s` returning only `INR 116.00` used on `cb676c51`).

**Decision:**
- **Physical book deduplication (`claim_agent/reconciliation.py`):** Hold unresolved zero-text border slivers and distant tiny specks in `review_queue` via `_unresolved_hold_reason` (rather than discarding unidentified legible books), hold unlinked low-detail wide glimpses overlapping `>= 40%` with close-up identified books, add stopword-filtered/prefix matching and verbatim anchor co-occurrence still requiring `>= 2` spatially ordered pairs (`existing_anchors + new_anchor_pairs`), prioritize `require_text` 1-to-1 secondary resolution, clip projected boxes and reject clashing ORB transforms, and ignore minor perpendicular stack jitter in `_order_consistent`. Retained anti-singleton title merging (`cb676c51` drops from `28` to `13` lines: `13/13` physical books, `0` duplicates, `0` FPs, `0` misses, `11/13` titles, `8` held specks/slivers/glimpse in review).
- **Gemini Vision v2 non-book items (`claim_agent/vision.py`, `models.py`, `storage.py`, `items.py`):** Version the full-frame structured schema to `v2` (`PROMPT_VERSION`) returning `items` alongside `books` in one API call without invalidating cached `v1` book responses (`cached_vision_legacy` + `GEMINI_VISION_REUSE_V1_CACHE` on `429`), normalizing supported item categories (`Item.category_source = "Gemini Vision"`), excluding structural fixtures/red dividers and `IoU >= 0.65` book overlaps, routing artwork/portraits/collectibles to `needs_appraisal`, never inventing dimensions or prices, and preserving `YOLOv10n COCO` fallback on `detect_sweep_items`.
- **Concurrent pricing throughput (`claim_agent/pricing.py`, `india_sources.py`, `static/sweep.js`):** Bound `price_sweep` with `ThreadPoolExecutor(max_workers=PRICING_CONCURRENCY)` (default `3`), `PRICING_DEADLINE_S` (`90.0 s`), `PRICING_PER_ITEM_TIMEOUT_S` (`20.0 s`), thread-safe sweep-scoped `offer_cache`, gentle per-host minimum request spacing (`PRICING_HOST_MIN_INTERVAL_S`, default `0.2 s`), deterministic book/review ordering, and `110 s` browser fetch timeout on `/price` (`45 s` on `/detect-items`).

## D-021 — 4.0 RPM pacing and bounded single-hop fallback model (`gemini-3.8-flash`)

**Observation:** Google AI Studio free-tier limits are `5` RPM / `20` RPD for `gemini-3.6-flash` and `gemini-3.8-flash` (versus `15` RPM / `500` RPD for `gemini-3.5-flash-lite`), and `gemini-3.5-flash-lite` previously hallucinated metadata on `cb676c51` `F17` (D-019). Checking `gemini-3.8-flash` metadata confirmed `generateContent` support (`1M` input / `64k` output tokens), while a live single-frame `generateContent` check on `0c12e6c4` `F12` returned HTTP `503 UNAVAILABLE` ("currently experiencing high demand") and showed the `google-genai` SDK's default tenacity retries were running beneath application rate limiting.
**Decision:**
- Set `GEMINI_VISION_MODEL=gemini-3.6-flash`, `GEMINI_VISION_FALLBACK_MODEL=gemini-3.8-flash`, `GEMINI_VISION_RPM=4.0`, `GEMINI_VISION_MAX_FRAMES=6`, and `GEMINI_VISION_CONCURRENCY=1` across `.env`, `.env.example`, `README.md`, `Start-LibraryClaimAgent.ps1`, and `claim_agent/vision.py`.
- Configure `types.HttpRetryOptions(attempts=1)` on `genai.Client` so every attempt and retry passes through the application `RateLimiter` (`>= 15.0 s` interval at `4.0` RPM).
- Maintain separate per-model `RateLimiter` instances and `(sha256, model, prompt_version)` cache keys; on quota exhaustion (`429`), allow one bounded transition to `GEMINI_VISION_FALLBACK_MODEL`, preserve already-succeeded primary observations, avoid retrying any exhausted model, reuse cached fallback entries across `/detect-items`, record `model` on every `FrameBookBox`, `SpineReading`, and `Item` observation, and emit explicit partial-processing warnings in `review_queue` if both models fail.

## D-022 — Physical sweep `68b3e4c8` recovery: Vision 503 circuit breaker, Live visual frames, English speech config, and Android summary audio unlock

**Observation:** The 8-book physical Android rehearsal (`68b3e4c8-0fe4-4ef6-83f4-0e3ddd9ed926`) on commit `88ebc29` exposed four linked failures:
1. **Reconciliation timeout on retry (`sweep.js`, `vision.py`):** `gemini-3.6-flash` hit `429` on Frame 1, transitioned to `gemini-3.8-flash`, and `gemini-3.8-flash` failed with HTTP `503 ServerError` across Frames 1–3 (`15 s`-spaced retries) and `ClientError` on Frame 4, burning `110 s` (`DEFAULT_DEADLINE_S`) before running 34-frame SIFT/ORB fallback (~`15–20 s`). Both `End sweep` and `Retry reconciliation` hit the `120 s` `sweep.js` timeout (`AbortSignal.timeout(120000)`), aborting before `/identify`, `/price`, `/detect-items`, or summary playback.
2. **Missing Live visual awareness (`voice.py`):** `system_instruction` stated `"You receive audio only. Do not claim to see..."` and `VoiceGuide.update_view` sent no images or frame quality telemetry. Probing `gemini-3.8-live` proved `send_realtime_input(video=...)` and `media=...` were unseen (`"No image"`), whereas `send_client_content(turns=..., turn_complete=False)` with a downscaled JPEG + telemetry enabled accurate visual framing answers without unsolicited turns.
3. **Missing spoken summary (`voice.js`, `sweep.js`):** `/reconcile` timed out before reaching `showFinalSummary()`, `catch` stayed silent, and `speakSummary` created `new AudioContext({ sampleRate: 24000 })` inside an async WebSocket callback instead of unlocking it synchronously on the Android `End sweep` tap gesture.
4. **Spanish drift (`voice.py`):** `open_session` lacked `speech_config=types.SpeechConfig(language_code="en-US")` and an explicit English-only instruction.

**Decision:**
- Added a consecutive-error / `4xx` circuit breaker in `claim_agent/vision.py` (`consecutive_errors >= 2` or HTTP `401/403/404` trips immediate fallback), logged provider HTTP status codes, added per-`sweep_id` lock in `reconcile_sweep`, and raised `sweep.js` `/reconcile` timeout to `210 s`.
- Configured `SpeechConfig(language_code="en-US")` (`GEMINI_LIVE_LANGUAGE`) and explicit English-only + visual-framing instructions on `open_session`; pushed throttled (`>= 3.5 s`) downscaled (`<= 768 px`) JPEGs and local blur/sharpness/box telemetry via `send_client_content(..., turn_complete=False)` under `send_lock`.
- Unlocked summary `AudioContext(24000)` synchronously inside `End sweep` / `Play spoken summary` clicks, kept `#final-summary` text and `#play-summary` visible if audio is blocked/unavailable, added fallback/partial-vision warning text to `final_summary(packet)`, and displayed/spoke explicit failure text when `End sweep` errors.

## D-023 — Sweep `d5579853` timeout recovery, minimal thinking budget, `gemini-3.5-flash` fallback, and cached `/detect-items` reuse

**Observation:**
1. Forensic audit of the 14-book physical sweep `d5579853-fdea-426a-b408-d13b3d0cbe34` (`49` frames, `data/claims.sqlite3` baseline) and Uvicorn logs showed `/voice` (`gemini-3.8-live`) closed on `/complete` before `POST /reconcile`. Live interference was further disproved via an isolated single-frame probe on `3e128194` (`508 KB`) with no Live session open: unbounded dynamic thinking caused `58–61 s` server/client timeouts across `gemini-3.6-flash` (`61.49 s`, `504 DEADLINE_EXCEEDED`), `gemini-3.8-flash` (`58.36 s`, `504`), and `gemini-3.5-flash` (`60.28 s`, `ReadTimeout`) against the previous `35 s` `HttpOptions.timeout`.
2. In single-frame probes on `3e128194`, `gemini-3.8-flash` rejected `ThinkingLevel.MINIMAL` (`400`, `0.73 s`) and timed out at `ThinkingLevel.LOW` (`49.87 s`, `504`), whereas `gemini-3.6-flash` (`ThinkingLevel.MINIMAL`) completed in `33.78 s` (`2,194` tokens, `5/5` exact books) and `gemini-3.5-flash` (`thinking_budget=0`) completed in `28.76 s` (`2,194` tokens, identical `5/5` exact books).
3. In `d5579853`, consecutive `504`/`ReadTimeout` errors did not trigger single-hop fallback (previously restricted to `429`), so `/reconcile` dropped to YOLOv10n (`4` unidentified books, `0` titles). Afterward, `POST /detect-items` re-ran uncached `analyze_sweep_with_vision`, hitting `504` x3 while `8316190a` succeeded after `26.724 s`, exceeding `sweep.js`'s `45 s` client timeout so `/price-items`, `/packet`, and `/export` finished before the orphaned worker saved those `5` `Gemini Vision` items to SQLite.

**Decision:**
- Set `GEMINI_VISION_FALLBACK_MODEL=gemini-3.5-flash` (`DEFAULT_VISION_FALLBACK_MODEL`), raise `DEFAULT_REQUEST_TIMEOUT_S` from `35.0 s` to `50.0 s` and `DEFAULT_DEADLINE_S` from `110.0 s` to `160.0 s`, and apply `_thinking_config(model, types)` (`thinking_budget=0` on `2.5`/`3.5`, `MINIMAL` on `3.6`/`3.7`, `LOW` on `3.8`).
- Extend the bounded single-hop fallback policy in `claim_agent/vision.py` so `unavailable_reason` (`>= 2` consecutive `ReadTimeout`/`503`/`504` or `401`/`403`/`404`) triggers fallback once alongside `429`, preserving primary cached/completed frames and overall deadline.
- Pass `cache_only=True` from `detect_sweep_items` (`claim_agent/items.py`) when `store.reconciliation(db, sweep_id)` already ran for the sweep so `/detect-items` reuses persisted/cached Vision results without re-calling failing Vision endpoints.
- Surface incomplete/fallback vision states explicitly via `Incomplete inventory warning` in `final_summary(packet)` (`claim_agent/packet.py`) and the Screen 4 `Incomplete assessment` badge/banner (`claim_agent/static/index.html`, `claim_agent/static/sweep.js`).
- **Gemini Live `record_observation` probe (`gemini-3.8-live`):** Confirmed `types.Behavior.NON_BLOCKING` function declarations compile and emit structured `record_observation` tool calls alongside `Modality.AUDIO`, `SpeechConfig(language_code="en-US")`, and `send_client_content` JPEG input; deferred full Live rewrite pending explicit user scope.

## D-024 — Final submission iteration: intra-frame duplicate suppression, cross-view duplicate financial exclusion, and SIFT/YOLO CPU latency reduction

**Observation:**
1. Auditing the 17-book `811e817` replay of `d5579853` (`311.6 s` live total, `INR 3762.00` replacement) revealed four duplicate book lines (`3x` `The Secret`, `2x` `The Science of Storytelling`, `2x` `Influence`) from two bugs: (a) `vision.py` only suppressed intra-frame overlaps at `IoU >= 0.85`, leaving `'THE SECRET'` and `'The Secret'` (`IoU = 0.508`) as separate tracks in `8316190a` and breaking Pass 2 `1-to-1` matching; and (b) `_titles_same_work` used broad subset matching (`set(t1) <= set(t2)`), matching `'INFLUENCE'` to `'How to Win Friends & Influence People'` (`ratio = 0.17`) and making `'Influence'` ambiguous between `8316190a` and `3e128194`.
2. `cProfile` (`56.149 s` cached CPU time across `reconcile_sweep + detect_sweep_items`) showed `91.7%` (`51.517 s`) went to `57` full-resolution `1080x1920` `cv2.SIFT.detectAndCompute` calls (`46.006 s`), redundant SIFT calls inside `select_representative_frames`, eager 49-frame byte loading, and unaligned YOLO fallback scanning all frames when Vision was unavailable.

**Decision:**
- **Duplicate suppression & safe valuation exclusion (`claim_agent/vision.py`, `reconciliation.py`, `models.py`, `pricing.py`, `packet.py`):**
  - Merge overlapping intra-frame same-work book detections (`IoU >= 0.35` or containment `>= 0.55` when normalized titles match) while preserving adjacent distinct identical copies (`IoU = 0.0`).
  - Tighten `_titles_same_work` subset matching to leading title prefixes (`longer[:len(shorter)] == shorter`) or `>= 0.70` token overlap.
  - Preserve unaligned cross-frame matching-title sightings as separate `Book` entries with all observations intact, but mark sightings never co-observed in any shared `frame_ref` (`not (prev_frames & track_frames)`) with `Book.duplicate_review_excluded = True`, emit a duplicate-review item, skip redundant web pricing lookups, and exclude their uncertain value from `Totals`.
- **Latency optimization (`claim_agent/alignment.py`, `vision.py`, `reconciliation.py`, `items.py`):**
  - Downscale `alignment.features` inputs above `SIFT_MAX_EDGE = 960` px and project keypoints back into original pixel space; replace full SIFT alignment in `select_representative_frames` with `192 px` FFT grayscale thumbnail overlap (`_thumb_overlaps`); load intermediate chain-projection frames lazily (`frame_bytes`); and bound non-book YOLO fallback to `DEFAULT_ITEM_FALLBACK_MAX_FRAMES = 8` frames with an explicit incomplete-coverage review note.
- **Measured `d5579853` cached replay (`5` cached Vision frames + simulated observed `504` on `0992d6fb`, live INR pricing):** Exported books drop from `17` to `13` (`0` duplicates, `0` false positives, `8` identified titles covering `8` distinct books, `5` unidentified IGNOU/occluded spines), included totals drop from `INR 3762.00` to `INR 1254.00` replacement (`Bookscape`, 1x `The Secret`) and `INR 116.00` used (`Bookchor`), `9` `Gemini Vision` non-book items, `59` review entries (`Incomplete inventory warning` preserved), `0` missing ZIP evidence links, and cached pipeline latency drops to `33.688 s` (`reconcile 11.602 s`, `price 15.215 s`, `detect_items 5.847 s`), leaving existing `sweep.js` timeouts (`210 s` / `110 s` / `45 s`) well aligned under the `240 s` / `300 s` targets even with live API latency (`~160 s` Vision + `~34 s` downstream ≈ `~194–200 s`).

## D-025 — Sweep `1e11aab1` 429 audit, shared `20 RPD` discovery, `gemini-3.1-flash-lite` fallback chain, and readiness probe

**Observation:**
1. Demo sweep `1e11aab1-7bc6-4337-b703-d6aec93f4a19` (`33` frames, `137.596 s`, median interval `4.25 s`) fell back to Tesseract (`5` unidentified books, `0` titles, `2` YOLO items) because both `gemini-3.6-flash` and `gemini-3.5-flash` returned HTTP `429`.
2. Direct `1`-token `generateContent` quota inspection proved the blocker was `GenerateRequestsPerDayPerProjectPerModel-FreeTier` (`limit: 20`, `retryDelay ≈ 76,602 s`) — **not** RPM or TPM — and that `gemini-3.5-flash` reported `quotaDimensions.model = "gemini-3.6-flash"`, meaning both share the exact same `20 RPD` quota pool.
3. Probing Flash-Lite models showed `gemini-2.5-flash-lite` returns `404 NOT_FOUND`, whereas both `gemini-3.1-flash-lite` (`0.46 s`) and `gemini-3.5-flash-lite` (`0.86 s`) have separate active free-tier quota buckets. Benchmarking `gemini-3.1-flash-lite` on privacy-safe `1e11aab1` `F07` (`55f9132a`) and `F12` (`f1e976c3`) achieved `6.83 s` (`2,350` tok) and `7.65 s` (`2,492` tok) with `0` hallucinations (`12` accurate book boxes, `9` exact titles + `3` conservatively unidentified, `4` accurate non-book items including `SNITCH`).

**Decision:**
- Extend `claim_agent/vision.py` to support a configurable bounded fallback chain (`GEMINI_VISION_FALLBACK_MODELS`, default `gemini-3.1-flash-lite,gemini-3.5-flash-lite`, with backward-compatible `GEMINI_VISION_FALLBACK_MODEL=gemini-3.1-flash-lite`), preserving independent per-model `RateLimiter` instances, SQLite `vision_cache` isolation, per-observation `model` provenance, primary observations, zero retries against exhausted models, and explicit partial/fallback warnings.
- Add `probe_vision_model`, `check_vision_readiness` (cached `300 s` by `GEMINI_VISION_READINESS_TTL_S` to avoid wasted quota), `GET /api/vision/readiness` (`claim_agent/api.py`), and a setup status readout `#vision-readiness` (`claim_agent/static/index.html`, `sweep.js`) distinguishing `available`, `fallback_available`, `quota_exhausted`, `unavailable`, `disabled`, and `unconfigured`.
- **Measured `1e11aab1` isolated replay (`data/claims.sqlite3` baseline untouched):** `/api/vision/readiness` reported `fallback_available` (`gemini-3.1-flash-lite`); `reconcile` hit `429` once on `gemini-3.6-flash`, transitioned to `gemini-3.1-flash-lite`, processed `6/6` frames cleanly (recovering from one `504` on frame 4), and exported `12` books (`9` distinct exact titles + `3` unidentified, `0` duplicates, `0` FPs), `13` `Gemini Vision` non-book items, `INR 1254.00` new (`Bookscape`) / `INR 116.00` used (`Bookchor`), `52` reviews, `0` missing ZIP refs, in `161.440 s` total live pipeline time (`reconcile 136.084 s`, `price 15.296 s`, `detect_items 9.308 s`).


## D-026 — Sweep `e3a14703` Pass-2 shelf-axis reconciliation, duplicate count separation, author/language pricing filter, and SQLite offer cache

**Observation:**
1. Sweep `e3a14703-15eb-44cb-9e0a-da4a305c8a88` (`50` frames, `14` physical ground-truth books, `6/6` processed via `gemini-3.1-flash-lite`) reconciled `24` books (`17` identified, `7` unidentified, `6` `duplicate_review_excluded`) with `INR 0.00` priced.
2. Root causes of duplicate tracks in `claim_agent/reconciliation.py`:
   - `_order_consistent()` checked both X and Y axes independently, rejecting clean left-to-right Pass-2 matches (`View 3 -> View 0` and `View 3 -> View 2`) when vertical perspective jitter or height differences shifted book centers along Y.
   - Pass 2 rejected all candidate anchors whenever a single noisy/moved outlier (e.g., an unlabeled flat/vertical `Comparative Politics` match) inverted order among an otherwise monotonic multi-book match set (`5` pairs in `View 2 -> View 0`).
   - `Totals.book_count` and `books_identified` included `duplicate_review_excluded` entries, inflating reported book counts even when their prices were excluded.
3. Root causes of pricing failures in `claim_agent/india_sources.py` and `claim_agent/pricing.py`:
   - Bookscape `SEARCH` returns non-English editions (Tamil, Hindi, Malayalam, Telugu, Kannada, Marathi, Gujarati, Bengali), out-of-stock rows, and different authors sharing a title (e.g., Ben Jonson's *The Alchemist*, John Wesley Anderson Jr.'s *The Secret*, Lulu/IndyPub's *Eleven Minutes*). Counting all of them against the `> 4` slug cap triggered `"Too many matching listings to verify"` (`The Psychology of Money`, `The Alchemist`) or `"Ambiguous"` (`Eleven Minutes`), while ignoring `author` risked wrong-author/missing-author false matches (*The Secret* Xlibris, *The Alchemist* Lushena `null null`).
   - `How to Win Friends & Influence People` (`FP Classics`) and `The Secret` (`Simon & Schuster`, `REVISED EDITION`) failed strictly because `The Secret` carried `edition` without ISBN and mismatched author (`John Wesley Anderson Jr.`), while Bookchor's in-stock `9788193883433` listing carried `publisher=None` (`Om saitech Books` generic reprint) rather than `FP Classics` — preserved unpriced per strict evidence rules.
   - `pricing.py` previously lacked persistent SQLite offer caching across retries/sweeps.

**Decision:**
- **Reconciliation & totals (`claim_agent/reconciliation.py`, `models.py`, `packet.py`, `static/sweep.js`):**
  - Restrict `_order_consistent` to the dominant shelf axis (matching `_anchor_order_matches`) via `_pair_inversions`.
  - Add `_filter_consistent_anchors` to drop minority contradictory Pass-2 outlier anchors while preserving confirmed geometric anchors (`size >= max(2, len // 2 + 1)`).
  - Exclude `duplicate_review_excluded` entries from `Totals.book_count` and `Totals.books_identified` while exposing `duplicate_candidates_excluded` (`exclude_if=0`), surfacing it cleanly in `report_html`, `final_summary`, and `sweep.js`, and keeping every `Book` observation and duplicate-review entry intact.
- **Retailer filtering & persistent offer cache (`claim_agent/india_sources.py`, `storage.py`, `pricing.py`, `.env.example`):**
  - Pre-filter Bookscape search rows by English language, availability, physical print casing, publisher, and `author` compatibility (requiring a compatible contributor when `author` is provided), and filter Bookchor search cards by author when card author metadata is present, before checking the `> 4` verification limit.
  - Validate `book.author` compatibility inside `matches_book` without relaxing publisher, edition/ISBN, format, or English checks.
  - Persist non-empty verified retailer offers in SQLite `offer_cache` (`PRICING_OFFER_CACHE_TTL_S=86400.0`), reusing cached offers only when `market == "IN"`, `currency == "INR"`, `condition` (`new`/`used`), freshness (`<= TTL`), and `select(book, ...)` match criteria pass.
- **Measured cached `e3a14703` replay (`data/claims.sqlite3` baseline preserved untouched, `0` Gemini calls):** Confirmed `14` physical books (`11` identified, `3` unidentified, **`0` duplicates**), `9` non-book items, `INR 1926.00` verified new replacement (`The Psychology of Money` INR `288.00` via Bookscape Jaico `9789390166268`; `Eleven Minutes` INR `1638.00` via Bookscape HarperCollins `9780060589288`), and `33.86 s` cached end-to-end latency.


## D-027 — Post-sweep `< 120 s` latency hardening (`ee98d410` audit): Flash-Lite primary, model-aware 12 RPM, concurrency 2, viable tail guard, and opt-in capture prewarm

**Observation:**
1. Physical sweep `ee98d410-4ce7-4f5b-806e-624f1fee69d4` (`39` frames, `160.767 s` capture) took `~184–188 s` post-sweep (exceeding the `6`-minute screen recording budget alongside capture):
   - Local work (`load_bytes` `0.850 s`, `select_representative_frames` `1.356 s`, local reconciliation `~4.69 s`, `/identify` `0.007 s`, `/price` `15.741 s` live / `6.871 s` cached, `/detect-items` `2.009 s`, `/price-items` `0.046 s`, `/packet` `0.111 s`, `/summary` `0.104 s`) totaled only `~24.9 s` live (`16.056 s` cached replay).
   - `91%` (`~160–168 s`) of post-sweep latency sat inside `/reconcile` Vision calls because `.env` still set `GEMINI_VISION_MODEL=gemini-3.6-flash` (hitting exhausted `429`), `GEMINI_VISION_RPM=4.0` (`15.0 s` wait between starts even on `gemini-3.1-flash-lite`), `GEMINI_VISION_CONCURRENCY=1`, `50 s` request timeout, and `160 s` deadline.
   - `F00` (`7.026 s`), `F09` (`29.655 s` after one `504`), and `F16` (`3.860 s` after one `504`) exhausted ~`151 s`, then `F22` fired near the `160 s` tail with `remaining` clamped down to `2.0 s` -> `ClientError (HTTP 400)` while `F28` and `F38` were skipped.

**Decision:**
- Add `vision_rpm_for_model(model)` (`claim_agent/vision.py`) so Flash-Lite models can run at `GEMINI_VISION_RPM=12.0` (`5.0 s` start spacing inside their `15 RPM / 500 RPD` free-tier limit) while any fallback to `gemini-3.6-flash` (`5 RPM` cap) remains bounded by `GEMINI_VISION_FLASH_RPM=4.0`.
- Enforce an `8.0 s` minimum viable deadline guard before acquiring/calling Gemini in `_call_model` to prevent doomed truncated-timeout `HTTP 400` calls, and protect shared `results_by_id`/`errors` writes under `state_lock` for `GEMINI_VISION_CONCURRENCY=2`.
- Add bounded non-blocking `schedule_capture_prewarm` (`GEMINI_VISION_PREWARM=false` code default, `true` in `.env` / `.env.example` for Flash-Lite sharp frames, max `3` frames `>= 35 s` apart) and deduplicate against `_PREWARM_FUTURES` in `analyze_sweep_with_vision`.
- Configure `.env` and `.env.example` with `GEMINI_VISION_MODEL=gemini-3.1-flash-lite`, `GEMINI_VISION_FALLBACK_MODELS=gemini-3.5-flash-lite,gemini-3.6-flash`, `GEMINI_VISION_CONCURRENCY=2`, `GEMINI_VISION_RPM=12.0`, `GEMINI_VISION_REQUEST_TIMEOUT_S=35.0`, `GEMINI_VISION_DEADLINE_S=85.0`, and `GEMINI_VISION_PREWARM=true` (keeping code defaults in `DEFAULT_*` constants unchanged for deterministic unit tests).
- **Measured vs Projected:** Measured offline cached `ee98d410` local/pricing replay: `16.056 s` (`6.892 s` reconcile including `0.850 s` bytes + `1.356 s` frame selection, `0.021 s` identify, `6.871 s` cached price, `2.009 s` items, `0.215 s` packet+summary). Projected live End-sweep latency with `12 RPM` (`5 s` stagger), `concurrency=2`, `35 s` timeout, and `85 s` hard Vision deadline: **`~48–65 s`** typical (`~31–45 s` with prewarm hits) and **`<= 112 s` worst-case** (`< 120 s`).


## D-028 — Sweep `036ae9be` 5/6 frame failure audit: `3.5-flash-lite`/`3.7-flash` `thinking_config` `400` fix, fast `503` resilience, and clarity tie-breaker fix

**Observation:**
1. Demo sweep `036ae9be-dd65-4a71-97e9-c9ba72935c8c` (`37` frames, `158.037 s` capture) processed only `1/6` representative frames (`F06` `bfd6d0b4`, `21.906 s`, `3,265` tok -> `12` books, `8` titles, `3` non-book items):
   - Two fast `503 UNAVAILABLE` responses hit `gemini-3.1-flash-lite` under `concurrency=2`, immediately tripping `consecutive_errors >= 2` and permanently blacklisting the proven primary model for all remaining 5 frames.
   - Fallback #1 (`gemini-3.5-flash-lite`) failed with `ClientError (HTTP 400)` because `_thinking_config()` applied `thinking_budget=0` (`"3.5" in norm`) rather than `ThinkingLevel.MINIMAL`, and `gemini-3.7-flash` suffered the inverse bug (`ThinkingLevel.MINIMAL` instead of `thinking_budget=0`), both confirmed via isolated API probes (`task-2437`).
   - `_frame_clarity_score` capped sharpness at `600.0` and `yolo_count` at `5`, causing Bucket 1 of `036ae9be` to tie at `1900.0` and select `F06` (`sharp=761.2`) over sharper `F09` (`sharp=1858.5`) and `F08` (`yolo=11`).
2. Live free-tier probes (`14:30–14:34 UTC`) showed `gemini-3.6-flash` and `gemini-3.5-flash` at `429 RESOURCE_EXHAUSTED`, while `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`, `gemini-3.7-flash`, and `gemini-3.8-flash` all have active quota but returned external `503 UNAVAILABLE` (`This model is currently experiencing high demand`).

**Decision:**
- Fix `_thinking_config()` (`claim_agent/vision.py`) to send `ThinkingLevel.MINIMAL` for `3.5-flash-lite` / `3.6-flash` and `thinking_budget=0` for `3.5-flash` / `2.5` / `3.7-flash` (eliminating `HTTP 400 INVALID_ARGUMENT` rejections).
- Track `model_successes` and `fast_transient` (`503 < 8 s`): raise consecutive circuit-breaker threshold to `max(4, workers * 2)` once a model succeeds or runs concurrently, add up to 3 attempts with bounded `<= 2–4 s` backoff on fast `503`s under `>= 10 RPM`, and keep fast-fail `err_limit = 2` for dead unstarted `concurrency=1` models.
- Update `_frame_clarity_score()` scaling (`sharpness * 0.35` up to `2000`, `yolo_count` up to `12`, `-400.0` overlap penalty), upgrading `036ae9be` Bucket 1 from `F06` (`sharp=761.2`) to `F09` (`sharp=1858.5`) and Bucket 5 to `F26` (`sharp=965.9`).
- Set `.env` / `.env.example` to `GEMINI_VISION_FALLBACK_MODELS=gemini-3.5-flash-lite,gemini-3.7-flash,gemini-3.8-flash`, `GEMINI_VISION_RPM=10.0`, `GEMINI_VISION_CONCURRENCY=2`, `GEMINI_VISION_DEADLINE_S=95.0`, and `GEMINI_VISION_PREWARM=false` (avoiding unaligned `F00` capture-time `503` contention).
- **Post-fix live probe (`task-2515` / `F09` structured benchmark):** `/api/vision/readiness` reported `gemini-3.1-flash-lite` `unavailable (HTTP 504)` while `gemini-3.5-flash-lite` returned `available`. Live `FrameBooksOut` probe on `036ae9be` `F09` (`e8983885`) using `gemini-3.5-flash-lite` (`ThinkingLevel.MINIMAL`) completed in **`6.67 s`** (`2,235` tokens, `5` boxes, `4` exact identified titles). Promoted `gemini-3.5-flash-lite` to primary in `.env` and `.env.example` with `gemini-3.1-flash-lite,gemini-3.7-flash,gemini-3.8-flash` fallback.


## D-029 — Sweep `9e29d1db` coverage/reconciliation recovery and Gemini Live `NON_BLOCKING` `record_observation` integration

**Observation:**
1. Auditing sweep `9e29d1db-fbf7-4085-b75d-6fbb09875b9d` (`68` frames, `287.728 s` capture, `14` GT books -> `9` exported books, `7` identified titles, `5/6` Vision frames succeeded) via full contact sheet (`contact_9e29d1db.jpg`) and `vision_cache` proved:
   - `budget=6` selected `4/6` frames from the right upright shelf while Bucket 1 (`1d259ffe`, `yolo=1, sharp=2700.6` from the glossy shopping bag) beat `#14` (`18888348`, `yolo=0, sharp=789.5`, flat stacked spines `The Housemaid`, `Comparative Politics`, `MPS-001 BOOK-1`) and left zero coverage of those stacked spines; Bucket 2 (`85fbf7ba`, all `6` right-group spines) failed `HTTP 503` after exhausting `err_limit=4`; `#08` (`744e4a0d`) under-detected `3/5` left books whereas `#11` (`9233bcf4`) read all `7` visible spines in a clean live probe.
   - `620c89ec` (`1d259ffe` edge glimpse with `title=None`, `raw_text="eleven minutes"`, `status="unidentified"`) skipped cross-frame title duplicate review alongside identified `eleven minutes` (`fdbcb167`).
   - `575a246a` (distinct thin blue spine `[174, 985, 219, 1703]` co-observed left of `eleven minutes` `[214, 835, 362, 1749]` in `3c59f618`) was wrongly held by affine neighbor projection overlapping `eleven minutes` in a later view.
   - Partial unidentified `Comparative Politics : Issue and` in an earlier frame (`18888348`) initially poisoned `seen_named`, excluding both partial and full `Comparative Politics : issues and trends` copies when marked as duplicate.
2. Live verbal recognition during `9e29d1db` saw all visible titles via `gemini-3.8-live`, which was previously unpersisted because `open_session` registered no tool and `VoiceGuide._frame_context_text` only emitted `frame=frames/<uuid>.jpg`.

**Decision:**
- **Representative selection & 503 resilience (`claim_agent/vision.py`, `.env`, `.env.example`):**
  - Configure `GEMINI_VISION_MAX_FRAMES=8` and `GEMINI_VISION_DEADLINE_S=105.0` in `.env` and `.env.example` (preserving `DEFAULT_MAX_FRAMES = 6` code default for tests), skip dead near-black frames (`sharpness <= 1.0`), rebalance `_frame_clarity_score` (`sharpness * 0.25` up to `1000`, `yolo * 60` up to `12`, overlap penalty against any selected frame, `+250` bonus for `live_observations` `preferred_frame_ids`), and tighten concurrent `503` circuit-breaker threshold `err_limit = 3`.
- **Reconciliation fixes (`claim_agent/reconciliation.py`):**
  - Never hold an unidentified track via wide-view overlap when the overlapping identified book was already co-observed in the track's own source frame or is not genuinely zoomed in (`< 1.25x` area).
  - Flag cropped/unidentified partial spine readings (`partial_dup`) whose `raw_text` uniquely matches an identified work across unlinked frames with `duplicate_review_excluded = True`, and guard `seen_named` with `not book.duplicate_review_excluded and book.status != "unidentified"` so a duplicate candidate cannot exclude the genuine full copy.
- **Gemini Live `NON_BLOCKING` `record_observation` (`claim_agent/models.py`, `storage.py`, `voice.py`, `reconciliation.py`):**
  - Label snapshot context with explicit `saved_frame_id=<uuid>`, register `record_observation` (`types.Behavior.NON_BLOCKING`, `FunctionResponseScheduling.SILENT`) on `open_session`, strictly validate `frame_id` against the open sweep in SQLite `live_observations` (never associating delayed calls with the latest view or inventing bounding boxes), corroborate/enrich matching tracks or localize non-colliding `bbox_2d` sightings conservatively (`engine="Gemini Live"`), route unlocalized/ambiguous sightings to `review_queue`, and export `Packet.live_observations`.
- **Verification:**
  - Real credentialed `gemini-3.8-live` smoke test on `9233bcf4` persisted `4` structured `record_observation` calls (`The Science of Storytelling`, `How to Win Friends & Influence People`, `Influence: The Psychology of Persuasion`, `The Secret`) tied to the exact saved `frame_id` into `Packet.live_observations` and `review_queue`.
  - Isolated `9e29d1db` replay (`data/claims.sqlite3` baseline untouched) recovered `8/8` Vision frames in `53.23 s` (`reconcile`), increasing inventory from `9` books / `7` titles to **`15` confirmed books** (`+3` duplicate candidates excluded with evidence intact, covering `The Secret`, `The Housemaid`, `The Science of Storytelling`, `eleven minutes`, `The Psychology of Money`, `International Relations Vol 2`, `The Alchemist`, `Comparative Politics`, plus `How to Win Friends` / `IGNOU` spines).
