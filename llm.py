"""LLM platform for LLM Bridge."""
from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant.components import llm
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.llm import (
    LLMContext,
    LLMTools,
    Tool,
    ToolInput,
    ToolResult,
)

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


class ListExternalToolsTool(Tool):
    """Tool to list external tools."""

    name = "list_external_tools"
    description = "Returns a list of all available external LLM tools."
    parameters = vol.Schema({})

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: ToolInput,
        llm_context: LLMContext,
    ) -> ToolResult:
        apis = llm.async_get_apis(hass)
        tools = []
        for api in apis:
            try:
                instance = await api.async_get_api_instance(llm_context)
                for tool in instance.tools:
                    tools.append({
                        "name": tool.name,
                        "description": tool.description,
                        "api_id": api.id,
                    })
            except Exception as err:
                _LOGGER.debug("Could not get tools from API %s: %s", api.id, err)
        return ToolResult(data={"tools": tools})


class CallExternalToolTool(Tool):
    """Tool to call an external tool."""

    name = "call_external_tool"
    description = "Calls an external LLM tool by name."
    parameters = vol.Schema({
        vol.Required("tool_name"): str,
        vol.Optional("tool_args", default={}): dict,
    })

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: ToolInput,
        llm_context: LLMContext,
    ) -> ToolResult:
        tool_name = tool_input.tool_args["tool_name"]
        tool_args = tool_input.tool_args.get("tool_args", {})
        apis = llm.async_get_apis(hass)
        for api in apis:
            try:
                instance = await api.async_get_api_instance(llm_context)
                for tool in instance.tools:
                    if tool.name == tool_name:
                        new_input = ToolInput(
                            tool_name=tool_name,
                            tool_args=tool_args,
                            id=tool_input.id,
                        )
                        result = await instance.async_call_tool(new_input)
                        if hasattr(result, "data"):
                            return result
                        return ToolResult(data=result)
            except Exception as err:
                _LOGGER.error(
                    "Error calling tool %s via API %s: %s", tool_name, api.id, err
                )
        return ToolResult(data={"error": f"Tool '{tool_name}' not found"}, error=True)


@callback
def async_get_tools(
    hass: HomeAssistant,
    llm_context: LLMContext,
    api_id: str,
) -> LLMTools | None:
    """Return tools for LLM Bridge."""
    return LLMTools(
        tools=[ListExternalToolsTool(), CallExternalToolTool()],
        prompt=(
            "Use list_external_tools to discover available tools, "
            "then call_external_tool to invoke them."
        ),
    )