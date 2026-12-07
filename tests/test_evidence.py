"""Synthetic M2 fixtures. Every server uses a fresh temporary storage directory."""

import json
import os
import re
import subprocess
import sys
import time
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from uuid import uuid4
from zipfile import ZipFile

import httpx2
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from claim_agent.api import create_app

CAPTURED = "2026-01-02T12:30:00+05:30"
REASON = "Spine lettering is unreadable; identity, dimensions and prices have no supporting evidence."
SWEEP = {"country": "IN", "currency": "INR", "data_kind": "fixture"}


def fixture_image(fmt: str = "PNG") -> bytes:
    image = Image.new("RGB", (960, 540), "#eee9de")
    draw = ImageDraw.Draw(image)
    draw.text((24, 20), "SYNTHETIC TEST FIXTURE", fill="black", font_size=24)
    draw.rectangle((410, 120, 500, 460), fill="#356766", outline="black", width=3)
    draw.line((180, 461, 780, 461), fill="#705745", width=8)
    out = BytesIO()
    image.save(out, format=fmt)
    return out.getvalue()


@contextmanager
def live_server(
    root: Path,
    port: int = 0,
    *,
    factory: str = "claim_agent.api:create_app",
    app_dir: str = ".",
) -> Iterator[httpx2.Client]:
    log = root / "server.log"
    log.write_text("", encoding="utf-8")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            factory,
            "--factory",
            "--app-dir",
            app_dir,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        env={**os.environ, "LIBRARY_CLAIM_DATA": str(root / "storage")},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    finished = Event()

    def collect_log():
        # Keep the log file handle in the test process. The Windows launcher
        # can outlive its parent, but it only inherits the output pipe.
        assert process.stdout is not None
        with process.stdout:
            for line in process.stdout:
                if finished.is_set():
                    return
                with log.open("a", encoding="utf-8") as output:
                    output.write(line)

    reader = Thread(target=collect_log, daemon=True)
    reader.start()
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            output = (root / "server.log").read_text(encoding="utf-8")
            match = re.search(r"Uvicorn running on (http://127\.0\.0\.1:\d+)", output)
            if match:
                with httpx2.Client(base_url=match[1], trust_env=False) as client:
                    yield client
                return
            if process.poll() is not None:
                raise RuntimeError(output)
            time.sleep(0.1)
        raise TimeoutError("Uvicorn startup timed out")
    finally:
        finished.set()
        if process.poll() is None:
            if sys.platform == "win32":
                # The virtualenv launcher can leave its Python child holding the log.
                subprocess.run(
                    ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True,
                    check=False,
                    timeout=10,
                )
            if process.poll() is None:
                process.terminate()
        process.wait(timeout=10)
        reader.join(timeout=1)


def export_restarted_fixture(root: Path) -> tuple[Path, bytes, dict]:
    """Exercise the same HTTP entry points as a caller, with isolated fixture storage."""
    image = fixture_image()
    with live_server(root) as client:
        sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
        base = "/api/sweeps/" + sweep["id"]
        frame = (
            client.post(
                base + "/frames",
                data={"captured_at": CAPTURED},
                files={"image": ("fixture.png", image, "image/png")},
            )
            .raise_for_status()
            .json()
        )
        empty = client.get(base + "/packet").raise_for_status().json()
        if (
            empty["books"]
            or empty["totals"]["book_count"] != 0
            or empty["review_queue"]
        ):
            raise AssertionError("Uploading a frame alone changed the inventory")
        book = (
            client.post(
                base + "/books",
                json={
                    "status": "unidentified",
                    "frame_ref": frame["frame_ref"],
                    "review_reason": REASON,
                },
            )
            .raise_for_status()
            .json()
        )

    with live_server(root) as client:
        original = client.get(base + "/" + frame["frame_ref"]).raise_for_status()
        if original.content != image or original.headers["content-type"] != "image/png":
            raise AssertionError(
                "Frame retrieval after restart did not preserve the upload"
            )
        packet = client.get(base + "/packet").raise_for_status().json()
        if packet["books"][0]["id"] != book["id"] or packet["frames"] != [frame]:
            raise AssertionError("Record identities changed after restart")
        result = client.get(base + "/export").raise_for_status()
    with ZipFile(BytesIO(result.content)) as archive:
        archive.extractall(root / "extracted")
    moved = root / "moved-fixture"
    (root / "extracted").rename(moved)
    return moved, image, packet


class Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.targets: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if tag == "a" and name == "href" and value is not None:
                self.targets.append(value)


class PersistenceTest(unittest.TestCase):
    def test_real_process_restart_and_portable_export(self) -> None:
        with TemporaryDirectory() as tmp:
            moved, image, before_export = export_restarted_fixture(Path(tmp))
            packet = json.loads((moved / "claim_packet.json").read_bytes())
            self.assertEqual(packet, before_export)
            self.assertEqual(
                set(packet),
                {"sweep", "room", "books", "items", "totals", "review_queue", "frames"},
            )
            self.assertLessEqual(
                {"id", "captured_at", "device", "duration_s", "country", "currency"},
                packet["sweep"].keys(),
            )
            self.assertEqual(
                (
                    packet["sweep"]["country"],
                    packet["sweep"]["currency"],
                    packet["sweep"]["data_kind"],
                ),
                ("IN", "INR", "fixture"),
            )
            self.assertEqual(
                set(packet["room"]),
                {
                    "length_m",
                    "width_m",
                    "height_m",
                    "floor_area_m2",
                    "wall_area_m2",
                    "shelved_wall_area_m2",
                    "scale_method",
                    "confidence",
                },
            )
            self.assertTrue(all(value is None for value in packet["room"].values()))
            self.assertEqual(packet["items"], [])
            (book,) = packet["books"]
            self.assertEqual(book["status"], "unidentified")
            for field in [
                "shelf",
                "position",
                "title",
                "author",
                "publisher",
                "edition",
                "isbn",
                "spine_height_cm",
                "spine_thickness_cm",
                "id_confidence",
            ]:
                self.assertIsNone(book[field])
            for field in ["replacement_cost", "used_value"]:
                self.assertLessEqual(
                    {
                        "amount",
                        "source",
                        "url",
                        "retrieved_at",
                        "condition_assumed",
                        "converted",
                        "currency",
                    },
                    book[field].keys(),
                )
                self.assertTrue(all(value is None for value in book[field].values()))
            self.assertEqual(
                packet["totals"],
                {
                    "book_count": 1,
                    "books_identified": 0,
                    "books_unidentified": 1,
                    "shelf_run_m": None,
                    "books_replacement_cost": 0,
                    "books_used_value": 0,
                    "items_replacement_cost_low": 0,
                    "items_replacement_cost_high": 0,
                    "excluded_from_totals": 1,
                },
            )
            identity_review, measurement_review = packet["review_queue"]
            self.assertEqual(identity_review, {"ref_id": book["id"], "reason": REASON})
            self.assertIn("known-size rectangle", measurement_review["reason"])
            self.assertEqual(measurement_review["frame_ref"], book["frame_ref"])
            (frame,) = packet["frames"]
            self.assertEqual(frame["frame_ref"], book["frame_ref"])
            self.assertEqual(frame["captured_at"], "2026-01-02T07:00:00Z")
            self.assertEqual(frame["sha256"], sha256(image).hexdigest())
            path = moved / book["frame_ref"]
            self.assertEqual(path.read_bytes(), image)
            with Image.open(path) as opened:
                opened.load()
                self.assertEqual(opened.size, (frame["width_px"], frame["height_px"]))
                self.assertEqual(opened.size, (960, 540))
            html = (moved / "report.html").read_text(encoding="utf-8")
            links = Links()
            links.feed(html)
            self.assertCountEqual(
                links.targets,
                [book["frame_ref"], book["frame_ref"], "claim_packet.json"],
            )
            self.assertIn(REASON, html)
            self.assertIn("fixture", html)


class EvidenceValidationTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.client = TestClient(create_app(self.root))
        self.addCleanup(self.client.close)
        self.base = (
            "/api/sweeps/" + self.client.post("/api/sweeps", json=SWEEP).json()["id"]
        )
        self.image = fixture_image("JPEG")
        self.frame_id = str(uuid4())

    def upload(self, data: bytes, timestamp: str = CAPTURED):
        return self.client.post(
            self.base + "/frames",
            files={"image": ("original.jpg", data, "image/jpeg")},
            data={"captured_at": timestamp, "frame_id": self.frame_id},
        )

    def observation(self, ref: str) -> dict[str, str]:
        return {
            "id": str(uuid4()),
            "status": "unidentified",
            "frame_ref": ref,
            "review_reason": REASON,
        }

    def test_missing_and_cross_sweep_frames_cannot_support_a_book(self) -> None:
        ref = self.upload(self.image).raise_for_status().json()["frame_ref"]
        other = (
            "/api/sweeps/"
            + self.client.post(
                "/api/sweeps", json={"country": "US", "currency": "USD"}
            ).json()["id"]
        )
        for target, frame_ref in [(self.base, "frames/missing.png"), (other, ref)]:
            self.assertEqual(
                self.client.post(
                    target + "/books", json=self.observation(frame_ref)
                ).status_code,
                404,
            )
            self.assertEqual(self.client.get(target + "/packet").json()["books"], [])
        self.assertEqual(self.client.get(other + "/" + ref).status_code, 404)
        self.assertEqual(
            self.client.get(other + "/packet").json()["sweep"]["data_kind"], "real"
        )

    def test_same_id_retries_and_conflicts(self) -> None:
        sweep = {**SWEEP, "id": self.base.split("/")[-1]}
        self.client.post("/api/sweeps", json=sweep).raise_for_status()
        self.assertEqual(
            self.client.post(
                "/api/sweeps", json={**sweep, "currency": "USD"}
            ).status_code,
            409,
        )
        frame = self.upload(self.image).raise_for_status().json()
        self.assertEqual(self.upload(self.image).raise_for_status().json(), frame)
        self.assertEqual(
            self.client.get(self.base + "/" + frame["frame_ref"]).content, self.image
        )
        self.assertEqual(self.upload(fixture_image()).status_code, 409)
        book = self.observation(frame["frame_ref"])
        self.client.post(self.base + "/books", json=book).raise_for_status()
        self.assertEqual(self.client.post(self.base + "/books", json=book).json(), book)
        book["review_reason"] = "Different observation"
        self.assertEqual(
            self.client.post(self.base + "/books", json=book).status_code, 409
        )
        self.assertEqual(
            self.client.get(self.base + "/status").json(),
            {"frame_count": 1, "book_count": 1},
        )

    def test_two_explicit_observations_can_share_a_frame(self) -> None:
        ref = self.upload(self.image).raise_for_status().json()["frame_ref"]
        for _ in range(2):
            self.client.post(
                self.base + "/books", json=self.observation(ref)
            ).raise_for_status()
        packet = self.client.get(self.base + "/packet").raise_for_status().json()
        self.assertEqual(packet["totals"]["book_count"], 2)
        self.assertEqual(packet["totals"]["excluded_from_totals"], 2)
        self.assertEqual(len({row["ref_id"] for row in packet["review_queue"]}), 2)

    def test_missing_or_modified_file_blocks_observation_and_export(self) -> None:
        frame = self.upload(self.image).raise_for_status().json()
        ref = frame["frame_ref"]
        book = self.observation(ref)
        self.client.post(self.base + "/books", json=book).raise_for_status()
        path = self.root / self.base.split("/")[-1] / ref
        path.write_bytes(b"changed")
        for missing in [False, True]:
            if missing:
                path.unlink()
            self.assertEqual(
                self.client.post(
                    self.base + "/books", json=self.observation(ref)
                ).status_code,
                409,
            )
            for route in [ref, "packet", "export"]:
                self.assertEqual(
                    self.client.get(self.base + "/" + route).status_code, 409
                )

    def test_invalid_input_leaves_no_observations(self) -> None:
        self.assertEqual(self.upload(b"bad image").status_code, 422)
        self.assertEqual(
            self.upload(self.image, "2026-01-02T12:30:00").status_code, 422
        )
        ref = self.upload(self.image).raise_for_status().json()["frame_ref"]
        observation = self.observation(ref)
        for invalid in [
            {"review_reason": " "},
            {"title": "Unsupported title"},
            {"status": "identified"},
        ]:
            self.assertEqual(
                self.client.post(
                    self.base + "/books", json={**observation, **invalid}
                ).status_code,
                422,
            )
        self.assertEqual(
            self.client.get(self.base + "/status").json(),
            {"frame_count": 1, "book_count": 0},
        )

    def test_item_contract_is_present_even_for_an_empty_inventory(self) -> None:
        schemas = self.client.get("/openapi.json").json()["components"]["schemas"]
        self.assertLessEqual(
            {
                "id",
                "category",
                "description",
                "brand_model",
                "frame_ref",
                "dimensions_cm",
                "status",
                "replacement_cost",
                "confidence",
            },
            schemas["Item"]["properties"].keys(),
        )
        self.assertEqual(set(schemas["Dimensions"]["properties"]), {"w", "h", "d"})
        self.assertLessEqual(
            {"low", "high", "source", "url", "retrieved_at"},
            schemas["PriceRange"]["properties"].keys(),
        )


if __name__ == "__main__":
    unittest.main()
