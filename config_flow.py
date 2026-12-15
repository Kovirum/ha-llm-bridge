"""Config flow for LLM Bridge."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import llm
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
)

from .const import CONF_LLM_HASS_API, DOMAIN


def _get_api_options(hass) -> list[SelectOptionDict]:
    """Return all registered LLM APIs as selector options."""
    return [
        SelectOptionDict(label=api.name, value=api.id)
        for api in llm.async_get_apis(hass)
    ]


class LLMBridgeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for LLM Bridge."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial step."""
        if user_input is not None:
            return self.async_create_entry(
                title="LLM Bridge",
                data={},
                options=user_input,
            )

        schema = vol.Schema(
            {
                vol.Optional(CONF_LLM_HASS_API, default=[]): SelectSelector(
                    SelectSelectorConfig(
                        options=_get_api_options(self.hass),
                        multiple=True,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return LLMBridgeOptionsFlow()


class LLMBridgeOptionsFlow(OptionsFlow):
    """Handle options for LLM Bridge."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage the options."""
        if user_input is not None:
            # Если пользователь ничего не выбрал, удаляем ключ — это значит «все API»
            if not user_input.get(CONF_LLM_HASS_API):
                user_input.pop(CONF_LLM_HASS_API, None)
            return self.async_create_entry(title="", data=user_input)

        schema = vol.Schema(
            {
                vol.Optional(CONF_LLM_HASS_API, default=[]): SelectSelector(
                    SelectSelectorConfig(
                        options=_get_api_options(self.hass),
                        multiple=True,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, self.config_entry.options
            ),
        )