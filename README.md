<div align="center">

# Library Contents Claim Agent

**Real-time multimodal AI for evidence-backed insurance assessments.**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-0f172a?style=flat-square&logo=python&logoColor=38bdf8)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Backend-0f172a?style=flat-square&logo=fastapi&logoColor=2dd4bf)](https://fastapi.tiangolo.com/)
[![Gemini Live & Vision](https://img.shields.io/badge/Gemini-Live_%26_Vision-0f172a?style=flat-square&logo=googlegemini&logoColor=60a5fa)](https://ai.google.dev/)
[![OpenCV](https://img.shields.io/badge/OpenCV-Calibration_%26_SIFT-0f172a?style=flat-square&logo=opencv&logoColor=38bdf8)](https://opencv.org/)
[![SQLite](https://img.shields.io/badge/SQLite-Evidence_Store-0f172a?style=flat-square&logo=sqlite&logoColor=60a5fa)](https://www.sqlite.org/)
[![JavaScript](https://img.shields.io/badge/JavaScript-Mobile_Web_UI-0f172a?style=flat-square&logo=javascript&logoColor=2dd4bf)](https://developer.mozilla.org/)
[![Tests 91 Passing](https://img.shields.io/badge/Tests-91_passing-0f766e?style=flat-square)](#evaluation-and-reliability)

[**▶ Watch Demo (5m 06s)**](https://youtu.be/q8dWQC-_vyE) · [**Synthetic Claim Report**](examples/m2-fixture/report.html)

[Live Demo](#live-demo) · [Architecture](#system-architecture) · [Workflow](#end-to-end-workflow) · [Features & Coverage](#assignment-requirement-coverage) · [Deep Dive](#engineering-deep-dive) · [Evaluation](#evaluation-and-reliability) · [Getting Started](#getting-started)

</div>

---

A mobile-first insurance documentation assistant built for the **Cozmo AI Library Contents Claim Agent** assignment. Users sweep bookshelves and nearby household items in a single unedited take while receiving real-time English voice guidance with barge-in interruption and spoken exclusions, followed by evidence-linked physical counting, cross-frame deduplication, conservative book/item valuation, planar metric calibration, deterministic financial totals, and portable ZIP claim export.

> [!NOTE]
> Every count, dimension, and monetary total is bound to a SHA-256 verified frame, computed deterministically in Python (`Decimal`), and excluded into `review_queue` whenever visual or marketplace evidence is incomplete.

---

## Live Demo

<p align="center">
  <a href="https://youtu.be/q8dWQC-_vyE">
    <img src="https://img.youtube.com/vi/q8dWQC-_vyE/hqdefault.jpg"
         alt="Library Contents Claim Agent — Live Demo"
         width="640">
  </a>
</p>

<p align="center">
  <a href="https://youtu.be/q8dWQC-_vyE">
    <img src="https://img.shields.io/badge/Watch_Demo-5m_06s-FF0000?style=for-the-badge&logo=youtube&logoColor=white"
         alt="Watch Demo">
  </a>
</p>

An unedited, end-to-end mobile demonstration of AI-assisted library contents assessment, from live voice interaction and camera capture to an evidence-backed insurance claim packet.

---

## Application Showcase

Synthetic browser screenshots rendered by the Playwright verification harness using privacy-safe fixture frames (screen 3 demonstrates live `HTTP 503` recovery while preserving saved evidence):

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/1_setup.png" width="420" alt="Assessment setup screen" />
      <br />
      <strong>1. Assessment Setup</strong> — Country/currency configuration (<code>IN/INR</code>), privacy guidance, and Gemini Vision readiness check.
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/2_capture.png" width="420" alt="Live AI-assisted capture screen" />
      <br />
      <strong>2. Live AI-Assisted Capture</strong> — Independent rear camera capture, sharpness/blur gating, provisional numbered boxes, and WebSocket voice guide.
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/3_processing.png" width="420" alt="Processing and reconciliation recovery screen" />
      <br />
      <strong>3. Processing &amp; Recovery</strong> — Real stage progress backed by server responses with non-destructive <code>Retry reconciliation</code> on transient errors.
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/4_report.png" width="420" alt="Final claim report screen" />
      <br />
      <strong>4. Final Claim Report</strong> — Deterministic totals, provenance-backed offers, review exceptions, planar calibration links, and portable ZIP export.
    </td>
  </tr>
</table>

---

## System Architecture

```mermaid
flowchart TB
    classDef client fill:#0f172a,stroke:#38bdf8,color:#f8fafc
    classDef api fill:#1e293b,stroke:#60a5fa,color:#f8fafc
    classDef live fill:#134e4a,stroke:#2dd4bf,color:#f8fafc
    classDef vision fill:#1e3a5f,stroke:#38bdf8,color:#f8fafc
    classDef local fill:#1f2937,stroke:#94a3b8,color:#f8fafc
    classDef logic fill:#0f172a,stroke:#2dd4bf,color:#f8fafc
    classDef pricing fill:#1e3a5f,stroke:#60a5fa,color:#f8fafc
    classDef storage fill:#0c4a6e,stroke:#38bdf8,color:#f8fafc
    classDef packet fill:#134e4a,stroke:#5eead4,color:#f8fafc

    subgraph clientGrp["Mobile Client (Browser UI & Web Audio)"]
        UI["sweep.js / index.html\nRear Camera + 4-Screen Flow"]:::client
        Audio["voice.js + microphone.js\n16kHz PCM Up / 24kHz Down + Barge-in"]:::client
        CalUI["measure.js + shelving.js\nPlanar Corner Picker"]:::client
    end

    subgraph apiGrp["FastAPI Orchestration (claim_agent/api.py)"]
        HTTP["REST Endpoints\n/frames, /analysis, /reconcile,\n/identify, /price, /detect-items, /export"]:::api
        WS["WebSocket Bridges\n/voice & /summary-voice"]:::api
    end

    subgraph liveGrp["Real-Time Gemini Live Pipeline (voice.py & corrections.py)"]
        LiveAPI["Gemini Live (gemini-3.8-live)\nEnglish Voice + Throttled <=768px Context"]:::live
        Excl["Spoken Exclusion Parser\nLeft/Right/Numbered + 30s Confirmation"]:::live
    end

    subgraph visionGrp["Structured Gemini Vision Pipeline (vision.py)"]
        RepSel["select_representative_frames\nBlur Filter + 192px FFT Overlap (<=6 frames)"]:::vision
        VEngine["gemini-3.1-flash-lite Primary\n-> 3.5-flash-lite / 3.6-flash Fallback\n12 RPM Lite / 4 RPM Flash / Concurrency 2"]:::vision
        Prewarm["Opt-in Capture Prewarm\nNon-blocking <=3 Sharp Keyframes"]:::vision
    end

    subgraph localGrp["Local Computer Vision & OCR Fallback (detection.py & ocr.py)"]
        YOLO["YOLOv10n ONNX Runtime\nProvisional Boxes + Laplacian Blur"]:::local
        TESS["Tesseract OCR (eng)\nRotated Crops + Explicit Label Extraction"]:::local
    end

    subgraph recGrp["Reconciliation & Validation (reconciliation.py, items.py, alignment.py)"]
        Align["FFT Translation + 960px SIFT\n+ Affine Homography Chains"]:::logic
        Pass2["Pass-2 Dominant-Axis Ordering\n& Outlier Anchor Pruning"]:::logic
        Dedup["Intra-Frame Dedupe +\nCross-Frame Duplicate Exclusion"]:::logic
    end

    subgraph valGrp["Pricing & Calibrated Measurement"]
        BookPrice["pricing.py + india_sources.py\nBookscape (New) / Bookchor (Used)"]:::pricing
        ItemPrice["item_pricing.py + non_book_sources.py\nIKEA India Comparable Range / Exact Article"]:::pricing
        Geom["measurement.py, room_geometry.py,\nshelving.py (OpenCV Homography)"]:::pricing
    end

    subgraph storeGrp["SQLite & Evidence Persistence (storage.py)"]
        DB[("claims.sqlite3\nsweeps, frames, frame_analysis,\nreconciliations, valuations, items,\nvision_cache, offer_cache")]:::storage
        Disk["data/sweep_id/frames/*.jpg\nSHA-256 Verified Evidence"]:::storage
    end

    subgraph packGrp["Claim Packet Generation (packet.py)"]
        Totals["calculate_totals & validation\nDeterministic Decimal Math"]:::packet
        Export["claim_packet.json, report.html,\nfinal_summary & ZIP Bundle"]:::packet
    end

    UI -->|"JPEG Frames + Form Metadata"| HTTP
    CalUI -->|"Reference Corners + Dimensions"| HTTP
    Audio <-->|"Bidirectional Audio + Exclusion Events"| WS
    WS <--> LiveAPI
    LiveAPI --> Excl
    Excl --> DB

    HTTP -->|"/analysis/frame_id"| YOLO
    YOLO --> DB
    HTTP -.->|"Non-blocking when enabled"| Prewarm
    Prewarm -->|"Write Cache"| DB

    HTTP -->|"/reconcile"| RepSel
    RepSel --> VEngine
    VEngine -->|"Reads/Writes by (sha256, model)"| DB
    VEngine -->|"Disabled / All Models Exhausted"| YOLO
    YOLO --> TESS
    VEngine --> Align
    TESS --> Align
    Align --> Pass2
    Pass2 --> Dedup
    Dedup --> DB

    HTTP -->|"/price & /detect-items"| BookPrice
    BookPrice -->|"TTL Freshness & Market Check"| DB
    HTTP -->|"/price-items & /value"| ItemPrice
    HTTP -->|"/spine-measurement, /wall, /shelving"| Geom

    HTTP --> Disk
    DB --> Totals
    Geom --> DB
    BookPrice --> DB
    ItemPrice --> DB
    Totals --> Export
    Disk --> Export
```

---

## End-to-End Workflow

```mermaid
flowchart LR
    classDef step fill:#0f172a,stroke:#38bdf8,color:#f8fafc
    classDef async fill:#134e4a,stroke:#2dd4bf,color:#f8fafc
    classDef guard fill:#1e3a5f,stroke:#60a5fa,color:#f8fafc

    A["1. Start Assessment\nPOST /api/sweeps + Readiness Check"]:::step --> B["2. Live Voice & Camera Capture\nRear Camera + WebSocket Audio"]:::step
    B --> C["3. Evidence Persistence\nPOST /frames (SHA-256) + YOLOv10n Blur"]:::step
    C -.->|"Opt-in Background Thread"| P["Capture-Time Vision Prewarm\n<=3 Sharp Keyframes -> vision_cache"]:::async
    C -->|"User Presses End Sweep"| D["4. Representative Frame Analysis\nBlur Filter + <=6 Spread Frames\nModel Fallback + 8s Tail Guard"]:::guard
    P -.->|"Cache Hit / Inflight Join"| D
    D -->|"On All Models Exhausted"| F["Fallback: YOLOv10n + Tesseract"]:::async
    D --> E["5. Multi-Frame Reconciliation\n960px SIFT + Pass-2 Dominant-Axis\n+ Duplicate Financial Exclusion"]:::step
    F --> E
    E --> G["6. Identification & Item Reuse\n/identify + /detect-items"]:::step
    G --> H["7. Local Pricing & Measurement\nBookscape/Bookchor + IKEA India\n+ Manual Reference Homography"]:::guard
    H --> I["8. Claim Report\nDeterministic Totals + Review Queue"]:::step
    I --> J["9. Spoken Summary & ZIP Export\n/summary-voice + /export Bundle"]:::step
```

---

## Assignment Requirement Coverage

| Assignment Requirement | Implementation & Verification Summary | Status |
| --- | --- | --- |
| **Real-time voice guide & interruption** | `gemini-3.8-live` over WebSocket (`16 kHz` up / `24 kHz` down, `en-US`, throttled `<=768 px` frames, barge-in queue cancellation, spoken numbered/directional exclusions). | Implemented & Physically Validated |
| **Book identification & physical counting** | Primary Gemini Vision (`<=6` representative frames) grounded by verbatim spine text; YOLOv10n + Tesseract fallback when Vision is unconfigured or unavailable. | Implemented & Physically Validated *(Reduced `14`-book shelf)* |
| **Non-book contents identification** | Structured Gemini Vision item extraction (`v2` schema) reused at zero extra Vision quota by `/detect-items`; YOLOv10n COCO fallback bounded to `<=8` frames. | Implemented & Physically Validated *(Qualitative)* |
| **Multi-frame deduplication** | Translation + `960 px` SIFT affine/chain alignment + Pass-2 dominant-axis shelf ordering with outlier pruning; unaligned cross-frame repeats excluded from `Totals` via `duplicate_candidates_excluded`. | Implemented & Verified in Cached Replay & Tests |
| **Spine dimensions & shelf measurements** | OpenCV 4-point planar homography from user-marked flush reference rectangles (`/spine-measurement`, `/shelving`); same-level `<=2 cm` shelf-run deduplication & footprint union. | Implemented *(Synthetic Browser & API Verified Only)* |
| **Room footprint & wall area** | Adjacent two-wall homography calibration requiring explicit rectangular + corner confirmation and `<=0.10 m` ceiling height agreement (`/wall-measurement`, `/room-confirmation`). | Implemented *(Synthetic Browser & API Verified Only)* |
| **Country-specific pricing (`IN`/`INR`)** | Strict work/author/publisher/edition/English/format matching against Bookscape (`new`) and Bookchor (`used`), plus IKEA India (`new`) mug pricing (`items`), backed by TTL SQLite `offer_cache`. | Implemented & Physically Validated *(Partial Catalog Coverage)* |
| **Second-country pricing (`US`/`USD`)** | Fixed 10-title manual evaluation across `IN`/`INR` (`10/10` new, `6/10` used) and `US`/`USD` (`8/10` new, `8/10` used) in [benchmarks/pricing-stage](benchmarks/pricing-stage/README.md). | Benchmark Study Only *(Not Wired Into Runtime Lookup)* |
| **Rare/signed books & artwork appraisal** | Signed/rare/antiquarian markings and `>= INR 10,000` quotes route to `needs_appraisal`; artwork/portraits default to appraisal unless `print_confirmed: true`; values excluded from totals. | Implemented & Unit/API Tested |
| **Evidence-backed claim packet** | `claim_packet.json`, `report.html`, and portable `sweep-<id>.zip` bundling SHA-256 original JPEGs, relative `frames/...` links, `retrieved_at` timestamps, and URLs. | Implemented & Physically Validated |
| **Uncertainty & manual review** | Unreadable spines stay `status: "unidentified"` (`title: null`); ambiguous/missing offers, uncalibrated dimensions, and partial Vision states populate `review_queue` cleanly. | Implemented & Physically Validated |

---

## Engineering Deep Dive

1. **Separating Live Guidance from Structured Claim Processing** — Voice framing guidance uses `gemini-3.8-live` over WebSocket (`voice.py`) with lightweight client-throttled (`<=768 px`) context frames, while high-resolution (`1080x1920`) inventory recognition waits for sharp keyframes (`vision.py`). *Trade-off:* Keeps mobile capture responsive and prevents network-heavy Vision calls from interrupting spoken audio, while leaving live blur cues on CPU YOLOv10n (`detection.py`).

2. **Multi-Model Fallback & Quota-Aware Inference** — Discovery from quota failures (`1e11aab1`) proved `gemini-3.5-flash` and `gemini-3.6-flash` share a single `20` RPD free-tier quota bucket, while `gemini-3.1-flash-lite` and `gemini-3.5-flash-lite` run on an independent `15` RPM / `500` RPD bucket. [vision.py](claim_agent/vision.py) performs bounded single-hop transitions across `GEMINI_VISION_FALLBACK_MODELS` on `429`, consecutive `ReadTimeout`/`503`/`504`, or `401`/`403`/`404` while capping heavier fallback models (`vision_rpm_for_model`) at `4.0 RPM` when Flash-Lite runs at `12.0 RPM`.

3. **Concurrent Inference, Capture Prewarming & Bounded Deadlines** — Following the `ee98d410` latency audit (`~184–188 s` live post-sweep), setting `gemini-3.1-flash-lite` primary with `concurrency=2` staggered `5 s` apart (`12 RPM`), an `85 s` hard Vision deadline, `35 s` per-request timeout, an `8 s` minimum-viable remaining-budget check (preventing truncated `2 s` `HTTP 400` calls), and opt-in non-blocking `schedule_capture_prewarm` cuts projected live post-sweep time below `120 s` without changing extraction accuracy. *Trade-off:* Tight `85 s` deadline favors guaranteed bounded response time over retrying stalled requests past `6` minutes, surfacing explicit incomplete warnings if frames are skipped.

4. **Multi-Frame Geometric & Pass-2 Dominant-Axis Reconciliation** — Adjacent frames are linked via FFT phase-correlation translation and `960 px` max-edge SIFT/homography chains (`alignment.py`, `reconciliation.py`). For unaligned zoom jumps (`6/39` representative frames), Pass 2 matches unique titles along the **dominant shelf axis** (`_pair_inversions`) rather than failing on vertical jitter, and `_filter_consistent_anchors` drops minority outlier matches instead of abandoning aligned neighbors. Unlinked cross-frame repeats never merge blindly by title; duplicates stay visible for review (`duplicate_review_excluded: true`) while excluded from `Totals.book_count` (`duplicate_candidates_excluded`).

5. **Strict Work, Author, Publisher & Edition-Aware Pricing Validation** — Bookscape/Bookchor search results frequently mix regional-language editions and different works sharing a title (e.g., Ben Jonson's vs. Paulo Coelho's *The Alchemist*, John Wesley Anderson Jr.'s *Xlibris* book vs. Rhonda Byrne's *The Secret*, *Lulu Press* vs. *Eleven Minutes*). [india_sources.py](claim_agent/india_sources.py) pre-filters Bookscape rows by English language, availability, physical casing, compatible `author` (requiring compatible author metadata when captured), and `publisher` before hitting the `> 4` verification limit, while `pricing.py` preserves strict `edition`/`ISBN`/`publisher` rejection rather than guessing mismatched editions.

6. **Persistent SQLite Vision & Offer Caching** — `vision_cache` keys structured outputs by `(frame_sha256, model, PROMPT_VERSION)`, and `offer_cache` (`storage.py`) stores retrieved retailer offers with `market`, `currency`, `condition`, and `retrieved_at`, enforcing configurable TTL freshness (`PRICING_OFFER_CACHE_TTL_S=86400.0`) and re-running full `select()` validation on every reuse.

7. **Reference-Based Metric Calibration** — [measurement.py](claim_agent/measurement.py), [room_geometry.py](claim_agent/room_geometry.py), and [shelving.py](claim_agent/shelving.py) estimate dimensions strictly via 4-corner planar homographies from user-marked flush reference rectangles and explicit plane/adjacency confirmations. Uncalibrated sweeps leave physical dimensions `null` rather than fabricating metrics from monocular pixels.

8. **Deterministic Financial Calculations** — All totals in [packet.py](claim_agent/packet.py) use Python `Decimal` sums computed deterministically from verified `Book` (`not duplicate_review_excluded`, `status == "identified"`) and bounded comparable `Item` records rather than LLM generation.

9. **Evidence Integrity & Conservative Uncertainty Handling** — Unreadable spines remain `status: "unidentified"` (`title: null`), titles without verbatim support are rejected (`title_grounded_in_text`), and ambiguous/missing prices, duplicate candidates, appraisal items, and `>= INR 10,000` quotes are excluded from totals with linked `Review` records and frame references.

---

## Evaluation and Reliability

> [!IMPORTANT]
> Physical measurements, offline cached replays, and projected latencies are reported separately below. Physical evaluation used a reduced `14`-book domestic study shelf rather than a `20–40` book library environment.

### 1. Latest Physical Demo (`ee98d410`, Real Android Chrome Sweep) vs. Assignment Targets

| Metric | Assignment Target | Measured (`ee98d410`, Physical Run) | Notes |
| --- | --- | --- | --- |
| Physical shelf setup | `20–40` books (`>= 30` min target) | `14` physical books (`10` exported) | Reduced room shelf; `3/6` Vision frames succeeded under prior `4 RPM / 3.6-flash` config (`F22` `HTTP 400`, `F28`/`F38` skipped). |
| Physical count accuracy | Close match, low duplication | `10` books (`8` identified, `2` unidentified, `0` duplicates) | Under-counted `4` books due to `3/6` incomplete Vision frames at `160 s` budget. |
| Non-book items | Identify visible contents | `4` items (`shopping bag`, `beverage can`, `backpack`, `power strip`) | Extracted cleanly via Gemini Vision. |
| Verified local pricing (`IN/INR`) | Real sourced new & used | **INR 1,926.00** new / **INR 116.00** used | *The Psychology of Money* (Bookscape `288.00`), *Eleven Minutes* (Bookscape `1,638.00`), *How to Win Friends* (Bookchor `116.00`). |
| Metric calibration | Spine, shelf run, room (`<= 5%`) | `null` (not calibrated on mobile run) | Hardware calibration workflow only verified on synthetic perspective fixtures. |
| Total take duration | `<= 360 s` unedited recording | `160.77 s` capture + `~184–188 s` post-sweep | Exceeded `180 s` post-sweep budget prior to commit `48f0aaf` optimization. |

### 2. Before-and-After Reconciliation & Pricing Recovery (`e3a14703` Cached Offline Replay)

Isolated replay of saved `50`-frame Android sweep `e3a14703` (`14` ground-truth books) reusing its `6` cached `gemini-3.1-flash-lite` frame analyses (`0` additional Vision API calls) + live retailer lookups:

| Metric (`e3a14703`, `14` GT Books) | Baseline (Prior Commit) | Recovered Cached Replay (`D-026`) |
| --- | ---: | ---: |
| Confirmed physical books (`book_count`) | `24` | **`14`** (`14` GT) |
| Identified / Unidentified books | `17` / `7` | **`11` / `3`** |
| Unresolved duplicate candidates (`duplicate_candidates_excluded`) | `6` | **`0`** |
| Non-book items | `9` | **`9`** |
| Verified `IN/INR` replacement total | `INR 0.00` | **`INR 1,926.00`** (*Psychology of Money* `288.00` + *Eleven Minutes* `1,638.00`) |
| Cached replay total latency | — | **`33.86 s`** (`reconcile 9.24 s`, `identify 0.02 s`, `price 17.48 s`, `detect-items 6.82 s`) |

### 3. Measured Stage Latency & `< 120 s` Projected Performance (`ee98d410`)

| Pipeline Stage | `ee98d410` Live (Measured / Logs) | `ee98d410` Cached Replay (Measured) | Updated Live Config (`48f0aaf`, Projected) |
| --- | ---: | ---: | --- |
| Frame load (`39` JPEGs) + Representative selection (`6/39`) | `~2.21 s` *(within `/reconcile`)* | **`2.206 s`** (`0.850 s` + `1.356 s`) | **`~2.2 s`** (Measured local cost) |
| Gemini Vision inference + spacing + fallback/retries | `~160 s` *(serial `4 RPM`, `3.6-flash` `429`, 2× `504`, `1` `400`)* | `0.000 s` (`vision_cache` hit) | **`~32–40 s`** typical (`~15–25 s` prewarmed; **`85 s` hard cap**) |
| Local Vision reconciliation (`_reconcile_vision_sweep`) | `~4.69 s` | **`~4.69 s`** | **`~4.7 s`** |
| `/identify` + `/detect-items` + `/price-items` + `/packet` + `/summary` | `~2.27 s` | **`2.291 s`** (`0.021 + 2.009 + 0.046 + 0.111 + 0.104`) | **`~2.3 s`** |
| `/price` (Bookscape + Bookchor) | **`15.741 s`** (live) | **`6.871 s`** (`offer_cache` warm) | **`~6.9–15.7 s`** |
| **End sweep -> report ready** | **~`184–188 s` (> 3 min)** | **`16.056 s`** | **`~48–65 s`** typical (**`<= 112 s` worst-case < 120 s**) |

### 4. Fixed-Sample Pricing Coverage Benchmark (`IN/INR` vs. `US/USD`)

From [benchmarks/pricing-stage](benchmarks/pricing-stage/README.md) (`10` hand-read titles, verified listings recorded on `2026-12-07` in [offers.csv](benchmarks/pricing-stage/offers.csv), independent of automated capture OCR/Vision):

| Market (Currency) | Books with Verified New Offers | Books with Verified Used Offers | Books with Both | Notes |
| --- | ---: | ---: | ---: | --- |
| **India (`INR`)** | `10 / 10` | `6 / 10` | `6 / 10` | Excludes study guides, digital editions, and currency conversions. |
| **United States (`USD`)** | `8 / 10` | `8 / 10` | `8 / 10` | Benchmark study only; runtime `pricing.py` currently automates `IN/INR` only. |

### 5. Automated Tests & Static Quality Checks

All checks run locally after final code and configuration updates (using mocked Gemini/retailer fixtures and Playwright synthetic Chrome media streams; no paid API usage):

| Verification Command | Scope | Result |
| --- | --- | --- |
| `.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v` | `91` tests across `14` modules (`test_vision: 25`, `test_pricing: 9`, `test_capture: 9`, `test_browser_capture: 7`, `test_evidence: 7`, `test_reconciliation: 7`, `test_wall_measurement: 6`, `test_item_pricing: 4`, `test_measurement: 4`, `test_item_tracking: 3`, `test_items: 3`, `test_ocr: 3`, `test_shelving: 3`, `test_live_guidance: 1`) | **Passed (`91/91` in `312.068 s`)** |
| `.\.venv\Scripts\python.exe -m ruff check claim_agent tests` & `ruff format --check` | Static lint & formatting across `36` Python files | **Passed (`0` issues)** |
| `.\.venv\Scripts\python.exe -m mypy claim_agent` | Type checks across `22` source modules | **Passed (`0` errors)** |
| `node --check claim_agent/static/sweep.js` & `voice.js` | Frontend JavaScript syntax checks | **Passed (`0` errors)** |

### 6. Significant Failure Cases & Engineering Responses

1. **Daily `20` RPD `429` Quota Shared Across `gemini-3.6-flash` / `3.5-flash` & Long `504` Stalls (`d5579853`, `1e11aab1`, `ee98d410`)**
   - *Cause:* Unbounded default thinking caused `58–61 s` timeouts, `gemini-3.5-flash` shared `gemini-3.6-flash`'s `20` RPD pool, and `4 RPM` serial fallback burned the `160 s` budget (triggering a `2 s` clamped `HTTP 400` tail on `F22` in `ee98d410`).
   - *Response:* Applied `ThinkingLevel.MINIMAL` / `thinking_budget=0` where supported, moved primary to `gemini-3.1-flash-lite` (`15 RPM / 500 RPD`), added model-aware `12 RPM` Flash-Lite / `4 RPM` Flash caps, concurrency `2`, an `8 s` viable tail guard, `85 s` hard Vision deadline, and opt-in capture prewarming (`D-023`, `D-025`, `D-027`).

2. **Cross-View Duplicate Inflation (`e3a14703`: `24` Book Lines for `14` Physical Copies)**
   - *Cause:* Tight intra-frame IoU threshold (`>= 0.85`) kept overlapping views of the same spine split; Pass-2 checked both X and Y ordering independently so minor vertical camera tilt rejected horizontal shelf alignments, and one noisy stack match poisoned an entire 5-pair correspondence.
   - *Response:* Merged same-work overlapping boxes (`IoU >= 0.35` or containment `>= 0.55`), aligned Pass-2 checks strictly on the dominant shelf axis (`_pair_inversions`), added minority outlier anchor pruning (`_filter_consistent_anchors`), and separated `duplicate_candidates_excluded` from confirmed `Totals.book_count` (`D-024`, `D-026`).

3. **Retailer `Too Many Matching Listings` Aborts & Title Collision Mismatches**
   - *Cause:* Bookscape search returned regional translations, out-of-stock rows, and different authors sharing classic titles before applying the `4`-slug verification cap; ignoring `author` risked pairing Paulo Coelho's *The Alchemist* with an unauthored Ben Jonson play listing or *The Secret* with an unrelated *Xlibris* book.
   - *Response:* Pre-filtered Bookscape results by English language, availability, physical casing, compatible author (requiring author evidence when captured), and publisher before the candidate cap, enforced `author` in `matches_book`, and added TTL-validated SQLite `offer_cache` (`D-026`).

---

## Getting Started

### Prerequisites

- **Python:** **3.12** (verified on `Python 3.12.16`; `requirements.txt` targets Python 3.12 wheels).
- **Tools:** `git` and `curl`.
- **Gemini API Key (optional):** Google AI Studio free-tier key (`GOOGLE_API_KEY` or `GEMINI_API_KEY`) for Gemini Live voice guidance and Gemini Vision recognition. Capture, SQLite storage, local YOLOv10n detection, calibration, and packet export operate without a key.
- **Tesseract OCR (`eng`, optional offline fallback):** Install if running OCR fallback without Gemini Vision ([Windows installer](https://github.com/UB-Mannheim/tesseract/wiki), macOS `brew install tesseract tesseract-lang`, Ubuntu/Debian `sudo apt-get install tesseract-ocr tesseract-ocr-eng`).
- **Dev Dependencies (optional):** Desktop Google Chrome + `pip install -r requirements-dev.txt` for Playwright browser tests.

### Setup & Launch (Windows Verified — ~4.3 Minutes)

<details open>
<summary><strong>Option 1 — Windows (PowerShell) — Verified</strong></summary>

Measured fresh-clone timings on Windows (`Python 3.12.16`): `git clone` (`1.6 s`) + `.venv` creation (`36.6 s`) + `pip install -r requirements.txt` (`205.3 s`) + YOLOv10n ONNX download & SHA-256 check (`3.1 s`) + empty SQLite startup (`4.7–9.4 s`).

```powershell
git clone https://github.com/AbhishekTiwari14/library-claim-agent.git
cd library-claim-agent
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

New-Item -ItemType Directory -Force models | Out-Null
curl.exe -fLsS https://huggingface.co/onnx-community/yolov10n/resolve/main/onnx/model.onnx -o models/yolov10n.onnx
if ($LASTEXITCODE -ne 0) { throw 'YOLO weights download failed' }
$weightsSha = (Get-FileHash models/yolov10n.onnx -Algorithm SHA256).Hash
if ($weightsSha -ne 'a77dd863933f184a19e84361c64b788228a7c7dacc2c78939239a96ad3efca3b') {
    throw 'Unexpected YOLO weights checksum'
}

Copy-Item .env.example .env
# Optional: set GOOGLE_API_KEY=<your-key> inside .env (or export $env:GOOGLE_API_KEY before launch)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-LibraryClaimAgent.ps1
```

</details>

<details>
<summary><strong>Option 2 — macOS / Linux (bash / zsh) — Standard POSIX Equivalents (Untested Directly Here)</strong></summary>

```bash
git clone https://github.com/AbhishekTiwari14/library-claim-agent.git
cd library-claim-agent
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

mkdir -p models
curl -fLsS https://huggingface.co/onnx-community/yolov10n/resolve/main/onnx/model.onnx -o models/yolov10n.onnx
# Expected SHA-256: a77dd863933f184a19e84361c64b788228a7c7dacc2c78939239a96ad3efca3b
sha256sum models/yolov10n.onnx || shasum -a 256 models/yolov10n.onnx

cp .env.example .env
# Optional: set GOOGLE_API_KEY=<your-key> inside .env
set -a && source .env && set +a
.venv/bin/python -m uvicorn claim_agent.api:create_app --factory --host 127.0.0.1 --port 8000
```

> Do **not** pass `--env-file .env` to `uvicorn` unless `python-dotenv` is installed separately (`python-dotenv` is omitted from `requirements.txt`). FastAPI initializes an empty SQLite database at `data/claims.sqlite3` automatically (`LIBRARY_CLAIM_DATA` overrides `data/`).

</details>

### Mobile HTTPS Access (Reviewer Phone Setup)

Mobile browsers block `getUserMedia` camera and microphone access over plain HTTP LAN IP addresses. Point a secure HTTPS tunnel or USB `localhost` forward at your local server on port `8000`:

- **Cloudflare Quick Tunnel (iOS Safari & Android Chrome, no account required):** Keep Uvicorn running on `127.0.0.1:8000`, run `cloudflared tunnel --url http://127.0.0.1:8000`, and open the printed `https://*.trycloudflare.com` URL on your phone (supports `wss://` Live voice).
- **Alternatives:** `ngrok http 8000`, your own Tailscale tailnet (`tailscale serve 8000`), or **Android USB forwarding** (`adb reverse tcp:8000 tcp:8000` / `chrome://inspect/#devices` -> open `http://localhost:8000/`).

### Running Tests & Checks

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
.venv\Scripts\python.exe -m ruff check claim_agent tests
.venv\Scripts\python.exe -m mypy claim_agent
```

<details>
<summary><strong>Troubleshooting (Camera, Microphone, Gemini Quotas & Mobile Assets)</strong></summary>

- **Camera denied / unavailable:** Confirm the phone URL uses `https://` (or `http://localhost:8000/` over USB), allow browser camera permissions in OS settings, and use **Retry upload** on weak Wi-Fi.
- **Microphone / AI guide unavailable:** Live voice is optional — camera capture continues normally. Verify `GOOGLE_API_KEY` (or `GEMINI_API_KEY`) is loaded into the Uvicorn process environment and press **Play spoken summary** on Screen 4 if mobile autoplay blocks audio.
- **Gemini `429` / `504` / timeout errors:** Setup screen runs `GET /api/vision/readiness` (cached `300 s`) to report active quota before capture starts. If failures happen mid-sweep, completed frames remain cached in SQLite `vision_cache`; press **Retry reconciliation** or set `GEMINI_VISION_ENABLED=false` for local YOLOv10n + Tesseract OCR fallback.
- **Stale mobile JS/CSS after updates:** HTML/JS/CSS responses enforce `Cache-Control: no-store`; restart Uvicorn and pull-to-refresh on mobile.

</details>

---

## Repository Structure

```text
├── claim_agent/
│   ├── api.py                   # FastAPI app factory, capture endpoints, WebSockets, readiness & ZIP export
│   ├── models.py                # Pydantic contracts for Sweep, Frame, Book, Item, Totals, Review, Packet
│   ├── storage.py               # SQLite persistence (sweeps, frames, vision_cache, offer_cache) & SHA-256 verification
│   ├── voice.py                 # Gemini Live WebSocket relay (16kHz/24kHz PCM, barge-in, summary playback)
│   ├── corrections.py           # Spoken exclusion parser & confirmation state machine
│   ├── vision.py                # Gemini Vision client, bounded model fallback, rate limiters & capture prewarm
│   ├── detection.py             # CPU YOLOv10n ONNX detector & Laplacian blur scoring
│   ├── ocr.py                   # Tesseract OCR fallback & spine reading extraction
│   ├── alignment.py             # FFT translation & 960px max-edge SIFT affine alignment
│   ├── reconciliation.py        # Multi-frame tracking, Pass-2 dominant-axis correspondence & duplicate exclusion
│   ├── items.py                 # Non-book item Vision reuse / YOLO fallback tracking & artwork appraisal routing
│   ├── pricing.py               # Strict IN/INR book matching, TTL offer caching & >= INR 10,000 appraisal guard
│   ├── india_sources.py         # Bookscape (new) & Bookchor (used) public listing parsers & author/language filters
│   ├── item_pricing.py          # Non-book comparable mug range & exact IKEA article validation
│   ├── non_book_sources.py      # IKEA India public product page & listing parser
│   ├── measurement.py           # OpenCV 4-point planar spine calibration
│   ├── room_geometry.py         # Two-wall room floor & gross wall area estimation
│   ├── shelving.py              # Rectified shelf run (2 cm deduplication) & wall footprint union
│   ├── packet.py                # Deterministic Decimal totals, HTML report & spoken summary builder
│   └── static/                  # Mobile-first 4-screen Vanilla JS/CSS UI + measure/shelving views
├── benchmarks/
│   ├── desk/                    # Reproducible YOLOv10n vs. YOLOv8 spine-detector failure analysis
│   └── pricing-stage/           # Fixed 10-book IN/INR vs. US/USD comparable-offer evaluation (offers.csv)
├── examples/m2-fixture/         # Synthetic M2 claim packet & HTML report fixture
├── tests/                       # 91 automated unit, API, persistence & Playwright browser tests across 14 modules
├── Start-LibraryClaimAgent.ps1  # Windows PowerShell launcher loading .env & optional portable Tesseract
└── third_party/                 # Pinned upstream Live reference attribution & license
```

---

## Limitations and Future Work

- **Reduced physical test scope:** Live mobile evaluations were conducted on a single `14`-book home-study shelf rather than a full `20–40` book library environment.
- **Incomplete recognition & retailer coverage:** Strictly enforcing publisher, author, edition, English-language, and physical-format provenance leaves regional-language works, IGNOU course booklets, mismatched Indian imprints (*Simon & Schuster* / *FP Classics* vs. unbranded reprints), and `> 4` multi-ISBN used works (`Book.isbn == null`) excluded in `review_queue`.
- **Runtime single-market pricing (`IN`/`INR`):** Automated retailer scraping runs only for India (`Bookscape`, `Bookchor`, `IKEA India`); the `US`/`USD` comparison exists only as a manual fixed-sample benchmark ([benchmarks/pricing-stage](benchmarks/pricing-stage/README.md)).
- **Free-tier API reliability:** Heavy-model free tiers (`gemini-3.6-flash` / `3.5-flash`) share a strict `20` RPD ceiling and experience transient `504` timeouts; `< 120 s` Flash-Lite performance (`12 RPM`, `concurrency=2`, `85 s` deadline, capture prewarm) is verified in mocked tests and isolated cached replay, awaiting a fresh physical mobile rehearsal.
- **Unverified metric tape accuracy:** Spine dimensions, shelf run, and room geometry calibration pass synthetic perspective fixtures and API contracts, but physical ruler/tape-measure error on real shelves remains unmeasured.

### Provenance & Attributions

WebSocket PCM playback scheduling and barge-in cancellation patterns adapt the [pinned upstream Live reference](https://github.com/Shubhamsaboo/awesome-llm-apps/tree/6927eee5c8d460b17bf44c05915d15ca9bd94098/voice_ai_agents/insurance_claim_live_agent_team) ([license](third_party/reference-LICENSE)). Local book/item fallback detection uses pretrained `YOLOv10n` ONNX weights ([Hugging Face](https://huggingface.co/onnx-community/yolov10n), AGPL-3.0). AI coding assistants (Codex / Antigravity) assisted with implementation, refactoring, and test authoring.
