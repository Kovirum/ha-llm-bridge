"""LLM platform tools for LLM Bridge."""

from __future__ import annotations

import logging

import probatio

from homeassistant.components.llm import LLMTools
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import llm

from .const import (
    DOMAIN,
    LLM_TOOL_CALL,
    LLM_TOOL_LIST,
    LLM_TOOL_LIST_APIS,
    LLM_TOOL_LIST_TOOLS_IN_API,
)
from .core import (
    ToolNotAvailableError,
    async_call_external_tool,
    async_list_apis,
    async_list_selected_tools,
    get_loaded_bridge_data,
)

_LOGGER = logging.getLogger(__name__)


class ListApisTool(llm.Tool):
    """Tool to list external LLM APIs enabled in LLM Bridge."""

    name = LLM_TOOL_LIST_APIS
    title = "List external APIs"
    description = (
        "Returns external LLM APIs currently available through LLM Bridge with "
        "their IDs, names, optional descriptions, and tool counts. Prefer this "
        f"before {LLM_TOOL_LIST_TOOLS_IN_API} and {LLM_TOOL_CALL}."
    )
    parameters = probatio.Schema({})
    integration = DOMAIN

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> llm.ToolResult:
        """Return enabled external APIs."""
        bridge_data = get_loaded_bridge_data(hass)
        apis = await async_list_apis(
            hass,
            bridge_data.selection,
            llm_context,
            bridge_data.descriptions,
        )
        return llm.ToolResult(data={"apis": [api.as_dict() for api in apis]})


class ListToolsInApiTool(llm.Tool):
    """Tool to list external tools exposed by one LLM API."""

    name = LLM_TOOL_LIST_TOOLS_IN_API
    title = "List tools in external API"
    description = (
        "Returns the enabled external tools provided by one LLM API, including "
        "their descriptions and JSON parameter schemas. Use this after "
        f"{LLM_TOOL_LIST_APIS}, then pass the same api_id to {LLM_TOOL_CALL}."
    )
    parameters = probatio.Schema(
        {
            probatio.Required(
                "api_id",
                description="ID of the external LLM API returned by list_apis.",
            ): str,
        }
    )
    integration = DOMAIN

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> llm.ToolResult:
        """Return tools provided by one external API."""
        api_id = tool_input.tool_args["api_id"]
        bridge_data = get_loaded_bridge_data(hass)
        try:
            tools = await async_list_selected_tools(
                hass,
                bridge_data.selection,
                llm_context,
                bridge_data.descriptions,
                api_id=api_id,
            )
        except ToolNotAvailableError as err:
            return llm.ToolResult(data={"error": str(err)}, error=True)
        return llm.ToolResult(data={"tools": [tool.as_dict() for tool in tools]})


class ListExternalToolsTool(llm.Tool):
    """Tool to list external tools enabled in LLM Bridge."""

    name = LLM_TOOL_LIST
    title = "List external tools"
    description = (
        "Compatibility tool that returns every external LLM tool enabled in "
        "LLM Bridge, including its API ID, name, description, and JSON "
        "parameter schema. Prefer the cascading discovery tools "
        f"{LLM_TOOL_LIST_APIS} and {LLM_TOOL_LIST_TOOLS_IN_API} to save context."
    )
    parameters = probatio.Schema({})
    integration = DOMAIN

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> llm.ToolResult:
        """Return enabled external tools."""
        bridge_data = get_loaded_bridge_data(hass)
        tools = await async_list_selected_tools(
            hass,
            bridge_data.selection,
            llm_context,
            bridge_data.descriptions,
        )
        return llm.ToolResult(data={"tools": [tool.as_dict() for tool in tools]})


class CallExternalToolTool(llm.Tool):
    """Tool to call an external tool enabled in LLM Bridge."""

    name = LLM_TOOL_CALL
    title = "Call external tool"
    description = (
        "Calls an external LLM tool enabled in LLM Bridge by its name. "
        f"Use {LLM_TOOL_LIST_APIS} and {LLM_TOOL_LIST_TOOLS_IN_API} first to "
        "discover available tools and their arguments. Pass the api_id returned "
        "by those tools; it is required when more than one API provides the "
        "same tool name."
    )
    parameters = probatio.Schema(
        {
            probatio.Required(
                "tool_name",
                description="Name of the external tool to call.",
            ): str,
            probatio.Optional(
                "api_id",
                description=(
                    "ID of the LLM API that provides the tool. Required only "
                    "when the tool name is not unique."
                ),
            ): str,
            probatio.Optional(
                "tool_args",
                default={},
                description="Arguments passed to the external tool.",
            ): dict,
        }
    )
    integration = DOMAIN

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> llm.ToolResult:
        """Call an enabled external tool."""
        bridge_data = get_loaded_bridge_data(hass)
        try:
            return await async_call_external_tool(
                hass,
                bridge_data.selection,
                llm_context,
                tool_input.tool_args["tool_name"],
                tool_input.tool_args.get("tool_args") or {},
                api_id=tool_input.tool_args.get("api_id") or None,
                tool_input_id=tool_input.id,
            )
        except Unauthorized:
            return llm.ToolResult(
                data={"error": "Not authorized to call this tool."},
                error=True,
            )
        except HomeAssistantError as err:
            _LOGGER.debug("External tool call failed: %s", err)
            return llm.ToolResult(
                data={"error": str(err) or "External tool call failed."},
                error=True,
            )


@callback
def async_get_tools(
    hass: HomeAssistant,
    llm_context: llm.LLMContext,
    api_id: str,
) -> LLMTools | None:
    """Return the LLM Bridge tools for an LLM API."""
    return LLMTools(
        tools=[
            ListApisTool(),
            ListToolsInApiTool(),
            ListExternalToolsTool(),
            CallExternalToolTool(),
        ],
        prompt=(
            f"To use external tools, first call {LLM_TOOL_LIST_APIS} to choose "
            f"an API, then call {LLM_TOOL_LIST_TOOLS_IN_API} for that API to "
            f"get tool names and arguments, then call {LLM_TOOL_CALL} with the "
            "chosen tool name and api_id. Use the compatibility tool "
            f"{LLM_TOOL_LIST} only when a flat list of every enabled tool is "
            "explicitly needed."
        ),
    )
