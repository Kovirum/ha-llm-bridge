"""Services for LLM Bridge."""
from __future__ import annotations

import logging
from typing import Any

import json
import voluptuous as vol

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    SupportsResponse,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.llm import LLMContext, ToolInput

from .const import CONF_LLM_HASS_API, DOMAIN

_LOGGER = logging.getLogger(__name__)

SERVICE_LIST_TOOLS = "list_tools"
SERVICE_CALL_TOOL = "call_tool"

CALL_TOOL_SCHEMA = vol.Schema({
    vol.Required("tool_name"): cv.string,
    vol.Optional("tool_args", default={}): dict,
})


def _is_json_serializable(value) -> bool:
    """Проверить, можно ли сериализовать значение в JSON."""
    try:
        json.dumps(value)
        return True
    except (TypeError, ValueError):
        return False
        
def _schema_key_to_json(key) -> tuple[str, dict]:
    """Преобразовать vol.Schema-ключ в (имя, JSON-описание)."""
    if isinstance(key, vol.Marker):
        name = key.schema
        required = isinstance(key, vol.Required)
        description = getattr(key, "description", "") or ""
        default = getattr(key, "default", vol.UNDEFINED)

        info = {}
        if description:
            info["description"] = description

        # default может быть callable (фабрикой) — вызываем, если это возможно
        if default is not vol.UNDEFINED:
            if callable(default):
                try:
                    default = default()
                except Exception:
                    default = None
            if default is not None and _is_json_serializable(default):
                info["default"] = default

        if required:
            info["required"] = True
        return name, info
    return str(key), {}


def _vol_type_to_json(t) -> dict:
    """Грубое преобразование типа vol в JSON Schema тип."""
    if t is str:
        return {"type": "string"}
    if t is int:
        return {"type": "integer"}
    if t is float:
        return {"type": "number"}
    if t is bool:
        return {"type": "boolean"}
    if isinstance(t, vol.In):
        return {"type": "string", "enum": list(t.container)}
    if isinstance(t, (vol.Schema, dict)):
        nested = t.schema if isinstance(t, vol.Schema) else t
        props = {}
        required = []
        for k in nested:
            n, info = _schema_key_to_json(k)
            typ = nested[k] if not isinstance(k, vol.Marker) else _marker_type(k)
            prop = _vol_type_to_json(typ)
            for k2, v in info.items():
                if k2 == "required":
                    if v:
                        required.append(n)
                else:
                    prop[k2] = v
            props[n] = prop
        result = {"type": "object", "properties": props}
        if required:
            result["required"] = required
        return result
    if isinstance(t, list):
        return {"type": "array"}
    return {"type": "string"}


def _marker_type(marker) -> type:
    """Попытаться получить тип из vol.Marker."""
    # У vol.Marker может быть schema_type или value
    for attr in ("schema_type", "value", "schema"):
        val = getattr(marker, attr, None)
        if isinstance(val, type):
            return val
    return str


def _tool_to_dict(tool) -> dict:
    """Сериализовать Tool в расширенное описание для LLM."""
    data = {
        "name": tool.name,
        "description": tool.description,
    }
    params = getattr(tool, "parameters", None)
    if params is not None:
        try:
            schema = params.schema if isinstance(params, vol.Schema) else params
            properties = {}
            required = []
            for key in schema:
                name, info = _schema_key_to_json(key)
                typ = schema[key]
                prop = _vol_type_to_json(typ)
                for k, v in info.items():
                    if k == "required":
                        if v:
                            required.append(name)
                    else:
                        prop[k] = v
                properties[name] = prop
            data["parameters"] = {"type": "object", "properties": properties}
            if required:
                data["parameters"]["required"] = required
        except Exception as err:
            _LOGGER.debug("Could not serialize parameters for %s: %s", tool.name, err)
    return data

async def async_setup_services(hass: HomeAssistant) -> None:
    """Set up services."""

    def _get_selected_api_ids(hass: HomeAssistant) -> list[str] | None:
        """Return selected API IDs, or None if all APIs should be used."""
        return hass.data.get(DOMAIN, {}).get("selected_apis")

    def _filter_apis(hass: HomeAssistant, apis):
        """Filter API list based on selected API IDs."""
        selected = _get_selected_api_ids(hass)
        if selected is None:
            return apis
        selected_set = set(selected)
        return [api for api in apis if api.id in selected_set]

    async def handle_list_tools(call: ServiceCall) -> dict[str, Any]:
        """Return all tools from selected LLM APIs."""
        from homeassistant.helpers import llm

        llm_context = LLMContext(
            platform=DOMAIN,
            context=call.context,
            language="en",
            assistant="conversation",
            device_id=None,
        )

        apis = _filter_apis(hass, llm.async_get_apis(hass))
        all_tools = []
        for api in apis:
            try:
                instance = await api.async_get_api_instance(llm_context)
                for tool in instance.tools:
                    all_tools.append(_tool_to_dict(tool) | {"api_id": api.id})
            except Exception as err:
                _LOGGER.debug("Could not get tools from API %s: %s", api.id, err)

        return {"tools": all_tools}

    async def handle_call_tool(call: ServiceCall) -> dict[str, Any]:
        """Call a tool by name from selected LLM APIs."""
        from homeassistant.helpers import llm

        tool_name = call.data["tool_name"]
        tool_args = call.data.get("tool_args", {})

        llm_context = LLMContext(
            platform=DOMAIN,
            context=call.context,
            language="en",
            assistant="conversation",
            device_id=None,
        )

        apis = _filter_apis(hass, llm.async_get_apis(hass))
        for api in apis:
            try:
                instance = await api.async_get_api_instance(llm_context)
                for tool in instance.tools:
                    if tool.name == tool_name:
                        tool_input = ToolInput(
                            tool_name=tool_name,
                            tool_args=tool_args,
                        )
                        result = await instance.async_call_tool(tool_input)
                        if hasattr(result, "data"):
                            return result.data
                        return result
            except Exception as err:
                _LOGGER.error(
                    "Error calling tool %s via API %s: %s", tool_name, api.id, err
                )

        return {"error": f"Tool '{tool_name}' not found"}

    hass.services.async_register(
        DOMAIN,
        SERVICE_LIST_TOOLS,
        handle_list_tools,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CALL_TOOL,
        handle_call_tool,
        schema=CALL_TOOL_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )