"""Mock detector and retail results while running the real association and export."""

import json
import os
import unittest
from datetime import timedelta
from email import policy
from email.parser import BytesParser
from io import BytesIO
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from uuid import UUID, uuid5
from zipfile import ZipFile

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from playwright.sync_api import expect, sync_playwright
from test_evidence import SWEEP, Links, live_server
from test_item_pricing import CATALOGUE, ONE, TWO, product
from test_reconciliation import EPOCH

from claim_agent.api import create_app
from claim_agent.models import Item
from claim_agent.storage import Storage

DIMENSIONS = (320, 220)
MAIN = (100, 75, 160, 135)
SECOND_CUP = (321, 45, 339, 105)
BOTTLE = (321, 135, 339, 190)


def scene(seed):
    width, height = 360, 220
    rng = Random(seed)
    image = Image.new("RGB", (width, height))
    pixels = [
        (shade,) * 3
        for shade in (rng.randrange(35, 225) for _ in range(width * height))
    ]
    image.putdata(pixels)
    return image


def staged_views():
    background = scene(15)
    draw = ImageDraw.Draw(background)
    for box, color in [(MAIN, "white"), (SECOND_CUP, "#d57122"), (BOTTLE, "#108847")]:
        draw.rectangle(box, fill=color)
    draw.text((10, 4), "SYNTHETIC ITEM TRACKING", fill="white")
    unrelated = scene(16)
    ImageDraw.Draw(unrelated).rectangle(MAIN, fill="#3454ad")
    views = [
        (background, 0, [("cup", MAIN)]),
        (background, 20, [("cup", MAIN), ("cup", SECOND_CUP), ("bottle", BOTTLE)]),
        (unrelated, 0, [("cup", MAIN)]),
    ]
    staged = {}
    for image, offset, objects in views:
        with BytesIO() as data:
            image.crop((offset, 0, offset + DIMENSIONS[0], DIMENSIONS[1])).save(
                data, "JPEG", quality=94
            )
            staged[data.getvalue()] = [
                {
                    "category": kind,
                    "confidence": 0.85,
                    "bbox_xyxy": [x1 - offset, y1, x2 - offset, y2],
                }
                for kind, (x1, y1, x2, y2) in objects
            ]
    return staged


def retail_pages():
    return {
        CATALOGUE: f'<a href="{ONE}">One</a><a href="{TWO}">Two</a>',
        ONE: product(ONE, "002.829.43", "Plain", "129.25"),
        TWO: product(TWO, "203.190.21", "Everyday", "399.15"),
    }


def fixture_app():
    # This factory is only loaded by the isolated browser test's child process.
    fixtures = staged_views()
    pages = retail_pages()
    patch(
        "claim_agent.detection.detect_frame",
        side_effect=lambda data: ([], fixtures[data]),
    ).start()
    patch(
        "claim_agent.non_book_sources.fetch",
        side_effect=lambda url, *a, **kw: pages[url],
    ).start()
    return create_app()


class ItemTrackingTest(unittest.TestCase):
    def test_legacy_item_keeps_its_id_and_price_on_first_tracking_run(self):
        staged = staged_views()
        image = next(iter(staged))
        with TemporaryDirectory() as root, TestClient(create_app(Path(root))) as client:
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            sweep_id = UUID(sweep["id"])
            base = f"/api/sweeps/{sweep_id}"
            frame = (
                client.post(
                    base + "/frames",
                    data={"captured_at": EPOCH.isoformat()},
                    files={"image": ("legacy.jpg", image, "image/jpeg")},
                )
                .raise_for_status()
                .json()
            )
            client.post(
                base + "/complete",
                json={"ended_at": EPOCH.isoformat(), "duration_s": 0},
            ).raise_for_status()
            store = Storage(Path(root))
            original_analysis = {
                "frame": frame,
                "books": [],
                "provisional": True,
                "processing_ms": 16,
            }
            with store.connection(write=True) as db:
                db.execute(
                    "INSERT INTO frame_analysis VALUES (?, ?)",
                    (frame["id"], json.dumps(original_analysis)),
                )
            existing = Item(
                id=uuid5(UUID(frame["id"]), f"item:cup:{MAIN}"),
                frame_ref=frame["frame_ref"],
                category="cup",
                bbox_xyxy=MAIN,
                confidence=0.85,
                category_source="YOLOv10n COCO",
            )
            store.save_items(sweep_id, [existing])
            pages = retail_pages()
            with patch(
                "claim_agent.non_book_sources.fetch",
                side_effect=lambda url, *a, **kw: pages[url],
            ):
                original_value = (
                    client.post(
                        f"{base}/items/{existing.id}/value",
                        json={"profile": "plain white ceramic mug"},
                    )
                    .raise_for_status()
                    .json()
                )
            with (
                patch(
                    "claim_agent.detection.detect_categories",
                    return_value=staged[image],
                ) as backfill,
                patch("claim_agent.detection.detect_frame") as full_detector,
            ):
                tracked = client.post(base + "/detect-items").raise_for_status().json()
                backfill.assert_called_once()
                full_detector.assert_not_called()
            (item,) = tracked["items"]
            self.assertEqual(item["id"], str(existing.id))
            self.assertEqual(
                item["replacement_cost"], original_value["replacement_cost"]
            )
            self.assertEqual(
                item["observations"],
                [{"frame_ref": frame["frame_ref"], "bbox_xyxy": list(MAIN)}],
            )
            after = (
                client.post(base + "/analysis/" + frame["id"]).raise_for_status().json()
            )
            self.assertEqual(after["books"], [])
            self.assertEqual(after["processing_ms"], 16)

    def test_replay_preserves_observations_review_ids_and_one_price(self):
        staged = staged_views()
        with (
            TemporaryDirectory() as root,
            TestClient(create_app(Path(root))) as client,
            patch(
                "claim_agent.detection.detect_frame",
                side_effect=lambda data: ([], staged[data]),
            ) as detect,
        ):
            sweep = client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
            base = f"/api/sweeps/{sweep['id']}"
            frames = []
            for index, data in enumerate(staged):
                upload = {"image": ("view.jpg", data, "image/jpeg")}
                fields = {"captured_at": (EPOCH + timedelta(seconds=index)).isoformat()}
                frame = (
                    client.post(base + "/frames", files=upload, data=fields)
                    .raise_for_status()
                    .json()
                )
                frames.append(frame)
                path = base + "/analysis/" + frame["id"]
                self.assertEqual(
                    client.post(path).raise_for_status().json(),
                    client.post(path).raise_for_status().json(),
                )
            self.assertEqual(client.get(base + "/packet").json()["items"], [])
            client.post(
                base + "/complete",
                json={"ended_at": EPOCH.isoformat(), "duration_s": 2},
            ).raise_for_status()
            collected = client.post(base + "/detect-items").raise_for_status().json()
            self.assert_scene(collected["items"], collected["review_queue"], frames)
            main = collected["items"][0]
            pages = retail_pages()
            with patch(
                "claim_agent.non_book_sources.fetch",
                side_effect=lambda url, *a, **kw: pages[url],
            ):
                valued = (
                    client.post(
                        f"{base}/items/{main['id']}/value",
                        json={"profile": "plain white ceramic mug"},
                    )
                    .raise_for_status()
                    .json()
                )
            self.assertEqual(valued["status"], "range")
            with TestClient(create_app(Path(root))) as restarted:
                again = restarted.post(base + "/detect-items").raise_for_status().json()
                self.assertEqual(again["items"][0], valued)
                self.assertEqual(
                    [item["id"] for item in again["items"]],
                    [item["id"] for item in collected["items"]],
                )
                self.assertEqual(again["review_queue"], collected["review_queue"])
                with ZipFile(
                    BytesIO(restarted.get(base + "/export").raise_for_status().content)
                ) as zip_file:
                    packet = json.loads(zip_file.read("claim_packet.json"))
                    self.assertEqual(
                        packet["totals"]["items_replacement_cost_low"], 129.25
                    )
                    self.assertEqual(
                        packet["totals"]["items_replacement_cost_high"], 399.15
                    )
                    self.assertEqual(packet["totals"]["excluded_from_totals"], 2)
            self.assertEqual(detect.call_count, 3)

    def assert_scene(self, items, reviews, frames):
        self.assertEqual([i["category"] for i in items], ["cup", "cup", "bottle"])
        primary, later_cup, bottle = items
        self.assertEqual(len({i["id"] for i in items}), 3)
        self.assertEqual(primary["frame_ref"], frames[0]["frame_ref"])
        self.assertEqual(
            [obs["frame_ref"] for obs in primary["observations"]],
            [f["frame_ref"] for f in frames[:2]],
        )
        self.assertEqual(primary["observations"][1]["bbox_xyxy"], [80, 75, 140, 135])
        for item in (later_cup, bottle):
            self.assertEqual(item["frame_ref"], frames[1]["frame_ref"])
            self.assertEqual(len(item["observations"]), 1)
        (holds,) = [r for r in reviews if "Non-book frame overlap" in r["reason"]]
        self.assertEqual(holds["evidence"]["frame_ref"], frames[2]["frame_ref"])

    def test_staged_browser_end_sweep_to_priced_zip(self):
        with (
            TemporaryDirectory() as root,
            patch.dict(os.environ, GOOGLE_API_KEY="", GEMINI_API_KEY=""),
            live_server(
                Path(root), factory="test_item_tracking:fixture_app", app_dir="tests"
            ) as server,
            sync_playwright() as pw,
        ):
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page()
            page.add_init_script("""navigator.mediaDevices.getUserMedia = async ({ video }) => {
              if (!video) return new AudioContext().createMediaStreamDestination().stream;
              const canvas = document.createElement('canvas');
              canvas.width = 320; canvas.height = 220;
              const context = canvas.getContext('2d');
              setInterval(() => context.fillRect(0, 0, 320, 220), 100);
              return canvas.captureStream(10);
            };""")
            page.route(
                "**/api/sweeps",
                lambda route: route.continue_(
                    post_data=json.dumps(
                        {**route.request.post_data_json, "data_kind": "fixture"}
                    )
                ),
            )
            images = list(staged_views())
            uploaded: dict[str, bytes] = {}

            def replace_media(route):
                request = route.request
                message = BytesParser(policy=policy.default).parsebytes(
                    b"Content-Type: "
                    + request.headers["content-type"].encode("ascii")
                    + b"\r\n\r\n"
                    + request.post_data_buffer
                )
                fields = {
                    str(
                        part.get_param("name", header="content-disposition")
                    ): part.get_content()
                    for part in message.iter_parts()
                    if part.get_filename() is None
                }
                data = images[len(uploaded)]
                path = "/api/sweeps/" + request.url.split("/api/sweeps/")[1]
                response = server.post(
                    path,
                    data=fields,
                    files={"image": ("staged.jpg", data, "image/jpeg")},
                ).raise_for_status()
                uploaded[response.json()["frame_ref"]] = data
                route.fulfill(status=response.status_code, json=response.json())

            page.route("**/frames", replace_media)
            page.goto(str(server.base_url))
            page.get_by_role("button", name="Start sweep").click()
            expect(page.locator("#frames a")).to_have_count(3, timeout=35000)
            end = perf_counter()
            page.get_by_role("button", name="End sweep").click()
            download = page.get_by_role("link", name="Download claim packet")
            with page.expect_download() as initial:
                download.click(timeout=30000)
            with ZipFile(initial.value.path()) as zip_file:
                initial_packet = json.loads(zip_file.read("claim_packet.json"))
            print(
                f"Staged browser End sweep to ZIP {(perf_counter() - end) * 1000:.2f} ms",
                flush=True,
            )
            self.assert_scene(
                initial_packet["items"],
                initial_packet["review_queue"],
                initial_packet["frames"],
            )
            buttons = page.get_by_role(
                "button", name="Confirm plain white ceramic mug and check prices"
            )
            expect(buttons).to_have_count(2)
            buttons.first.click()
            expect(page.locator("#item-pricing")).to_contain_text("INR 129.25–399.15")
            with page.expect_download() as updated:
                download.click()
            with ZipFile(updated.value.path()) as zip_file:
                packet = json.loads(zip_file.read("claim_packet.json"))
                self.assertEqual(packet["totals"]["items_replacement_cost_low"], 129.25)
                self.assertEqual(
                    packet["totals"]["items_replacement_cost_high"], 399.15
                )
                links = Links()
                links.feed(zip_file.read("report.html").decode())
                for line in packet["items"]:
                    self.assertIn(line["frame_ref"], links.targets)
                    for observation in line["observations"]:
                        ref = observation["frame_ref"]
                        self.assertEqual(zip_file.read(ref), uploaded[ref])
            browser.close()
