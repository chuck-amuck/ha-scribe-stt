"""ElevenLabs Scribe client: realtime (websocket) and batch speech-to-text.

Independent of Home Assistant so it can be tested on its own.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterable, Callable
import json
import logging
import time
from urllib.parse import urlencode

import aiohttp

from .const import (
    API_BASE,
    CHUNK_BYTES,
    FORBIDDEN_KEYTERM_CHARS,
    MAX_KEYTERM_CHARS,
    MAX_KEYTERM_CHARS_TOTAL,
    MAX_KEYTERM_WORDS,
    MAX_KEYTERMS,
    SAMPLE_RATE,
    WS_URL,
)

_LOGGER = logging.getLogger(__name__)

# Realtime messages that are not errors. Anything else that carries an "error"
# field, or is one of ERROR_TYPES, ends the session.
_BENIGN = {
    "session_started",
    "partial_transcript",
    "committed_transcript",
    "committed_transcript_with_timestamps",
    "keyterms_updated",
}
_ERROR_TYPES = {
    "error",
    "auth_error",
    "quota_exceeded",
    "commit_throttled",
    "unaccepted_terms",
    "rate_limited",
    "queue_overflow",
    "resource_exhausted",
    "session_time_limit_exceeded",
    "input_error",
    "chunk_size_exceeded",
    "insufficient_audio_activity",
    "transcriber_error",
    "keyterms_update_rejected",
}


class ScribeError(Exception):
    """A request to ElevenLabs failed."""


class ScribeAuthError(ScribeError):
    """The API key was refused."""


class ScribeTimeout(ScribeError):
    """No final transcript in time."""


def parse_keyterms(text: str | None) -> list[str]:
    """Split keyterms on new lines and commas, drop blanks and repeats."""
    seen: set[str] = set()
    terms: list[str] = []
    for raw in (text or "").replace(",", "\n").splitlines():
        term = " ".join(raw.split())
        if term and term.lower() not in seen:
            seen.add(term.lower())
            terms.append(term)
    return terms


def keyterm_problem(terms: list[str]) -> str | None:
    """Return an error key if ElevenLabs would refuse these keyterms, else None."""
    if len(terms) > MAX_KEYTERMS:
        return "keyterms_too_many"
    if sum(len(t) for t in terms) > MAX_KEYTERM_CHARS_TOTAL:
        return "keyterms_too_long"
    for term in terms:
        if (
            len(term) > MAX_KEYTERM_CHARS
            or len(term.split()) > MAX_KEYTERM_WORDS
            or FORBIDDEN_KEYTERM_CHARS & set(term)
        ):
            return "keyterm_invalid"
    return None


class ScribeClient:
    """Talks to the ElevenLabs speech-to-text API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_key: str,
        api_base: str = API_BASE,
        ws_url: str = WS_URL,
    ) -> None:
        """Keep the session and key."""
        self._session = session
        self._headers = {"xi-api-key": api_key}
        self._api_base = api_base
        self._ws_url = ws_url

    async def check_key(self) -> None:
        """Raise ScribeAuthError if the key is refused."""
        try:
            async with asyncio.timeout(10):
                resp = await self._session.get(
                    f"{self._api_base}/v1/models", headers=self._headers
                )
        except (TimeoutError, aiohttp.ClientError) as err:
            raise ScribeError(f"cannot reach ElevenLabs: {err}") from err
        async with resp:
            if resp.status == 401:
                raise ScribeAuthError("API key refused")
            if resp.status >= 400:
                raise ScribeError(f"HTTP {resp.status}: {(await resp.text())[:200]}")

    async def batch(
        self,
        audio: bytes,
        *,
        model: str,
        language: str | None,
        keyterms: list[str],
        timeout: float = 10.0,
    ) -> str:
        """Transcribe raw 16 kHz 16-bit mono PCM in one upload."""
        form = aiohttp.FormData()
        form.add_field("model_id", model)
        form.add_field("file_format", "pcm_s16le_16")
        form.add_field("tag_audio_events", "false")
        form.add_field("diarize", "false")
        if language:
            form.add_field("language_code", language)
        for term in keyterms:
            form.add_field("keyterms", term)
        form.add_field(
            "file", audio, filename="audio.pcm", content_type="application/octet-stream"
        )
        try:
            async with asyncio.timeout(timeout):
                resp = await self._session.post(
                    f"{self._api_base}/v1/speech-to-text",
                    headers=self._headers,
                    data=form,
                )
                async with resp:
                    if resp.status == 401:
                        raise ScribeAuthError("API key refused")
                    if resp.status >= 400:
                        raise ScribeError(
                            f"HTTP {resp.status}: {(await resp.text())[:300]}"
                        )
                    body = await resp.json()
        except TimeoutError as err:
            raise ScribeTimeout(f"batch took over {timeout} s") from err
        except aiohttp.ClientError as err:
            raise ScribeError(f"batch request failed: {err}") from err
        return (body.get("text") or "").strip()

    async def live(
        self,
        chunks: AsyncIterable[bytes],
        *,
        model: str,
        language: str | None,
        keyterms: list[str],
        final_timeout: float,
        on_partial: Callable[[str], None] | None = None,
        connect_timeout: float = 5.0,
    ) -> str:
        """Stream audio while it is spoken and return the committed transcript.

        The connection opens while the first audio arrives; audio is sent in
        CHUNK_BYTES pieces, and the last piece carries the commit. Raises
        ScribeError (or a subclass) on any failure, so the caller can fall back.
        """
        params: list[tuple[str, str]] = [
            ("model_id", model),
            ("audio_format", f"pcm_{SAMPLE_RATE}"),
            ("commit_strategy", "manual"),
        ]
        if language:
            params.append(("language_code", language))
        params += [("keyterms", term) for term in keyterms]
        url = f"{self._ws_url}?{urlencode(params)}"

        try:
            async with asyncio.timeout(connect_timeout):
                ws = await self._session.ws_connect(
                    url, headers=self._headers, max_msg_size=0, autoping=True
                )
        except TimeoutError as err:
            raise ScribeTimeout(f"no connection in {connect_timeout} s") from err
        except aiohttp.WSServerHandshakeError as err:
            if err.status in (401, 403):
                raise ScribeAuthError(f"realtime refused: HTTP {err.status}") from err
            raise ScribeError(f"realtime handshake failed: HTTP {err.status}") from err
        except aiohttp.ClientError as err:
            raise ScribeError(f"realtime connection failed: {err}") from err

        committed: list[str] = []
        commit_sent = asyncio.Event()
        final: asyncio.Future[str] = asyncio.get_running_loop().create_future()

        def finish(exc: Exception | None = None) -> None:
            if final.done():
                return
            if exc is not None:
                final.set_exception(exc)
            else:
                final.set_result(" ".join(t for t in committed if t).strip())

        async def reader() -> None:
            try:
                await read_messages()
            except Exception as err:  # noqa: BLE001 - any reader failure means fall back
                finish(ScribeError(f"reading the session failed: {err!r}"))

        async def read_messages() -> None:
            async for msg in ws:
                if msg.type is not aiohttp.WSMsgType.TEXT:
                    if msg.type is aiohttp.WSMsgType.ERROR:
                        finish(ScribeError(f"websocket error: {ws.exception()}"))
                        return
                    continue
                data = json.loads(msg.data)
                kind = data.get("message_type")
                if kind == "partial_transcript":
                    if on_partial and data.get("text"):
                        on_partial(data["text"])
                elif kind == "committed_transcript":
                    committed.append((data.get("text") or "").strip())
                    if commit_sent.is_set():
                        finish()
                        return
                elif kind in _ERROR_TYPES or (kind not in _BENIGN and "error" in data):
                    detail = data.get("error") or data.get("message") or data
                    if kind == "auth_error":
                        finish(ScribeAuthError(f"{kind}: {detail}"))
                    else:
                        finish(ScribeError(f"{kind}: {detail}"))
                    return
            finish(ScribeError(f"connection closed (code {ws.close_code})"))

        async def send(piece: bytes, commit: bool) -> None:
            await ws.send_str(
                json.dumps(
                    {
                        "message_type": "input_audio_chunk",
                        "audio_base_64": base64.b64encode(piece).decode(),
                        "commit": commit,
                        "sample_rate": SAMPLE_RATE,
                    }
                )
            )

        read_task = asyncio.create_task(reader())
        try:
            pending = bytearray()
            held: bytes | None = None  # last full chunk, kept back to carry the commit
            async for chunk in chunks:
                if final.done():  # the server gave up: let the caller fall back
                    break
                pending.extend(chunk)
                while len(pending) >= CHUNK_BYTES:
                    if held is not None:
                        await send(held, commit=False)
                    held = bytes(pending[:CHUNK_BYTES])
                    del pending[:CHUNK_BYTES]
            if not final.done():
                last = (held or b"") + bytes(pending)
                if not last:
                    raise ScribeError("no audio")
                commit_sent.set()
                await send(last, commit=True)
                sent_at = time.monotonic()
            try:
                async with asyncio.timeout(final_timeout):
                    text = await asyncio.shield(final)
            except TimeoutError as err:
                raise ScribeTimeout(f"no final transcript in {final_timeout} s") from err
            _LOGGER.debug(
                "live %s: %.0f ms after commit: %r",
                model,
                (time.monotonic() - sent_at) * 1000,
                text,
            )
            return text
        except (aiohttp.ClientError, ConnectionResetError) as err:
            raise ScribeError(f"realtime send failed: {err}") from err
        finally:
            read_task.cancel()
            if not final.done():
                final.cancel()
            elif not final.cancelled():
                final.exception()  # mark retrieved
            await ws.close()
