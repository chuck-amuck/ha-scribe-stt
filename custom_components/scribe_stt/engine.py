"""Order of attempts for one recording: live, then batch, then a fallback engine.

Independent of Home Assistant so it can be tested on its own.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
import logging
import time

from .client import ScribeClient, ScribeError
from .const import MODE_LIVE

_LOGGER = logging.getLogger(__name__)


@dataclass
class Settings:
    """How to transcribe."""

    mode: str
    live_model: str
    batch_model: str
    language: str | None
    keyterms: list[str]
    final_timeout: float
    batch_timeout: float = 10.0


@dataclass
class Outcome:
    """What happened to one recording."""

    text: str | None
    path: str  # live, batch, fallback or none
    after_end_ms: float | None = None  # end of audio to text
    audio_ms: float = 0.0
    errors: list[str] = field(default_factory=list)


async def transcribe(
    client: ScribeClient,
    settings: Settings,
    stream: AsyncIterable[bytes],
    *,
    on_partial: Callable[[str], None] | None = None,
    fallback: Callable[[bytes], Awaitable[str | None]] | None = None,
) -> Outcome:
    """Transcribe one recording, trying each way in turn.

    Every chunk is kept, so a failed live session can be retried as a batch
    upload and then with the fallback engine without losing audio.
    """
    audio = bytearray()
    queue: asyncio.Queue[bytes | None] = asyncio.Queue()
    ended: list[float] = []

    async def pump() -> None:
        try:
            async for chunk in stream:
                audio.extend(chunk)
                queue.put_nowait(chunk)
        finally:
            ended.append(time.monotonic())
            queue.put_nowait(None)

    async def from_queue() -> AsyncIterator[bytes]:
        while (chunk := await queue.get()) is not None:
            yield chunk

    pump_task = asyncio.create_task(pump())
    errors: list[str] = []

    def outcome(text: str | None, path: str) -> Outcome:
        after = (time.monotonic() - ended[0]) * 1000 if ended else None
        return Outcome(text, path, after, len(audio) / 32, errors)

    try:
        if settings.mode == MODE_LIVE:
            try:
                text = await client.live(
                    from_queue(),
                    model=settings.live_model,
                    language=settings.language,
                    keyterms=settings.keyterms,
                    final_timeout=settings.final_timeout,
                    on_partial=on_partial,
                )
            except ScribeError as err:
                errors.append(f"live: {err}")
                _LOGGER.warning("Live transcription failed, trying batch: %s", err)
            else:
                if text:
                    await pump_task
                    return outcome(text, "live")
                errors.append("live: empty transcript")

        await pump_task  # wait for the end of speech before uploading
        if not audio:
            errors.append("no audio")
            return outcome(None, "none")

        try:
            text = await client.batch(
                bytes(audio),
                model=settings.batch_model,
                language=settings.language,
                keyterms=settings.keyterms,
                timeout=settings.batch_timeout,
            )
        except ScribeError as err:
            errors.append(f"batch: {err}")
            _LOGGER.warning("Batch transcription failed: %s", err)
        else:
            if text or fallback is None:
                return outcome(text, "batch")
            errors.append("batch: empty transcript")

        if fallback is not None:
            try:
                text = await fallback(bytes(audio))
            except Exception as err:  # noqa: BLE001 - report, don't raise into Assist
                errors.append(f"fallback: {err!r}")
                _LOGGER.error("Fallback speech-to-text failed: %s", err)
            else:
                if text is not None:
                    return outcome(text, "fallback")
                errors.append("fallback: no result")
        return outcome(None, "none")
    finally:
        if not pump_task.done():
            pump_task.cancel()
