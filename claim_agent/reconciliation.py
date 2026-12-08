"""Conservative association for overlapping views of a shelf."""

import math
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from io import BytesIO
from threading import Lock
from uuid import UUID, uuid5

import numpy as np
from PIL import Image

from .alignment import Alignment, Box, Features, align, features
from .book_evidence import panel_like_region
from .models import Book, Frame, FrameBookBox, Reconciliation, Review, SpineReading
from .pricing import EXCEPTIONAL, title_key
from .storage import Storage
from .vision import (
    ValidatedBookProposal,
    VisionSweepResult,
    analyze_sweep_with_vision,
)

UNIDENTIFIED = "Identity, dimensions and prices are unsupported by the detector."


@dataclass
class Track:
    book: Book
    box: Box
    last_seen: "ShelfView"


@dataclass
class ShelfView:
    frame: Frame
    data: bytes
    gray: np.ndarray
    boxes: list[Box]
    keypoints: Features | None = None

    def visual_features(self) -> Features:
        if self.keypoints is None:
            self.keypoints = features(self.data, self.boxes)
        return self.keypoints


def project_tracks(
    previous: ShelfView, current: ShelfView, boxes: list[Box]
) -> tuple[list[Box], Alignment | None] | None:
    frame = current.frame
    same_dimensions = (previous.frame.width_px, previous.frame.height_px) == (
        frame.width_px,
        frame.height_px,
    )
    shift = translation(previous.gray, current.gray) if same_dimensions else None
    if shift is not None:
        dx = round(shift[0] * frame.width_px / current.gray.shape[1])
        dy = round(shift[1] * frame.height_px / current.gray.shape[0])
        return [(x1 + dx, y1 + dy, x2 + dx, y2 + dy) for x1, y1, x2, y2 in boxes], None
    aligned = align(previous.visual_features(), current.visual_features())
    if aligned is None:
        return None
    return [aligned.project(box) for box in boxes], aligned


def corroborate_link(
    track: Track, anchor: ShelfView, current: ShelfView, box: Box
) -> bool:
    if track.last_seen is anchor:
        return True
    # A track can be projected through views that did not observe it. Recheck the
    # last actual evidence, including surrounding features that repeated artwork
    # or lettering on a different spine cannot supply.
    source = track.book.observations[-1].bbox_xyxy
    projection = project_tracks(track.last_seen, current, [source])
    if projection is None:
        return False
    (projected,), alignment = projection
    return iou(projected, box) >= 0.50 and (
        alignment is None
        or (
            alignment.supports_link(source, box)
            and alignment.supports_context(source, box)
        )
    )


def thumbnail(data: bytes) -> np.ndarray:
    with Image.open(BytesIO(data)) as image:
        gray = image.convert("L")
        gray.thumbnail((192, 192), Image.Resampling.BILINEAR)
        return np.asarray(gray, dtype=np.float64) / 255


def translation(previous: np.ndarray, current: np.ndarray) -> tuple[int, int] | None:
    """Estimate a translation and reject weak or competing image alignments."""
    if previous.shape != current.shape or min(previous.shape) < 8:
        return None
    height, width = previous.shape
    window = np.outer(np.hanning(height), np.hanning(width))
    a = np.fft.fft2((previous - previous.mean()) * window)
    b = np.fft.fft2((current - current.mean()) * window)
    cross = b * a.conj()
    response = np.fft.ifft2(cross / np.maximum(np.abs(cross), 1e-9)).real
    y, x = np.unravel_index(response.argmax(), response.shape)
    peak = response[y, x]
    for oy in (-1, 0, 1):
        for ox in (-1, 0, 1):
            response[(y + oy) % height, (x + ox) % width] = -np.inf
    if peak < 0.10 or peak < 1.5 * response.max():
        return None
    dx = int(x if x <= width // 2 else x - width)
    dy = int(y if y <= height // 2 else y - height)
    if (width - abs(dx)) * (height - abs(dy)) < 0.70 * width * height:
        return None
    a = previous[max(-dy, 0) : height - max(dy, 0), max(-dx, 0) : width - max(dx, 0)]
    b = current[max(dy, 0) : height - max(-dy, 0), max(dx, 0) : width - max(-dx, 0)]
    if min(a.std(), b.std()) < 0.03:
        return None
    correlation = ((a - a.mean()) * (b - b.mean())).mean() / (a.std() * b.std())
    return (dx, dy) if correlation >= 0.92 else None


def iou(a: Box, b: Box) -> float:
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    intersection = width * height
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - intersection
    return intersection / union


def live_excluded_boxes(store: Storage, sweep_id: UUID, analysis: dict) -> list[Box]:
    with store.connection() as db:
        exclusions = store.exclusions(db, sweep_id)
        sources = [
            store.find_frame(db, sweep_id, exclusion.frame_ref)
            for exclusion in exclusions
        ]
    if not exclusions or not analysis["books"]:
        return []
    frame = Frame.model_validate(analysis["frame"])
    boxes: list[Box] = [
        FrameBookBox(frame_ref=frame.frame_ref, bbox_xyxy=book["bbox_xyxy"]).bbox_xyxy
        for book in analysis["books"]
    ]
    current = None
    hidden = []
    for exclusion, source in zip(exclusions, sources, strict=True):
        box = exclusion.bbox_xyxy
        if source.sha256 == frame.sha256 and box in boxes:
            hidden.append(box)
            continue
        if current is None:
            data = store.evidence_bytes(sweep_id, frame)
            current = ShelfView(frame, data, thumbnail(data), boxes)
        source_data = store.evidence_bytes(sweep_id, source)
        previous = ShelfView(source, source_data, thumbnail(source_data), [box])
        projection = project_tracks(previous, current, [box])
        if projection is None:
            continue
        (projected,), aligned = projection
        matches = [
            (score, candidate)
            for candidate in boxes
            if (score := iou(projected, candidate)) >= 0.30
        ]
        if len(matches) == 1:
            overlap, candidate = matches[0]
            if overlap >= 0.50 and (
                aligned is None or aligned.supports_link(box, candidate)
            ):
                hidden.append(candidate)
    return hidden


def review(frame: Frame, index: int, evidence: FrameBookBox, reason: str) -> Review:
    return Review(
        ref_id=uuid5(frame.id, f"review:{index}"), reason=reason, evidence=evidence
    )


def admission_candidates(
    frame: Frame,
    data: bytes,
    observations: list[FrameBookBox],
    duplicate_targets: dict[Box, Box],
) -> tuple[list[tuple[int, FrameBookBox]], list[Review]]:
    candidates: list[tuple[int, FrameBookBox]] = []
    reviews = []
    with Image.open(BytesIO(data)) as source:
        image = source.convert("RGB")
    # YOLO proposes boxes in descending confidence order. Preserve their original indices.
    for index, observation in enumerate(observations):
        bbox = observation.bbox_xyxy
        overlapping = [
            prior.bbox_xyxy
            for _, prior in candidates
            if iou(bbox, prior.bbox_xyxy) >= 0.70
        ]
        if overlapping:
            if len(overlapping) == 1:
                duplicate_targets[bbox] = overlapping[0]
            reason = "Overlapping book proposal in the same frame held as a likely duplicate."
        elif panel_like_region(image, bbox):
            reason = "A broad, low-detail colored surface dominates this box. Confirm there is a physical book before counting it."
        else:
            candidates.append((index, observation))
            continue
        reviews.append(review(frame, index, observation, reason))
    return candidates, reviews


def _box_center(box: Box) -> tuple[float, float]:
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def _box_area(box: Box) -> int:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _tokens_roughly_equal(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)):
        return abs(len(a) - len(b)) <= 2
    return False


def _token_overlap_ratio(tokens_a: list[str], tokens_b: list[str]) -> tuple[int, float]:
    if not tokens_a or not tokens_b:
        return 0, 0.0
    hits = 0
    for ta in tokens_a:
        if any(_tokens_roughly_equal(ta, tb) for tb in tokens_b):
            hits += 1
    denom = min(len(tokens_a), len(tokens_b))
    return hits, (hits / denom if denom else 0.0)


def _titles_compatible(existing_title: str | None, candidate_title: str | None) -> bool:
    if not existing_title or not candidate_title:
        return True
    k1, k2 = title_key(existing_title), title_key(candidate_title)
    if not k1 or not k2:
        return True
    if k1 == k2:
        return True
    t1, t2 = k1.split(), k2.split()
    if set(t1) <= set(t2) or set(t2) <= set(t1):
        return True
    _, ratio = _token_overlap_ratio(t1, t2)
    return ratio >= 0.65


def _titles_same_work(
    title_a: str | None,
    author_a: str | None,
    title_b: str | None,
    author_b: str | None,
) -> bool:
    if not title_a or not title_b:
        return False
    k1, k2 = title_key(title_a), title_key(title_b)
    if not k1 or not k2:
        return False
    if k1 != k2:
        t1, t2 = k1.split(), k2.split()
        _, ratio = _token_overlap_ratio(t1, t2)
        shorter, longer = (t1, t2) if len(t1) <= len(t2) else (t2, t1)
        prefix_match = longer[: len(shorter)] == shorter and (
            len(shorter) >= 2 or len(shorter[0]) >= 5
        )
        if not (ratio >= 0.70 or prefix_match):
            return False
    if author_a and author_b:
        a1, a2 = set(title_key(author_a).split()), set(title_key(author_b).split())
        if a1 and a2 and not (a1 & a2):
            return False
    return True


_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "into",
    "vol",
    "volume",
    "edition",
    "part",
    "book",
    "paper",
    "based",
    "all",
    "are",
    "per",
    "only",
    "you",
    "need",
}


def _content_tokens(text: str | None) -> list[str]:
    if not text:
        return []
    return [
        tok
        for tok in title_key(text).split()
        if len(tok) >= 3 and tok not in _STOPWORDS
    ]


def _track_anchor_matches_prop(book: Book, prop: ValidatedBookProposal) -> bool:
    """Strict work match across unaligned views (requires title or rich verbatim match)."""
    if book.title and prop.title:
        return _titles_same_work(book.title, book.author, prop.title, prop.author)
    if book.author and prop.author:
        a1, a2 = (
            set(title_key(book.author).split()),
            set(title_key(prop.author).split()),
        )
        if a1 and a2 and not (a1 & a2):
            return False
    raw_a = " ".join(
        p
        for p in (
            book.title,
            book.spine_reading.raw_text if book.spine_reading else None,
        )
        if p
    )
    raw_b = " ".join(p for p in (prop.title, prop.verbatim_text) if p)
    toks_a = _content_tokens(raw_a)
    toks_b = _content_tokens(raw_b)
    hits, ratio = _token_overlap_ratio(toks_a, toks_b)
    if hits >= 2 and (ratio >= 0.50 or bool(book.author and prop.author)):
        return True
    bigrams_a = {f"{toks_a[i]} {toks_a[i + 1]}" for i in range(len(toks_a) - 1)}
    bigrams_b = {f"{toks_b[i]} {toks_b[i + 1]}" for i in range(len(toks_b) - 1)}
    return hits >= 2 and bool(bigrams_a & bigrams_b)


def _verbatim_supports_secondary_match(book: Book, prop: ValidatedBookProposal) -> bool:
    if book.title and prop.title:
        return _titles_compatible(book.title, prop.title)
    raw_a = " ".join(
        p
        for p in (
            book.title,
            book.spine_reading.raw_text if book.spine_reading else None,
        )
        if p
    )
    raw_b = " ".join(p for p in (prop.title, prop.verbatim_text) if p)
    toks_a = _content_tokens(raw_a)
    toks_b = _content_tokens(raw_b)
    if toks_a and toks_b:
        _, ratio = _token_overlap_ratio(toks_a, toks_b)
        if ratio >= 0.50:
            return True
    # Cropped edge fragments (e.g. "BOOK-2" vs "MPS-001 BOOK-2") retain distinctive codes.
    raw_compact_a = title_key(raw_a)
    raw_compact_b = title_key(raw_b)
    return bool(raw_compact_a and raw_compact_b) and (
        (len(raw_compact_b) >= 4 and raw_compact_b in raw_compact_a)
        or (len(raw_compact_a) >= 4 and raw_compact_a in raw_compact_b)
    )


def _proposal_richness(
    title: str | None,
    author: str | None,
    publisher: str | None,
    edition: str | None,
    isbn: str | None,
    raw_text: str | None,
) -> tuple[int, int, int]:
    return (
        len(title or ""),
        sum(bool(v) for v in (title, author, publisher, edition, isbn)),
        len(raw_text or ""),
    )


def _book_from_proposal(book_id: UUID, prop: ValidatedBookProposal) -> Book:
    reading = SpineReading(
        **prop.box.model_dump(exclude={"model"}),
        read_bbox_xyxy=prop.box.bbox_xyxy,
        rotation_degrees=0,
        raw_text=prop.verbatim_text,
        engine="Gemini Vision",
        model=prop.model,
        uncertainty_reason=prop.uncertainty_reason,
        processing_ms=prop.processing_ms,
    )
    return Book(
        id=book_id,
        frame_ref=prop.frame.frame_ref,
        status=prop.status,
        title=prop.title,
        author=prop.author,
        publisher=prop.publisher,
        edition=prop.edition,
        isbn=prop.isbn,
        observations=[prop.box],
        spine_reading=reading,
    )


def _merge_proposal(book: Book, prop: ValidatedBookProposal) -> list[Review]:
    notes: list[Review] = []
    book.observations.append(prop.box)
    existing_raw = book.spine_reading.raw_text if book.spine_reading else None
    existing_score = _proposal_richness(
        book.title,
        book.author,
        book.publisher,
        book.edition,
        book.isbn,
        existing_raw,
    )
    new_score = _proposal_richness(
        prop.title,
        prop.author,
        prop.publisher,
        prop.edition,
        prop.isbn,
        prop.verbatim_text,
    )
    existing_area = _box_area(book.spine_reading.bbox_xyxy) if book.spine_reading else 0
    prop_area = _box_area(prop.box.bbox_xyxy)
    if (book.title is None and prop.title is not None) or (
        book.title is not None
        and prop.title is not None
        and _titles_compatible(book.title, prop.title)
        and (
            len(prop.title) > len(book.title)
            or prop_area > 1.35 * max(1, existing_area)
        )
    ):
        book.title = prop.title

    if prop.author and not book.author:
        book.author = prop.author
    if prop.publisher and not book.publisher:
        book.publisher = prop.publisher
    if prop.edition and not book.edition:
        book.edition = prop.edition
    if prop.isbn and not book.isbn:
        book.isbn = prop.isbn

    if new_score > existing_score or (
        prop.title is not None
        and _titles_compatible(book.title, prop.title)
        and prop_area > 1.35 * max(1, existing_area)
    ):
        book.spine_reading = SpineReading(
            **prop.box.model_dump(exclude={"model"}),
            read_bbox_xyxy=prop.box.bbox_xyxy,
            rotation_degrees=0,
            raw_text=prop.verbatim_text or existing_raw,
            engine="Gemini Vision",
            model=prop.model,
            uncertainty_reason=prop.uncertainty_reason,
            processing_ms=prop.processing_ms,
        )

    combined = " ".join(
        part
        for part in (
            book.title,
            book.edition,
            book.spine_reading.raw_text if book.spine_reading else None,
        )
        if part
    )
    if (
        book.status == "needs_appraisal"
        or prop.status == "needs_appraisal"
        or (combined and EXCEPTIONAL.search(combined))
    ):
        book.status = "needs_appraisal"
    elif book.title is not None:
        book.status = "identified"

    return notes


def _fit_neighborhood_box_transform(
    pairs: list[tuple[Box, Box]],
) -> tuple[float, float, float, float]:
    """Fit (sx, sy, tx, ty) mapping source view boxes into target view coordinates."""
    src_centers = np.array([_box_center(s) for s, _ in pairs], dtype=np.float64)
    dst_centers = np.array([_box_center(d) for _, d in pairs], dtype=np.float64)
    src_span_x = float(src_centers[:, 0].max() - src_centers[:, 0].min())
    src_span_y = float(src_centers[:, 1].max() - src_centers[:, 1].min())
    dst_span_x = float(dst_centers[:, 0].max() - dst_centers[:, 0].min())
    dst_span_y = float(dst_centers[:, 1].max() - dst_centers[:, 1].min())

    size_ratios_w = [(d[2] - d[0]) / max(1.0, float(s[2] - s[0])) for s, d in pairs]
    size_ratios_h = [(d[3] - d[1]) / max(1.0, float(s[3] - s[1])) for s, d in pairs]
    sx = (
        dst_span_x / src_span_x
        if src_span_x >= 40.0 and dst_span_x >= 20.0
        else float(np.median(size_ratios_w))
    )
    sy = (
        dst_span_y / src_span_y
        if src_span_y >= 40.0 and dst_span_y >= 20.0
        else float(np.median(size_ratios_h))
    )
    sx = max(0.35, min(3.0, sx))
    sy = max(0.35, min(3.0, sy))
    tx = float(np.mean(dst_centers[:, 0] - sx * src_centers[:, 0]))
    ty = float(np.mean(dst_centers[:, 1] - sy * src_centers[:, 1]))
    return (sx, sy, tx, ty)


def _apply_affine_box(box: Box, transform: tuple[float, float, float, float]) -> Box:
    sx, sy, tx, ty = transform
    return (
        round(box[0] * sx + tx),
        round(box[1] * sy + ty),
        round(box[2] * sx + tx),
        round(box[3] * sy + ty),
    )


def _chain_project(
    ordered_frames: Sequence[Frame],
    frame_index: dict[UUID, int],
    src_frame: Frame,
    dst_frame: Frame,
    boxes: list[Box],
    step_cache: dict[tuple[int, int], np.ndarray | None],
    feat_cache: dict[int, Features],
    frame_bytes: Callable[[Frame], bytes],
) -> list[Box] | None:
    src_i = frame_index.get(src_frame.id)
    dst_i = frame_index.get(dst_frame.id)
    if src_i is None or dst_i is None or src_i >= dst_i or dst_i - src_i > 10:
        return None
    composed = np.eye(3, dtype=np.float64)
    for idx in range(src_i, dst_i):
        edge = (idx, idx + 1)
        if edge not in step_cache:
            f_a = ordered_frames[idx]
            f_b = ordered_frames[idx + 1]
            d_a = frame_bytes(f_a)
            d_b = frame_bytes(f_b)
            view_a = ShelfView(f_a, d_a, thumbnail(d_a), [])
            view_b = ShelfView(f_b, d_b, thumbnail(d_b), [])
            same_dim = (f_a.width_px, f_a.height_px) == (f_b.width_px, f_b.height_px)
            shift = translation(view_a.gray, view_b.gray) if same_dim else None
            if shift is not None:
                dx = round(shift[0] * f_b.width_px / view_b.gray.shape[1])
                dy = round(shift[1] * f_b.height_px / view_b.gray.shape[0])
                step_cache[edge] = np.array(
                    [[1.0, 0.0, float(dx)], [0.0, 1.0, float(dy)]], dtype=np.float64
                )
            else:
                if idx not in feat_cache:
                    feat_cache[idx] = features(
                        d_a, [(0, 0, f_a.width_px, f_a.height_px)]
                    )
                if idx + 1 not in feat_cache:
                    feat_cache[idx + 1] = features(
                        d_b, [(0, 0, f_b.width_px, f_b.height_px)]
                    )
                al = align(feat_cache[idx], feat_cache[idx + 1])
                step_cache[edge] = (
                    al.matrix.astype(np.float64) if al is not None else None
                )
        mat = step_cache[edge]
        if mat is None:
            return None
        step3 = np.vstack([mat, [0.0, 0.0, 1.0]])
        composed = step3 @ composed
    det = float(np.linalg.det(composed[:2, :2]))
    if not (0.20 <= det <= 5.0):
        return None
    mat23 = composed[:2, :].astype(np.float32)
    projected_boxes: list[Box] = []
    for x1, y1, x2, y2 in boxes:
        corners = np.asarray(
            [[[x1, y1], [x1, y2], [x2, y1], [x2, y2]]], dtype=np.float32
        )
        pts = np.asarray(
            [
                (
                    mat23[0, 0] * cx + mat23[0, 1] * cy + mat23[0, 2],
                    mat23[1, 0] * cx + mat23[1, 1] * cy + mat23[1, 2],
                )
                for cx, cy in corners[0]
            ],
            dtype=np.float64,
        )
        low = pts.min(axis=0)
        high = pts.max(axis=0)
        projected_boxes.append(
            (
                round(float(low[0])),
                round(float(low[1])),
                round(float(high[0])),
                round(float(high[1])),
            )
        )
    return projected_boxes


def _pair_inversions(pairs: list[tuple[Box, Box]]) -> list[int]:
    """Count dominant-axis order inversions involving each anchor pair."""
    if len(pairs) < 2:
        return [0] * len(pairs)
    src_xs = [_box_center(s)[0] for s, _ in pairs]
    src_ys = [_box_center(s)[1] for s, _ in pairs]
    check_x = (max(src_xs) - min(src_xs)) >= (max(src_ys) - min(src_ys))
    conflicts = [0] * len(pairs)
    for i in range(len(pairs)):
        cx1_s, cy1_s = _box_center(pairs[i][0])
        cx1_d, cy1_d = _box_center(pairs[i][1])
        for j in range(i + 1, len(pairs)):
            cx2_s, cy2_s = _box_center(pairs[j][0])
            cx2_d, cy2_d = _box_center(pairs[j][1])
            dx_s, dy_s = cx2_s - cx1_s, cy2_s - cy1_s
            dx_d, dy_d = cx2_d - cx1_d, cy2_d - cy1_d
            inverted = False
            if check_x:
                if (
                    abs(dx_s) >= max(40.0, 0.25 * abs(dy_s))
                    and abs(dx_d) >= max(40.0, 0.25 * abs(dy_d))
                    and (dx_s * dx_d) < 0
                ):
                    inverted = True
            elif (
                abs(dy_s) >= max(40.0, 0.25 * abs(dx_s))
                and abs(dy_d) >= max(40.0, 0.25 * abs(dx_d))
                and (dy_s * dy_d) < 0
            ):
                inverted = True
            if inverted:
                conflicts[i] += 1
                conflicts[j] += 1
    return conflicts


def _order_consistent(pairs: list[tuple[Box, Box]]) -> bool:
    """Verify co-occurring matched books preserve shelf order along the dominant axis."""
    if len(pairs) < 2:
        return False
    return not any(_pair_inversions(pairs))


@dataclass
class _VisionTrack:
    book: Book
    boxes_by_view: dict[int, Box] = field(default_factory=dict)
    source_frame: Frame | None = None
    uncorroborated_hold_reason: str | None = None


def _filter_consistent_anchors(
    anchor_pairs: list[tuple[int, int]],
    existing_count: int,
    proposals: Sequence[ValidatedBookProposal],
    tracks: list[_VisionTrack],
    prev_idx: int,
) -> list[tuple[int, int]]:
    """Drop minority contradictory anchor outliers while preserving confirmed existing anchors."""
    kept = list(anchor_pairs)
    min_keep = max(2, (len(anchor_pairs) // 2) + 1)
    while len(kept) >= 2:
        box_pairs = [
            (tracks[t_idx].boxes_by_view[prev_idx], proposals[o_idx].box.bbox_xyxy)
            for o_idx, t_idx in kept
        ]
        conflicts = _pair_inversions(box_pairs)
        if not any(conflicts):
            return kept if len(kept) >= min_keep else []
        # Never drop existing geometric anchors; only prune new Pass-2 candidate outliers.
        droppable = [
            idx
            for idx in range(len(kept))
            if idx >= existing_count and conflicts[idx] > 0
        ]
        if not droppable:
            return []
        worst_idx = max(
            droppable,
            key=lambda idx: (
                conflicts[idx],
                0 if proposals[kept[idx][0]].title is not None else 1,
            ),
        )
        kept.pop(worst_idx)
    return []


def _unresolved_hold_reason(
    prop: ValidatedBookProposal, frame_proposals: Sequence[ValidatedBookProposal]
) -> str | None:
    """Identify distant tiny specks or border-clipped zero-text slivers to hold in review."""
    if prop.title is not None or prop.verbatim_text is not None:
        return None
    w = max(1, prop.frame.width_px)
    h = max(1, prop.frame.height_px)
    x1, y1, x2, y2 = prop.box.bbox_xyxy
    bw, bh = x2 - x1, y2 - y1
    area_frac = (bw * bh) / (w * h)
    touches_edge = x1 <= 5 or y1 <= 5 or x2 >= w - 5 or y2 >= h - 5
    if touches_edge and (min(bw, bh) < 0.11 * min(w, h) or area_frac < 0.04):
        return (
            "Frame-edge clipped book observation without readable text held for review."
        )
    no_text_ratio = sum(1 for p in frame_proposals if p.verbatim_text is None) / max(
        1, len(frame_proposals)
    )
    if (
        area_frac < 0.025
        and max(bw, bh) < 0.22 * max(w, h)
        and (no_text_ratio >= 0.40 or area_frac < 0.015)
    ):
        return "Distant small book observation without readable text could not be verified across views and is held for review."
    return None


def _anchor_order_matches(
    src_box: Box,
    dst_box: Box,
    anchor_pairs: list[tuple[Box, Box]],
) -> bool:
    """Verify (src_box, dst_box) preserves relative ordering along the shelf's dominant axis."""
    src_xs = [_box_center(s)[0] for s, _ in anchor_pairs]
    src_ys = [_box_center(s)[1] for s, _ in anchor_pairs]
    check_x = (max(src_xs) - min(src_xs)) >= (max(src_ys) - min(src_ys))
    cx_s, cy_s = _box_center(src_box)
    cx_d, cy_d = _box_center(dst_box)
    for anc_s, anc_d in anchor_pairs:
        acx_s, acy_s = _box_center(anc_s)
        acx_d, acy_d = _box_center(anc_d)
        if check_x:
            dx_s, dx_d = cx_s - acx_s, cx_d - acx_d
            if abs(dx_s) >= 25 and abs(dx_d) >= 25 and (dx_s * dx_d) < 0:
                return False
        else:
            dy_s, dy_d = cy_s - acy_s, cy_d - acy_d
            if abs(dy_s) >= 25 and abs(dy_d) >= 25 and (dy_s * dy_d) < 0:
                return False
    return True


def _apply_live_observations(
    store: Storage, sweep_id: UUID, books: list[Book], reviews: list[Review]
) -> None:
    """Conservatively corroborate reconciled books with persisted live tool observations."""
    with store.connection() as db:
        live_obs = store.live_observations(db, sweep_id)
    if not live_obs:
        return

    for obs in live_obs:
        obs_title = (obs.title or "").strip() or None
        spatial_hits = (
            [
                idx
                for idx, book in enumerate(books)
                if any(
                    b_obs.frame_ref == obs.frame_ref
                    and iou(b_obs.bbox_xyxy, obs.bbox_xyxy) >= 0.30
                    for b_obs in book.observations
                )
            ]
            if obs.bbox_xyxy is not None
            else []
        )
        title_hits = (
            [
                idx
                for idx, book in enumerate(books)
                if book.title is not None
                and _titles_same_work(book.title, book.author, obs_title, obs.author)
            ]
            if obs_title is not None
            else []
        )
        candidates = list(dict.fromkeys([*spatial_hits, *title_hits]))
        if len(candidates) > 1:
            reviews.append(
                Review(
                    ref_id=obs.id,
                    reason=(
                        f"Live observation on {obs.frame_ref} ({obs_title or obs.verbatim_text}) "
                        "matched multiple candidate books; confirm association."
                    ),
                    frame_ref=obs.frame_ref,
                )
            )
            continue
        if len(candidates) == 1:
            book = books[candidates[0]]
            if book.status == "unidentified" and obs_title is not None:
                book.status = "identified"
                book.title = obs_title
                if book.author is None and obs.author:
                    book.author = obs.author
                if book.spine_reading is not None:
                    if not book.spine_reading.raw_text:
                        book.spine_reading.raw_text = obs.verbatim_text or obs_title
                elif obs.bbox_xyxy is not None:
                    book.spine_reading = SpineReading(
                        frame_ref=obs.frame_ref,
                        bbox_xyxy=obs.bbox_xyxy,
                        model=obs.model,
                        read_bbox_xyxy=obs.bbox_xyxy,
                        rotation_degrees=0,
                        raw_text=obs.verbatim_text or obs_title,
                        engine="Gemini Live",
                        uncertainty_reason=obs.uncertainty,
                        processing_ms=0.0,
                    )
                reviews.append(
                    Review(
                        ref_id=book.id,
                        reason=(
                            "Book identification corroborated by validated live tool observation; "
                            "verify unverified bibliographic fields."
                        ),
                        evidence=book.observations[0] if book.observations else None,
                        frame_ref=obs.frame_ref,
                    )
                )
            elif (
                book.author is None
                and obs.author
                and book.status == "identified"
                and (
                    not obs_title
                    or _titles_same_work(book.title, None, obs_title, None)
                )
            ):
                book.author = obs.author
            continue

        if obs_title is not None and obs.bbox_xyxy is not None:
            colliding = any(
                b_obs.frame_ref == obs.frame_ref
                and iou(b_obs.bbox_xyxy, obs.bbox_xyxy) >= 0.40
                for book in books
                for b_obs in book.observations
            )
            if colliding:
                reviews.append(
                    Review(
                        ref_id=obs.id,
                        reason=(
                            f"Live observation on {obs.frame_ref} ({obs_title}) overlapped an existing "
                            "book box without matching work identity; confirm in review."
                        ),
                        evidence=FrameBookBox(
                            frame_ref=obs.frame_ref,
                            bbox_xyxy=obs.bbox_xyxy,
                            model=obs.model,
                        ),
                    )
                )
                continue
            ev = FrameBookBox(
                frame_ref=obs.frame_ref,
                bbox_xyxy=obs.bbox_xyxy,
                model=obs.model,
            )
            new_book = Book(
                id=uuid5(obs.id, "live-book"),
                frame_ref=obs.frame_ref,
                status="identified",
                title=obs_title,
                author=obs.author,
                observations=[ev],
                spine_reading=SpineReading(
                    frame_ref=obs.frame_ref,
                    bbox_xyxy=obs.bbox_xyxy,
                    model=obs.model,
                    read_bbox_xyxy=obs.bbox_xyxy,
                    rotation_degrees=0,
                    raw_text=obs.verbatim_text or obs_title,
                    engine="Gemini Live",
                    uncertainty_reason=obs.uncertainty,
                    processing_ms=0.0,
                ),
            )
            books.append(new_book)
            reviews.append(
                Review(
                    ref_id=new_book.id,
                    reason=(
                        "Corroborated from structured live observation; verify spine bounds "
                        "and unverified bibliographic fields."
                    ),
                    evidence=ev,
                )
            )
        else:
            reviews.append(
                Review(
                    ref_id=obs.id,
                    reason=(
                        f"Live observation on {obs.frame_ref} noted "
                        f"'{obs_title or obs.verbatim_text}' without a localized bounding box; "
                        "verify against sweep frames."
                    ),
                    frame_ref=obs.frame_ref,
                )
            )


def _vision_book_review(book: Book, result: VisionSweepResult) -> Review | None:
    reading = book.spine_reading
    evidence = book.observations[0] if book.observations else None
    if book.status == "unidentified":
        reason_detail = (
            reading.uncertainty_reason
            if reading and reading.uncertainty_reason
            else "Book spine or cover text was unreadable or incomplete in saved frames."
        )
        model_label = reading.model if reading and reading.model else result.model
        return Review(
            ref_id=book.id,
            reason=f"Unidentified physical book ({model_label}): {reason_detail}",
            evidence=evidence,
        )
    missing = [
        name
        for name in ("author", "publisher", "edition", "isbn")
        if getattr(book, name) is None
    ]
    if (
        missing
        or (reading and reading.uncertainty_reason)
        or book.status == "needs_appraisal"
    ):
        parts = []
        if book.status == "needs_appraisal":
            parts.append("Rare/signed/antiquarian marker requires manual appraisal.")
        if reading and reading.uncertainty_reason:
            parts.append(reading.uncertainty_reason)
        if missing:
            parts.append("Unverified fields: " + ", ".join(missing) + ".")
        return Review(ref_id=book.id, reason=" ".join(parts), evidence=evidence)
    return None


def _resolve_exclusions(
    store: Storage,
    sweep_id: UUID,
    tracks_boxes: list[tuple[Book, dict[int, Box]]],
    views: list[ShelfView],
    duplicate_targets: dict[str, dict[Box, Box]],
) -> tuple[set[UUID], list[Review]]:
    with store.connection() as db:
        exclusions = store.exclusions(db, sweep_id)
        sources = {
            exclusion.frame_ref: store.find_frame(db, sweep_id, exclusion.frame_ref)
            for exclusion in exclusions
        }
    excluded_ids: set[UUID] = set()
    reviews: list[Review] = []
    for exclusion in exclusions:
        evidence = FrameBookBox(
            frame_ref=exclusion.frame_ref, bbox_xyxy=exclusion.bbox_xyxy
        )
        target_box = duplicate_targets.get(exclusion.frame_ref, {}).get(
            exclusion.bbox_xyxy, exclusion.bbox_xyxy
        )
        target = FrameBookBox(frame_ref=exclusion.frame_ref, bbox_xyxy=target_box)
        linked = [
            book.id
            for book, _ in tracks_boxes
            if target in book.observations
            or any(
                obs.frame_ref == exclusion.frame_ref
                and iou(obs.bbox_xyxy, target_box) >= 0.45
                for obs in book.observations
            )
        ]
        if not linked and views:
            src_frame = sources[exclusion.frame_ref]
            src_data = store.evidence_bytes(sweep_id, src_frame)
            src_view = ShelfView(src_frame, src_data, thumbnail(src_data), [target_box])
            matched_via_proj: set[UUID] = set()
            for v_idx, view in enumerate(views):
                projection = project_tracks(src_view, view, [target_box])
                if projection is None:
                    continue
                (projected,), aligned = projection
                if aligned is not None and not aligned.supports_new(projected):
                    pass
                for book, view_boxes in tracks_boxes:
                    if (
                        v_idx in view_boxes
                        and iou(projected, view_boxes[v_idx]) >= 0.45
                    ):
                        matched_via_proj.add(book.id)
            linked = sorted(matched_via_proj)
        if len(linked) == 1:
            excluded_ids.add(linked[0])
            reason = "Book excluded by spoken confirmation."
        else:
            reason = "Spoken exclusion saved, but the marked observation could not be linked to one inventory book."
        reviews.append(Review(ref_id=exclusion.id, reason=reason, evidence=evidence))
    return excluded_ids, reviews


def _clip_box_to_frame(box: Box, frame: Frame) -> Box | None:
    cx1 = max(0, min(frame.width_px, box[0]))
    cy1 = max(0, min(frame.height_px, box[1]))
    cx2 = max(0, min(frame.width_px, box[2]))
    cy2 = max(0, min(frame.height_px, box[3]))
    return (cx1, cy1, cx2, cy2) if (cx2 > cx1 and cy2 > cy1) else None


def _projection_clashes(
    pairs: list[tuple[int, Box]],
    tracks: list[_VisionTrack],
    proposals: Sequence[ValidatedBookProposal],
) -> bool:
    for t_idx, clipped_box in pairs:
        t_title = tracks[t_idx].book.title
        if not t_title:
            continue
        for prop in proposals:
            if (
                prop.title
                and not _titles_compatible(t_title, prop.title)
                and iou(clipped_box, prop.box.bbox_xyxy) >= 0.45
            ):
                return True
    return False


def _reconcile_vision_sweep(
    store: Storage, sweep_id: UUID, vision_result: VisionSweepResult
) -> Reconciliation:
    views: list[ShelfView] = []
    tracks: list[_VisionTrack] = []
    reviews: list[Review] = list(vision_result.reviews)
    if vision_result.fallback_reason:
        reviews.append(
            Review(
                ref_id=sweep_id,
                reason=vision_result.fallback_reason,
            )
        )

    ordered_frames = [frame for frame, _ in store.frame_analyses(sweep_id)]
    frame_index = {frame.id: idx for idx, frame in enumerate(ordered_frames)}
    byte_cache: dict[UUID, bytes] = {}

    def frame_bytes(f: Frame) -> bytes:
        if f.id not in byte_cache:
            byte_cache[f.id] = store.evidence_bytes(sweep_id, f)
        return byte_cache[f.id]

    step_cache: dict[tuple[int, int], np.ndarray | None] = {}
    feat_cache: dict[int, Features] = {}

    for frame, data, proposals in vision_result.frame_proposals:
        if not proposals:
            continue
        byte_cache.setdefault(frame.id, data)
        view = ShelfView(
            frame,
            data,
            thumbnail(data),
            [proposal.box.bbox_xyxy for proposal in proposals],
        )
        v_idx = len(views)
        views.append(view)

        # Pass 1: geometric projection from prior views (most recent first per track),
        # falling back to short intermediate saved-frame chains if direct overlap fails.
        projected: dict[int, tuple[Box, Alignment | None, Box]] = {}
        for prev_idx in range(v_idx - 1, -1, -1):
            needed = [
                (t_idx, tracks[t_idx].boxes_by_view[prev_idx])
                for t_idx in range(len(tracks))
                if t_idx not in projected and prev_idx in tracks[t_idx].boxes_by_view
            ]
            if not needed:
                continue
            src_boxes = [src_box for _, src_box in needed]
            proj = project_tracks(views[prev_idx], view, src_boxes)
            if proj is not None:
                proj_boxes, aligned = proj
                clipped_pairs = [
                    (t_idx, src_box, cb)
                    for (t_idx, src_box), p_box in zip(needed, proj_boxes, strict=True)
                    if (cb := _clip_box_to_frame(p_box, frame)) is not None
                ]
                if not _projection_clashes(
                    [(t, cb) for t, _, cb in clipped_pairs], tracks, proposals
                ):
                    for t_idx, src_box, cb in clipped_pairs:
                        projected[t_idx] = (cb, aligned, src_box)
                continue
            chained = _chain_project(
                ordered_frames,
                frame_index,
                views[prev_idx].frame,
                frame,
                src_boxes,
                step_cache,
                feat_cache,
                frame_bytes,
            )
            if chained is not None:
                clipped_pairs = [
                    (t_idx, src_box, cb)
                    for (t_idx, src_box), p_box in zip(needed, chained, strict=True)
                    if (cb := _clip_box_to_frame(p_box, frame)) is not None
                ]
                if not _projection_clashes(
                    [(t, cb) for t, _, cb in clipped_pairs], tracks, proposals
                ):
                    for t_idx, src_box, cb in clipped_pairs:
                        projected[t_idx] = (cb, None, src_box)

        candidate_sets: list[list[tuple[int, float]]] = []
        for prop in proposals:
            p_box = prop.box.bbox_xyxy
            matches: list[tuple[int, float]] = []
            for t_idx, (proj_box, aligned, src_box) in projected.items():
                if not _titles_compatible(tracks[t_idx].book.title, prop.title):
                    continue
                overlap = iou(p_box, proj_box)
                if overlap >= 0.30 and (
                    aligned is None
                    or aligned.supports_link(src_box, p_box)
                    or (
                        overlap >= 0.45
                        and _verbatim_supports_secondary_match(tracks[t_idx].book, prop)
                    )
                ):
                    matches.append((t_idx, overlap))
            candidate_sets.append(matches)

        claims = Counter(t_idx for matches in candidate_sets for t_idx, _ in matches)
        matched_obs: dict[int, int] = {}
        matched_tracks: set[int] = set()
        for obs_idx, (prop, matches) in enumerate(
            zip(proposals, candidate_sets, strict=True)
        ):
            if len(matches) == 1:
                t_idx, overlap = matches[0]
                strong_match = bool(
                    tracks[t_idx].book.title and prop.title
                ) or _verbatim_supports_secondary_match(tracks[t_idx].book, prop)
                min_iou = 0.38 if strong_match else 0.50
                if overlap >= min_iou and claims[t_idx] == 1:
                    matched_obs[obs_idx] = t_idx
                    matched_tracks.add(t_idx)

        # Pass 2: multi-book structural correspondence across unaligned zoom jumps.
        for prev_idx in range(v_idx - 1, -1, -1):
            existing_anchors = [
                (o_idx, t_idx)
                for o_idx, t_idx in matched_obs.items()
                if prev_idx in tracks[t_idx].boxes_by_view
            ]
            unmatched_obs = [
                idx
                for idx, prop in enumerate(proposals)
                if idx not in matched_obs
                and (prop.title is not None or prop.verbatim_text is not None)
            ]
            unmatched_prev_tracks = [
                t_idx
                for t_idx in range(len(tracks))
                if t_idx not in matched_tracks
                and prev_idx in tracks[t_idx].boxes_by_view
                and (
                    tracks[t_idx].book.title is not None
                    or (
                        (sr := tracks[t_idx].book.spine_reading) is not None
                        and sr.raw_text is not None
                    )
                )
            ]
            if (
                len(existing_anchors)
                + min(len(unmatched_obs), len(unmatched_prev_tracks))
                < 2
            ):
                continue

            new_anchor_pairs: list[tuple[int, int]] = []
            obs_to_prev: dict[int, list[int]] = {}
            for o_idx in unmatched_obs:
                prop = proposals[o_idx]
                obs_to_prev[o_idx] = [
                    t_idx
                    for t_idx in unmatched_prev_tracks
                    if _track_anchor_matches_prop(tracks[t_idx].book, prop)
                ]
            track_claims = Counter(t for ts in obs_to_prev.values() for t in ts)
            for o_idx, t_list in obs_to_prev.items():
                if len(t_list) == 1 and track_claims[t_list[0]] == 1:
                    new_anchor_pairs.append((o_idx, t_list[0]))

            anchor_pairs = _filter_consistent_anchors(
                existing_anchors + new_anchor_pairs,
                len(existing_anchors),
                proposals,
                tracks,
                prev_idx,
            )
            if len(anchor_pairs) < 2:
                continue
            box_pairs = [
                (
                    tracks[t_idx].boxes_by_view[prev_idx],
                    proposals[o_idx].box.bbox_xyxy,
                )
                for o_idx, t_idx in anchor_pairs
            ]
            new_anchor_pairs = [pair for pair in anchor_pairs[len(existing_anchors) :]]

            for o_idx, t_idx in new_anchor_pairs:
                matched_obs[o_idx] = t_idx
                matched_tracks.add(t_idx)

            affine = _fit_neighborhood_box_transform(box_pairs)
            rem_obs = [idx for idx in range(len(proposals)) if idx not in matched_obs]
            rem_tracks = [
                t_idx
                for t_idx in range(len(tracks))
                if t_idx not in matched_tracks
                and prev_idx in tracks[t_idx].boxes_by_view
            ]
            if rem_obs and rem_tracks:
                scored_pairs: list[tuple[bool, float, int, int]] = []
                for o_idx in rem_obs:
                    prop = proposals[o_idx]
                    for t_idx in rem_tracks:
                        if not _titles_compatible(tracks[t_idx].book.title, prop.title):
                            continue
                        src_box = tracks[t_idx].boxes_by_view[prev_idx]
                        proj_box = _apply_affine_box(src_box, affine)
                        ov = iou(prop.box.bbox_xyxy, proj_box)
                        text_ok = _verbatim_supports_secondary_match(
                            tracks[t_idx].book, prop
                        )
                        order_ok = _anchor_order_matches(
                            src_box, prop.box.bbox_xyxy, box_pairs
                        )
                        if ov >= 0.35 or (ov >= 0.25 and order_ok):
                            scored_pairs.append(
                                (text_ok, ov + (0.5 if text_ok else 0.0), o_idx, t_idx)
                            )
                        elif text_ok and order_ok:
                            cx_p, cy_p = _box_center(proj_box)
                            cx_o, cy_o = _box_center(prop.box.bbox_xyxy)
                            dist = math.hypot(cx_p - cx_o, cy_p - cy_o)
                            diag = max(
                                80.0,
                                math.hypot(prop.frame.width_px, prop.frame.height_px)
                                * 0.45,
                            )
                            if ov >= 0.10 or dist <= diag:
                                scored_pairs.append(
                                    (True, 0.5 + max(ov, 0.2), o_idx, t_idx)
                                )
                # Resolve verbatim-supported matches cleanly first so overlapping neighbors cannot block them.
                for require_text in (True, False):
                    tier = [
                        (score, o_idx, t_idx)
                        for text_ok, score, o_idx, t_idx in scored_pairs
                        if text_ok is require_text
                        and o_idx not in matched_obs
                        and t_idx not in matched_tracks
                    ]
                    if not tier:
                        continue
                    obs_claims = Counter(o_idx for _, o_idx, _ in tier)
                    trk_claims = Counter(t_idx for _, _, t_idx in tier)
                    for _, o_idx, t_idx in sorted(tier, reverse=True):
                        if o_idx in matched_obs or t_idx in matched_tracks:
                            continue
                        if require_text or (
                            obs_claims[o_idx] == 1 and trk_claims[t_idx] == 1
                        ):
                            matched_obs[o_idx] = t_idx
                            matched_tracks.add(t_idx)

            # Hold low-detail wide glimpses whose affine projection falls inside close-up identified books.
            for t_idx in list(range(len(tracks))):
                if (
                    t_idx in matched_tracks
                    or prev_idx not in tracks[t_idx].boxes_by_view
                    or tracks[t_idx].book.status != "unidentified"
                    or len(tracks[t_idx].book.observations) > 1
                ):
                    continue
                sr = tracks[t_idx].book.spine_reading
                raw_t = sr.raw_text if sr is not None else None
                if raw_t and len(raw_t) > 12:
                    continue
                proj_t = _apply_affine_box(
                    tracks[t_idx].boxes_by_view[prev_idx], affine
                )
                proj_area = max(1, _box_area(proj_t))
                covered = 0
                src_frame = tracks[t_idx].source_frame
                for o_idx, prop in enumerate(proposals):
                    if o_idx not in matched_obs or prop.status == "unidentified":
                        continue
                    matched_track = tracks[matched_obs[o_idx]]
                    if src_frame is not None and src_frame.frame_ref in {
                        obs.frame_ref for obs in matched_track.book.observations
                    }:
                        continue
                    if _box_area(prop.box.bbox_xyxy) < proj_area * 1.25:
                        continue
                    ix1 = max(proj_t[0], prop.box.bbox_xyxy[0])
                    iy1 = max(proj_t[1], prop.box.bbox_xyxy[1])
                    ix2 = min(proj_t[2], prop.box.bbox_xyxy[2])
                    iy2 = min(proj_t[3], prop.box.bbox_xyxy[3])
                    if ix2 > ix1 and iy2 > iy1:
                        covered += (ix2 - ix1) * (iy2 - iy1)
                if covered / proj_area >= 0.40:
                    tracks[
                        t_idx
                    ].uncorroborated_hold_reason = "Wide-view unidentified observation overlapped close-up inventoried books and was held for review."

        # Apply matched links and record new physical books or held unresolved glimpses.
        for obs_idx, prop in enumerate(proposals):
            if obs_idx in matched_obs:
                track = tracks[matched_obs[obs_idx]]
                reviews.extend(_merge_proposal(track.book, prop))
                track.boxes_by_view[v_idx] = prop.box.bbox_xyxy
                track.uncorroborated_hold_reason = None
            else:
                hold_reason = _unresolved_hold_reason(prop, proposals)
                if hold_reason is not None:
                    reviews.append(
                        Review(
                            ref_id=uuid5(
                                frame.id, f"vision-held:{prop.observation_index}"
                            ),
                            reason=hold_reason,
                            evidence=prop.box,
                        )
                    )
                    continue
                book = _book_from_proposal(
                    uuid5(frame.id, f"book:{prop.observation_index}"), prop
                )
                tracks.append(
                    _VisionTrack(
                        book=book,
                        boxes_by_view={v_idx: prop.box.bbox_xyxy},
                        source_frame=frame,
                    )
                )

        for t_idx, (proj_box, _, _) in projected.items():
            if v_idx not in tracks[t_idx].boxes_by_view:
                tracks[t_idx].boxes_by_view[v_idx] = proj_box

    excluded_ids, exclusion_reviews = _resolve_exclusions(
        store,
        sweep_id,
        [(track.book, track.boxes_by_view) for track in tracks],
        views,
        {},
    )
    reviews.extend(exclusion_reviews)
    kept_tracks: list[_VisionTrack] = []
    for track in tracks:
        if track.book.id in excluded_ids:
            continue
        if track.uncorroborated_hold_reason:
            reviews.append(
                Review(
                    ref_id=track.book.id,
                    reason=track.uncorroborated_hold_reason,
                    evidence=track.book.observations[0]
                    if track.book.observations
                    else None,
                )
            )
            continue
        kept_tracks.append(track)

    seen_named: list[tuple[Book, set[str]]] = []
    all_named: list[tuple[Book, set[str]]] = [
        (t.book, {obs.frame_ref for obs in t.book.observations})
        for t in kept_tracks
        if t.book.title is not None
    ]
    books: list[Book] = []
    for track in kept_tracks:
        book = track.book
        track_frames = {obs.frame_ref for obs in book.observations}
        raw_hint = (
            book.spine_reading.raw_text.strip()
            if book.spine_reading and book.spine_reading.raw_text
            else None
        )
        partial_dup = (
            book.status == "unidentified"
            and raw_hint is not None
            and len(title_key(raw_hint)) >= 6
            and any(
                (
                    _titles_same_work(named.title, named.author, raw_hint, book.author)
                    or (
                        len(title_key(raw_hint).split()) >= 2
                        and title_key(raw_hint) == title_key(named.title or "")
                    )
                )
                and not (named_frames & track_frames)
                for named, named_frames in all_named
            )
        )
        if (
            book.title is not None
            and any(
                _titles_same_work(prev.title, prev.author, book.title, book.author)
                and not (prev_frames & track_frames)
                for prev, prev_frames in seen_named
            )
        ) or partial_dup:
            book.duplicate_review_excluded = True
            reviews.append(
                Review(
                    ref_id=book.id,
                    reason=(
                        "Potential duplicate of an unlinked partial spine reading matching an identified book; "
                        "excluded from confirmed counts and financial totals pending review."
                        if partial_dup
                        else "Potential duplicate of an unlinked cross-frame sighting with matching title; "
                        "additional value excluded from financial totals pending duplicate review."
                    ),
                    evidence=book.observations[0] if book.observations else None,
                )
            )
        if (
            book.title is not None
            and not book.duplicate_review_excluded
            and book.status != "unidentified"
        ):
            seen_named.append((book, track_frames))
        books.append(book)
    for book in books:
        book_review = _vision_book_review(book, vision_result)
        if book_review is not None:
            reviews.append(book_review)
    _apply_live_observations(store, sweep_id, books, reviews)
    return store.publish_reconciliation(
        sweep_id, Reconciliation(books=books, review_queue=reviews)
    )


_RECONCILE_LOCKS: dict[UUID, Lock] = {}
_RECONCILE_LOCKS_GUARD = Lock()


def _sweep_lock(sweep_id: UUID) -> Lock:
    with _RECONCILE_LOCKS_GUARD:
        lock = _RECONCILE_LOCKS.get(sweep_id)
        if lock is None:
            lock = Lock()
            _RECONCILE_LOCKS[sweep_id] = lock
        return lock


def reconcile_sweep(store: Storage, sweep_id: UUID) -> Reconciliation:
    with _sweep_lock(sweep_id):
        return _reconcile_sweep_locked(store, sweep_id)


def _reconcile_sweep_locked(store: Storage, sweep_id: UUID) -> Reconciliation:
    inputs = store.reconciliation_inputs(sweep_id)
    if isinstance(inputs, Reconciliation):
        return inputs

    vision_result = analyze_sweep_with_vision(store, sweep_id)
    if vision_result.mode in ("vision", "partial_vision"):
        return _reconcile_vision_sweep(store, sweep_id, vision_result)

    tracks: list[Track] = []
    duplicate_targets: dict[str, dict[Box, Box]] = {}
    reviews: list[Review] = list(vision_result.reviews)
    if vision_result.mode == "fallback" and vision_result.fallback_reason:
        reviews.append(
            Review(
                ref_id=sweep_id,
                reason=vision_result.fallback_reason,
            )
        )
    anchor: ShelfView | None = None
    for frame, observations in inputs:
        if not observations:
            continue
        data = store.evidence_bytes(sweep_id, frame)
        frame_duplicates: dict[Box, Box] = {}
        admitted, admission_reviews = admission_candidates(
            frame, data, observations, frame_duplicates
        )
        if frame_duplicates:
            duplicate_targets[frame.frame_ref] = frame_duplicates
        reviews.extend(admission_reviews)
        if not admitted:
            continue
        view = ShelfView(
            frame, data, thumbnail(data), [box.bbox_xyxy for _, box in admitted]
        )
        projected: list[Box] = []
        aligned = None
        if anchor is not None:
            projection = project_tracks(anchor, view, [track.box for track in tracks])
            if projection is None:
                reviews.extend(
                    review(
                        frame,
                        index,
                        box,
                        "Frame overlap could not be verified. Confirm whether this is an existing or additional book.",
                    )
                    for index, box in admitted
                )
                continue
            projected, aligned = projection

        # Form all candidate sets before updating tracks so two observations
        # in one frame can never claim the same existing inventory line.
        candidates = [
            [
                (i, overlap)
                for i, prior in enumerate(projected)
                if (overlap := iou(box.bbox_xyxy, prior)) >= 0.30
            ]
            for _, box in admitted
        ]
        claims = Counter(i for matches in candidates for i, _ in matches)
        updates: dict[int, Box] = {}
        new_tracks = []
        for (index, box), matches in zip(admitted, candidates, strict=True):
            if not matches and (aligned is None or aligned.supports_new(box.bbox_xyxy)):
                book = Book(
                    id=uuid5(frame.id, f"book:{index}"),
                    frame_ref=frame.frame_ref,
                    status="unidentified",
                    observations=[box],
                )
                new_tracks.append(Track(book, box.bbox_xyxy, view))
            elif (
                len(matches) == 1
                and matches[0][1] >= 0.50
                and claims[matches[0][0]] == 1
                and (
                    aligned is None
                    or aligned.supports_link(tracks[matches[0][0]].box, box.bbox_xyxy)
                )
                and anchor is not None
                and corroborate_link(tracks[matches[0][0]], anchor, view, box.bbox_xyxy)
            ):
                track = tracks[matches[0][0]]
                track.book.observations.append(box)
                track.last_seen = view
                updates[matches[0][0]] = box.bbox_xyxy
            else:
                reviews.append(
                    review(
                        frame,
                        index,
                        box,
                        "Ambiguous cross-frame match. Confirm whether this observation belongs to an existing or additional book.",
                    )
                )
        if updates or new_tracks:
            for i, (track, projected_box) in enumerate(
                zip(tracks, projected, strict=True)
            ):
                track.box = updates.get(i, projected_box)
            tracks.extend(new_tracks)
            anchor = view

    with store.connection() as db:
        exclusions = store.exclusions(db, sweep_id)
    excluded_ids = set()
    for exclusion in exclusions:
        evidence = FrameBookBox(
            frame_ref=exclusion.frame_ref, bbox_xyxy=exclusion.bbox_xyxy
        )
        target_box = duplicate_targets.get(exclusion.frame_ref, {}).get(
            exclusion.bbox_xyxy, exclusion.bbox_xyxy
        )
        target = FrameBookBox(frame_ref=exclusion.frame_ref, bbox_xyxy=target_box)
        linked = [
            track.book.id for track in tracks if target in track.book.observations
        ]
        if len(linked) == 1:
            excluded_ids.add(linked[0])
            reason = "Book excluded by spoken confirmation."
        else:
            reason = "Spoken exclusion saved, but the marked observation could not be linked to one inventory book."
        reviews.append(Review(ref_id=exclusion.id, reason=reason, evidence=evidence))
    books = [track.book for track in tracks if track.book.id not in excluded_ids]
    reviews.extend(Review(ref_id=book.id, reason=UNIDENTIFIED) for book in books)
    _apply_live_observations(store, sweep_id, books, reviews)
    return store.publish_reconciliation(
        sweep_id, Reconciliation(books=books, review_queue=reviews)
    )
