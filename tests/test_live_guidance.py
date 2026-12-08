"""Normal browser capture and app WebSocket with synthetic camera and provider audio."""

import asyncio
import json
import os
import unittest
from base64 import b64encode
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from google.genai import types
from PIL import Image, ImageDraw, ImageFilter
from playwright.sync_api import expect, sync_playwright
from test_evidence import SWEEP, live_server

from claim_agent.api import create_app
from claim_agent.detection import frame_quality
from claim_agent.models import CaptureEnd, Frame, SweepInput
from claim_agent.reconciliation import reconcile_sweep
from claim_agent.storage import Storage
from claim_agent.voice import VoiceGuide, open_session

BOXES = [
    [42, 70, 90, 178],
    [50, 186, 94, 293],
    [167, 70, 217, 178],
    [270, 70, 320, 178],
    [374, 70, 428, 178],
]
GUIDANCE_PCM = b"\xe8\x03\x18\xfc" * 2400


def desk_views():
    rng = Random(62)
    scene = Image.new("L", (480, 320))
    scene.putdata(
        [
            rng.randrange(34, 164)
            if index < scene.width * 160
            else rng.randrange(93, 236)
            for index in range(scene.width * scene.height)
        ]
    )
    draw = ImageDraw.Draw(scene)
    for i, box in enumerate(BOXES, 1):
        draw.rectangle(box, fill=35 + 30 * i, outline=5, width=4)
        for y in range(box[1] + 10, box[3] - 5, 7):
            draw.line((box[0] + 8, y, box[2] - 8, y), fill=235, width=2)
    draw.text((14, 14), "SYNTHETIC FIVE-BOOK DESK", fill=240, font_size=18)
    images = []
    for view in (scene.filter(ImageFilter.GaussianBlur(5)), scene):
        with BytesIO() as buffer:
            view.save(buffer, "PNG")
            images.append(buffer.getvalue())
    return images


class FixtureVoice:
    def __init__(self):
        self.messages: asyncio.Queue[types.LiveServerMessage] = asyncio.Queue()

    async def send_realtime_input(self, *, text=None, audio=None):
        if text:
            self.emit(
                model_turn=types.Content(
                    parts=[
                        types.Part.from_bytes(
                            data=GUIDANCE_PCM, mime_type="audio/pcm;rate=24000"
                        )
                    ]
                )
            )
            return
        scripted = {
            b"\x65\x00": ("Exclude the book on the left.", True),
            b"\x66\x00": ("Exclude book number two.", None),
            b"\x67\x00": ("Confirm exclusion", False),
            b"\x68\x00": ("Confirm exclusion.", None),
        }.get(audio.data)
        if scripted:
            self.emit(
                input_transcription=types.Transcription(
                    text=scripted[0], finished=scripted[1]
                )
            )
            # Completion of the model's turn is independent of transcription.
            self.emit(turn_complete=True)

    def emit(self, **values):
        self.messages.put_nowait(
            types.LiveServerMessage(server_content=types.LiveServerContent(**values))
        )

    async def receive(self):
        yield await self.messages.get()


def fixture_app():
    @asynccontextmanager
    async def session(_key):
        yield FixtureVoice()

    def detect(data):
        boxes = (
            []
            if frame_quality(data)["blurred"]
            else [
                {"bbox_xyxy": box, "confidence": 0.9, "status": "unidentified"}
                for box in BOXES
            ]
        )
        return boxes, []

    os.environ["GOOGLE_API_KEY"] = "fixture"
    patch("claim_agent.voice.open_session", session).start()
    patch("claim_agent.detection.detect_frame", side_effect=detect).start()
    patch("claim_agent.vision.vision_enabled", return_value=False).start()
    return create_app()


class LiveGuidanceTest(unittest.TestCase):
    def test_blur_recapture_and_confirmed_correction_through_browser_zip(self):
        blurred, sharp = desk_views()
        self.assertTrue(frame_quality(blurred)["blurred"])
        self.assertFalse(frame_quality(sharp)["blurred"])
        with (
            TemporaryDirectory() as root,
            patch.dict(os.environ, GOOGLE_API_KEY="", GEMINI_API_KEY=""),
            live_server(
                Path(root), factory="test_live_guidance:fixture_app", app_dir="tests"
            ) as api,
            sync_playwright() as pw,
        ):
            browser = pw.chromium.launch(
                channel="chrome",
                args=[
                    "--use-fake-device-for-media-stream",
                    "--use-fake-ui-for-media-stream",
                ],
            )
            page = browser.new_page()
            page.route(
                "**/api/sweeps",
                lambda route: route.continue_(
                    post_data=json.dumps(
                        {**route.request.post_data_json, "data_kind": "fixture"}
                    )
                ),
            )
            page.goto(str(api.base_url))
            page.evaluate(
                """async (views) => {
              window.pcmPlayed = 0;
              const play = AudioBufferSourceNode.prototype.start;
              AudioBufferSourceNode.prototype.start = function (...args) {
                const samples = this.buffer?.getChannelData(0);
                if (samples?.some(sample => sample !== 0)) window.pcmPlayed++;
                return play.apply(this, args);
              };
              const NativeSocket = window.WebSocket;
              window.WebSocket = class extends NativeSocket {
                constructor(...args) {
                  super(...args);
                  if (String(args[0]).endsWith('/voice')) window.fixtureSocket = this;
                }
              };
              const images = await Promise.all(views.map(async bytes => {
                const image = new Image();
                image.src = 'data:image/png;base64,' + bytes;
                await image.decode();
                return image;
              }));
              const realMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
              navigator.mediaDevices.getUserMedia = async constraints => {
                if (!constraints.video) return realMedia(constraints);
                const canvas = document.createElement('canvas');
                canvas.width = 480; canvas.height = 320;
                const context = canvas.getContext('2d');
                setInterval(() => context.drawImage(images[window.showSharp ? 1 : 0], 0, 0), 100);
                return canvas.captureStream(10);
              };
            }""",
                [b64encode(image).decode() for image in (blurred, sharp)],
            )
            page.get_by_role("button", name="Start sweep").click()
            expect(page.locator("#voice-status")).to_contain_text("Voice connected")
            expect(page.locator("#recapture-status")).to_contain_text(
                "Hold the camera steady"
            )
            page.wait_for_function(
                "window.pcmPlayed >= 2"
            )  # Greeting plus blur guidance PCM.
            page.evaluate("window.showSharp = true")
            expect(page.locator("#recapture-status")).to_have_text(
                "Recapture saved and analyzed.", timeout=7300
            )
            expect(page.locator("#analysis-result")).to_contain_text(
                "books in this frame: 5"
            )
            expect(page.locator("#capture")).to_have_text("Sweep in progress.")
            links = page.locator("#frames a")
            expect(links).to_have_count(2)
            first_url = links.nth(1).get_attribute("href")
            follow_url = links.first.get_attribute("href")
            assert first_url and follow_url
            base = follow_url.split("/frames/")[0]
            first_frame = first_url.split("/")[-1].split(".")[0]
            next_frame = follow_url.split("/")[-1].split(".")[0]
            first = api.post(f"{base}/analysis/{first_frame}").raise_for_status().json()
            follow = api.post(f"{base}/analysis/{next_frame}").raise_for_status().json()
            self.assertTrue(first["quality"]["blurred"])
            self.assertFalse(follow["quality"]["blurred"])
            self.assertEqual(len(follow["books"]), 5)

            def say(tag):
                page.evaluate(
                    "tag => window.fixtureSocket.send(new Uint8Array([tag, 0]))", tag
                )

            say(101)
            expect(page.locator("#correction-status")).to_contain_text(
                "Which book should I exclude?"
            )
            page.wait_for_function("window.pcmPlayed >= 3")
            say(102)
            expect(page.locator("#correction-status")).to_contain_text(
                "Exclude book number 2"
            )
            say(103)
            # The model turn ending cannot by itself commit its unfinished transcript.
            self.assertEqual(
                api.get(base + "/packet").json().get("book_exclusions", []), []
            )
            expect(page.locator("#analysis-result")).to_contain_text(
                "books in this frame: 5"
            )
            say(104)
            expect(page.locator("#correction-status")).to_contain_text(
                "Exclusion confirmed"
            )
            page.wait_for_function("window.pcmPlayed >= 5")
            expect(page.locator("#analysis-result")).to_contain_text(
                "books in this frame: 4"
            )
            expect(links).to_have_count(3, timeout=11500)
            fresh = links.first.get_attribute("href")
            assert fresh is not None
            next_evidence = page.locator("#analysis-result a")
            expect(next_evidence).to_have_attribute("href", fresh)
            expect(page.locator("#analysis-result")).to_contain_text(
                "books in this frame: 4"
            )
            page.get_by_role("button", name="End sweep").click()
            expect(page.locator("#final-summary")).to_contain_text(
                "Books: 4 physical, 0 identified, 4 unidentified.", timeout=30000
            )
            page.wait_for_function("window.pcmPlayed >= 6")
            with page.expect_download() as downloaded:
                page.get_by_role("link", name="Download claim packet").click(
                    timeout=30000
                )
            with ZipFile(downloaded.value.path()) as archive:
                packet = json.loads(archive.read("claim_packet.json"))
                self.assertEqual(packet["totals"]["book_count"], 4)
                self.assertEqual(packet["totals"]["books_unidentified"], 4)
                self.assertEqual(packet["totals"]["books_replacement_cost"], 0)
                self.assertEqual(packet["totals"]["books_used_value"], 0)
                (exclusion,) = packet["book_exclusions"]
                self.assertEqual(exclusion["frame_id"], next_frame)
                self.assertEqual(exclusion["bbox_xyxy"], BOXES[1])
                self.assertEqual(
                    archive.read(exclusion["frame_ref"]),
                    api.get(follow_url).raise_for_status().content,
                )
                self.assertTrue(
                    any(
                        review["ref_id"] == exclusion["id"]
                        and "Book excluded" in review["reason"]
                        for review in packet["review_queue"]
                    )
                )
            browser.close()


class _FakeSocket:
    def __init__(self):
        self.sent_json = []

    async def send_json(self, data):
        self.sent_json.append(data)


class _DummySession:
    pass


class LiveObservationToolTest(unittest.TestCase):
    def test_open_session_declares_non_blocking_record_observation(self):
        captured = {}

        class _FakeAio:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            @property
            def live(self):
                return self

            @asynccontextmanager
            async def connect(self, *, model, config):
                captured["model"] = model
                captured["config"] = config
                yield _DummySession()

        class _FakeClient:
            def __init__(self):
                self.aio = _FakeAio()

        async def _probe():
            with patch("claim_agent.voice.genai.Client", return_value=_FakeClient()):
                async with open_session("fake-key"):
                    pass

        asyncio.run(_probe())
        decls = captured["config"].tools[0].function_declarations
        self.assertEqual(len(decls), 1)
        self.assertEqual(decls[0].name, "record_observation")
        self.assertEqual(decls[0].behavior, types.Behavior.NON_BLOCKING)

    def test_record_observation_validates_frame_id_persists_and_reconciles(self):
        _, sharp = desk_views()
        with TemporaryDirectory() as tmp:
            store = Storage(Path(tmp))
            sweep = store.create_sweep(SweepInput(**SWEEP))
            f1_id = uuid4()
            f2_id = uuid4()
            import hashlib

            sha = hashlib.sha256(sharp).hexdigest()
            f1 = store.save_frame(
                sweep.id,
                Frame(
                    id=f1_id,
                    frame_ref=f"frames/{f1_id}.jpg",
                    captured_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
                    media_type="image/jpeg",
                    width_px=480,
                    height_px=320,
                    sha256=sha,
                ),
                sharp,
            )
            f2 = store.save_frame(
                sweep.id,
                Frame(
                    id=f2_id,
                    frame_ref=f"frames/{f2_id}.jpg",
                    captured_at=datetime(2026, 1, 1, 12, 1, tzinfo=UTC),
                    media_type="image/jpeg",
                    width_px=480,
                    height_px=320,
                    sha256=sha,
                ),
                sharp,
            )
            with store.connection(write=True) as db:
                db.execute(
                    "INSERT INTO frame_analysis (frame_id, result) VALUES (?, ?)",
                    (
                        str(f1.id),
                        json.dumps(
                            {
                                "frame": f1.model_dump(mode="json"),
                                "quality": frame_quality(sharp),
                                "books": [
                                    {
                                        "bbox_xyxy": BOXES[0],
                                        "confidence": 0.9,
                                        "status": "unidentified",
                                    }
                                ],
                                "items": [],
                                "processing_ms": 1.0,
                            }
                        ),
                    ),
                )
                db.execute(
                    "INSERT INTO frame_analysis (frame_id, result) VALUES (?, ?)",
                    (
                        str(f2.id),
                        json.dumps(
                            {
                                "frame": f2.model_dump(mode="json"),
                                "quality": frame_quality(sharp),
                                "books": [],
                                "items": [],
                                "processing_ms": 1.0,
                            }
                        ),
                    ),
                )

            guide = VoiceGuide(_FakeSocket(), _DummySession(), store, sweep.id)
            guide.view = guide.saved_view(f2.id)
            ctx_text = guide._frame_context_text(guide.view)
            self.assertIn(f"saved_frame_id={f2.id}", ctx_text)

            async def _exercise():
                bad = await guide.handle_tool_call(
                    types.FunctionCall(
                        id="c-bad",
                        name="record_observation",
                        args={
                            "frame_id": str(uuid4()),
                            "title": "Invented Frame Book",
                        },
                    )
                )
                self.assertFalse(bad.response["accepted"])

                ok_box = await guide.handle_tool_call(
                    types.FunctionCall(
                        id="c-f1",
                        name="record_observation",
                        args={
                            "frame_id": str(f1.id),
                            "title": "Influence",
                            "author": "Robert Cialdini",
                            "verbatim_text": "INFLUENCE ROBERT CIALDINI",
                            "bbox_2d": [219, 88, 556, 188],
                        },
                    )
                )
                self.assertTrue(ok_box.response["accepted"])
                self.assertEqual(
                    ok_box.scheduling, types.FunctionResponseScheduling.SILENT
                )

                ok_nobox = await guide.handle_tool_call(
                    types.FunctionCall(
                        id="c-f2",
                        name="record_observation",
                        args={
                            "frame_id": str(f2.id),
                            "title": "The Secret",
                            "verbatim_text": "THE SECRET",
                            "uncertainty": "Edge cropped",
                        },
                    )
                )
                self.assertTrue(ok_nobox.response["accepted"])

            asyncio.run(_exercise())

            store.complete_capture(
                sweep.id,
                CaptureEnd(
                    ended_at=datetime(2026, 1, 1, 12, 2, tzinfo=UTC), duration_s=5.0
                ),
            )
            with patch("claim_agent.vision.vision_enabled", return_value=False):
                rec = reconcile_sweep(store, sweep.id)
            pkt = store.packet(sweep.id)
            self.assertEqual(len(pkt.live_observations), 2)
            self.assertEqual(len(rec.books), 1)
            self.assertEqual(rec.books[0].title, "Influence")
            self.assertEqual(rec.books[0].frame_ref, f1.frame_ref)
            self.assertEqual(rec.books[0].observations[0].bbox_xyxy, tuple(BOXES[0]))
            self.assertTrue(
                any(
                    "without a localized bounding box" in r.reason
                    and r.frame_ref == f2.frame_ref
                    for r in pkt.review_queue
                )
            )
