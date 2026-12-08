import asyncio
import os
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from google.genai import types
from google.genai.live import AsyncLive
from test_evidence import CAPTURED, SWEEP, fixture_image
from websockets.client import ClientProtocol
from websockets.uri import parse_uri

from claim_agent.api import create_app


def rejected_handshake():
    protocol = ClientProtocol(parse_uri("wss://example.invalid/live?key=private-key"))
    protocol.receive_data(
        b"HTTP/1.0 400 private-reason\r\nX-Fixture: private-header\r\n\r\nprivate-body"
    )
    assert protocol.handshake_exc is not None
    return protocol.handshake_exc


class SimulatedSession:
    def __init__(self):
        self.messages: asyncio.Queue[types.LiveServerMessage] = asyncio.Queue()
        self.inputs = []

    async def send_realtime_input(self, *, text=None, audio=None):
        self.inputs.append(text or audio.data)
        events = [(False, b"hi")] if text else [(True, b"xx"), (False, b"ok")]
        for interrupted, data in events:
            await self.messages.put(
                types.LiveServerMessage(
                    server_content=types.LiveServerContent(
                        interrupted=interrupted,
                        model_turn=types.Content(
                            parts=[
                                types.Part.from_bytes(
                                    data=data, mime_type="audio/pcm;rate=24000"
                                )
                            ]
                        ),
                    )
                )
            )

    async def receive(self):
        yield await self.messages.get()


class CaptureApiTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.client = TestClient(create_app(self.root))
        self.addCleanup(self.client.close)
        self.base = (
            "/api/sweeps/" + self.client.post("/api/sweeps", json=SWEEP).json()["id"]
        )
        self.headers = {"origin": "http://testserver"}

    def analysis_url(self):
        frame = self.client.post(
            self.base + "/frames",
            data={"captured_at": CAPTURED},
            files={"image": ("fixture.png", fixture_image(), "image/png")},
        ).json()
        return self.base + "/analysis/" + frame["id"], frame

    def test_repeated_analysis_reuses_provisional_result_after_restart(self):
        url, frame = self.analysis_url()
        boxes = [
            {
                "bbox_xyxy": [10, 10, 60, 200],
                "status": "unidentified",
                "confidence": 0.8,
            }
        ]
        with patch(
            "claim_agent.detection.detect_frame", return_value=(boxes, [])
        ) as detect:
            result = self.client.post(url).raise_for_status().json()
            with TestClient(create_app(self.root)) as restarted:
                self.assertEqual(restarted.post(url).json(), result)
            detect.assert_called_once()
        self.assertTrue(result["provisional"])
        self.assertEqual(result["frame"], frame)
        self.assertEqual(result["books"], boxes)
        self.assertEqual(self.client.get(self.base + "/packet").json()["books"], [])

    def test_detector_failure_preserves_frame_and_allows_retry(self):
        url, frame = self.analysis_url()
        with (
            patch(
                "claim_agent.detection.detect_frame",
                side_effect=RuntimeError("fixture failure"),
            ),
            self.assertLogs("claim_agent.detection", level="ERROR"),
        ):
            self.assertEqual(self.client.post(url).status_code, 503)
        self.assertEqual(
            self.client.get(self.base + "/" + frame["frame_ref"]).status_code, 200
        )
        with patch("claim_agent.detection.detect_frame", return_value=([], [])):
            self.assertEqual(
                self.client.post(url).raise_for_status().json()["books"], []
            )

    def test_end_persists_and_retried_upload_still_resolves(self):
        file = {"image": ("synthetic.png", fixture_image(), "image/png")}
        frame = self.client.post(
            self.base + "/frames", data={"captured_at": CAPTURED}, files=file
        ).json()
        end = {"ended_at": CAPTURED, "duration_s": 5.2}
        first = (
            self.client.post(self.base + "/complete", json=end)
            .raise_for_status()
            .json()
        )
        with TestClient(create_app(self.root)) as restarted:
            self.assertEqual(
                restarted.post(
                    self.base + "/complete", json={**end, "duration_s": 9}
                ).json(),
                first,
            )
            packet = restarted.get(self.base + "/packet").json()
            self.assertEqual(packet["sweep"]["duration_s"], 5.2)
            self.assertEqual(packet["totals"]["book_count"], 0)
            self.assertEqual(
                restarted.post(
                    self.base + "/frames", data={"captured_at": CAPTURED}, files=file
                ).status_code,
                409,
            )
            retry = restarted.post(
                self.base + "/frames",
                data={"captured_at": CAPTURED, "frame_id": frame["id"]},
                files=file,
            )
            self.assertEqual(retry.json(), frame)

    def test_missing_key_is_reported_without_opening_provider(self):
        with (
            patch.dict(os.environ, GOOGLE_API_KEY="", GEMINI_API_KEY=""),
            patch("claim_agent.voice.open_session") as provider,
        ):
            with self.client.websocket_connect(
                self.base + "/voice", headers=self.headers
            ) as ws:
                self.assertIn("GOOGLE_API_KEY", ws.receive_json()["message"])
            provider.assert_not_called()

    def test_voice_retries_one_rejected_handshake_then_greets(self):
        session = SimulatedSession()
        attempts = 0

        @asynccontextmanager
        async def connect(**kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise rejected_handshake()
            yield session

        with (
            patch.dict(os.environ, GOOGLE_API_KEY="private-key"),
            patch.object(AsyncLive, "connect", side_effect=connect) as provider,
            self.assertLogs("claim_agent.voice", level="WARNING") as logs,
            self.client.websocket_connect(
                self.base + "/voice", headers=self.headers
            ) as ws,
        ):
            self.assertEqual(ws.receive_json()["type"], "available")
            ws.send_text("start")
            self.assertEqual(ws.receive_json()["type"], "ready")
            self.assertEqual(ws.receive_bytes(), b"hi")
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(len(session.inputs), 1)
        self.assertIn("Retrying Gemini Live handshake", logs.output[0])
        self.assertNotIn("private-", logs.output[0])

    def test_two_rejected_handshakes_leave_frame_capture_available(self):
        @asynccontextmanager
        async def connect(**kwargs):
            raise rejected_handshake()
            yield  # pragma: no cover

        with (
            patch.dict(os.environ, GOOGLE_API_KEY="private-key"),
            patch.object(AsyncLive, "connect", side_effect=connect) as provider,
            self.assertLogs("claim_agent.voice", level="WARNING") as logs,
            self.client.websocket_connect(
                self.base + "/voice", headers=self.headers
            ) as ws,
        ):
            self.assertEqual(ws.receive_json()["type"], "available")
            ws.send_text("start")
            self.assertEqual(ws.receive_json()["type"], "error")
        self.assertEqual(provider.call_count, 2)
        failure_log = logs.output[-1]
        self.assertIn("InvalidMessage, cause=ValueError", failure_log)
        self.assertIn("parser=websockets/http11.py:250", failure_log)
        self.assertIn("reason=status line protocol is not HTTP/1.1", failure_log)
        self.assertIn("rejected_protocol=HTTP/1.0, rejected_status=400", failure_log)
        self.assertNotRegex(
            "\n".join(logs.output), r"private-|X-Fixture|example\.invalid"
        )
        image = fixture_image()
        frame = (
            self.client.post(
                self.base + "/frames",
                data={"captured_at": CAPTURED},
                files={"image": ("fixture.png", image, "image/png")},
            )
            .raise_for_status()
            .json()
        )
        self.assertEqual(
            self.client.get(self.base + "/" + frame["frame_ref"]).content, image
        )

    def test_bidirectional_audio_and_interrupted_payload(self):
        session = SimulatedSession()

        @asynccontextmanager
        async def connect(key):
            self.assertEqual(key, "fixture-key")
            yield session

        with (
            patch.dict(os.environ, GOOGLE_API_KEY="fixture-key"),
            patch("claim_agent.voice.open_session", connect),
            self.client.websocket_connect(
                self.base + "/voice", headers=self.headers
            ) as ws,
        ):
            self.assertEqual(ws.receive_json(), {"type": "available"})
            ws.send_text("start")
            self.assertEqual(ws.receive_json(), {"type": "ready"})
            self.assertEqual(ws.receive_bytes(), b"hi")
            ws.send_bytes(b"\x12\x34")
            self.assertEqual(ws.receive_json(), {"type": "interrupted"})
            self.assertEqual(ws.receive_bytes(), b"ok")
        self.assertIn("Greet", session.inputs[0])
        self.assertIn("INR", session.inputs[0])
        self.assertEqual(session.inputs[1:], [b"\x12\x34"])

    def test_final_summary_endpoint_and_spoken_summary_websocket(self):
        frame = self.client.post(
            self.base + "/frames",
            data={"captured_at": CAPTURED},
            files={"image": ("fixture.png", fixture_image(), "image/png")},
        ).json()
        self.client.post(
            self.base + "/books",
            json={
                "frame_ref": frame["frame_ref"],
                "status": "unidentified",
                "review_reason": "Spine illegible.",
            },
        ).raise_for_status()
        summary = (
            self.client.get(self.base + "/summary").raise_for_status().json()["summary"]
        )
        self.assertIn("Claim summary for IN in INR.", summary)
        self.assertIn("Books: 1 physical, 0 identified, 1 unidentified.", summary)
        self.assertIn("1 inventory lines are excluded from financial totals.", summary)
        self.assertIn("Room floor and wall areas are currently unmeasured.", summary)
        self.assertIn("Review queue items: 2.", summary)

        with (
            patch.dict(os.environ, GOOGLE_API_KEY="", GEMINI_API_KEY=""),
            self.client.websocket_connect(
                self.base + "/summary-voice", headers=self.headers
            ) as ws,
        ):
            payload = ws.receive_json()
            self.assertEqual(payload["type"], "unavailable")
            self.assertEqual(payload["summary"], summary)

        session = SimulatedSession()

        @asynccontextmanager
        async def connect(key):
            self.assertEqual(key, "fixture-key")
            yield session

        with (
            patch.dict(os.environ, GOOGLE_API_KEY="fixture-key"),
            patch("claim_agent.voice.open_session", connect),
            self.client.websocket_connect(
                self.base + "/summary-voice", headers=self.headers
            ) as ws,
        ):
            ready = ws.receive_json()
            self.assertEqual(ready["type"], "ready")
            self.assertEqual(ready["summary"], summary)
            self.assertEqual(ws.receive_bytes(), b"hi")
            self.assertEqual(ws.receive_json()["type"], "done")
        self.assertIn(summary, session.inputs[0])

    def test_live_voice_visual_context_and_english_language_config(self):
        captured: dict = {}

        class FakeClientCtx:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            @property
            def aio(self):
                return self

            @property
            def live(self):
                return self

            def connect(self, *, model, config):
                captured["model"] = model
                captured["config"] = config

                class _Conn:
                    async def __aenter__(self):
                        return SimulatedSession()

                    async def __aexit__(self, *args):
                        return False

                return _Conn()

        async def check_open():
            from claim_agent.voice import open_session

            with patch("claim_agent.voice.genai.Client", return_value=FakeClientCtx()):
                async with open_session("fixture-key"):
                    pass

        asyncio.run(check_open())
        cfg = captured["config"]
        self.assertEqual(cfg.speech_config.language_code, "en-US")
        self.assertIn("exclusively in English", cfg.system_instruction)
        self.assertIn("camera frame", cfg.system_instruction)

        class VisualSession(SimulatedSession):
            def __init__(self):
                super().__init__()
                self.client_turns = []

            async def send_client_content(self, *, turns, turn_complete=True):
                self.client_turns.append((turns, turn_complete))

        visual_session = VisualSession()

        @asynccontextmanager
        async def connect_visual(key):
            yield visual_session

        frame = self.client.post(
            self.base + "/frames",
            data={"captured_at": CAPTURED},
            files={"image": ("fixture.png", fixture_image(), "image/png")},
        ).json()
        with patch(
            "claim_agent.detection.detect_frame",
            return_value=(
                [
                    {
                        "bbox_xyxy": (20, 20, 80, 120),
                        "confidence": 0.9,
                        "status": "unidentified",
                    }
                ],
                [],
            ),
        ):
            self.client.post(self.base + "/analysis/" + frame["id"]).raise_for_status()

        with (
            patch.dict(os.environ, GOOGLE_API_KEY="fixture-key"),
            patch("claim_agent.voice.open_session", connect_visual),
            self.client.websocket_connect(
                self.base + "/voice", headers=self.headers
            ) as ws,
        ):
            self.assertEqual(ws.receive_json()["type"], "available")
            ws.send_text("start")
            self.assertEqual(ws.receive_json()["type"], "ready")
            self.assertEqual(ws.receive_bytes(), b"hi")
            ws.send_json({"type": "view", "frame_id": frame["id"], "recapture": False})
            ws.send_bytes(b"\x12\x34")
            self.assertEqual(ws.receive_json()["type"], "interrupted")
            self.assertEqual(ws.receive_bytes(), b"ok")

        self.assertEqual(len(visual_session.client_turns), 1)
        turns, turn_complete = visual_session.client_turns[0]
        self.assertFalse(turn_complete)
        self.assertEqual(turns.parts[0].inline_data.mime_type, "image/jpeg")
        self.assertIn("provisional_books=1", turns.parts[1].text)
