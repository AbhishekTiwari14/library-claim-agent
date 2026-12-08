"""Local feature registration for shelf views with rotation and scale changes."""

from dataclasses import dataclass
from io import BytesIO

import cv2
import numpy as np
from PIL import Image

Box = tuple[int, int, int, int]
cv2.setNumThreads(2)


@dataclass
class Features:
    points: np.ndarray
    descriptors: np.ndarray | None


@dataclass
class Alignment:
    matrix: np.ndarray
    before: np.ndarray
    after: np.ndarray
    inliers: np.ndarray
    errors: np.ndarray

    def project(self, box: Box) -> Box:
        x1, y1, x2, y2 = box
        corners = np.asarray(
            [[[x1, y1], [x1, y2], [x2, y1], [x2, y2]]], dtype=np.float32
        )
        projected = cv2.transform(corners, self.matrix)[0]
        low = projected.min(axis=0)
        high = projected.max(axis=0)
        return (
            round(float(low[0])),
            round(float(low[1])),
            round(float(high[0])),
            round(float(high[1])),
        )

    def supports_link(self, previous: Box, current: Box) -> bool:
        # The top cover may sit above the plane used for the affine fit.
        # Allow a small local residual, but require mutual matches in both boxes.
        tolerance = max(5, 0.04 * (current[2] - current[0]))
        points = self.after[
            inside(self.before, previous)
            & inside(self.after, current)
            & (self.errors <= tolerance)
        ]
        return spread_in_box(points, current, width_fraction=0.10)

    def supports_new(self, box: Box) -> bool:
        points = self.after[self.inliers & inside(self.after, box)]
        return spread_in_box(points, box)

    def supports_context(self, previous: Box, current: Box) -> bool:
        points = self.after[
            self.inliers & ~inside(self.before, previous) & ~inside(self.after, current)
        ]
        return len(np.unique(points, axis=0)) >= 4


def inside(points: np.ndarray, box: Box) -> np.ndarray:
    return ((points >= box[:2]) & (points <= box[2:])).all(axis=1)


def spread_in_box(
    points: np.ndarray, box: Box, *, width_fraction: float = 0.15
) -> bool:
    if len(np.unique(points, axis=0)) < 4:
        return False
    return bool(
        np.ptp(points[:, 0]) >= width_fraction * (box[2] - box[0])
        and np.ptp(points[:, 1]) >= 0.10 * (box[3] - box[1])
    )


SIFT_MAX_EDGE = 960


def features(data: bytes, boxes: list[Box]) -> Features:
    with Image.open(BytesIO(data)) as image:
        gray = np.asarray(image.convert("L"))
    h, w = gray.shape
    scale = SIFT_MAX_EDGE / max(h, w) if max(h, w) > SIFT_MAX_EDGE else 1.0
    if scale < 1.0:
        sw, sh = max(1, round(w * scale)), max(1, round(h * scale))
        sx, sy = sw / w, sh / h
        gray = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_AREA)
    else:
        sw, sh = w, h
        sx = sy = 1.0
    x1, y1 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x2, y2 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    # Include the surrounding shelf and objects in the same field of view.
    pad_x = max(round(w * 0.14), (x2 - x1) // 3)
    pad_y = max(round(h * 0.09), (y2 - y1) // 2)
    mask = np.zeros((sh, sw), dtype=np.uint8)
    mx1 = max(0, round((x1 - pad_x) * sx))
    my1 = max(0, round((y1 - pad_y) * sy))
    mx2 = min(sw, round((x2 + pad_x) * sx))
    my2 = min(sh, round((y2 + pad_y) * sy))
    mask[my1:my2, mx1:mx2] = 255
    sift = cv2.SIFT.create(nfeatures=2200, contrastThreshold=0.02)
    keypoints, descriptors = sift.detectAndCompute(gray, mask)
    pts = np.asarray([point.pt for point in keypoints], dtype=np.float32)
    if len(pts) and (sx != 1.0 or sy != 1.0):
        scale_xy = np.asarray([sx, sy], dtype=np.float32)
        pts = (pts / scale_xy).astype(np.float32)
    return Features(pts, descriptors)


def ratio_matches(left: np.ndarray, right: np.ndarray) -> dict[int, int]:
    return {
        pair[0].queryIdx: pair[0].trainIdx
        for pair in cv2.BFMatcher().knnMatch(left, right, k=2)
        if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance
    }


def align(previous: Features, current: Features) -> Alignment | None:
    if previous.descriptors is None or current.descriptors is None:
        return None
    direct = ratio_matches(previous.descriptors, current.descriptors)
    reverse = ratio_matches(current.descriptors, previous.descriptors)
    pairs = [(a, b) for a, b in direct.items() if reverse.get(b) == a]
    if len(pairs) < 12:
        return None
    a, b = zip(*pairs, strict=True)
    before, after = previous.points[list(a)], current.points[list(b)]
    matrix, mask = cv2.estimateAffine2D(
        before, after, method=cv2.RANSAC, ransacReprojThreshold=5
    )
    if matrix is None or mask is None:
        return None
    inliers = mask.ravel().astype(bool)
    scale = np.linalg.svd(matrix[:, :2], compute_uv=False)
    if (
        inliers.sum() < 12
        or inliers.mean() < 0.35
        or np.linalg.det(matrix[:, :2]) <= 0
        or scale[1] < 0.25
        or scale[0] > 4
        or scale[0] / scale[1] > 2
        or min(np.ptp(before[inliers], axis=0)) < 20
        or min(np.ptp(after[inliers], axis=0)) < 20
    ):
        return None
    errors = np.linalg.norm(cv2.transform(before[None], matrix)[0] - after, axis=1)
    return Alignment(matrix, before, after, inliers, errors)
