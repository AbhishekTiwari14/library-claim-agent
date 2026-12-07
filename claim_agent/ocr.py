"""Local OCR of the primary saved observation for each reconciled book."""

import csv
import os
import re
import subprocess
from dataclasses import dataclass
from io import BytesIO, StringIO
from itertools import pairwise
from time import perf_counter
from typing import Literal
from uuid import UUID

import cv2
import numpy as np
from fastapi import HTTPException
from PIL import Image, ImageOps

from .models import Book, FrameBookBox, Identification, Review, SpineReading
from .storage import Storage

Box = tuple[int, int, int, int]
Rotation = Literal[0, 90, 270]
ROLE = re.compile(
    r"^(published by|publisher\s*:|author\s*:|title\s*:) (.+)$",
    re.IGNORECASE,
)


@dataclass
class Word:
    text: str
    confidence: float
    x: int
    y: int
    width: int
    height: int


@dataclass
class TextBlock:
    text: str
    left: int
    right: int
    top: int
    bottom: int


def prepare(crop: Image.Image, box: Box, rotation: Rotation) -> tuple[Image.Image, Box]:
    if rotation:
        crop = crop.rotate(rotation, expand=True)
    w, h = crop.size
    # The center band avoids lettering on neighboring spines at the crop edges.
    left, top, right, bottom = (
        round(w * 0.08),
        round(h * 0.22),
        round(w * 0.92),
        round(h * 0.90),
    )
    if right <= left or bottom <= top:
        raise ValueError("Spine crop is too small")
    read = crop.crop((left, top, right, bottom)).convert("L")
    _, binary = cv2.threshold(
        np.asarray(read), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )
    read = Image.fromarray(binary)
    if float(binary.mean()) < 127:
        read = ImageOps.invert(read)
    scale = min(2.0, 2000 / max(read.size))
    read = ImageOps.expand(
        read.resize(
            (max(1, round(read.width * scale)), max(1, round(read.height * scale))),
            Image.Resampling.LANCZOS,
        ),
        border=20,
        fill=255,
    )
    x, y, _, _ = box
    if rotation == 90:
        region = (h - bottom, left, h - top, right)
    elif rotation == 270:
        region = (top, w - right, bottom, w - left)
    else:
        region = (left, top, right, bottom)
    return read, (x + region[0], y + region[1], x + region[2], y + region[3])


def ocr_lines(image: Image.Image, timeout: float) -> list[list[Word]]:
    with BytesIO() as stream:
        image.save(stream, "PNG")
        result = subprocess.run(
            [
                os.environ.get("TESSERACT_CMD") or "tesseract",
                "stdin",
                "stdout",
                "-l",
                "eng",
                "--psm",
                "6",
                "tsv",
            ],
            input=stream.getvalue(),
            capture_output=True,
            check=True,
            timeout=timeout,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
    rows = csv.DictReader(
        StringIO(result.stdout.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE
    )
    grouped: dict[tuple[str, str, str], list[Word]] = {}
    for row in rows:
        if row["level"] != "5" or not row["text"].strip():
            continue
        key = (row["block_num"], row["par_num"], row["line_num"])
        grouped.setdefault(key, []).append(
            Word(
                row["text"],
                float(row["conf"]),
                int(row["left"]),
                int(row["top"]),
                int(row["width"]),
                int(row["height"]),
            )
        )
    return list(grouped.values())


def supported_fields(
    lines: list[list[Word]], width: int
) -> tuple[dict[str, str], bool]:
    blocks: list[TextBlock] = []
    roles: dict[str, set[str]] = {}
    uncertain_text = False
    for line in lines:
        readable = [
            i
            for i, word in enumerate(line)
            if word.confidence >= 75 and any(c.isalpha() for c in word.text)
        ]
        if not readable:
            uncertain_text |= any(len(word.text) >= 3 for word in line)
            continue
        start, finish = readable[0], readable[-1]
        segment = line[start : finish + 1]
        if any(word.confidence < 75 for word in segment):
            uncertain_text = True
            continue
        # Stray low-confidence glyphs at either edge are kept in raw text only.
        uncertain_text |= any(
            len(word.text) >= 3 for word in line[:start] + line[finish + 1 :]
        )
        text = " ".join(word.text for word in segment)
        role = ROLE.fullmatch(text)
        if role:
            label, value = role.groups()
            label = label.lower().strip()
            field = (
                "title"
                if label.startswith("title")
                else ("author" if label.startswith("author") else "publisher")
            )
            roles.setdefault(field, set()).add(value)
            continue
        if re.search(r"\b(?:ISBN|edition)\b", text, re.IGNORECASE):
            continue
        left, right = segment[0].x, segment[-1].x + segment[-1].width
        if len(readable) >= 3 and abs((left + right) / 2 - width / 2) <= 0.22 * width:
            blocks.append(
                TextBlock(
                    text,
                    left,
                    right,
                    min(w.y for w in segment),
                    max(w.y + w.height for w in segment),
                )
            )
    values = {
        key: next(iter(options)) for key, options in roles.items() if len(options) == 1
    }
    uncertain_text |= any(len(options) > 1 for options in roles.values())
    if blocks and "title" not in roles:
        same_block = all(
            min(a.right, b.right) - max(a.left, b.left)
            >= 0.5 * min(a.right - a.left, b.right - b.left)
            and 0 <= b.top - a.top <= 2 * (a.bottom - a.top)
            for a, b in pairwise(blocks)
        )
        if same_block:
            values["title"] = " ".join(block.text for block in blocks)
        else:
            uncertain_text = True
    return values, uncertain_text


def observation_sharpness(data: bytes, bbox: Box) -> float | None:
    """Return normalized Laplacian variance for a valid crop's inner band, or None."""
    x1, y1, x2, y2 = bbox
    with Image.open(BytesIO(data)) as image:
        w_img, h_img = image.size
        if not (0 <= x1 < x2 <= w_img and 0 <= y1 < y2 <= h_img):
            return None
        crop = image.crop(bbox).convert("L")
    cw, ch = crop.size
    oriented = crop.rotate(90, expand=True) if ch > 1.4 * cw else crop
    ow, oh = oriented.size
    left, top, right, bottom = (
        round(ow * 0.08),
        round(oh * 0.22),
        round(ow * 0.92),
        round(oh * 0.90),
    )
    if right <= left or bottom <= top:
        return None
    arr = np.asarray(oriented.crop((left, top, right, bottom)))
    scale = 480 / max(arr.shape)
    if scale < 1:
        height, width = arr.shape
        arr = cv2.resize(
            arr,
            (max(1, round(width * scale)), max(1, round(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    return float(cv2.Laplacian(arr, cv2.CV_64F).var())


def select_observation(
    book: Book, evidence: dict[str, bytes]
) -> tuple[FrameBookBox, bytes]:
    """Choose the sharpest valid saved observation for spine OCR."""
    candidates = book.observations or [
        FrameBookBox(frame_ref=book.frame_ref, bbox_xyxy=(0, 0, 0, 0))
    ]
    best: tuple[float, FrameBookBox, bytes] | None = None
    for obs in candidates:
        data = evidence.get(obs.frame_ref)
        if data is None:
            continue
        try:
            score = observation_sharpness(data, obs.bbox_xyxy)
        except (OSError, ValueError):
            score = None
        if score is None:
            continue
        if best is None or score > best[0]:
            best = (score, obs, data)
    if best is not None:
        return best[1], best[2]
    fallback = candidates[0]
    return fallback, evidence[fallback.frame_ref]


def read_book(
    book: Book, evidence: bytes | dict[str, bytes], deadline: float
) -> tuple[Book, Review]:
    if isinstance(evidence, dict):
        source, data = select_observation(book, evidence)
    else:
        source, data = book.observations[0], evidence
    start = perf_counter()
    raw = None
    read_box = source.bbox_xyxy
    rotation: Rotation = 0
    values: dict[str, str] = {}
    reason = ""
    try:
        with Image.open(BytesIO(data)) as image:
            crop = image.crop(source.bbox_xyxy)
        orientations: tuple[Rotation, ...] = (
            (90, 270) if crop.height > 1.4 * crop.width else (0,)
        )
        candidates = []
        for angle in orientations:
            if perf_counter() >= deadline:
                raise TimeoutError
            prepared, box = prepare(crop, source.bbox_xyxy, angle)
            lines = ocr_lines(prepared, min(5.0, max(0.01, deadline - perf_counter())))
            fields, uncertain = supported_fields(lines, prepared.width)
            text = "\n".join(" ".join(word.text for word in line) for line in lines)
            candidates.append((angle, box, text, fields, uncertain))
        rotation, read_box, raw, values, uncertain = max(
            candidates, key=lambda item: len(item[3])
        )
        if (
            len(candidates) == 2
            and all(item[3] for item in candidates)
            and candidates[0][3] != candidates[1][3]
        ):
            values.clear()
            reason = "Spine OCR gave conflicting readings for the two rotations."
        elif not raw.strip():
            reason = "Spine OCR found no readable text in the saved crop."
        elif "title" not in values:
            reason = "Spine OCR did not support a reliable title."
        elif uncertain:
            reason = "Some crop text had low OCR confidence and was left out."
    except FileNotFoundError:
        reason = "Local Tesseract was unavailable when reading this saved crop."
    except (TimeoutError, subprocess.TimeoutExpired):
        reason = "Spine OCR exceeded its time limit."
    except (OSError, ValueError, subprocess.CalledProcessError):
        reason = "Local OCR could not read this saved crop."
    reading = SpineReading(
        **source.model_dump(),
        read_bbox_xyxy=read_box,
        rotation_degrees=rotation,
        raw_text=raw,
        processing_ms=round((perf_counter() - start) * 1000, 2),
    )
    missing = [name for name in ("title", "author", "publisher") if name not in values]
    notes = [reason] if reason else []
    if missing:
        notes.append("Unverified fields: " + ", ".join(missing) + ".")
    notes.append("Spine OCR did not verify edition, ISBN or prices.")
    updated = Book.model_validate(
        {
            **book.model_dump(),
            **values,
            "spine_reading": reading,
            "status": "identified" if "title" in values else book.status,
        }
    )
    return updated, Review(ref_id=book.id, reason=" ".join(notes), evidence=source)


def identify_spines(store: Storage, sweep_id: UUID) -> Identification:
    start = perf_counter()
    with store.connection() as db:
        store.sweep_row(db, sweep_id)
        reconciled = store.reconciliation(db, sweep_id)
        if reconciled is None:
            raise HTTPException(409, "Reconcile the sweep before reading spines.")
        fallback_books = [
            book
            for book in reconciled.books
            if book.spine_reading is None
            or book.spine_reading.engine != "Gemini Vision"
        ]
        refs = {book.frame_ref for book in fallback_books} | {
            obs.frame_ref for book in fallback_books for obs in book.observations
        }
        frames = {ref: store.find_frame(db, sweep_id, ref) for ref in refs}
    evidence = {
        ref: store.evidence_bytes(sweep_id, frame) for ref, frame in frames.items()
    }
    books: list[Book] = []
    reviews: list[Review] = []
    fallback_ids = {book.id for book in fallback_books}
    reviews.extend(
        review
        for review in reconciled.review_queue
        if review.ref_id not in fallback_ids
    )
    for book in reconciled.books:
        if (
            book.spine_reading is not None
            and book.spine_reading.engine == "Gemini Vision"
        ):
            books.append(book)
            continue
        updated, review = read_book(book, evidence, start + 45)
        books.append(updated)
        reviews.append(review)
    result = Identification(
        books=books,
        review_queue=reviews,
        processing_ms=round((perf_counter() - start) * 1000, 2),
    )
    store.save_identification(sweep_id, result)
    return result
