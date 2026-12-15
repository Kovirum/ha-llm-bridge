"""The LLM Bridge integration."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.typing import ConfigType

from .const import CONF_LLM_HASS_API, DOMAIN
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the LLM Bridge integration (YAML)."""
    hass.data.setdefault(DOMAIN, {})
    # None = использовать все доступные API (поведение по умолчанию для YAML)
    hass.data[DOMAIN]["selected_apis"] = None
    await async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up LLM Bridge from a config entry."""
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN]["selected_apis"] = entry.options.get(CONF_LLM_HASS_API, [])
    # Если интеграция настроена только через UI (без YAML), сервисы могли ещё не зарегистрироваться
    if not hass.services.has_service(DOMAIN, "list_tools"):
        await async_setup_services(hass)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    hass.data[DOMAIN].pop("selected_apis", None)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update."""
    hass.data[DOMAIN]["selected_apis"] = entry.options.get(CONF_LLM_HASS_API, [])