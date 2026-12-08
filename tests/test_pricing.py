"""Deterministic pricing checks through the app and its export path."""

import json
import unittest
from datetime import UTC, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient
from test_ocr import text_line
from test_reconciliation import LEFT, RIGHT, run_fixture

from claim_agent.api import create_app
from claim_agent.india_sources import Offer, new_offers, used_offers

NOW = datetime(2026, 1, 2, tzinfo=UTC)
TITLE = "Atlas of Rivers"


def offer(kind="new", amount="450.25", isbn="9780000000001"):
    seller = "Bookscape" if kind == "new" else "Bookchor"
    return Offer(
        TITLE,
        "paperback",
        "English",
        isbn,
        "Delta Press",
        Decimal(amount),
        kind,
        seller,
        "https://seller.example/fixture",
        NOW,
    )


class PricingTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.client = TestClient(create_app(Path(tmp.name)))
        self.addCleanup(self.client.close)

    def identify(self, title=TITLE):
        self.base, self.frames, self.images, _ = run_fixture(
            self.client, [LEFT, RIGHT], [LEFT, RIGHT]
        )
        with patch(
            "claim_agent.ocr.ocr_lines",
            side_effect=[
                [text_line("Title: " + title, 12)],
                [],
                [],
                [],
            ],
        ):
            self.client.post(self.base + "/identify").raise_for_status()

    def lookup(self, new=None, used=None):
        with (
            patch("claim_agent.pricing.new_offers", return_value=new or []) as find_new,
            patch(
                "claim_agent.pricing.used_offers", return_value=used or []
            ) as find_used,
        ):
            result = self.client.post(self.base + "/price").raise_for_status().json()
        return result, find_new, find_used

    def export(self):
        bundle = self.client.get(self.base + "/export").raise_for_status().content
        with ZipFile(BytesIO(bundle)) as archive:
            packet = json.loads(archive.read("claim_packet.json"))
            report = archive.read("report.html").decode()
            for frame, image in zip(self.frames, self.images, strict=True):
                self.assertEqual(archive.read(frame["frame_ref"]), image)
        self.assertEqual(packet["totals"]["book_count"], 2)
        return packet, report

    def test_verified_new_and_used_offers_export_with_provenance(self):
        self.identify()
        result, _, _ = self.lookup([offer()], [offer("used", "210.50")])
        packet, report = self.export()
        self.assertEqual(result["books"], packet["books"])
        priced, unreadable = packet["books"]
        self.assertIsNone(priced["isbn"])
        self.assertIsNone(priced["edition"])
        for field, kind, seller, price in (
            ("replacement_cost", "new", "Bookscape", 450.25),
            ("used_value", "used", "Bookchor", 210.5),
        ):
            quote = priced[field]
            self.assertEqual(
                (
                    quote["market"],
                    quote["currency"],
                    quote["seller"],
                    quote["condition"],
                    quote["amount"],
                ),
                ("IN", "INR", seller, kind, price),
            )
            self.assertEqual(quote["retrieved_at"], "2026-01-02T00:00:00Z")
            self.assertEqual(quote["listing_format"], "paperback")
            self.assertIn("work-level equivalent", quote["match_basis"])
            self.assertIsNone(unreadable[field]["amount"])
            self.assertIn(quote["url"], report)
        self.assertEqual(packet["totals"]["books_replacement_cost"], 450.25)
        self.assertEqual(packet["totals"]["books_used_value"], 210.5)

    def test_conflicting_variants_leave_the_new_offer_unpriced(self):
        self.identify()
        self.lookup([offer(), offer(isbn="9780000000002")], [offer("used", "210.50")])
        packet, _ = self.export()
        self.assertIsNone(packet["books"][0]["replacement_cost"]["amount"])
        self.assertEqual(packet["totals"]["books_used_value"], 210.5)
        self.assertTrue(
            any(
                "Ambiguous new offer" in row["reason"] for row in packet["review_queue"]
            )
        )

    def test_missing_used_offer_keeps_verified_new_amount(self):
        self.identify()
        self.lookup([offer()], [])
        packet, _ = self.export()
        self.assertEqual(packet["totals"]["books_replacement_cost"], 450.25)
        self.assertIsNone(packet["books"][0]["used_value"]["amount"])
        self.assertTrue(
            any("No verified used" in row["reason"] for row in packet["review_queue"])
        )

    def test_signed_edition_skips_retailers_and_is_excluded(self):
        self.identify(TITLE + " Signed Edition")
        _, find_new, find_used = self.lookup([offer()], [offer("used")])
        find_new.assert_not_called()
        find_used.assert_not_called()
        packet, _ = self.export()
        self.assertEqual(packet["books"][0]["status"], "needs_appraisal")
        self.assertEqual(packet["totals"]["books_replacement_cost"], 0)
        self.assertEqual(packet["totals"]["books_used_value"], 0)
        self.assertEqual(packet["totals"]["excluded_from_totals"], 2)

    def test_high_value_quote_routes_both_amounts_to_appraisal(self):
        self.identify()
        self.lookup([offer(amount="10000")], [offer("used", "210.50")])
        packet, _ = self.export()
        self.assertEqual(packet["books"][0]["status"], "needs_appraisal")
        self.assertEqual(packet["totals"]["books_replacement_cost"], 0)
        self.assertEqual(packet["totals"]["books_used_value"], 0)

    def test_lookup_failure_still_exports_book_evidence(self):
        self.identify()
        with (
            patch("claim_agent.pricing.new_offers", side_effect=TimeoutError),
            patch("claim_agent.pricing.used_offers", side_effect=OSError),
        ):
            self.client.post(self.base + "/price").raise_for_status()
        packet, _ = self.export()
        self.assertEqual(packet["totals"]["books_replacement_cost"], 0)
        self.assertEqual(packet["totals"]["books_used_value"], 0)
        self.assertTrue(
            any(
                "New offer lookup failed" in row["reason"]
                and "Used offer lookup failed" in row["reason"]
                for row in packet["review_queue"]
            )
        )


class RetailerParsingTest(unittest.TestCase):
    def test_parses_current_product_price_and_explicit_used_condition(self):
        new_url = "https://bookscape.com/product-details/atlas-of-rivers-9780000000001"
        used_url = "https://www.bookchor.com/book/9780000000001/atlas-of-rivers"
        search = json.dumps(
            {
                "response": {
                    "products": [{"title": TITLE, "slug_field": new_url.split("/")[-1]}]
                }
            }
        )
        product = {"@type": "Product", "name": TITLE, "sku": "9780000000001"}
        schema_offer = {
            "@type": "Offer",
            "priceCurrency": "INR",
            "availability": "InStock",
        }
        new_page = {
            **product,
            "offers": {
                **schema_offer,
                "url": new_url,
                "price": 450.25,
                "itemCondition": "NewCondition",
            },
        }
        details = {
            "props": {
                "pageProps": {
                    "ISR_product": {
                        "fdISBN": "9780000000001",
                        "product_casing": "Paperback",
                        "fdPublishedLanguage": "English",
                        "selling_price": 450.25,
                    }
                }
            }
        }
        new_html = (
            '<script type="application/ld+json">' + json.dumps(new_page) + "</script>"
            '<script id="__NEXT_DATA__">' + json.dumps(details) + "</script>"
        )
        used_page = {
            **product,
            "offers": [
                {
                    **schema_offer,
                    "url": used_url,
                    "price": "210.50",
                    "itemCondition": "https://schema.org/UsedCondition",
                }
            ],
            "isbn": "9780000000001",
            "bookFormat": "https://schema.org/Paperback",
            "inLanguage": "ENGLISH",
        }
        used_html = (
            '<script type="application/ld+json">' + json.dumps(used_page) + "</script>"
        )

        def response(url, _deadline):
            if "search.bookscape.com" in url:
                return search
            if url == new_url:
                return new_html
            if url == used_url:
                return used_html
            return f'<a href="{used_url}" title="{TITLE}">View book</a>'

        with patch("claim_agent.india_sources.fetch", side_effect=response):
            (new,) = new_offers("atlas of rivers", lambda name: name == TITLE, 0)
            (used,) = used_offers(
                "atlas of rivers", new.isbn, lambda name: name == TITLE, 0
            )
        self.assertEqual((new.amount, new.condition), (Decimal("450.25"), "new"))
        self.assertEqual((used.amount, used.condition), (Decimal("210.50"), "used"))

    def test_bookscape_filters_non_english_and_missing_author_before_cap(self):
        new_url = "https://bookscape.com/product-details/eleven-minutes-9780060589288"
        search = json.dumps(
            {
                "response": {
                    "products": [
                        {
                            "title": "Eleven Minutes",
                            "PublishedLanguage": "Tamil",
                            "availability": "Available",
                            "Casing": "Paperback",
                            "contributor": ["Paulo Coelho"],
                            "slug_field": "eleven-minutes-ta-1",
                        },
                        {
                            "title": "Eleven Minutes",
                            "PublishedLanguage": "Hindi",
                            "availability": "Available",
                            "Casing": "Paperback",
                            "contributor": ["Paulo Coelho"],
                            "slug_field": "eleven-minutes-hi-2",
                        },
                        {
                            "title": "Eleven Minutes",
                            "PublishedLanguage": "English",
                            "availability": "Available",
                            "Casing": "Paperback",
                            "contributor": ["Other Author"],
                            "slug_field": "eleven-minutes-other-3",
                        },
                        {
                            "title": "Eleven Minutes",
                            "PublishedLanguage": "English",
                            "availability": "Available",
                            "Casing": "Paperback",
                            "contributor": ["null null"],
                            "slug_field": "eleven-minutes-null-4",
                        },
                        {
                            "title": "Eleven Minutes",
                            "PublishedLanguage": "English",
                            "availability": "Out Of Stock",
                            "Casing": "Paperback",
                            "contributor": ["Paulo Coelho"],
                            "slug_field": "eleven-minutes-oos-5",
                        },
                        {
                            "title": "Eleven Minutes",
                            "PublishedLanguage": "English",
                            "availability": "Available",
                            "Casing": "Paperback",
                            "contributor": ["Paulo Coelho"],
                            "slug_field": "eleven-minutes-9780060589288",
                        },
                    ]
                }
            }
        )
        new_page = {
            "@type": "Product",
            "name": "Eleven Minutes",
            "sku": "9780060589288",
            "offers": {
                "@type": "Offer",
                "priceCurrency": "INR",
                "availability": "InStock",
                "url": new_url,
                "price": 1638,
                "itemCondition": "NewCondition",
            },
        }
        details = {
            "props": {
                "pageProps": {
                    "ISR_product": {
                        "fdISBN": "9780060589288",
                        "product_casing": "Paperback",
                        "fdPublishedLanguage": "Eng",
                        "selling_price": 1638,
                        "publisher": {"fdPublisherName": "HarperCollins"},
                        "contributors": [{"name": "Paulo Coelho"}],
                    }
                }
            }
        }
        new_html = (
            '<script type="application/ld+json">' + json.dumps(new_page) + "</script>"
            '<script id="__NEXT_DATA__">' + json.dumps(details) + "</script>"
        )

        def response(url, _deadline):
            if "search.bookscape.com" in url:
                return search
            if url == new_url:
                return new_html
            raise AssertionError(f"Unexpected filtered URL fetched: {url}")

        with patch("claim_agent.india_sources.fetch", side_effect=response):
            offers = new_offers(
                "eleven minutes",
                lambda name: name.casefold() == "eleven minutes",
                0,
                author="Paulo Coelho",
            )
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0].isbn, "9780060589288")
        self.assertEqual(offers[0].author, "Paulo Coelho")
        self.assertEqual(offers[0].amount, Decimal(1638))

    def test_persistent_offer_cache_enforces_freshness_and_market(self):
        import os
        import sqlite3
        from datetime import timedelta

        fresh_now = datetime.now(UTC)
        fresh_new = Offer(
            TITLE,
            "paperback",
            "English",
            "9780000000001",
            "Delta Press",
            Decimal("450.25"),
            "new",
            "Bookscape",
            "https://bookscape.com/product-details/atlas-of-rivers-9780000000001",
            fresh_now,
            author="Jane Doe",
        )
        fresh_used = Offer(
            TITLE,
            "paperback",
            "English",
            "9780000000001",
            "Delta Press",
            Decimal("210.50"),
            "used",
            "Bookchor",
            "https://www.bookchor.com/book/9780000000001/atlas-of-rivers",
            fresh_now,
            author="Jane Doe",
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with TestClient(create_app(root)) as client:
                base1, _, _, _ = run_fixture(client, [LEFT, RIGHT], [LEFT, RIGHT])
                with patch(
                    "claim_agent.ocr.ocr_lines",
                    side_effect=[[text_line("Title: " + TITLE, 12)], [], [], []],
                ):
                    client.post(base1 + "/identify").raise_for_status()
                with (
                    patch("claim_agent.pricing.new_offers", return_value=[fresh_new]),
                    patch("claim_agent.pricing.used_offers", return_value=[fresh_used]),
                ):
                    client.post(base1 + "/price").raise_for_status()

                # Second sweep within TTL reuses verified IN/INR cache with zero live retailer calls.
                base2, _, _, _ = run_fixture(client, [LEFT, RIGHT], [LEFT, RIGHT])
                with patch(
                    "claim_agent.ocr.ocr_lines",
                    side_effect=[[text_line("Title: " + TITLE, 12)], [], [], []],
                ):
                    client.post(base2 + "/identify").raise_for_status()
                with (
                    patch(
                        "claim_agent.pricing.new_offers",
                        side_effect=AssertionError(
                            "Should reuse fresh new offer cache"
                        ),
                    ),
                    patch(
                        "claim_agent.pricing.used_offers",
                        side_effect=AssertionError(
                            "Should reuse fresh used offer cache"
                        ),
                    ),
                ):
                    client.post(base2 + "/price").raise_for_status()
                pkt2 = client.get(base2 + "/packet").raise_for_status().json()
                self.assertEqual(pkt2["totals"]["books_replacement_cost"], 450.25)
                self.assertEqual(pkt2["totals"]["books_used_value"], 210.50)

                # Corrupting freshness beyond TTL forces live re-lookup rather than reusing stale price.
                from contextlib import closing

                stale_ts = (fresh_now - timedelta(hours=48)).isoformat()
                with closing(sqlite3.connect(root / "claims.sqlite3")) as db, db:
                    db.execute("UPDATE offer_cache SET retrieved_at = ?", (stale_ts,))
                base3, _, _, _ = run_fixture(client, [LEFT, RIGHT], [LEFT, RIGHT])
                with patch(
                    "claim_agent.ocr.ocr_lines",
                    side_effect=[[text_line("Title: " + TITLE, 12)], [], [], []],
                ):
                    client.post(base3 + "/identify").raise_for_status()
                with (
                    patch("claim_agent.pricing.new_offers", return_value=[]) as fn_new,
                    patch(
                        "claim_agent.pricing.used_offers", return_value=[]
                    ) as fn_used,
                    patch.dict(os.environ, {"PRICING_OFFER_CACHE_TTL_S": "3600"}),
                ):
                    client.post(base3 + "/price").raise_for_status()
                    fn_new.assert_called_once()
                    fn_used.assert_called_once()
                pkt3 = client.get(base3 + "/packet").raise_for_status().json()
                self.assertEqual(pkt3["totals"]["books_replacement_cost"], 0.0)
