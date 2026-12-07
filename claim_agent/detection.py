"""Frame-local COCO proposals in original image pixel coordinates."""

import json
import logging
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock
from time import perf_counter
from uuid import UUID

import cv2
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


def frame_quality(data: bytes) -> dict:
    # Normalize resolution before evaluating high-frequency image detail.
    with Image.open(BytesIO(data)) as source:
        pixels = np.asarray(source.convert("L"))
    scale = 480 / max(pixels.shape)
    if scale < 1:
        height, width = pixels.shape
        pixels = cv2.resize(
            pixels,
            (max(1, round(width * scale)), max(1, round(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    score = float(cv2.Laplacian(pixels, cv2.CV_64F).var())
    contrast = float(pixels.std())
    return {
        "blurred": contrast >= 18 and score < 220,
        "sharpness": round(score, 2),
        "contrast": round(contrast, 2),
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
    return book_proposals(detect_categories(data, {73: "book"}))


def book_proposals(books: list[dict]) -> list[dict]:
    for book in books:
        del book["category"]
        book["status"] = "unidentified"
    return books


def detect_frame(data: bytes) -> tuple[list[dict], list[dict]]:
    proposals = detect_categories(data, {**ITEM_CLASSES, 73: "book"})
    items = [box for box in proposals if box["category"] != "book"]
    books = book_proposals([box for box in proposals if box["category"] == "book"])
    return books, items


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
            prior = json.loads(cached["result"]) if cached else None
            if prior is not None and "items" in prior and "quality" in prior:
                return prior
            data = self.store.evidence_bytes(sweep_id, frame)
            start = perf_counter()
            try:
                if prior is None:
                    books, items = detect_frame(data)
                else:
                    books = prior["books"]
                    items = (
                        prior["items"]
                        if "items" in prior
                        else detect_categories(data, ITEM_CLASSES)
                    )
                quality = frame_quality(data)
            except Exception as exc:
                logging.getLogger(__name__).exception(
                    "Detection failed for frame %s", frame.id
                )
                raise HTTPException(
                    503, "Frame detection failed. Evidence remains available."
                ) from exc
            result = {
                "frame": frame.model_dump(mode="json"),
                "books": books,
                "items": items,
                "quality": quality,
                "provisional": True,
                "detector": "YOLOv10n COCO",
                "processing_ms": round((perf_counter() - start) * 1000, 1),
            }
            if prior is not None:
                result = {**prior, "items": items, "quality": quality}
                if "items" not in prior:
                    result["item_backfill_ms"] = round(
                        (perf_counter() - start) * 1000, 1
                    )
            with self.store.connection(write=True) as db:
                db.execute(
                    "INSERT INTO frame_analysis VALUES (?, ?) ON CONFLICT(frame_id) "
                    "DO UPDATE SET result=excluded.result "
                    "WHERE json_type(frame_analysis.result, '$.items') IS NULL OR json_type(frame_analysis.result, '$.quality') IS NULL",
                    (str(frame_id), json.dumps(result)),
                )
                persisted = db.execute(
                    "SELECT result FROM frame_analysis WHERE frame_id=?",
                    (str(frame_id),),
                ).fetchone()
            return json.loads(persisted["result"])
