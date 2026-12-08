from collections import Counter
from dataclasses import dataclass, field
from time import perf_counter
from uuid import UUID, uuid5

import numpy as np
from fastapi import HTTPException

from .alignment import Box, Features
from .detection import FrameAnalysis
from .models import (
    ART_CATEGORIES,
    ArtworkObservation,
    Frame,
    FrameBookBox,
    Item,
    ItemDetection,
    Review,
)
from .pricing import EXCEPTIONAL, title_key
from .reconciliation import (
    ShelfView,
    _apply_affine_box,
    _chain_project,
    _fit_neighborhood_box_transform,
    _order_consistent,
    _titles_same_work,
    iou,
    project_tracks,
    thumbnail,
)
from .storage import Storage
from .vision import (
    ValidatedBookProposal,
    ValidatedItemProposal,
    VisionSweepResult,
    analyze_sweep_with_vision,
    vision_enabled,
)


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


@dataclass
class _VisionItemTrack:
    item: Item
    boxes_by_view: dict[int, Box] = field(default_factory=dict)


def _merge_vision_item(item: Item, prop: ValidatedItemProposal) -> None:
    item.observations.append(prop.box)
    if not item.model:
        item.model = prop.model
    if prop.description and (
        not item.description or len(prop.description) > len(item.description)
    ):
        item.description = prop.description
    if prop.material and not item.material:
        item.material = prop.material
    if prop.brand_model and not item.brand_model:
        item.brand_model = prop.brand_model
    if prop.verbatim_text and (
        not item.verbatim_text or len(prop.verbatim_text) > len(item.verbatim_text)
    ):
        item.verbatim_text = prop.verbatim_text
    if prop.condition_note and not item.condition_note:
        item.condition_note = prop.condition_note
    if prop.uncertainty_reason and not item.uncertainty_reason:
        item.uncertainty_reason = prop.uncertainty_reason
    if prop.needs_appraisal or item.category in ART_CATEGORIES:
        item.status = "needs_appraisal"


def _item_text_signature(item: Item | ValidatedItemProposal) -> str:
    raw = " ".join(part for part in (item.brand_model, item.verbatim_text) if part)
    return title_key(raw)


def _clip_to_frame(box: Box, frame: Frame) -> Box | None:
    cx1 = max(0, min(frame.width_px, box[0]))
    cy1 = max(0, min(frame.height_px, box[1]))
    cx2 = max(0, min(frame.width_px, box[2]))
    cy2 = max(0, min(frame.height_px, box[3]))
    return (cx1, cy1, cx2, cy2) if (cx2 > cx1 and cy2 > cy1) else None


def _book_neighborhood_transform(
    src_books: list[ValidatedBookProposal],
    dst_books: list[ValidatedBookProposal],
) -> tuple[float, float, float, float] | None:
    src_id = [b for b in src_books if b.title]
    dst_id = [b for b in dst_books if b.title]
    if len(src_id) < 2 or len(dst_id) < 2:
        return None
    matches: dict[int, list[int]] = {}
    for d_i, db in enumerate(dst_id):
        matches[d_i] = [
            s_i
            for s_i, sb in enumerate(src_id)
            if _titles_same_work(sb.title, sb.author, db.title, db.author)
        ]
    claims = Counter(s_i for opts in matches.values() for s_i in opts)
    pairs = [
        (src_id[opts[0]].box.bbox_xyxy, dst_id[d_i].box.bbox_xyxy)
        for d_i, opts in matches.items()
        if len(opts) == 1 and claims[opts[0]] == 1
    ]
    if len(pairs) < 2 or not _order_consistent(pairs):
        return None
    return _fit_neighborhood_box_transform(pairs)


DEFAULT_ITEM_FALLBACK_MAX_FRAMES = 8


def _fallback_item_frames(
    store: Storage, analysis: FrameAnalysis, sweep_id: UUID
) -> tuple[list[Frame], str | None]:
    frames = store.item_detection_frames(sweep_id)
    if len(frames) <= DEFAULT_ITEM_FALLBACK_MAX_FRAMES:
        return frames, None
    step = (len(frames) - 1) / max(1, DEFAULT_ITEM_FALLBACK_MAX_FRAMES - 1)
    indices = sorted({round(i * step) for i in range(DEFAULT_ITEM_FALLBACK_MAX_FRAMES)})
    sampled = [frames[i] for i in indices]
    return sampled, (
        f"Local non-book detection sampled {len(sampled)}/{len(frames)} saved frames; non-book coverage may be incomplete."
    )


def _reconcile_vision_items(
    store: Storage,
    sweep_id: UUID,
    vision_result: VisionSweepResult,
    started: float,
) -> ItemDetection:
    views: list[ShelfView] = []
    tracks: list[_VisionItemTrack] = []
    reviews: list[Review] = []
    ordered_frames = store.item_detection_frames(sweep_id)
    frame_index = {frame.id: idx for idx, frame in enumerate(ordered_frames)}
    byte_cache: dict[UUID, bytes] = {}

    def frame_bytes(f: Frame) -> bytes:
        if f.id not in byte_cache:
            byte_cache[f.id] = store.evidence_bytes(sweep_id, f)
        return byte_cache[f.id]

    books_by_frame = {
        frame.id: props for frame, _, props in vision_result.frame_proposals
    }
    step_cache: dict[tuple[int, int], np.ndarray | None] = {}
    feat_cache: dict[int, Features] = {}

    for frame, data, proposals in vision_result.item_proposals:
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

        projected: dict[int, tuple[Box, Box]] = {}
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
                proj_boxes, _ = proj
                for (t_idx, src_box), p_box in zip(needed, proj_boxes, strict=True):
                    if (cb := _clip_to_frame(p_box, frame)) is not None:
                        projected[t_idx] = (cb, src_box)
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
                for (t_idx, src_box), p_box in zip(needed, chained, strict=True):
                    if (cb := _clip_to_frame(p_box, frame)) is not None:
                        projected[t_idx] = (cb, src_box)
                continue
            aff = _book_neighborhood_transform(
                books_by_frame.get(views[prev_idx].frame.id, []),
                books_by_frame.get(frame.id, []),
            )
            if aff is not None:
                for t_idx, src_box in needed:
                    if (
                        cb := _clip_to_frame(_apply_affine_box(src_box, aff), frame)
                    ) is not None:
                        projected[t_idx] = (cb, src_box)

        candidate_sets: list[list[tuple[int, float]]] = []
        for prop in proposals:
            p_box = prop.box.bbox_xyxy
            matches: list[tuple[int, float]] = []
            for t_idx, (proj_box, _) in projected.items():
                if tracks[t_idx].item.category != prop.category:
                    continue
                overlap = iou(p_box, proj_box)
                if overlap >= 0.35:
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
                if overlap >= 0.40 and claims[t_idx] == 1:
                    matched_obs[obs_idx] = t_idx
                    matched_tracks.add(t_idx)

        # Link distinct marked items across unaligned zooms only when explicit brand/markings match 1-to-1.
        for obs_idx, prop in enumerate(proposals):
            if obs_idx in matched_obs:
                continue
            sig = _item_text_signature(prop)
            if len(sig) < 4:
                continue
            same_cat_in_frame = sum(
                1 for other in proposals if other.category == prop.category
            )
            if same_cat_in_frame > 1:
                continue
            sig_matches = [
                t_idx
                for t_idx in range(len(tracks))
                if t_idx not in matched_tracks
                and tracks[t_idx].item.category == prop.category
                and len(_item_text_signature(tracks[t_idx].item)) >= 4
                and _item_text_signature(tracks[t_idx].item) == sig
            ]
            if len(sig_matches) == 1:
                t_idx = sig_matches[0]
                matched_obs[obs_idx] = t_idx
                matched_tracks.add(t_idx)

        for obs_idx, prop in enumerate(proposals):
            if obs_idx in matched_obs:
                track = tracks[matched_obs[obs_idx]]
                _merge_vision_item(track.item, prop)
                track.boxes_by_view[v_idx] = prop.box.bbox_xyxy
                continue
            status: str | None = (
                "needs_appraisal"
                if prop.needs_appraisal or prop.category in ART_CATEGORIES
                else None
            )
            combined = " ".join(
                part
                for part in (
                    prop.category,
                    prop.description,
                    prop.condition_note,
                    prop.verbatim_text,
                )
                if part
            )
            if combined and EXCEPTIONAL.search(combined):
                status = "needs_appraisal"
            item = Item(
                id=uuid5(frame.id, f"item:{prop.category}:{prop.box.bbox_xyxy}"),
                frame_ref=frame.frame_ref,
                category=prop.category,
                description=prop.description,
                material=prop.material,
                brand_model=prop.brand_model,
                verbatim_text=prop.verbatim_text,
                condition_note=prop.condition_note,
                uncertainty_reason=prop.uncertainty_reason,
                bbox_xyxy=prop.box.bbox_xyxy,
                category_source="Gemini Vision",
                model=prop.model,
                status="needs_appraisal" if status == "needs_appraisal" else None,
                observations=[prop.box],
            )
            tracks.append(
                _VisionItemTrack(item=item, boxes_by_view={v_idx: prop.box.bbox_xyxy})
            )

        for t_idx, (proj_box, _) in projected.items():
            if v_idx not in tracks[t_idx].boxes_by_view:
                tracks[t_idx].boxes_by_view[v_idx] = proj_box

    for track in tracks:
        item = track.item
        if item.status == "needs_appraisal":
            reviews.append(
                Review(
                    ref_id=item.id,
                    reason="Non-book artwork or unique collectible item requires appraisal.",
                    evidence=item.observations[0] if item.observations else None,
                )
            )
        elif item.uncertainty_reason:
            reviews.append(
                Review(
                    ref_id=item.id,
                    reason=item.uncertainty_reason,
                    evidence=item.observations[0] if item.observations else None,
                )
            )

    return store.publish_item_tracking(
        sweep_id,
        ItemDetection(
            items=[track.item for track in tracks],
            review_queue=reviews,
            processing_ms=round((perf_counter() - started) * 1000, 2),
        ),
    )


def detect_sweep_items(
    store: Storage, analysis: FrameAnalysis, sweep_id: UUID
) -> ItemDetection:
    start = perf_counter()
    if (existing := store.item_tracking(sweep_id)) is not None:
        return existing
    if vision_enabled():
        with store.connection() as db:
            already_reconciled = store.reconciliation(db, sweep_id) is not None
        try:
            vision_result = analyze_sweep_with_vision(
                store, sweep_id, cache_only=already_reconciled
            )
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            vision_result = None
        if (
            vision_result is not None
            and vision_result.mode in ("vision", "partial_vision")
            and vision_result.schema_has_items
        ):
            return _reconcile_vision_items(store, sweep_id, vision_result, start)
    tracks: list[ItemTrack] = []
    reviews: list[Review] = []
    anchor: ShelfView | None = None
    fallback_frames, sampling_note = _fallback_item_frames(store, analysis, sweep_id)
    if sampling_note:
        reviews.append(Review(ref_id=sweep_id, reason=sampling_note))
    for frame in fallback_frames:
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
