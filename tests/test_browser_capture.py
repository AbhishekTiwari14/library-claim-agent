"""Headless Chrome, synthetic media, isolated local server, and no live API calls."""

import json
import os
import unittest
from base64 import b64encode
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import httpx2
from playwright.sync_api import Browser, Route, expect, sync_playwright
from test_evidence import live_server
from test_measurement import HEIGHT, WIDTH, measurement_fixture
from test_shelving import shelving_fixture
from test_wall_measurement import WALL_HEIGHT_PX, WALL_WIDTH_PX, angled_wall_fixture


class BrowserCaptureTest(unittest.TestCase):
    api: httpx2.Client
    browser: Browser

    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        # Never use a developer's credentials or default storage for a fixture.
        with patch.dict(os.environ, GOOGLE_API_KEY="", GEMINI_API_KEY=""):
            cls.api = stack.enter_context(
                live_server(root, int(os.environ.get("CAPTURE_TEST_PORT", "0")))
            )
        pw = stack.enter_context(sync_playwright())
        cls.browser = pw.chromium.launch(
            channel="chrome",
            args=[
                "--use-fake-device-for-media-stream",
                "--use-fake-ui-for-media-stream",
            ],
        )
        stack.callback(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 390, "height": 844})
        self.addCleanup(self.page.context.close)
        self.page.goto(str(self.api.base_url))
        self.page.route(
            "**/api/sweeps",
            lambda route: route.continue_(
                post_data=json.dumps(
                    {**route.request.post_data_json, "data_kind": "fixture"}
                )
            ),
        )

    def test_upload_failure_retry_and_camera_only_capture(self):
        self.assertEqual(self.api.get("/").headers.get("cache-control"), "no-store")
        self.assertEqual(
            self.api.get("/static/sweep.js").headers.get("cache-control"), "no-store"
        )
        page = self.page
        page.evaluate("""() => {
          const media = navigator.mediaDevices;
          const original = media.getUserMedia.bind(media);
          media.getUserMedia = async constraints => {
            const stream = await original(constraints);
            if (constraints.audio) window.testMic = stream.getAudioTracks()[0];
            if (constraints.video) window.requestedFacing = constraints.video.facingMode.ideal;
            return stream;
          };
        }""")
        page.route("**/frames", lambda route: route.fulfill(status=503), times=1)
        page.locator("#country").fill("US")
        page.locator("#currency").fill("USD")
        page.get_by_role("button", name="Start sweep").click()
        expect(page.locator("#upload")).to_contain_text("unconfirmed")
        expect(page.locator("#frames a")).to_have_count(0)
        expect(page.locator("#voice-status")).to_contain_text("Set GOOGLE_API_KEY")
        page.wait_for_function("window.testMic?.readyState === 'ended'")
        self.assertEqual(page.evaluate("requestedFacing"), "environment")
        dimensions = page.locator("video").evaluate(
            "(v) => [v.videoWidth, v.videoHeight]"
        )
        page.get_by_role("button", name="Retry upload").click()
        evidence = page.locator("#frames a").first
        expect(evidence).to_contain_text(f"{dimensions[0]} × {dimensions[1]}")
        expect(page.locator("#upload")).to_contain_text("next 4.0 s")
        self.assertEqual(
            page.evaluate("window.__lastCaptureTiming.nextIntervalMs"), 4000
        )
        frame_url = evidence.get_attribute("href")
        assert frame_url is not None
        self.assertEqual(self.api.get(frame_url).status_code, 200)
        # A slow or rejected voice connection must not block periodic evidence.
        expect(page.locator("#frames a")).to_have_count(2, timeout=13000)
        page.get_by_role("button", name="End sweep").click()
        expect(page.locator("#capture")).to_have_text("Sweep ended.")
        packet_url = page.locator("#packet").get_attribute("href")
        assert packet_url is not None
        packet = self.api.get(packet_url).json()
        self.assertEqual(
            (packet["sweep"]["country"], packet["sweep"]["currency"]), ("US", "USD")
        )
        self.assertEqual(packet["sweep"]["data_kind"], "fixture")
        self.assertGreater(packet["sweep"]["duration_s"], 0)
        self.assertEqual(len(packet["frames"]), 2)
        self.assertEqual(packet["totals"]["book_count"], 0)
        self.assertEqual(
            dimensions,
            [packet["frames"][0]["width_px"], packet["frames"][0]["height_px"]],
        )
        self.assertTrue(packet["frames"][0]["captured_at"].endswith("Z"))
        self.assertTrue(page.locator("video").evaluate("v => v.srcObject === null"))

    def test_manual_corner_selection_and_calibrated_zip(self):
        base, frame, _, data, selection = measurement_fixture(self.api)
        page = self.page
        page.goto(str(self.api.base_url).rstrip("/") + base + "/measure")
        canvas = page.locator("#corners")
        expect(canvas).to_be_visible()
        page.get_by_label("Reference width (cm)").fill("10")
        page.get_by_label("Reference height (cm)").fill("6")
        page.get_by_role("checkbox").check()
        bounds = canvas.bounding_box()
        assert bounds is not None
        for x, y in (
            selection["reference"]["corners_px"] + selection["spine_corners_px"]
        ):
            canvas.click(
                position={
                    "x": x * bounds["width"] / WIDTH,
                    "y": y * bounds["height"] / HEIGHT,
                }
            )
        expect(page.locator("#instructions")).to_have_text(
            "Check the points and save the measurement."
        )
        page.get_by_role("button", name="Save measurement").click()
        expect(page.get_by_role("status")).to_contain_text("cm thick")
        page.reload()
        expect(page.get_by_role("status")).to_contain_text("cm thick")
        with page.expect_download() as event:
            page.get_by_role("link", name="Download claim packet").click()
        with ZipFile(event.value.path()) as archive:
            (book,) = json.loads(archive.read("claim_packet.json"))["books"]
            self.assertAlmostEqual(book["spine_height_cm"], 12, delta=0.15)
            self.assertAlmostEqual(book["spine_thickness_cm"], 3, delta=0.15)
            self.assertEqual(archive.read(book["spine_measurement"]["frame_ref"]), data)
            self.assertEqual(book["spine_measurement"]["frame_id"], frame["id"])

    def test_end_sweep_two_wall_calibration_and_zip(self):
        walls = (angled_wall_fixture(), angled_wall_fixture(3.6, 2.7, second_view=True))
        page = self.page
        page.set_viewport_size({"width": 900, "height": 920})
        page.evaluate(
            """({width, height, data}) => {
              let index = 0;
              window.showAdjacentWall = () => { index = 1; };
              navigator.mediaDevices.getUserMedia = async ({ video }) => {
                if (!video) return new AudioContext().createMediaStreamDestination().stream;
                const images = data.map(bytes => {
                  const image = new Image();
                  image.src = 'data:image/png;base64,' + bytes;
                  return image;
                });
                await Promise.all(images.map(image => image.decode()));
                const canvas = document.createElement('canvas');
                canvas.width = width; canvas.height = height;
                const context = canvas.getContext('2d');
                setInterval(() => context.drawImage(images[index], 0, 0), 100);
                return canvas.captureStream(10);
              };
            }""",
            {
                "width": WALL_WIDTH_PX,
                "height": WALL_HEIGHT_PX,
                "data": [b64encode(image).decode() for image, _, _ in walls],
            },
        )
        page.get_by_role("button", name="Start sweep").click()
        frames = page.locator("#frames a")
        expect(frames.first).to_be_visible()
        page.evaluate("window.showAdjacentWall()")
        expect(frames).to_have_count(2, timeout=15000)
        original = {}
        for href in frames.evaluate_all(
            "anchors => anchors.map(anchor => anchor.getAttribute('href'))"
        ):
            original["frames/" + href.split("/")[-1]] = (
                self.api.get(href).raise_for_status().content
            )
        page.get_by_role("button", name="End sweep").click()
        page.get_by_role("link", name="Measure room walls").click(timeout=25000)
        canvas = page.locator("#corners")
        for i, (_, reference, boundary) in enumerate(walls):
            if i == 1:
                expect(page.locator("#room-result")).to_contain_text(
                    "Wall 2 is missing"
                )
                page.get_by_label("Wall to measure").select_option("second")
                page.get_by_role("combobox", name="Saved frame").select_option(index=1)
            expect(canvas).to_be_visible()
            page.get_by_label("Reference width (cm)").fill("110")
            page.get_by_label("Reference height (cm)").fill("80")
            page.get_by_label("The reference face and wall share a plane").check()
            bounds = canvas.bounding_box()
            assert bounds is not None
            for x, y in reference + boundary:
                canvas.click(
                    position={
                        "x": x * bounds["width"] / WALL_WIDTH_PX,
                        "y": y * bounds["height"] / WALL_HEIGHT_PX,
                    }
                )
            page.get_by_role("button", name="Save measurement").click()
            expect(page.locator("#result")).to_contain_text("Saved wall estimate")
        expect(page.locator("#room-result")).to_contain_text(
            "Confirm that the room is rectangular"
        )
        page.get_by_label("The room is rectangular").check()
        page.get_by_label("The measured walls meet at a corner").check()
        page.get_by_role("button", name="Save room confirmations").click()
        expect(page.locator("#room-result")).to_contain_text("Estimated floor area")
        expect(page.locator("#room-result")).to_contain_text("ft²")
        page.reload()
        expect(page.locator("#room-result")).to_contain_text("Gross wall area")
        with page.expect_download() as event:
            page.get_by_role("link", name="Download claim packet").click()
        with ZipFile(event.value.path()) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            room = packet["room"]
            self.assertAlmostEqual(room["floor_area_m2"], 15.12, delta=0.50)
            self.assertAlmostEqual(room["wall_area_m2"], 42.12, delta=1.50)
            self.assertEqual(
                room["geometry_confirmation"],
                {"rectangular_room": True, "adjacent_walls": True},
            )
            for key, frame in zip(
                ("wall_measurement", "adjacent_wall_measurement"),
                packet["frames"],
                strict=True,
            ):
                ref = frame["frame_ref"]
                self.assertEqual(room[key]["frame_ref"], ref)
                self.assertEqual(original[ref], archive.read(ref))
                self.assertEqual(sha256(original[ref]).hexdigest(), frame["sha256"])
                self.assertIn(f'href="{ref}"', archive.read("report.html").decode())
            print(
                f"Synthetic room browser estimate {room['length_m']} x {room['width_m']} x {room['height_m']} m. Floor {room['floor_area_m2']} m2. Gross walls {room['wall_area_m2']} m2.",
                flush=True,
            )

    def test_end_sweep_shelving_coverage_and_missing_scale_zip(self):
        image, reference, boundary, shelves, footprints = shelving_fixture()
        page = self.page
        page.set_viewport_size({"width": 900, "height": 920})
        page.evaluate(
            """(data) => {
          navigator.mediaDevices.getUserMedia = async ({ video }) => {
            if (!video) return new AudioContext().createMediaStreamDestination().stream;
            const image = new Image();
            image.src = 'data:image/png;base64,' + data;
            await image.decode();
            const canvas = document.createElement('canvas');
            canvas.width = image.width; canvas.height = image.height;
            const context = canvas.getContext('2d');
            setInterval(() => context.drawImage(image, 0, 0), 100);
            return canvas.captureStream(10);
          };
        }""",
            b64encode(image).decode(),
        )
        page.get_by_role("button", name="Start sweep").click()
        evidence = page.locator("#frames a").first
        expect(evidence).to_be_visible()
        href = evidence.get_attribute("href")
        assert href is not None
        base = href.split("/frames/")[0]
        original = self.api.get(href).raise_for_status().content
        page.get_by_role("button", name="End sweep").click()
        link = page.get_by_role("link", name="Measure shelving")
        expect(link).to_be_visible(timeout=25000)
        (frame,) = self.api.get(base + "/packet").raise_for_status().json()["frames"]
        self.api.post(
            base + "/wall-measurement",
            json={
                "frame_id": frame["id"],
                "wall_corners_px": boundary,
                "reference": {
                    "width_cm": 110,
                    "height_cm": 80,
                    "corners_px": reference,
                    "same_plane_confirmed": True,
                },
            },
        ).raise_for_status()
        link.click()
        canvas = page.locator("#corners")
        expect(canvas).to_be_visible()

        def mark(pairs):
            bounds = canvas.bounding_box()
            assert bounds is not None
            for start, end in pairs:
                for x, y in (start, end):
                    canvas.click(
                        position={
                            "x": x * bounds["width"] / WALL_WIDTH_PX,
                            "y": y * bounds["height"] / WALL_HEIGHT_PX,
                        }
                    )

        page.get_by_role("checkbox").check()
        mark([*shelves, shelves[0][::-1]])
        page.get_by_role("combobox", name="Mark").select_option("footprint")
        mark(footprints)
        page.get_by_role("button", name="Save shelving").click()
        expect(page.get_by_role("status")).to_contain_text("m² of shelved wall area")
        with page.expect_download() as event:
            page.get_by_role("link", name="Download claim packet").click()
        with ZipFile(event.value.path()) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            (measurement,) = packet["room"]["shelving_measurements"]
            self.assertAlmostEqual(packet["totals"]["shelf_run_m"], 3.5, delta=0.09)
            self.assertAlmostEqual(
                packet["room"]["shelved_wall_area_m2"], 5, delta=0.20
            )
            self.assertEqual(
                measurement["measured_shelves"][-1]["duplicate_of"],
                measurement["shelves"][0]["id"],
            )
            self.assertEqual(archive.read(measurement["frame_ref"]), original)
            self.assertIn(
                "Open shelving measurement frame", archive.read("report.html").decode()
            )
            print(
                f"Synthetic browser shelf run {measurement['shelf_run_m']} m. Footprint union {measurement['covered_area_m2']} m2.",
                flush=True,
            )

        page.get_by_role("combobox", name="Wall", exact=True).select_option("second")
        expect(page.locator("#calibration")).to_contain_text(
            "no usable wall calibration"
        )
        expect(canvas).to_be_visible()
        page.get_by_role("checkbox").check()
        mark(footprints[:1])
        page.get_by_role("button", name="Save shelving").click()
        expect(page.get_by_role("status")).to_contain_text(
            "A usable wall calibration is required"
        )
        with page.expect_download() as event:
            page.get_by_role("link", name="Download claim packet").click()
        with ZipFile(event.value.path()) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            self.assertIsNone(packet["totals"]["shelf_run_m"])
            self.assertIsNone(packet["room"]["shelved_wall_area_m2"])
            self.assertTrue(
                any(
                    "usable wall calibration" in row["reason"]
                    for row in packet["review_queue"]
                )
            )

    def test_provisional_boxes_appear_during_active_capture(self):
        page = self.page

        def result(route):
            response = route.fetch()
            data = response.json()
            data["books"] = [{"bbox_xyxy": [5, 5, 45, 120]}]
            route.fulfill(response=response, json=data)

        waiting: list[Route] = []
        reading: list[Route] = []
        pricing: list[Route] = []
        page.route("**/analysis/*", lambda route: waiting.append(route))
        page.route("**/identify", lambda route: reading.append(route))
        page.route("**/price", lambda route: pricing.append(route))
        page.get_by_role("button", name="Start sweep").click()
        expect(page.locator("#frames a")).to_have_count(2, timeout=15000)
        result(waiting[0])
        expect(page.locator("#analysis-result")).to_contain_text(
            "books in this frame: 1"
        )
        expect(page.locator("#analysis-result canvas")).to_be_visible()
        expect(page.locator("#capture")).to_have_text("Sweep in progress.")
        link = page.locator("#analysis-result a").get_attribute("href")
        assert link
        self.assertEqual(self.api.get(link).status_code, 200)
        self.assertEqual(
            self.api.get(link.split("/frames/")[0] + "/packet").json()["books"], []
        )
        page.get_by_role("button", name="End sweep").click()
        expect(page.locator("#capture")).to_have_text("Reconciling saved frames…")
        expect(page.get_by_role("link", name="Download claim packet")).to_be_hidden()
        waiting[1].continue_()
        expect(page.locator("#capture")).to_have_text("Reading saved book spines…")
        expect(page.get_by_role("link", name="Download claim packet")).to_be_hidden()
        reading[0].continue_()
        expect(page.locator("#capture")).to_have_text("Checking book prices…")
        expect(page.get_by_role("link", name="Download claim packet")).to_be_hidden()
        pricing[0].continue_()
        expect(page.locator("#capture")).to_have_text("Sweep ended.")
        download = page.get_by_role("link", name="Download claim packet")
        with page.expect_download() as event:
            download.click()
        with ZipFile(event.value.path()) as archive:
            exported = json.loads(archive.read("claim_packet.json"))
            self.assertEqual(exported["totals"]["book_count"], 0)
            self.assertEqual(len(exported["frames"]), 2)
            self.assertTrue(
                all(f["frame_ref"] in archive.namelist() for f in exported["frames"])
            )

    def test_microphone_stream_and_queued_playback_interruption(self):
        page = self.page
        page.evaluate("""() => {
          window.startedAudio = 0; window.stoppedAudio = 0;
          navigator.mediaDevices.getUserMedia = async constraints => {
            if (!constraints.video) {
              const source = window.fixtureMicrophone = new AudioContext();
              await source.resume();
              const destination = source.createMediaStreamDestination();
              const tone = source.createOscillator();
              tone.connect(destination);
              tone.start();
              return destination.stream;
            }
            const canvas = document.createElement('canvas');
            canvas.width = 320; canvas.height = 240;
            const context = canvas.getContext('2d');
            setInterval(() => context.fillRect(0, 0, canvas.width, canvas.height), 100);
            return canvas.captureStream(10);
          };
          for (const [method, counter] of [['start', 'startedAudio'], ['stop', 'stoppedAudio']]) {
            const original = AudioBufferSourceNode.prototype[method];
            AudioBufferSourceNode.prototype[method] = function(...args) {
              window[counter]++;
              return original.apply(this, args);
            };
          }
        }""")
        sockets = []
        microphone = []

        def mock_voice(socket):
            sockets.append(socket)

            def receive(data):
                if data == "start":
                    socket.send('{"type":"ready"}')
                    for _ in range(2):
                        socket.send(bytes(48000))
                elif isinstance(data, bytes):
                    microphone.append(data)

            socket.on_message(receive)
            socket.send('{"type":"available"}')

        page.route_web_socket("**/voice", mock_voice)
        page.get_by_role("button", name="Start sweep").click()
        expect(page.locator("#voice-status")).to_contain_text(
            "Voice connected", timeout=15000
        )
        page.wait_for_function("startedAudio === 2")
        for _ in range(120):
            if any(len(chunk) == 1024 for chunk in microphone):
                break
            page.wait_for_timeout(50)
        self.assertTrue(any(len(chunk) == 1024 for chunk in microphone))
        sockets[0].send('{"type":"interrupted"}')
        page.wait_for_function("stoppedAudio === 2")
        # Leave audio queued through the frame check and the click on End sweep.
        sockets[0].send(bytes(480000))
        page.wait_for_function("startedAudio === 3")
        expect(page.locator("#frames a")).to_have_count(1)
        page.get_by_role("button", name="End sweep").click()
        expect(page.locator("#capture")).to_have_text("Sweep ended.")
        self.assertTrue(any(len(chunk) == 1024 for chunk in microphone))
        self.assertEqual(page.evaluate("stoppedAudio"), 3)
