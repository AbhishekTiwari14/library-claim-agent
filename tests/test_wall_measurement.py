"""Known synthetic wall geometry projected through an independent formula."""

import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID
from zipfile import ZipFile

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from test_evidence import SWEEP
from test_measurement import save_frame

from claim_agent.api import create_app
from claim_agent.storage import Storage

WALL_WIDTH_PX, WALL_HEIGHT_PX = 640, 520


def project_wall(x, y, *, second_view=False):
    if second_view:
        scale = 1 + 0.11 * x + 0.035 * y
        return ((82 + 140 * x + 30 * y) / scale, (62 + 17 * x + 151 * y) / scale)
    scale = 1 + 0.12 * x + 0.025 * y
    return ((78 + 155 * x + 25 * y) / scale, (65 + 16 * x + 156 * y) / scale)


def angled_wall_fixture(width_m=4.2, height_m=2.7, *, second_view=False):
    def project(x, y):
        return project_wall(x, y, second_view=second_view)

    boundary = [
        project(x, y)
        for x, y in [(0, 0), (width_m, 0), (width_m, height_m), (0, height_m)]
    ]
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
                self.assertIn("Wall 2 is missing", room.pop("geometry_review_reason"))
                self.assertEqual(room.pop("ceiling_height_tolerance_m"), 0.10)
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


class RoomGeometryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.client = self.enterContext(TestClient(create_app(self.root)))
        sweep = self.client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
        self.sweep_id = sweep["id"]
        self.base = f"/api/sweeps/{self.sweep_id}"

    def select_wall(self, width, height, slot):
        image, reference, boundary = angled_wall_fixture(
            width, height, second_view=slot == "second"
        )
        frame = save_frame(self.client, self.base, image)
        selection = {
            "frame_id": frame["id"],
            "wall_corners_px": boundary,
            "reference": {
                "width_cm": 110,
                "height_cm": 80,
                "corners_px": reference,
                "same_plane_confirmed": True,
            },
        }
        result = (
            self.client.post(
                self.base + "/wall-measurement", params={"slot": slot}, json=selection
            )
            .raise_for_status()
            .json()
        )
        return result, selection, image

    def confirm(self, *, rectangular=True, adjacent=True):
        return (
            self.client.post(
                self.base + "/room-confirmation",
                json={
                    "rectangular_room": rectangular,
                    "adjacent_walls": adjacent,
                },
            )
            .raise_for_status()
            .json()
        )

    def assert_no_room_areas(self, room, reason):
        for key in (
            "length_m",
            "width_m",
            "height_m",
            "floor_area_m2",
            "wall_area_m2",
            "scale_method",
        ):
            self.assertIsNone(room[key])
        self.assertIn(reason, room["geometry_review_reason"])

    def test_two_confirmed_walls_export_the_room_and_both_frames(self):
        wall1, _, image1 = self.select_wall(4.2, 2.7, "first")
        wall2, selection2, image2 = self.select_wall(3.6, 2.7, "second")
        room = self.confirm()
        self.assertEqual(
            (room["length_m"], room["width_m"], room["height_m"]), (4.2, 3.6, 2.7)
        )
        self.assertEqual((room["floor_area_m2"], room["wall_area_m2"]), (15.12, 42.12))
        self.assertAlmostEqual(room["floor_area_ft2"], 162.75, places=2)
        self.assertAlmostEqual(room["wall_area_ft2"], 453.376, places=3)
        self.assertEqual(
            room["scale_method"], "rectangular_room_from_two_calibrated_walls"
        )
        self.assertEqual(room["ceiling_height_tolerance_m"], 0.10)
        self.assertEqual(room["wall_measurement"], wall1)
        self.assertEqual(room["adjacent_wall_measurement"], wall2)
        self.assertIsNone(room["shelved_wall_area_m2"])

        self.client.post(
            self.base + "/wall-measurement?slot=second", json=selection2
        ).raise_for_status()
        with TestClient(create_app(self.root)) as restarted:
            bundle = restarted.get(self.base + "/export").raise_for_status().content
        with ZipFile(BytesIO(bundle)) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            self.assertEqual(packet["review_queue"], [])
            self.assertEqual(packet["room"]["wall_area_m2"], 42.12)
            report = archive.read("report.html").decode()
            self.assertIn("15.120 m² (162.75 ft²)", report)
            self.assertIn("42.120 m² (453.38 ft²)", report)
            for measurement, image in [(wall1, image1), (wall2, image2)]:
                self.assertEqual(archive.read(measurement["frame_ref"]), image)
                self.assertIn(f'href="{measurement["frame_ref"]}"', report)

        self.select_wall(3.6, 2.7, "second")
        self.assert_no_room_areas(
            self.client.get(self.base + "/packet").json()["room"],
            "Confirm that the room",
        )

    def test_missing_wall_conflicting_heights_and_inclusive_threshold(self):
        self.select_wall(4.2, 2.7, "first")
        self.assert_no_room_areas(self.confirm(), "Wall 2 is missing")
        self.select_wall(3.6, 2.91, "second")
        self.assert_no_room_areas(self.confirm(), "Ceiling heights disagree by 0.210 m")
        with ZipFile(
            BytesIO(self.client.get(self.base + "/export").raise_for_status().content)
        ) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            self.assert_no_room_areas(packet["room"], "exceeding the 0.10 m tolerance")
            self.assertIn(
                "Ceiling heights disagree", packet["review_queue"][0]["reason"]
            )
        self.select_wall(3.6, 2.80, "second")
        room = self.confirm()
        self.assertEqual(
            (room["height_m"], room["floor_area_m2"], room["wall_area_m2"]),
            (2.75, 15.12, 42.9),
        )

    def test_declined_confirmation_and_reusing_the_same_wall(self):
        _, selection, _ = self.select_wall(4.2, 2.7, "first")
        self.select_wall(3.6, 2.7, "second")
        self.assert_no_room_areas(
            self.confirm(rectangular=False), "room shape is uncertain"
        )
        self.assert_no_room_areas(
            self.confirm(adjacent=False), "adjacency is unconfirmed"
        )
        self.client.post(
            self.base + "/wall-measurement?slot=second", json=selection
        ).raise_for_status()
        self.assert_no_room_areas(
            self.confirm(), "two selections overlap on the same frame"
        )

    def test_single_wall_from_previous_database_is_preserved(self):
        wall, _, _ = self.select_wall(4.2, 2.7, "first")
        with Storage(self.root).connection(write=True) as db:
            db.execute("DELETE FROM room_geometry WHERE sweep_id=?", (self.sweep_id,))
            db.execute(
                "INSERT INTO wall_measurements VALUES (?, ?)",
                (str(UUID(self.sweep_id)), json.dumps(wall)),
            )
        with TestClient(create_app(self.root)) as restarted:
            room = (
                restarted.get(self.base + "/packet").raise_for_status().json()["room"]
            )
        self.assertEqual(room["wall_measurement"], wall)
        self.assert_no_room_areas(room, "Wall 2 is missing")
