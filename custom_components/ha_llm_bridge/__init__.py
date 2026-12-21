"""The LLM Bridge integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    ALL_TOOLS,
    CONF_TOOLS,
    CONFIG_ENTRY_VERSION,
    DOMAIN,
    LEGACY_CONF_LLM_HASS_API,
)
from .core import BridgeRuntimeData, parse_descriptions, parse_selection
from .services import async_setup_services, async_unload_services

type LLMBridgeConfigEntry = ConfigEntry[BridgeRuntimeData]


async def async_migrate_entry(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> bool:
    """Migrate old config entries to per-tool selections."""
    if config_entry.version > CONFIG_ENTRY_VERSION:
        return False

    if config_entry.version == 1:
        legacy_apis = config_entry.options.get(LEGACY_CONF_LLM_HASS_API, [])
        tools: dict[str, list[str]] = {}
        if isinstance(legacy_apis, (list, tuple)):
            for api_id in legacy_apis:
                if isinstance(api_id, str) and api_id:
                    tools[api_id] = [ALL_TOOLS]

        hass.config_entries.async_update_entry(
            config_entry,
            options={CONF_TOOLS: tools},
            version=CONFIG_ENTRY_VERSION,
        )

    return True


async def async_setup_entry(hass: HomeAssistant, entry: LLMBridgeConfigEntry) -> bool:
    """Set up LLM Bridge from a config entry."""
    entry.runtime_data = BridgeRuntimeData(
        selection=parse_selection(entry.options),
        descriptions=parse_descriptions(entry.options),
    )
    async_setup_services(hass)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: LLMBridgeConfigEntry
) -> bool:
    """Unload LLM Bridge."""
    async_unload_services(hass)
    return True
