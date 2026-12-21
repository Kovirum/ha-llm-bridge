"""Services for LLM Bridge."""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)

from .const import (
    DOMAIN,
    SERVICE_CALL_TOOL,
    SERVICE_LIST_APIS,
    SERVICE_LIST_TOOLS,
)
from .core import (
    AmbiguousToolError,
    InvalidToolArgumentsError,
    ToolNotAvailableError,
    async_call_external_tool,
    async_list_apis,
    async_list_selected_tools,
    create_llm_context,
    get_loaded_bridge_data,
    tool_result_error_message,
)

LIST_TOOLS_SCHEMA = probatio.Schema(
    {
        probatio.Optional("api_id"): str,
    }
)

CALL_TOOL_SCHEMA = probatio.Schema(
    {
        probatio.Required("tool_name"): str,
        probatio.Optional("api_id"): str,
        probatio.Optional("tool_args", default={}): dict,
    }
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register LLM Bridge services."""

    async def handle_list_apis(call: ServiceCall) -> dict[str, Any]:
        """Return enabled external APIs with their exposed tool counts."""
        bridge_data = get_loaded_bridge_data(hass)
        llm_context = create_llm_context(hass, context=call.context)
        apis = await async_list_apis(
            hass,
            bridge_data.selection,
            llm_context,
            bridge_data.descriptions,
        )
        return {"apis": [api.as_dict() for api in apis]}

    async def handle_list_tools(call: ServiceCall) -> dict[str, Any]:
        """Return enabled external tools with their JSON schemas."""
        bridge_data = get_loaded_bridge_data(hass)
        llm_context = create_llm_context(hass, context=call.context)
        try:
            tools = await async_list_selected_tools(
                hass,
                bridge_data.selection,
                llm_context,
                bridge_data.descriptions,
                api_id=call.data.get("api_id") or None,
            )
        except ToolNotAvailableError as err:
            raise ServiceValidationError(str(err)) from err
        return {"tools": [tool.as_dict() for tool in tools]}

    async def handle_call_tool(call: ServiceCall) -> dict[str, Any]:
        """Call an enabled external tool by name."""
        bridge_data = get_loaded_bridge_data(hass)
        llm_context = create_llm_context(hass, context=call.context)
        try:
            result = await async_call_external_tool(
                hass,
                bridge_data.selection,
                llm_context,
                call.data["tool_name"],
                call.data.get("tool_args") or {},
                api_id=call.data.get("api_id") or None,
            )
        except (
            ToolNotAvailableError,
            AmbiguousToolError,
            InvalidToolArgumentsError,
        ) as err:
            raise ServiceValidationError(str(err)) from err
        except Unauthorized as err:
            raise ServiceValidationError(
                "You are not authorized to call this tool."
            ) from err

        if result.error:
            raise HomeAssistantError(tool_result_error_message(result))

        data = result.data
        if isinstance(data, dict):
            return data
        return {"result": data}

    if hass.services.has_service(DOMAIN, SERVICE_LIST_APIS):
        return

    hass.services.async_register(
        DOMAIN,
        SERVICE_LIST_APIS,
        handle_list_apis,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LIST_TOOLS,
        handle_list_tools,
        schema=LIST_TOOLS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CALL_TOOL,
        handle_call_tool,
        schema=CALL_TOOL_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )


@callback
def async_unload_services(hass: HomeAssistant) -> None:
    """Remove LLM Bridge services."""
    for service in (SERVICE_LIST_APIS, SERVICE_LIST_TOOLS, SERVICE_CALL_TOOL):
        if hass.services.has_service(DOMAIN, service):
            hass.services.async_remove(DOMAIN, service)
