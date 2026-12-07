import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from test_evidence import CAPTURED, SWEEP, fixture_image

from claim_agent.api import create_app
from claim_agent.models import Item, PriceRange
from claim_agent.packet import calculate_totals


class ItemTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.root = Path(root)
        self.client = self.enterContext(TestClient(create_app(self.root)))
        self.base = self.new_sweep()
        self.image = fixture_image()
        self.frame = (
            self.client.post(
                self.base + "/frames",
                data={"captured_at": CAPTURED},
                files={"image": ("synthetic.png", self.image, "image/png")},
            )
            .raise_for_status()
            .json()
        )

    def new_sweep(self):
        sweep = self.client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
        return f"/api/sweeps/{sweep['id']}"

    def end(self):
        self.client.post(
            self.base + "/complete", json={"ended_at": CAPTURED, "duration_s": 0}
        ).raise_for_status()

    def test_detection_persists_an_unpriced_item_and_exports_evidence(self):
        endpoint = self.base + "/detect-items"
        self.assertEqual(self.client.post(endpoint).status_code, 409)
        self.assertEqual(self.client.get(self.base + "/packet").json()["items"], [])
        self.end()
        detection = [
            {
                "category": "remote control",
                "bbox_xyxy": [25, 25, 200, 190],
                "confidence": 0.76,
            }
        ]
        with patch("claim_agent.detection.detect_frame", return_value=([], detection)):
            first = self.client.post(endpoint).raise_for_status().json()
            second = self.client.post(endpoint).raise_for_status().json()
        self.assertEqual(first["items"], second["items"])
        with TestClient(create_app(self.root)) as reopened:
            exported = reopened.get(self.base + "/export").raise_for_status().content
        with ZipFile(BytesIO(exported)) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            (line,) = packet["items"]
            self.assertEqual(line, first["items"][0])
            self.assertEqual(line["bbox_xyxy"], [25, 25, 200, 190])
            for key in ("brand_model", "material", "description"):
                self.assertIsNone(line[key])
            self.assertEqual(line["dimensions_cm"], {"w": None, "h": None, "d": None})
            self.assertEqual(packet["totals"]["excluded_from_totals"], 1)
            self.assertEqual(packet["totals"]["book_count"], 0)
            self.assertEqual(archive.read(line["frame_ref"]), self.image)
            self.assertIn(
                f'href="{line["frame_ref"]}">Open item frame',
                archive.read("report.html").decode(),
            )

    def test_artwork_defaults_to_appraisal_and_explicit_confirmation_persists(self):
        portrait = Image.new("RGB", (280, 250), "#eaddc2")
        draw = ImageDraw.Draw(portrait)
        draw.rectangle((50, 50, 220, 190), outline="#4d362c", width=8)
        draw.ellipse((110, 74, 159, 128), fill="#593f34")
        draw.ellipse((88, 130, 181, 177), fill="#345760")
        image = BytesIO()
        portrait.save(image, "PNG")
        frame = (
            self.client.post(
                self.base + "/frames",
                data={"captured_at": CAPTURED},
                files={
                    "image": ("synthetic-portrait.png", image.getvalue(), "image/png")
                },
            )
            .raise_for_status()
            .json()
        )
        observation = {
            "category": "portrait",
            "bbox_xyxy": [50, 50, 220, 190],
            "frame_ref": frame["frame_ref"],
        }
        path = "/items/artwork"
        self.assertEqual(
            self.client.post(self.new_sweep() + path, json=observation).status_code, 404
        )
        self.assertEqual(
            self.client.post(
                self.base + path, json={**observation, "bbox_xyxy": [50, 50, 4000, 190]}
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                self.base + path, json={**observation, "print_confirmed": "true"}
            ).status_code,
            422,
        )
        artwork = (
            self.client.post(self.base + path, json=observation)
            .raise_for_status()
            .json()
        )
        self.assertEqual(artwork["status"], "needs_appraisal")
        self.assertIsNone(artwork["print_confirmed"])
        before = self.client.get(self.base + "/packet").raise_for_status().json()
        self.assertIn("requires appraisal", before["review_queue"][0]["reason"])
        self.assertEqual(before["totals"]["items_replacement_cost_high"], 0)
        with ZipFile(
            BytesIO(self.client.get(self.base + "/export").raise_for_status().content)
        ) as archive:
            self.assertEqual(archive.read(frame["frame_ref"]), image.getvalue())
            self.assertIn("Appraisal required", archive.read("report.html").decode())
        printed = (
            self.client.post(
                self.base + path, json={**observation, "print_confirmed": True}
            )
            .raise_for_status()
            .json()
        )
        self.assertEqual(printed["id"], artwork["id"])
        self.assertIs(printed["print_confirmed"], True)
        self.assertIsNone(printed["status"])
        self.assertEqual(
            self.client.post(self.base + path, json=observation)
            .raise_for_status()
            .json(),
            printed,
        )
        with ZipFile(
            BytesIO(self.client.get(self.base + "/export").raise_for_status().content)
        ) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            self.assertEqual(packet["items"], [printed])
            self.assertEqual(packet["totals"]["excluded_from_totals"], 1)
            self.assertEqual(packet["totals"]["items_replacement_cost_low"], 0)
            self.assertIn("User confirmed print", archive.read("report.html").decode())

    def test_artwork_with_price_is_still_excluded_and_detector_failure_exports(self):
        line = Item(
            id=self.frame["id"],
            frame_ref=self.frame["frame_ref"],
            category="artwork",
            status="range",
            replacement_cost=PriceRange(low=100, high=200),
        )
        totals = calculate_totals([], [line], currency="INR", market="IN")
        self.assertEqual(
            (totals.items_replacement_cost_high, totals.excluded_from_totals), (0, 1)
        )
        self.end()
        with (
            patch("claim_agent.detection.detect_frame", side_effect=RuntimeError),
            self.assertLogs("claim_agent.detection", level="ERROR"),
        ):
            self.assertEqual(
                self.client.post(self.base + "/detect-items").status_code, 503
            )
        self.assertEqual(self.client.get(self.base + "/export").status_code, 200)
