"""Read current public product offers from the supported Indian retailers."""

import json
import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from html import unescape
from html.parser import HTMLParser
from threading import Lock
from time import monotonic, perf_counter, sleep
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

BOOKSCAPE = "https://bookscape.com"
BOOKCHOR = "https://www.bookchor.com"
SEARCH = "https://search.bookscape.com/prod_wNsQn7vy/search"
HOSTS = {"bookscape.com", "search.bookscape.com", "www.bookchor.com"}
PHYSICAL = {"paperback", "hardcover", "hardback"}
_HOST_LOCKS = {host: Lock() for host in HOSTS}
_HOST_NEXT_AT: dict[str, float] = {}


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
    author: str | None = None


_AUTHOR_IGNORE_TOKENS = {
    "dr",
    "mr",
    "mrs",
    "ms",
    "prof",
    "sir",
    "ph",
    "phd",
    "d",
    "jr",
    "sr",
    "ii",
    "iii",
    "ed",
    "eds",
    "null",
    "none",
    "unknown",
    "na",
}


def _author_tokens(value: str | None) -> list[str]:
    if not value:
        return []
    tokens = re.sub(r"[^a-z0-9]+", " ", value.casefold()).split()
    return [t for t in tokens if len(t) > 1 and t not in _AUTHOR_IGNORE_TOKENS]


def authors_compatible(expected: str | None, actual: str | None) -> bool:
    """Verify two author strings can represent the same author without rejecting missing metadata."""
    exp = _author_tokens(expected)
    act = _author_tokens(actual)
    if not exp or not act:
        return True
    exp_set = set(exp)
    act_set = set(act)
    shared = exp_set & act_set
    if exp[-1] in act_set or act[-1] in exp_set:
        return True
    return len(shared) >= min(2, len(exp_set), len(act_set))


def _is_english_language(language: object) -> bool:
    if not isinstance(language, str):
        return language is None
    cleaned = language.strip().casefold()
    return not cleaned or cleaned in {"english", "en", "eng"}


def _is_bookscape_available(availability: object) -> bool:
    if not isinstance(availability, str):
        return True
    cleaned = availability.strip().casefold()
    if not cleaned:
        return True
    return "out of stock" not in cleaned and cleaned != "unavailable"


def _join_names(raw: object) -> str | None:
    if isinstance(raw, str):
        tokens = _author_tokens(raw)
        return raw.strip() if tokens else None
    if isinstance(raw, dict):
        return _join_names(raw.get("name"))
    if isinstance(raw, list):
        names = [name for item in raw if (name := _join_names(item))]
        return ", ".join(dict.fromkeys(names)) if names else None
    return None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _host_min_interval_s() -> float:
    raw = os.environ.get("PRICING_HOST_MIN_INTERVAL_S", "").strip()
    if not raw:
        return 0.2
    try:
        return max(0.0, min(5.0, float(raw)))
    except ValueError:
        return 0.2


def fetch(url: str, deadline: float, *, hosts: set[str] | None = None) -> str:
    parts = urlsplit(url)
    allowed = hosts if hosts is not None else HOSTS
    if (
        parts.scheme != "https"
        or parts.hostname not in allowed
        or parts.username is not None
        or parts.port is not None
    ):
        raise ValueError("Unsupported retailer URL")
    host = parts.hostname or ""
    interval = _host_min_interval_s()
    if interval > 0 and host in _HOST_LOCKS:
        with _HOST_LOCKS[host]:
            now = monotonic()
            target = max(now, _HOST_NEXT_AT.get(host, 0.0))
            wait_s = max(0.0, target - now)
            if perf_counter() + wait_s >= deadline:
                raise TimeoutError("Pricing time limit reached")
            _HOST_NEXT_AT[host] = target + interval
        if wait_s > 0:
            sleep(wait_s)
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
    author: str | None = None,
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
                author=author,
            )


def new_offers(
    query: str,
    title_matches: Callable[[str], bool],
    deadline: float,
    *,
    author: str | None = None,
    publisher: str | None = None,
) -> list[Offer]:
    search = json.loads(
        fetch(SEARCH + "?" + urlencode({"q": query, "page": 1, "rows": 25}), deadline)
    )
    products = search["response"]["products"]
    expected_pub = (
        re.sub(r"[^a-z0-9]+", " ", publisher.casefold()).strip() if publisher else ""
    )
    candidates_by_slug: dict[str, dict] = {}
    for row in products:
        slug = row.get("slug_field")
        if not (
            title_matches(row.get("title", ""))
            and re.fullmatch(r"[a-z0-9-]+", slug or "")
        ):
            continue
        if not _is_english_language(row.get("PublishedLanguage")):
            continue
        if not _is_bookscape_available(row.get("availability")):
            continue
        casing = row.get("Casing")
        if casing and schema_value(casing) not in PHYSICAL:
            continue
        row_author = _join_names(row.get("contributor"))
        if author and (not row_author or not authors_compatible(author, row_author)):
            continue
        row_pub = row.get("publisher") if isinstance(row.get("publisher"), str) else ""
        if expected_pub and row_pub:
            norm_row_pub = re.sub(r"[^a-z0-9]+", " ", row_pub.casefold()).strip()
            if norm_row_pub and norm_row_pub != expected_pub:
                continue
        candidates_by_slug.setdefault(slug, row)
    candidates = list(candidates_by_slug)
    if len(candidates) > 4:
        raise ValueError("Too many matching listings to verify")
    results: list[Offer] = []
    for slug in candidates:
        row = candidates_by_slug[slug]
        url = BOOKSCAPE + "/product-details/" + slug
        page = ProductPage(fetch(url, deadline))
        retrieved = datetime.now(UTC)
        details = page.next_data["props"]["pageProps"]["ISR_product"]
        page_author = _join_names(details.get("contributors")) or _join_names(
            row.get("contributor")
        )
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
                author=page_author or _join_names(product.get("author")),
            )
            results.extend(
                offer
                for offer in found
                if offer.amount == Decimal(str(details["selling_price"]))
            )
    return results


_BOOKCHOR_CARD_RE = re.compile(
    r'href="(https://www\.bookchor\.com/book/[0-9A-Za-z]+/[a-z0-9-]+)"[^>]*>([^<]*)</a></h3>\s*<p>([^<]*)</p>',
    re.DOTALL,
)


def used_offers(
    query: str,
    discovery_isbn: str | None,
    title_matches: Callable[[str], bool],
    deadline: float,
    *,
    author: str | None = None,
) -> list[Offer]:
    links: set[str] = set()
    for keyword in dict.fromkeys((discovery_isbn, query)):
        if not keyword:
            continue
        html = fetch(BOOKCHOR + "/search/?" + urlencode({"query": keyword}), deadline)
        card_authors: dict[str, str] = {}
        for href, _, raw_author in _BOOKCHOR_CARD_RE.findall(html):
            parts = urlsplit(urljoin(BOOKCHOR, href))
            clean_author = unescape(raw_author).strip()
            if parts.netloc == "www.bookchor.com" and clean_author:
                card_authors[BOOKCHOR + parts.path] = clean_author
        page = ProductPage(html)
        for href, title in page.links:
            parts = urlsplit(urljoin(BOOKCHOR, href))
            match = re.fullmatch(r"/book/([0-9A-Za-z]+)/([a-z0-9-]+)", parts.path)
            if parts.netloc != "www.bookchor.com" or match is None:
                continue
            isbn, slug = match.groups()
            full_url = BOOKCHOR + parts.path
            card_author = card_authors.get(full_url)
            if (
                author
                and isbn != discovery_isbn
                and card_author
                and not authors_compatible(author, card_author)
            ):
                continue
            if isbn == discovery_isbn or title_matches(title or slug.replace("-", " ")):
                links.add(full_url)
    if len(links) > 4:
        raise ValueError("Too many matching used listings to verify")
    results: list[Offer] = []
    for url in sorted(links):
        page = ProductPage(fetch(url, deadline))
        retrieved = datetime.now(UTC)
        fallback_pub: str | None = None
        fallback_author: str | None = None
        for item in page.data:
            pub_obj = item.get("publisher")
            if (
                isinstance(pub_obj, dict)
                and pub_obj.get("name")
                and fallback_pub is None
            ):
                fallback_pub = str(pub_obj["name"])
            if fallback_author is None:
                fallback_author = _join_names(item.get("author"))
        for product in page.products():
            publisher = product.get("publisher")
            prod_pub = (
                publisher.get("name") if isinstance(publisher, dict) else fallback_pub
            )
            prod_author = _join_names(product.get("author")) or fallback_author
            results.extend(
                listed_offers(
                    product,
                    url=url,
                    seller="Bookchor",
                    binding=product.get("bookFormat") or "",
                    language=product.get("inLanguage") or "",
                    isbn=product.get("isbn"),
                    publisher=prod_pub,
                    condition="used",
                    retrieved_at=retrieved,
                    author=prod_author,
                )
            )
    return results
