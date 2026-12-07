"""Known synthetic wall geometry projected through an independent formula."""

import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from test_evidence import SWEEP
from test_measurement import save_frame

from claim_agent.api import create_app

WALL_WIDTH_PX, WALL_HEIGHT_PX = 640, 520


def angled_wall_fixture():
    def project(x, y):
        scale = 1 + 0.12 * x + 0.025 * y
        return ((78 + 155 * x + 25 * y) / scale, (65 + 16 * x + 156 * y) / scale)

    boundary = [project(x, y) for x, y in [(0, 0), (4.2, 0), (4.2, 2.7), (0, 2.7)]]
    reference = [
        project(x, y) for x, y in [(0.7, 0.55), (1.8, 0.55), (1.8, 1.35), (0.7, 1.35)]
    ]
    image = Image.new("RGB", (WALL_WIDTH_PX, WALL_HEIGHT_PX), "#c1b5a5")
    draw = ImageDraw.Draw(image)
    draw.polygon(boundary, fill="#e5dbca", outline="#493d31", width=3)
    draw.polygon(reference, fill="#30576d")
    draw.text((14, 8), "SYNTHETIC WALL FIXTURE", fill="#261f18", font_size=19)
    stream = BytesIO()
    image.save(stream, "PNG")
    return stream.getvalue(), reference, boundary


class WallMeasurementTest(unittest.TestCase):
    def test_angle_is_corrected_and_persists_without_whole_room_estimates(self):
        image, reference, boundary = angled_wall_fixture()
        with TemporaryDirectory() as root:
            with TestClient(create_app(Path(root))) as client:
                sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
                base = f"/api/sweeps/{sweep['id']}"
                frame = save_frame(client, base, image)
                selection = {
                    "frame_id": frame["id"],
                    "reference": {
                        "width_cm": 110,
                        "height_cm": 80,
                        "corners_px": reference,
                        "same_plane_confirmed": True,
                    },
                    "wall_corners_px": boundary,
                }
                outcome = (
                    client.post(base + "/wall-measurement", json=selection)
                    .raise_for_status()
                    .json()
                )
                self.assertEqual(
                    (outcome["width_m"], outcome["height_m"], outcome["area_m2"]),
                    (4.2, 2.7, 11.34),
                )
                self.assertEqual(outcome["method"], "manual_planar_homography")
                self.assertEqual(outcome["frame_id"], frame["id"])
                self.assertEqual(
                    outcome["reference"], json.loads(json.dumps(selection["reference"]))
                )
                self.assertEqual(
                    [edge["length_cm"] for edge in outcome["width_edges"]], [420, 420]
                )
                self.assertEqual(
                    [edge["length_cm"] for edge in outcome["height_edges"]], [270, 270]
                )
            with TestClient(create_app(Path(root))) as reopened:
                bundle = reopened.get(base + "/export").raise_for_status().content
            with ZipFile(BytesIO(bundle)) as archive:
                room = json.loads(archive.read("claim_packet.json"))["room"]
                self.assertEqual(room.pop("wall_measurement"), outcome)
                self.assertTrue(all(value is None for value in room.values()))
                self.assertEqual(archive.read(frame["frame_ref"]), image)
                self.assertIn(
                    f'href="{frame["frame_ref"]}">Open wall measurement frame',
                    archive.read("report.html").decode(),
                )

    def test_unusable_calibration_and_boundaries_save_nulls_with_evidence(self):
        image, reference, boundary = angled_wall_fixture()
        with TemporaryDirectory() as root, TestClient(create_app(Path(root))) as client:
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = f"/api/sweeps/{sweep['id']}"
            frame = save_frame(client, base, image)
            ref = {
                "width_cm": 110,
                "height_cm": 80,
                "corners_px": reference,
                "same_plane_confirmed": True,
            }
            selection = {
                "frame_id": frame["id"],
                "reference": ref,
                "wall_corners_px": boundary,
            }
            endpoint = base + "/wall-measurement"
            client.post(endpoint, json=selection).raise_for_status()
            other = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            self.assertEqual(
                client.post(
                    f"/api/sweeps/{other['id']}/wall-measurement", json=selection
                ).status_code,
                404,
            )
            invalid_selections: list[tuple[dict, str]] = [
                ({"reference": None}, "known-size rectangle"),
                ({"reference": {**ref, "same_plane_confirmed": False}}, "same plane"),
                ({"wall_corners_px": boundary[:3]}, "wall boundary corners"),
                (
                    {"wall_corners_px": [boundary[i] for i in [0, 2, 1, 3]]},
                    "wall boundary corners",
                ),
                (
                    {
                        "reference": {
                            **ref,
                            "corners_px": [(2, 2), (30, 2), (30, 28), (2, 28)],
                        }
                    },
                    "within the marked wall",
                ),
            ]
            for changes, text in invalid_selections:
                with self.subTest(changes=changes):
                    outcome = (
                        client.post(endpoint, json={**selection, **changes})
                        .raise_for_status()
                        .json()
                    )
                    self.assertIn(text, outcome["review_reason"])
                    self.assertTrue(
                        all(
                            outcome[key] is None
                            for key in ("width_m", "height_m", "area_m2")
                        )
                    )
            with ZipFile(
                BytesIO(client.get(base + "/export").raise_for_status().content)
            ) as archive:
                packet = json.loads(archive.read("claim_packet.json"))
                (review,) = packet["review_queue"]
                self.assertEqual(review["frame_ref"], frame["frame_ref"])
                self.assertIsNone(packet["room"]["wall_measurement"]["area_m2"])
                self.assertIsNone(packet["room"]["floor_area_m2"])
                self.assertIsNone(packet["room"]["wall_area_m2"])
