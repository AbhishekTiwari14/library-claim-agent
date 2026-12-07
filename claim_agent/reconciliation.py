"""Conservative association for overlapping views of a shelf."""

from collections import Counter
from dataclasses import dataclass
from io import BytesIO
from uuid import UUID, uuid5

import numpy as np
from PIL import Image

from .alignment import Alignment, Box, Features, align, features
from .book_evidence import panel_like_region
from .models import Book, Frame, FrameBookBox, Reconciliation, Review
from .storage import Storage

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


@dataclass
class AdmittedView:
    frame: Frame
    admitted: list[tuple[int, FrameBookBox]]
    view: ShelfView


def unaligned_reviews(item: AdmittedView) -> list[Review]:
    return [
        review(
            item.frame,
            index,
            box,
            "Frame overlap could not be verified. Confirm whether this is an existing or additional book.",
        )
        for index, box in item.admitted
    ]


def reconcile_from(
    views: list[AdmittedView], start_index: int
) -> tuple[list[Track], list[Review], int]:
    tracks: list[Track] = []
    reviews: list[Review] = []
    for skipped in views[:start_index]:
        reviews.extend(unaligned_reviews(skipped))

    anchor: ShelfView | None = None
    aligned_views = 0
    for item in views[start_index:]:
        projected: list[Box] = []
        aligned = None
        if anchor is not None:
            projection = project_tracks(
                anchor, item.view, [track.box for track in tracks]
            )
            if projection is None:
                reviews.extend(unaligned_reviews(item))
                continue
            projected, aligned = projection
            aligned_views += 1

        # Form all candidate sets before updating tracks so two observations
        # in one frame can never claim the same existing inventory line.
        candidates = [
            [
                (i, overlap)
                for i, prior in enumerate(projected)
                if (overlap := iou(box.bbox_xyxy, prior)) >= 0.30
            ]
            for _, box in item.admitted
        ]
        claims = Counter(i for matches in candidates for i, _ in matches)
        updates: dict[int, Box] = {}
        new_tracks = []
        for (index, box), matches in zip(item.admitted, candidates, strict=True):
            if not matches and (aligned is None or aligned.supports_new(box.bbox_xyxy)):
                book = Book(
                    id=uuid5(item.frame.id, f"book:{index}"),
                    frame_ref=item.frame.frame_ref,
                    status="unidentified",
                    observations=[box],
                )
                new_tracks.append(Track(book, box.bbox_xyxy, item.view))
            elif (
                len(matches) == 1
                and matches[0][1] >= 0.50
                and claims[matches[0][0]] == 1
                and (
                    aligned is None
                    or aligned.supports_link(tracks[matches[0][0]].box, box.bbox_xyxy)
                )
                and anchor is not None
                and corroborate_link(
                    tracks[matches[0][0]], anchor, item.view, box.bbox_xyxy
                )
            ):
                track = tracks[matches[0][0]]
                track.book.observations.append(box)
                track.last_seen = item.view
                updates[matches[0][0]] = box.bbox_xyxy
            else:
                reviews.append(
                    review(
                        item.frame,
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
            anchor = item.view
    return tracks, reviews, aligned_views


def reconcile_sweep(store: Storage, sweep_id: UUID) -> Reconciliation:
    inputs = store.reconciliation_inputs(sweep_id)
    if isinstance(inputs, Reconciliation):
        return inputs

    prepared: list[AdmittedView] = []
    duplicate_targets: dict[str, dict[Box, Box]] = {}
    reviews: list[Review] = []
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
        prepared.append(AdmittedView(frame, admitted, view))

    tracks, pass_reviews, aligned_views = reconcile_from(prepared, 0)
    if len(prepared) > 1 and aligned_views == 0:
        # An isolated initial anchor with zero follow-up alignments freezes the rest
        # of the sweep. Retry from the subsequent view with the most aligned peers.
        best_index = None
        best_count = 0
        for index in range(1, len(prepared)):
            count = sum(
                project_tracks(
                    prepared[index].view,
                    prepared[peer].view,
                    prepared[index].view.boxes,
                )
                is not None
                for peer in range(index + 1, len(prepared))
            )
            if count > best_count:
                best_count = count
                best_index = index
        if best_index is not None:
            tracks, pass_reviews, _ = reconcile_from(prepared, best_index)
    reviews.extend(pass_reviews)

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
    return store.publish_reconciliation(
        sweep_id, Reconciliation(books=books, review_queue=reviews)
    )
