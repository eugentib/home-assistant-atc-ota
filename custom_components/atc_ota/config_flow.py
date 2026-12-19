"""Config flow for ATC OTA."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback

from .const import CONF_LOW_BATTERY_THRESHOLD, DEFAULT_LOW_BATTERY_THRESHOLD, DOMAIN


class AtcOtaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure the single ATC OTA entry; devices come from BTHome."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="ATC OTA", data={})
        return self.async_show_form(step_id="user", data_schema=vol.Schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> AtcOtaOptionsFlow:
        return AtcOtaOptionsFlow()


class AtcOtaOptionsFlow(OptionsFlow):
    """Options applied live without reloading the entry."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        current = self.config_entry.options.get(
            CONF_LOW_BATTERY_THRESHOLD, DEFAULT_LOW_BATTERY_THRESHOLD
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_LOW_BATTERY_THRESHOLD, default=current): vol.All(
                    vol.Coerce(int), vol.Range(min=5, max=80)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
