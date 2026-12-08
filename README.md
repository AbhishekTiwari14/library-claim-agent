# Library Contents Claim Agent

Start a sweep in your browser, confirm the country and currency, and save timestamped evidence from the camera. With a server-side Gemini key the guide can speak and take interruptions. The existing API accepts explicit unidentified-book observations and exports portable claim packets. [Synthetic M2 example](examples/m2-fixture/report.html)

## Run locally

From the project directory on Windows with Python 3.12 and pip installed:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
New-Item -ItemType Directory -Force models | Out-Null
curl.exe -fLsS https://huggingface.co/onnx-community/yolov10n/resolve/main/onnx/model.onnx -o models/yolov10n.onnx
if ($LASTEXITCODE -ne 0) { throw 'YOLO weights download failed' }
$weightsSha = (Get-FileHash models/yolov10n.onnx -Algorithm SHA256).Hash
if ($weightsSha -ne 'a77dd863933f184a19e84361c64b788228a7c7dacc2c78939239a96ad3efca3b') {
    throw 'Unexpected YOLO weights checksum'
}
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-LibraryClaimAgent.ps1
```

Open the [sweep screen](http://localhost:8000/) or [interactive API](http://localhost:8000/docs). FastAPI serves the page, uploads and voice WebSocket on port 8000. SQLite metadata and original uploads live in `data/` by default. To use a different directory, set `$env:LIBRARY_CLAIM_DATA` before starting the server.

If `py -3.12` cannot find Python, invoke the Python 3.12 executable by its full path to create the virtual environment. Browser capture can run with the blank settings in [.env.example](.env.example). Its Gemini settings are optional and the Windows launcher can read them from a local `.env` file.

### Optional live voice and Gemini Vision recognition

In the PowerShell window used to launch Uvicorn, enter a Gemini API key (`GOOGLE_API_KEY` or `GEMINI_API_KEY`). This prompt masks the key. Live voice defaults to `gemini-3.8-live` via `GEMINI_LIVE_MODEL`. Multimodal book and non-book recognition defaults to `gemini-3.6-flash` via `GEMINI_VISION_MODEL` (independent of `GEMINI_LIVE_MODEL`), with bounded quota/timeout fallback to `gemini-3.5-flash` via `GEMINI_VISION_FALLBACK_MODEL`, configurable `GEMINI_VISION_MAX_FRAMES` (default `6`), `GEMINI_VISION_CONCURRENCY` (default `1`), `GEMINI_VISION_RPM` (default `4.0`, spacing requests including retries by at least `15` seconds per model for the `5` RPM free tier), and `GEMINI_VISION_ENABLED` (`0`/`false` to force local fallback). Pricing lookups run with bounded concurrency (`PRICING_CONCURRENCY=3`, `PRICING_PER_ITEM_TIMEOUT_S=20`, `PRICING_DEADLINE_S=90`, `PRICING_HOST_MIN_INTERVAL_S=0.2`). Restart the server after changing these settings.

When a free-tier Gemini API key is used, avoid sending frames containing people or personal documents; Google's free-tier terms permit human review and model-improvement use of submitted inputs and outputs. Responses are cached in SQLite (`vision_cache`) by image SHA-256, model ID, and prompt schema version so unchanged replays do not reuse API quota. When Gemini Vision is disabled, unkeyed, quota-limited (`429`), or fails, reconciliation explicitly falls back to YOLOv10n and Tesseract OCR.

```powershell
$env:GOOGLE_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Gemini API key' -AsSecureString)).Password
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-LibraryClaimAgent.ps1
```

**Start sweep** requests the rear-facing camera and microphone independently. With voice connected, the guide receives microphone audio, greets the user and answers spoken questions. Evidence images stay on the M2 path. When voice is unavailable, the screen gives a reason, releases the microphone and continues camera capture.

The first frame is taken when the preview is playing. By default the next is scheduled four seconds after acknowledgement. When analysis flags a clearly blurred view, the guide asks you to hold the camera steady and schedules a follow-up in 2.5 seconds. The screen shows the request if voice is unavailable. Both frames are saved and analyzed. The canvas uses the stream's actual pixel dimensions, including after a change of orientation. Each acknowledged frame has a size and link. A failed upload offers **Retry upload** with the same bytes, timestamp and ID. **End sweep** releases media, waits for the current upload, then records the capture duration. If ending fails, the screen offers **Retry end sweep**. A frame upload creates zero books.

With voice connected, say **“exclude the book on the left”** or **“exclude book number two”** using the numbers on the current analyzed view. The guide asks for a number when position is ambiguous. Say **“confirm exclusion”** within 30 seconds to record it, or **“cancel exclusion”** to clear the request. The visible observation disappears after confirmation. Reconciliation removes the corresponding physical book when the selected evidence links to one track. The ZIP retains the selected frame and box with the confirmation. An unresolved link is flagged for review. Raw voice transcripts are used in memory for the supported phrases.

### Android Chrome over USB

1. Start the Windows server on port 8000. On the Android phone enable Developer options and USB debugging, unlock it and connect it with a data-capable USB cable. Open Chrome on the phone and accept its USB debugging authorization prompt when it appears.
2. In Windows Chrome open `chrome://inspect/#devices` and enable **Discover USB devices**. Once the handset appears, select **Port forwarding** and enable forwarding.
3. Enter **8000** for the device port and **127.0.0.1:8000** for the computer address. Select **Done**. On the phone open **http://localhost:8000/** in Chrome and press **Start sweep**. Allow camera and microphone when prompted. [Chrome USB forwarding instructions](https://developer.chrome.com/docs/devtools/remote-debugging/local-server)
4. For the handset check, open an acknowledged frame and inspect its dimensions. With the key configured, interrupt the spoken greeting with “Which part of the room should I show after the shelves?” Listen for queued speech to stop and for an answer to that question. End the sweep and open its packet to check the frame references and review queue.

### Android Chrome over private HTTPS

With both devices on the same Tailscale network, leave Uvicorn on loopback. On Windows start Tailscale Serve from a separate terminal with `tailscale serve 8000` (or use `'C:\Program Files\Tailscale\tailscale.exe'` with PowerShell's call operator `&`). If the CLI requests HTTPS approval, follow the URL it prints and rerun the command when prompted. Open the HTTPS URL printed by Serve in Android Chrome. The voice socket uses the same host with `wss://`. Tailscale Serve is tailnet-only. See [SESSION_HANDOFF.md](SESSION_HANDOFF.md) for local verification notes.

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
