from html import escape

from .models import Book, Item, Packet, Totals


def calculate_totals(books: list[Book], items: list[Item]) -> Totals:
    ordinary = [book for book in books if book.status == "identified"]
    ranges = []
    for item in items:
        cost = item.replacement_cost
        if (
            item.status in {"priced", "range"}
            and cost.low is not None
            and cost.high is not None
        ):
            ranges.append((cost.low, cost.high))
    included_books = sum(
        b.replacement_cost.amount is not None or b.used_value.amount is not None
        for b in ordinary
    )
    return Totals(
        book_count=len(books),
        books_identified=len(ordinary),
        books_unidentified=sum(b.status == "unidentified" for b in books),
        books_replacement_cost=sum(
            b.replacement_cost.amount
            for b in ordinary
            if b.replacement_cost.amount is not None
        ),
        books_used_value=sum(
            b.used_value.amount for b in ordinary if b.used_value.amount is not None
        ),
        items_replacement_cost_low=sum(low for low, high in ranges),
        items_replacement_cost_high=sum(high for low, high in ranges),
        excluded_from_totals=len(books) + len(items) - included_books - len(ranges),
    )


def report_html(packet_json: str) -> str:
    packet = Packet.model_validate_json(packet_json)
    sweep, totals = packet.sweep, packet.totals
    rows = "".join(
        f"<tr><td>{b.id}</td><td>{escape(b.status)}</td>"
        f"<td>{escape(b.title or '')}</td><td>{escape(b.author or '')}</td>"
        f"<td>{escape(b.publisher or '')}</td><td>"
        f'<a href="{escape(b.frame_ref)}">Open frame</a></td></tr>'
        for b in packet.books
    )
    reviews = "".join(
        f"<li>{r.ref_id} — {escape(r.reason)}"
        + (
            f' <a href="{escape(r.evidence.frame_ref)}">Open frame</a>'
            if r.evidence
            else ""
        )
        + "</li>"
        for r in packet.review_queue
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
<thead><tr><th>Book ID</th><th>Status</th><th>Title</th><th>Author</th><th>Publisher</th><th>Evidence</th></tr></thead>
<tbody>{rows}</tbody></table>
<h2>Review queue</h2><ul>{reviews}</ul>
<p>Room and spine measurements are unavailable in this export.</p>
<p><a href="claim_packet.json">Open claim packet JSON</a></p></body></html>
"""
