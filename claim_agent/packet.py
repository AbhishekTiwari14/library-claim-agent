from decimal import Decimal
from html import escape
from urllib.parse import urlsplit

from .models import ART_CATEGORIES, Book, Item, Packet, Price, Totals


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


def calculate_totals(
    books: list[Book], items: list[Item], *, currency: str, market: str
) -> Totals:
    ordinary = [book for book in books if book.status == "identified"]
    ranges = []
    for item in items:
        cost = item.replacement_cost
        if (
            item.status in {"priced", "range"}
            and (item.category not in ART_CATEGORIES or item.print_confirmed is True)
            and cost.low is not None
            and cost.high is not None
        ):
            ranges.append((cost.low, cost.high))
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
    return Totals(
        book_count=len(books),
        books_identified=len(ordinary),
        books_unidentified=sum(b.status == "unidentified" for b in books),
        books_replacement_cost=float(sum(replacement)),
        books_used_value=float(sum(used)),
        items_replacement_cost_low=sum(low for low, high in ranges),
        items_replacement_cost_high=sum(high for low, high in ranges),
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
        f'<td><a href="{escape(item.frame_ref)}">Open item frame</a></td>'
        + (
            "<td>Appraisal required</td>"
            if item.status == "needs_appraisal"
            else "<td>User confirmed print. Unpriced</td>"
            if item.print_confirmed is True
            else "<td>Unpriced</td>"
        )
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
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Library claim packet</title></head>
<body><h1>Library claim packet</h1>
<p>Sweep {sweep.id} · {escape(sweep.country)} / {escape(sweep.currency)} · {sweep.data_kind}</p>
<p>{totals.book_count} physical books. Identified: {totals.books_identified}.
Unidentified: {totals.books_unidentified}.</p>
<p>Included book replacement cost: {sweep.currency} {totals.books_replacement_cost:.2f}.
Included used value: {sweep.currency} {totals.books_used_value:.2f}.
Lines excluded from financial totals: {totals.excluded_from_totals}.</p>
<table><caption>Book observations</caption>
<thead><tr><th>Book ID</th><th>Status</th><th>Title</th><th>Author</th><th>Publisher</th><th>Evidence</th>
<th>Spine dimensions</th><th>New replacement</th><th>Used market</th></tr></thead>
<tbody>{rows}</tbody></table>
{item_table}
<h2>Review queue</h2><ul>{reviews}</ul>
<p>Room and shelf run measurements are unavailable in this export.</p>
<p><a href="claim_packet.json">Open claim packet JSON</a></p></body></html>
"""
