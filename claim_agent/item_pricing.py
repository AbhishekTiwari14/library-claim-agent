from decimal import InvalidOperation
from time import perf_counter
from uuid import UUID

from fastapi import HTTPException

from .models import (
    ART_CATEGORIES,
    Item,
    ItemDetection,
    ItemValuationEvidence,
    PriceRange,
)
from .non_book_sources import mug_offers
from .packet import item_offer_bounds
from .storage import Storage


def value_item(item: Item, country: str, currency: str, deadline: float) -> Item:
    updated = item.model_copy(
        update={"replacement_cost": PriceRange(), "valuation_review": None}
    )
    if item.status == "needs_appraisal" or (
        item.category in ART_CATEGORIES and item.print_confirmed is not True
    ):
        updated.status = "needs_appraisal"
        return updated

    updated.status = None
    evidence = item.valuation_evidence
    if (country, currency) != ("IN", "INR"):
        updated.valuation_review = (
            "Non-book lookup currently supports India/INR sweeps."
        )
    elif item.category == "remote control":
        updated.valuation_review = "Remote control compatibility and model are unverified. No comparable replacement offer was accepted."
    elif item.category != "cup":
        updated.valuation_review = (
            "No verified listing match is available for this non-book category."
        )
    elif evidence is None:
        updated.valuation_review = "Confirm whether the saved cup is a plain white ceramic mug before comparing listings."
    else:
        try:
            offers = mug_offers(evidence, deadline)
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            InvalidOperation,
        ):
            updated.valuation_review = (
                "Non-book retailer lookup failed. No replacement price was accepted."
            )
            return updated
        exact = evidence.ikea_article_number is not None
        bounds = item_offer_bounds(offers, currency, country, 1 if exact else 2)
        if bounds:
            updated.status = "priced" if exact else "range"
            updated.replacement_cost = PriceRange(
                low=float(bounds[0]),
                high=float(bounds[1]),
                offers=offers,
                currency=currency,
                source="IKEA India",
                converted=False,
                condition_assumed="new",
                retrieved_at=max(
                    offer.retrieved_at for offer in offers if offer.retrieved_at
                ),
                url=offers[0].url if exact else None,
            )
        else:
            updated.valuation_review = (
                "No verified new local listing matched the confirmed article number."
                if exact
                else "Fewer than two comparable new local mug listings could be verified."
            )
    return updated


def price_sweep_items(store: Storage, sweep_id: UUID) -> ItemDetection:
    start = perf_counter()
    packet = store.packet(sweep_id)
    items = []
    for item in packet.items:
        updated = value_item(
            item, packet.sweep.country, packet.sweep.currency, start + 15
        )
        store.save_item_valuation(sweep_id, item, updated)
        items.append(updated)
    return ItemDetection(
        items=items, processing_ms=round((perf_counter() - start) * 1000, 2)
    )


def confirm_item_value(
    store: Storage, sweep_id: UUID, item_id: UUID, evidence: ItemValuationEvidence
) -> Item:
    packet = store.packet(sweep_id)
    item = next((line for line in packet.items if line.id == item_id), None)
    if item is None:
        raise HTTPException(404, "Item not found in this sweep.")
    if item.category != "cup" or item.status == "needs_appraisal":
        raise HTTPException(
            409, "This valuation evidence only applies to cups outside appraisal."
        )
    updated = value_item(
        item.model_copy(update={"valuation_evidence": evidence}),
        packet.sweep.country,
        packet.sweep.currency,
        perf_counter() + 15,
    )
    store.save_item_valuation(sweep_id, item, updated)
    return updated
