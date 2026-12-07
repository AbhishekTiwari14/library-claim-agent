from collections import Counter
from dataclasses import dataclass
from time import perf_counter
from uuid import UUID, uuid5

from fastapi import HTTPException

from .alignment import Box
from .detection import FrameAnalysis
from .models import ArtworkObservation, Frame, FrameBookBox, Item, ItemDetection, Review
from .reconciliation import ShelfView, iou, project_tracks, thumbnail
from .storage import Storage


@dataclass
class ItemTrack:
    item: Item
    box: Box


def held(frame: Frame, proposal: dict, reason: str) -> Review:
    box = tuple(proposal["bbox_xyxy"])
    return Review(
        ref_id=uuid5(frame.id, f"item-review:{proposal['category']}:{box}"),
        reason=reason,
        evidence=FrameBookBox(
            frame_ref=frame.frame_ref, bbox_xyxy=proposal["bbox_xyxy"]
        ),
    )


def detect_sweep_items(
    store: Storage, analysis: FrameAnalysis, sweep_id: UUID
) -> ItemDetection:
    start = perf_counter()
    if (existing := store.item_tracking(sweep_id)) is not None:
        return existing
    tracks: list[ItemTrack] = []
    reviews: list[Review] = []
    anchor: ShelfView | None = None
    for frame in store.item_detection_frames(sweep_id):
        proposals = analysis.analyze(sweep_id, frame.id)["items"]
        if not proposals:
            continue
        candidates: list[tuple[dict, FrameBookBox]] = []
        for proposal in sorted(proposals, key=lambda row: -row["confidence"]):
            evidence = FrameBookBox(
                frame_ref=frame.frame_ref, bbox_xyxy=proposal["bbox_xyxy"]
            )
            if any(
                iou(evidence.bbox_xyxy, other.bbox_xyxy) >= 0.50
                for _, other in candidates
            ):
                reviews.append(
                    held(
                        frame,
                        proposal,
                        "Overlapping non-book proposals in one frame need review.",
                    )
                )
            else:
                candidates.append((proposal, evidence))

        data = store.evidence_bytes(sweep_id, frame)
        view = ShelfView(
            frame, data, thumbnail(data), [box.bbox_xyxy for _, box in candidates]
        )
        projected: list[Box] = []
        aligned = None
        if anchor is not None:
            projection = project_tracks(anchor, view, [track.box for track in tracks])
            if projection is None:
                reviews.extend(
                    held(
                        frame, proposal, "Non-book frame overlap could not be verified."
                    )
                    for proposal, _ in candidates
                )
                continue
            projected, aligned = projection

        overlaps = [
            [iou(box.bbox_xyxy, prior) for prior in projected] for _, box in candidates
        ]
        matches = [
            [
                i
                for i, value in enumerate(scores)
                if value >= 0.30 and tracks[i].item.category == proposal["category"]
            ]
            for (proposal, _), scores in zip(candidates, overlaps, strict=True)
        ]
        claims = Counter(i for options in matches for i in options)
        links: dict[int, int] = {}
        for index, options in enumerate(matches):
            if len(options) != 1:
                continue
            prior = options[0]
            box = candidates[index][1].bbox_xyxy
            if (
                claims[prior] == 1
                and overlaps[index][prior] >= 0.50
                and (aligned is None or aligned.supports_link(tracks[prior].box, box))
            ):
                links[index] = prior

        new_tracks = []
        updates = {}
        linked = set(links.values())
        for index, (proposal, evidence) in enumerate(candidates):
            bbox = evidence.bbox_xyxy
            category = proposal["category"]
            if index in links:
                prior = links[index]
                tracks[prior].item.observations.append(evidence)
                updates[prior] = bbox
            elif (
                not matches[index]
                and not any(value >= 0.50 for value in overlaps[index])
                and all(
                    track.item.category != category or i in linked
                    for i, track in enumerate(tracks)
                )
                and (aligned is None or aligned.supports_new(bbox))
            ):
                item = Item(
                    id=uuid5(frame.id, f"item:{category}:{bbox}"),
                    frame_ref=frame.frame_ref,
                    category=category,
                    bbox_xyxy=bbox,
                    confidence=proposal["confidence"],
                    category_source="YOLOv10n COCO",
                    observations=[evidence],
                )
                new_tracks.append(ItemTrack(item, bbox))
            else:
                reviews.append(
                    held(
                        frame,
                        proposal,
                        "Ambiguous non-book match across frames. Confirm whether this is an existing or additional item.",
                    )
                )
        if updates or new_tracks:
            for index, track in enumerate(tracks):
                track.box = updates.get(index, projected[index])
            tracks.extend(new_tracks)
            anchor = view

    return store.publish_item_tracking(
        sweep_id,
        ItemDetection(
            items=[track.item for track in tracks],
            review_queue=reviews,
            processing_ms=round((perf_counter() - start) * 1000, 2),
        ),
    )


def record_artwork(
    store: Storage, sweep_id: UUID, observation: ArtworkObservation
) -> Item:
    with store.connection() as db:
        frame = store.find_frame(db, sweep_id, observation.frame_ref)
    store.evidence_bytes(sweep_id, frame)
    x1, y1, x2, y2 = observation.bbox_xyxy
    if not (0 <= x1 < x2 <= frame.width_px and 0 <= y1 < y2 <= frame.height_px):
        raise HTTPException(422, "The artwork box must be inside the saved frame.")
    item = Item(
        id=uuid5(frame.id, f"artwork:{observation.bbox_xyxy}"),
        frame_ref=frame.frame_ref,
        category=observation.category,
        bbox_xyxy=observation.bbox_xyxy,
        category_source="user",
        print_confirmed=observation.print_confirmed,
        status=None if observation.print_confirmed is True else "needs_appraisal",
    )
    return store.save_items(sweep_id, [item])[0]
