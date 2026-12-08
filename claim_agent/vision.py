"""Gemini multimodal vision book recognition with caching, validation and rate limits."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
from collections.abc import Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from io import BytesIO
from threading import Lock
from time import monotonic, perf_counter, sleep
from typing import Literal
from uuid import UUID, uuid5

import numpy as np
from PIL import Image
from pydantic import BaseModel, Field, ValidationError

from .alignment import Box
from .book_evidence import panel_like_region
from .models import Frame, FrameBookBox, Review
from .pricing import EXCEPTIONAL, title_key
from .storage import Storage

DEFAULT_VISION_MODEL = "gemini-3.6-flash"
DEFAULT_VISION_FALLBACK_MODEL = "gemini-3.1-flash-lite"
DEFAULT_VISION_FALLBACK_MODELS = ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite")
DEFAULT_READINESS_TTL_S = 300.0
DEFAULT_MAX_FRAMES = 6
DEFAULT_CONCURRENCY = 1
DEFAULT_RPM = 4.0
DEFAULT_REQUEST_TIMEOUT_S = 50.0
DEFAULT_DEADLINE_S = 160.0

PROMPT = """Inventory every visible physical book (upright, tilted, or horizontally stacked) AND every distinct portable or furniture non-book household/library item in this image.
Book rules:
1. Under books, return ONE entry per distinct visible physical book. Never merge adjacent books into one box.
2. Coordinate order for box_2d MUST be [ymin, xmin, ymax, xmax] normalized to 0..1000 integers (top, left, bottom, right).
3. Populate title, author, publisher, edition, or isbn ONLY when that field is explicitly readable on the book in this image. Otherwise return null.
4. Never infer missing words of a cropped/blurry title or guess a title, author, or subtitle from cover color, course code, spine style, or prior knowledge. If unreadable or incomplete, set title=null, status="unidentified", and explain in uncertainty_reason.
5. Copy book verbatim_text strictly from what is readable on that physical book; do not invent or complete unseen characters.
6. Never assume two books with identical or similar titles are the same physical copy; emit one entry per visible physical copy.
7. Set status="needs_appraisal" on a book only if it explicitly shows rare, signed, autographed, or antiquarian markings.

Non-book item rules:
8. Under items, list distinct visible non-book items such as chair, table, laptop, headphones, backpack, bottle, cup, beverage can, computer mouse, keyboard, remote control, drawing tablet, power strip, artwork, or portrait.
9. Do NOT include books, room walls, floors, ceilings, windows, doors, fixed shelves, or plain red/colored desk partition dividers under items.
10. Only populate item brand_model when explicitly printed/readable on the object; otherwise return null. Never invent dimensions or prices.
11. Copy item verbatim_text strictly from readable markings on the item, record visible condition/damage in condition_note if notable, and explain uncertainties in uncertainty_reason.
12. Set needs_appraisal=true on artwork, portraits, antiques, or clearly unique collectible objects."""

PROMPT_VERSION = "v2-" + hashlib.sha256(PROMPT.encode("utf-8")).hexdigest()[:12]
_PLACEHOLDERS = {"", "null", "none", "n/a", "na", "unknown", "unreadable", "-"}
_CACHE_LOCK = Lock()
_LOG = logging.getLogger(__name__)
_CATEGORY_ALIASES = {
    "office chair": "chair",
    "mesh chair": "chair",
    "swivel chair": "chair",
    "desk chair": "chair",
    "study chair": "chair",
    "coffee mug": "cup",
    "ceramic mug": "cup",
    "mug": "cup",
    "water bottle": "bottle",
    "thermos bottle": "bottle",
    "thermos": "bottle",
    "flask": "bottle",
    "insulated bottle": "bottle",
    "laptop computer": "laptop",
    "notebook computer": "laptop",
    "remote": "remote control",
    "tv remote": "remote control",
    "mouse": "computer mouse",
    "bag": "backpack",
    "rucksack": "backpack",
    "painting": "artwork",
    "framed artwork": "artwork",
    "wall art": "artwork",
    "art print": "artwork",
    "soda can": "beverage can",
    "drink can": "beverage can",
    "aluminum can": "beverage can",
    "graphics tablet": "drawing tablet",
    "pen tablet": "drawing tablet",
    "earphones": "headphones",
    "headset": "headphones",
}
_ART_CATEGORIES = {"artwork", "portrait"}
_EXCLUDED_STRUCTURAL_CATEGORIES = {
    "book",
    "books",
    "wall",
    "floor",
    "ceiling",
    "shelf",
    "shelving",
    "bookshelf",
    "bookcase",
    "desk divider",
    "partition",
    "divider",
}


class BookObservationOut(BaseModel):
    box_2d: list[int | float] = Field(
        description="Tight bounding box [ymin, xmin, ymax, xmax] normalized to 0..1000.",
        min_length=4,
        max_length=4,
    )
    title: str | None = Field(
        default=None, description="Clearly readable book title, or null."
    )
    author: str | None = Field(
        default=None, description="Clearly readable author name, or null."
    )
    publisher: str | None = Field(
        default=None, description="Clearly readable publisher/imprint, or null."
    )
    edition: str | None = Field(
        default=None, description="Explicitly readable edition string, or null."
    )
    isbn: str | None = Field(
        default=None, description="Explicitly readable ISBN digits, or null."
    )
    verbatim_text: str | None = Field(
        default=None, description="Exact verbatim text visible on this physical book."
    )
    status: Literal["identified", "unidentified", "needs_appraisal"]
    uncertainty_reason: str | None = Field(
        default=None, description="Reason for blank or uncertain fields, or null."
    )


class ItemObservationOut(BaseModel):
    box_2d: list[int | float] = Field(
        description="Tight bounding box [ymin, xmin, ymax, xmax] normalized to 0..1000.",
        min_length=4,
        max_length=4,
    )
    category: str = Field(
        description="Concise singular category name, e.g. chair, laptop, headphones, backpack, bottle, cup, artwork."
    )
    description: str | None = Field(
        default=None, description="Brief factual visual description, or null."
    )
    material: str | None = Field(
        default=None, description="Visibly clear material, or null."
    )
    brand_model: str | None = Field(
        default=None, description="Explicitly readable brand/model text, or null."
    )
    verbatim_text: str | None = Field(
        default=None, description="Exact readable markings on the item, or null."
    )
    condition_note: str | None = Field(
        default=None, description="Visible wear or condition observation, or null."
    )
    uncertainty_reason: str | None = Field(
        default=None, description="Reason for blank or uncertain fields, or null."
    )
    needs_appraisal: bool = Field(
        default=False,
        description="True only for artwork, portraits, antiques, or unique collectibles.",
    )


class FrameBooksOut(BaseModel):
    books: list[BookObservationOut] = Field(default_factory=list)
    items: list[ItemObservationOut] = Field(default_factory=list)


@dataclass(frozen=True)
class ValidatedBookProposal:
    frame: Frame
    observation_index: int
    box: FrameBookBox
    title: str | None
    author: str | None
    publisher: str | None
    edition: str | None
    isbn: str | None
    verbatim_text: str | None
    status: Literal["identified", "unidentified", "needs_appraisal"]
    uncertainty_reason: str | None
    model: str
    processing_ms: float


@dataclass(frozen=True)
class ValidatedItemProposal:
    frame: Frame
    observation_index: int
    box: FrameBookBox
    category: str
    description: str | None
    material: str | None
    brand_model: str | None
    verbatim_text: str | None
    condition_note: str | None
    uncertainty_reason: str | None
    needs_appraisal: bool
    model: str
    processing_ms: float


@dataclass
class VisionSweepResult:
    mode: Literal["vision", "partial_vision", "disabled", "fallback"]
    model: str
    frames_total: int
    frames_selected: int
    frames_succeeded: int
    frames_cached: int
    frames_failed: int
    quota_limited: bool = False
    fallback_model_used: str | None = None
    models_used: list[str] = field(default_factory=list)
    fallback_reason: str | None = None
    frame_proposals: list[tuple[Frame, bytes, list[ValidatedBookProposal]]] = field(
        default_factory=list
    )
    item_proposals: list[tuple[Frame, bytes, list[ValidatedItemProposal]]] = field(
        default_factory=list
    )
    schema_has_items: bool = False
    reviews: list[Review] = field(default_factory=list)
    processing_ms: float = 0.0


class VisionQuotaError(RuntimeError):
    """Raised when the vision provider indicates quota or rate exhaustion."""


def api_key() -> str:
    return (
        os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY") or ""
    ).strip()


def vision_model() -> str:
    return (
        os.environ.get("GEMINI_VISION_MODEL", DEFAULT_VISION_MODEL).strip()
        or DEFAULT_VISION_MODEL
    )


def vision_fallback_models() -> tuple[str, ...]:
    """Return bounded, deduplicated fallback vision models in priority order."""
    primary = vision_model()
    raw_list = os.environ.get("GEMINI_VISION_FALLBACK_MODELS")
    if raw_list is not None:
        raw_items = [item.strip() for item in raw_list.split(",")]
    elif "GEMINI_VISION_FALLBACK_MODEL" in os.environ:
        raw_items = [os.environ["GEMINI_VISION_FALLBACK_MODEL"].strip()]
    else:
        raw_items = list(DEFAULT_VISION_FALLBACK_MODELS)
    cleaned: list[str] = []
    for item in raw_items:
        if not item or item.casefold() in _PLACEHOLDERS or item == primary:
            continue
        if item not in cleaned:
            cleaned.append(item)
        if len(cleaned) >= 3:
            break
    return tuple(cleaned)


def vision_fallback_model() -> str | None:
    models = vision_fallback_models()
    return models[0] if models else None


def vision_enabled() -> bool:
    flag = os.environ.get("GEMINI_VISION_ENABLED", "").strip().casefold()
    if flag in {"0", "false", "no", "off"}:
        return False
    return bool(api_key())


def _bounded_int(name: str, default: int, low: int, high: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(low, min(high, int(raw)))
    except ValueError:
        return default


def _bounded_float(name: str, default: float, low: float, high: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
        return max(low, min(high, value)) if math.isfinite(value) else default
    except ValueError:
        return default


def vision_max_frames() -> int:
    return _bounded_int("GEMINI_VISION_MAX_FRAMES", DEFAULT_MAX_FRAMES, 1, 30)


def vision_max_concurrency() -> int:
    return _bounded_int("GEMINI_VISION_CONCURRENCY", DEFAULT_CONCURRENCY, 1, 4)


def vision_rpm() -> float:
    return _bounded_float("GEMINI_VISION_RPM", DEFAULT_RPM, 1.0, 60.0)


def vision_rpm_for_model(model: str) -> float:
    """Apply Flash-Lite RPM directly while keeping heavier models under free-tier 5 RPM caps."""
    rpm = vision_rpm()
    if "flash-lite" not in model.casefold() and rpm > DEFAULT_RPM:
        return _bounded_float("GEMINI_VISION_FLASH_RPM", DEFAULT_RPM, 1.0, rpm)
    return rpm


def vision_prewarm_enabled() -> bool:
    flag = os.environ.get("GEMINI_VISION_PREWARM", "").strip().casefold()
    return flag in {"1", "true", "yes", "on"}


def vision_request_timeout_s() -> float:
    return _bounded_float(
        "GEMINI_VISION_REQUEST_TIMEOUT_S", DEFAULT_REQUEST_TIMEOUT_S, 2.0, 120.0
    )


def vision_deadline_s() -> float:
    return _bounded_float("GEMINI_VISION_DEADLINE_S", DEFAULT_DEADLINE_S, 5.0, 240.0)


def vision_readiness_ttl_s() -> float:
    return _bounded_float(
        "GEMINI_VISION_READINESS_TTL_S", DEFAULT_READINESS_TTL_S, 0.0, 3600.0
    )


_READINESS_LOCK = Lock()
_READINESS_CACHE: tuple[tuple[str, tuple[str, ...]], float, dict] | None = None
_PREWARM_LOCK = Lock()
_PREWARM_EXECUTOR: ThreadPoolExecutor | None = None
_PREWARM_SWEEPS: dict[UUID, tuple[float, int]] = {}
_PREWARM_FUTURES: dict[str, Future[None]] = {}
_PREWARM_LIMITERS: dict[str, tuple[float, RateLimiter]] = {}
_PREWARM_INTERVAL_S = 35.0
_PREWARM_MAX_PER_SWEEP = 3


def _reset_readiness_cache() -> None:
    global _READINESS_CACHE
    with _READINESS_LOCK:
        _READINESS_CACHE = None


def probe_vision_model(
    model: str, *, api_key: str, timeout_s: float = 10.0
) -> tuple[Literal["available", "quota_exhausted", "unavailable"], str | None]:
    """Run a 1-token generateContent probe to verify actual generation quota and availability."""
    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=max(1000, int(timeout_s * 1000)),
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )
    try:
        client.models.generate_content(
            model=model,
            contents="ok",
            config=types.GenerateContentConfig(max_output_tokens=1, temperature=0.0),
        )
        return "available", None
    except Exception as exc:  # noqa: BLE001 - SDK raises transport and API error subclasses.
        status_code = _error_status_code(exc)
        if _is_quota_error(exc) or status_code == 429:
            return "quota_exhausted", f"{model} quota exhausted (429)."
        status_note = (
            f"HTTP {status_code}" if status_code is not None else type(exc).__name__
        )
        return "unavailable", f"{model} unavailable ({status_note})."


def check_vision_readiness(*, refresh: bool = False) -> dict:
    """Return cached or freshly probed Gemini Vision readiness without wasting quota."""
    global _READINESS_CACHE
    if os.environ.get("GEMINI_VISION_ENABLED", "").strip().casefold() in {
        "0",
        "false",
        "no",
        "off",
    }:
        return {
            "status": "disabled",
            "active_model": None,
            "models": [],
            "cached": False,
            "message": "Gemini Vision disabled by configuration; local YOLOv10n + OCR fallback active.",
        }
    key = api_key()
    if not key:
        return {
            "status": "unconfigured",
            "active_model": None,
            "models": [],
            "cached": False,
            "message": "No Gemini API key configured; capture continues with local YOLOv10n + OCR fallback.",
        }

    chain = (vision_model(), *vision_fallback_models())
    cache_sig = (hashlib.sha256(key.encode("utf-8")).hexdigest()[:12], chain)
    ttl = vision_readiness_ttl_s()
    now = monotonic()
    if not refresh and ttl > 0:
        with _READINESS_LOCK:
            if _READINESS_CACHE is not None:
                prev_sig, checked_at, cached_payload = _READINESS_CACHE
                if prev_sig == cache_sig and (now - checked_at) < ttl:
                    return {**cached_payload, "cached": True}

    probed: list[dict[str, str | None]] = []
    active_model: str | None = None
    for cand in chain:
        state, detail = probe_vision_model(cand, api_key=key)
        probed.append({"model": cand, "status": state, "detail": detail})
        if state == "available":
            active_model = cand
            break

    if active_model == chain[0]:
        status_value = "available"
        message = f"Gemini Vision ready ({active_model})."
    elif active_model is not None:
        status_value = "fallback_available"
        cause = probed[0].get("detail") or f"{chain[0]} unavailable"
        message = f"Primary vision {cause} Fallback {active_model} is available."
    elif any(entry["status"] == "quota_exhausted" for entry in probed):
        status_value = "quota_exhausted"
        message = "All configured Gemini Vision models are quota exhausted; sweeps will use local YOLOv10n + OCR fallback."
    else:
        status_value = "unavailable"
        message = "Configured Gemini Vision models are currently unavailable; sweeps will use local YOLOv10n + OCR fallback."

    payload = {
        "status": status_value,
        "active_model": active_model,
        "models": probed,
        "cached": False,
        "message": message,
    }
    with _READINESS_LOCK:
        _READINESS_CACHE = (cache_sig, monotonic(), payload)
    return payload


class RateLimiter:
    """Thread-safe minimum-spacing rate limiter."""

    def __init__(self, rpm: float) -> None:
        self._min_interval = 60.0 / max(1.0, rpm)
        self._lock = Lock()
        self._next_at = 0.0

    def acquire(self, deadline: float) -> bool:
        with self._lock:
            now = monotonic()
            wait_s = max(0.0, self._next_at - now)
            if now + wait_s >= deadline:
                return False
            target = max(now, self._next_at)
            self._next_at = target + self._min_interval
        for _ in range(8):
            now_wait = monotonic()
            remaining = target - now_wait
            if remaining <= 0:
                break
            if now_wait + remaining >= deadline:
                return False
            sleep(remaining)
            if monotonic() <= now_wait:
                break
        return monotonic() < deadline


def cache_key(frame_sha256: str, model: str) -> str:
    return f"{frame_sha256}:{model}:{PROMPT_VERSION}"


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = " ".join(value.split()).strip()
    if normalized.casefold() in _PLACEHOLDERS:
        return None
    return normalized


def _clean_isbn(value: str | None) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    digits = re.sub(r"[^0-9Xx]", "", text).upper()
    return digits if len(digits) in (10, 13) else None


def _alnum_tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def title_grounded_in_text(title: str, verbatim_text: str | None) -> bool:
    """Verify an identified title is supported by the visible verbatim text."""
    if not verbatim_text:
        return False
    verbatim_tokens = set(_alnum_tokens(verbatim_text))
    joined_verbatim = "".join(_alnum_tokens(verbatim_text))
    title_tokens = _alnum_tokens(title)
    if not title_tokens or not joined_verbatim:
        return False
    distinctive = [token for token in title_tokens if len(token) >= 4] or title_tokens
    hits = sum(
        1
        for token in distinctive
        if token in verbatim_tokens or token in joined_verbatim
    )
    required = (
        len(distinctive) if len(distinctive) <= 2 else math.ceil(len(distinctive) / 2)
    )
    return hits >= required


def norm_box_to_pixels(
    box_2d: Sequence[int | float], width_px: int, height_px: int
) -> Box | None:
    """Convert normalized [ymin, xmin, ymax, xmax] (0..1000) to original pixels."""
    if len(box_2d) != 4 or width_px <= 0 or height_px <= 0:
        return None
    if any(
        isinstance(coord, bool) or not math.isfinite(float(coord)) for coord in box_2d
    ):
        return None
    ymin, xmin, ymax, xmax = (float(coord) for coord in box_2d)
    if min(ymin, xmin, ymax, xmax) < -10.0 or max(ymin, xmin, ymax, xmax) > 1010.0:
        return None
    ymin = max(0.0, min(1000.0, ymin))
    xmin = max(0.0, min(1000.0, xmin))
    ymax = max(0.0, min(1000.0, ymax))
    xmax = max(0.0, min(1000.0, xmax))
    if ymin >= ymax or xmin >= xmax:
        return None
    x1 = max(0, min(width_px, round(xmin * width_px / 1000.0)))
    y1 = max(0, min(height_px, round(ymin * height_px / 1000.0)))
    x2 = max(0, min(width_px, round(xmax * width_px / 1000.0)))
    y2 = max(0, min(height_px, round(ymax * height_px / 1000.0)))
    box_w, box_h = x2 - x1, y2 - y1
    img_area = width_px * height_px
    box_area = box_w * box_h
    if box_w < 8 or box_h < 8:
        return None
    if box_area < 0.0004 * img_area or box_area >= 0.85 * img_area:
        return None
    return (x1, y1, x2, y2)


def _box_iou(a: Box, b: Box) -> float:
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = width * height
    if inter <= 0:
        return 0.0
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _box_containment(a: Box, b: Box) -> float:
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = width * height
    if inter <= 0:
        return 0.0
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return inter / smaller if smaller > 0 else 0.0


def _same_frame_duplicate_book(
    prior: ValidatedBookProposal, candidate: ValidatedBookProposal
) -> bool:
    overlap = _box_iou(prior.box.bbox_xyxy, candidate.box.bbox_xyxy)
    if overlap >= 0.85:
        return True
    if (
        prior.title
        and candidate.title
        and title_key(prior.title) == title_key(candidate.title)
    ):
        return (
            overlap >= 0.35
            or _box_containment(prior.box.bbox_xyxy, candidate.box.bbox_xyxy) >= 0.55
        )
    return False


def _richness_score(proposal: ValidatedBookProposal) -> tuple[int, int, int]:
    fields = sum(
        bool(v)
        for v in (
            proposal.title,
            proposal.author,
            proposal.publisher,
            proposal.edition,
            proposal.isbn,
        )
    )
    identified = 1 if proposal.status != "unidentified" else 0
    return (identified, fields, len(proposal.verbatim_text or ""))


def _normalize_item_category(raw_category: str | None) -> str | None:
    cleaned = _clean_text(raw_category)
    if cleaned is None:
        return None
    lowered = cleaned.casefold()
    if lowered in _EXCLUDED_STRUCTURAL_CATEGORIES:
        return None
    normalized = _CATEGORY_ALIASES.get(lowered, lowered)
    return None if normalized in _EXCLUDED_STRUCTURAL_CATEGORIES else normalized


def _item_richness_score(proposal: ValidatedItemProposal) -> tuple[int, int, int]:
    fields = sum(
        bool(v)
        for v in (
            proposal.brand_model,
            proposal.description,
            proposal.material,
            proposal.condition_note,
            proposal.verbatim_text,
        )
    )
    return (1 if proposal.brand_model else 0, fields, len(proposal.verbatim_text or ""))


def validate_frame_inventory(
    raw_json: str,
    frame: Frame,
    image_bytes: bytes,
    model: str,
    processing_ms: float,
) -> tuple[
    list[ValidatedBookProposal], list[ValidatedItemProposal], list[Review], bool
]:
    """Parse and conservatively validate books and non-book items for one frame."""
    raw_obj = json.loads(raw_json)
    has_items_field = isinstance(raw_obj, dict) and "items" in raw_obj
    parsed = FrameBooksOut.model_validate(raw_obj)
    proposals: list[ValidatedBookProposal] = []
    item_proposals: list[ValidatedItemProposal] = []
    reviews: list[Review] = []
    with Image.open(BytesIO(image_bytes)) as source:
        rgb = source.convert("RGB")
        actual_w, actual_h = rgb.size
    width_px = frame.width_px if frame.width_px > 0 else actual_w
    height_px = frame.height_px if frame.height_px > 0 else actual_h

    for index, raw_book in enumerate(parsed.books):
        px_box = norm_box_to_pixels(raw_book.box_2d, width_px, height_px)
        if px_box is None:
            reviews.append(
                Review(
                    ref_id=uuid5(frame.id, f"vision-rejected:{index}"),
                    reason="Discarded malformed, out-of-bounds, or degenerate vision bounding box.",
                    frame_ref=frame.frame_ref,
                )
            )
            continue

        title = _clean_text(raw_book.title)
        author = _clean_text(raw_book.author)
        publisher = _clean_text(raw_book.publisher)
        edition = _clean_text(raw_book.edition)
        isbn = _clean_isbn(raw_book.isbn)
        verbatim = _clean_text(raw_book.verbatim_text)
        reason = _clean_text(raw_book.uncertainty_reason)
        status = raw_book.status

        if raw_book.isbn and isbn is None:
            note = "Discarded unverified non-ISBN code returned by vision model."
            reason = f"{reason} {note}".strip() if reason else note

        if title is not None and not title_grounded_in_text(title, verbatim):
            title = None
            status = "unidentified"
            note = (
                "Returned title lacked verbatim text support and was kept unidentified."
            )
            reason = f"{reason} {note}".strip() if reason else note

        if title is None and status == "identified":
            status = "unidentified"

        combined_text = " ".join(part for part in (title, edition, verbatim) if part)
        if status == "needs_appraisal" or (
            combined_text and EXCEPTIONAL.search(combined_text)
        ):
            status = "needs_appraisal"

        box_evidence = FrameBookBox(
            frame_ref=frame.frame_ref, bbox_xyxy=px_box, model=model
        )
        if status == "unidentified" and panel_like_region(rgb, px_box):
            reviews.append(
                Review(
                    ref_id=uuid5(frame.id, f"vision-panel:{index}"),
                    reason="Excluded broad low-detail colored panel returned without readable book text.",
                    evidence=box_evidence,
                )
            )
            continue

        candidate = ValidatedBookProposal(
            frame=frame,
            observation_index=index,
            box=box_evidence,
            title=title,
            author=author,
            publisher=publisher,
            edition=edition,
            isbn=isbn,
            verbatim_text=verbatim,
            status=status,
            uncertainty_reason=reason,
            model=model,
            processing_ms=processing_ms,
        )

        duplicate_idx = next(
            (
                i
                for i, prior in enumerate(proposals)
                if _same_frame_duplicate_book(prior, candidate)
            ),
            None,
        )
        if duplicate_idx is not None:
            if _richness_score(candidate) > _richness_score(proposals[duplicate_idx]):
                proposals[duplicate_idx] = candidate
            continue

        proposals.append(candidate)

    for index, raw_item in enumerate(parsed.items):
        px_box = norm_box_to_pixels(raw_item.box_2d, width_px, height_px)
        if px_box is None:
            reviews.append(
                Review(
                    ref_id=uuid5(frame.id, f"vision-item-rejected:{index}"),
                    reason="Discarded malformed, out-of-bounds, or degenerate non-book vision bounding box.",
                    frame_ref=frame.frame_ref,
                )
            )
            continue
        category = _normalize_item_category(raw_item.category)
        if category is None:
            continue
        box_evidence = FrameBookBox(
            frame_ref=frame.frame_ref, bbox_xyxy=px_box, model=model
        )
        if any(_box_iou(book.box.bbox_xyxy, px_box) >= 0.65 for book in proposals):
            continue
        if panel_like_region(rgb, px_box) and category not in _ART_CATEGORIES:
            reviews.append(
                Review(
                    ref_id=uuid5(frame.id, f"vision-item-panel:{index}"),
                    reason="Excluded broad low-detail surface from non-book items.",
                    evidence=box_evidence,
                )
            )
            continue
        brand_model = _clean_text(raw_item.brand_model)
        verbatim = _clean_text(raw_item.verbatim_text)
        condition_note = _clean_text(raw_item.condition_note)
        uncertainty = _clean_text(raw_item.uncertainty_reason)
        combined = " ".join(
            part
            for part in (
                category,
                _clean_text(raw_item.description),
                condition_note,
                verbatim,
            )
            if part
        )
        needs_appraisal = (
            raw_item.needs_appraisal
            or category in _ART_CATEGORIES
            or bool(combined and EXCEPTIONAL.search(combined))
        )
        item_cand = ValidatedItemProposal(
            frame=frame,
            observation_index=index,
            box=box_evidence,
            category=category,
            description=_clean_text(raw_item.description),
            material=_clean_text(raw_item.material),
            brand_model=brand_model,
            verbatim_text=verbatim,
            condition_note=condition_note,
            uncertainty_reason=uncertainty,
            needs_appraisal=needs_appraisal,
            model=model,
            processing_ms=processing_ms,
        )
        dup_item_idx = next(
            (
                i
                for i, prior in enumerate(item_proposals)
                if prior.category == category
                and _box_iou(prior.box.bbox_xyxy, px_box) >= 0.70
            ),
            None,
        )
        if dup_item_idx is not None:
            if _item_richness_score(item_cand) > _item_richness_score(
                item_proposals[dup_item_idx]
            ):
                item_proposals[dup_item_idx] = item_cand
            continue
        item_proposals.append(item_cand)

    return proposals, item_proposals, reviews, has_items_field


def validate_frame_response(
    raw_json: str,
    frame: Frame,
    image_bytes: bytes,
    model: str,
    processing_ms: float,
) -> tuple[list[ValidatedBookProposal], list[Review]]:
    """Parse and conservatively validate Gemini book observations for a saved frame."""
    proposals, _, reviews, _ = validate_frame_inventory(
        raw_json, frame, image_bytes, model, processing_ms
    )
    return proposals, reviews


def _frame_clarity_score(
    frame: Frame,
    analysis: dict,
    *,
    has_overlap_with_prev: bool = False,
    live_preferred: bool = False,
) -> float:
    quality = analysis.get("quality") or {}
    blurred = bool(quality.get("blurred"))
    sharpness = min(float(quality.get("sharpness") or 0.0), 1000.0) * 0.25
    yolo_count = len(analysis.get("books") or [])
    score = sharpness + min(yolo_count, 12) * 60.0
    if not blurred:
        score += 500.0
    if yolo_count > 0:
        score += 500.0
    if has_overlap_with_prev:
        score -= 400.0
    if live_preferred:
        score += 250.0
    return score


def _thumb_gray(data: bytes) -> np.ndarray:
    with Image.open(BytesIO(data)) as image:
        gray = image.convert("L")
        gray.thumbnail((192, 192), Image.Resampling.BILINEAR)
        return np.asarray(gray, dtype=np.float64) / 255


def _thumb_overlaps(previous: np.ndarray, current: np.ndarray) -> bool:
    """Fast FFT phase-correlation overlap check without full-frame SIFT computation."""
    if previous.shape != current.shape or min(previous.shape) < 8:
        return False
    h, w = previous.shape
    window = np.outer(np.hanning(h), np.hanning(w))
    a = np.fft.fft2((previous - previous.mean()) * window)
    b = np.fft.fft2((current - current.mean()) * window)
    cross = b * a.conj()
    response = np.fft.ifft2(cross / np.maximum(np.abs(cross), 1e-9)).real
    y, x = np.unravel_index(response.argmax(), response.shape)
    peak = float(response[y, x])
    for oy in (-1, 0, 1):
        for ox in (-1, 0, 1):
            response[(y + oy) % h, (x + ox) % w] = -np.inf
    return peak >= 0.10 and peak >= 1.5 * float(response.max())


def select_representative_frames(
    frames: Sequence[tuple[Frame, dict, bytes]],
    budget: int,
    preferred_frame_ids: set[UUID] | None = None,
) -> list[tuple[Frame, dict, bytes]]:
    """Select up to `budget` sharp, temporally spread frames covering distinct views."""
    if budget <= 0 or not frames:
        return []
    preferred = preferred_frame_ids or set()
    live_frames = [
        item
        for item in frames
        if float((item[1].get("quality") or {}).get("sharpness") or 0.0) > 1.0
    ]
    live_pool = live_frames or list(frames)
    non_blurred = [
        item for item in live_pool if not (item[1].get("quality") or {}).get("blurred")
    ]
    pool = list(non_blurred) if len(non_blurred) >= min(budget, 2) else list(live_pool)
    if len(pool) <= budget:
        return pool

    total = len(pool)
    selected: list[tuple[Frame, dict, bytes]] = []
    thumb_cache: dict[UUID, np.ndarray] = {}

    def frame_thumb(item: tuple[Frame, dict, bytes]) -> np.ndarray:
        frame, _, data = item
        if frame.id not in thumb_cache:
            thumb_cache[frame.id] = _thumb_gray(data)
        return thumb_cache[frame.id]

    for bucket_idx in range(budget):
        start = (bucket_idx * total) // budget
        end = ((bucket_idx + 1) * total) // budget
        window = pool[start:end]
        if not window:
            continue
        best = max(
            window,
            key=lambda item: _frame_clarity_score(
                item[0],
                item[1],
                has_overlap_with_prev=(
                    bool(selected)
                    and len(window) > 1
                    and any(
                        _thumb_overlaps(frame_thumb(sel), frame_thumb(item))
                        for sel in selected
                    )
                ),
                live_preferred=item[0].id in preferred,
            ),
        )
        selected.append(best)

    return selected


def _is_quota_error(exc: Exception) -> bool:
    message = str(exc).upper()
    return any(
        token in message
        for token in ("429", "RESOURCE_EXHAUSTED", "QUOTA", "RATE_LIMIT", "RATE LIMIT")
    )


def _error_status_code(exc: Exception) -> int | None:
    code = getattr(exc, "code", None)
    if isinstance(code, int):
        return code
    direct_status = getattr(exc, "status_code", None)
    if isinstance(direct_status, int):
        return direct_status
    resp_code = getattr(getattr(exc, "response", None), "status_code", None)
    return resp_code if isinstance(resp_code, int) else None


def _thinking_config(model: str, types_mod: object) -> object | None:
    norm = model.casefold()
    if "3.5" in norm and "lite" in norm:
        return types_mod.ThinkingConfig(thinking_level=types_mod.ThinkingLevel.MINIMAL)  # type: ignore[attr-defined]
    if "3.5" in norm or "2.5" in norm or "3.7" in norm:
        return types_mod.ThinkingConfig(thinking_budget=0)  # type: ignore[attr-defined]
    if "3.6" in norm:
        return types_mod.ThinkingConfig(thinking_level=types_mod.ThinkingLevel.MINIMAL)  # type: ignore[attr-defined]
    if "3.8" in norm:
        return types_mod.ThinkingConfig(thinking_level=types_mod.ThinkingLevel.LOW)  # type: ignore[attr-defined]
    return None


def generate_frame_vision_json(
    image_bytes: bytes, *, model: str, api_key: str, timeout_s: float
) -> tuple[str, dict]:
    """Call Gemini multimodal generateContent with a strict JSON schema."""
    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=max(1000, int(timeout_s * 1000)),
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )
    contents = types.Content(
        role="user",
        parts=[
            types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
            types.Part.from_text(text=PROMPT),
        ],
    )
    thinking = _thinking_config(model, types)
    config_kwargs: dict[str, object] = {
        "response_mime_type": "application/json",
        "response_schema": FrameBooksOut,
        "temperature": 0.0,
    }
    if thinking is not None:
        config_kwargs["thinking_config"] = thinking
    response = client.models.generate_content(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(**config_kwargs),  # type: ignore[arg-type]
    )
    raw_text = getattr(response, "text", None)
    if not raw_text:
        raise ValueError("Gemini Vision returned an empty response payload.")
    usage = getattr(response, "usage_metadata", None)
    usage_info = {
        "prompt_tokens": getattr(usage, "prompt_token_count", None),
        "output_tokens": getattr(usage, "candidates_token_count", None),
        "total_tokens": getattr(usage, "total_token_count", None),
    }
    return raw_text, usage_info


def analyze_sweep_with_vision(
    store: Storage, sweep_id: UUID, *, cache_only: bool = False
) -> VisionSweepResult:
    """Run cached, rate-limited Gemini Vision over representative frames of a sweep."""
    started = perf_counter()
    model_name = vision_model()
    rows = store.frame_analyses(sweep_id)
    total_frames = len(rows)

    if not vision_enabled():
        reason = (
            "Gemini Vision is disabled by configuration; using local detector and OCR fallback."
            if os.environ.get("GEMINI_VISION_ENABLED", "").strip().casefold()
            in {"0", "false", "no", "off"}
            else "No Google/Gemini API key configured; using local detector and OCR fallback."
        )
        return VisionSweepResult(
            mode="disabled",
            model=model_name,
            frames_total=total_frames,
            frames_selected=0,
            frames_succeeded=0,
            frames_cached=0,
            frames_failed=0,
            fallback_reason=reason,
            processing_ms=round((perf_counter() - started) * 1000, 2),
        )

    if not rows:
        return VisionSweepResult(
            mode="vision",
            model=model_name,
            frames_total=0,
            frames_selected=0,
            frames_succeeded=0,
            frames_cached=0,
            frames_failed=0,
            processing_ms=round((perf_counter() - started) * 1000, 2),
        )

    all_frames = [
        (frame, analysis, store.evidence_bytes(sweep_id, frame))
        for frame, analysis in rows
    ]
    with store.connection() as db:
        preferred_ids = {obs.frame_id for obs in store.live_observations(db, sweep_id)}
    selected = select_representative_frames(
        all_frames, vision_max_frames(), preferred_frame_ids=preferred_ids
    )
    fallback_chain = list(vision_fallback_models())
    model_chain = [model_name, *fallback_chain]
    limiters: dict[str, RateLimiter] = {
        cand: RateLimiter(vision_rpm_for_model(cand)) for cand in model_chain
    }
    deadline = monotonic() + vision_deadline_s()
    key_secret = api_key()

    results_by_id: dict[
        UUID,
        tuple[
            Frame,
            bytes,
            list[ValidatedBookProposal],
            list[ValidatedItemProposal],
            list[Review],
            bool,
            bool,
            str,
        ],
    ] = {}
    errors: list[tuple[Frame, str]] = []
    exhausted_msg: dict[str, str] = {}
    unavailable_reason: dict[str, str] = {}
    consecutive_errors: dict[str, int] = {}
    model_successes: dict[str, int] = {}
    workers_count = vision_max_concurrency()
    fallback_used = False
    state_lock = Lock()
    reuse_legacy_books = os.environ.get(
        "GEMINI_VISION_REUSE_V1_CACHE", ""
    ).strip().casefold() in {"1", "true", "yes"}

    def _try_cache(
        frame: Frame, data: bytes, cached: dict | None, active_model: str
    ) -> bool:
        if cached is None:
            return False
        try:
            raw_json = cached.get("raw_json") or json.dumps(
                {"books": cached.get("books", [])}
            )
            latency_ms = float(cached.get("latency_ms") or 0.0)
            props, item_props, revs, has_items = validate_frame_inventory(
                raw_json, frame, data, active_model, latency_ms
            )
            with state_lock:
                results_by_id[frame.id] = (
                    frame,
                    data,
                    props,
                    item_props,
                    revs,
                    True,
                    has_items,
                    active_model,
                )
            return True
        except (ValidationError, ValueError, TypeError):
            return False

    def _fallback_legacy(frame: Frame, data: bytes, *models: str | None) -> bool:
        for cand in models:
            if not cand:
                continue
            with _CACHE_LOCK:
                legacy = store.cached_vision_legacy(frame.sha256, cand)
            if _try_cache(frame, data, legacy, cand):
                return True
        return False

    def _call_model(
        frame: Frame, data: bytes, target_model: str, ckey: str
    ) -> tuple[Literal["ok", "quota", "error"], str | None]:
        limiter = limiters[target_model]
        last_exc: Exception | None = None
        req_timeout = vision_request_timeout_s()
        model_rpm = vision_rpm_for_model(target_model)
        min_viable_s = (
            min(req_timeout, 8.0) if req_timeout >= 8.0 else max(1.0, req_timeout * 0.5)
        )
        max_attempts = (
            3 if (workers_count > 1 or model_successes.get(target_model, 0) > 0) else 2
        )
        for attempt in range(max_attempts):
            with state_lock:
                if (quota_stop := exhausted_msg.get(target_model)) is not None:
                    return "quota", quota_stop
                if (unavail := unavailable_reason.get(target_model)) is not None:
                    return "error", unavail
                if attempt == 2 and (
                    model_successes.get(target_model, 0) == 0 and workers_count == 1
                ):
                    break
            now_left = deadline - monotonic()
            if now_left < min_viable_s:
                return (
                    "error",
                    f"Gemini Vision ({target_model}) request failed: {type(last_exc).__name__}."
                    if last_exc is not None
                    else (
                        f"Skipped ({target_model}) before Gemini request timeout budget."
                        if now_left > 0
                        else f"Gemini Vision ({target_model}) deadline exceeded."
                    ),
                )
            if not limiter.acquire(deadline):
                return (
                    "error",
                    f"Gemini Vision ({target_model}) request failed: {type(last_exc).__name__}."
                    if last_exc is not None
                    else f"Skipped ({target_model}) before Gemini request timeout budget.",
                )
            after_wait_left = deadline - monotonic()
            if after_wait_left < min_viable_s:
                return (
                    "error",
                    f"Gemini Vision ({target_model}) request failed: {type(last_exc).__name__}."
                    if last_exc is not None
                    else f"Skipped ({target_model}) before Gemini request timeout budget.",
                )
            req_start = perf_counter()
            try:
                remaining = min(req_timeout, after_wait_left)
                raw_json, usage = generate_frame_vision_json(
                    data, model=target_model, api_key=key_secret, timeout_s=remaining
                )
                latency_ms = round((perf_counter() - req_start) * 1000, 2)
                props, item_props, revs, has_items = validate_frame_inventory(
                    raw_json, frame, data, target_model, latency_ms
                )
                payload = {
                    "raw_json": raw_json,
                    "usage": usage,
                    "latency_ms": latency_ms,
                }
                with _CACHE_LOCK:
                    store.save_vision_cache(
                        ckey, frame.sha256, target_model, PROMPT_VERSION, payload
                    )
                with state_lock:
                    consecutive_errors[target_model] = 0
                    model_successes[target_model] = (
                        model_successes.get(target_model, 0) + 1
                    )
                    results_by_id[frame.id] = (
                        frame,
                        data,
                        props,
                        item_props,
                        revs,
                        False,
                        has_items,
                        target_model,
                    )
                return "ok", None
            except (ValidationError, ValueError) as exc:
                return (
                    "error",
                    f"Malformed Gemini Vision ({target_model}) payload rejected: {exc}",
                )
            except Exception as exc:  # noqa: BLE001 - External SDK raises provider/transport errors outside stdlib.
                last_exc = exc
                status_code = _error_status_code(exc)
                if _is_quota_error(exc):
                    msg = f"Gemini Vision ({target_model}) API quota/rate limit reached (429)."
                    _LOG.warning(
                        "Gemini Vision quota exhausted (%s, %s, status=%s)",
                        target_model,
                        type(exc).__name__,
                        status_code,
                    )
                    with state_lock:
                        exhausted_msg[target_model] = msg
                    return "quota", msg
                _LOG.warning(
                    "Gemini Vision request failed (%s, %s, status=%s)",
                    target_model,
                    type(exc).__name__,
                    status_code,
                )
                with state_lock:
                    consecutive_errors[target_model] = (
                        consecutive_errors.get(target_model, 0) + 1
                    )
                    err_count = consecutive_errors[target_model]
                    proven = model_successes.get(target_model, 0) > 0
                    fast_transient = (
                        status_code == 503 and (perf_counter() - req_start) < 8.0
                    )
                    err_limit = (
                        3 if (fast_transient and (proven or workers_count > 1)) else 2
                    )
                    if status_code in {401, 403, 404}:
                        unavail_msg = f"Gemini Vision ({target_model}) unavailable (HTTP {status_code})."
                        unavailable_reason[target_model] = unavail_msg
                        return "error", unavail_msg
                    if err_count >= err_limit:
                        unavail_msg = f"Gemini Vision ({target_model}) unavailable after consecutive errors ({type(exc).__name__})."
                        unavailable_reason[target_model] = unavail_msg
                        return "error", unavail_msg
                if status_code is not None and 400 <= status_code < 500:
                    return (
                        "error",
                        f"Gemini Vision ({target_model}) request failed: {type(exc).__name__} (HTTP {status_code}).",
                    )
                if (
                    fast_transient
                    and model_rpm >= 10.0
                    and (deadline - monotonic()) > min_viable_s + 2.0
                ):
                    sleep(
                        min(2.0 * (attempt + 1), deadline - monotonic() - min_viable_s)
                    )
        return (
            "error",
            f"Gemini Vision ({target_model}) request failed: {type(last_exc).__name__}."
            if last_exc is not None
            else f"Gemini Vision ({target_model}) request failed.",
        )

    def process_frame(item: tuple[Frame, dict, bytes]) -> None:
        nonlocal fallback_used
        frame, _, data = item
        for cand in model_chain:
            ckey = cache_key(frame.sha256, cand)
            with _CACHE_LOCK:
                cached = store.cached_vision(ckey)
            if _try_cache(frame, data, cached, cand):
                if cand != model_name:
                    with state_lock:
                        fallback_used = True
                return

        if reuse_legacy_books:
            with state_lock:
                primary_failed = (model_name in exhausted_msg) or (
                    model_name in unavailable_reason
                )
            legacy_order = (
                (*fallback_chain, model_name)
                if primary_failed
                else (model_name, *fallback_chain)
            )
            if _fallback_legacy(frame, data, *legacy_order):
                return

        if cache_only:
            return

        failure_notes: list[str] = []
        for idx, cand in enumerate(model_chain):
            ckey = cache_key(frame.sha256, cand)
            with _PREWARM_LOCK:
                inflight = _PREWARM_FUTURES.get(ckey)
            if inflight is not None:
                wait_budget = max(0.0, deadline - monotonic())
                if wait_budget > 0.5:
                    try:
                        inflight.result(timeout=wait_budget)
                    except Exception as exc:  # noqa: BLE001 - best-effort prewarm join
                        _LOG.debug("Inflight vision prewarm wait failed: %s", exc)
                with _CACHE_LOCK:
                    cached_after = store.cached_vision(ckey)
                if _try_cache(frame, data, cached_after, cand):
                    if cand != model_name:
                        with state_lock:
                            fallback_used = True
                    return
            with state_lock:
                stop_msg = exhausted_msg.get(cand) or unavailable_reason.get(cand)
            if stop_msg is not None:
                failure_notes.append(f"{cand}: {stop_msg}")
                continue
            if idx > 0:
                with state_lock:
                    fallback_used = True
            outcome, outcome_msg = _call_model(frame, data, cand, ckey)
            if outcome == "ok":
                return
            with state_lock:
                tripped_unavail = unavailable_reason.get(cand)
            if outcome == "error" and tripped_unavail is None:
                if not _fallback_legacy(frame, data, cand):
                    with state_lock:
                        errors.append(
                            (
                                frame,
                                outcome_msg
                                or f"Gemini Vision ({cand}) request failed.",
                            )
                        )
                return
            failure_notes.append(
                f"{cand}: {outcome_msg or tripped_unavail or 'unavailable'}"
            )

        if not _fallback_legacy(frame, data, *reversed(model_chain)):
            with state_lock:
                errors.append(
                    (
                        frame,
                        "All configured Gemini Vision models failed ("
                        + "; ".join(failure_notes)
                        + ").",
                    )
                )

    with ThreadPoolExecutor(max_workers=vision_max_concurrency()) as pool:
        futures = [pool.submit(process_frame, item) for item in selected]
        for fut in futures:
            fut.result()

    ordered_proposals: list[tuple[Frame, bytes, list[ValidatedBookProposal]]] = []
    ordered_items: list[tuple[Frame, bytes, list[ValidatedItemProposal]]] = []
    reviews: list[Review] = []
    cached_count = 0
    schema_has_items = False
    models_used: list[str] = []
    for frame, _, _ in selected:
        if frame.id in results_by_id:
            (
                f_obj,
                data,
                props,
                item_props,
                revs,
                from_cache,
                has_items,
                used_model,
            ) = results_by_id[frame.id]
            ordered_proposals.append((f_obj, data, props))
            ordered_items.append((f_obj, data, item_props))
            reviews.extend(revs)
            if from_cache:
                cached_count += 1
            if has_items:
                schema_has_items = True
            if used_model not in models_used:
                models_used.append(used_model)

    for frame, message in errors:
        reviews.append(
            Review(
                ref_id=uuid5(frame.id, "vision-error"),
                reason=message,
                frame_ref=frame.frame_ref,
            )
        )

    quota_hit = bool(exhausted_msg)
    succeeded = len(ordered_proposals)
    failed = len(selected) - succeeded
    used_fallbacks = [m for m in models_used if m != model_name]
    used_fb_model = (
        used_fallbacks[-1]
        if used_fallbacks
        else (fallback_chain[0] if (fallback_used and fallback_chain) else None)
    )
    if cache_only and succeeded == 0:
        return VisionSweepResult(
            mode="fallback",
            model=model_name,
            frames_total=total_frames,
            frames_selected=len(selected),
            frames_succeeded=0,
            frames_cached=0,
            frames_failed=0,
            quota_limited=False,
            fallback_reason=None,
            processing_ms=round((perf_counter() - started) * 1000, 2),
        )
    if succeeded == 0:
        fallback_msg = (
            errors[0][1]
            if errors
            else "Gemini Vision produced no processed frames; using local detector and OCR fallback."
        )
        return VisionSweepResult(
            mode="fallback",
            model=model_name,
            frames_total=total_frames,
            frames_selected=len(selected),
            frames_succeeded=0,
            frames_cached=cached_count,
            frames_failed=failed,
            quota_limited=quota_hit,
            fallback_model_used=used_fb_model,
            models_used=models_used,
            fallback_reason=fallback_msg,
            reviews=reviews,
            processing_ms=round((perf_counter() - started) * 1000, 2),
        )

    mode: Literal["vision", "partial_vision"] = (
        "partial_vision"
        if failed > 0 or (quota_hit and not used_fb_model)
        else "vision"
    )
    summary_warning: str | None = None
    primary_cause = (
        exhausted_msg.get(model_name)
        or unavailable_reason.get(model_name)
        or "quota or request failures"
    )
    tried_fallbacks = used_fallbacks or ([used_fb_model] if used_fb_model else [])
    if failed > 0:
        summary_warning = f"Processed {succeeded}/{len(selected)} representative frames; {failed} failed or skipped."
        if tried_fallbacks:
            summary_warning += (
                f" Primary model {model_name} failed ({primary_cause}); "
                f"fallback model(s) {', '.join(tried_fallbacks)} also failed or stopped."
            )
    elif used_fallbacks:
        fb_label = ", ".join(used_fallbacks)
        summary_warning = (
            f"Primary Gemini Vision model {model_name} failed ({primary_cause}); "
            f"transitioned cleanly to fallback model {fb_label} "
            f"({succeeded}/{len(selected)} representative frames processed)."
        )
    return VisionSweepResult(
        mode=mode,
        model=model_name,
        frames_total=total_frames,
        frames_selected=len(selected),
        frames_succeeded=succeeded,
        frames_cached=cached_count,
        frames_failed=failed,
        quota_limited=quota_hit,
        fallback_model_used=used_fb_model,
        models_used=models_used,
        fallback_reason=summary_warning,
        frame_proposals=ordered_proposals,
        item_proposals=ordered_items,
        schema_has_items=schema_has_items,
        reviews=reviews,
        processing_ms=round((perf_counter() - started) * 1000, 2),
    )


def schedule_capture_prewarm(
    store: Storage, sweep_id: UUID, frame_id: UUID, analysis: dict
) -> bool:
    """Optionally pre-warm vision_cache during capture without blocking HTTP or Live voice."""
    if not vision_prewarm_enabled() or not vision_enabled():
        return False
    model_name = vision_model()
    if "flash-lite" not in model_name.casefold():
        return False
    quality = analysis.get("quality") or {}
    if quality.get("blurred") or not (analysis.get("books") or []):
        return False
    now = monotonic()
    with _PREWARM_LOCK:
        last_at, count = _PREWARM_SWEEPS.get(sweep_id, (0.0, 0))
        if count >= _PREWARM_MAX_PER_SWEEP:
            return False
        if count > 0 and (now - last_at) < _PREWARM_INTERVAL_S:
            return False
        if len(_PREWARM_SWEEPS) >= 64:
            _PREWARM_SWEEPS.clear()
        _PREWARM_SWEEPS[sweep_id] = (now, count + 1)

    with store.connection() as db:
        row = db.execute(
            "SELECT id, frame_ref, captured_at, media_type, width_px, height_px, sha256 "
            "FROM frames WHERE sweep_id = ? AND id = ?",
            (str(sweep_id), str(frame_id)),
        ).fetchone()
    if row is None:
        return False
    frame = Frame(**dict(row))
    ckey = cache_key(frame.sha256, model_name)
    with _CACHE_LOCK:
        if store.cached_vision(ckey) is not None:
            return False
    data = store.evidence_bytes(sweep_id, frame)
    key_secret = api_key()
    req_timeout = vision_request_timeout_s()
    rpm = vision_rpm_for_model(model_name)

    def _run_prewarm() -> None:
        try:
            with _PREWARM_LOCK:
                entry = _PREWARM_LIMITERS.get(model_name)
                if entry is None or entry[0] != rpm:
                    limiter = RateLimiter(rpm)
                    _PREWARM_LIMITERS[model_name] = (rpm, limiter)
                else:
                    limiter = entry[1]
            req_start = perf_counter()
            deadline = monotonic() + req_timeout + 15.0
            if not limiter.acquire(deadline):
                return
            raw_json, usage = generate_frame_vision_json(
                data,
                model=model_name,
                api_key=key_secret,
                timeout_s=min(req_timeout, max(8.0, deadline - monotonic())),
            )
            latency_ms = round((perf_counter() - req_start) * 1000, 2)
            validate_frame_inventory(raw_json, frame, data, model_name, latency_ms)
            payload = {
                "raw_json": raw_json,
                "usage": usage,
                "latency_ms": latency_ms,
            }
            with _CACHE_LOCK:
                store.save_vision_cache(
                    ckey, frame.sha256, model_name, PROMPT_VERSION, payload
                )
        except Exception as exc:  # noqa: BLE001 - best-effort prewarm never breaks live capture
            _LOG.debug("Background vision prewarm skipped (%s: %s)", model_name, exc)
        finally:
            with _PREWARM_LOCK:
                _PREWARM_FUTURES.pop(ckey, None)

    with _PREWARM_LOCK:
        global _PREWARM_EXECUTOR
        if ckey in _PREWARM_FUTURES:
            return False
        if _PREWARM_EXECUTOR is None:
            _PREWARM_EXECUTOR = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="vision-prewarm"
            )
        _PREWARM_FUTURES[ckey] = _PREWARM_EXECUTOR.submit(_run_prewarm)
    return True
