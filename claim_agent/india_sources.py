"""Read current public product offers from the supported Indian retailers."""

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from time import perf_counter
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

BOOKSCAPE = "https://bookscape.com"
BOOKCHOR = "https://www.bookchor.com"
SEARCH = "https://search.bookscape.com/prod_wNsQn7vy/search"
HOSTS = {"bookscape.com", "search.bookscape.com", "www.bookchor.com"}
PHYSICAL = {"paperback", "hardcover", "hardback"}


@dataclass(frozen=True)
class Offer:
    title: str
    binding: str
    language: str
    isbn: str | None
    publisher: str | None
    amount: Decimal
    condition: str
    seller: str
    url: str
    retrieved_at: datetime


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url: str, deadline: float, *, hosts: set[str] | None = None) -> str:
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.hostname not in (hosts if hosts is not None else HOSTS)
        or parts.username is not None
        or parts.port is not None
    ):
        raise ValueError("Unsupported retailer URL")
    remaining = deadline - perf_counter()
    if remaining <= 0:
        raise TimeoutError("Pricing time limit reached")
    request = Request(
        url, headers={"User-Agent": "LibraryClaimAgent/1.0 (price lookup)"}
    )
    with build_opener(NoRedirect()).open(
        request, timeout=min(5.0, remaining)
    ) as response:
        body = response.read(2_000_001)
    if len(body) > 2_000_000:
        raise ValueError("Retailer response exceeds limit")
    return body.decode("utf-8")


class ProductPage(HTMLParser):
    def __init__(self, html: str):
        super().__init__()
        self.kind: str | None = None
        self.data: list[dict] = []
        self.next_data: dict = {}
        self.links: list[tuple[str, str]] = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "script":
            if attributes.get("type") == "application/ld+json":
                self.kind = "schema"
            elif attributes.get("id") == "__NEXT_DATA__":
                self.kind = "next"
        if tag == "a" and attributes.get("href"):
            self.links.append((attributes["href"], attributes.get("title") or ""))

    def handle_data(self, data):
        if self.kind is None:
            return
        try:
            obj = json.loads(data)
        except ValueError:
            return
        if isinstance(obj, dict):
            if self.kind == "schema":
                self.data.append(obj)
            elif self.kind == "next":
                self.next_data = obj

    def handle_endtag(self, tag):
        if tag == "script":
            self.kind = None

    def products(self) -> Iterator[dict]:
        return (value for value in self.data if value.get("@type") == "Product")


def schema_value(value: object) -> str:
    return str(value or "").rsplit("/", 1)[-1].strip().casefold()


def listed_offers(
    product: dict,
    *,
    url: str,
    seller: str,
    binding: str,
    language: str,
    isbn: str | None,
    publisher: str | None,
    condition: str,
    retrieved_at: datetime,
) -> Iterator[Offer]:
    if schema_value(binding) not in PHYSICAL or language.casefold() not in {
        "english",
        "en",
        "eng",
    }:
        return
    offers = product.get("offers", [])
    for row in [offers] if isinstance(offers, dict) else offers:
        if not isinstance(row, dict) or (
            row.get("@type") != "Offer"
            or row.get("priceCurrency") != "INR"
            or schema_value(row.get("availability")) != "instock"
            or schema_value(row.get("itemCondition")) != condition + "condition"
            or row.get("url") != url
        ):
            continue
        try:
            amount = Decimal(str(row.get("price")))
        except InvalidOperation:
            continue
        if (
            not amount.is_finite()
            or not (0 < amount <= 10_000_000)
            or amount != round(amount, 2)
        ):
            continue
        if isinstance(product.get("name"), str):
            yield Offer(
                product["name"],
                schema_value(binding),
                language,
                isbn,
                publisher,
                amount,
                condition,
                seller,
                url,
                retrieved_at,
            )


def new_offers(
    query: str, title_matches: Callable[[str], bool], deadline: float
) -> list[Offer]:
    search = json.loads(
        fetch(SEARCH + "?" + urlencode({"q": query, "page": 1, "rows": 25}), deadline)
    )
    products = search["response"]["products"]
    candidates = list(
        dict.fromkeys(
            row["slug_field"]
            for row in products
            if title_matches(row.get("title", ""))
            and re.fullmatch(r"[a-z0-9-]+", row.get("slug_field") or "")
        )
    )
    if len(candidates) > 4:
        raise ValueError("Too many matching listings to verify")
    results: list[Offer] = []
    for slug in candidates:
        url = BOOKSCAPE + "/product-details/" + slug
        page = ProductPage(fetch(url, deadline))
        retrieved = datetime.now(UTC)
        details = page.next_data["props"]["pageProps"]["ISR_product"]
        for product in page.products():
            if str(product.get("sku")) != str(details.get("fdISBN")):
                continue
            found = listed_offers(
                product,
                url=url,
                seller="Bookscape",
                binding=details["product_casing"],
                language=details["fdPublishedLanguage"],
                isbn=details["fdISBN"],
                publisher=(details.get("publisher") or {}).get("fdPublisherName"),
                condition="new",
                retrieved_at=retrieved,
            )
            results.extend(
                offer
                for offer in found
                if offer.amount == Decimal(str(details["selling_price"]))
            )
    return results


def used_offers(
    query: str,
    discovery_isbn: str | None,
    title_matches: Callable[[str], bool],
    deadline: float,
) -> list[Offer]:
    links: set[str] = set()
    for keyword in dict.fromkeys((discovery_isbn, query)):
        if not keyword:
            continue
        page = ProductPage(
            fetch(BOOKCHOR + "/search/?" + urlencode({"query": keyword}), deadline)
        )
        for href, title in page.links:
            parts = urlsplit(urljoin(BOOKCHOR, href))
            match = re.fullmatch(r"/book/([0-9A-Za-z]+)/([a-z0-9-]+)", parts.path)
            if parts.netloc != "www.bookchor.com" or match is None:
                continue
            isbn, slug = match.groups()
            if isbn == discovery_isbn or title_matches(title or slug.replace("-", " ")):
                links.add(BOOKCHOR + parts.path)
    if len(links) > 4:
        raise ValueError("Too many matching used listings to verify")
    results: list[Offer] = []
    for url in sorted(links):
        page = ProductPage(fetch(url, deadline))
        retrieved = datetime.now(UTC)
        for product in page.products():
            publisher = product.get("publisher")
            results.extend(
                listed_offers(
                    product,
                    url=url,
                    seller="Bookchor",
                    binding=product.get("bookFormat") or "",
                    language=product.get("inLanguage") or "",
                    isbn=product.get("isbn"),
                    publisher=publisher.get("name")
                    if isinstance(publisher, dict)
                    else None,
                    condition="used",
                    retrieved_at=retrieved,
                )
            )
    return results
