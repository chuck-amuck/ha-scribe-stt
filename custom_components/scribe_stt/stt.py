"""Speech-to-text entity for ElevenLabs Scribe."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterable, AsyncIterator
import logging
from typing import Any

from homeassistant.components import stt
from homeassistant.components.stt import (
    AudioBitRates,
    AudioChannels,
    AudioCodecs,
    AudioFormats,
    AudioSampleRates,
    SpeechMetadata,
    SpeechResult,
    SpeechResultState,
    SpeechToTextEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ScribeConfigEntry
from .client import parse_keyterms
from .const import (
    CONF_BATCH_MODEL,
    CONF_FALLBACK_ENTITY,
    CONF_FINAL_TIMEOUT,
    CONF_KEYTERMS,
    CONF_LIVE_MODEL,
    CONF_MODE,
    DEFAULT_BATCH_MODEL,
    DEFAULT_FINAL_TIMEOUT,
    DEFAULT_LIVE_MODEL,
    DEFAULT_MODE,
    DOMAIN,
    LANGUAGES,
)
from .engine import Outcome, Settings, transcribe

try:  # Home Assistant 2026.11+
    from homeassistant.components.stt import PartialSpeechResult
except ImportError:  # pragma: no cover
    PartialSpeechResult = None  # type: ignore[assignment,misc]

_LOGGER = logging.getLogger(__name__)
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ScribeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the entity."""
    async_add_entities([ScribeSTTEntity(entry)])


class ScribeSTTEntity(SpeechToTextEntity):
    """ElevenLabs Scribe, streamed live with a batch and fallback-engine backup."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, entry: ScribeConfigEntry) -> None:
        """Read the entry's options."""
        self._entry = entry
        options = entry.options
        self._mode: str = options.get(CONF_MODE, DEFAULT_MODE)
        self._live_model: str = options.get(CONF_LIVE_MODEL, DEFAULT_LIVE_MODEL)
        self._batch_model: str = options.get(CONF_BATCH_MODEL, DEFAULT_BATCH_MODEL)
        self._keyterms = parse_keyterms(options.get(CONF_KEYTERMS))
        self._fallback: str | None = options.get(CONF_FALLBACK_ENTITY) or None
        self._final_timeout = float(options.get(CONF_FINAL_TIMEOUT, DEFAULT_FINAL_TIMEOUT))
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            manufacturer="ElevenLabs",
            model=self._live_model if self._mode == "live" else self._batch_model,
            name=entry.title,
            entry_type=DeviceEntryType.SERVICE,
        )
        self._attr_extra_state_attributes: dict[str, Any] = {
            "mode": self._mode,
            "keyterms": len(self._keyterms),
        }

    @property
    def supported_languages(self) -> list[str]:
        """Return the languages offered to Assist."""
        return LANGUAGES

    @property
    def supported_formats(self) -> list[AudioFormats]:
        """Return supported formats."""
        return [AudioFormats.WAV]

    @property
    def supported_codecs(self) -> list[AudioCodecs]:
        """Return supported codecs."""
        return [AudioCodecs.PCM]

    @property
    def supported_bit_rates(self) -> list[AudioBitRates]:
        """Return supported bit rates."""
        return [AudioBitRates.BITRATE_16]

    @property
    def supported_sample_rates(self) -> list[AudioSampleRates]:
        """Return supported sample rates."""
        return [AudioSampleRates.SAMPLERATE_16000]

    @property
    def supported_channels(self) -> list[AudioChannels]:
        """Return supported channels."""
        return [AudioChannels.CHANNEL_MONO]

    async def async_process_audio_stream(
        self, metadata: SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> SpeechResult:
        """Transcribe without partial results."""
        return self._result(await self._run(metadata, stream, None))

    async def async_process_audio_stream_with_progress(
        self, metadata: SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> AsyncGenerator[Any]:
        """Transcribe, passing on the live session's partial transcripts."""
        if PartialSpeechResult is None:
            yield await self.async_process_audio_stream(metadata, stream)
            return
        partials: asyncio.Queue[str] = asyncio.Queue()
        task = asyncio.create_task(self._run(metadata, stream, partials.put_nowait))
        try:
            while not task.done():
                getter = asyncio.create_task(partials.get())
                done, _ = await asyncio.wait(
                    {task, getter}, return_when=asyncio.FIRST_COMPLETED
                )
                if getter in done:
                    yield PartialSpeechResult(text=getter.result())
                else:
                    getter.cancel()
            yield self._result(task.result())
        finally:
            if not task.done():
                task.cancel()

    async def _run(
        self,
        metadata: SpeechMetadata,
        stream: AsyncIterable[bytes],
        on_partial: Any,
    ) -> Outcome:
        settings = Settings(
            mode=self._mode,
            live_model=self._live_model,
            batch_model=self._batch_model,
            language=metadata.language.split("-")[0] if metadata.language else None,
            keyterms=self._keyterms,
            final_timeout=self._final_timeout,
        )
        fallback = None
        if self._fallback:
            fallback = self._make_fallback(metadata, self._fallback)
        result = await transcribe(
            self._entry.runtime_data,
            settings,
            stream,
            on_partial=on_partial,
            fallback=fallback,
        )
        self._attr_extra_state_attributes = {
            "mode": self._mode,
            "keyterms": len(self._keyterms),
            "last_path": result.path,
            "last_after_end_ms": (
                round(result.after_end_ms) if result.after_end_ms is not None else None
            ),
            "last_audio_ms": round(result.audio_ms),
            "last_errors": result.errors,
        }
        self.async_write_ha_state()
        _LOGGER.debug(
            "%s: %s in %s ms after %s ms of audio: %r %s",
            self.entity_id,
            result.path,
            self._attr_extra_state_attributes["last_after_end_ms"],
            round(result.audio_ms),
            result.text,
            result.errors or "",
        )
        return result

    def _make_fallback(self, metadata: SpeechMetadata, entity_id: str):
        hass = self.hass

        async def run(audio: bytes) -> str | None:
            entity = stt.async_get_speech_to_text_entity(hass, entity_id)
            if entity is None:
                raise RuntimeError(f"{entity_id} not found")

            async def replay() -> AsyncIterator[bytes]:
                for i in range(0, len(audio), 4096):
                    yield audio[i : i + 4096]

            result = await entity.internal_async_process_audio_stream(metadata, replay())
            if result.result != SpeechResultState.SUCCESS:
                return None
            return result.text or ""

        return run

    @staticmethod
    def _result(outcome: Outcome) -> SpeechResult:
        if outcome.text is None:
            return SpeechResult(None, SpeechResultState.ERROR)
        return SpeechResult(outcome.text, SpeechResultState.SUCCESS)
