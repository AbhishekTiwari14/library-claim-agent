import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient
from test_evidence import CAPTURED, SWEEP, fixture_image

from claim_agent.api import create_app
from claim_agent.models import Item
from claim_agent.non_book_sources import CATALOGUE, IKEA
from claim_agent.packet import calculate_totals

ONE = IKEA + "/in/en/p/plain-mug-white-00282943/"
TWO = IKEA + "/in/en/p/everyday-mug-white-20319021/"
PROFILE = {"profile": "plain white ceramic mug"}


def product(url, sku, name, amount, *, available="InStock", currency="INR"):
    data = {
        "@type": "Product",
        "name": f"{name} Mug - white 30 cl (10 oz)",
        "sku": sku,
        "category": "Mugs & cups",
        "material": "Porcelain",
        "url": url,
        "offers": {
            "@type": "Offer",
            "price": amount,
            "priceCurrency": currency,
            "url": url,
            "availability": f"https://schema.org/{available}",
            "itemCondition": "https://schema.org/NewCondition",
            "seller": {"name": "IKEA", "url": IKEA + "/in/en/"},
            "shippingDetails": {"shippingDestination": {"addressCountry": "IN"}},
        },
    }
    return '<script type="application/ld+json">' + json.dumps(data) + "</script>"


class ItemPricingTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.client = self.enterContext(TestClient(create_app(root)))
        sweep = self.client.post("/api/sweeps", json=SWEEP).raise_for_status().json()
        self.base = f"/api/sweeps/{sweep['id']}"
        self.frame = (
            self.client.post(
                self.base + "/frames",
                data={"captured_at": CAPTURED},
                files={"image": ("synthetic.png", fixture_image(), "image/png")},
            )
            .raise_for_status()
            .json()
        )
        self.client.post(
            self.base + "/complete", json={"ended_at": CAPTURED, "duration_s": 0}
        ).raise_for_status()
        self.pages = {
            CATALOGUE: f'<a href="{ONE}">One</a><a href="{TWO}">Two</a>',
            ONE: product(ONE, "002.829.43", "Plain", "129.25"),
            TWO: product(TWO, "203.190.21", "Everyday", "399.15"),
        }

    def detect(self, category="cup"):
        boxes = [
            {"category": category, "bbox_xyxy": [20, 30, 200, 190], "confidence": 0.80}
        ]
        with patch("claim_agent.detection.detect_frame", return_value=([], boxes)):
            return (
                self.client.post(self.base + "/detect-items")
                .raise_for_status()
                .json()["items"][0]
            )

    def price(self, item, evidence=PROFILE):
        return (
            self.client.post(f"{self.base}/items/{item['id']}/value", json=evidence)
            .raise_for_status()
            .json()
        )

    def archive(self):
        return ZipFile(
            BytesIO(self.client.get(self.base + "/export").raise_for_status().content)
        )

    def test_range_retains_both_listings_and_sums_only_the_bounds(self):
        item = self.detect()
        portrait = (
            self.client.post(
                self.base + "/items/artwork",
                json={
                    "category": "portrait",
                    "bbox_xyxy": [220, 30, 380, 190],
                    "frame_ref": self.frame["frame_ref"],
                },
            )
            .raise_for_status()
            .json()
        )
        self.assertEqual(portrait["status"], "needs_appraisal")
        with patch(
            "claim_agent.non_book_sources.fetch",
            side_effect=lambda url, *a, **kw: self.pages[url],
        ) as fetch:
            price = self.price(item)
            self.assertEqual(price["status"], "range")
            self.assertEqual(fetch.call_count, 3)
        with self.archive() as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            self.assertEqual(packet["items"][0], price)
            self.assertEqual(archive.read(self.frame["frame_ref"]), fixture_image())
            self.assertEqual(packet["totals"]["items_replacement_cost_low"], 129.25)
            self.assertEqual(packet["totals"]["items_replacement_cost_high"], 399.15)
            self.assertEqual(packet["totals"]["excluded_from_totals"], 1)
            for offer, url in zip(
                price["replacement_cost"]["offers"], (ONE, TWO), strict=True
            ):
                self.assertEqual(
                    (
                        offer["url"],
                        offer["seller"],
                        offer["condition"],
                        offer["currency"],
                    ),
                    (url, "IKEA India", "new", "INR"),
                )
                self.assertTrue(offer["retrieved_at"])
                self.assertIn("Comparable", offer["match_basis"])
                self.assertIn(url, archive.read("report.html").decode())
        malformed = Item.model_validate(price)
        malformed.replacement_cost.high = 9999
        self.assertEqual(
            calculate_totals(
                [], [malformed], currency="INR", market="IN"
            ).items_replacement_cost_high,
            0,
        )

    def test_exact_article_never_falls_back_to_a_range(self):
        item = self.detect()
        with patch(
            "claim_agent.non_book_sources.fetch",
            side_effect=lambda url, *a, **kw: self.pages[url],
        ):
            exact = self.price(item, {**PROFILE, "ikea_article_number": "002.829.43"})
            self.assertEqual(exact["status"], "priced")
            amount = exact["replacement_cost"]
            self.assertEqual((amount["low"], amount["high"]), (129.25, 129.25))
            self.assertIn("00282943", amount["offers"][0]["match_basis"])
            unknown = self.price(item, {**PROFILE, "ikea_article_number": "001.234.56"})
        self.assertIsNone(unknown["replacement_cost"]["low"])
        self.assertIn("confirmed article number", unknown["valuation_review"])

    def test_unverified_comparables_and_failed_network_still_export(self):
        item = self.detect()
        self.pages[TWO] = product(
            TWO, "203.190.21", "Everyday", "399.15", available="OutOfStock"
        )
        with patch(
            "claim_agent.non_book_sources.fetch",
            side_effect=lambda url, *a, **kw: self.pages[url],
        ):
            unclear = self.price(item)
        self.assertIn("Fewer than two", unclear["valuation_review"])
        self.assertEqual(unclear["replacement_cost"]["offers"], [])
        with patch("claim_agent.non_book_sources.fetch", side_effect=TimeoutError):
            result = (
                self.client.post(self.base + "/price-items").raise_for_status().json()
            )
        self.assertIn("lookup failed", result["items"][0]["valuation_review"])
        with self.archive() as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            self.assertEqual(packet["totals"]["items_replacement_cost_high"], 0)
            self.assertIsNone(packet["items"][0]["replacement_cost"]["high"])
            self.assertIn("lookup failed", packet["review_queue"][0]["reason"])

    def test_remote_without_compatibility_skips_lookup(self):
        remote = self.detect("remote control")
        with patch("claim_agent.item_pricing.mug_offers") as lookup:
            items = (
                self.client.post(self.base + "/price-items")
                .raise_for_status()
                .json()["items"]
            )
            lookup.assert_not_called()
        self.assertEqual(items[0]["id"], remote["id"])
        self.assertIn("compatibility", items[0]["valuation_review"])
        self.assertIsNone(items[0]["replacement_cost"]["low"])
