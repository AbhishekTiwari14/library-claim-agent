import hashlib
import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid5

from fastapi import HTTPException

from .measurement import NO_REFERENCE
from .models import (
    Book,
    BookExclusion,
    BookObservation,
    CaptureEnd,
    Frame,
    FrameBookBox,
    Identification,
    Item,
    ItemDetection,
    LiveObservation,
    Packet,
    Reconciliation,
    Review,
    RoomGeometryConfirmation,
    ShelvingMeasurement,
    SpineMeasurement,
    Sweep,
    SweepInput,
    Valuation,
    WallMeasurement,
)
from .packet import calculate_totals, item_bounds
from .room_geometry import estimate_room
from .shelving import current_shelving, shelving_totals


class Storage:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sweeps (
                    id TEXT PRIMARY KEY, country TEXT NOT NULL, currency TEXT NOT NULL,
                    device TEXT, data_kind TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS frames (
                    id TEXT PRIMARY KEY, sweep_id TEXT NOT NULL REFERENCES sweeps(id),
                    frame_ref TEXT NOT NULL, captured_at TEXT NOT NULL, media_type TEXT NOT NULL,
                    width_px INTEGER NOT NULL, height_px INTEGER NOT NULL, sha256 TEXT NOT NULL,
                    UNIQUE(sweep_id, frame_ref)
                );
                CREATE TABLE IF NOT EXISTS books (
                    id TEXT PRIMARY KEY, sweep_id TEXT NOT NULL, frame_ref TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status = 'unidentified'), review_reason TEXT NOT NULL,
                    FOREIGN KEY(sweep_id, frame_ref) REFERENCES frames(sweep_id, frame_ref)
                );
                CREATE TABLE IF NOT EXISTS frame_analysis (
                    frame_id TEXT PRIMARY KEY REFERENCES frames(id), result TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS book_exclusions (
                    id TEXT PRIMARY KEY, sweep_id TEXT NOT NULL, frame_ref TEXT NOT NULL, result TEXT NOT NULL,
                    FOREIGN KEY(sweep_id, frame_ref) REFERENCES frames(sweep_id, frame_ref)
                );
                CREATE TABLE IF NOT EXISTS capture_ends (
                    sweep_id TEXT PRIMARY KEY REFERENCES sweeps(id),
                    ended_at TEXT NOT NULL, duration_s REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reconciliations (
                    sweep_id TEXT PRIMARY KEY REFERENCES sweeps(id), result TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS identifications (
                    sweep_id TEXT PRIMARY KEY REFERENCES reconciliations(sweep_id), result TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS valuations (
                    sweep_id TEXT PRIMARY KEY REFERENCES identifications(sweep_id), result TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS spine_measurements (
                    sweep_id TEXT NOT NULL REFERENCES sweeps(id), book_id TEXT NOT NULL,
                    result TEXT NOT NULL, PRIMARY KEY (sweep_id, book_id)
                );
                CREATE TABLE IF NOT EXISTS wall_measurements (
                    sweep_id TEXT PRIMARY KEY REFERENCES sweeps(id), result TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS room_geometry (
                    sweep_id TEXT PRIMARY KEY REFERENCES sweeps(id),
                    first_wall TEXT, second_wall TEXT, confirmation TEXT
                );
                CREATE TABLE IF NOT EXISTS shelving_measurements (
                    sweep_id TEXT NOT NULL REFERENCES sweeps(id), slot TEXT NOT NULL, result TEXT NOT NULL,
                    PRIMARY KEY (sweep_id, slot)
                );
                INSERT OR IGNORE INTO room_geometry (sweep_id, first_wall)
                    SELECT sweep_id, result FROM wall_measurements;
                CREATE TABLE IF NOT EXISTS items (
                    id TEXT PRIMARY KEY, sweep_id TEXT NOT NULL, frame_ref TEXT NOT NULL,
                    result TEXT NOT NULL,
                    FOREIGN KEY(sweep_id, frame_ref) REFERENCES frames(sweep_id, frame_ref)
                );
                CREATE TABLE IF NOT EXISTS item_tracking (
                    sweep_id TEXT PRIMARY KEY REFERENCES sweeps(id), reviews TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS vision_cache (
                    cache_key TEXT PRIMARY KEY,
                    frame_sha256 TEXT NOT NULL,
                    model TEXT NOT NULL,
                    prompt_version TEXT NOT NULL,
                    result TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offer_cache (
                    cache_key TEXT PRIMARY KEY,
                    seller TEXT NOT NULL,
                    market TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    condition TEXT NOT NULL,
                    query TEXT NOT NULL,
                    retrieved_at TEXT NOT NULL,
                    result TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS live_observations (
                    id TEXT PRIMARY KEY,
                    sweep_id TEXT NOT NULL REFERENCES sweeps(id),
                    frame_id TEXT NOT NULL REFERENCES frames(id),
                    frame_ref TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    model TEXT NOT NULL,
                    title TEXT,
                    author TEXT,
                    verbatim_text TEXT,
                    bbox_xyxy TEXT,
                    uncertainty TEXT
                );
            """)

    @contextmanager
    def connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.root / "claims.sqlite3")) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    @staticmethod
    def sweep_row(db: sqlite3.Connection, sweep_id: UUID) -> sqlite3.Row:
        row = db.execute(
            "SELECT * FROM sweeps WHERE id = ?", (str(sweep_id),)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Sweep not found.")
        return row

    def create_sweep(self, sweep: SweepInput) -> SweepInput:
        with self.connection(write=True) as db:
            row = db.execute(
                "SELECT * FROM sweeps WHERE id = ?", (str(sweep.id),)
            ).fetchone()
            if row is None:
                db.execute(
                    "INSERT INTO sweeps (id, country, currency, device, data_kind) "
                    "VALUES (:id, :country, :currency, :device, :data_kind)",
                    sweep.model_dump(mode="json"),
                )
            elif SweepInput.model_validate(dict(row)) != sweep:
                raise HTTPException(409, "Sweep ID already has different metadata.")
        return sweep

    def save_frame(self, sweep_id: UUID, frame: Frame, data: bytes) -> Frame:
        with self.connection(write=True) as db:
            self.sweep_row(db, sweep_id)
            existing = db.execute(
                "SELECT * FROM frames WHERE id = ?", (str(frame.id),)
            ).fetchone()
            if existing is not None:
                if (
                    existing["sweep_id"] != str(sweep_id)
                    or Frame(**dict(existing)) != frame
                ):
                    raise HTTPException(
                        409, "Frame ID already refers to different evidence."
                    )
                self.evidence_bytes(sweep_id, frame)
                return frame
            self.require_open(db, sweep_id)
            db.execute(
                "INSERT INTO frames (id, sweep_id, frame_ref, captured_at, media_type, width_px, height_px, sha256) "
                "VALUES (:id, :sweep_id, :frame_ref, :captured_at, :media_type, :width_px, :height_px, :sha256)",
                {
                    **frame.model_dump(mode="json"),
                    "sweep_id": str(sweep_id),
                    "captured_at": frame.captured_at.isoformat(timespec="microseconds"),
                },
            )
            # Readers can see this immutable file only after the metadata transaction commits.
            path = self.root / str(sweep_id) / frame.frame_ref
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("wb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
        return frame

    @staticmethod
    def require_open(db: sqlite3.Connection, sweep_id: UUID) -> None:
        if db.execute(
            "SELECT 1 FROM capture_ends WHERE sweep_id = ?", (str(sweep_id),)
        ).fetchone():
            raise HTTPException(409, "Capture has ended for this sweep.")

    def complete_capture(self, sweep_id: UUID, end: CaptureEnd) -> CaptureEnd:
        with self.connection(write=True) as db:
            self.sweep_row(db, sweep_id)
            db.execute(
                "INSERT INTO capture_ends VALUES (?, ?, ?) ON CONFLICT(sweep_id) DO NOTHING",
                (str(sweep_id), end.ended_at.isoformat(), end.duration_s),
            )
            row = db.execute(
                "SELECT ended_at, duration_s FROM capture_ends WHERE sweep_id = ?",
                (str(sweep_id),),
            ).fetchone()
        return CaptureEnd(**dict(row))

    @staticmethod
    def find_frame(db: sqlite3.Connection, sweep_id: UUID, frame_ref: str) -> Frame:
        row = db.execute(
            "SELECT * FROM frames WHERE sweep_id = ? AND frame_ref = ?",
            (str(sweep_id), frame_ref),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Frame not found in this sweep.")
        return Frame(**dict(row))

    @staticmethod
    def find_frame_by_id(
        db: sqlite3.Connection, sweep_id: UUID, frame_id: UUID
    ) -> Frame | None:
        row = db.execute(
            "SELECT * FROM frames WHERE sweep_id = ? AND id = ?",
            (str(sweep_id), str(frame_id)),
        ).fetchone()
        return Frame(**dict(row)) if row is not None else None

    @staticmethod
    def _live_observation_from_row(row: sqlite3.Row) -> LiveObservation:
        bbox = json.loads(row["bbox_xyxy"]) if row["bbox_xyxy"] else None
        return LiveObservation(
            id=UUID(row["id"]),
            frame_id=UUID(row["frame_id"]),
            frame_ref=row["frame_ref"],
            observed_at=datetime.fromisoformat(row["observed_at"]),
            model=row["model"],
            title=row["title"],
            author=row["author"],
            verbatim_text=row["verbatim_text"],
            bbox_xyxy=tuple(bbox) if bbox else None,
            uncertainty=row["uncertainty"],
        )

    @staticmethod
    def live_observations(
        db: sqlite3.Connection, sweep_id: UUID
    ) -> list[LiveObservation]:
        rows = db.execute(
            "SELECT * FROM live_observations WHERE sweep_id = ? ORDER BY observed_at, rowid",
            (str(sweep_id),),
        ).fetchall()
        return [Storage._live_observation_from_row(row) for row in rows]

    def save_live_observation(
        self,
        sweep_id: UUID,
        frame_id: UUID,
        *,
        model: str,
        title: str | None = None,
        author: str | None = None,
        verbatim_text: str | None = None,
        bbox_xyxy: tuple[int, int, int, int] | None = None,
        uncertainty: str | None = None,
    ) -> LiveObservation | None:
        with self.connection(write=True) as db:
            self.sweep_row(db, sweep_id)
            if db.execute(
                "SELECT 1 FROM capture_ends WHERE sweep_id = ?", (str(sweep_id),)
            ).fetchone():
                return None
            frame = self.find_frame_by_id(db, sweep_id, frame_id)
            if frame is None:
                return None
            clean_title = (title or "").strip() or None
            clean_author = (author or "").strip() or None
            clean_verbatim = (verbatim_text or "").strip() or None
            clean_uncertainty = (uncertainty or "").strip() or None
            if not clean_title and not clean_verbatim:
                return None
            norm_key = "|".join(
                (
                    (clean_title or "").casefold(),
                    (clean_verbatim or "").casefold(),
                    json.dumps(list(bbox_xyxy)) if bbox_xyxy else "",
                )
            )
            obs_id = uuid5(frame_id, f"live-observation:{norm_key}")
            now = datetime.now(UTC)
            obs = LiveObservation(
                id=obs_id,
                frame_id=frame.id,
                frame_ref=frame.frame_ref,
                observed_at=now,
                model=model,
                title=clean_title,
                author=clean_author,
                verbatim_text=clean_verbatim,
                bbox_xyxy=bbox_xyxy,
                uncertainty=clean_uncertainty,
            )
            db.execute(
                "INSERT INTO live_observations "
                "(id, sweep_id, frame_id, frame_ref, observed_at, model, title, author, verbatim_text, bbox_xyxy, uncertainty) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "author=COALESCE(live_observations.author, excluded.author), "
                "bbox_xyxy=COALESCE(live_observations.bbox_xyxy, excluded.bbox_xyxy), "
                "verbatim_text=COALESCE(live_observations.verbatim_text, excluded.verbatim_text), "
                "uncertainty=COALESCE(excluded.uncertainty, live_observations.uncertainty)",
                (
                    str(obs.id),
                    str(sweep_id),
                    str(obs.frame_id),
                    obs.frame_ref,
                    obs.observed_at.isoformat(timespec="microseconds"),
                    obs.model,
                    obs.title,
                    obs.author,
                    obs.verbatim_text,
                    json.dumps(list(obs.bbox_xyxy)) if obs.bbox_xyxy else None,
                    obs.uncertainty,
                ),
            )
            row = db.execute(
                "SELECT * FROM live_observations WHERE id = ?", (str(obs.id),)
            ).fetchone()
            return self._live_observation_from_row(row) if row is not None else obs

    def evidence_bytes(self, sweep_id: UUID, frame: Frame) -> bytes:
        try:
            data = (self.root / str(sweep_id) / frame.frame_ref).read_bytes()
        except FileNotFoundError as exc:
            raise HTTPException(
                409, f"Saved evidence is missing: {frame.frame_ref}"
            ) from exc
        if hashlib.sha256(data).hexdigest() != frame.sha256:
            raise HTTPException(409, f"Saved evidence has changed: {frame.frame_ref}")
        return data

    def add_book(self, sweep_id: UUID, observation: BookObservation) -> BookObservation:
        with self.connection(write=True) as db:
            frame = self.find_frame(db, sweep_id, observation.frame_ref)
            if self.reconciliation(db, sweep_id) is not None:
                raise HTTPException(409, "This sweep already has reconciled inventory.")
            self.evidence_bytes(sweep_id, frame)
            values = {**observation.model_dump(mode="json"), "sweep_id": str(sweep_id)}
            existing = db.execute(
                "SELECT * FROM books WHERE id = ?", (str(observation.id),)
            ).fetchone()
            if existing is None:
                db.execute(
                    "INSERT INTO books (id, sweep_id, frame_ref, status, review_reason) "
                    "VALUES (:id, :sweep_id, :frame_ref, :status, :review_reason)",
                    values,
                )
            elif dict(existing) != values:
                raise HTTPException(
                    409, "Observation ID already has different content."
                )
        return observation

    @staticmethod
    def reconciliation(db: sqlite3.Connection, sweep_id: UUID) -> Reconciliation | None:
        row = db.execute(
            "SELECT result FROM reconciliations WHERE sweep_id = ?", (str(sweep_id),)
        ).fetchone()
        return Reconciliation.model_validate_json(row["result"]) if row else None

    @staticmethod
    def saved_analysis(
        db: sqlite3.Connection, sweep_id: UUID, frame_id: UUID
    ) -> dict | None:
        row = db.execute(
            "SELECT result FROM frame_analysis JOIN frames ON frame_analysis.frame_id=frames.id "
            "WHERE frames.sweep_id=? AND frames.id=?",
            (str(sweep_id), str(frame_id)),
        ).fetchone()
        return json.loads(row["result"]) if row else None

    @staticmethod
    def exclusions(db: sqlite3.Connection, sweep_id: UUID) -> list[BookExclusion]:
        return [
            BookExclusion.model_validate_json(row["result"])
            for row in db.execute(
                "SELECT result FROM book_exclusions WHERE sweep_id=? ORDER BY rowid",
                (str(sweep_id),),
            )
        ]

    def confirm_book_exclusion(
        self, sweep_id: UUID, frame_id: UUID, evidence: FrameBookBox
    ) -> BookExclusion:
        with self.connection(write=True) as db:
            self.sweep_row(db, sweep_id)
            self.require_open(db, sweep_id)
            analysis = self.saved_analysis(db, sweep_id, frame_id)
            if (
                analysis is None
                or analysis["frame"]["frame_ref"] != evidence.frame_ref
                or not any(
                    tuple(box["bbox_xyxy"]) == evidence.bbox_xyxy
                    for box in analysis["books"]
                )
            ):
                raise HTTPException(
                    409, "The target no longer matches an analyzed book observation."
                )
            key = uuid5(frame_id, f"spoken-exclusion:{evidence.bbox_xyxy}")
            prior = db.execute(
                "SELECT result FROM book_exclusions WHERE id=?", (str(key),)
            ).fetchone()
            if prior:
                return BookExclusion.model_validate_json(prior["result"])
            exclusion = BookExclusion(
                **evidence.model_dump(),
                id=key,
                frame_id=frame_id,
                confirmed_at=datetime.now(UTC),
            )
            db.execute(
                "INSERT INTO book_exclusions VALUES (?, ?, ?, ?)",
                (
                    str(key),
                    str(sweep_id),
                    exclusion.frame_ref,
                    exclusion.model_dump_json(),
                ),
            )
            return exclusion

    def reconciliation_inputs(
        self, sweep_id: UUID
    ) -> Reconciliation | list[tuple[Frame, list[FrameBookBox]]]:
        key = (str(sweep_id),)
        with self.connection() as db:
            self.sweep_row(db, sweep_id)
            existing = self.reconciliation(db, sweep_id)
            if existing is not None:
                return existing
            if not db.execute(
                "SELECT 1 FROM capture_ends WHERE sweep_id = ?", key
            ).fetchone():
                raise HTTPException(409, "End the sweep before reconciling books.")
            rows = db.execute(
                "SELECT frames.*, frame_analysis.result FROM frames "
                "LEFT JOIN frame_analysis ON frames.id = frame_analysis.frame_id "
                "WHERE sweep_id = ? ORDER BY captured_at, frames.id",
                key,
            ).fetchall()
        if any(row["result"] is None for row in rows):
            raise HTTPException(
                409, "Analyze all saved frames before reconciling books."
            )
        return [
            (
                Frame(**dict(row)),
                [
                    FrameBookBox(
                        frame_ref=row["frame_ref"], bbox_xyxy=book["bbox_xyxy"]
                    )
                    for book in json.loads(row["result"])["books"]
                ],
            )
            for row in rows
        ]

    def frame_analyses(self, sweep_id: UUID) -> list[tuple[Frame, dict]]:
        key = (str(sweep_id),)
        with self.connection() as db:
            self.sweep_row(db, sweep_id)
            if not db.execute(
                "SELECT 1 FROM capture_ends WHERE sweep_id = ?", key
            ).fetchone():
                raise HTTPException(409, "End the sweep before reconciling books.")
            rows = db.execute(
                "SELECT frames.*, frame_analysis.result FROM frames "
                "LEFT JOIN frame_analysis ON frames.id = frame_analysis.frame_id "
                "WHERE sweep_id = ? ORDER BY captured_at, frames.id",
                key,
            ).fetchall()
        if any(row["result"] is None for row in rows):
            raise HTTPException(
                409, "Analyze all saved frames before reconciling books."
            )
        return [(Frame(**dict(row)), json.loads(row["result"])) for row in rows]

    def cached_vision(self, cache_key: str) -> dict | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT result FROM vision_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
        return json.loads(row["result"]) if row else None

    def cached_vision_legacy(self, frame_sha256: str, model: str) -> dict | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT result FROM vision_cache "
                "WHERE frame_sha256 = ? AND model = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (frame_sha256, model),
            ).fetchone()
        return json.loads(row["result"]) if row else None

    def save_vision_cache(
        self,
        cache_key: str,
        frame_sha256: str,
        model: str,
        prompt_version: str,
        result: dict,
    ) -> None:
        with self.connection(write=True) as db:
            db.execute(
                "INSERT INTO vision_cache (cache_key, frame_sha256, model, prompt_version, result, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(cache_key) DO UPDATE SET result=excluded.result, created_at=excluded.created_at",
                (
                    cache_key,
                    frame_sha256,
                    model,
                    prompt_version,
                    json.dumps(result),
                    datetime.now(UTC).isoformat(),
                ),
            )

    def cached_offers(
        self,
        cache_key: str,
        *,
        seller: str,
        market: str,
        currency: str,
        condition: str,
        max_age_s: float,
    ) -> list[dict] | None:
        if max_age_s <= 0:
            return None
        with self.connection() as db:
            row = db.execute(
                "SELECT seller, market, currency, condition, retrieved_at, result "
                "FROM offer_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if not row:
            return None
        if (
            row["seller"] != seller
            or row["market"] != market
            or row["currency"] != currency
            or row["condition"] != condition
        ):
            return None
        try:
            retrieved_at = datetime.fromisoformat(row["retrieved_at"])
            payload = json.loads(row["result"])
        except (TypeError, ValueError):
            return None
        if retrieved_at.tzinfo is None or not isinstance(payload, list) or not payload:
            return None
        age_s = (datetime.now(UTC) - retrieved_at).total_seconds()
        if age_s < -60.0 or age_s > max_age_s:
            return None
        return payload

    def save_offer_cache(
        self,
        cache_key: str,
        *,
        seller: str,
        market: str,
        currency: str,
        condition: str,
        query: str,
        offers: list[dict],
        retrieved_at: datetime,
    ) -> None:
        if not offers:
            return
        with self.connection(write=True) as db:
            db.execute(
                "INSERT INTO offer_cache "
                "(cache_key, seller, market, currency, condition, query, retrieved_at, result) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(cache_key) DO UPDATE SET "
                "seller=excluded.seller, market=excluded.market, currency=excluded.currency, "
                "condition=excluded.condition, query=excluded.query, "
                "retrieved_at=excluded.retrieved_at, result=excluded.result",
                (
                    cache_key,
                    seller,
                    market,
                    currency,
                    condition,
                    query,
                    retrieved_at.isoformat(),
                    json.dumps(offers),
                ),
            )

    def publish_reconciliation(
        self, sweep_id: UUID, inventory: Reconciliation
    ) -> Reconciliation:
        key = (str(sweep_id),)
        with self.connection(write=True) as db:
            existing = self.reconciliation(db, sweep_id)
            if existing is not None:
                return existing
            if db.execute("SELECT 1 FROM books WHERE sweep_id = ?", key).fetchone():
                raise HTTPException(
                    409, "This sweep already has manually entered books."
                )
            db.execute(
                "INSERT INTO reconciliations VALUES (?, ?)",
                (*key, inventory.model_dump_json()),
            )
        return inventory

    @staticmethod
    def identification(db: sqlite3.Connection, sweep_id: UUID) -> Identification | None:
        row = db.execute(
            "SELECT result FROM identifications WHERE sweep_id = ?", (str(sweep_id),)
        ).fetchone()
        return Identification.model_validate_json(row["result"]) if row else None

    def save_identification(self, sweep_id: UUID, result: Identification) -> None:
        with self.connection(write=True) as db:
            db.execute(
                "INSERT INTO identifications (sweep_id, result) VALUES (?, ?) "
                "ON CONFLICT(sweep_id) DO UPDATE SET result=excluded.result",
                (str(sweep_id), result.model_dump_json()),
            )
            db.execute("DELETE FROM valuations WHERE sweep_id = ?", (str(sweep_id),))

    @staticmethod
    def valuation(db: sqlite3.Connection, sweep_id: UUID) -> Valuation | None:
        row = db.execute(
            "SELECT result FROM valuations WHERE sweep_id = ?", (str(sweep_id),)
        ).fetchone()
        return Valuation.model_validate_json(row["result"]) if row else None

    def save_valuation(
        self, sweep_id: UUID, identified: Identification, result: Valuation
    ) -> None:
        with self.connection(write=True) as db:
            if self.identification(db, sweep_id) != identified:
                raise HTTPException(409, "Spine readings changed. Retry pricing.")
            db.execute(
                "INSERT INTO valuations (sweep_id, result) VALUES (?, ?) "
                "ON CONFLICT(sweep_id) DO UPDATE SET result=excluded.result",
                (str(sweep_id), result.model_dump_json()),
            )

    def save_spine_measurement(
        self, sweep_id: UUID, book_id: UUID, result: SpineMeasurement
    ) -> None:
        with self.connection(write=True) as db:
            db.execute(
                "INSERT INTO spine_measurements (sweep_id, book_id, result) VALUES (?, ?, ?) "
                "ON CONFLICT(sweep_id, book_id) DO UPDATE SET result=excluded.result",
                (str(sweep_id), str(book_id), result.model_dump_json()),
            )

    def item_detection_frames(self, sweep_id: UUID) -> list[Frame]:
        key = (str(sweep_id),)
        with self.connection() as db:
            self.sweep_row(db, sweep_id)
            if not db.execute(
                "SELECT 1 FROM capture_ends WHERE sweep_id = ?", key
            ).fetchone():
                raise HTTPException(
                    409, "End the sweep before detecting non-book items."
                )
            rows = db.execute(
                "SELECT * FROM frames WHERE sweep_id = ? ORDER BY captured_at, id",
                key,
            ).fetchall()
        return [Frame(**dict(row)) for row in rows]

    def save_wall_measurement(
        self, sweep_id: UUID, result: WallMeasurement, slot: Literal["first", "second"]
    ) -> None:
        # Column names are chosen here, never taken from a request string.
        column = "first_wall" if slot == "first" else "second_wall"
        selection = {"frame_id", "reference", "wall_corners_px"}
        with self.connection(write=True) as db:
            prior = db.execute(
                f"SELECT {column} FROM room_geometry WHERE sweep_id=?", (str(sweep_id),)
            ).fetchone()
            changed = not (prior and prior[column]) or (
                WallMeasurement.model_validate_json(prior[column]).model_dump(
                    include=selection
                )
                != result.model_dump(include=selection)
            )
            db.execute(
                f"INSERT INTO room_geometry (sweep_id, {column}) VALUES (?, ?) "
                f"ON CONFLICT(sweep_id) DO UPDATE SET {column}=excluded.{column}, "
                "confirmation=CASE WHEN ? THEN NULL ELSE confirmation END",
                (str(sweep_id), result.model_dump_json(), changed),
            )

    def save_room_confirmation(
        self, sweep_id: UUID, confirmation: RoomGeometryConfirmation
    ) -> None:
        with self.connection(write=True) as db:
            self.sweep_row(db, sweep_id)
            db.execute(
                "INSERT INTO room_geometry (sweep_id, confirmation) VALUES (?, ?) "
                "ON CONFLICT(sweep_id) DO UPDATE SET confirmation=excluded.confirmation",
                (str(sweep_id), confirmation.model_dump_json()),
            )

    def save_shelving(self, sweep_id: UUID, result: ShelvingMeasurement) -> None:
        with self.connection(write=True) as db:
            db.execute(
                "INSERT INTO shelving_measurements VALUES (?, ?, ?) "
                "ON CONFLICT(sweep_id, slot) DO UPDATE SET result=excluded.result",
                (str(sweep_id), result.slot, result.model_dump_json()),
            )

    @staticmethod
    def items(db: sqlite3.Connection, sweep_id: UUID) -> list[Item]:
        return [
            Item.model_validate_json(row["result"])
            for row in db.execute(
                "SELECT result FROM items WHERE sweep_id = ? ORDER BY rowid",
                (str(sweep_id),),
            )
        ]

    @staticmethod
    def tracking_reviews(db: sqlite3.Connection, sweep_id: UUID) -> list[Review] | None:
        row = db.execute(
            "SELECT reviews FROM item_tracking WHERE sweep_id=?", (str(sweep_id),)
        ).fetchone()
        return (
            [Review.model_validate(review) for review in json.loads(row["reviews"])]
            if row
            else None
        )

    def item_tracking(self, sweep_id: UUID) -> ItemDetection | None:
        with self.connection() as db:
            reviews = self.tracking_reviews(db, sweep_id)
            if reviews is not None:
                return ItemDetection(
                    items=[
                        item
                        for item in self.items(db, sweep_id)
                        if item.category_source in ("YOLOv10n COCO", "Gemini Vision")
                    ],
                    review_queue=reviews,
                    processing_ms=0,
                )
        return None

    @staticmethod
    def upsert_item(db: sqlite3.Connection, sweep_id: UUID, item: Item) -> None:
        db.execute(
            "INSERT INTO items VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET result=excluded.result",
            (str(item.id), str(sweep_id), item.frame_ref, item.model_dump_json()),
        )

    def publish_item_tracking(
        self, sweep_id: UUID, result: ItemDetection
    ) -> ItemDetection:
        with self.connection(write=True) as db:
            if self.tracking_reviews(db, sweep_id) is None:
                existing = {item.id: item for item in self.items(db, sweep_id)}
                for item in result.items:
                    prior = existing.get(item.id)
                    if prior is not None:
                        item = prior.model_copy(
                            update={"observations": item.observations}
                        )
                    self.upsert_item(db, sweep_id, item)
                db.execute(
                    "INSERT INTO item_tracking VALUES (?, ?)",
                    (
                        str(sweep_id),
                        json.dumps(
                            [row.model_dump(mode="json") for row in result.review_queue]
                        ),
                    ),
                )
        saved = self.item_tracking(sweep_id)
        assert saved is not None
        saved.processing_ms = result.processing_ms
        return saved

    def save_items(self, sweep_id: UUID, items: list[Item]) -> list[Item]:
        saved = []
        with self.connection(write=True) as db:
            for item in items:
                if item.print_confirmed is None:
                    prior = db.execute(
                        "SELECT result FROM items WHERE id = ? AND sweep_id = ?",
                        (str(item.id), str(sweep_id)),
                    ).fetchone()
                    if prior:
                        saved.append(Item.model_validate_json(prior["result"]))
                        continue
                self.upsert_item(db, sweep_id, item)
                saved.append(item)
        return saved

    def save_item_valuation(
        self, sweep_id: UUID, previous: Item, updated: Item
    ) -> None:
        with self.connection(write=True) as db:
            row = db.execute(
                "SELECT result FROM items WHERE sweep_id=? AND id=?",
                (str(sweep_id), str(previous.id)),
            ).fetchone()
            if row is None or Item.model_validate_json(row["result"]) != previous:
                raise HTTPException(
                    409, "The item changed during lookup. Retry valuation."
                )
            db.execute(
                "UPDATE items SET result=? WHERE sweep_id=? AND id=?",
                (updated.model_dump_json(), str(sweep_id), str(updated.id)),
            )

    def packet(self, sweep_id: UUID) -> Packet:
        key = (str(sweep_id),)
        with self.connection() as db:
            sweep = self.sweep_row(db, sweep_id)
            end = db.execute(
                "SELECT duration_s FROM capture_ends WHERE sweep_id = ?", key
            ).fetchone()
            frames = [
                Frame(**dict(row))
                for row in db.execute(
                    "SELECT * FROM frames WHERE sweep_id = ? ORDER BY captured_at, id",
                    key,
                )
            ]
            rows = db.execute(
                "SELECT * FROM books WHERE sweep_id = ? ORDER BY rowid", key
            ).fetchall()
            reconciled = (
                self.valuation(db, sweep_id)
                or self.identification(db, sweep_id)
                or self.reconciliation(db, sweep_id)
            )
            measurements = {
                row["book_id"]: SpineMeasurement.model_validate_json(row["result"])
                for row in db.execute(
                    "SELECT book_id, result FROM spine_measurements WHERE sweep_id = ?",
                    key,
                )
            }
            items = self.items(db, sweep_id)
            exclusions = self.exclusions(db, sweep_id)
            live_obs = self.live_observations(db, sweep_id)
            item_reviews = self.tracking_reviews(db, sweep_id) or []
            geometry = db.execute(
                "SELECT * FROM room_geometry WHERE sweep_id=?", key
            ).fetchone()
            shelving = [
                ShelvingMeasurement.model_validate_json(row["result"])
                for row in db.execute(
                    "SELECT result FROM shelving_measurements WHERE sweep_id=? ORDER BY slot",
                    key,
                )
            ]
        walls = [
            WallMeasurement.model_validate_json(geometry[column])
            if geometry and geometry[column]
            else None
            for column in ("first_wall", "second_wall")
        ]
        room = estimate_room(
            walls[0],
            walls[1],
            RoomGeometryConfirmation.model_validate_json(geometry["confirmation"])
            if geometry and geometry["confirmation"]
            else None,
        )
        room.shelving_measurements = [
            current_shelving(result, walls[0 if result.slot == "first" else 1])
            for result in shelving
        ]
        shelf_run, room.shelved_wall_area_m2, shelving_issue = shelving_totals(
            room.shelving_measurements,
            walls[0],
            walls[1],
            bool(
                room.geometry_confirmation and room.geometry_confirmation.adjacent_walls
            ),
        )
        books = [
            Book(id=row["id"], frame_ref=row["frame_ref"], status=row["status"])
            for row in rows
        ]
        reviews = [
            Review(ref_id=row["id"], reason=row["review_reason"]) for row in rows
        ]
        if reconciled is not None:
            books, reviews = reconciled.books, reconciled.review_queue
        reviews.extend(item_reviews)
        for result in room.shelving_measurements:
            wall_number = 1 if result.slot == "first" else 2
            for reason in dict.fromkeys(
                (result.shelf_review_reason, result.coverage_review_reason)
            ):
                if reason:
                    reviews.append(
                        Review(
                            ref_id=sweep_id,
                            reason=f"Shelving on wall {wall_number}. {reason}",
                            frame_ref=result.frame_ref,
                        )
                    )
        if shelving_issue:
            reviews.append(
                Review(
                    ref_id=sweep_id,
                    reason=shelving_issue,
                    frame_ref=room.shelving_measurements[0].frame_ref,
                )
            )
        if room.geometry_review_reason:
            evidence = (
                next((wall for wall in walls if wall and wall.review_reason), None)
                or walls[0]
                or walls[1]
            )
            reviews.append(
                Review(
                    ref_id=sweep_id,
                    reason=room.geometry_review_reason,
                    frame_ref=evidence.frame_ref if evidence else None,
                )
            )
        for book in books:
            measurement = measurements.get(str(book.id))
            if measurement is not None:
                book.spine_measurement = measurement
                book.spine_height_cm = measurement.height_cm
                book.spine_thickness_cm = measurement.thickness_cm
                if measurement.review_reason:
                    reviews.append(
                        Review(
                            ref_id=book.id,
                            reason=measurement.review_reason,
                            frame_ref=measurement.frame_ref,
                        )
                    )
            elif book.spine_height_cm is None and book.spine_thickness_cm is None:
                reviews.append(
                    Review(
                        ref_id=book.id, reason=NO_REFERENCE, frame_ref=book.frame_ref
                    )
                )
        for item in items:
            if item_bounds(item, sweep["currency"], sweep["country"]):
                continue
            reason = (
                "Artwork or portrait requires appraisal until the user confirms it is a print."
                if item.status == "needs_appraisal"
                else item.valuation_review
                or "No sourced non-book replacement value is available."
            )
            reviews.append(
                Review(ref_id=item.id, reason=reason, frame_ref=item.frame_ref)
            )
        totals = calculate_totals(
            books, items, currency=sweep["currency"], market=sweep["country"]
        )
        totals.shelf_run_m = shelf_run
        return Packet(
            sweep=Sweep(
                **dict(sweep),
                captured_at=frames[0].captured_at if frames else None,
                duration_s=end["duration_s"] if end else None,
            ),
            frames=frames,
            book_exclusions=exclusions,
            live_observations=live_obs,
            room=room,
            books=books,
            items=items,
            review_queue=reviews,
            totals=totals,
        )
