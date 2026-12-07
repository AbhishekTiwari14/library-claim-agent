import math
from dataclasses import dataclass
from io import BytesIO
from typing import Literal

import cv2
import numpy as np
from PIL import Image

from .models import (
    CalibrationReference,
    Frame,
    MeasuredEdge,
    PixelPoint,
    SpineMeasurement,
    SpineMeasurementInput,
    WallMeasurement,
    WallMeasurementInput,
)

NO_REFERENCE = (
    "Spine dimensions require a known-size rectangle in the same saved frame and plane."
)


@dataclass
class RectifiedRectangle:
    width_cm: float
    height_cm: float
    edges: list[MeasuredEdge]


def usable_quad(corners: list[PixelPoint], frame: Frame, min_edge_px: int) -> bool:
    if len(corners) != 4 or any(
        not (0 <= x < frame.width_px and 0 <= y < frame.height_px) for x, y in corners
    ):
        return False
    points = np.array(corners, dtype=np.float64)
    edges = np.roll(points, -1, axis=0) - points
    lengths = np.linalg.norm(edges, axis=1)
    next_edges = np.roll(edges, -1, axis=0)
    turns = edges[:, 0] * next_edges[:, 1] - edges[:, 1] * next_edges[:, 0]
    # Require a convex loop and allow perspective to make corners acute.
    min_turn = 0.02 * lengths * np.roll(lengths, -1)
    return bool(
        np.all(lengths >= min_edge_px)
        and (np.all(turns > min_turn) or np.all(turns < -min_turn))
    )


def rectify_points(
    reference: CalibrationReference, points: list[PixelPoint]
) -> np.ndarray | None:
    unit_corners = np.array([(0, 0), (1, 0), (1, 1), (0, 1)], dtype=np.float32)
    transform = cv2.getPerspectiveTransform(
        np.array(reference.corners_px, dtype=np.float32), unit_corners
    )
    all_points = np.array(reference.corners_px + points, dtype=np.float64)
    denominators = all_points @ transform[2, :2] + transform[2, 2]
    with np.errstate(over="ignore", invalid="ignore"):
        projected = cv2.perspectiveTransform(all_points[None, 4:], transform)[0] * [
            reference.width_cm,
            reference.height_cm,
        ]
    if (
        not np.all(np.isfinite(projected))
        or np.any(np.abs(denominators) < 1e-6)
        or not (np.all(denominators > 0) or np.all(denominators < 0))
    ):
        return None
    return projected


def rectify_rectangle(
    frame: Frame,
    data: bytes,
    reference: CalibrationReference | None,
    corners: list[PixelPoint],
    *,
    target: Literal["spine", "wall"],
) -> RectifiedRectangle | str:
    if reference is None:
        return (
            NO_REFERENCE
            if target == "spine"
            else (
                "Wall dimensions require a known-size rectangle flush with the wall in the same saved frame."
            )
        )
    if not reference.same_plane_confirmed:
        return f"Confirm that the reference face and {target} lie in the same plane."
    if reference.width_cm <= 0 or reference.height_cm <= 0:
        return "Enter positive reference dimensions in centimetres."
    if not usable_quad(reference.corners_px, frame, min_edge_px=10):
        return "Select four visible reference corners in perimeter order."
    if not usable_quad(corners, frame, min_edge_px=3):
        if target == "spine":
            return "Select four visible spine corners in perimeter order, starting across its thickness."
        return "Select all four visible wall boundary corners in perimeter order."
    if target == "wall":
        outline = np.array(corners, dtype=np.float32)
        if any(
            cv2.pointPolygonTest(outline, (x, y), False) < 0
            for x, y in reference.corners_px
        ):
            return "Select a reference rectangle within the marked wall boundaries."

    # Browser camera frames have no EXIF rotation. An externally oriented image
    # could show different pixel coordinates from the immutable stored raster.
    with Image.open(BytesIO(data)) as image:
        if image.getexif().get(274, 1) != 1:
            return "Use a saved frame without an EXIF orientation transform."

    rectangle = rectify_points(reference, corners)
    if rectangle is None:
        return f"The reference cannot reliably rectify the selected {target}."

    with np.errstate(over="ignore", invalid="ignore"):
        vectors = np.roll(rectangle, -1, axis=0) - rectangle
        lengths = np.hypot(vectors[:, 0], vectors[:, 1])
    width = float(lengths[0] / 2 + lengths[2] / 2)
    height = float(lengths[1] / 2 + lengths[3] / 2)
    if (
        min(width, height) < 0.005
        or not (math.isfinite(width) and math.isfinite(height))
        or (target == "spine" and width > height)
        or not np.all(lengths > 0)
        or abs(lengths[1] - lengths[3]) > 0.2 * height
        or abs(lengths[0] - lengths[2]) > 0.2 * width
        or any(
            abs(
                (vectors[i] / lengths[i])
                @ (vectors[(i + 1) % 4] / lengths[(i + 1) % 4])
            )
            > 0.2
            for i in range(4)
        )
    ):
        return f"The corrected {target} edges disagree. Check the point order, visible edges and reference plane."

    edges = [
        MeasuredEdge(
            endpoints_px=(start, corners[(i + 1) % 4]),
            length_cm=round(float(lengths[i]), 2),
        )
        for i, start in enumerate(corners)
    ]
    return RectifiedRectangle(width, height, edges)


def measure_spine(
    frame: Frame, data: bytes, selection: SpineMeasurementInput
) -> SpineMeasurement:
    result = SpineMeasurement(**selection.model_dump(), frame_ref=frame.frame_ref)
    rectangle = rectify_rectangle(
        frame, data, selection.reference, selection.spine_corners_px, target="spine"
    )
    if isinstance(rectangle, str):
        result.review_reason = rectangle
        return result
    result.height_edges = [rectangle.edges[1], rectangle.edges[3]]
    result.thickness_edges = [rectangle.edges[0], rectangle.edges[2]]
    result.height_cm = round(rectangle.height_cm, 2)
    result.thickness_cm = round(rectangle.width_cm, 2)
    result.confidence = "medium"
    return result


def measure_wall(
    frame: Frame, data: bytes, selection: WallMeasurementInput
) -> WallMeasurement:
    result = WallMeasurement(**selection.model_dump(), frame_ref=frame.frame_ref)
    rectangle = rectify_rectangle(
        frame, data, selection.reference, selection.wall_corners_px, target="wall"
    )
    if isinstance(rectangle, str):
        result.review_reason = rectangle
        return result
    width, height = rectangle.width_cm / 100, rectangle.height_cm / 100
    area = width * height
    if any(
        round(value, 4) <= 0 or not math.isfinite(value)
        for value in (width, height, area)
    ):
        result.review_reason = "The corrected wall dimensions cannot be reported at the supported precision."
        return result
    result.width_m = round(width, 4)
    result.height_m = round(height, 4)
    result.area_m2 = round(area, 4)
    result.width_edges = [rectangle.edges[0], rectangle.edges[2]]
    result.height_edges = [rectangle.edges[1], rectangle.edges[3]]
    result.confidence = "low"
    return result
