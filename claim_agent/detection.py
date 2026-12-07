"""Frame-local COCO book proposals in original image pixel coordinates."""

import json
import logging
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock
from time import perf_counter
from uuid import UUID

import numpy as np
import onnxruntime as ort  # type: ignore[import-untyped]  # No typing metadata in the runtime wheel.
from fastapi import HTTPException
from PIL import Image

from .storage import Storage


@lru_cache(maxsize=1)
def model() -> ort.InferenceSession:
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    path = Path(__file__).resolve().parents[1] / "models/yolov10n.onnx"
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


ITEM_CLASSES = {
    39: "bottle",
    41: "cup",
    56: "chair",
    57: "sofa",
    58: "potted plant",
    60: "table",
    62: "television",
    63: "laptop",
    64: "computer mouse",
    65: "remote control",
    66: "keyboard",
    68: "microwave",
    72: "refrigerator",
    75: "vase",
}


def detect_categories(data: bytes, classes: dict[int, str]) -> list[dict]:
    with Image.open(BytesIO(data)) as source:
        width, height = source.size
        scale = 640 / max(width, height)
        resized = source.convert("RGB").resize(
            (max(1, round(width * scale)), max(1, round(height * scale))),
            Image.Resampling.BILINEAR,
        )
    left, top = (640 - resized.width) // 2, (640 - resized.height) // 2
    canvas = Image.new("RGB", (640, 640), (114, 114, 114))
    canvas.paste(resized, (left, top))
    pixels = np.asarray(canvas, dtype=np.float32).transpose(2, 0, 1)[None] / 255
    predictions = model().run(["output0"], {"images": pixels})[0][0]
    objects = []
    for x1, y1, x2, y2, score, label in predictions:
        category = classes.get(int(label))
        if category is None or score < 0.25:
            continue
        x = np.clip((np.array([x1, x2]) - left) * width / resized.width, 0, width)
        y = np.clip((np.array([y1, y2]) - top) * height / resized.height, 0, height)
        box = [round(float(v)) for v in (x[0], y[0], x[1], y[1])]
        if box[2] > box[0] and box[3] > box[1]:
            objects.append(
                {"bbox_xyxy": box, "confidence": float(score), "category": category}
            )
    return objects


def detect_books(data: bytes) -> list[dict]:
    books = detect_categories(data, {73: "book"})
    for book in books:
        del book["category"]
        book["status"] = "unidentified"
    return books


class FrameAnalysis:
    def __init__(self, store: Storage):
        self.store = store
        self.lock = Lock()

    def analyze(self, sweep_id: UUID, frame_id: UUID) -> dict:
        # Only detector requests acquire this lock. Release SQLite before inference.
        with self.lock:
            with self.store.connection() as db:
                row = db.execute(
                    "SELECT frame_ref FROM frames WHERE sweep_id=? AND id=?",
                    (str(sweep_id), str(frame_id)),
                ).fetchone()
                if row is None:
                    raise HTTPException(404, "Frame not found in this sweep.")
                frame = self.store.find_frame(db, sweep_id, row["frame_ref"])
                cached = db.execute(
                    "SELECT result FROM frame_analysis WHERE frame_id=?",
                    (str(frame_id),),
                ).fetchone()
            if cached:
                return json.loads(cached["result"])
            data = self.store.evidence_bytes(sweep_id, frame)
            start = perf_counter()
            try:
                books = detect_books(data)
            except Exception as exc:
                logging.getLogger(__name__).exception(
                    "Detection failed for frame %s", frame.id
                )
                raise HTTPException(
                    503, "Book detection failed. Evidence remains available."
                ) from exc
            result = {
                "frame": frame.model_dump(mode="json"),
                "books": books,
                "provisional": True,
                "detector": "YOLOv10n COCO",
                "processing_ms": round((perf_counter() - start) * 1000, 1),
            }
            with self.store.connection(write=True) as db:
                db.execute(
                    "INSERT OR IGNORE INTO frame_analysis VALUES (?, ?)",
                    (str(frame_id), json.dumps(result)),
                )
                persisted = db.execute(
                    "SELECT result FROM frame_analysis WHERE frame_id=?",
                    (str(frame_id),),
                ).fetchone()
            return json.loads(persisted["result"])
