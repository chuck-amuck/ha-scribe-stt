"""Config and options flow for ElevenLabs Scribe speech-to-text."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_API_KEY, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .client import ScribeAuthError, ScribeClient, ScribeError, keyterm_problem, parse_keyterms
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
    MODE_BATCH,
    MODE_LIVE,
)

DEFAULT_OPTIONS = {
    CONF_MODE: DEFAULT_MODE,
    CONF_LIVE_MODEL: DEFAULT_LIVE_MODEL,
    CONF_BATCH_MODEL: DEFAULT_BATCH_MODEL,
    CONF_KEYTERMS: "",
    CONF_FINAL_TIMEOUT: DEFAULT_FINAL_TIMEOUT,
}


class ScribeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add an ElevenLabs Scribe engine. Several can exist, each with its own options."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the API key and a name."""
        errors: dict[str, str] = {}
        if user_input is not None:
            client = ScribeClient(async_get_clientsession(self.hass), user_input[CONF_API_KEY])
            try:
                await client.check_key()
            except ScribeAuthError:
                errors["base"] = "invalid_auth"
            except ScribeError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data={CONF_API_KEY: user_input[CONF_API_KEY]},
                    options=DEFAULT_OPTIONS,
                )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default="ElevenLabs Scribe"): str,
                    vol.Required(CONF_API_KEY): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ScribeOptionsFlow:
        """Return the options flow."""
        return ScribeOptionsFlow()


class ScribeOptionsFlow(OptionsFlowWithReload):
    """Mode, models, keyterms and the fallback engine."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and save the options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            problem = keyterm_problem(parse_keyterms(user_input.get(CONF_KEYTERMS)))
            fallback = user_input.get(CONF_FALLBACK_ENTITY)
            entry = er.async_get(self.hass).async_get(fallback) if fallback else None
            if problem:
                errors[CONF_KEYTERMS] = problem
            elif entry is not None and entry.platform == DOMAIN:
                errors[CONF_FALLBACK_ENTITY] = "fallback_loop"
            else:
                return self.async_create_entry(data=user_input)
        current = {**DEFAULT_OPTIONS, **self.config_entry.options, **(user_input or {})}
        schema: dict[Any, Any] = {
            vol.Required(CONF_MODE, default=current[CONF_MODE]): SelectSelector(
                SelectSelectorConfig(
                    options=[MODE_LIVE, MODE_BATCH],
                    mode=SelectSelectorMode.LIST,
                    translation_key="mode",
                )
            ),
            vol.Required(CONF_LIVE_MODEL, default=current[CONF_LIVE_MODEL]): str,
            vol.Required(CONF_BATCH_MODEL, default=current[CONF_BATCH_MODEL]): str,
            vol.Optional(CONF_KEYTERMS, default=current[CONF_KEYTERMS]): TextSelector(
                TextSelectorConfig(multiline=True)
            ),
            vol.Required(
                CONF_FINAL_TIMEOUT, default=current[CONF_FINAL_TIMEOUT]
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0.5, max=5, step=0.1, unit_of_measurement="s",
                    mode=NumberSelectorMode.BOX,
                )
            ),
        }
        fallback = current.get(CONF_FALLBACK_ENTITY)
        schema[
            vol.Optional(CONF_FALLBACK_ENTITY, description={"suggested_value": fallback})
        ] = EntitySelector(EntitySelectorConfig(domain="stt"))
        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(schema), errors=errors
        )
