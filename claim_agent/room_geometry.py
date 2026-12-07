from decimal import Decimal
from math import isfinite

import cv2
import numpy as np

from .models import Room, RoomGeometryConfirmation, WallMeasurement

CEILING_TOLERANCE_M = Decimal("0.10")
SQUARE_METRES_PER_SQUARE_FOOT = Decimal("0.3048") ** 2


def wall_regions_overlap(first: WallMeasurement, second: WallMeasurement) -> bool:
    if first.frame_id != second.frame_id:
        return False
    first_outline = np.asarray(first.wall_corners_px, dtype=np.float32)
    second_outline = np.asarray(second.wall_corners_px, dtype=np.float32)
    intersection, _ = cv2.intersectConvexConvex(first_outline, second_outline)
    smaller_area = min(cv2.contourArea(first_outline), cv2.contourArea(second_outline))
    return intersection > 0.05 * smaller_area


def estimate_room(
    first: WallMeasurement | None,
    second: WallMeasurement | None,
    confirmation: RoomGeometryConfirmation | None,
) -> Room:
    room = Room(
        wall_measurement=first,
        adjacent_wall_measurement=second,
        geometry_confirmation=confirmation,
    )
    if first is None and second is None and confirmation is None:
        return room

    room.ceiling_height_tolerance_m = float(CEILING_TOLERANCE_M)
    for label, wall in (("Wall 1", first), ("Wall 2", second)):
        if wall is not None and (
            wall.review_reason
            or wall.width_m is None
            or wall.height_m is None
            or wall.area_m2 is None
        ):
            room.geometry_review_reason = f"{label} is unusable. {wall.review_reason or 'Recalibrate the saved wall.'}"
            return room
    if first is None or second is None:
        missing = "Wall 1" if first is None else "Wall 2"
        room.geometry_review_reason = f"{missing} is missing. Calibrate both adjacent walls to estimate room areas."
        return room
    if confirmation is None or not (
        confirmation.rectangular_room and confirmation.adjacent_walls
    ):
        if confirmation and confirmation.rectangular_room:
            room.geometry_review_reason = "Wall adjacency is unconfirmed. Confirm that the measured walls meet at a corner."
        elif confirmation and confirmation.adjacent_walls:
            room.geometry_review_reason = (
                "The room shape is uncertain. Confirm that the room is rectangular."
            )
        else:
            room.geometry_review_reason = "Confirm that the room is rectangular and the measured walls are adjacent."
        return room
    if wall_regions_overlap(first, second):
        room.geometry_review_reason = "The two selections overlap on the same frame. Mark two distinct adjacent wall faces."
        return room

    heights = Decimal(str(first.height_m)), Decimal(str(second.height_m))
    difference = abs(heights[0] - heights[1])
    if difference > CEILING_TOLERANCE_M:
        room.geometry_review_reason = f"Ceiling heights disagree by {difference:.3f} m, exceeding the {CEILING_TOLERANCE_M:.2f} m tolerance."
        return room

    length, width = sorted(
        (Decimal(str(first.width_m)), Decimal(str(second.width_m))), reverse=True
    )
    height = (heights[0] + heights[1]) / 2
    floor = length * width
    gross_wall = 2 * (length + width) * height
    measured = (
        length,
        width,
        height,
        floor,
        gross_wall,
        floor / SQUARE_METRES_PER_SQUARE_FOOT,
        gross_wall / SQUARE_METRES_PER_SQUARE_FOOT,
    )
    if any(not isfinite(value) or value <= 0 for value in measured):
        room.geometry_review_reason = (
            "The calibrated dimensions cannot be represented as finite room areas."
        )
        return room

    room.length_m, room.width_m, room.height_m = (
        round(float(value), 4) for value in measured[:3]
    )
    room.floor_area_m2, room.wall_area_m2, room.floor_area_ft2, room.wall_area_ft2 = (
        round(float(value), 4) for value in measured[3:]
    )
    room.scale_method = "rectangular_room_from_two_calibrated_walls"
    room.confidence = "low"
    return room
