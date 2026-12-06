import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from uuid import UUID

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from google import genai
from google.genai import live, types

from .storage import Storage


@asynccontextmanager
async def open_session(key: str) -> AsyncIterator[live.AsyncSession]:
    config = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=(
            "You guide a spoken home library sweep. Answer the speaker's actual question briefly. "
            "You receive audio only. Do not claim to see, identify or value anything. "
            "Guide the user to pan slowly across shelves, walls and floor in one pass."
        ),
        realtime_input_config=types.RealtimeInputConfig(
            activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS
        ),
    )
    async with (
        genai.Client(api_key=key, vertexai=False).aio as client,
        client.live.connect(
            model=os.environ.get("GEMINI_LIVE_MODEL") or "gemini-3.8-live",
            config=config,
        ) as session,
    ):
        yield session


async def send_microphone(socket: WebSocket, session: live.AsyncSession) -> None:
    while True:
        pcm = await socket.receive_bytes()
        if not pcm or len(pcm) % 2 or len(pcm) > 32_000:
            raise ValueError("Invalid PCM chunk")
        await session.send_realtime_input(
            audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000")
        )


async def receive_voice(socket: WebSocket, session: live.AsyncSession) -> None:
    # The SDK iterator ends after each turn. Keep listening for the user's next one.
    while True:
        async for message in session.receive():
            content = message.server_content
            if content is None:
                continue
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
                    "Greet them now and give a short instruction for the sweep."
                )
            )
            await socket.send_json({"type": "ready"})
            tasks = [
                asyncio.create_task(send_microphone(socket, session)),
                asyncio.create_task(receive_voice(socket, session)),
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
        # SDK exceptions may contain provider request metadata. Keep it server-side.
        logging.getLogger(__name__).warning(
            "Sweep voice failed (%s)", type(exc).__name__
        )
        with suppress(RuntimeError, OSError):
            await socket.send_json(
                {
                    "type": "error",
                    "message": "Live voice connection failed. Check server credentials, model access and network.",
                }
            )
    finally:
        with suppress(RuntimeError, OSError):
            await socket.close()
