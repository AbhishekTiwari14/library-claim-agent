import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from test_evidence import SWEEP, Links
from test_measurement import save_frame
from test_wall_measurement import angled_wall_fixture, project_wall

from claim_agent.api import create_app

SHELVES = [((0.5, 0.75), (2.5, 0.75)), ((0.5, 1.55), (2.0, 1.55))]
FOOTPRINTS = [((0.35, 0.50), (2.35, 2.0)), ((1.35, 1.0), (3.35, 2.50))]


def shelving_fixture(*, second_view=False):
    raw, reference, boundary = angled_wall_fixture(second_view=second_view)

    def project(point):
        return project_wall(*point, second_view=second_view)

    image = Image.open(BytesIO(raw))
    draw = ImageDraw.Draw(image)
    for (x1, y1), (x2, y2) in FOOTPRINTS:
        draw.line(
            [project(p) for p in [(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]],
            fill="#79551a",
            width=2,
        )
    for shelf in SHELVES:
        draw.line([project(point) for point in shelf], fill="#127581", width=3)
    buffer = BytesIO()
    image.save(buffer, "PNG")
    marks = [[project(point) for point in shelf] for shelf in SHELVES]
    footprints = [[project(point) for point in pair] for pair in FOOTPRINTS]
    return buffer.getvalue(), reference, boundary, marks, footprints


class ShelvingTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.client = self.enterContext(TestClient(create_app(self.root)))
        sweep = self.client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
        self.base = f"/api/sweeps/{sweep['id']}"

    def stage(self, slot="first", *, calibrate=True):
        data, reference, boundary, shelves, footprints = shelving_fixture(
            second_view=slot == "second"
        )
        frame = save_frame(self.client, self.base, data)
        calibration = {
            "frame_id": frame["id"],
            "wall_corners_px": boundary,
            "reference": {
                "width_cm": 110,
                "height_cm": 80,
                "corners_px": reference,
                "same_plane_confirmed": True,
            },
        }
        if calibrate:
            self.client.post(
                f"{self.base}/wall-measurement?slot={slot}", json=calibration
            ).raise_for_status()
        payload = {
            "frame_id": frame["id"],
            "same_plane_confirmed": True,
            "shelves": [
                {"id": str(uuid4()), "endpoints_px": points} for points in shelves
            ],
            "footprints": footprints,
        }
        return payload, frame["frame_ref"], data, calibration

    def save(self, payload, slot="first"):
        return (
            self.client.post(f"{self.base}/shelving?slot={slot}", json=payload)
            .raise_for_status()
            .json()
        )

    def packet(self):
        return self.client.get(self.base + "/packet").raise_for_status().json()

    def test_lengths_and_overlapping_footprints_survive_retries_and_restart(self):
        payload, ref, evidence, _ = self.stage()
        first = payload["shelves"][0]
        payload["shelves"].append(
            {"id": str(uuid4()), "endpoints_px": first["endpoints_px"][::-1]}
        )
        result = self.save(payload)
        self.assertEqual((result["shelf_run_m"], result["covered_area_m2"]), (3.5, 5.0))
        self.assertEqual(
            [shelf["length_m"] for shelf in result["measured_shelves"]], [2, 1.5, None]
        )
        self.assertEqual(result["measured_shelves"][-1]["duplicate_of"], first["id"])
        self.assertEqual(result["method"], "wall_plane_homography")
        self.assertEqual(self.save(payload), result)
        with TestClient(create_app(self.root)) as reopened:
            exported = reopened.get(self.base + "/export").raise_for_status().content
        with ZipFile(BytesIO(exported)) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            self.assertEqual(packet["totals"]["shelf_run_m"], 3.5)
            self.assertEqual(packet["room"]["shelved_wall_area_m2"], 5.0)
            self.assertEqual(packet["room"]["shelving_measurements"], [result])
            self.assertEqual(archive.read(ref), evidence)
            links = Links()
            links.feed(archive.read("report.html").decode())
            self.assertIn(ref, links.targets)

    def test_invalid_marks_are_independent_and_missing_scale_exports_with_review(self):
        payload, ref, data, _ = self.stage(calibrate=False)
        result = self.save(payload)
        self.assertIn("usable wall calibration", result["shelf_review_reason"])
        self.assertIsNone(result["shelf_run_m"])
        self.assertIsNone(result["covered_area_m2"])
        with ZipFile(
            BytesIO(self.client.get(self.base + "/export").raise_for_status().content)
        ) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            self.assertIsNone(packet["totals"]["shelf_run_m"])
            self.assertIsNone(packet["room"]["shelved_wall_area_m2"])
            self.assertEqual(packet["review_queue"][0]["frame_ref"], ref)
            self.assertEqual(archive.read(ref), data)
        payload, _, _, _ = self.stage()
        payload["footprints"] = [((2, 2), (3, 3))]
        result = self.save(payload)
        self.assertEqual(result["shelf_run_m"], 3.5)
        self.assertIsNone(result["covered_area_m2"])
        self.assertIn(
            "within the calibrated wall boundaries", result["coverage_review_reason"]
        )

    def test_two_walls_combine_only_after_adjacency_and_invalidate_on_recalibration(
        self,
    ):
        self.save(self.stage()[0])
        payload, _, _, calibration = self.stage(slot="second")
        self.save(payload, "second")
        packet = self.packet()
        self.assertIsNone(packet["room"]["shelved_wall_area_m2"])
        self.assertTrue(
            any(
                "distinct adjacent walls" in row["reason"]
                for row in packet["review_queue"]
            )
        )
        self.client.post(
            self.base + "/room-confirmation",
            json={"rectangular_room": False, "adjacent_walls": True},
        ).raise_for_status()
        combined = self.packet()
        self.assertEqual(combined["totals"]["shelf_run_m"], 7.0)
        self.assertEqual(combined["room"]["shelved_wall_area_m2"], 10.0)
        self.assertIsNone(combined["room"]["floor_area_m2"])
        calibration["reference"]["height_cm"] = 81
        self.client.post(
            self.base + "/wall-measurement?slot=second", json=calibration
        ).raise_for_status()
        packet = self.packet()
        changed = packet["room"]["shelving_measurements"][1]
        self.assertIsNone(changed["covered_area_m2"])
        self.assertIn("calibration changed", changed["coverage_review_reason"])
        self.assertIsNone(packet["totals"]["shelf_run_m"])
