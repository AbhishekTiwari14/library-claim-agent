from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StrictBool,
    StringConstraints,
)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SweepInput(Input):
    id: UUID = Field(default_factory=uuid4)
    country: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    device: str | None = None
    data_kind: Literal["real", "fixture"] = "real"


class BookObservation(Input):
    id: UUID = Field(default_factory=uuid4)
    frame_ref: str
    status: Literal["unidentified"]
    review_reason: str = Field(min_length=1)


class Sweep(SweepInput):
    captured_at: AwareDatetime | None
    duration_s: float | None = None


class CaptureEnd(Input):
    ended_at: AwareDatetime
    duration_s: float = Field(ge=0, allow_inf_nan=False)


class Frame(BaseModel):
    id: UUID
    frame_ref: str
    captured_at: AwareDatetime
    media_type: str
    width_px: int
    height_px: int
    sha256: str


class FrameBookBox(BaseModel):
    frame_ref: str
    bbox_xyxy: tuple[int, int, int, int]
    model: str | None = Field(default=None, exclude_if=lambda value: value is None)


class BookExclusion(FrameBookBox):
    id: UUID
    frame_id: UUID
    confirmed_at: AwareDatetime
    method: Literal["spoken_confirmation"] = "spoken_confirmation"


class SpineReading(FrameBookBox):
    read_bbox_xyxy: tuple[int, int, int, int]
    rotation_degrees: Literal[0, 90, 270]
    raw_text: str | None
    engine: Literal["Tesseract", "Gemini Vision", "Gemini Live"] = "Tesseract"
    uncertainty_reason: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    processing_ms: float


PixelPoint = tuple[FiniteFloat, FiniteFloat]


class CalibrationReference(Input):
    width_cm: FiniteFloat
    height_cm: FiniteFloat
    corners_px: list[PixelPoint] = Field(max_length=4)
    same_plane_confirmed: bool = False


class PlanarSelection(Input):
    frame_id: UUID
    reference: CalibrationReference | None = None


class SpineMeasurementInput(PlanarSelection):
    spine_corners_px: list[PixelPoint] = Field(default_factory=list, max_length=4)


class MeasuredEdge(BaseModel):
    endpoints_px: tuple[PixelPoint, PixelPoint]
    length_cm: float


class SpineMeasurement(SpineMeasurementInput):
    frame_ref: str
    method: Literal["manual_planar_homography"] = "manual_planar_homography"
    confidence: Literal["medium"] | None = None
    height_edges: list[MeasuredEdge] = Field(default_factory=list)
    thickness_edges: list[MeasuredEdge] = Field(default_factory=list)
    height_cm: float | None = None
    thickness_cm: float | None = None
    review_reason: str | None = None
    processing_ms: float | None = None


class WallMeasurementInput(PlanarSelection):
    wall_corners_px: list[PixelPoint] = Field(default_factory=list, max_length=4)


class WallMeasurement(WallMeasurementInput):
    frame_ref: str
    method: Literal["manual_planar_homography"] = "manual_planar_homography"
    confidence: Literal["low"] | None = None
    width_edges: list[MeasuredEdge] = Field(default_factory=list)
    height_edges: list[MeasuredEdge] = Field(default_factory=list)
    width_m: float | None = None
    height_m: float | None = None
    area_m2: float | None = None
    review_reason: str | None = None
    processing_ms: float | None = None


class RoomGeometryConfirmation(Input):
    rectangular_room: StrictBool
    adjacent_walls: StrictBool


WallSlot = Literal["first", "second"]


class ShelfSpan(Input):
    id: UUID
    endpoints_px: tuple[PixelPoint, PixelPoint]


class ShelvingSelection(Input):
    frame_id: UUID
    same_plane_confirmed: StrictBool = False
    shelves: list[ShelfSpan] = Field(default_factory=list, max_length=250)
    footprints: list[tuple[PixelPoint, PixelPoint]] = Field(
        default_factory=list, max_length=100
    )


class MeasuredShelf(ShelfSpan):
    length_m: float | None = None
    duplicate_of: UUID | None = None


class ShelvingMeasurement(ShelvingSelection):
    slot: WallSlot
    frame_ref: str
    reference: CalibrationReference | None = None
    wall_corners_px: list[PixelPoint] = Field(default_factory=list)
    method: Literal["wall_plane_homography"] = "wall_plane_homography"
    confidence: Literal["low"] | None = None
    measured_shelves: list[MeasuredShelf] = Field(default_factory=list)
    shelf_run_m: float | None = None
    covered_area_m2: float | None = None
    shelf_review_reason: str | None = None
    coverage_review_reason: str | None = None


class Room(BaseModel):
    length_m: float | None = None
    width_m: float | None = None
    height_m: float | None = None
    floor_area_m2: float | None = None
    wall_area_m2: float | None = None
    shelved_wall_area_m2: float | None = None
    scale_method: str | None = None
    confidence: float | Literal["low"] | None = None
    floor_area_ft2: float | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    wall_area_ft2: float | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    wall_measurement: WallMeasurement | None = Field(
        default=None, exclude_if=lambda measurement: measurement is None
    )
    adjacent_wall_measurement: WallMeasurement | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    shelving_measurements: list[ShelvingMeasurement] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    geometry_confirmation: RoomGeometryConfirmation | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    geometry_review_reason: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    ceiling_height_tolerance_m: float | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class PriceSource(BaseModel):
    currency: str | None = None
    source: str | None = None
    url: str | None = None
    retrieved_at: AwareDatetime | None = None
    converted: bool | None = None
    condition_assumed: str | None = None


class Price(PriceSource):
    amount: float | None = None
    market: str | None = None
    seller: str | None = None
    condition: str | None = None
    match_basis: str | None = None
    listing_title: str | None = None
    listing_format: str | None = None
    listing_isbn: str | None = None


class PriceRange(PriceSource):
    low: float | None = None
    high: float | None = None
    offers: list[Price] = Field(default_factory=list)


class ItemValuationEvidence(Input):
    profile: Literal["plain white ceramic mug"]
    ikea_article_number: (
        Annotated[
            str,
            StringConstraints(pattern=r"^(?:[0-9]{8}|[0-9]{3}\.[0-9]{3}\.[0-9]{2})$"),
        ]
        | None
    ) = None


class Book(BaseModel):
    id: UUID
    shelf: str | None = None
    position: int | None = None
    frame_ref: str
    status: Literal["identified", "unidentified", "needs_appraisal"]
    title: str | None = None
    author: str | None = None
    publisher: str | None = None
    edition: str | None = None
    isbn: str | None = None
    spine_height_cm: float | None = None
    spine_thickness_cm: float | None = None
    id_confidence: float | None = None
    replacement_cost: Price = Field(default_factory=Price)
    used_value: Price = Field(default_factory=Price)
    observations: list[FrameBookBox] = Field(
        default_factory=list, exclude_if=lambda observations: not observations
    )
    spine_reading: SpineReading | None = Field(
        default=None, exclude_if=lambda reading: reading is None
    )
    spine_measurement: SpineMeasurement | None = Field(
        default=None, exclude_if=lambda measurement: measurement is None
    )
    duplicate_review_excluded: bool = Field(
        default=False, exclude_if=lambda flag: not flag
    )


class Dimensions(BaseModel):
    w: float | None = None
    h: float | None = None
    d: float | None = None


class Item(BaseModel):
    id: UUID
    category: str | None = None
    description: str | None = None
    material: str | None = None
    brand_model: str | None = None
    frame_ref: str
    dimensions_cm: Dimensions = Field(default_factory=Dimensions)
    status: Literal["priced", "range", "needs_appraisal"] | None = None
    replacement_cost: PriceRange = Field(default_factory=PriceRange)
    confidence: float | None = None
    bbox_xyxy: tuple[int, int, int, int] | None = None
    category_source: Literal["YOLOv10n COCO", "Gemini Vision", "user"] | None = None
    model: str | None = Field(default=None, exclude_if=lambda value: value is None)
    condition_note: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    verbatim_text: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    uncertainty_reason: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    print_confirmed: bool | None = None
    valuation_evidence: ItemValuationEvidence | None = None
    valuation_review: str | None = None
    observations: list[FrameBookBox] = Field(default_factory=list)


ART_CATEGORIES = {"artwork", "portrait"}


class ArtworkObservation(Input):
    frame_ref: str
    bbox_xyxy: tuple[int, int, int, int]
    category: Literal["artwork", "portrait"]
    print_confirmed: StrictBool | None = None


class Totals(BaseModel):
    book_count: int
    books_identified: int
    books_unidentified: int
    duplicate_candidates_excluded: int = Field(
        default=0, exclude_if=lambda value: value == 0
    )
    shelf_run_m: float | None = None
    books_replacement_cost: float
    books_used_value: float
    items_replacement_cost_low: float
    items_replacement_cost_high: float
    excluded_from_totals: int


class Review(BaseModel):
    ref_id: UUID
    reason: str
    evidence: FrameBookBox | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    frame_ref: str | None = Field(default=None, exclude_if=lambda value: value is None)


class ItemDetection(BaseModel):
    items: list[Item]
    processing_ms: float
    review_queue: list[Review] = Field(default_factory=list)


class Reconciliation(BaseModel):
    books: list[Book]
    review_queue: list[Review]


class Identification(Reconciliation):
    processing_ms: float


class Valuation(Reconciliation):
    processing_ms: float


class LiveObservation(BaseModel):
    id: UUID
    frame_id: UUID
    frame_ref: str
    observed_at: AwareDatetime
    model: str
    title: str | None = None
    author: str | None = None
    verbatim_text: str | None = None
    bbox_xyxy: tuple[int, int, int, int] | None = None
    uncertainty: str | None = None


class Packet(BaseModel):
    sweep: Sweep
    room: Room
    books: list[Book]
    items: list[Item]
    totals: Totals
    review_queue: list[Review]
    frames: list[Frame]
    book_exclusions: list[BookExclusion] = Field(
        default_factory=list, exclude_if=lambda exclusions: not exclusions
    )
    live_observations: list[LiveObservation] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
