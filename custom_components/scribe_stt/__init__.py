"""ElevenLabs Scribe speech-to-text, streamed live while you talk."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import ScribeClient

PLATFORMS = [Platform.STT]

type ScribeConfigEntry = ConfigEntry[ScribeClient]


async def async_setup_entry(hass: HomeAssistant, entry: ScribeConfigEntry) -> bool:
    """Set up from a config entry. Makes no API call, so start-up never waits on it."""
    entry.runtime_data = ScribeClient(async_get_clientsession(hass), entry.data[CONF_API_KEY])
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ScribeConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
