import hashlib
import os
from datetime import UTC
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryFile
from time import perf_counter
from typing import Annotated, Literal
from uuid import UUID, uuid4
from zipfile import ZipFile

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import AwareDatetime
from starlette.background import BackgroundTask

from .detection import FrameAnalysis
from .item_pricing import confirm_item_value, price_sweep_items
from .items import detect_sweep_items, record_artwork
from .measurement import measure_spine, measure_wall
from .models import (
    ArtworkObservation,
    BookObservation,
    CaptureEnd,
    Frame,
    Identification,
    Item,
    ItemDetection,
    ItemValuationEvidence,
    Packet,
    Reconciliation,
    Room,
    RoomGeometryConfirmation,
    ShelvingMeasurement,
    ShelvingSelection,
    SpineMeasurement,
    SpineMeasurementInput,
    SweepInput,
    Valuation,
    WallMeasurement,
    WallMeasurementInput,
    WallSlot,
)
from .ocr import identify_spines
from .packet import final_summary, report_html
from .pricing import price_sweep
from .reconciliation import live_excluded_boxes, reconcile_sweep
from .shelving import measure_shelving
from .storage import Storage
from .vision import check_vision_readiness, schedule_capture_prewarm
from .voice import summary_voice_connection, voice_connection

MAX_FRAME_BYTES = 32 * 1024 * 1024
FORMATS = {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png")}


def create_app(data_dir: Path | None = None) -> FastAPI:
    store = Storage(data_dir or Path(os.environ.get("LIBRARY_CLAIM_DATA") or "data"))
    app = FastAPI(title="Library Claim Agent")
    base = "/api/sweeps/{sweep_id}"
    analysis = FrameAnalysis(store)

    @app.get("/api/vision/readiness")
    def vision_readiness(refresh: bool = False) -> dict:
        return check_vision_readiness(refresh=refresh)

    @app.post(base + "/analysis/{frame_id}")
    def analyze_frame(sweep_id: UUID, frame_id: UUID) -> dict:
        result = analysis.analyze(sweep_id, frame_id)
        schedule_capture_prewarm(store, sweep_id, frame_id, result)
        return {
            **result,
            "excluded_books": live_excluded_boxes(store, sweep_id, result),
        }

    @app.post(base + "/reconcile")
    def reconcile(sweep_id: UUID) -> Reconciliation:
        return reconcile_sweep(store, sweep_id)

    @app.post(base + "/identify")
    def identify(sweep_id: UUID) -> Identification:
        return identify_spines(store, sweep_id)

    @app.post(base + "/price")
    def price(sweep_id: UUID) -> Valuation:
        return price_sweep(store, sweep_id)

    @app.post(base + "/detect-items")
    def detect_items(sweep_id: UUID) -> ItemDetection:
        return detect_sweep_items(store, analysis, sweep_id)

    @app.post(base + "/price-items")
    def price_items(sweep_id: UUID) -> ItemDetection:
        return price_sweep_items(store, sweep_id)

    @app.post(base + "/items/{item_id}/value")
    def value_item(
        sweep_id: UUID, item_id: UUID, evidence: ItemValuationEvidence
    ) -> Item:
        return confirm_item_value(store, sweep_id, item_id, evidence)

    @app.post(base + "/items/artwork")
    def add_artwork(sweep_id: UUID, observation: ArtworkObservation) -> Item:
        return record_artwork(store, sweep_id, observation)

    assets = Path(__file__).with_name("static")
    app.mount("/static", StaticFiles(directory=assets), name="static")

    @app.middleware("http")
    async def no_store_ui_assets(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if (
            path == "/"
            or path.startswith("/static/")
            or path.endswith(("/measure", "/shelving"))
        ):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/", include_in_schema=False)
    def screen() -> FileResponse:
        return FileResponse(assets / "index.html")

    @app.get(base + "/measure", include_in_schema=False)
    def measurement_screen(sweep_id: UUID) -> FileResponse:
        return FileResponse(assets / "measure.html")

    @app.post(base + "/wall-measurement")
    def save_wall(
        sweep_id: UUID,
        selection: WallMeasurementInput,
        slot: Literal["first", "second"] = "first",
    ) -> WallMeasurement:
        packet = store.packet(sweep_id)
        frame = next(
            (frame for frame in packet.frames if frame.id == selection.frame_id), None
        )
        if frame is None:
            raise HTTPException(404, "Frame not found in this sweep.")
        started = perf_counter()
        result = measure_wall(frame, store.evidence_bytes(sweep_id, frame), selection)
        result.processing_ms = round((perf_counter() - started) * 1000, 2)
        store.save_wall_measurement(sweep_id, result, slot)
        return result

    @app.post(base + "/room-confirmation")
    def confirm_room(sweep_id: UUID, confirmation: RoomGeometryConfirmation) -> Room:
        store.save_room_confirmation(sweep_id, confirmation)
        return store.packet(sweep_id).room

    @app.get(base + "/shelving", include_in_schema=False)
    def shelving_screen(sweep_id: UUID) -> FileResponse:
        return FileResponse(assets / "shelving.html")

    @app.post(base + "/shelving")
    def save_shelving(
        sweep_id: UUID, selection: ShelvingSelection, slot: WallSlot = "first"
    ) -> ShelvingMeasurement:
        packet = store.packet(sweep_id)
        frame = next(
            (frame for frame in packet.frames if frame.id == selection.frame_id), None
        )
        if frame is None:
            raise HTTPException(404, "Frame not found in this sweep.")
        store.evidence_bytes(sweep_id, frame)
        wall = (
            packet.room.wall_measurement
            if slot == "first"
            else packet.room.adjacent_wall_measurement
        )
        result = measure_shelving(frame, slot, selection, wall)
        store.save_shelving(sweep_id, result)
        return result

    @app.post(base + "/books/{book_id}/spine-measurement")
    def save_measurement(
        sweep_id: UUID, book_id: UUID, selection: SpineMeasurementInput
    ) -> SpineMeasurement:
        packet = store.packet(sweep_id)
        book = next((book for book in packet.books if book.id == book_id), None)
        if book is None:
            raise HTTPException(404, "Book not found in this sweep.")
        frame = next(
            (frame for frame in packet.frames if frame.id == selection.frame_id), None
        )
        if frame is None:
            raise HTTPException(404, "Frame not found in this sweep.")
        if frame.frame_ref != book.frame_ref and not any(
            observation.frame_ref == frame.frame_ref
            for observation in book.observations
        ):
            raise HTTPException(409, "Choose a saved frame linked to this book.")
        started = perf_counter()
        result = measure_spine(frame, store.evidence_bytes(sweep_id, frame), selection)
        result.processing_ms = round((perf_counter() - started) * 1000, 2)
        store.save_spine_measurement(sweep_id, book_id, result)
        return result

    @app.post(base + "/complete")
    def complete(sweep_id: UUID, end: CaptureEnd) -> CaptureEnd:
        return store.complete_capture(sweep_id, end)

    @app.websocket(base + "/voice")
    async def voice(socket: WebSocket, sweep_id: UUID) -> None:
        await voice_connection(socket, store, sweep_id)

    @app.websocket(base + "/summary-voice")
    async def summary_voice(socket: WebSocket, sweep_id: UUID) -> None:
        await summary_voice_connection(socket, store, sweep_id)

    @app.post("/api/sweeps")
    def create_sweep(sweep: SweepInput) -> SweepInput:
        return store.create_sweep(sweep)

    @app.post(base + "/frames")
    def submit_frame(
        sweep_id: UUID,
        image: UploadFile,
        captured_at: Annotated[AwareDatetime, Form()],
        frame_id: Annotated[UUID | None, Form()] = None,
    ) -> Frame:
        data = image.file.read(MAX_FRAME_BYTES + 1)
        if len(data) > MAX_FRAME_BYTES:
            raise HTTPException(413, "Frame exceeds the 32 MiB limit.")
        try:
            with Image.open(BytesIO(data), formats=("JPEG", "PNG")) as source:
                width, height = source.size
                if width * height > 64_000_000:
                    raise HTTPException(413, "Frame exceeds the 64 megapixel limit.")
                extension, media_type = FORMATS[str(source.format)]
                source.verify()
            with Image.open(BytesIO(data)) as decoded:
                decoded.load()
        except Image.DecompressionBombError as exc:
            raise HTTPException(413, "Frame exceeds the image size limit.") from exc
        except (OSError, SyntaxError, ValueError) as exc:
            raise HTTPException(
                422, "An intact JPEG or PNG image is required."
            ) from exc

        identifier = frame_id or uuid4()
        frame = Frame(
            id=identifier,
            frame_ref=f"frames/{identifier}.{extension}",
            captured_at=captured_at.astimezone(UTC),
            media_type=media_type,
            width_px=width,
            height_px=height,
            sha256=hashlib.sha256(data).hexdigest(),
        )
        return store.save_frame(sweep_id, frame, data)

    @app.get(base + "/frames/{filename}")
    def get_frame(sweep_id: UUID, filename: str) -> Response:
        with store.connection() as db:
            frame = store.find_frame(db, sweep_id, f"frames/{filename}")
        return Response(
            store.evidence_bytes(sweep_id, frame), media_type=frame.media_type
        )

    @app.post(base + "/books")
    def observe_book(sweep_id: UUID, observation: BookObservation) -> BookObservation:
        return store.add_book(sweep_id, observation)

    @app.get(base + "/status")
    def status(sweep_id: UUID) -> dict[str, int]:
        packet = store.packet(sweep_id)
        return {
            "frame_count": len(packet.frames),
            "book_count": packet.totals.book_count,
        }

    @app.get(base + "/packet")
    def get_packet(sweep_id: UUID) -> Packet:
        packet = store.packet(sweep_id)
        for frame in packet.frames:
            store.evidence_bytes(sweep_id, frame)
        return packet

    @app.get(base + "/summary")
    def get_summary(sweep_id: UUID) -> dict[str, str]:
        packet = store.packet(sweep_id)
        for frame in packet.frames:
            store.evidence_bytes(sweep_id, frame)
        return {"summary": final_summary(packet)}

    @app.get(base + "/export")
    def export(sweep_id: UUID) -> StreamingResponse:
        packet = store.packet(sweep_id)
        packet_json = packet.model_dump_json(indent=2)
        # The response owns this handle until the final chunk has been sent.
        bundle = TemporaryFile()  # noqa: SIM115
        try:
            with ZipFile(bundle, "w") as archive:
                archive.writestr("claim_packet.json", packet_json)
                archive.writestr("report.html", report_html(packet_json))
                for frame in packet.frames:
                    archive.writestr(
                        frame.frame_ref, store.evidence_bytes(sweep_id, frame)
                    )
            bundle.seek(0)
        except BaseException:
            bundle.close()
            raise
        return StreamingResponse(
            iter(lambda: bundle.read(64 * 1024), b""),
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="sweep-{sweep_id}.zip"'
            },
            background=BackgroundTask(bundle.close),
        )

    return app
