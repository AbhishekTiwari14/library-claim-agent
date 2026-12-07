import logging
from time import perf_counter
from uuid import UUID, uuid5

from fastapi import HTTPException

from .detection import ITEM_CLASSES, detect_categories
from .models import ArtworkObservation, Item, ItemDetection
from .storage import Storage


def detect_sweep_items(store: Storage, sweep_id: UUID) -> ItemDetection:
    start = perf_counter()
    frame = store.item_detection_frame(sweep_id)
    if frame is None:
        return ItemDetection(items=[], processing_ms=0)
    data = store.evidence_bytes(sweep_id, frame)
    try:
        detections = detect_categories(data, ITEM_CLASSES)
    except Exception as exc:
        logging.getLogger(__name__).exception(
            "Non-book detection failed for frame %s", frame.id
        )
        raise HTTPException(
            503, "Non-book detection failed. Evidence remains available."
        ) from exc
    items = [
        Item(
            id=uuid5(frame.id, f"item:{box['category']}:{tuple(box['bbox_xyxy'])}"),
            frame_ref=frame.frame_ref,
            category=box["category"],
            bbox_xyxy=box["bbox_xyxy"],
            confidence=box["confidence"],
            category_source="YOLOv10n COCO",
        )
        for box in detections
    ]
    return ItemDetection(
        items=store.save_items(sweep_id, items),
        processing_ms=round((perf_counter() - start) * 1000, 2),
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
