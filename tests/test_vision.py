"""Mocked unit tests for Gemini Vision recognition, validation, caching and fallback."""

import json
import os
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from test_evidence import SWEEP
from test_reconciliation import EPOCH, LEFT, RIGHT, pan, synthetic_scene

from claim_agent.api import create_app
from claim_agent.india_sources import Offer
from claim_agent.models import Frame
from claim_agent.vision import (
    RateLimiter,
    _reset_readiness_cache,
    norm_box_to_pixels,
    select_representative_frames,
    validate_frame_response,
    vision_fallback_model,
    vision_fallback_models,
    vision_max_concurrency,
    vision_max_frames,
    vision_model,
    vision_rpm,
)

NOVEL = "The Alchemist"
PRICE_TIME = datetime(2026, 1, 2, 12, 30, tzinfo=UTC)


def solid_book_image(width: int = 800, height: int = 600, label: str = "A") -> bytes:
    img = Image.new("RGB", (width, height), "#f2efe9")
    draw = ImageDraw.Draw(img)
    draw.rectangle((80, 100, 220, 480), fill="#883322", outline="#111111", width=3)
    draw.rectangle((230, 90, 370, 490), fill="#224466", outline="#111111", width=3)
    for y in range(120, 460, 36):
        draw.line((95, y, 205, y), fill="#f5e6c8", width=4)
        draw.line((245, y, 355, y), fill="#f5e6c8", width=4)
    draw.text((100, 140), label, fill="white")
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def to_norm(box: tuple[int, int, int, int], width: int, height: int) -> list[int]:
    x1, y1, x2, y2 = box
    return [
        round(y1 * 1000 / height),
        round(x1 * 1000 / width),
        round(y2 * 1000 / height),
        round(x2 * 1000 / width),
    ]


def _make_frame(
    index: int, ref: str = "frames/f1.jpg", width: int = 1080, height: int = 1920
) -> Frame:
    from uuid import uuid4

    return Frame(
        id=uuid4(),
        frame_ref=ref,
        captured_at=EPOCH + timedelta(seconds=index),
        media_type="image/jpeg",
        width_px=width,
        height_px=height,
        sha256="a" * 64,
    )


class VisionValidationTest(unittest.TestCase):
    def test_box_normalization_rejects_malformed_oob_and_degenerate_boxes(self):
        self.assertEqual(
            norm_box_to_pixels([100, 200, 500, 400], 1000, 2000), (200, 200, 400, 1000)
        )
        self.assertIsNone(norm_box_to_pixels([-50, 0, 500, 500], 1000, 2000))
        self.assertIsNone(norm_box_to_pixels([0, 0, 1200, 500], 1000, 2000))
        self.assertIsNone(norm_box_to_pixels([300, 200, 300, 400], 1000, 2000))
        self.assertIsNone(norm_box_to_pixels([0, 0, 1000, 1000], 1000, 2000))
        self.assertIsNone(norm_box_to_pixels([10, 10, 12, 12], 1000, 2000))
        self.assertIsNone(norm_box_to_pixels([float("nan"), 10, 50, 50], 1000, 2000))

    def test_validate_frame_response_grounds_titles_dedupes_exact_and_routes_appraisal(
        self,
    ):
        img = solid_book_image(800, 600)
        frame = _make_frame(0, ref="frames/saved.jpg", width=800, height=600)
        payload = {
            "books": [
                {
                    "box_2d": [150, 100, 800, 275],
                    "title": "The Alchemist",
                    "author": "Paulo Coelho",
                    "publisher": None,
                    "edition": None,
                    "isbn": "978-0-06-231500-7",
                    "verbatim_text": "Paulo Coelho THE ALCHEMIST",
                    "status": "identified",
                    "uncertainty_reason": None,
                },
                {
                    # Exact duplicate emission (~IoU 0.99) without author: suppressed cleanly
                    "box_2d": [152, 101, 800, 274],
                    "title": "The Alchemist",
                    "author": None,
                    "publisher": None,
                    "edition": None,
                    "isbn": None,
                    "verbatim_text": "THE ALCHEMIST",
                    "status": "identified",
                    "uncertainty_reason": None,
                },
                {
                    # Adjacent narrow book with hallucinated title not in verbatim_text
                    "box_2d": [150, 285, 810, 460],
                    "title": "Hallucinated Secret History",
                    "author": None,
                    "publisher": None,
                    "edition": None,
                    "isbn": "bad-isbn-12",
                    "verbatim_text": "blurred dots unreadable",
                    "status": "identified",
                    "uncertainty_reason": None,
                },
                {
                    # Rare/signed copy stays needs_appraisal
                    "box_2d": [150, 470, 810, 600],
                    "title": "Dune",
                    "author": "Frank Herbert",
                    "publisher": None,
                    "edition": "Signed Copy 1965",
                    "isbn": None,
                    "verbatim_text": "DUNE Frank Herbert Signed Copy",
                    "status": "identified",
                    "uncertainty_reason": None,
                },
                {
                    # Out-of-bounds box discarded into review
                    "box_2d": [100, -100, 800, 200],
                    "title": "Bogus",
                    "author": None,
                    "publisher": None,
                    "edition": None,
                    "isbn": None,
                    "verbatim_text": "Bogus",
                    "status": "identified",
                    "uncertainty_reason": None,
                },
            ]
        }
        proposals, reviews = validate_frame_response(
            json.dumps(payload), frame, img, "gemini-3.6-flash", 120.5
        )
        self.assertEqual(len(proposals), 3)
        self.assertEqual(proposals[0].title, "The Alchemist")
        self.assertEqual(proposals[0].author, "Paulo Coelho")
        self.assertEqual(proposals[0].isbn, "9780062315007")
        self.assertEqual(proposals[0].box.frame_ref, "frames/saved.jpg")
        self.assertEqual(proposals[1].status, "unidentified")
        self.assertIsNone(proposals[1].title)
        self.assertIsNone(proposals[1].isbn)
        self.assertEqual(proposals[2].status, "needs_appraisal")
        self.assertTrue(any("Discarded malformed" in r.reason for r in reviews))

    def test_select_representative_frames_prefers_sharp_spanning_windows(self):
        img = solid_book_image(800, 600)
        items = [
            (
                _make_frame(i, ref=f"frames/f{i}.jpg", width=800, height=600),
                {
                    "quality": {
                        "blurred": i % 2 == 0,
                        "sharpness": 120.0 if i % 2 == 0 else 500.0 + i,
                    },
                    "books": [{"bbox_xyxy": (80, 100, 220, 480)}] if i % 3 == 1 else [],
                },
                img,
            )
            for i in range(12)
        ]
        selected = select_representative_frames(items, budget=4)
        self.assertEqual(len(selected), 4)
        self.assertTrue(all(not a["quality"]["blurred"] for _, a, _ in selected))


class VisionPipelineIntegrationTest(unittest.TestCase):
    def _upload(self, client, base: str, idx: int, data: bytes, yolo_boxes: list):
        with patch(
            "claim_agent.detection.detect_frame",
            return_value=(
                [
                    {"bbox_xyxy": box, "confidence": 0.85, "status": "unidentified"}
                    for box in yolo_boxes
                ],
                [],
            ),
        ):
            frame = (
                client.post(
                    base + "/frames",
                    data={"captured_at": (EPOCH + timedelta(seconds=idx)).isoformat()},
                    files={"image": (f"f{idx}.jpg", data, "image/jpeg")},
                )
                .raise_for_status()
                .json()
            )
            client.post(base + "/analysis/" + frame["id"]).raise_for_status()
        return frame

    def test_adjacent_identical_titles_and_unreadable_books_preserved_across_frames(
        self,
    ):
        img1, img2 = synthetic_scene((LEFT, RIGHT), (0, 18))
        b1_l = to_norm(LEFT, 192, 128)
        b1_r = to_norm(RIGHT, 192, 128)
        b2_l = to_norm(tuple(pan(LEFT, 18)), 192, 128)
        b2_r = to_norm(tuple(pan(RIGHT, 18)), 192, 128)
        b_stack_top = [780, 10, 920, 200]

        responses = {
            img1: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": b1_l,
                            "title": None,
                            "author": None,
                            "verbatim_text": None,
                            "status": "unidentified",
                            "uncertainty_reason": "Angled blur on copy 1",
                        },
                        {
                            "box_2d": b1_r,
                            "title": "The Alchemist",
                            "author": "Paulo Coelho",
                            "verbatim_text": "Paulo Coelho The Alchemist",
                            "status": "identified",
                            "uncertainty_reason": None,
                        },
                        {
                            "box_2d": b_stack_top,
                            "title": None,
                            "author": None,
                            "verbatim_text": "blurred",
                            "status": "unidentified",
                            "uncertainty_reason": "Unreadable narrow spine",
                        },
                    ]
                }
            ),
            img2: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": b2_l,
                            "title": "The Alchemist",
                            "author": "Paulo Coelho",
                            "verbatim_text": "Paulo Coelho The Alchemist",
                            "status": "identified",
                            "uncertainty_reason": None,
                        },
                        {
                            "box_2d": b2_r,
                            "title": "The Alchemist",
                            "author": "Paulo Coelho",
                            "verbatim_text": "Paulo Coelho The Alchemist",
                            "status": "identified",
                            "uncertainty_reason": None,
                        },
                    ]
                }
            ),
        }

        with (
            TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                GOOGLE_API_KEY="test-key",
                GEMINI_VISION_MODEL="gemini-3.6-flash",
                GEMINI_VISION_RPM="60",
            ),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=lambda data, **_: (responses[data], {"total_tokens": 500}),
            ),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            f1 = self._upload(client, base, 0, img1, [LEFT, RIGHT])
            f2 = self._upload(client, base, 1, img2, [pan(LEFT, 18), pan(RIGHT, 18)])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=5)).isoformat(),
                    "duration_s": 5.0,
                },
            ).raise_for_status()
            rec = client.post(base + "/reconcile").raise_for_status().json()
            self.assertEqual(len(rec["books"]), 3)
            identified = [b for b in rec["books"] if b["status"] == "identified"]
            unidentified = [b for b in rec["books"] if b["status"] == "unidentified"]
            self.assertEqual(len(identified), 2)
            self.assertEqual(len(unidentified), 1)
            self.assertTrue(all(b["title"] == "The Alchemist" for b in identified))
            self.assertTrue(
                all(
                    b["spine_reading"]["engine"] == "Gemini Vision"
                    for b in rec["books"]
                )
            )
            self.assertEqual({b["frame_ref"] for b in rec["books"]}, {f1["frame_ref"]})
            self.assertTrue(
                any(
                    len(b["observations"]) == 2
                    and any(
                        o["frame_ref"] == f2["frame_ref"] for o in b["observations"]
                    )
                    for b in identified
                )
            )

    def test_unaligned_singleton_same_title_not_deduplicated_while_multi_book_zoom_links(
        self,
    ):
        img1 = solid_book_image(800, 600, "S1")
        img2 = solid_book_image(960, 540, "S2")
        img3 = solid_book_image(640, 480, "S3")
        responses = {
            img1: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [150, 100, 800, 260],
                            "title": "Book Alpha",
                            "author": "Author One",
                            "verbatim_text": "Book Alpha Author One",
                            "status": "identified",
                        },
                        {
                            "box_2d": [150, 290, 800, 450],
                            "title": "Book Beta",
                            "author": "Author Two",
                            "verbatim_text": "Book Beta Author Two",
                            "status": "identified",
                        },
                    ]
                }
            ),
            # Completely scaled/cropped view of the SAME 2 adjacent books (zero ORB match due to size/draw differences)
            img2: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [120, 180, 860, 390],
                            "title": "Book Alpha",
                            "author": "Author One",
                            "verbatim_text": "Book Alpha Author One",
                            "status": "identified",
                        },
                        {
                            "box_2d": [120, 420, 860, 620],
                            "title": "Book Beta",
                            "author": "Author Two",
                            "verbatim_text": "Book Beta Author Two",
                            "status": "identified",
                        },
                    ]
                }
            ),
            # Different shelf containing a second copy of Book Alpha alone -> MUST remain distinct
            img3: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [200, 500, 850, 720],
                            "title": "Book Alpha",
                            "author": "Author One",
                            "verbatim_text": "Book Alpha Author One",
                            "status": "identified",
                        },
                    ]
                }
            ),
        }

        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, GOOGLE_API_KEY="test-key", GEMINI_VISION_RPM="60"),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=lambda data, **_: (responses[data], {}),
            ),
            patch("claim_agent.reconciliation.project_tracks", return_value=None),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            self._upload(client, base, 0, img1, [(80, 100, 200, 480)])
            self._upload(client, base, 1, img2, [(180, 70, 370, 460)])
            self._upload(client, base, 2, img3, [(320, 96, 460, 408)])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=5)).isoformat(),
                    "duration_s": 5.0,
                },
            ).raise_for_status()
            rec = client.post(base + "/reconcile").raise_for_status().json()
            self.assertEqual(len(rec["books"]), 3)
            alphas = [b for b in rec["books"] if b["title"] == "Book Alpha"]
            self.assertEqual(len(alphas), 2)

    def test_quota_429_zero_success_falls_back_to_yolo_and_tesseract(self):
        (img,) = synthetic_scene((LEFT,), (0,))
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, GOOGLE_API_KEY="test-key", GEMINI_VISION_RPM="60"),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=RuntimeError("429 RESOURCE_EXHAUSTED"),
            ),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            self._upload(client, base, 0, img, [LEFT])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=5)).isoformat(),
                    "duration_s": 5.0,
                },
            ).raise_for_status()
            rec = client.post(base + "/reconcile").raise_for_status().json()
            self.assertEqual(len(rec["books"]), 1)
            self.assertEqual(rec["books"][0]["status"], "unidentified")
            self.assertTrue(any("429" in r["reason"] for r in rec["review_queue"]))

    def test_quota_429_mid_sweep_preserves_partial_vision_and_cache_reuses_sha256(self):
        img1 = solid_book_image(800, 600, "One")
        img2 = solid_book_image(800, 600, "Two")
        calls = 0

        def fake_vision(data, *, model, api_key, timeout_s):
            nonlocal calls
            calls += 1
            if data == img1:
                return (
                    json.dumps(
                        {
                            "books": [
                                {
                                    "box_2d": [150, 100, 800, 300],
                                    "title": "Partial Success Book",
                                    "author": None,
                                    "verbatim_text": "Partial Success Book",
                                    "status": "identified",
                                }
                            ]
                        }
                    ),
                    {"total_tokens": 200},
                )
            raise RuntimeError("429 RESOURCE_EXHAUSTED")

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch.dict(
                    os.environ,
                    GOOGLE_API_KEY="test-key",
                    GEMINI_VISION_MODEL="model-a",
                    GEMINI_VISION_FALLBACK_MODEL="",
                    GEMINI_VISION_CONCURRENCY="1",
                    GEMINI_VISION_RPM="60",
                ),
                patch(
                    "claim_agent.vision.generate_frame_vision_json",
                    side_effect=fake_vision,
                ),
                TestClient(create_app(root)) as client,
            ):
                s1 = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
                b1 = "/api/sweeps/" + s1["id"]
                self._upload(client, b1, 0, img1, [])
                self._upload(client, b1, 1, img2, [])
                client.post(
                    b1 + "/complete",
                    json={
                        "ended_at": (EPOCH + timedelta(seconds=5)).isoformat(),
                        "duration_s": 5.0,
                    },
                ).raise_for_status()
                rec1 = client.post(b1 + "/reconcile").raise_for_status().json()
                self.assertEqual(len(rec1["books"]), 1)
                self.assertEqual(rec1["books"][0]["title"], "Partial Success Book")
                self.assertTrue(
                    any(
                        "1/2 representative frames" in r["reason"]
                        for r in rec1["review_queue"]
                    )
                )
                self.assertEqual(calls, 2)

                # Replay same single frame on a second sweep -> MUST hit SQLite cache (calls stays 2)
                s2 = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
                b2 = "/api/sweeps/" + s2["id"]
                self._upload(client, b2, 0, img1, [])
                client.post(
                    b2 + "/complete",
                    json={
                        "ended_at": (EPOCH + timedelta(seconds=3)).isoformat(),
                        "duration_s": 3.0,
                    },
                ).raise_for_status()
                rec2 = client.post(b2 + "/reconcile").raise_for_status().json()
                self.assertEqual(len(rec2["books"]), 1)
                self.assertEqual(calls, 2)

                # Changing GEMINI_VISION_MODEL invalidates cache cleanly
                with patch.dict(os.environ, GEMINI_VISION_MODEL="model-b"):
                    s3 = (
                        client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
                    )
                    b3 = "/api/sweeps/" + s3["id"]
                    self._upload(client, b3, 0, img1, [])
                    client.post(
                        b3 + "/complete",
                        json={
                            "ended_at": (EPOCH + timedelta(seconds=3)).isoformat(),
                            "duration_s": 3.0,
                        },
                    ).raise_for_status()
                    client.post(b3 + "/reconcile").raise_for_status()
                    self.assertEqual(calls, 3)

    def test_end_to_end_vision_pricing_appraisal_and_spoken_summary(self):
        img = solid_book_image(960, 540, "Mix")
        payload = json.dumps(
            {
                "books": [
                    {
                        "box_2d": [150, 100, 800, 260],
                        "title": NOVEL,
                        "author": "Paulo Coelho",
                        "verbatim_text": f"Paulo Coelho {NOVEL}",
                        "status": "identified",
                    },
                    {
                        "box_2d": [150, 300, 800, 460],
                        "title": "Dune",
                        "author": "Frank Herbert",
                        "edition": "Signed Edition",
                        "verbatim_text": "Dune Signed Edition",
                        "status": "identified",
                    },
                    {
                        "box_2d": [150, 500, 800, 620],
                        "title": None,
                        "author": None,
                        "verbatim_text": None,
                        "status": "unidentified",
                        "uncertainty_reason": "Worn blank spine",
                    },
                ]
            }
        )
        new_offer = Offer(
            title=NOVEL,
            binding="Paperback",
            language="English",
            isbn="9780062315007",
            publisher=None,
            amount=Decimal(350),
            condition="new",
            seller="Bookscape",
            url="https://bookscape.com/product/alchemist",
            retrieved_at=PRICE_TIME,
        )
        used_offer = Offer(
            title=NOVEL,
            binding="Paperback",
            language="English",
            isbn="9780062315007",
            publisher=None,
            amount=Decimal(149),
            condition="used",
            seller="Bookchor",
            url="https://www.bookchor.com/book/alchemist",
            retrieved_at=PRICE_TIME,
        )

        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, GOOGLE_API_KEY="test-key", GEMINI_VISION_RPM="60"),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                return_value=(payload, {"total_tokens": 400}),
            ),
            patch("claim_agent.pricing.new_offers", return_value=[new_offer]),
            patch("claim_agent.pricing.used_offers", return_value=[used_offer]),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            self._upload(client, base, 0, img, [])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=5)).isoformat(),
                    "duration_s": 5.0,
                },
            ).raise_for_status()
            client.post(base + "/reconcile").raise_for_status()
            client.post(base + "/identify").raise_for_status()
            client.post(base + "/price").raise_for_status()
            packet = client.get(base + "/packet").raise_for_status().json()
            summary = client.get(base + "/summary").raise_for_status().json()["summary"]
            self.assertEqual(packet["totals"]["book_count"], 3)
            self.assertEqual(packet["totals"]["books_identified"], 1)
            self.assertEqual(packet["totals"]["books_unidentified"], 1)
            self.assertEqual(packet["totals"]["books_replacement_cost"], 350.0)
            self.assertEqual(packet["totals"]["books_used_value"], 149.0)
            self.assertEqual(packet["totals"]["excluded_from_totals"], 2)
            self.assertIn("Books: 3 physical, 1 identified, 1 unidentified.", summary)
            self.assertIn("INR 350.00", summary)
            self.assertIn(
                "2 inventory lines are excluded from financial totals.", summary
            )
            with ZipFile(
                BytesIO(client.get(base + "/export").raise_for_status().content)
            ) as archive:
                exported = json.loads(archive.read("claim_packet.json"))
            self.assertEqual(exported["totals"], packet["totals"])

    def test_distant_specks_and_edge_slivers_held_while_zoom_secondary_merges(self):
        img1 = solid_book_image(1000, 1000, "Wide")
        img2 = solid_book_image(1000, 1000, "Zoom")
        responses = {
            img1: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [100, 200, 500, 350],
                            "title": "Book One",
                            "author": "Author A",
                            "verbatim_text": "Book One Author A",
                            "status": "identified",
                        },
                        {
                            "box_2d": [100, 400, 500, 550],
                            "title": "Book Two",
                            "author": "Author B",
                            "verbatim_text": "Book Two Author B",
                            "status": "identified",
                        },
                        {
                            "box_2d": [100, 600, 500, 750],
                            "title": None,
                            "verbatim_text": "MPS-001 BOOK-2",
                            "status": "unidentified",
                            "uncertainty_reason": "Course guide",
                        },
                        {
                            # Border sliver with no text -> MUST be held in review
                            "box_2d": [200, 960, 700, 1000],
                            "title": None,
                            "verbatim_text": None,
                            "status": "unidentified",
                        },
                        {
                            # Distant tiny speck with no text -> MUST be held in review
                            "box_2d": [850, 100, 930, 160],
                            "title": None,
                            "verbatim_text": None,
                            "status": "unidentified",
                        },
                    ],
                    "items": [],
                }
            ),
            img2: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [50, 100, 900, 320],
                            "title": "Book One",
                            "author": "Author A",
                            "verbatim_text": "Book One Author A",
                            "status": "identified",
                        },
                        {
                            "box_2d": [50, 360, 900, 580],
                            "title": "Book Two",
                            "author": "Author B",
                            "verbatim_text": "Book Two Author B",
                            "status": "identified",
                        },
                        {
                            "box_2d": [40, 620, 920, 860],
                            "title": None,
                            "verbatim_text": "BOOK-2",
                            "status": "unidentified",
                            "uncertainty_reason": "Cropped code",
                        },
                    ],
                    "items": [],
                }
            ),
        }
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, GOOGLE_API_KEY="test-key", GEMINI_VISION_RPM="60"),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=lambda data, **_: (responses[data], {}),
            ),
            patch("claim_agent.reconciliation.project_tracks", return_value=None),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            self._upload(client, base, 0, img1, [])
            self._upload(client, base, 1, img2, [])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=5)).isoformat(),
                    "duration_s": 5.0,
                },
            ).raise_for_status()
            rec = client.post(base + "/reconcile").raise_for_status().json()
            self.assertEqual(len(rec["books"]), 3)
            self.assertTrue(any("clipped" in r["reason"] for r in rec["review_queue"]))
            self.assertTrue(
                any("Distant small" in r["reason"] for r in rec["review_queue"])
            )
            unid = next(b for b in rec["books"] if b["status"] == "unidentified")
            self.assertEqual(len(unid["observations"]), 2)

    def test_gemini_non_book_items_recognized_tracked_and_appraised(self):
        img1, img2 = synthetic_scene((LEFT, RIGHT), (0, 18))
        b_item_chair = [100, 100, 750, 350]
        b_item_art = [120, 600, 500, 880]
        b_item_chair_pan = [100, 10, 750, 260]
        b_item_laptop = [450, 420, 820, 720]
        responses = {
            img1: json.dumps(
                {
                    "books": [],
                    "items": [
                        {
                            "box_2d": b_item_chair,
                            "category": "office chair",
                            "description": "Black mesh task chair",
                            "material": "mesh and plastic",
                            "brand_model": None,
                            "verbatim_text": "7B-120",
                            "condition_note": "Minor armrest scuff",
                            "uncertainty_reason": None,
                            "needs_appraisal": False,
                        },
                        {
                            "box_2d": b_item_art,
                            "category": "painting",
                            "description": "Framed landscape oil painting",
                            "material": "canvas and wood",
                            "brand_model": None,
                            "verbatim_text": None,
                            "condition_note": None,
                            "uncertainty_reason": "Artist signature illegible.",
                            "needs_appraisal": True,
                        },
                    ],
                }
            ),
            img2: json.dumps(
                {
                    "books": [],
                    "items": [
                        {
                            "box_2d": b_item_chair_pan,
                            "category": "chair",
                            "description": "Black mesh task chair",
                            "brand_model": None,
                            "verbatim_text": "7B-120",
                            "needs_appraisal": False,
                        },
                        {
                            "box_2d": b_item_laptop,
                            "category": "laptop",
                            "description": "Silver laptop",
                            "brand_model": "HP",
                            "verbatim_text": "HP",
                            "needs_appraisal": False,
                        },
                    ],
                }
            ),
        }
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, GOOGLE_API_KEY="test-key", GEMINI_VISION_RPM="60"),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=lambda data, **_: (responses[data], {}),
            ),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            self._upload(client, base, 0, img1, [])
            self._upload(client, base, 1, img2, [])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=5)).isoformat(),
                    "duration_s": 5.0,
                },
            ).raise_for_status()
            client.post(base + "/reconcile").raise_for_status()
            detected = client.post(base + "/detect-items").raise_for_status().json()
            priced = client.post(base + "/price-items").raise_for_status().json()
            categories = [it["category"] for it in priced["items"]]
            self.assertEqual(categories, ["chair", "artwork", "laptop"])
            chair, art, laptop = priced["items"]
            self.assertEqual(chair["category_source"], "Gemini Vision")
            self.assertEqual(len(chair["observations"]), 2)
            self.assertEqual(chair["condition_note"], "Minor armrest scuff")
            self.assertEqual(art["status"], "needs_appraisal")
            self.assertEqual(laptop["brand_model"], "HP")
            self.assertEqual(laptop["dimensions_cm"], {"w": None, "h": None, "d": None})
            self.assertEqual(len(detected["items"]), 3)

    def test_concurrent_pricing_handles_many_books_and_reuses_offer_cache(self):
        import time

        img = solid_book_image(960, 540, "Concurrent")
        titles = [f"Test Book {i}" for i in range(6)]
        books_payload = [
            {
                "box_2d": [100, 60 + i * 140, 850, 170 + i * 140],
                "title": t,
                "author": "Test Author",
                "verbatim_text": f"{t} Test Author",
                "status": "identified",
            }
            for i, t in enumerate(titles)
        ]
        # Add a second distinct copy of Test Book 0 to exercise in-sweep offer cache
        books_payload.append(
            {
                "box_2d": [100, 910, 850, 980],
                "title": titles[0],
                "author": "Test Author",
                "verbatim_text": f"{titles[0]} Test Author",
                "status": "identified",
            }
        )
        payload = json.dumps({"books": books_payload, "items": []})
        lookup_calls = 0

        def slow_new_offers(query, title_matches, deadline):
            nonlocal lookup_calls
            lookup_calls += 1
            time.sleep(0.25)
            matched = next(t for t in titles if t.casefold() == query)
            return [
                Offer(
                    title=matched,
                    binding="Paperback",
                    language="English",
                    isbn="9780062315007",
                    publisher=None,
                    amount=Decimal(250),
                    condition="new",
                    seller="Bookscape",
                    url="https://bookscape.com/product/test",
                    retrieved_at=PRICE_TIME,
                )
            ]

        def slow_used_offers(query, isbn, title_matches, deadline):
            time.sleep(0.25)
            matched = next(
                t
                for t in titles
                if t.casefold().replace(" ", "") in query.replace(" ", "")
            )
            return [
                Offer(
                    title=matched,
                    binding="Paperback",
                    language="English",
                    isbn="9780062315007",
                    publisher=None,
                    amount=Decimal(110),
                    condition="used",
                    seller="Bookchor",
                    url="https://www.bookchor.com/book/9780062315007/test",
                    retrieved_at=PRICE_TIME,
                )
            ]

        with (
            TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                GOOGLE_API_KEY="test-key",
                GEMINI_VISION_RPM="60",
                PRICING_CONCURRENCY="3",
                PRICING_DEADLINE_S="30",
                PRICING_PER_ITEM_TIMEOUT_S="10",
            ),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                return_value=(payload, {}),
            ),
            patch("claim_agent.pricing.new_offers", side_effect=slow_new_offers),
            patch("claim_agent.pricing.used_offers", side_effect=slow_used_offers),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            self._upload(client, base, 0, img, [])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=5)).isoformat(),
                    "duration_s": 5.0,
                },
            ).raise_for_status()
            client.post(base + "/reconcile").raise_for_status()
            client.post(base + "/identify").raise_for_status()
            val = client.post(base + "/price").raise_for_status().json()
            self.assertEqual(len(val["books"]), 7)
            self.assertTrue(
                all(b["replacement_cost"]["amount"] == 250.0 for b in val["books"])
            )
            self.assertLessEqual(lookup_calls, 7)
            self.assertLess(val["processing_ms"], 3000.0)

    def test_default_vision_config_and_rate_limiter_spaces_requests_including_retries(
        self,
    ):
        clean_env = {
            k: v for k, v in os.environ.items() if not k.startswith("GEMINI_VISION_")
        }
        clean_env["GOOGLE_API_KEY"] = "test-key"
        with patch.dict(os.environ, clean_env, clear=True):
            self.assertEqual(vision_model(), "gemini-3.6-flash")
            self.assertEqual(vision_fallback_model(), "gemini-3.1-flash-lite")
            self.assertEqual(
                vision_fallback_models(),
                ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite"),
            )
            self.assertEqual(vision_max_frames(), 6)
            self.assertEqual(vision_max_concurrency(), 1)
            self.assertEqual(vision_rpm(), 4.0)
            limiter = RateLimiter(vision_rpm())
            self.assertEqual(limiter._min_interval, 15.0)

            now = 0.0
            call_times: list[float] = []
            sleep_durations: list[float] = []
            img1 = solid_book_image(800, 600, "R1")
            img2 = solid_book_image(800, 600, "R2")

            def fake_monotonic() -> float:
                return now

            def fake_sleep(seconds: float) -> None:
                nonlocal now
                sleep_durations.append(seconds)
                now += max(0.0, seconds)

            payload_1 = json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [150, 100, 800, 300],
                            "title": "Deep Work",
                            "author": "Cal Newport",
                            "verbatim_text": "Deep Work Cal Newport",
                            "status": "identified",
                        }
                    ],
                    "items": [],
                }
            )
            payload_2 = json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [150, 320, 800, 520],
                            "title": "Clean Code",
                            "author": "Robert Martin",
                            "verbatim_text": "Clean Code Robert Martin",
                            "status": "identified",
                        }
                    ],
                    "items": [],
                }
            )

            def fake_vision(data, *, model, api_key, timeout_s):
                nonlocal now
                call_times.append(now)
                if len(call_times) == 1:
                    now += 1.5
                    raise TimeoutError("transient upstream timeout")
                now += 2.0
                return (payload_1 if data == img1 else payload_2), {"total_tokens": 300}

            with (
                TemporaryDirectory() as tmp,
                patch("claim_agent.vision.monotonic", side_effect=fake_monotonic),
                patch("claim_agent.vision.sleep", side_effect=fake_sleep),
                patch(
                    "claim_agent.vision.generate_frame_vision_json",
                    side_effect=fake_vision,
                ),
                TestClient(create_app(Path(tmp))) as client,
            ):
                sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
                base = "/api/sweeps/" + sweep["id"]
                self._upload(client, base, 0, img1, [(80, 100, 220, 480)])
                self._upload(client, base, 1, img2, [(230, 90, 370, 490)])
                client.post(
                    base + "/complete",
                    json={
                        "ended_at": (EPOCH + timedelta(seconds=6)).isoformat(),
                        "duration_s": 6.0,
                    },
                ).raise_for_status()
                rec = client.post(base + "/reconcile").raise_for_status().json()
                self.assertEqual(len(rec["books"]), 2)
                self.assertEqual(len(call_times), 3)
                intervals = [b - a for a, b in pairwise(call_times)]
                self.assertTrue(
                    all(gap >= 15.0 for gap in intervals),
                    f"Expected >= 15.0s intervals including retry, got {call_times}",
                )
                self.assertEqual(call_times, [0.0, 15.0, 30.0])
                self.assertTrue(any(d >= 13.0 for d in sleep_durations))

    def test_quota_transitions_once_to_fallback_records_actual_models_and_uses_separate_rate_limits(
        self,
    ):
        clean_env = {
            k: v for k, v in os.environ.items() if not k.startswith("GEMINI_VISION_")
        }
        clean_env["GOOGLE_API_KEY"] = "test-key"
        clean_env["GEMINI_VISION_FALLBACK_MODEL"] = "gemini-3.1-flash-lite"
        img1 = solid_book_image(800, 600, "FB1")
        img2 = solid_book_image(800, 600, "FB2")
        img3 = solid_book_image(800, 600, "FB3")
        now = 0.0
        calls: list[tuple[str, bytes, float]] = []

        def fake_monotonic() -> float:
            return now

        def fake_sleep(seconds: float) -> None:
            nonlocal now
            now += max(0.0, seconds)

        payloads = {
            img1: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [120, 100, 800, 280],
                            "title": "Deep Work",
                            "author": "Cal Newport",
                            "verbatim_text": "Deep Work Cal Newport",
                            "status": "identified",
                        }
                    ],
                    "items": [
                        {
                            "box_2d": [550, 650, 820, 850],
                            "category": "cup",
                            "verbatim_text": None,
                        }
                    ],
                }
            ),
            img2: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [120, 300, 800, 480],
                            "title": "Clean Code",
                            "author": "Robert Martin",
                            "verbatim_text": "Clean Code Robert Martin",
                            "status": "identified",
                        }
                    ],
                    "items": [
                        {
                            "box_2d": [650, 520, 860, 720],
                            "category": "computer mouse",
                            "verbatim_text": None,
                        }
                    ],
                }
            ),
            img3: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [120, 520, 800, 700],
                            "title": "The Alchemist",
                            "author": "Paulo Coelho",
                            "verbatim_text": "The Alchemist Paulo Coelho",
                            "status": "identified",
                        }
                    ],
                    "items": [],
                }
            ),
        }

        def fake_vision(data, *, model, api_key, timeout_s):
            nonlocal now
            calls.append((model, data, now))
            if model == "gemini-3.6-flash" and data == img2:
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            now += 1.0
            return payloads[data], {"total_tokens": 250}

        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, clean_env, clear=True),
            patch("claim_agent.vision.monotonic", side_effect=fake_monotonic),
            patch("claim_agent.vision.sleep", side_effect=fake_sleep),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=fake_vision,
            ),
            patch("claim_agent.reconciliation.project_tracks", return_value=None),
            patch("claim_agent.items.project_tracks", return_value=None),
            TestClient(create_app(Path(tmp))) as client,
        ):
            s1 = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            b1 = "/api/sweeps/" + s1["id"]
            self._upload(client, b1, 0, img1, [(80, 70, 224, 480)])
            self._upload(client, b1, 1, img2, [(240, 70, 384, 480)])
            self._upload(client, b1, 2, img3, [(416, 70, 560, 480)])
            client.post(
                b1 + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=10)).isoformat(),
                    "duration_s": 10.0,
                },
            ).raise_for_status()
            rec = client.post(b1 + "/reconcile").raise_for_status().json()
            det = client.post(b1 + "/detect-items").raise_for_status().json()

            self.assertEqual(
                [(m, t) for m, _, t in calls],
                [
                    ("gemini-3.6-flash", 0.0),
                    ("gemini-3.6-flash", 15.0),
                    ("gemini-3.1-flash-lite", 15.0),
                    ("gemini-3.1-flash-lite", 30.0),
                ],
            )
            by_title = {b["title"]: b for b in rec["books"]}
            self.assertEqual(
                by_title["Deep Work"]["spine_reading"]["model"], "gemini-3.6-flash"
            )
            self.assertEqual(
                by_title["Deep Work"]["observations"][0]["model"], "gemini-3.6-flash"
            )
            self.assertEqual(
                by_title["Clean Code"]["spine_reading"]["model"],
                "gemini-3.1-flash-lite",
            )
            self.assertEqual(
                by_title["The Alchemist"]["observations"][0]["model"],
                "gemini-3.1-flash-lite",
            )
            by_cat = {it["category"]: it for it in det["items"]}
            self.assertEqual(by_cat["cup"]["model"], "gemini-3.6-flash")
            self.assertEqual(
                by_cat["cup"]["observations"][0]["model"], "gemini-3.6-flash"
            )
            self.assertEqual(by_cat["computer mouse"]["model"], "gemini-3.1-flash-lite")
            self.assertTrue(
                any("gemini-3.1-flash-lite" in r["reason"] for r in rec["review_queue"])
            )

    def test_exhausted_primary_and_fallback_avoid_retries_and_warn_cleanly(self):
        img1 = solid_book_image(800, 600, "EX1")
        img2 = solid_book_image(800, 600, "EX2")
        img3 = solid_book_image(800, 600, "EX3")
        calls: list[tuple[str, bytes]] = []

        def fake_vision(data, *, model, api_key, timeout_s):
            calls.append((model, data))
            if model == "gemini-3.6-flash" and data == img1:
                return (
                    json.dumps(
                        {
                            "books": [
                                {
                                    "box_2d": [120, 100, 800, 300],
                                    "title": "Surviving Primary Book",
                                    "author": None,
                                    "verbatim_text": "Surviving Primary Book",
                                    "status": "identified",
                                }
                            ],
                            "items": [],
                        }
                    ),
                    {},
                )
            raise RuntimeError("429 RESOURCE_EXHAUSTED")

        with (
            TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                GOOGLE_API_KEY="test-key",
                GEMINI_VISION_MODEL="gemini-3.6-flash",
                GEMINI_VISION_FALLBACK_MODEL="gemini-3.8-flash",
                GEMINI_VISION_CONCURRENCY="1",
                GEMINI_VISION_RPM="60",
            ),
            patch("claim_agent.vision.sleep", return_value=None),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=fake_vision,
            ),
            TestClient(create_app(Path(tmp))) as client,
        ):
            s1 = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + s1["id"]
            self._upload(client, base, 0, img1, [(80, 70, 240, 480)])
            self._upload(client, base, 1, img2, [])
            self._upload(client, base, 2, img3, [])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=6)).isoformat(),
                    "duration_s": 6.0,
                },
            ).raise_for_status()
            rec = client.post(base + "/reconcile").raise_for_status().json()
            self.assertEqual(len(rec["books"]), 1)
            self.assertEqual(rec["books"][0]["title"], "Surviving Primary Book")
            self.assertEqual(
                rec["books"][0]["spine_reading"]["model"], "gemini-3.6-flash"
            )
            self.assertEqual(
                calls,
                [
                    ("gemini-3.6-flash", img1),
                    ("gemini-3.6-flash", img2),
                    ("gemini-3.8-flash", img2),
                ],
            )
            self.assertTrue(
                any(
                    "gemini-3.6-flash" in r["reason"]
                    and "gemini-3.8-flash" in r["reason"]
                    and "1/3 representative frames" in r["reason"]
                    for r in rec["review_queue"]
                )
            )

    def test_consecutive_503_server_errors_trip_circuit_breaker_without_timeout_hang(
        self,
    ):
        class Server503Error(RuntimeError):
            code = 503

        imgs = [solid_book_image(800, 600, f"F{i}") for i in range(6)]
        calls: list[tuple[str, float]] = []
        now = 0.0

        def fake_monotonic() -> float:
            return now

        def fake_sleep(seconds: float) -> None:
            nonlocal now
            now += max(0.0, seconds)

        def fake_vision(data, *, model, api_key, timeout_s):
            nonlocal now
            calls.append((model, now))
            if model == "gemini-3.6-flash":
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            now += 1.0
            raise Server503Error("503 UNAVAILABLE")

        clean_env = {
            k: v for k, v in os.environ.items() if not k.startswith("GEMINI_VISION_")
        }
        clean_env["GOOGLE_API_KEY"] = "test-key"
        clean_env["GEMINI_VISION_FALLBACK_MODEL"] = "gemini-3.1-flash-lite"
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, clean_env, clear=True),
            patch("claim_agent.vision.monotonic", side_effect=fake_monotonic),
            patch("claim_agent.vision.sleep", side_effect=fake_sleep),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=fake_vision,
            ),
            TestClient(create_app(Path(tmp))) as client,
        ):
            s1 = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + s1["id"]
            for idx, im in enumerate(imgs):
                self._upload(client, base, idx, im, [LEFT])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=20)).isoformat(),
                    "duration_s": 20.0,
                },
            ).raise_for_status()
            rec = client.post(base + "/reconcile").raise_for_status().json()
            self.assertEqual(
                calls,
                [
                    ("gemini-3.6-flash", 0.0),
                    ("gemini-3.1-flash-lite", 0.0),
                    ("gemini-3.1-flash-lite", 15.0),
                ],
            )
            self.assertLess(now, 25.0)
            self.assertEqual(len(rec["books"]), 1)
            self.assertTrue(
                any(
                    "503" in r["reason"] or "Server503Error" in r["reason"]
                    for r in rec["review_queue"]
                )
            )
            summary = client.get(base + "/summary").raise_for_status().json()["summary"]
            self.assertIn(
                "vision recognition was partially or completely unavailable", summary
            )

    def test_read_timeout_transitions_to_fallback_preserves_primary_results_and_respects_deadline(
        self,
    ):
        class ReadTimeout(RuntimeError):
            pass

        imgs = [solid_book_image(800, 600, f"RT{i}") for i in range(4)]
        calls: list[tuple[str, bytes, float]] = []
        now = 0.0

        def fake_monotonic() -> float:
            return now

        def fake_sleep(seconds: float) -> None:
            nonlocal now
            now += max(0.0, seconds)

        payloads = {
            imgs[0]: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [120, 100, 800, 280],
                            "title": "Deep Work",
                            "author": "Cal Newport",
                            "verbatim_text": "Deep Work Cal Newport",
                            "status": "identified",
                        }
                    ],
                    "items": [{"box_2d": [550, 650, 820, 850], "category": "cup"}],
                }
            ),
            imgs[1]: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [120, 320, 800, 500],
                            "title": "Clean Code",
                            "author": "Robert Martin",
                            "verbatim_text": "Clean Code Robert Martin",
                            "status": "identified",
                        }
                    ],
                    "items": [
                        {"box_2d": [650, 520, 860, 720], "category": "computer mouse"}
                    ],
                }
            ),
            imgs[2]: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [120, 540, 800, 720],
                            "title": "The Alchemist",
                            "author": "Paulo Coelho",
                            "verbatim_text": "The Alchemist Paulo Coelho",
                            "status": "identified",
                        }
                    ],
                    "items": [],
                }
            ),
            imgs[3]: json.dumps({"books": [], "items": []}),
        }

        def fake_vision(data, *, model, api_key, timeout_s):
            nonlocal now
            calls.append((model, data, now))
            if model == "gemini-3.6-flash" and data == imgs[1]:
                now += 5.0
                raise ReadTimeout("The read operation timed out")
            now += 2.0
            return payloads[data], {"total_tokens": 300}

        clean_env = {
            k: v for k, v in os.environ.items() if not k.startswith("GEMINI_VISION_")
        }
        clean_env["GOOGLE_API_KEY"] = "test-key"
        clean_env["GEMINI_VISION_FALLBACK_MODEL"] = "gemini-3.1-flash-lite"
        clean_env["GEMINI_VISION_DEADLINE_S"] = "65"
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, clean_env, clear=True),
            patch("claim_agent.vision.monotonic", side_effect=fake_monotonic),
            patch("claim_agent.vision.sleep", side_effect=fake_sleep),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=fake_vision,
            ),
            patch("claim_agent.reconciliation.project_tracks", return_value=None),
            patch("claim_agent.items.project_tracks", return_value=None),
            TestClient(create_app(Path(tmp))) as client,
        ):
            s1 = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + s1["id"]
            for idx, im in enumerate(imgs):
                self._upload(
                    client, base, idx, im, [(80 + idx * 140, 70, 200 + idx * 140, 480)]
                )
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=12)).isoformat(),
                    "duration_s": 12.0,
                },
            ).raise_for_status()
            rec = client.post(base + "/reconcile").raise_for_status().json()
            det = client.post(base + "/detect-items").raise_for_status().json()

            # Imgs[0] on 3.6-flash (0s), imgs[1] fails ReadTimeout twice on 3.6-flash (15s, 30s; +5s each -> 35s),
            # transitions once to 3.5-flash at 35s, imgs[2] goes straight to 3.5-flash at 50s,
            # imgs[3] is skipped before the 65s deadline, and detect-items makes 0 extra calls!
            self.assertEqual(
                [(m, imgs.index(d), t) for m, d, t in calls],
                [
                    ("gemini-3.6-flash", 0, 0.0),
                    ("gemini-3.6-flash", 1, 15.0),
                    ("gemini-3.6-flash", 1, 30.0),
                    ("gemini-3.1-flash-lite", 1, 35.0),
                    ("gemini-3.1-flash-lite", 2, 50.0),
                ],
            )
            self.assertEqual(
                {b["title"] for b in rec["books"]},
                {"Deep Work", "Clean Code", "The Alchemist"},
            )
            by_title = {b["title"]: b for b in rec["books"]}
            self.assertEqual(
                by_title["Clean Code"]["spine_reading"]["model"],
                "gemini-3.1-flash-lite",
            )
            self.assertEqual(
                by_title["Deep Work"]["spine_reading"]["model"], "gemini-3.6-flash"
            )
            self.assertEqual(
                {it["category"] for it in det["items"]}, {"cup", "computer mouse"}
            )
            summary = client.get(base + "/summary").raise_for_status().json()["summary"]
            self.assertIn("Incomplete inventory warning", summary)

    def test_detect_items_reuses_reconcile_fallback_without_re_calling_failing_vision(
        self,
    ):
        class ReadTimeout(RuntimeError):
            pass

        (img,) = synthetic_scene((LEFT,), (0,))
        vision_calls = 0

        def always_timeout(data, *, model, api_key, timeout_s):
            nonlocal vision_calls
            vision_calls += 1
            raise ReadTimeout("The read operation timed out")

        with (
            TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                GOOGLE_API_KEY="test-key",
                GEMINI_VISION_RPM="60",
            ),
            patch("claim_agent.vision.sleep", return_value=None),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=always_timeout,
            ),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            with patch(
                "claim_agent.detection.detect_frame",
                return_value=(
                    [{"bbox_xyxy": LEFT, "confidence": 0.85, "status": "unidentified"}],
                    [{"bbox_xyxy": RIGHT, "confidence": 0.90, "category": "cup"}],
                ),
            ):
                frame = (
                    client.post(
                        base + "/frames",
                        data={"captured_at": EPOCH.isoformat()},
                        files={"image": ("f0.jpg", img, "image/jpeg")},
                    )
                    .raise_for_status()
                    .json()
                )
                client.post(base + "/analysis/" + frame["id"]).raise_for_status()
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=3)).isoformat(),
                    "duration_s": 3.0,
                },
            ).raise_for_status()
            client.post(base + "/reconcile").raise_for_status()
            calls_after_reconcile = vision_calls
            det = client.post(base + "/detect-items").raise_for_status().json()
            self.assertEqual(vision_calls, calls_after_reconcile)
            self.assertEqual([it["category"] for it in det["items"]], ["cup"])
            self.assertEqual(det["items"][0]["category_source"], "YOLOv10n COCO")

    def test_intra_frame_duplicate_and_subset_title_merge_without_inflating_totals(
        self,
    ):
        img1 = solid_book_image(1080, 1920, "WIDE")
        img2 = solid_book_image(1080, 1920, "CLOSE")
        payloads = {
            img1: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [427, 127, 563, 203],
                            "title": "THE SCIENCE OF STORYTELLING",
                            "author": "WILL STORR",
                            "verbatim_text": "WILL STORR THE SCIENCE OF STORYTELLING",
                            "status": "identified",
                        },
                        {
                            "box_2d": [460, 200, 561, 246],
                            "title": "INFLUENCE",
                            "author": None,
                            "verbatim_text": "INFLUENCE",
                            "status": "identified",
                        },
                        {
                            "box_2d": [459, 218, 561, 271],
                            "title": "THE SECRET",
                            "author": None,
                            "verbatim_text": "THE SECRET",
                            "status": "identified",
                        },
                        {
                            "box_2d": [472, 230, 561, 292],
                            "title": "The Secret",
                            "author": None,
                            "verbatim_text": "The Secret",
                            "status": "identified",
                        },
                    ],
                    "items": [],
                }
            ),
            img2: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [363, 356, 796, 574],
                            "title": "The Science of Storytelling",
                            "author": "Will Storr",
                            "verbatim_text": "WILL STORR THE SCIENCE OF STORYTELLING",
                            "status": "identified",
                        },
                        {
                            "box_2d": [374, 421, 807, 578],
                            "title": "How to Win Friends & Influence People",
                            "author": "Dale Carnegie",
                            "verbatim_text": "HOW TO WIN FRIENDS & INFLUENCE PEOPLE DALE CARNEGIE",
                            "status": "identified",
                        },
                        {
                            "box_2d": [351, 471, 843, 829],
                            "title": "Influence",
                            "author": "Robert B. Cialdini, Ph.D.",
                            "verbatim_text": "INFLUENCE ROBERT B. CIALDINI, Ph.D.",
                            "status": "identified",
                        },
                        {
                            "box_2d": [421, 580, 819, 874],
                            "title": "The Secret",
                            "author": "Rhonda Byrne",
                            "verbatim_text": "THE SECRET RHONDA BYRNE",
                            "status": "identified",
                        },
                    ],
                    "items": [],
                }
            ),
        }

        def fake_new(query, matcher, deadline):
            if "secret" in query:
                return [
                    Offer(
                        title="The Secret",
                        binding="Paperback",
                        language="English",
                        isbn="9781499074345",
                        publisher=None,
                        amount=Decimal(1254),
                        condition="new",
                        seller="Bookscape",
                        url="https://bookscape.com/product/secret",
                        retrieved_at=PRICE_TIME,
                    )
                ]
            return []

        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, GOOGLE_API_KEY="test-key", GEMINI_VISION_RPM="60"),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=lambda data, **_: (payloads[data], {"total_tokens": 300}),
            ),
            patch("claim_agent.reconciliation.project_tracks", return_value=None),
            patch("claim_agent.pricing.new_offers", side_effect=fake_new),
            patch("claim_agent.pricing.used_offers", return_value=[]),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            self._upload(client, base, 0, img1, [(137, 820, 293, 1081)])
            self._upload(client, base, 1, img2, [(384, 697, 944, 1619)])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=6)).isoformat(),
                    "duration_s": 6.0,
                },
            ).raise_for_status()
            client.post(base + "/reconcile").raise_for_status()
            client.post(base + "/identify").raise_for_status()
            client.post(base + "/price").raise_for_status()
            packet = client.get(base + "/packet").raise_for_status().json()
            summary = client.get(base + "/summary").raise_for_status().json()["summary"]

            self.assertEqual(len(packet["books"]), 4)
            titles = [b["title"] for b in packet["books"]]
            self.assertEqual(
                set(titles),
                {
                    "The Science of Storytelling",
                    "Influence",
                    "The Secret",
                    "How to Win Friends & Influence People",
                },
            )
            secret = next(b for b in packet["books"] if b["title"] == "The Secret")
            self.assertEqual(len(secret["observations"]), 2)
            self.assertEqual(secret["author"], "Rhonda Byrne")
            self.assertEqual(packet["totals"]["books_replacement_cost"], 1254.0)
            self.assertIn("Books: 4 physical, 4 identified, 0 unidentified.", summary)
            self.assertIn("INR 1254.00", summary)

    def test_unaligned_cross_frame_same_title_excluded_from_financial_totals_with_review(
        self,
    ):
        img1 = solid_book_image(800, 600, "U1")
        img2 = solid_book_image(960, 540, "U2")
        img3 = solid_book_image(640, 480, "U3")
        payloads = {
            img1: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [150, 100, 800, 260],
                            "title": "Book Alpha",
                            "author": "Author One",
                            "verbatim_text": "Book Alpha Author One",
                            "status": "identified",
                        },
                        {
                            "box_2d": [150, 290, 800, 450],
                            "title": "Book Beta",
                            "author": "Author Two",
                            "verbatim_text": "Book Beta Author Two",
                            "status": "identified",
                        },
                    ],
                    "items": [],
                }
            ),
            img2: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [120, 180, 860, 390],
                            "title": "Book Alpha",
                            "author": "Author One",
                            "verbatim_text": "Book Alpha Author One",
                            "status": "identified",
                        },
                        {
                            "box_2d": [120, 420, 860, 620],
                            "title": "Book Beta",
                            "author": "Author Two",
                            "verbatim_text": "Book Beta Author Two",
                            "status": "identified",
                        },
                    ],
                    "items": [],
                }
            ),
            img3: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [200, 500, 850, 720],
                            "title": "Book Alpha",
                            "author": "Author One",
                            "verbatim_text": "Book Alpha Author One",
                            "status": "identified",
                        }
                    ],
                    "items": [],
                }
            ),
        }

        def fake_new(query, matcher, deadline):
            if "alpha" in query:
                return [
                    Offer(
                        title="Book Alpha",
                        binding="Paperback",
                        language="English",
                        isbn="9780000000001",
                        publisher=None,
                        amount=Decimal(500),
                        condition="new",
                        seller="Bookscape",
                        url="https://bookscape.com/product/alpha",
                        retrieved_at=PRICE_TIME,
                    )
                ]
            if "beta" in query:
                return [
                    Offer(
                        title="Book Beta",
                        binding="Paperback",
                        language="English",
                        isbn="9780000000002",
                        publisher=None,
                        amount=Decimal(300),
                        condition="new",
                        seller="Bookscape",
                        url="https://bookscape.com/product/beta",
                        retrieved_at=PRICE_TIME,
                    )
                ]
            return []

        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, GOOGLE_API_KEY="test-key", GEMINI_VISION_RPM="60"),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=lambda data, **_: (payloads[data], {}),
            ),
            patch("claim_agent.reconciliation.project_tracks", return_value=None),
            patch("claim_agent.pricing.new_offers", side_effect=fake_new),
            patch("claim_agent.pricing.used_offers", return_value=[]),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            self._upload(client, base, 0, img1, [(80, 100, 200, 480)])
            self._upload(client, base, 1, img2, [(180, 70, 370, 460)])
            self._upload(client, base, 2, img3, [(320, 96, 460, 408)])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=5)).isoformat(),
                    "duration_s": 5.0,
                },
            ).raise_for_status()
            client.post(base + "/reconcile").raise_for_status()
            client.post(base + "/identify").raise_for_status()
            client.post(base + "/price").raise_for_status()
            packet = client.get(base + "/packet").raise_for_status().json()
            summary = client.get(base + "/summary").raise_for_status().json()["summary"]

            self.assertEqual(len(packet["books"]), 3)
            self.assertEqual(packet["totals"]["book_count"], 2)
            self.assertEqual(packet["totals"]["books_identified"], 2)
            self.assertEqual(packet["totals"]["duplicate_candidates_excluded"], 1)
            alphas = [b for b in packet["books"] if b["title"] == "Book Alpha"]
            self.assertEqual(len(alphas), 2)
            self.assertTrue(alphas[1].get("duplicate_review_excluded"))
            self.assertIsNone(alphas[1]["replacement_cost"]["amount"])
            self.assertEqual(packet["totals"]["books_replacement_cost"], 800.0)
            self.assertEqual(packet["totals"]["excluded_from_totals"], 1)
            self.assertTrue(
                any("duplicate" in r["reason"].lower() for r in packet["review_queue"])
            )
            self.assertIn("INR 800.00", summary)
            self.assertIn(
                "1 unresolved duplicate candidate excluded for review", summary
            )
            self.assertIn(
                "1 inventory lines are excluded from financial totals.", summary
            )

    def test_yolo_non_book_fallback_samples_bounded_frames_and_warns_incomplete(self):
        img = solid_book_image(800, 600, "FB")
        detected_calls = 0

        def counting_detect(_data):
            nonlocal detected_calls
            detected_calls += 1
            return (
                [{"bbox_xyxy": LEFT, "confidence": 0.85, "status": "unidentified"}],
                [{"bbox_xyxy": RIGHT, "confidence": 0.90, "category": "cup"}],
            )

        clean_env = {k: v for k, v in os.environ.items() if k != "GOOGLE_API_KEY"}
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, clean_env, clear=True),
            patch("claim_agent.detection.detect_frame", side_effect=counting_detect),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            for idx in range(12):
                frame = (
                    client.post(
                        base + "/frames",
                        data={
                            "captured_at": (EPOCH + timedelta(seconds=idx)).isoformat()
                        },
                        files={"image": (f"f{idx}.jpg", img, "image/jpeg")},
                    )
                    .raise_for_status()
                    .json()
                )
                client.post(base + "/analysis/" + frame["id"]).raise_for_status()
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=12)).isoformat(),
                    "duration_s": 12.0,
                },
            ).raise_for_status()
            # Offline replay reuses existing cached analysis for frame 1..12 + fallback counts on 8 sampled frames.
            calls_before_detect = detected_calls
            det = client.post(base + "/detect-items").raise_for_status().json()
            self.assertLessEqual(detected_calls - calls_before_detect, 8)
            self.assertEqual([it["category"] for it in det["items"]], ["cup"])
            self.assertTrue(
                any("sampled 8/12" in r["reason"].lower() for r in det["review_queue"])
            )

    def test_multi_step_fallback_chain_preserves_partial_results_and_skips_exhausted_models(
        self,
    ):
        imgs = [solid_book_image(800, 600, f"MC{i}") for i in range(4)]
        calls: list[tuple[str, int]] = []
        payloads = {
            imgs[0]: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [120, 100, 800, 280],
                            "title": "Primary Book",
                            "author": None,
                            "verbatim_text": "Primary Book",
                            "status": "identified",
                        }
                    ],
                    "items": [],
                }
            ),
            imgs[1]: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [120, 300, 800, 480],
                            "title": "Fallback One Book",
                            "author": None,
                            "verbatim_text": "Fallback One Book",
                            "status": "identified",
                        }
                    ],
                    "items": [],
                }
            ),
            imgs[2]: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [120, 500, 800, 680],
                            "title": "Fallback Two Book",
                            "author": None,
                            "verbatim_text": "Fallback Two Book",
                            "status": "identified",
                        }
                    ],
                    "items": [],
                }
            ),
            imgs[3]: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [120, 690, 800, 860],
                            "title": "Final Backup Book",
                            "author": None,
                            "verbatim_text": "Final Backup Book",
                            "status": "identified",
                        }
                    ],
                    "items": [],
                }
            ),
        }

        def fake_vision(data, *, model, api_key, timeout_s):
            idx = imgs.index(data)
            calls.append((model, idx))
            if model == "gemini-3.6-flash" and idx >= 1:
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            if model == "gemini-3.1-flash-lite" and idx >= 2:
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            return payloads[data], {"total_tokens": 200}

        clean_env = {
            k: v for k, v in os.environ.items() if not k.startswith("GEMINI_VISION_")
        }
        clean_env["GOOGLE_API_KEY"] = "test-key"
        clean_env["GEMINI_VISION_RPM"] = "60"
        clean_env["GEMINI_VISION_FALLBACK_MODELS"] = (
            "gemini-3.1-flash-lite,gemini-3.5-flash-lite"
        )
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, clean_env, clear=True),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=fake_vision,
            ),
            patch("claim_agent.reconciliation.project_tracks", return_value=None),
            TestClient(create_app(Path(tmp))) as client,
        ):
            s1 = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + s1["id"]
            for idx, im in enumerate(imgs):
                self._upload(client, base, idx, im, [LEFT])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=8)).isoformat(),
                    "duration_s": 8.0,
                },
            ).raise_for_status()
            rec = client.post(base + "/reconcile").raise_for_status().json()

            # Exhausted primary (at idx 1) and exhausted 3.1-flash-lite (at idx 2) are never retried on idx 3!
            self.assertEqual(
                calls,
                [
                    ("gemini-3.6-flash", 0),
                    ("gemini-3.6-flash", 1),
                    ("gemini-3.1-flash-lite", 1),
                    ("gemini-3.1-flash-lite", 2),
                    ("gemini-3.5-flash-lite", 2),
                    ("gemini-3.5-flash-lite", 3),
                ],
            )
            by_title = {b["title"]: b for b in rec["books"]}
            self.assertEqual(
                set(by_title),
                {
                    "Primary Book",
                    "Fallback One Book",
                    "Fallback Two Book",
                    "Final Backup Book",
                },
            )
            self.assertEqual(
                by_title["Primary Book"]["spine_reading"]["model"], "gemini-3.6-flash"
            )
            self.assertEqual(
                by_title["Fallback One Book"]["spine_reading"]["model"],
                "gemini-3.1-flash-lite",
            )
            self.assertEqual(
                by_title["Fallback Two Book"]["spine_reading"]["model"],
                "gemini-3.5-flash-lite",
            )
            self.assertEqual(
                by_title["Final Backup Book"]["spine_reading"]["model"],
                "gemini-3.5-flash-lite",
            )
            self.assertTrue(
                any(
                    "gemini-3.1-flash-lite" in r["reason"]
                    and "gemini-3.5-flash-lite" in r["reason"]
                    for r in rec["review_queue"]
                )
            )

    def test_vision_readiness_distinguishes_states_and_caches_probe_quota(self):
        probe_calls: list[str] = []
        clock = 100.0

        def fake_monotonic() -> float:
            return clock

        responses: dict[str, tuple[str, str | None]] = {
            "gemini-3.6-flash": (
                "quota_exhausted",
                "gemini-3.6-flash quota exhausted (429).",
            ),
            "gemini-3.1-flash-lite": ("available", None),
            "gemini-3.5-flash-lite": ("available", None),
        }

        def fake_probe(model: str, *, api_key: str, timeout_s: float = 10.0):
            probe_calls.append(model)
            return responses[model]

        clean_env = {
            k: v for k, v in os.environ.items() if not k.startswith("GEMINI_VISION_")
        }
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, clean_env, clear=True),
            TestClient(create_app(Path(tmp))) as client,
        ):
            _reset_readiness_cache()
            unconf = client.get("/api/vision/readiness").raise_for_status().json()
            self.assertEqual(unconf["status"], "unconfigured")
            self.assertEqual(probe_calls, [])

        clean_env["GOOGLE_API_KEY"] = "test-key"
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, clean_env, clear=True),
            patch("claim_agent.vision.monotonic", side_effect=fake_monotonic),
            patch("claim_agent.vision.probe_vision_model", side_effect=fake_probe),
            TestClient(create_app(Path(tmp))) as client,
        ):
            _reset_readiness_cache()
            fb = client.get("/api/vision/readiness").raise_for_status().json()
            self.assertEqual(fb["status"], "fallback_available")
            self.assertEqual(fb["active_model"], "gemini-3.1-flash-lite")
            self.assertFalse(fb["cached"])
            # Stops immediately after first available fallback without probing secondary lite model!
            self.assertEqual(probe_calls, ["gemini-3.6-flash", "gemini-3.1-flash-lite"])

            # Repeated readiness check within TTL hits memory cache with zero extra API probes.
            fb_cached = client.get("/api/vision/readiness").raise_for_status().json()
            self.assertTrue(fb_cached["cached"])
            self.assertEqual(len(probe_calls), 2)

            # When all models hit 429, refresh=true reports quota_exhausted cleanly.
            responses["gemini-3.1-flash-lite"] = ("quota_exhausted", "3.1 exhausted")
            responses["gemini-3.5-flash-lite"] = ("quota_exhausted", "3.5 exhausted")
            exhausted = (
                client.get("/api/vision/readiness?refresh=true")
                .raise_for_status()
                .json()
            )
            self.assertEqual(exhausted["status"], "quota_exhausted")
            self.assertIsNone(exhausted["active_model"])

            # When primary is unavailable (404/timeout) and all fallbacks unavailable, reports unavailable.
            responses["gemini-3.6-flash"] = ("unavailable", "HTTP 503")
            responses["gemini-3.1-flash-lite"] = ("unavailable", "HTTP 503")
            responses["gemini-3.5-flash-lite"] = ("unavailable", "HTTP 503")
            unavail = (
                client.get("/api/vision/readiness?refresh=true")
                .raise_for_status()
                .json()
            )
            self.assertEqual(unavail["status"], "unavailable")

            # Normal recovery sets status=available and probes only primary model.
            probe_calls.clear()
            responses["gemini-3.6-flash"] = ("available", None)
            avail = (
                client.get("/api/vision/readiness?refresh=true")
                .raise_for_status()
                .json()
            )
            self.assertEqual(avail["status"], "available")
            self.assertEqual(avail["active_model"], "gemini-3.6-flash")
            self.assertEqual(probe_calls, ["gemini-3.6-flash"])

    def test_reconcile_handles_vertical_perspective_shift_and_single_outlier_anchor(
        self,
    ):
        img1 = solid_book_image(960, 540, "WideShelf")
        img2 = solid_book_image(960, 540, "CloseShelf")
        # Frame 1: wide horizontal shelf A..D left-to-right, plus Outlier on far right
        f1_payload = json.dumps(
            {
                "books": [
                    {
                        "box_2d": [200, 100, 750, 210],
                        "title": "Book Alpha",
                        "author": "Author One",
                        "verbatim_text": "Book Alpha",
                        "status": "identified",
                    },
                    {
                        "box_2d": [180, 220, 760, 330],
                        "title": "Book Beta",
                        "author": "Author Two",
                        "verbatim_text": "Book Beta",
                        "status": "identified",
                    },
                    {
                        "box_2d": [210, 340, 740, 450],
                        "title": "Book Gamma",
                        "author": "Author Three",
                        "verbatim_text": "Book Gamma",
                        "status": "identified",
                    },
                    {
                        "box_2d": [220, 820, 730, 940],
                        "title": "Moved Stack Book",
                        "author": "Author Four",
                        "verbatim_text": "Moved Stack Book",
                        "status": "identified",
                    },
                ],
                "items": [],
            }
        )
        # Frame 2 (no geometric overlap, rotated/shifted slightly in Y): Alpha, Beta, Gamma stay left-to-right,
        # while vertical centers jitter in opposite direction and outlier sits left of Alpha.
        f2_payload = json.dumps(
            {
                "books": [
                    {
                        "box_2d": [260, 120, 840, 260],
                        "title": "Moved Stack Book",
                        "author": "Author Four",
                        "verbatim_text": "Moved Stack Book",
                        "status": "identified",
                    },
                    {
                        "box_2d": [140, 310, 860, 470],
                        "title": "Book Alpha",
                        "author": "Author One",
                        "verbatim_text": "Book Alpha",
                        "status": "identified",
                    },
                    {
                        "box_2d": [220, 490, 880, 650],
                        "title": "Book Beta",
                        "author": "Author Two",
                        "verbatim_text": "Book Beta",
                        "status": "identified",
                    },
                    {
                        "box_2d": [120, 670, 850, 840],
                        "title": "Book Gamma",
                        "author": "Author Three",
                        "verbatim_text": "Book Gamma",
                        "status": "identified",
                    },
                ],
                "items": [],
            }
        )
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, GOOGLE_API_KEY="test-key", GEMINI_VISION_RPM="60"),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=[(f1_payload, {}), (f2_payload, {})],
            ),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            self._upload(client, base, 0, img1, [(100, 100, 200, 400)])
            self._upload(client, base, 1, img2, [(300, 100, 460, 460)])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=3)).isoformat(),
                    "duration_s": 3.0,
                },
            ).raise_for_status()
            rec = client.post(base + "/reconcile").raise_for_status().json()
            pkt = client.get(base + "/packet").raise_for_status().json()
            # Alpha, Beta, Gamma must merge cleanly instead of creating 3 duplicates (1 moved stack remains flagged/preserved).
            titles = [b["title"] for b in rec["books"]]
            self.assertEqual(titles.count("Book Alpha"), 1)
            self.assertEqual(titles.count("Book Beta"), 1)
            self.assertEqual(titles.count("Book Gamma"), 1)
            self.assertEqual(pkt["totals"]["book_count"], 4)

    def test_flash_lite_rpm_model_cap_and_viable_deadline_guard(self):
        from claim_agent.vision import vision_rpm_for_model

        img1 = solid_book_image(800, 600, "G1")
        img2 = solid_book_image(800, 600, "G2")
        payload_1 = json.dumps(
            {
                "books": [
                    {
                        "box_2d": [150, 100, 800, 300],
                        "title": "Deep Work",
                        "author": "Cal Newport",
                        "verbatim_text": "Deep Work Cal Newport",
                        "status": "identified",
                    }
                ],
                "items": [],
            }
        )
        now = 0.0
        calls: list[tuple[str, float]] = []

        def fake_monotonic() -> float:
            return now

        def fake_sleep(seconds: float) -> None:
            nonlocal now
            now += max(0.0, seconds)

        def slow_first_call(_data, *, model, api_key, timeout_s):
            nonlocal now
            calls.append((model, timeout_s))
            now += 15.0  # leaves only 5.0s against 20s deadline (< 8s minimum viable budget)
            return payload_1, {}

        clean_env = {
            k: v for k, v in os.environ.items() if not k.startswith("GEMINI_VISION_")
        }
        clean_env.update(
            {
                "GOOGLE_API_KEY": "test-key",
                "GEMINI_VISION_MODEL": "gemini-3.1-flash-lite",
                "GEMINI_VISION_RPM": "12.0",
                "GEMINI_VISION_CONCURRENCY": "1",
                "GEMINI_VISION_REQUEST_TIMEOUT_S": "35.0",
                "GEMINI_VISION_DEADLINE_S": "20.0",
            }
        )
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, clean_env, clear=True),
            patch("claim_agent.vision.monotonic", side_effect=fake_monotonic),
            patch("claim_agent.vision.sleep", side_effect=fake_sleep),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=slow_first_call,
            ),
            TestClient(create_app(Path(tmp))) as client,
        ):
            self.assertEqual(vision_rpm_for_model("gemini-3.1-flash-lite"), 12.0)
            self.assertEqual(vision_rpm_for_model("gemini-3.6-flash"), 4.0)
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            self._upload(client, base, 0, img1, [(100, 100, 200, 400)])
            self._upload(client, base, 1, img2, [(300, 100, 400, 400)])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=2)).isoformat(),
                    "duration_s": 2.0,
                },
            ).raise_for_status()
            rec = client.post(base + "/reconcile").raise_for_status().json()
            # Must NOT fire a doomed 5s tail request on frame 2 once remaining budget < 8s.
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(rec["books"]), 1)
            self.assertTrue(any("Skipped" in r["reason"] for r in rec["review_queue"]))

    def test_capture_prewarm_populates_cache_and_reconcile_reuses_it(self):
        img = solid_book_image(800, 600, "PrewarmBook")
        payload = json.dumps(
            {
                "books": [
                    {
                        "box_2d": [150, 100, 800, 300],
                        "title": "Deep Work",
                        "author": "Cal Newport",
                        "verbatim_text": "Deep Work Cal Newport",
                        "status": "identified",
                    }
                ],
                "items": [],
            }
        )
        vision_calls = 0

        def counting_vision(_data, *, model, api_key, timeout_s):
            nonlocal vision_calls
            vision_calls += 1
            return payload, {}

        clean_env = {
            k: v for k, v in os.environ.items() if not k.startswith("GEMINI_VISION_")
        }
        clean_env.update(
            {
                "GOOGLE_API_KEY": "test-key",
                "GEMINI_VISION_MODEL": "gemini-3.1-flash-lite",
                "GEMINI_VISION_RPM": "60",
                "GEMINI_VISION_PREWARM": "true",
            }
        )
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, clean_env, clear=True),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=counting_vision,
            ),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            self._upload(client, base, 0, img, [(100, 100, 200, 400)])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=1)).isoformat(),
                    "duration_s": 1.0,
                },
            ).raise_for_status()
            rec = client.post(base + "/reconcile").raise_for_status().json()
            self.assertEqual(vision_calls, 1)
            self.assertEqual(rec["books"][0]["title"], "Deep Work")

    def test_thinking_config_selects_valid_modes_for_35_lite_and_37(self):
        from google.genai import types

        from claim_agent.vision import _thinking_config

        cfg_35_lite = _thinking_config("gemini-3.5-flash-lite", types)
        self.assertIsNotNone(cfg_35_lite)
        self.assertEqual(cfg_35_lite.thinking_level, types.ThinkingLevel.MINIMAL)

        cfg_35 = _thinking_config("gemini-3.5-flash", types)
        self.assertIsNotNone(cfg_35)
        self.assertEqual(cfg_35.thinking_budget, 0)

        cfg_37 = _thinking_config("gemini-3.7-flash", types)
        self.assertIsNotNone(cfg_37)
        self.assertEqual(cfg_37.thinking_budget, 0)

        cfg_36 = _thinking_config("gemini-3.6-flash", types)
        self.assertIsNotNone(cfg_36)
        self.assertEqual(cfg_36.thinking_level, types.ThinkingLevel.MINIMAL)

    def test_proven_model_recovers_from_transient_503_spike_under_concurrency(self):
        class Server503Error(RuntimeError):
            status_code = 503

        img1 = solid_book_image(800, 600, "R1")
        img2 = solid_book_image(800, 600, "R2")
        img3 = solid_book_image(800, 600, "R3")
        payloads = {
            "R1": json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [150, 100, 800, 300],
                            "title": "Deep Work",
                            "author": "Cal Newport",
                            "verbatim_text": "Deep Work Cal Newport",
                            "status": "identified",
                        }
                    ],
                    "items": [],
                }
            ),
            "R2": json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [150, 320, 800, 520],
                            "title": "Clean Code",
                            "author": "Robert Martin",
                            "verbatim_text": "Clean Code Robert Martin",
                            "status": "identified",
                        }
                    ],
                    "items": [],
                }
            ),
            "R3": json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [150, 550, 800, 750],
                            "title": "The Alchemist",
                            "author": "Paulo Coelho",
                            "verbatim_text": "The Alchemist Paulo Coelho",
                            "status": "identified",
                        }
                    ],
                    "items": [],
                }
            ),
        }
        calls: list[str] = []
        failed_twice = 0

        def flaky_503(data, *, model, api_key, timeout_s):
            nonlocal failed_twice
            calls.append(model)
            # First call succeeds so model is proven; next 2 calls hit fast 503s; retries succeed.
            if data == img1:
                return payloads["R1"], {}
            if failed_twice < 2:
                failed_twice += 1
                raise Server503Error("503 UNAVAILABLE")
            return payloads["R2" if data == img2 else "R3"], {}

        clean_env = {
            k: v for k, v in os.environ.items() if not k.startswith("GEMINI_VISION_")
        }
        clean_env.update(
            {
                "GOOGLE_API_KEY": "test-key",
                "GEMINI_VISION_MODEL": "gemini-3.1-flash-lite",
                "GEMINI_VISION_FALLBACK_MODELS": "gemini-3.5-flash-lite",
                "GEMINI_VISION_CONCURRENCY": "2",
                "GEMINI_VISION_RPM": "60",
            }
        )
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, clean_env, clear=True),
            patch("claim_agent.vision.sleep"),
            patch(
                "claim_agent.vision.generate_frame_vision_json", side_effect=flaky_503
            ),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            for idx, im in enumerate((img1, img2, img3)):
                self._upload(client, base, idx, im, [LEFT])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=10)).isoformat(),
                    "duration_s": 10.0,
                },
            ).raise_for_status()
            rec = client.post(base + "/reconcile").raise_for_status().json()
            titles = {b["title"] for b in rec["books"] if b.get("title")}
            self.assertEqual(titles, {"Deep Work", "Clean Code", "The Alchemist"})
            # Proven model recovered without tripping fallback!
            self.assertTrue(all(m == "gemini-3.1-flash-lite" for m in calls))

    def test_select_representative_frames_filters_dead_frames_and_boosts_live_preferred(
        self,
    ):
        img = solid_book_image(800, 600)
        black = _make_frame(0, ref="frames/black.jpg", width=800, height=600)
        plain = _make_frame(1, ref="frames/plain.jpg", width=800, height=600)
        live_picked = _make_frame(2, ref="frames/live.jpg", width=800, height=600)
        other = _make_frame(3, ref="frames/other.jpg", width=800, height=600)
        items = [
            (
                black,
                {"quality": {"blurred": False, "sharpness": 0.0}, "books": []},
                img,
            ),
            (
                plain,
                {
                    "quality": {"blurred": False, "sharpness": 900.0},
                    "books": [{"bbox_xyxy": LEFT}],
                },
                img,
            ),
            (
                live_picked,
                {
                    "quality": {"blurred": False, "sharpness": 700.0},
                    "books": [{"bbox_xyxy": LEFT}],
                },
                img,
            ),
            (
                other,
                {
                    "quality": {"blurred": False, "sharpness": 800.0},
                    "books": [{"bbox_xyxy": RIGHT}],
                },
                img,
            ),
        ]
        selected = select_representative_frames(
            items, budget=2, preferred_frame_ids={live_picked.id}
        )
        selected_ids = {f.id for f, _, _ in selected}
        self.assertNotIn(black.id, selected_ids)
        self.assertIn(live_picked.id, selected_ids)

    def test_partial_unidentified_duplicate_does_not_poison_identified_work(self):
        img1 = solid_book_image(800, 600, "PARTIAL")
        img2 = solid_book_image(800, 600, "FULL")
        payloads = {
            img1: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [100, 880, 900, 995],
                            "title": "Comparative Politics : Issue and",
                            "author": None,
                            "publisher": None,
                            "edition": None,
                            "isbn": None,
                            "verbatim_text": "Comparative Politics : Issue and",
                            "status": "unidentified",
                            "uncertainty_reason": "Partial spine edge visible.",
                        }
                    ],
                    "items": [],
                }
            ),
            img2: json.dumps(
                {
                    "books": [
                        {
                            "box_2d": [100, 120, 900, 320],
                            "title": "Comparative Politics : issues and trends",
                            "author": None,
                            "publisher": None,
                            "edition": None,
                            "isbn": None,
                            "verbatim_text": "Comparative Politics : issues and trends",
                            "status": "identified",
                            "uncertainty_reason": None,
                        }
                    ],
                    "items": [],
                }
            ),
        }
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, GOOGLE_API_KEY="test-key", GEMINI_VISION_RPM="60"),
            patch(
                "claim_agent.vision.generate_frame_vision_json",
                side_effect=lambda data, **_: (payloads[data], {}),
            ),
            patch("claim_agent.reconciliation.project_tracks", return_value=None),
            TestClient(create_app(Path(tmp))) as client,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = "/api/sweeps/" + sweep["id"]
            self._upload(client, base, 0, img1, [(700, 60, 795, 540)])
            self._upload(client, base, 1, img2, [(96, 60, 256, 540)])
            client.post(
                base + "/complete",
                json={
                    "ended_at": (EPOCH + timedelta(seconds=5)).isoformat(),
                    "duration_s": 5.0,
                },
            ).raise_for_status()
            client.post(base + "/reconcile").raise_for_status()
            pkt = client.get(base + "/packet").raise_for_status().json()
            self.assertEqual(pkt["totals"]["book_count"], 1)
            self.assertEqual(pkt["totals"]["books_identified"], 1)
            self.assertEqual(pkt["totals"]["books_unidentified"], 0)
            self.assertEqual(pkt["totals"]["duplicate_candidates_excluded"], 1)
            identified = [
                b for b in pkt["books"] if not b.get("duplicate_review_excluded")
            ]
            self.assertEqual(
                [b["title"] for b in identified],
                ["Comparative Politics : issues and trends"],
            )
