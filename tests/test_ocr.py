"""OCR contract tests use a local synthetic reconciliation fixture."""

import json
import subprocess
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient
from PIL import Image
from test_evidence import Links
from test_reconciliation import LEFT, RIGHT, run_fixture

from claim_agent.api import create_app
from claim_agent.ocr import Word


def text_line(value: str, y: int) -> list[Word]:
    return [
        Word(token, 95, 15 + index * 20, y, 18, 12)
        for index, token in enumerate(value.split())
    ]


class OcrTest(unittest.TestCase):
    def test_supported_text_and_unreadable_crop_export_with_count_two(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with TestClient(create_app(root)) as client:
                base, frames, images, inventory = run_fixture(
                    client, [LEFT, RIGHT], [LEFT, RIGHT]
                )
                first = [
                    text_line("Title: Atlas of Rivers", 12),
                    text_line("Author: Jane Doe", 30),
                    text_line("Published by Delta Press", 48),
                ]
                with patch(
                    "claim_agent.ocr.ocr_lines", side_effect=[first, [], [], []]
                ):
                    reading = client.post(base + "/identify").raise_for_status().json()
            with TestClient(create_app(root)) as client:
                export = client.get(base + "/export").raise_for_status().content
            with ZipFile(BytesIO(export)) as archive:
                packet = json.loads(archive.read("claim_packet.json"))
                self.assertEqual(packet["books"], reading["books"])
                self.assertEqual(packet["totals"]["book_count"], 2)
                first_book, second_book = packet["books"]
                self.assertEqual(
                    (
                        first_book["title"],
                        first_book["author"],
                        first_book["publisher"],
                    ),
                    ("Atlas of Rivers", "Jane Doe", "Delta Press"),
                )
                self.assertEqual(
                    first_book["spine_reading"]["raw_text"],
                    "Title: Atlas of Rivers\nAuthor: Jane Doe\nPublished by Delta Press",
                )
                self.assertEqual(second_book["spine_reading"]["raw_text"], "")
                self.assertIsNone(second_book["title"])
                self.assertEqual(second_book["status"], "unidentified")
                self.assertEqual(
                    [book["id"] for book in packet["books"]],
                    [book["id"] for book in inventory["books"]],
                )
                self.assertTrue(
                    any(
                        r["ref_id"] == second_book["id"]
                        and "no readable text" in r["reason"]
                        for r in packet["review_queue"]
                    )
                )
                links = Links()
                links.feed(archive.read("report.html").decode("utf-8"))
                for book, box in zip(packet["books"], (LEFT, RIGHT), strict=True):
                    ref = book["frame_ref"]
                    self.assertIn(ref, links.targets)
                    self.assertEqual(ref, book["spine_reading"]["frame_ref"])
                    self.assertEqual(book["spine_reading"]["bbox_xyxy"], list(box))
                    self.assertEqual(archive.read(ref), images[0])
                    with Image.open(BytesIO(archive.read(ref))) as image:
                        image.load()
                    self.assertIsNone(book["edition"])
                    self.assertIsNone(book["isbn"])
                    self.assertIsNone(book["replacement_cost"]["amount"])
                    self.assertIsNone(book["used_value"]["amount"])
                self.assertEqual(
                    {f["frame_ref"] for f in frames},
                    set(archive.namelist()) - {"report.html", "claim_packet.json"},
                )

    def test_ocr_timeout_still_exports_the_reconciled_book(self):
        with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp))) as client:
            base, _, _, _ = run_fixture(client, [LEFT], [LEFT])
            with patch(
                "claim_agent.ocr.ocr_lines",
                side_effect=subprocess.TimeoutExpired("fixture", 0.01),
            ):
                result = client.post(base + "/identify").raise_for_status().json()
            self.assertIsNone(result["books"][0]["spine_reading"]["raw_text"])
            self.assertIn(
                "exceeded its time limit", result["review_queue"][0]["reason"]
            )
            with ZipFile(
                BytesIO(client.get(base + "/export").raise_for_status().content)
            ) as archive:
                packet = json.loads(archive.read("claim_packet.json"))
            self.assertEqual(packet["totals"]["book_count"], 1)
