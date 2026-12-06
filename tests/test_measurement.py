"""Synthetic planar calibration. The fixture uses an independent projective formula."""

import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from test_evidence import CAPTURED, SWEEP, Links
from test_reconciliation import LEFT, run_fixture

from claim_agent.api import create_app

WIDTH, HEIGHT = 600, 500


def angled_fixture():
    def project(x, y):
        depth = 1 + 0.020 * x + 0.014 * y
        return [(75 + 24 * x + 3 * y) / depth, (85 + 4 * x + 26 * y) / depth]

    reference = [project(x, y) for x, y in [(0, 0), (10, 0), (10, 6), (0, 6)]]
    spine = [project(x, y) for x, y in [(15, 1), (18, 1), (18, 13), (15, 13)]]
    image = Image.new("RGB", (WIDTH, HEIGHT), "#ede8db")
    draw = ImageDraw.Draw(image)
    draw.text((25, 25), "SYNTHETIC CALIBRATION FIXTURE", fill="black", font_size=24)
    draw.polygon([tuple(point) for point in reference], fill="#325674")
    draw.polygon([tuple(point) for point in spine], fill="#8b483a")
    out = BytesIO()
    image.save(out, "PNG")
    return out.getvalue(), reference, spine


def save_frame(client, base, data):
    return (
        client.post(
            base + "/frames",
            data={"captured_at": CAPTURED},
            files={"image": ("synthetic-calibration.png", data, "image/png")},
        )
        .raise_for_status()
        .json()
    )


def measurement_fixture(client):
    data, reference, spine = angled_fixture()
    sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
    base = "/api/sweeps/" + sweep["id"]
    frame = save_frame(client, base, data)
    book = (
        client.post(
            base + "/books",
            json={
                "frame_ref": frame["frame_ref"],
                "status": "unidentified",
                "review_reason": "Synthetic spine has no identifying text.",
            },
        )
        .raise_for_status()
        .json()
    )
    selection = {
        "frame_id": frame["id"],
        "reference": {
            "width_cm": 10,
            "height_cm": 6,
            "corners_px": reference,
            "same_plane_confirmed": True,
        },
        "spine_corners_px": spine,
    }
    return base, frame, book, data, selection


class MeasurementTest(unittest.TestCase):
    def test_angled_spine_persists_and_exports_with_original_frame(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with TestClient(create_app(root)) as client:
                base, frame, book, data, selection = measurement_fixture(client)
                endpoint = f"{base}/books/{book['id']}/spine-measurement"
                result = client.post(endpoint, json=selection).raise_for_status().json()
                self.assertEqual(result["frame_id"], frame["id"])
                self.assertEqual(result["reference"], selection["reference"])
                self.assertEqual(result["method"], "manual_planar_homography")
                self.assertEqual(result["confidence"], "medium")
                self.assertIsNone(result["review_reason"])
                self.assertEqual((result["height_cm"], result["thickness_cm"]), (12, 3))
                corners = selection["spine_corners_px"]
                self.assertEqual(
                    result["height_edges"],
                    [
                        {"endpoints_px": [corners[1], corners[2]], "length_cm": 12},
                        {"endpoints_px": [corners[3], corners[0]], "length_cm": 12},
                    ],
                )
                self.assertEqual(
                    result["thickness_edges"],
                    [
                        {"endpoints_px": [corners[0], corners[1]], "length_cm": 3},
                        {"endpoints_px": [corners[2], corners[3]], "length_cm": 3},
                    ],
                )
            with TestClient(create_app(root)) as restarted:
                exported = restarted.get(base + "/export").raise_for_status().content
            with ZipFile(BytesIO(exported)) as archive:
                packet = json.loads(archive.read("claim_packet.json"))
                (line,) = packet["books"]
                self.assertEqual(line["spine_measurement"], result)
                self.assertEqual(
                    (line["spine_height_cm"], line["spine_thickness_cm"]), (12, 3)
                )
                self.assertEqual(packet["totals"]["book_count"], 1)
                self.assertIsNone(packet["room"]["length_m"])
                self.assertIsNone(line["title"])
                self.assertIsNone(line["replacement_cost"]["amount"])
                self.assertEqual(archive.read(result["frame_ref"]), data)
                report = archive.read("report.html").decode()
                links = Links()
                links.feed(report)
                self.assertIn(result["frame_ref"], links.targets)
                self.assertIn("12.00 cm high, 3.00 cm thick", report)

    def test_unusable_selections_leave_dimensions_null_and_export(self):
        with (
            TemporaryDirectory() as temporary,
            TestClient(create_app(Path(temporary))) as client,
        ):
            base, frame, book, _, selection = measurement_fixture(client)
            endpoint = f"{base}/books/{book['id']}/spine-measurement"
            with ZipFile(
                BytesIO(client.get(base + "/export").raise_for_status().content)
            ) as archive:
                untouched = json.loads(archive.read("claim_packet.json"))
                self.assertIsNone(untouched["books"][0]["spine_height_cm"])
                self.assertIsNone(untouched["books"][0]["spine_thickness_cm"])
                self.assertIn(
                    "known-size rectangle", untouched["review_queue"][-1]["reason"]
                )

            client.post(endpoint, json=selection).raise_for_status()
            reference = selection["reference"]
            corners = selection["spine_corners_px"]
            cases: list[tuple[dict, str]] = [
                ({"reference": None}, "known-size rectangle"),
                (
                    {"reference": {**reference, "same_plane_confirmed": False}},
                    "same plane",
                ),
                (
                    {"reference": {**reference, "corners_px": [[20, 20]] * 4}},
                    "reference corners",
                ),
                (
                    {"spine_corners_px": corners[1:] + corners[:1]},
                    "edges disagree",
                ),
                ({"spine_corners_px": []}, "spine corners"),
            ]
            for changes, reason in cases:
                with self.subTest(reason=reason):
                    response = client.post(endpoint, json={**selection, **changes})
                    rejected = response.raise_for_status().json()
                    self.assertIn(reason, rejected["review_reason"])
                    self.assertIsNone(rejected["height_cm"])
                    self.assertIsNone(rejected["thickness_cm"])
                    self.assertIsNone(rejected["confidence"])
            exported = client.get(base + "/export").raise_for_status().content
            with ZipFile(BytesIO(exported)) as archive:
                packet = json.loads(archive.read("claim_packet.json"))
                line = packet["books"][0]
                self.assertIsNone(line["spine_height_cm"])
                self.assertIsNone(line["spine_thickness_cm"])
                self.assertEqual(
                    packet["review_queue"][-1]["frame_ref"], frame["frame_ref"]
                )

    def test_requires_a_frame_linked_to_the_book(self):
        with (
            TemporaryDirectory() as temporary,
            TestClient(create_app(Path(temporary))) as client,
        ):
            base, _, book, data, selection = measurement_fixture(client)
            endpoint = f"{base}/books/{book['id']}/spine-measurement"
            unrelated = save_frame(client, base, data)
            self.assertEqual(
                client.post(
                    endpoint, json={**selection, "frame_id": unrelated["id"]}
                ).status_code,
                409,
            )
            _, foreign, _, _, _ = measurement_fixture(client)
            self.assertEqual(
                client.post(
                    endpoint, json={**selection, "frame_id": foreign["id"]}
                ).status_code,
                404,
            )

    def test_reconciled_book_accepts_secondary_evidence_for_review(self):
        with (
            TemporaryDirectory() as temporary,
            TestClient(create_app(Path(temporary))) as client,
        ):
            base, frames, _, reconciled = run_fixture(client, (LEFT,), (LEFT,))
            (book,) = reconciled["books"]
            frame = next(
                frame for frame in frames if frame["frame_ref"] != book["frame_ref"]
            )
            result = (
                client.post(
                    f"{base}/books/{book['id']}/spine-measurement",
                    json={"frame_id": frame["id"]},
                )
                .raise_for_status()
                .json()
            )
            packet = client.get(base + "/packet").raise_for_status().json()
            (line,) = packet["books"]
            self.assertEqual(line["frame_ref"], book["frame_ref"])
            self.assertEqual(line["spine_measurement"], result)
            self.assertEqual(
                packet["review_queue"][-1]["frame_ref"], frame["frame_ref"]
            )
