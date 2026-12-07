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

    def test_end_sweep_wall_calibration_and_zip(self):
        image, reference, boundary = angled_wall_fixture()
        page = self.page
        page.set_viewport_size({"width": 900, "height": 920})
        page.evaluate(
            """({width, height, data}) => {
              navigator.mediaDevices.getUserMedia = async ({ video }) => {
                if (!video) return new AudioContext().createMediaStreamDestination().stream;
                const image = new Image();
                image.src = 'data:image/png;base64,' + data;
                await image.decode();
                const canvas = document.createElement('canvas');
                canvas.width = width; canvas.height = height;
                const context = canvas.getContext('2d');
                setInterval(() => context.drawImage(image, 0, 0), 100);
                return canvas.captureStream(10);
              };
            }""",
            {
                "width": WALL_WIDTH_PX,
                "height": WALL_HEIGHT_PX,
                "data": b64encode(image).decode(),
            },
        )
        page.get_by_role("button", name="Start sweep").click()
        evidence = page.locator("#frames a").first
        expect(evidence).to_be_visible()
        href = evidence.get_attribute("href")
        assert href is not None
        response = self.api.get(href).raise_for_status()
        page.get_by_role("button", name="End sweep").click()
        page.get_by_role("link", name="Measure one wall").click(timeout=25000)
        canvas = page.locator("#corners")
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
        expect(page.get_by_role("status")).to_contain_text("Saved wall estimate")
        page.reload()
        expect(page.get_by_role("status")).to_contain_text("Saved wall estimate")
        with page.expect_download() as event:
            page.get_by_role("link", name="Download claim packet").click()
        with ZipFile(event.value.path()) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            wall = packet["room"]["wall_measurement"]
            self.assertAlmostEqual(wall["width_m"], 4.2, delta=0.15)
            self.assertAlmostEqual(wall["height_m"], 2.7, delta=0.10)
            self.assertAlmostEqual(wall["area_m2"], 11.34, delta=0.50)
            self.assertIsNone(packet["room"]["floor_area_m2"])
            self.assertIsNone(packet["room"]["wall_area_m2"])
            (frame,) = packet["frames"]
            self.assertEqual(wall["frame_ref"], frame["frame_ref"])
            self.assertEqual(response.content, archive.read(wall["frame_ref"]))
            self.assertEqual(sha256(response.content).hexdigest(), frame["sha256"])
            self.assertIn(
                "Open wall measurement frame", archive.read("report.html").decode()
            )
            print(
                f"Synthetic wall browser estimate {wall['width_m']} m × {wall['height_m']} m, {wall['area_m2']} m²",
                flush=True,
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
        expect(page.locator("#voice-status")).to_contain_text("Voice connected")
        page.wait_for_function("startedAudio === 2")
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
