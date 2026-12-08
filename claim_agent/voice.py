import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from io import BytesIO
from statistics import median
from time import monotonic
from uuid import UUID

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from google import genai
from google.genai import live, types
from PIL import Image
from websockets.exceptions import InvalidMessage, InvalidStatus

from .corrections import CLARIFY, parse_utterance, target_book
from .live_diagnostics import parser_diagnostic
from .models import BookExclusion, Frame, FrameBookBox
from .packet import final_summary
from .reconciliation import live_excluded_boxes
from .storage import Storage
from .vision import norm_box_to_pixels

RECORD_OBSERVATION_TOOL = types.Tool(
    function_declarations=[
        types.FunctionDeclaration(
            name="record_observation",
            description=(
                "Silently record a visually readable book spotted in a saved camera frame snapshot. "
                "Always pass the exact saved_frame_id UUID provided with that snapshot."
            ),
            behavior=types.Behavior.NON_BLOCKING,
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "frame_id": types.Schema(
                        type=types.Type.STRING,
                        description="Exact saved_frame_id UUID from the frame snapshot text.",
                    ),
                    "title": types.Schema(
                        type=types.Type.STRING,
                        description="Clearly readable book title, or empty if unreadable.",
                    ),
                    "author": types.Schema(
                        type=types.Type.STRING,
                        description="Author name only if clearly visible on the book.",
                    ),
                    "verbatim_text": types.Schema(
                        type=types.Type.STRING,
                        description="Verbatim text copied directly from the visible spine or cover.",
                    ),
                    "bbox_2d": types.Schema(
                        type=types.Type.ARRAY,
                        items=types.Schema(type=types.Type.INTEGER),
                        description=(
                            "Optional [ymin, xmin, ymax, xmax] normalized 0..1000 bounding box "
                            "only when reliably clear; omit if uncertain."
                        ),
                    ),
                    "uncertainty": types.Schema(
                        type=types.Type.STRING,
                        description="Note any crop, blur, glare, or unreadable portions.",
                    ),
                },
                required=["frame_id"],
            ),
        )
    ]
)


@asynccontextmanager
async def open_session(key: str) -> AsyncIterator[live.AsyncSession]:
    language_code = (os.environ.get("GEMINI_LIVE_LANGUAGE") or "en-US").strip()
    config = types.LiveConnectConfig(
        # python-genai #3426: the SDK appends /ws/ to this base URL.
        http_options=types.HttpOptions(
            api_version="v1beta",
            base_url="https://generativelanguage.googleapis.com",
        ),
        response_modalities=[types.Modality.AUDIO],
        speech_config=types.SpeechConfig(language_code=language_code),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        system_instruction=(
            "Always speak and respond exclusively in English unless the user explicitly asks to switch languages. "
            "Never switch to Spanish or any other language on background noise or unclear speech. "
            "You guide a spoken home library sweep. Answer the speaker's actual question briefly. "
            "You receive microphone audio plus silent periodic camera frame snapshots labeled with saved_frame_id and local telemetry. "
            "Whenever legible book spines or covers are clearly readable in a camera snapshot, silently call record_observation "
            "with that snapshot's exact saved_frame_id, copying verbatim_text and setting author or bbox_2d only when clearly visible and reliable. "
            "Never invent frame_id values or associate an observation with a newer frame than where you read it, and do not speak unprompted after calling record_observation. "
            "When asked whether the camera is zoomed in enough, sharp enough, or showing books clearly, "
            "answer directly and honestly from the most recent camera frame and telemetry (mention blur, distance, small spine pixel size, or glare if visible). "
            "Never invent unreadable titles, guess ISBNs or prices, or claim books are identified unless clearly readable in the image; "
            "post-sweep reconciliation confirms final titles and values. "
            "Guide the user to pan slowly across shelves, walls and floor in one pass. "
            "Only the application can change inventory. Leave spoken exclude, confirm exclusion, and cancel exclusion commands to the application. "
            "When the application sends a message to speak, read it verbatim once in English without commentary."
        ),
        realtime_input_config=types.RealtimeInputConfig(
            activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS
        ),
        tools=[RECORD_OBSERVATION_TOOL],
    )
    model = os.environ.get("GEMINI_LIVE_MODEL") or "gemini-3.8-live"
    async with (
        genai.Client(api_key=key, vertexai=False).aio as client,
        AsyncExitStack() as stack,
    ):
        for attempt in range(2):
            try:
                async with asyncio.timeout(15):
                    session = await stack.enter_async_context(
                        client.live.connect(model=model, config=config)
                    )
                break
            except InvalidMessage as exc:
                if attempt == 1:
                    raise
                cause = exc.__cause__ or exc.__context__
                parser = parser_diagnostic(cause) if cause is not None else ""
                logging.getLogger(__name__).warning(
                    "Retrying Gemini Live handshake after InvalidMessage%s",
                    f" ({parser})" if parser else "",
                )
        yield session


class VoiceGuide:
    def __init__(
        self,
        socket: WebSocket,
        session: live.AsyncSession,
        store: Storage,
        sweep_id: UUID,
    ):
        self.socket, self.session, self.store, self.sweep_id = (
            socket,
            session,
            store,
            sweep_id,
        )
        self.view: dict | None = None
        self.pending: tuple[UUID, FrameBookBox, float] | None = None
        self.excluded: list[FrameBookBox] = []
        self.last_recapture = -60.0
        self.last_visual_at = -60.0
        self.send_lock = asyncio.Lock()
        self.live_model = os.environ.get("GEMINI_LIVE_MODEL") or "gemini-3.8-live"

    async def handle_tool_call(
        self, fn_call: types.FunctionCall
    ) -> types.FunctionResponse:
        name = fn_call.name or ""
        if name != "record_observation":
            return types.FunctionResponse(
                id=fn_call.id,
                name=name,
                response={"accepted": False, "error": "Unsupported tool."},
                scheduling=types.FunctionResponseScheduling.SILENT,
            )
        args = fn_call.args or {}
        if not isinstance(args, dict):
            args = {}
        try:
            frame_id = UUID(str(args.get("frame_id", "")).strip())
        except (ValueError, TypeError, AttributeError):
            return types.FunctionResponse(
                id=fn_call.id,
                name=name,
                response={"accepted": False, "error": "Invalid or missing frame_id."},
                scheduling=types.FunctionResponseScheduling.SILENT,
            )

        def _save() -> tuple[bool, str | None]:
            with self.store.connection() as db:
                frame = self.store.find_frame_by_id(db, self.sweep_id, frame_id)
            if frame is None:
                return False, "Unknown frame_id for this sweep."
            raw_bbox = args.get("bbox_2d")
            bbox_xyxy = (
                norm_box_to_pixels(raw_bbox, frame.width_px, frame.height_px)
                if isinstance(raw_bbox, list) and len(raw_bbox) == 4
                else None
            )
            saved = self.store.save_live_observation(
                self.sweep_id,
                frame_id,
                model=self.live_model,
                title=args.get("title") if isinstance(args.get("title"), str) else None,
                author=(
                    args.get("author") if isinstance(args.get("author"), str) else None
                ),
                verbatim_text=(
                    args.get("verbatim_text")
                    if isinstance(args.get("verbatim_text"), str)
                    else None
                ),
                bbox_xyxy=bbox_xyxy,
                uncertainty=(
                    args.get("uncertainty")
                    if isinstance(args.get("uncertainty"), str)
                    else None
                ),
            )
            if saved is None:
                return False, "Missing readable title/verbatim_text or closed sweep."
            return True, str(saved.id)

        accepted, detail = await asyncio.to_thread(_save)
        payload = (
            {"accepted": True, "observation_id": detail}
            if accepted
            else {"accepted": False, "error": detail}
        )
        return types.FunctionResponse(
            id=fn_call.id,
            name=name,
            response=payload,
            scheduling=types.FunctionResponseScheduling.SILENT,
        )

    async def prompt(
        self,
        message: str,
        *,
        purpose: str,
        exclusion: BookExclusion | None = None,
        spoken: str | None = None,
    ) -> None:
        event = {"type": "guidance", "purpose": purpose, "message": message}
        await self.socket.send_json(
            {**event, "exclusion": exclusion.model_dump(mode="json")}
            if exclusion
            else event
        )
        async with self.send_lock:
            await self.session.send_realtime_input(
                text=f"Application message to speak verbatim once in English: {spoken or message}"
            )

    def saved_view(self, frame_id: UUID) -> dict | None:
        with self.store.connection() as db:
            analysis = self.store.saved_analysis(db, self.sweep_id, frame_id)
        if analysis:
            analysis["excluded_books"] = live_excluded_boxes(
                self.store, self.sweep_id, analysis
            )
        return analysis

    def _visual_jpeg(self, view: dict) -> bytes | None:
        raw_frame = view.get("frame")
        if not raw_frame:
            return None
        try:
            frame = Frame.model_validate(raw_frame)
            raw = self.store.evidence_bytes(self.sweep_id, frame)
            with Image.open(BytesIO(raw)) as img:
                rgb = img.convert("RGB")
                rgb.thumbnail((768, 768))
                out = BytesIO()
                rgb.save(out, format="JPEG", quality=78)
                return out.getvalue()
        except Exception:  # noqa: BLE001 - Corrupt or unavailable evidence must not disrupt live voice.
            return None

    @staticmethod
    def _frame_context_text(view: dict) -> str:
        frame = view.get("frame") or {}
        quality = view.get("quality") or {}
        excluded = {tuple(box) for box in view.get("excluded_books") or []}
        active_boxes = [
            book.get("bbox_xyxy")
            for book in view.get("books") or []
            if book.get("bbox_xyxy") and tuple(book["bbox_xyxy"]) not in excluded
        ]
        widths = [max(0, b[2] - b[0]) for b in active_boxes]
        heights = [max(0, b[3] - b[1]) for b in active_boxes]
        size_note = (
            f", median provisional box {int(median(widths))}x{int(median(heights))} px"
            if widths
            else ""
        )
        blurred = bool(quality.get("blurred"))
        sharpness = float(quality.get("sharpness") or 0.0)
        brightness = float(quality.get("brightness") or 0.0)
        return (
            "Silent live camera frame update (do not speak unprompted until the user asks): "
            f"saved_frame_id={frame.get('id')}, frame={frame.get('frame_ref')}, "
            f"size={frame.get('width_px')}x{frame.get('height_px')}, "
            f"blurred={blurred}, sharpness={sharpness:.1f}, brightness={brightness:.1f}, "
            f"provisional_books={len(active_boxes)}{size_note}."
        )

    async def update_view(self, text: str) -> None:
        if len(text) > 512:
            return
        try:
            event = json.loads(text)
            if not isinstance(event, dict) or event.get("type") != "view":
                return
            frame_id = UUID(event["frame_id"])
        except (ValueError, TypeError, KeyError, AttributeError):
            return
        self.view = await asyncio.to_thread(self.saved_view, frame_id)
        if (
            self.view is not None
            and hasattr(self.session, "send_client_content")
            and monotonic() - self.last_visual_at >= 3.5
        ):
            jpeg = await asyncio.to_thread(self._visual_jpeg, self.view)
            parts: list[types.Part] = []
            if jpeg:
                parts.append(types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"))
            parts.append(types.Part.from_text(text=self._frame_context_text(self.view)))
            self.last_visual_at = monotonic()
            async with self.send_lock:
                await self.session.send_client_content(
                    turns=types.Content(role="user", parts=parts),
                    turn_complete=False,
                )
        if (
            self.view
            and self.view.get("quality", {}).get("blurred")
            and event.get("recapture") is True
            and monotonic() - self.last_recapture >= 12
        ):
            self.last_recapture = monotonic()
            await self.prompt(
                "That view looks blurred. Hold the camera steady while I take another frame.",
                purpose="recapture",
            )

    async def handle_transcript(self, transcript: str) -> None:
        command = parse_utterance(transcript)
        if command is None:
            return
        if command == "cancel":
            self.pending = None
            await self.prompt("Exclusion cancelled.", purpose="correction")
            return
        if command == "confirm":
            pending, self.pending = self.pending, None
            if pending is None or monotonic() > pending[2]:
                await self.prompt(
                    "There is no pending exclusion. Say which book to exclude first.",
                    purpose="correction",
                )
                return
            try:
                exclusion = await asyncio.to_thread(
                    self.store.confirm_book_exclusion,
                    self.sweep_id,
                    pending[0],
                    pending[1],
                )
            except HTTPException:
                await self.prompt(
                    "The exclusion could not be saved for this sweep.",
                    purpose="correction",
                )
                return
            self.excluded.append(pending[1])
            await self.prompt(
                "Exclusion confirmed. I have marked that book for removal from the claim.",
                purpose="correction",
                exclusion=exclusion,
            )
            return
        self.pending = None
        target = target_book(self.view, command, self.excluded)
        if target is None or self.view is None:
            await self.prompt(CLARIFY, purpose="correction")
            return
        number, evidence = target
        self.pending = (UUID(self.view["frame"]["id"]), evidence, monotonic() + 30)
        await self.prompt(
            f"Exclude book number {number} from the marked view? Say confirm exclusion or cancel exclusion.",
            spoken=f"Should I exclude book number {number}? Please use the confirmation phrase shown on the screen.",
            purpose="correction",
        )


async def send_microphone(
    socket: WebSocket, session: live.AsyncSession, guide: VoiceGuide
) -> None:
    while True:
        message = await socket.receive()
        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message.get("code", 1000))
        if message.get("text") is not None:
            await guide.update_view(message["text"])
            continue
        pcm = message.get("bytes")
        if not pcm or len(pcm) % 2 or len(pcm) > 32_000:
            raise ValueError("Invalid PCM chunk")
        async with guide.send_lock:
            await session.send_realtime_input(
                audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000")
            )


async def receive_voice(
    socket: WebSocket, session: live.AsyncSession, guide: VoiceGuide
) -> None:
    # The SDK iterator ends after each turn. Keep listening for the user's next one.
    transcript = ""
    unfinished = False
    while True:
        async for message in session.receive():
            if message.tool_call and message.tool_call.function_calls:
                responses = [
                    await guide.handle_tool_call(fn_call)
                    for fn_call in message.tool_call.function_calls
                ]
                if hasattr(session, "send_tool_response"):
                    async with guide.send_lock:
                        await session.send_tool_response(function_responses=responses)
            content = message.server_content
            if content is None:
                continue
            heard = content.input_transcription
            if heard and heard.text:
                chunk = heard.text
                # Providers may send accumulating text or snippets from the same turn.
                transcript = (
                    chunk if chunk.startswith(transcript) else transcript + " " + chunk
                )[:512]
            if heard and heard.finished is False:
                unfinished = True
            explicit = heard is not None and heard.finished is True
            if explicit or content.turn_complete:
                finished, transcript = transcript, ""
                # The configured model can omit the final flag for the entire turn.
                # Turn completion then closes the utterance, except when marked unfinished.
                if finished and (explicit or not unfinished):
                    await guide.handle_transcript(finished)
                unfinished = False
            if content.interrupted:
                await socket.send_json({"type": "interrupted"})
                continue  # An interruption can contain audio from the cancelled turn.
            if content.model_turn:
                for part in content.model_turn.parts or []:
                    blob = part.inline_data
                    if (
                        blob
                        and blob.data
                        and (blob.mime_type or "").startswith("audio/pcm")
                    ):
                        await socket.send_bytes(blob.data)


async def voice_connection(socket: WebSocket, store: Storage, sweep_id: UUID) -> None:
    scheme = "https" if socket.url.scheme == "wss" else "http"
    if socket.headers.get("origin") != f"{scheme}://{socket.url.netloc}":
        await socket.close(code=1008)
        return
    await socket.accept()
    try:
        with store.connection() as db:
            sweep = store.sweep_row(db, sweep_id)
            store.require_open(db, sweep_id)
        key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
        if not key:
            await socket.send_json(
                {
                    "type": "error",
                    "message": "Voice unavailable. Set GOOGLE_API_KEY on the server to test the spoken greeting, interruption and reply.",
                }
            )
            return
        await socket.send_json({"type": "available"})
        if await socket.receive_text() != "start":
            return
        async with open_session(key) as session:
            await session.send_realtime_input(
                text=(
                    f"The user just started a sweep in {sweep['country']} using {sweep['currency']}. "
                    "Greet them in English now and give a short English instruction for the sweep."
                )
            )
            await socket.send_json({"type": "ready"})
            guide = VoiceGuide(socket, session, store, sweep_id)
            tasks = [
                asyncio.create_task(send_microphone(socket, session, guide)),
                asyncio.create_task(receive_voice(socket, session, guide)),
            ]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except WebSocketDisconnect:
        return
    except HTTPException as exc:
        await socket.send_json({"type": "error", "message": exc.detail})
    except Exception as exc:  # noqa: BLE001 -- isolate provider failures from capture and redact SDK details
        # SDK messages and tracebacks can contain credentials and response data.
        cause = exc.__cause__ or exc.__context__
        status = exc.response.status_code if isinstance(exc, InvalidStatus) else None
        parser = (
            parser_diagnostic(cause)
            if isinstance(exc, InvalidMessage) and cause is not None
            else ""
        )
        logging.getLogger(__name__).warning(
            "Sweep voice failed (%s, cause=%s, HTTP status=%s%s)",
            type(exc).__name__,
            type(cause).__name__ if cause else None,
            status,
            f", {parser}" if parser else "",
        )
        with suppress(RuntimeError, OSError, WebSocketDisconnect):
            await socket.send_json(
                {
                    "type": "error",
                    "message": "Live voice connection failed. Check server credentials, model access and network.",
                }
            )
    finally:
        with suppress(RuntimeError, OSError, WebSocketDisconnect):
            await socket.close()


async def summary_voice_connection(
    socket: WebSocket, store: Storage, sweep_id: UUID
) -> None:
    scheme = "https" if socket.url.scheme == "wss" else "http"
    if socket.headers.get("origin") != f"{scheme}://{socket.url.netloc}":
        await socket.close(code=1008)
        return
    await socket.accept()
    try:
        packet = store.packet(sweep_id)
        for frame in packet.frames:
            store.evidence_bytes(sweep_id, frame)
        summary = final_summary(packet)
        key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
        if not key:
            await socket.send_json({"type": "unavailable", "summary": summary})
            return
        async with open_session(key) as session:
            await socket.send_json({"type": "ready", "summary": summary})
            await session.send_realtime_input(
                text=(
                    "Read the following English claim summary verbatim once in English "
                    f"without commentary or translation: {summary}"
                )
            )
            async for message in session.receive():
                content = message.server_content
                if content is None:
                    continue
                if content.model_turn:
                    for part in content.model_turn.parts or []:
                        blob = part.inline_data
                        if (
                            blob
                            and blob.data
                            and (blob.mime_type or "").startswith("audio/pcm")
                        ):
                            await socket.send_bytes(blob.data)
                if content.turn_complete:
                    break
        await socket.send_json({"type": "done"})
    except WebSocketDisconnect:
        return
    except HTTPException as exc:
        with suppress(RuntimeError, OSError, WebSocketDisconnect):
            await socket.send_json({"type": "error", "message": exc.detail})
    except Exception as exc:  # noqa: BLE001 -- redact provider failure details on summary playback
        cause = exc.__cause__ or exc.__context__
        status = exc.response.status_code if isinstance(exc, InvalidStatus) else None
        logging.getLogger(__name__).warning(
            "Summary voice failed (%s, cause=%s, HTTP status=%s)",
            type(exc).__name__,
            type(cause).__name__ if cause else None,
            status,
        )
        with suppress(RuntimeError, OSError, WebSocketDisconnect):
            await socket.send_json(
                {
                    "type": "error",
                    "message": "Spoken summary unavailable. Written summary shown on screen.",
                }
            )
    finally:
        with suppress(RuntimeError, OSError, WebSocketDisconnect):
            await socket.close()
