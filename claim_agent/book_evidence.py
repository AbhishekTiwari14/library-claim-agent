import cv2
import numpy as np
from PIL import Image

from .alignment import Box


def panel_like_region(image: Image.Image, box: Box) -> bool:
    """Flag a proposal dominated by an uninterrupted surface with little internal structure."""
    x1, y1, x2, y2 = box
    width, height = x2 - x1, y2 - y1
    # Narrow spines and edge-on stacks can look like solid strips even in a sharp frame.
    if min(width, height) * 3 < max(width, height):
        return False
    patch = np.asarray(image.crop(box).resize((96, 96), Image.Resampling.BILINEAR))
    gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
    softened = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(softened, 35, 85)
    # Ignore the proposal's border, where a panel outline can dominate the response.
    if np.count_nonzero(edges[14:82, 14:82]) / (68 * 68) >= 0.095:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    hue = hsv[:, :, 0].astype(np.int16)
    gx = cv2.Sobel(softened, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(softened, cv2.CV_32F, 0, 1, ksize=3)
    saturated_surface = (hsv[:, :, 1] >= 85) & (np.hypot(gx, gy) < 35)
    for center in range(0, 180, 10):
        distance = np.abs((hue - center + 90) % 180 - 90)
        mask = (saturated_surface & (distance <= 12)).astype(np.uint8)
        _, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        # A narrow patch inside a broad proposal may be one book in a group.
        components = stats[1:]
        if np.any(
            (components[:, cv2.CC_STAT_AREA] >= 0.34 * mask.size)
            & (components[:, cv2.CC_STAT_WIDTH] >= 64)
            & (components[:, cv2.CC_STAT_HEIGHT] >= 64)
        ):
            return True
    return False
