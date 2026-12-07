"""Explicit synthetic observations for the post-sweep reconciliation API."""

import json
import unittest
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from test_evidence import SWEEP, Links

from claim_agent.alignment import Alignment, align, features
from claim_agent.api import create_app
from claim_agent.reconciliation import iou

LEFT = (60, 30, 83, 109)
RIGHT = (84, 30, 107, 109)
EPOCH = datetime(2026, 1, 2, tzinfo=UTC)


def synthetic_scene(copies, offsets, unreadable=()):
    rng = Random(12)
    backdrop = Image.new("RGB", (224, 128))
    backdrop.putdata(
        [
            (tone, tone, tone)
            for tone in (rng.randrange(35, 220) for _ in range(224 * 128))
        ]
    )
    draw = ImageDraw.Draw(backdrop)
    draw.text((8, 7), "SYNTHETIC RECONCILIATION FIXTURE", fill="white")
    for x1, y1, x2, y2 in copies:
        draw.rectangle((x1, y1, x2 - 1, y2 - 1), fill="#28556c")
        if (x1, y1, x2, y2) not in unreadable:
            draw.text((x1 + 4, y1 + 8), "A\nT\nL\nA\nS", fill="white")
    frames = []
    for offset in offsets:
        with BytesIO() as stream:
            backdrop.crop((offset, 0, offset + 192, 128)).save(stream, "PNG")
            frames.append(stream.getvalue())
    return frames


def pan(box, offset):
    x1, y1, x2, y2 = box
    return [x1 - offset, y1, x2 - offset, y2]


def run_fixture(
    client, copies, second_observations, *, first_observations=None, unreadable=()
):
    images = synthetic_scene(copies, (0, 18), unreadable)
    first = copies if first_observations is None else first_observations
    detections = {
        image: [
            {
                "bbox_xyxy": pan(box, offset),
                "confidence": 0.90,
                "status": "unidentified",
            }
            for box in boxes
        ]
        for image, offset, boxes in zip(
            images, (0, 18), (first, second_observations), strict=True
        )
    }
    sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
    base = "/api/sweeps/" + sweep["id"]
    frames = []
    with patch(
        "claim_agent.detection.detect_frame",
        side_effect=lambda image: (detections[image], []),
    ) as detect:
        for i, image in enumerate(images):
            frame = (
                client.post(
                    base + "/frames",
                    data={"captured_at": (EPOCH + timedelta(seconds=i)).isoformat()},
                    files={"image": ("synthetic.png", image, "image/png")},
                )
                .raise_for_status()
                .json()
            )
            client.post(base + "/analysis/" + frame["id"]).raise_for_status()
            frames.append(frame)
        assert client.get(base + "/status").json()["book_count"] == 0
        assert client.post(base + "/reconcile").status_code == 409
        client.post(
            base + "/complete",
            json={
                "ended_at": (EPOCH + timedelta(seconds=2)).isoformat(),
                "duration_s": 2,
            },
        ).raise_for_status()
        reconciled = client.post(base + "/reconcile").raise_for_status().json()
        frame = frames[-1]
        client.post(
            base + "/frames",
            data={"captured_at": frame["captured_at"], "frame_id": frame["id"]},
            files={"image": ("synthetic.png", images[-1], "image/png")},
        ).raise_for_status()
        client.post(base + "/analysis/" + frame["id"]).raise_for_status()
        assert client.post(base + "/reconcile").raise_for_status().json() == reconciled
        assert detect.call_count == 2
    return base, frames, images, reconciled


class ReconciliationTest(unittest.TestCase):
    def test_spine_features_alone_do_not_corroborate_a_stale_track(self):
        box = (30, 30, 70, 90)
        points = np.asarray(
            [
                (35, 35),
                (65, 35),
                (35, 80),
                (65, 80),
                (10, 20),
                (90, 20),
                (10, 95),
                (90, 95),
            ],
            dtype=np.float32,
        )
        inliers = np.asarray([True] * 4 + [False] * 4)
        fit = Alignment(np.eye(2, 3), points, points, inliers, np.zeros(len(points)))
        self.assertTrue(fit.supports_link(box, box))
        self.assertFalse(fit.supports_context(box, box))
        fit.inliers[:] = True
        self.assertTrue(fit.supports_context(box, box))

    def test_near_identical_boxes_count_once_beside_unreadable_book(self):
        first = (55, 8, 90, 122)
        duplicate = (56, 8, 91, 122)
        unreadable = (92, 8, 115, 122)
        self.assertAlmostEqual(iou(first, duplicate), 0.944, places=3)
        with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp))) as client:
            base, frames, _, result = run_fixture(
                client,
                [first, unreadable],
                [first, unreadable],
                first_observations=[first, duplicate, unreadable],
                unreadable=[unreadable],
            )
            bundle = client.get(base + "/export").raise_for_status().content
        review = next(
            row for row in result["review_queue"] if "likely duplicate" in row["reason"]
        )
        self.assertEqual(
            review["evidence"],
            {"frame_ref": frames[0]["frame_ref"], "bbox_xyxy": list(duplicate)},
        )
        with ZipFile(BytesIO(bundle)) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
        self.assertEqual(packet["totals"]["book_count"], 2)
        books = {
            tuple(book["observations"][0]["bbox_xyxy"]): book
            for book in packet["books"]
        }
        self.assertEqual(books.keys(), {first, unreadable})
        self.assertEqual([len(book["observations"]) for book in books.values()], [2, 2])
        self.assertIsNone(books[unreadable]["title"])
        self.assertEqual(books[unreadable]["status"], "unidentified")

    def test_overlapping_proposal_and_flat_panel_stay_out_of_inventory(self):
        image = Image.new("RGB", (300, 190), "#ddd9cd")
        draw = ImageDraw.Draw(image)
        draw.text((8, 6), "SYNTHETIC ADMISSION FIXTURE", fill="black")
        draw.rectangle((35, 35, 79, 169), fill="#555555")
        draw.rectangle((73, 39, 79, 163), fill="#d4cfbb")
        draw.rectangle((180, 30, 269, 174), fill="#18946e")
        stream = BytesIO()
        image.save(stream, "PNG")
        book, duplicate, panel = (
            [35, 35, 80, 170],
            [39, 35, 84, 170],
            [180, 30, 270, 175],
        )
        proposals = [
            {"bbox_xyxy": box, "confidence": score, "status": "unidentified"}
            for box, score in zip(
                (book, duplicate, panel), (0.85, 0.72, 0.66), strict=True
            )
        ]
        with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp))) as client:
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            frame = (
                client.post(
                    base + "/frames",
                    data={"captured_at": EPOCH.isoformat()},
                    files={"image": ("synthetic.png", stream.getvalue(), "image/png")},
                )
                .raise_for_status()
                .json()
            )
            with patch(
                "claim_agent.detection.detect_frame", return_value=(proposals, [])
            ):
                analysis = (
                    client.post(base + "/analysis/" + frame["id"])
                    .raise_for_status()
                    .json()
                )
            self.assertEqual(analysis["books"], proposals)
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=1)).isoformat(),
                    "duration_s": 1,
                },
            ).raise_for_status()
            reconciled = client.post(base + "/reconcile").raise_for_status().json()
            bundle = client.get(base + "/export").raise_for_status().content
        with ZipFile(BytesIO(bundle)) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            self.assertEqual(archive.read(frame["frame_ref"]), stream.getvalue())
        self.assertEqual(packet["totals"]["book_count"], 1)
        (line,) = packet["books"]
        self.assertIsNone(line["title"])
        self.assertEqual(line["status"], "unidentified")
        self.assertEqual(
            line["observations"], [{"frame_ref": frame["frame_ref"], "bbox_xyxy": book}]
        )
        review_reasons = {
            tuple(row["evidence"]["bbox_xyxy"]): row["reason"]
            for row in reconciled["review_queue"]
            if row.get("evidence")
        }
        self.assertIn("likely duplicate", review_reasons[tuple(duplicate)])
        self.assertIn("surface dominates", review_reasons[tuple(panel)])

    def test_feature_alignment_supports_scaled_book_and_distinct_second_book(self):
        original = Image.new("RGB", (480, 320), "#d2d9e1")
        left = (96, 60, 171, 231)
        right = (190, 60, 241, 231)
        rng = Random(42)
        draw = ImageDraw.Draw(original)
        for x1, y1, x2, y2 in (left, right):
            draw.rectangle((x1, y1, x2, y2), fill="#666a74")
            for _ in range(65):
                x, y = rng.randrange(x1 + 5, x2 - 5), rng.randrange(y1 + 5, y2 - 5)
                size = rng.randrange(2, 7)
                tone = rng.randrange(10, 240)
                draw.ellipse((x, y, x + size, y + size), fill=(tone, tone, tone))
        closer = original.crop((60, 30, 420, 270)).resize(
            original.size, Image.Resampling.BICUBIC
        )

        def bytes_for(image):
            with BytesIO() as output:
                image.save(output, "PNG")
                return output.getvalue()

        def closer_box(box):
            return tuple(
                round((value - origin) * 4 / 3)
                for value, origin in zip(box, (60, 30, 60, 30), strict=True)
            )

        closer_left, closer_right = closer_box(left), closer_box(right)
        fit = align(
            features(bytes_for(original), [left]),
            features(bytes_for(closer), [closer_left, closer_right]),
        )
        self.assertIsNotNone(fit)
        assert fit is not None
        self.assertGreater(iou(fit.project(left), closer_left), 0.90)
        self.assertTrue(fit.supports_link(left, closer_left))
        self.assertLess(iou(fit.project(left), closer_right), 0.30)
        self.assertTrue(fit.supports_new(closer_right))

    def test_same_book_in_translated_frames_counts_once(self):
        with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp))) as client:
            base, frames, _, result = run_fixture(client, [LEFT], [LEFT])
            (book,) = result["books"]
            self.assertEqual(book["frame_ref"], frames[0]["frame_ref"])
            self.assertEqual(
                book["observations"],
                [
                    {"frame_ref": frames[0]["frame_ref"], "bbox_xyxy": list(LEFT)},
                    {"frame_ref": frames[1]["frame_ref"], "bbox_xyxy": pan(LEFT, 18)},
                ],
            )
            self.assertEqual(client.get(base + "/status").json()["book_count"], 1)

    def test_adjacent_copies_of_same_title_count_twice_and_export(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with TestClient(create_app(root / "storage")) as client:
                base, frames, images, before = run_fixture(
                    client, [LEFT, RIGHT], [LEFT, RIGHT]
                )
                self.assertEqual(len(before["books"]), 2)
                self.assertEqual(len({book["id"] for book in before["books"]}), 2)
                self.assertEqual(
                    [len(book["observations"]) for book in before["books"]], [2, 2]
                )
            with TestClient(create_app(root / "storage")) as restarted:
                self.assertEqual(restarted.post(base + "/reconcile").json(), before)
                bundle = restarted.get(base + "/export").raise_for_status().content
                packet = restarted.get(base + "/packet").raise_for_status().json()
            with ZipFile(BytesIO(bundle)) as archive:
                archive.extractall(root / "export")
            moved = root / "moved-export"
            (root / "export").rename(moved)
            self.assertEqual(
                json.loads((moved / "claim_packet.json").read_bytes()), packet
            )
            self.assertEqual(packet["sweep"]["data_kind"], "fixture")
            self.assertEqual(packet["totals"]["book_count"], 2)
            self.assertEqual(packet["totals"]["books_replacement_cost"], 0)
            self.assertEqual(packet["totals"]["books_used_value"], 0)
            evidence = {
                frame["frame_ref"]: data
                for frame, data in zip(frames, images, strict=True)
            }
            links = Links()
            links.feed((moved / "report.html").read_text(encoding="utf-8"))
            for book in packet["books"]:
                self.assertIn(book["frame_ref"], links.targets)
                for observation in book["observations"]:
                    ref = observation["frame_ref"]
                    self.assertEqual((moved / ref).read_bytes(), evidence[ref])
                    with Image.open(moved / ref) as decoded:
                        decoded.load()
                for field in (
                    "title",
                    "author",
                    "isbn",
                    "spine_height_cm",
                    "spine_thickness_cm",
                ):
                    self.assertIsNone(book[field])
                for field in ("replacement_cost", "used_value"):
                    self.assertTrue(
                        all(value is None for value in book[field].values())
                    )

    def test_ambiguous_observation_stays_in_review_without_adding_a_book(self):
        with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp))) as client:
            spanning = (LEFT[0], LEFT[1], RIGHT[2], RIGHT[3])
            base, frames, _, result = run_fixture(client, [LEFT, RIGHT], [spanning])
            self.assertEqual(client.get(base + "/status").json()["book_count"], 2)
            self.assertEqual(
                [len(book["observations"]) for book in result["books"]], [1, 1]
            )
            (item,) = [
                item for item in result["review_queue"] if "Ambiguous" in item["reason"]
            ]
            self.assertEqual(item["evidence"]["frame_ref"], frames[1]["frame_ref"])
            self.assertEqual(item["evidence"]["bbox_xyxy"], pan(spanning, 18))
            reviews = client.get(base + "/packet").json()["review_queue"]
            self.assertEqual(
                reviews[: len(result["review_queue"])], result["review_queue"]
            )

    def test_isolated_initial_anchor_falls_back_to_aligned_cluster(self):
        rng = Random(99)
        unaligned = Image.new("RGB", (192, 128))
        unaligned.putdata(
            [(v, v, v) for v in (rng.randrange(40, 210) for _ in range(192 * 128))]
        )
        draw = ImageDraw.Draw(unaligned)
        draw.rectangle((40, 25, 110, 105), fill="#8b3a3a")
        draw.text((48, 35), "DISTANT\nUNALIGNED\nSHELF", fill="white")
        with BytesIO() as stream:
            unaligned.save(stream, "PNG")
            outlier = stream.getvalue()
        outlier_box = [40, 25, 110, 105]
        images = synthetic_scene((LEFT, RIGHT), (0, 18))
        detections = {
            outlier: [
                {"bbox_xyxy": outlier_box, "confidence": 0.30, "status": "unidentified"}
            ],
            images[0]: [
                {"bbox_xyxy": list(box), "confidence": 0.90, "status": "unidentified"}
                for box in (LEFT, RIGHT)
            ],
            images[1]: [
                {
                    "bbox_xyxy": pan(box, 18),
                    "confidence": 0.90,
                    "status": "unidentified",
                }
                for box in (LEFT, RIGHT)
            ],
        }
        with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp))) as client:
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            with patch(
                "claim_agent.detection.detect_frame",
                side_effect=lambda data: (detections[data], []),
            ):
                frames = []
                for idx, data in enumerate([outlier, *images]):
                    frame = (
                        client.post(
                            base + "/frames",
                            data={
                                "captured_at": (
                                    EPOCH + timedelta(seconds=idx)
                                ).isoformat()
                            },
                            files={"image": ("synthetic.png", data, "image/png")},
                        )
                        .raise_for_status()
                        .json()
                    )
                    client.post(base + "/analysis/" + frame["id"]).raise_for_status()
                    frames.append(frame)
                client.post(
                    base + "/complete",
                    json={
                        "ended_at": (EPOCH + timedelta(seconds=3)).isoformat(),
                        "duration_s": 3,
                    },
                ).raise_for_status()
                reconciled = client.post(base + "/reconcile").raise_for_status().json()
        self.assertEqual(len(reconciled["books"]), 2)
        self.assertEqual(
            [len(book["observations"]) for book in reconciled["books"]], [2, 2]
        )
        held = [
            row
            for row in reconciled["review_queue"]
            if "Frame overlap could not be verified" in row["reason"]
        ]
        self.assertEqual(
            [row["evidence"] for row in held],
            [{"frame_ref": frames[0]["frame_ref"], "bbox_xyxy": outlier_box}],
        )
