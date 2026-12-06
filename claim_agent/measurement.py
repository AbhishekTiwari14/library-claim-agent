import math
from io import BytesIO

import cv2
import numpy as np
from PIL import Image

from .models import (
    Frame,
    MeasuredEdge,
    PixelPoint,
    SpineMeasurement,
    SpineMeasurementInput,
)

NO_REFERENCE = (
    "Spine dimensions require a known-size rectangle in the same saved frame and plane."
)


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


def measure_spine(
    frame: Frame, data: bytes, selection: SpineMeasurementInput
) -> SpineMeasurement:
    result = SpineMeasurement(**selection.model_dump(), frame_ref=frame.frame_ref)
    reference = selection.reference
    corners = selection.spine_corners_px
    if reference is None:
        result.review_reason = NO_REFERENCE
    elif not reference.same_plane_confirmed:
        result.review_reason = (
            "Confirm that the reference face and spine lie in the same plane."
        )
    elif reference.width_cm <= 0 or reference.height_cm <= 0:
        result.review_reason = "Enter positive reference dimensions in centimetres."
    elif not usable_quad(reference.corners_px, frame, min_edge_px=10):
        result.review_reason = (
            "Select four visible reference corners in perimeter order."
        )
    elif not usable_quad(corners, frame, min_edge_px=3):
        result.review_reason = "Select four visible spine corners in perimeter order, starting across its thickness."
    if result.review_reason:
        return result

    # Browser camera frames have no EXIF rotation. An externally oriented image
    # could show different pixel coordinates from the immutable stored raster.
    with Image.open(BytesIO(data)) as image:
        if image.getexif().get(274, 1) != 1:
            result.review_reason = (
                "Use a saved frame without an EXIF orientation transform."
            )
            return result

    assert reference is not None
    unit_corners = np.array([(0, 0), (1, 0), (1, 1), (0, 1)], dtype=np.float32)
    transform = cv2.getPerspectiveTransform(
        np.array(reference.corners_px, dtype=np.float32), unit_corners
    )
    all_points = np.array(reference.corners_px + corners, dtype=np.float64)
    denominators = all_points @ transform[2, :2] + transform[2, 2]
    with np.errstate(over="ignore", invalid="ignore"):
        spine = cv2.perspectiveTransform(all_points[None, 4:], transform)[0] * [
            reference.width_cm,
            reference.height_cm,
        ]
    if (
        not np.all(np.isfinite(spine))
        or np.any(np.abs(denominators) < 1e-6)
        or not (np.all(denominators > 0) or np.all(denominators < 0))
    ):
        result.review_reason = (
            "The reference cannot reliably rectify the selected spine."
        )
        return result

    with np.errstate(over="ignore", invalid="ignore"):
        vectors = np.roll(spine, -1, axis=0) - spine
        lengths = np.hypot(vectors[:, 0], vectors[:, 1])
    thickness = float(lengths[0] / 2 + lengths[2] / 2)
    height = float(lengths[1] / 2 + lengths[3] / 2)
    if (
        not (0.005 <= thickness <= height and math.isfinite(height))
        or not np.all(lengths > 0)
        or abs(lengths[1] - lengths[3]) > 0.2 * height
        or abs(lengths[0] - lengths[2]) > 0.2 * thickness
        or any(
            abs(
                (vectors[i] / lengths[i])
                @ (vectors[(i + 1) % 4] / lengths[(i + 1) % 4])
            )
            > 0.2
            for i in range(4)
        )
    ):
        result.review_reason = "The corrected spine edges disagree. Check the point order, visible edges and reference plane."
        return result

    edges = [
        MeasuredEdge(
            endpoints_px=(start, corners[(i + 1) % 4]),
            length_cm=round(float(lengths[i]), 2),
        )
        for i, start in enumerate(corners)
    ]
    result.height_edges = [edges[1], edges[3]]
    result.thickness_edges = [edges[0], edges[2]]
    result.height_cm = round(height, 2)
    result.thickness_cm = round(thickness, 2)
    result.confidence = "medium"
    return result
