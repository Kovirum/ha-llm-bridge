"""LLM platform tools for LLM Bridge."""

from __future__ import annotations

import logging

import probatio

from homeassistant.components.llm import LLMTools
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import llm

from .const import DOMAIN, LLM_TOOL_CALL, LLM_TOOL_LIST
from .core import (
    async_call_external_tool,
    async_list_selected_tools,
    get_loaded_selection,
)

_LOGGER = logging.getLogger(__name__)


class ListExternalToolsTool(llm.Tool):
    """Tool to list external tools enabled in LLM Bridge."""

    name = LLM_TOOL_LIST
    title = "List external tools"
    description = (
        "Returns all external LLM tools currently enabled in LLM Bridge, "
        "including their API ID, name, description, and JSON parameter schema. "
        f"Call this before {LLM_TOOL_CALL}."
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
        selection = get_loaded_selection(hass)
        tools = await async_list_selected_tools(hass, selection, llm_context)
        return llm.ToolResult(data={"tools": [tool.as_dict() for tool in tools]})


class CallExternalToolTool(llm.Tool):
    """Tool to call an external tool enabled in LLM Bridge."""

    name = LLM_TOOL_CALL
    title = "Call external tool"
    description = (
        "Calls an external LLM tool enabled in LLM Bridge by its name. "
        f"Use {LLM_TOOL_LIST} first to discover available tools and their "
        "arguments. Pass api_id when more than one API provides the tool name."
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
        selection = get_loaded_selection(hass)
        try:
            return await async_call_external_tool(
                hass,
                selection,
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
        tools=[ListExternalToolsTool(), CallExternalToolTool()],
        prompt=(
            f"Use {LLM_TOOL_LIST} to discover which external tools are enabled, "
            f"then use {LLM_TOOL_CALL} to invoke one of them."
        ),
    )
