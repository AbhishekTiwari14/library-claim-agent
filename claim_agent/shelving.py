import math
from decimal import Decimal
from itertools import pairwise

import cv2
import numpy as np

from .measurement import rectify_points
from .models import (
    Frame,
    MeasuredShelf,
    ShelvingMeasurement,
    ShelvingSelection,
    WallMeasurement,
    WallSlot,
)
from .room_geometry import wall_regions_overlap

LEVEL_TOLERANCE_M = 0.02


def rectangle_union_area(rectangles: list[tuple[float, float, float, float]]) -> float:
    """Sum covered height in each slab between successive rectangle edges."""
    x_edges = sorted({x for left, _, right, _ in rectangles for x in (left, right)})
    area = 0.0
    for left, right in pairwise(x_edges):
        intervals = sorted(
            (bottom, top)
            for x1, bottom, x2, top in rectangles
            if x1 <= left and right <= x2
        )
        covered = 0.0
        end = -math.inf
        for bottom, top in intervals:
            covered += max(0, top - max(end, bottom))
            end = max(end, top)
        area += (right - left) * covered
    return area


def shelf_lengths(result: ShelvingMeasurement, rows: np.ndarray) -> None:
    accepted: list[tuple[MeasuredShelf, float, float, float]] = []
    total = 0.0
    for shelf, (start, end) in zip(result.shelves, rows, strict=True):
        measured = MeasuredShelf(**shelf.model_dump())
        left, right = sorted((float(start[0]), float(end[0])))
        level = float((start[1] + end[1]) / 2)
        length = right - left
        if (
            not math.isfinite(length)
            or length < 0.01
            or abs(start[1] - end[1]) > max(0.02, 0.035 * length)
        ):
            result.shelf_review_reason = (
                "Mark two distinct endpoints along the same horizontal shelf level."
            )
            return
        for prior, prior_left, prior_right, prior_level in accepted:
            same_level = abs(level - prior_level) <= LEVEL_TOLERANCE_M
            same_span = (
                max(abs(left - prior_left), abs(right - prior_right))
                <= LEVEL_TOLERANCE_M
            )
            if same_level and same_span:
                if shelf.id != prior.id:
                    measured.duplicate_of = prior.id
                    result.measured_shelves.append(measured)
                break
            if shelf.id == prior.id or (
                same_level and min(right, prior_right) - max(left, prior_left) > 0.02
            ):
                result.shelf_review_reason = "Overlapping or repeated shelf labels are ambiguous. Mark each physical shelf once."
                return
        else:
            measured.length_m = round(length, 4)
            accepted.append((measured, left, right, level))
            total += length
            result.measured_shelves.append(measured)
    if math.isfinite(total):
        result.shelf_run_m = round(total, 4)
    else:
        result.shelf_review_reason = (
            "The shelf run cannot be represented as a finite length."
        )


def footprint_coverage(
    result: ShelvingMeasurement, rows: np.ndarray, wall: np.ndarray
) -> None:
    outline = wall.astype(np.float32)
    rectangles = []
    for first, opposite in rows:
        left, bottom = np.minimum(first, opposite).tolist()
        right, top = np.maximum(first, opposite).tolist()
        if (
            right - left < 0.01
            or top - bottom < 0.01
            or any(
                cv2.pointPolygonTest(outline, point, True) < -0.002
                for point in (
                    (left, bottom),
                    (left, top),
                    (right, bottom),
                    (right, top),
                )
            )
        ):
            result.coverage_review_reason = "Mark opposite corners of each rectangular footprint within the calibrated wall boundaries."
            return
        rectangles.append((left, bottom, right, top))
    area = rectangle_union_area(rectangles)
    if math.isfinite(area) and area > 0:
        result.covered_area_m2 = round(area, 4)
    else:
        result.coverage_review_reason = (
            "The footprint coverage cannot be represented as a finite area."
        )


def measure_shelving(
    frame: Frame,
    slot: WallSlot,
    selection: ShelvingSelection,
    wall: WallMeasurement | None,
) -> ShelvingMeasurement:
    result = ShelvingMeasurement(
        **selection.model_dump(), slot=slot, frame_ref=frame.frame_ref
    )
    if (
        wall is None
        or wall.frame_id != frame.id
        or wall.reference is None
        or wall.area_m2 is None
        or wall.review_reason
    ):
        result.shelf_review_reason = result.coverage_review_reason = (
            "A usable wall calibration is required on this exact saved frame."
        )
        return result
    reference = wall.reference
    result.reference, result.wall_corners_px = reference, wall.wall_corners_px
    if not selection.same_plane_confirmed:
        result.shelf_review_reason = result.coverage_review_reason = (
            "Confirm the shelf endpoints and footprint corners lie on the calibrated wall plane."
        )
        return result

    projected_wall = rectify_points(reference, wall.wall_corners_px)
    if projected_wall is None:
        result.shelf_review_reason = result.coverage_review_reason = (
            "The saved calibration cannot rectify these wall boundaries."
        )
        return result
    top, top_right, bottom_right, bottom = projected_wall
    horizontal = (top_right - top) / 2 + (bottom_right - bottom) / 2
    norm = np.hypot(*horizontal)
    if not math.isfinite(norm) or norm <= 0:
        result.shelf_review_reason = result.coverage_review_reason = (
            "The calibrated horizontal wall direction is unusable."
        )
        return result
    horizontal /= norm
    axes = np.column_stack((horizontal, [-horizontal[1], horizontal[0]]))
    wall_m = ((projected_wall - top) / 100) @ axes
    outline = np.asarray(wall.wall_corners_px, dtype=np.float32)

    def project_pairs(pairs):
        points = [point for pair in pairs for point in pair]
        if any(
            not (0 <= x < frame.width_px and 0 <= y < frame.height_px)
            or cv2.pointPolygonTest(outline, (x, y), False) < 0
            for x, y in points
        ):
            return None
        projected = rectify_points(reference, points)
        if projected is None:
            return None
        return (((projected - top) / 100) @ axes).reshape((-1, 2, 2))

    if not result.shelves:
        result.shelf_review_reason = "No shelf endpoints were marked on this wall."
    elif (
        shelf_rows := project_pairs([shelf.endpoints_px for shelf in result.shelves])
    ) is None:
        result.shelf_review_reason = (
            "Shelf endpoints must be visible within the calibrated wall boundaries."
        )
    else:
        shelf_lengths(result, shelf_rows)
    if not result.footprints:
        result.coverage_review_reason = (
            "No shelving footprints were marked on this wall."
        )
    elif (footprint_rows := project_pairs(result.footprints)) is None:
        result.coverage_review_reason = (
            "Footprint corners must be visible within the calibrated wall boundaries."
        )
    else:
        footprint_coverage(result, footprint_rows, wall_m)
    if result.shelf_run_m is not None or result.covered_area_m2 is not None:
        result.confidence = "low"
    return result


def current_shelving(
    result: ShelvingMeasurement, wall: WallMeasurement | None
) -> ShelvingMeasurement:
    if result.reference is not None and (
        wall is None
        or wall.area_m2 is None
        or wall.frame_id != result.frame_id
        or wall.reference != result.reference
        or wall.wall_corners_px != result.wall_corners_px
    ):
        reason = "The wall calibration changed. Check the saved shelving marks and measure them again."
        return result.model_copy(
            update={
                "shelf_run_m": None,
                "covered_area_m2": None,
                "confidence": None,
                "measured_shelves": [],
                "shelf_review_reason": reason,
                "coverage_review_reason": reason,
            }
        )
    return result


def shelving_totals(
    measurements: list[ShelvingMeasurement],
    first: WallMeasurement | None,
    second: WallMeasurement | None,
    adjacent: bool,
) -> tuple[float | None, float | None, str | None]:
    if not measurements:
        return None, None, None
    runs = [m.shelf_run_m for m in measurements]
    areas = [m.covered_area_m2 for m in measurements]
    if (
        len(measurements) == 2
        and (None not in runs or None not in areas)
        and (
            not adjacent
            or (
                first
                and second
                and first.area_m2 is not None
                and second.area_m2 is not None
                and wall_regions_overlap(first, second)
            )
        )
    ):
        return (
            None,
            None,
            "Confirm that the shelving marks are on two distinct adjacent walls before combining them.",
        )
    run = (
        float(sum(Decimal(str(value)) for value in runs)) if None not in runs else None
    )
    area = (
        float(sum(Decimal(str(value)) for value in areas))
        if None not in areas
        else None
    )
    if any(value is not None and not math.isfinite(value) for value in (run, area)):
        return (
            None,
            None,
            "The combined shelving measurements cannot be represented as finite totals.",
        )
    return run, area, None
