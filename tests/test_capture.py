import asyncio
import os
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from google.genai import types
from test_evidence import CAPTURED, SWEEP, fixture_image

from claim_agent.api import create_app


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
        with patch("claim_agent.detection.detect_books", return_value=boxes) as detect:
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
                "claim_agent.detection.detect_books",
                side_effect=RuntimeError("fixture failure"),
            ),
            self.assertLogs("claim_agent.detection", level="ERROR"),
        ):
            self.assertEqual(self.client.post(url).status_code, 503)
        self.assertEqual(
            self.client.get(self.base + "/" + frame["frame_ref"]).status_code, 200
        )
        with patch("claim_agent.detection.detect_books", return_value=[]):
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
