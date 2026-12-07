"""Read new, single-unit mug listings from the IKEA India catalogue."""

import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin

from .india_sources import ProductPage, fetch, schema_value
from .models import ItemValuationEvidence, Price

IKEA = "https://www.ikea.com"
CATALOGUE = IKEA + "/in/en/cat/mugs-cups-16045/f/white-mugs-cups-f-colors--10156/"
MUG_PATH = re.compile(r"/in/en/p/[a-z0-9-]+-mug-(?:stoneware-)?white-([0-9]{8})/")
MUG_NAME = re.compile(
    r"(.+?) Mug - (?:stoneware )?white ([0-9]+) cl(?: \([^()]+\))?", re.IGNORECASE
)


def read_listing(
    url: str, article: str, html: str, *, exact: bool
) -> tuple[str, Price] | None:
    for product in ProductPage(html).products():
        title = str(product.get("name") or "")
        match = MUG_NAME.fullmatch(title)
        row = product.get("offers")
        if (
            match is None
            or not 23 <= int(match[2]) <= 37
            or str(product.get("sku") or "").replace(".", "") != article
            or product.get("category") != "Mugs & cups"
            or schema_value(product.get("material")) not in {"porcelain", "stoneware"}
            or product.get("url") != url
            or not isinstance(row, dict)
        ):
            continue
        seller = row.get("seller") or {}
        destination = (row.get("shippingDetails") or {}).get(
            "shippingDestination"
        ) or {}
        if (
            row.get("@type") != "Offer"
            or row.get("priceCurrency") != "INR"
            or row.get("url") != url
            or schema_value(row.get("availability")) != "instock"
            or schema_value(row.get("itemCondition")) != "newcondition"
            or seller.get("name") != "IKEA"
            or seller.get("url") != IKEA + "/in/en/"
            or destination.get("addressCountry") != "IN"
        ):
            continue
        try:
            amount = Decimal(str(row.get("price")))
            if not amount.is_finite() or amount <= 0 or amount != round(amount, 2):
                continue
        except InvalidOperation:
            continue
        basis = (
            f"IKEA India listing matches user-confirmed article {article} for this mug."
            if exact
            else "Comparable to the confirmed plain white ceramic drinking mug: one new, everyday white ceramic mug. Listing capacity describes the comparable."
        )
        return match[1].casefold(), Price(
            amount=float(amount),
            currency="INR",
            market="IN",
            seller="IKEA India",
            source="IKEA India",
            url=url,
            retrieved_at=datetime.now(UTC),
            converted=False,
            condition="new",
            condition_assumed="new",
            match_basis=basis,
            listing_title=title,
            listing_format="single physical mug",
        )
    return None


def mug_offers(evidence: ItemValuationEvidence, deadline: float) -> list[Price]:
    article_number = (evidence.ikea_article_number or "").replace(".", "")
    hosts = {"www.ikea.com"}
    page = ProductPage(fetch(CATALOGUE, deadline, hosts=hosts))
    candidates = dict.fromkeys(urljoin(IKEA, href) for href, _ in page.links)
    matches: dict[str, Price] = {}
    for url in candidates:
        path = MUG_PATH.fullmatch(url.removeprefix(IKEA))
        if path is None or (article_number and path[1] != article_number):
            continue
        listing = read_listing(
            url, path[1], fetch(url, deadline, hosts=hosts), exact=bool(article_number)
        )
        if listing is not None:
            family, offer = listing
            matches.setdefault(family, offer)
        if len(matches) == (1 if article_number else 2):
            return list(matches.values())
    return []
