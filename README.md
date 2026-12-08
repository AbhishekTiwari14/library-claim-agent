# Library Contents Claim Agent

Start a sweep in your browser, confirm the country and currency, and save timestamped evidence from the camera. With a server-side Gemini key the guide can speak and take interruptions. The existing API accepts explicit unidentified-book observations and exports portable claim packets. [Synthetic M2 example](examples/m2-fixture/report.html)

## Quick Setup (< 15 Minutes)

### System dependencies & prerequisites

- **Python:** **3.12** (tested on `Python 3.12.16`; `requirements.txt` pins Python 3.12 wheels).
- **Tools:** `git` and `curl`.
- **Gemini API key (optional):** Free-tier Google AI Studio key (`GOOGLE_API_KEY` or `GEMINI_API_KEY`) for Gemini Live voice guidance and Gemini Vision recognition. Capture, storage, local YOLOv10n detection, calibration, and packet export still run with no key.
- **Tesseract OCR (`eng` language data):** Optional when Gemini Vision is active, **required** for local offline OCR fallback ([Windows UB-Mannheim installer](https://github.com/UB-Mannheim/tesseract/wiki), macOS `brew install tesseract tesseract-lang`, Ubuntu/Debian `sudo apt-get install tesseract-ocr tesseract-ocr-eng`).
- **Google Chrome** (desktop) and `pip install -r requirements-dev.txt` only if running browser Playwright/dev checks.

### Option 1 — Windows (PowerShell) — Verified

Fresh-clone installation timing measured on Windows (`Python 3.12.16`): `git clone` (`1.6 s`) + `.venv` creation (`36.6 s`) + `pip install -r requirements.txt` (`205.3 s`) + YOLOv10n download & SHA-256 check (`3.1 s`) + empty-database Uvicorn startup (`4.7–9.4 s`) ≈ **~4.3 minutes total**.

```powershell
git clone <repo-url>
cd LibraryClaimAgent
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
# Optional: edit .env to set GOOGLE_API_KEY=<your-key> (or export $env:GOOGLE_API_KEY before launch)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-LibraryClaimAgent.ps1
```

If `py -3.12` cannot find Python, invoke the Python 3.12 executable by its full path to create `.venv`.

### Option 2 — macOS / Linux (bash / zsh) — Untested Here

These standard POSIX equivalents mirror the verified Windows flow but have **not been executed directly in this Windows-hosted audit**:

```bash
git clone <repo-url>
cd LibraryClaimAgent
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

mkdir -p models
curl -fLsS https://huggingface.co/onnx-community/yolov10n/resolve/main/onnx/model.onnx -o models/yolov10n.onnx
# Verify checksum (a77dd863933f184a19e84361c64b788228a7c7dacc2c78939239a96ad3efca3b):
sha256sum models/yolov10n.onnx || shasum -a 256 models/yolov10n.onnx

cp .env.example .env
# Optional: edit .env to set GOOGLE_API_KEY=<your-key>
set -a && source .env && set +a
.venv/bin/python -m uvicorn claim_agent.api:create_app --factory --host 127.0.0.1 --port 8000
```

> [!NOTE]
> Do **not** pass `--env-file .env` to `uvicorn` unless `python-dotenv` is installed manually (`python-dotenv` is not in `requirements.txt`). Exporting `.env` via `Start-LibraryClaimAgent.ps1` (Windows) or `set -a && source .env && set +a` (macOS/Linux) needs zero extra packages.

Open the [sweep screen](http://localhost:8000/) or [interactive API](http://localhost:8000/docs). FastAPI creates an **empty SQLite database** at `data/claims.sqlite3` automatically on first run (`LIBRARY_CLAIM_DATA` overrides `data/`), with zero preloaded fixtures or seed captures.

### Gemini models, free-tier quotas, and fallback behavior

| Role | Configured Default | Free-Tier Quota & Latency Behavior |
| --- | --- | --- |
| Primary Vision (`GEMINI_VISION_MODEL`) | `gemini-3.6-flash` | `5` RPM / `20` RPD daily free-tier quota bucket (shared with `gemini-3.5-flash`); app enforces `4.0` RPM (`>= 15 s` between calls), `50 s` per-request timeout, `160 s` deadline, `6` representative frames, and `ThinkingLevel.MINIMAL`. |
| Bounded Vision Fallback (`GEMINI_VISION_FALLBACK_MODELS` / `_MODEL`) | `gemini-3.1-flash-lite`, `gemini-3.5-flash-lite` | Independent higher-quota Flash-Lite bucket (`15` RPM / `500` RPD); single bounded transition per exhausted/unavailable model on HTTP `429`, consecutive `ReadTimeout`/`503`/`504`, or `401`/`403`/`404`, preserving completed/cached primary frames and per-model rate limits. |
| Readiness Probe (`GET /api/vision/readiness`) | 1-token `generateContent` | Probed automatically on the setup screen (and cached `300 s` by `GEMINI_VISION_READINESS_TTL_S` to avoid repeated quota use) to distinguish `available`, `fallback_available`, `quota_exhausted`, `unavailable`, `disabled`, and `unconfigured` before capture starts. |
| Live Voice Guide (`GEMINI_LIVE_MODEL`) | `gemini-3.8-live` | WebSocket `16 kHz` in / `24 kHz` out (`en-US` `SpeechConfig`) + throttled `<= 768 px` JPEG context frames. Independent of Vision model. |
| Local Fallback | `YOLOv10n` + `Tesseract OCR` | Automatic whenever Vision is unkeyed, disabled (`GEMINI_VISION_ENABLED=false`), or all configured Gemini Vision models fail; non-book fallback samples up to `8` frames. Partial/fallback runs explicitly show **Incomplete assessment** and spoken/packet warnings. |

Note: Deprecated `gemini-2.5-flash`, `gemini-2.5-flash-lite`, and `gemini-2.0-flash` return HTTP `404` on current free-tier API keys; `gemini-3.5-flash` shares the `20` RPD quota bucket with `gemini-3.6-flash`; and `gemini-3.8-flash` rejects `ThinkingLevel.MINIMAL` (`400`) and frequently times out under `LOW` on dense shelf images. Responses are cached in SQLite `vision_cache` by `(sha256, model, prompt_version)` so retries/replays do not re-spend quota. Avoid sending frames with people or personal documents on free-tier keys. Pricing runs with bounded concurrency (`PRICING_CONCURRENCY=3`, `PRICING_PER_ITEM_TIMEOUT_S=20`, `PRICING_DEADLINE_S=90`, `PRICING_HOST_MIN_INTERVAL_S=0.2`). Restart the server after editing `.env`.

### Accessing the app from a phone over HTTPS (reviewer setup)

Mobile browsers block camera (`getUserMedia`) and microphone access on plain HTTP LAN IP URLs (such as `http://192.168.1.x:8000`). Use **HTTPS** or **USB `localhost` forwarding** pointing at your local server on port `8000` (nothing connects to the author's machine or network):

1. **Quick Public HTTPS Tunnel (easiest, works on iOS Safari & Android Chrome):**
   - **Cloudflare Quick Tunnel (no account needed):** Keep Uvicorn running on `127.0.0.1:8000`, then in a second terminal run `cloudflared tunnel --url http://127.0.0.1:8000` and open the printed `https://*.trycloudflare.com` URL on your phone (supports `wss://` Live voice). Stop `cloudflared` when finished.
   - **Alternative (`ngrok`):** Run `ngrok http 8000` and open the printed `https://` forwarding URL.
   - **Alternative (your own Tailscale tailnet):** With Tailscale installed on both laptop and phone, run `tailscale serve 8000` and open your own tailnet HTTPS URL.
2. **Android Chrome over USB (`http://localhost:8000/`):**
   - Enable USB debugging on the Android phone, connect via USB, open desktop Chrome `chrome://inspect/#devices` → **Discover USB devices** → **Port forwarding** (`8000` → `127.0.0.1:8000`), or run `adb reverse tcp:8000 tcp:8000`, and open **`http://localhost:8000/`** on the phone.

### Troubleshooting

- **Camera permissions denied / unavailable:** Confirm the phone URL starts with `https://` (or `http://localhost:8000` over USB), verify camera access is allowed for the browser in mobile OS settings, and ensure no other camera app holds the lens. Use **Retry upload** if an upload fails on weak Wi-Fi.
- **Microphone permissions denied or Live guide stays unavailable:** Live voice is optional—camera capture continues and alerts you cleanly if voice cannot connect. Check that `GOOGLE_API_KEY` (or `GEMINI_API_KEY`) is exported in the server environment, microphone permission is granted over `https://`/`localhost`, and press **Play spoken summary** on Screen 4 if mobile autoplay audio is blocked (written summary stays visible).
- **Gemini API errors (`429`, `504`, `ReadTimeout`, `400/404`):** Free-tier keys enforce `5 RPM` / `20 RPD`. If quota or timeouts occur mid-sweep, saved frames stay intact: Wait `60 s` (or check daily RPD quota in Google AI Studio) and press **Retry reconciliation**—completed frames reuse `vision_cache` without double-spending quota, or if `GEMINI_VISION_ENABLED=false` is set, local YOLOv10n fallback runs offline.
- **Mobile connectivity or stale browser scripts:** The server sets `Cache-Control: no-store` on HTML/JS/CSS assets; after restarting Uvicorn, pull-to-refresh the mobile page, confirm the tunnel/USB forward is active, and verify desktop `http://127.0.0.1:8000/` returns HTTP `200`.

**Start sweep** requests the rear-facing camera and microphone independently. With voice connected, the guide receives microphone audio, greets the user and answers spoken questions. Evidence images stay on the M2 path. When voice is unavailable, the screen gives a reason, releases the microphone and continues camera capture.

The first frame is taken when the preview is playing. By default the next is scheduled four seconds after acknowledgement. When analysis flags a clearly blurred view, the guide asks you to hold the camera steady and schedules a follow-up in 2.5 seconds. The screen shows the request if voice is unavailable. Both frames are saved and analyzed. The canvas uses the stream's actual pixel dimensions, including after a change of orientation. Each acknowledged frame has a size and link. A failed upload offers **Retry upload** with the same bytes, timestamp and ID. **End sweep** releases media, waits for the current upload, then records the capture duration. If ending fails, the screen offers **Retry end sweep**. A frame upload creates zero books.

With voice connected, say **“exclude the book on the left”** or **“exclude book number two”** using the numbers on the current analyzed view. The guide asks for a number when position is ambiguous. Say **“confirm exclusion”** within 30 seconds to record it, or **“cancel exclusion”** to clear the request. The visible observation disappears after confirmation. Reconciliation removes the corresponding physical book when the selected evidence links to one track. The ZIP retains the selected frame and box with the confirmation. An unresolved link is flagged for review. Raw voice transcripts are used in memory for the supported phrases.

## From frame to export

1. Send `POST /api/sweeps` with `{"country":"IN","currency":"INR"}`. Use its returned UUID for `{sweep_id}` below. Country and currency use uppercase two- and three-letter codes. Device is optional.
2. Send `POST /api/sweeps/{sweep_id}/frames` as a multipart form with `image` (JPEG or PNG) and `captured_at` (a timestamp including its UTC offset). The service decodes the image for validation and saves the submitted bytes. Limits are 32 MiB and 64 megapixels per frame. The response includes the stable `frame_ref`, UTC timestamp, pixel dimensions and SHA-256 digest. Open `GET /api/sweeps/{sweep_id}/{frame_ref}` to retrieve it. The inventory is still empty.
3. If a book was observed, send `POST /api/sweeps/{sweep_id}/books` with the returned reference and a specific reason. For example:

   ```json
   {
     "frame_ref": "frames/<returned-frame-id>.png",
     "status": "unidentified",
     "review_reason": "Spine lettering is unreadable in this frame."
   }
   ```

4. Use `GET /api/sweeps/{sweep_id}/status` for counts or `GET /api/sweeps/{sweep_id}/packet` for the current JSON. Download `GET /api/sweeps/{sweep_id}/export` and extract the ZIP. Move the entire extracted folder together. Both `report.html` and `claim_packet.json` refer to local files under `frames/`.

To retry a request after a lost response, generate and supply the same UUID on each attempt. Use `id` for sweep and observation JSON, and `frame_id` for the frame form. Repeating identical input under that ID returns the stored result. Conflicting reuse returns HTTP 409. If the caller omits the ID, each submission creates a new record.

## Reconcile provisional book observations

In the browser, **End sweep** stops capture, waits for frame analysis, reconciles books, reads the saved spines and checks prices before unlocking the packet and ZIP download, then displays and speaks a deterministic summary of the validated packet when live voice is configured. If reconciliation fails, use **Retry reconciliation** after checking the server. API callers can end capture, call `POST /api/sweeps/{sweep_id}/analysis/{frame_id}` for any saved frame without an analysis, then call `POST /api/sweeps/{sweep_id}/reconcile`, `POST /api/sweeps/{sweep_id}/identify`, `POST /api/sweeps/{sweep_id}/price` and `GET /api/sweeps/{sweep_id}/summary` in order. Repeating the frame upload, analysis or reconciliation preserves the count. Use this path on sweeps without manually entered books.

The reconciliation stage runs **Gemini Vision** (`claim_agent/vision.py`) as the primary book recognition engine on up to `GEMINI_VISION_MAX_FRAMES` (default `6`) sharp, temporally spread frames selected from non-blurred captures (falling back to all frames only when needed), validating `[ymin, xmin, ymax, xmax]` normalized boxes, binding original `frame_ref` and timestamps in application code, grounding claimed titles against verbatim text, and suppressing exact intra-frame duplicates while preserving adjacent and distinct physical copies. Cross-frame tracking associates books via visual alignment (translation, ORB affine fit, and short saved-frame homography chains) plus multi-book ordered shelf-neighborhood correspondence for unaligned zoom jumps without ever deduplicating solely by title or author. When Gemini Vision is disabled, unkeyed, or unavailable, `reconcile_sweep` and `identify_spines` explicitly fall back to YOLOv10n + Tesseract OCR. During live capture, YOLOv10n still provides fast frame-local provisional boxes and blur cues without blocking voice or waiting on Vision API calls.

## Non-book inventory

When Gemini Vision `v2` returns structured non-book observations during reconciliation, `POST /api/sweeps/{sweep_id}/detect-items` consumes those cached evidence-linked detections (at zero extra API quota) and falls back to local YOLOv10n COCO detections (`YOLOv10n COCO`) when Vision items are absent or unavailable. It uses visual alignment, identified book-neighborhood transforms, and one-to-one matching to combine repeated views while routing artwork, portraits, and collectibles to appraisal without inferring dimensions or prices. A same-category item needs distinct spatial evidence, and uncertain matches go to the review queue. Each inventory line keeps the first supporting frame and box plus the original-pixel boxes for its matched views. The HTML report links those frames. Once tracking is saved, retrying the request reuses the item IDs and does not add another price.

For an India/INR sweep, inspect the saved crop of a detected cup. Use **Confirm plain white ceramic mug and check prices** only if the item fits that description. The app uses two comparable new, single-unit listings from IKEA India to compute a category range. API callers can submit the same profile to `POST /api/sweeps/{sweep_id}/items/{item_id}/value` and optionally supply `ikea_article_number` for a verified captured model. Exact pricing requires a matching article listing. The packet stores the product-page price and offer details, and the range excludes delivery. A failed or ambiguous lookup leaves the item unpriced with a review reason and the ZIP stays available.

To record visible artwork, call `POST /api/sweeps/{sweep_id}/items/artwork` with `frame_ref`, `bbox_xyxy` (`[left, top, right, bottom]` in original pixels), and `category` (`artwork` or `portrait`). The item enters appraisal by default. Send `print_confirmed: true` only when the user explicitly confirms it is a print. Reuse the frame and box to update the same item. A confirmed print remains unpriced in this slice.

## Measure a spine from a saved frame

During capture, include a rectangle with measured width and height. Keep its face flush with the spine in the same frame and make all four corners of both shapes visible. After **End sweep**, choose **Measure book spines**. Select a book and one of its linked frames, enter the rectangle's dimensions in centimetres and confirm the shared plane.

1. Mark the four rectangle corners in perimeter order. The first two should span the rectangle's known width.
2. Mark the four spine corners in perimeter order. The first two should be on the same end of the spine, across its thickness.
3. Choose **Save measurement**, then **Download claim packet** for the updated ZIP.

OpenCV maps the four reference corners to a metric plane. The app averages the two corrected edges for each dimension. It records the frame ID, original pixel coordinates, reference dimensions, individual edge lengths, method, confidence and processing time. API callers can submit the same inputs to `POST /api/sweeps/{sweep_id}/books/{book_id}/spine-measurement`. The confirmation relies on the operator to verify the shared plane. If no reference is submitted or the geometry is unusable, the export carries null dimensions and a review reason. Room geometry and shelf run are outside this calibration. Physical accuracy still needs a tape-measure check.

## Measure a rectangular room from two adjacent walls

After **End sweep**, choose **Measure room walls**. For each wall, select a saved frame showing all four wall corners and a known-size rectangle flush with that wall. Enter only the reference rectangle's dimensions in centimetres and confirm the shared plane. Mark the rectangle in perimeter order, starting along its known width, then mark the wall's top-left, top-right, bottom-right and bottom-left corners.

Save both walls, then confirm that the room is rectangular and that the walls meet at a corner. The app uses the longer wall width as room length and the other as room width. It uses the mean ceiling height only when the two heights differ by at most **0.10 m**. Floor area is length × width. Gross wall area is 2 × (length + width) × height and includes door and window openings. The ZIP keeps both calibrated walls and evidence links under `room.wall_measurement` and `room.adjacent_wall_measurement`. Unusable walls, unconfirmed geometry and heights outside tolerance leave whole-room measurements null with a review reason. Changing a saved wall requires confirming the pair again.

For a physical accuracy check, record independent tape measurements in the evaluation sheet and use only the reference rectangle sizes in the app.

## Measure shelving on a calibrated wall

After **End sweep**, choose **Measure shelving**. Select a wall and the same saved frame used for its calibration. Mark two endpoints along the back edge of each shelf level at the wall, then mark opposite corners of each rectangular shelving footprint on the wall. Confirm the marks lie on the calibrated plane. A freestanding or protruding front edge requires its own calibration before it can provide a physical length.

Shelf run is the sum of measured horizontal shelf lengths across levels, with each physical shelf counted once. Retries replace the selected wall's marks. Endpoint pairs that agree within 2 cm on the same level and at both span ends count once. Ambiguous overlaps on one level go to review. Shelved wall area is the union of the marked footprints in each rectified wall plane. The export combines measured walls after adjacency is confirmed and leaves unsupported totals null with an evidence-linked review reason. The totals cover the annotated walls.

## Reading the packet

Spine OCR uses local Tesseract with its English language data. Install the Windows build and start Uvicorn with `tesseract.exe` on PATH or set `$env:TESSERACT_CMD` to its full path. Run `tesseract --list-langs` to check that `eng` is available. An unavailable engine, unreadable crop or timeout places the line in review and the packet can still be downloaded. [Windows installer](https://github.com/UB-Mannheim/tesseract/wiki) · [English language files](https://github.com/tesseract-ocr/tessdata_fast)

On Windows, `Start-LibraryClaimAgent.ps1` also accepts `-TesseractPath 'C:\path\to\tesseract.exe'`. When no explicit path is configured, it picks up an existing `data\ocr-tools\portable\tesseract.exe` or leaves OCR to resolve Tesseract on PATH. The launcher reads optional Gemini settings from `.env` into the same server process environment.

Each `spine_reading` records the primary frame, original detector box, the inner OCR window in original pixel coordinates, rotation, raw recognized lines and elapsed time. The stage joins supported title lines and fills author or publisher from explicit labels. Edition and ISBN remain empty in this stage.

The India/INR pricing slice checks Bookscape for new English print copies and Bookchor for used copies. Each accepted offer records a seller, listing URL, retrieval instant, format, listing ISBN when available, condition and match basis. Listing identifiers describe the offer and the captured edition and ISBN stay empty when unverified. Missing or ambiguous offers leave their amounts empty, independently for new and used. Appraisal flags and verified offers of INR 10,000 or more exclude both book prices. The stage uses public retailer pages and the export stays available if lookup fails.

The sweep capture time is the earliest submitted frame timestamp. An explicitly ended browser sweep records elapsed capture seconds. Older sweeps and sweeps without a completion retain a null duration. Scale, shelf run, room geometry, spine dimensions, identification and prices remain unknown until supported. Each unidentified observation adds one to the physical count and one to `excluded_from_totals`, the count of inventory lines excluded from all financial totals. A zero included subtotal is the sum of the available priced lines. The review queue names each unidentified book and preserves the caller's reason.

## Verification

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\ruff.exe check claim_agent tests
.venv\Scripts\mypy.exe --check-untyped-defs claim_agent tests
```

The browser tests use installed desktop Google Chrome, Playwright, synthetic camera/microphone input and isolated storage. The simulated provider tests require no key. To repeat the browser run on port 8000, stop the development server, set `$env:CAPTURE_TEST_PORT = '8000'`, then run `.venv\Scripts\python.exe -m unittest discover -s tests -p test_browser_capture.py -v`. By default tests use an available port. The M2 restart test runs two Uvicorn processes against the same temporary directory. Application startup loads no fixtures.

## Provenance

The upstream reference informed the FastAPI and evidence download design. M3 adapts its PCM playback scheduling, cancellation of queued sources and treatment of interrupted provider messages. The new microphone worklet sends mono 16 kHz PCM. The server bridges Gemini Live through the Google Gen AI SDK and returns 24 kHz audio. The capture screen uses plain JavaScript served by FastAPI. The M2 implementation uses Pydantic, SQLite, Pillow, Uvicorn and multipart uploads. Codex assisted with implementation and tests. The reference's policy workflow, sketches and avatar are outside this stage. [Pinned reference](https://github.com/Shubhamsaboo/awesome-llm-apps/tree/6927eee5c8d460b17bf44c05915d15ca9bd94098/voice_ai_agents/insurance_claim_live_agent_team) · [Reference license](third_party/reference-LICENSE) · [Gemini Live audio and interruption protocol](https://ai.google.dev/gemini-api/docs/live-guide)
## Live book detection

Each acknowledged frame starts a separate analysis request. The browser serializes those requests while capture and voice continue independently. On the same screen, the latest completed result shows boxes, a frame-local count and a link to the original. The CPU detector runs locally and requires no provider key. Its ONNX weights are downloaded once during setup (tested SHA-256 `a77dd863933f184a19e84361c64b788228a7c7dacc2c78939239a96ad3efca3b`).

Replay a saved frame with `POST /api/sweeps/{sweep_id}/analysis/{frame_id}`. SQLite stores one provisional result per frame, including its capture timestamp, frame ID, original-image pixel coordinates (left, top, right, bottom), detector confidence and processing time. A failed analysis returns HTTP 503 and can be retried. The M2 packet continues to count explicit inventory observations only. Adjacent frames may show the same physical copy.

The detector uses pretrained YOLOv10n, the COCO book class, a 0.25 score threshold and a 640-pixel letterboxed input. It does not read spines. On a six-volume desk benchmark it missed every book. [ONNX weights and AGPL-3.0 license](https://huggingface.co/onnx-community/yolov10n) · [Original model](https://github.com/THU-MIG/yolov10)
