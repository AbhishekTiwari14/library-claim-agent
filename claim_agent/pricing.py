"""Price only verified India/INR print offers for identified books."""

from __future__ import annotations

import math
import os
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import InvalidOperation
from threading import Lock
from time import perf_counter
from uuid import UUID

from fastapi import HTTPException

from .india_sources import Offer, new_offers, used_offers
from .models import Book, Price, Review, Valuation
from .storage import Storage

DEFAULT_PRICING_DEADLINE_S = 90.0
DEFAULT_PRICING_PER_ITEM_TIMEOUT_S = 20.0
DEFAULT_PRICING_CONCURRENCY = 3

PAPERS = re.compile(
    r"\bpapers?\s*[-:]?\s*(?:1|i|l)\s*(?:&|and)\s*(?:paper\s*[-:]?\s*)?(?:2|ii|ll)\b",
    re.IGNORECASE,
)
EXCEPTIONAL = re.compile(
    r"\b(?:rare edition|signed (?:copy|edition|by)|autographed|antiquarian|limited edition)\b",
    re.IGNORECASE,
)
APPRAISAL_INR = 10_000


def title_key(title: str) -> str:
    base = PAPERS.sub("", re.sub(r"\(\s*acs?\s*\)", "", title, flags=re.IGNORECASE))
    return re.sub(
        r"^(?:a|an|the) ", "", " ".join(re.findall(r"[a-z0-9]+", base.casefold()))
    )


def same_title(captured: str, listing: str) -> bool:
    return title_key(captured) == title_key(listing)


def matches_book(book: Book, offer: Offer) -> bool:
    if not book.title or not same_title(book.title, offer.title):
        return False
    if book.isbn and re.sub(r"[^0-9Xx]", "", book.isbn) != offer.isbn:
        return False
    if book.edition and not book.isbn:
        return False
    if book.publisher and title_key(book.publisher) != title_key(offer.publisher or ""):
        return False
    text = book.spine_reading.raw_text if book.spine_reading else ""
    return bool(PAPERS.search(offer.title)) == bool(
        PAPERS.search(book.title + "\n" + (text or ""))
    )


def select(
    book: Book, offers: list[Offer], kind: str, seller: str
) -> tuple[Offer | None, str]:
    eligible = [
        offer
        for offer in offers
        if offer.condition == kind and matches_book(book, offer)
    ]
    if not eligible:
        return (
            None,
            f"No verified {kind} India/INR print offer for this work was found on {seller}.",
        )
    if len({(offer.isbn, offer.binding) for offer in eligible}) > 1:
        return (
            None,
            f"Ambiguous {kind} offer matches on {seller}; confirm the listing edition or format.",
        )
    return min(eligible, key=lambda offer: offer.amount), ""


def quote(offer: Offer | None, book: Book) -> Price:
    if offer is None:
        return Price()
    basis = (
        "Listing ISBN matches the captured ISBN."
        if book.isbn
        else "Same English work in print; work-level equivalent. Captured edition and ISBN are unverified."
    )
    if PAPERS.search(offer.title):
        basis += " The spine and listing both cover Papers I and II."
    return Price(
        amount=float(offer.amount),
        currency="INR",
        market="IN",
        seller=offer.seller,
        source=offer.seller,
        url=offer.url,
        retrieved_at=offer.retrieved_at,
        converted=False,
        condition=offer.condition,
        condition_assumed=offer.condition,
        match_basis=basis,
        listing_title=offer.title,
        listing_format=offer.binding,
        listing_isbn=offer.isbn,
    )


def _pricing_deadline_s() -> float:
    raw = os.environ.get("PRICING_DEADLINE_S", "").strip()
    if not raw:
        return DEFAULT_PRICING_DEADLINE_S
    try:
        val = float(raw)
        return (
            max(5.0, min(240.0, val))
            if math.isfinite(val)
            else DEFAULT_PRICING_DEADLINE_S
        )
    except ValueError:
        return DEFAULT_PRICING_DEADLINE_S


def _per_item_timeout_s() -> float:
    raw = os.environ.get("PRICING_PER_ITEM_TIMEOUT_S", "").strip()
    if not raw:
        return DEFAULT_PRICING_PER_ITEM_TIMEOUT_S
    try:
        val = float(raw)
        return (
            max(2.0, min(60.0, val))
            if math.isfinite(val)
            else DEFAULT_PRICING_PER_ITEM_TIMEOUT_S
        )
    except ValueError:
        return DEFAULT_PRICING_PER_ITEM_TIMEOUT_S


def _pricing_concurrency() -> int:
    raw = os.environ.get("PRICING_CONCURRENCY", "").strip()
    if not raw:
        return DEFAULT_PRICING_CONCURRENCY
    try:
        return max(1, min(6, int(raw)))
    except ValueError:
        return DEFAULT_PRICING_CONCURRENCY


def value_book(
    book: Book,
    country: str,
    currency: str,
    deadline: float,
    *,
    offer_cache: dict[tuple, list[Offer]] | None = None,
    cache_lock: Lock | None = None,
) -> tuple[Book, list[str]]:
    updated = book.model_copy(
        update={"replacement_cost": Price(), "used_value": Price()}
    )
    text = book.spine_reading.raw_text if book.spine_reading else ""
    if book.status == "needs_appraisal" or EXCEPTIONAL.search(
        " ".join((book.title or "", book.edition or "", text or ""))
    ):
        updated.status = "needs_appraisal"
        return updated, [
            "Manual appraisal required. Both automatic book prices are excluded."
        ]
    if book.status != "identified" or not book.title:
        return updated, [
            "New and used prices are unavailable until the book is identified."
        ]
    if book.duplicate_review_excluded:
        return updated, [
            "Excluded from financial totals pending duplicate physical copy review."
        ]
    if (country, currency) != ("IN", "INR"):
        return updated, [
            "New and used lookup is currently supported for India/INR sweeps."
        ]

    def title_matches(title: str) -> bool:
        return same_title(book.title or "", title)

    def _cached_lookup(key: tuple, fn) -> list[Offer]:
        if offer_cache is None or cache_lock is None:
            return fn()
        with cache_lock:
            if key in offer_cache:
                return offer_cache[key]
        result = fn()
        with cache_lock:
            offer_cache.setdefault(key, result)
        return result

    # The short title prefix works with the retailer's ranked catalogue search.
    # The full normalized title and paper coverage are checked on the product page.
    normalized_key = title_key(book.title)
    new_query = " ".join(normalized_key.split()[:4])
    new: Offer | None = None
    try:
        new_candidates = _cached_lookup(
            ("new", normalized_key, new_query),
            lambda: new_offers(new_query, title_matches, deadline),
        )
        new, new_note = select(book, new_candidates, "new", "Bookscape")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, InvalidOperation):
        new, new_note = (
            None,
            "New offer lookup failed; no replacement amount was accepted.",
        )
    try:
        lookup_isbn = book.isbn or (new.isbn if new else None)
        used_candidates = _cached_lookup(
            ("used", normalized_key, lookup_isbn),
            lambda: used_offers(normalized_key, lookup_isbn, title_matches, deadline),
        )
        used, used_note = select(book, used_candidates, "used", "Bookchor")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, InvalidOperation):
        used, used_note = None, "Used offer lookup failed; no used amount was accepted."
    if any(
        offer is not None and offer.amount >= APPRAISAL_INR for offer in (new, used)
    ):
        updated.status = "needs_appraisal"
        return updated, [
            "A verified offer reaches the INR 10,000 appraisal threshold. Both automatic prices are excluded."
        ]
    updated.replacement_cost = quote(new, book)
    updated.used_value = quote(used, book)
    return updated, [note for note in (new_note, used_note) if note]


def price_sweep(store: Storage, sweep_id: UUID) -> Valuation:
    start = perf_counter()
    with store.connection() as db:
        sweep = store.sweep_row(db, sweep_id)
        identified = store.identification(db, sweep_id)
        if identified is None:
            raise HTTPException(409, "Read the book spines before pricing this sweep.")
    sweep_deadline = start + _pricing_deadline_s()
    per_item_budget = _per_item_timeout_s()
    offer_cache: dict[tuple, list[Offer]] = {}
    cache_lock = Lock()
    workers = _pricing_concurrency()

    def price_one(book: Book) -> tuple[Book, list[str]]:
        item_deadline = min(sweep_deadline, perf_counter() + per_item_budget)
        return value_book(
            book,
            sweep["country"],
            sweep["currency"],
            item_deadline,
            offer_cache=offer_cache,
            cache_lock=cache_lock,
        )

    if workers == 1 or len(identified.books) <= 1:
        priced = [price_one(book) for book in identified.books]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            priced = list(pool.map(price_one, identified.books))

    books: list[Book] = []
    reviews = list(identified.review_queue)
    for updated, reasons in priced:
        books.append(updated)
        if reasons:
            reviews.append(
                Review(
                    ref_id=updated.id,
                    reason=" ".join(reasons),
                    evidence=updated.observations[0] if updated.observations else None,
                )
            )
    result = Valuation(
        books=books,
        review_queue=reviews,
        processing_ms=round((perf_counter() - start) * 1000, 2),
    )
    store.save_valuation(sweep_id, identified, result)
    return result
