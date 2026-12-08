from decimal import Decimal
from html import escape
from urllib.parse import urlsplit

from .models import ART_CATEGORIES, Book, Item, Packet, Price, Room, Totals


def accepted_price(price: Price, currency: str, market: str, condition: str) -> bool:
    return bool(
        price.amount is not None
        and 0 < price.amount < float("inf")
        and price.currency == currency
        and price.market == market
        and price.condition == condition
        and price.converted is False
        and price.seller
        and price.source
        and price.retrieved_at
        and price.match_basis
        and price.listing_title
        and price.listing_format
        and price.url
        and urlsplit(price.url).scheme == "https"
    )


def item_offer_bounds(
    offers: list[Price], currency: str, market: str, count: int
) -> tuple[Decimal, Decimal] | None:
    if (
        len(offers) != count
        or len({offer.url for offer in offers}) != count
        or any(not accepted_price(offer, currency, market, "new") for offer in offers)
    ):
        return None
    prices = [Decimal(str(offer.amount)) for offer in offers]
    return min(prices), max(prices)


def item_bounds(
    item: Item, currency: str, market: str
) -> tuple[Decimal, Decimal] | None:
    if item.status not in {"priced", "range"} or (
        item.category in ART_CATEGORIES and item.print_confirmed is not True
    ):
        return None
    cost = item.replacement_cost
    expected = item_offer_bounds(
        cost.offers, currency, market, 1 if item.status == "priced" else 2
    )
    if expected is None or cost.low is None or cost.high is None:
        return None
    if expected == (Decimal(str(cost.low)), Decimal(str(cost.high))):
        return expected
    return None


def calculate_totals(
    books: list[Book], items: list[Item], *, currency: str, market: str
) -> Totals:
    ordinary = [
        book
        for book in books
        if book.status == "identified" and not book.duplicate_review_excluded
    ]
    ranges = [
        bounds for item in items if (bounds := item_bounds(item, currency, market))
    ]
    replacement, used = [], []
    included_books = 0
    for book in ordinary:
        new_ok = accepted_price(book.replacement_cost, currency, market, "new")
        used_ok = accepted_price(book.used_value, currency, market, "used")
        included_books += new_ok or used_ok
        if new_ok:
            replacement.append(Decimal(str(book.replacement_cost.amount)))
        if used_ok:
            used.append(Decimal(str(book.used_value.amount)))
    confirmed = [book for book in books if not book.duplicate_review_excluded]
    duplicates_excluded = len(books) - len(confirmed)
    return Totals(
        book_count=len(confirmed),
        books_identified=sum(book.status == "identified" for book in confirmed),
        books_unidentified=sum(b.status == "unidentified" for b in confirmed),
        duplicate_candidates_excluded=duplicates_excluded,
        books_replacement_cost=float(sum(replacement)),
        books_used_value=float(sum(used)),
        items_replacement_cost_low=float(sum(low for low, _ in ranges)),
        items_replacement_cost_high=float(sum(high for _, high in ranges)),
        excluded_from_totals=len(books) + len(items) - included_books - len(ranges),
    )


def offer_cell(price: Price, currency: str, market: str, condition: str) -> str:
    if not accepted_price(price, currency, market, condition):
        return "<td>No verified offer</td>"
    assert price.url and price.seller and price.amount is not None
    assert price.retrieved_at and price.match_basis
    return (
        f"<td>{escape(currency)} {price.amount:.2f} · {condition} · "
        f'<a href="{escape(price.url)}">{escape(price.seller)}</a>'
        f" · {price.retrieved_at.date().isoformat()} UTC"
        f"<br>{escape(price.match_basis)}</td>"
    )


def spine_cell(book: Book) -> str:
    measurement = book.spine_measurement
    if (
        measurement is None
        or measurement.height_cm is None
        or measurement.thickness_cm is None
    ):
        return "<td>Unmeasured</td>"
    return (
        f"<td>{measurement.height_cm:.2f} cm high, {measurement.thickness_cm:.2f} cm thick"
        f"<br>Manual planar calibration ({measurement.confidence} confidence)"
        f'<br><a href="{escape(measurement.frame_ref)}">Open measurement frame</a></td>'
    )


def item_value_cell(item: Item, currency: str, market: str) -> str:
    bounds = item_bounds(item, currency, market)
    if bounds is None:
        if item.status == "needs_appraisal":
            return "<td>Appraisal required</td>"
        return (
            "<td>User confirmed print. Unpriced</td>"
            if item.print_confirmed
            else "<td>Unpriced</td>"
        )
    low, high = bounds
    value = f"{low:.2f}" if item.status == "priced" else f"{low:.2f}–{high:.2f}"
    sources = []
    for offer in item.replacement_cost.offers:
        assert offer.url and offer.seller and offer.retrieved_at and offer.match_basis
        sources.append(
            f'<a href="{escape(offer.url)}">{escape(offer.seller)}</a> '
            f"{escape(offer.listing_title or '')} · {currency} {offer.amount:.2f} · new · "
            f"{offer.retrieved_at.date().isoformat()} UTC<br>{escape(offer.match_basis)}"
        )
    return f"<td>{escape(currency)} {value}<br>" + "<br>".join(sources) + "</td>"


def room_geometry_html(room: Room) -> str:
    rows = []
    for label, wall, link in (
        ("Wall 1", room.wall_measurement, "Open wall measurement frame"),
        (
            "Wall 2",
            room.adjacent_wall_measurement,
            "Open adjacent wall measurement frame",
        ),
    ):
        if not wall:
            continue
        if wall.width_m is None or wall.height_m is None or wall.area_m2 is None:
            estimate = escape(wall.review_reason or "Measurement unavailable.")
        else:
            estimate = (
                f"{wall.width_m:.3f} m wide, {wall.height_m:.3f} m high, {wall.area_m2:.3f} m². "
                f"Manual planar calibration ({wall.confidence} confidence)."
            )
        rows.append(
            f'<p>{label}. {estimate} <a href="{escape(wall.frame_ref)}">{link}</a></p>'
        )

    if (
        room.length_m is not None
        and room.width_m is not None
        and room.height_m is not None
        and room.floor_area_m2 is not None
        and room.wall_area_m2 is not None
        and room.floor_area_ft2 is not None
        and room.wall_area_ft2 is not None
    ):
        rows.append(
            f"<p>Room estimate from two calibrated adjacent walls. "
            f"{room.length_m:.3f} m long, {room.width_m:.3f} m wide, {room.height_m:.3f} m high. "
            f"Floor area {room.floor_area_m2:.3f} m² ({room.floor_area_ft2:.2f} ft²). "
            f"Gross wall area {room.wall_area_m2:.3f} m² ({room.wall_area_ft2:.2f} ft²). "
            "Gross wall area includes doors and windows.</p>"
        )
    elif room.geometry_review_reason:
        rows.append(
            f"<p>Whole-room areas unavailable. {escape(room.geometry_review_reason)}</p>"
        )
    else:
        rows.append("<p>No calibrated room measurement is available.</p>")
    return "".join(rows)


def report_html(packet_json: str) -> str:
    packet = Packet.model_validate_json(packet_json)
    sweep, totals = packet.sweep, packet.totals
    rows = "".join(
        f"<tr><td>{b.id}</td><td>{escape(b.status)}</td>"
        f"<td>{escape(b.title or '')}</td><td>{escape(b.author or '')}</td>"
        f"<td>{escape(b.publisher or '')}</td><td>"
        f'<a href="{escape(b.frame_ref)}">Open frame</a></td>'
        + spine_cell(b)
        + (
            offer_cell(b.replacement_cost, sweep.currency, sweep.country, "new")
            + offer_cell(b.used_value, sweep.currency, sweep.country, "used")
            if b.status == "identified"
            else "<td>—</td><td>—</td>"
        )
        + "</tr>"
        for b in packet.books
    )
    reviews = "".join(
        f"<li>{r.ref_id} — {escape(r.reason)}"
        + (
            f' <a href="{escape(frame_ref)}">Open frame</a>'
            if (frame_ref := r.evidence.frame_ref if r.evidence else r.frame_ref)
            else ""
        )
        + "</li>"
        for r in packet.review_queue
    )
    item_rows = "".join(
        f"<tr><td>{item.id}</td><td>{escape(item.category or '')}</td>"
        f'<td><a href="{escape(item.frame_ref)}">Open item frame</a>'
        + "".join(
            f'<br><a href="{escape(observation.frame_ref)}">View {index}</a>'
            for index, observation in enumerate(item.observations, 1)
            if observation.frame_ref != item.frame_ref
        )
        + "</td>"
        + item_value_cell(item, sweep.currency, sweep.country)
        + "</tr>"
        for item in packet.items
    )
    item_table = (
        "<table><caption>Non-book inventory</caption><thead><tr><th>Item ID</th>"
        "<th>Category</th><th>Evidence</th><th>Valuation</th></tr></thead>"
        f"<tbody>{item_rows}</tbody></table>"
        if item_rows
        else ""
    )
    shelving_rows = "".join(
        f"<p>Wall {1 if measurement.slot == 'first' else 2}. "
        f'<a href="{escape(measurement.frame_ref)}">Open shelving measurement frame</a>. '
        + (
            f"{measurement.shelf_run_m:.3f} m of shelf run. "
            if measurement.shelf_run_m is not None
            else ""
        )
        + (
            f"{measurement.covered_area_m2:.3f} m² of shelved wall area."
            if measurement.covered_area_m2 is not None
            else ""
        )
        + "</p>"
        for measurement in packet.room.shelving_measurements
    )
    run_display = (
        f"{totals.shelf_run_m:.3f} m"
        if totals.shelf_run_m is not None
        else "Unavailable"
    )
    area = packet.room.shelved_wall_area_m2
    area_display = f"{area:.3f} m²" if area is not None else "Unavailable"
    duplicate_note = (
        f" Unresolved duplicate candidates excluded for review: {totals.duplicate_candidates_excluded}."
        if totals.duplicate_candidates_excluded
        else ""
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Library claim packet</title></head>
<body><h1>Library claim packet</h1>
<p>Sweep {sweep.id} · {escape(sweep.country)} / {escape(sweep.currency)} · {sweep.data_kind}</p>
<p>{totals.book_count} physical books. Identified: {totals.books_identified}.
Unidentified: {totals.books_unidentified}.{duplicate_note}</p>
<p>Included book replacement cost: {sweep.currency} {totals.books_replacement_cost:.2f}.
Included used value: {sweep.currency} {totals.books_used_value:.2f}.
Included non-book replacement cost: {sweep.currency} {totals.items_replacement_cost_low:.2f}–{totals.items_replacement_cost_high:.2f}.
Lines excluded from financial totals: {totals.excluded_from_totals}.</p>
<table><caption>Book observations</caption>
<thead><tr><th>Book ID</th><th>Status</th><th>Title</th><th>Author</th><th>Publisher</th><th>Evidence</th>
<th>Spine dimensions</th><th>New replacement</th><th>Used market</th></tr></thead>
<tbody>{rows}</tbody></table>
{item_table}
<h2>Room geometry</h2>{room_geometry_html(packet.room)}
<h2>Shelving</h2><p>Shelf run: {run_display}. Shelved wall area: {area_display}.</p>{shelving_rows}
<h2>Review queue</h2><ul>{reviews}</ul>
<p><a href="claim_packet.json">Open claim packet JSON</a></p></body></html>
"""


def final_summary(packet: Packet) -> str:
    """Build a deterministic spoken summary strictly from the validated packet."""
    sweep, totals, room = packet.sweep, packet.totals, packet.room
    dup_summary = (
        f" ({totals.duplicate_candidates_excluded} unresolved duplicate "
        f"{'candidate' if totals.duplicate_candidates_excluded == 1 else 'candidates'} "
        f"excluded for review)"
        if totals.duplicate_candidates_excluded
        else ""
    )
    parts = [
        f"Claim summary for {sweep.country} in {sweep.currency}.",
        f"Books: {totals.book_count} physical{dup_summary}, {totals.books_identified} identified, {totals.books_unidentified} unidentified.",
        f"Included book replacement total: {sweep.currency} {totals.books_replacement_cost:.2f}; used value: {sweep.currency} {totals.books_used_value:.2f}.",
    ]
    if packet.items:
        if totals.items_replacement_cost_high > 0:
            parts.append(
                f"Non-book items: {len(packet.items)} recorded, included replacement range "
                f"{sweep.currency} {totals.items_replacement_cost_low:.2f} to {totals.items_replacement_cost_high:.2f}."
            )
        else:
            parts.append(
                f"Non-book items: {len(packet.items)} recorded, none included in financial totals."
            )
    else:
        parts.append("Non-book items: 0 recorded.")
    if totals.excluded_from_totals:
        parts.append(
            f"{totals.excluded_from_totals} inventory lines are excluded from financial totals."
        )
    if (
        room.floor_area_m2 is not None
        and room.wall_area_m2 is not None
        and room.floor_area_ft2 is not None
        and room.wall_area_ft2 is not None
    ):
        parts.append(
            f"Room floor area: {room.floor_area_m2:.2f} square metres ({room.floor_area_ft2:.2f} square feet). "
            f"Gross wall area: {room.wall_area_m2:.2f} square metres ({room.wall_area_ft2:.2f} square feet)."
        )
    else:
        parts.append("Room floor and wall areas are currently unmeasured.")
    if totals.shelf_run_m is not None or room.shelved_wall_area_m2 is not None:
        shelf_bits = []
        if totals.shelf_run_m is not None:
            shelf_bits.append(f"shelf run {totals.shelf_run_m:.2f} metres")
        if room.shelved_wall_area_m2 is not None:
            shelf_bits.append(
                f"shelved wall area {room.shelved_wall_area_m2:.2f} square metres"
            )
        parts.append("Shelving: " + ", ".join(shelf_bits) + ".")
    else:
        parts.append("Shelf run and shelved wall area are currently unmeasured.")
    parts.append(f"Review queue items: {len(packet.review_queue)}.")
    if any(
        token in r.reason.casefold()
        for r in packet.review_queue
        for token in (
            "fallback",
            "partial",
            "429",
            "503",
            "504",
            "readtimeout",
            "timeout",
            "unavailable",
        )
    ):
        parts.append(
            "Incomplete inventory warning: automated vision recognition was partially or completely unavailable for this sweep, so counts, titles, and values are incomplete and require review."
        )
    return " ".join(parts)
