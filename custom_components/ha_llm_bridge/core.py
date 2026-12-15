"""Core discovery and invocation logic for LLM Bridge."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import logging
from typing import Any

import probatio

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import llm

from .const import ALL_TOOLS, CONF_TOOLS, DOMAIN

_LOGGER = logging.getLogger(__name__)

# Maps an API ID to the tools that may be exposed from it.
# None means every tool of that API is allowed.
type ToolSelection = dict[str, frozenset[str] | None]

# JSON-serializable representation of a selection as stored in entry options.
type RawToolSelection = dict[str, list[str]]


class BridgeError(HomeAssistantError):
    """Base error raised by LLM Bridge."""


class ToolNotAvailableError(BridgeError):
    """Raised when a requested tool is not enabled or does not exist."""


class AmbiguousToolError(BridgeError):
    """Raised when a tool name matches more than one enabled API."""


class InvalidToolArgumentsError(BridgeError):
    """Raised when tool arguments do not match the tool's schema."""


@dataclass(slots=True)
class BridgeRuntimeData:
    """Runtime data stored on the config entry."""

    selection: ToolSelection


@dataclass(slots=True)
class BridgeTool:
    """A tool exposed by an LLM API that is allowed through LLM Bridge."""

    api_id: str
    api_name: str
    requires_admin: bool
    instance: llm.APIInstance
    tool: llm.Tool
    parameters: dict[str, Any]
    annotations: dict[str, bool] | None

    @property
    def name(self) -> str:
        """Return the upstream tool name."""
        return self.tool.name

    @property
    def description(self) -> str:
        """Return the upstream tool description."""
        return self.tool.description or ""

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable description of the tool."""
        data: dict[str, Any] = {
            "api_id": self.api_id,
            "api_name": self.api_name,
            "requires_admin": self.requires_admin,
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }
        if title := getattr(self.tool, "title", None):
            data["title"] = title
        if self.annotations is not None:
            data["annotations"] = self.annotations
        return data


@dataclass(slots=True)
class ApiTools:
    """An LLM API together with its exposed tools."""

    api_id: str
    api_name: str
    requires_admin: bool
    tools: list[BridgeTool]


def parse_selection(options: Mapping[str, Any]) -> ToolSelection:
    """Parse stored entry options into a tool selection."""
    raw = options.get(CONF_TOOLS)
    if not isinstance(raw, Mapping):
        return {}

    selection: ToolSelection = {}
    for api_id, names in raw.items():
        if not isinstance(api_id, str) or not api_id:
            continue
        if not isinstance(names, (list, tuple, set, frozenset)):
            continue
        cleaned = {name for name in names if isinstance(name, str) and name}
        if ALL_TOOLS in cleaned:
            selection[api_id] = None
        elif cleaned:
            selection[api_id] = frozenset(cleaned)
    return selection


def serialize_selection(selection: ToolSelection) -> RawToolSelection:
    """Serialize a tool selection into the stored options format."""
    result: RawToolSelection = {}
    for api_id in sorted(selection):
        names = selection[api_id]
        if names is None:
            result[api_id] = [ALL_TOOLS]
        elif names:
            result[api_id] = sorted(names)
    return result


def selection_allows(selection: ToolSelection, api_id: str, tool_name: str) -> bool:
    """Return whether a tool from an API is enabled."""
    if api_id not in selection:
        return False
    names = selection[api_id]
    return names is None or tool_name in names


def get_loaded_selection(hass: HomeAssistant) -> ToolSelection:
    """Return the selection of the loaded config entry, if any."""
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        runtime_data = getattr(entry, "runtime_data", None)
        if isinstance(runtime_data, BridgeRuntimeData):
            return runtime_data.selection
        return parse_selection(entry.options)
    return {}


def create_llm_context(
    hass: HomeAssistant,
    *,
    context: Context | None = None,
    user_id: str | None = None,
) -> llm.LLMContext:
    """Create an LLM context for service and configuration flow callers.

    For LLM platform tools the incoming LLM context is used unchanged. Service
    calls keep the context of the action call, which preserves the calling
    user for permission checks such as admin-only LLM APIs.
    """
    call_context = context
    if call_context is None and user_id is not None:
        call_context = Context(user_id=user_id)
    return llm.LLMContext(
        platform=DOMAIN,
        context=call_context,
        language=hass.config.language,
        assistant="conversation",
        device_id=None,
    )


def _is_own_tool(tool: llm.Tool) -> bool:
    """Return whether a tool belongs to LLM Bridge itself."""
    if getattr(tool, "integration", None) == DOMAIN:
        return True
    wrapped = getattr(tool, "tool", None)
    return getattr(wrapped, "integration", None) == DOMAIN


def _annotations_to_dict(tool: llm.Tool) -> dict[str, bool] | None:
    """Serialize tool safety annotations when available."""
    annotations = getattr(tool, "annotations", None)
    if annotations is None:
        return None
    result: dict[str, bool] = {}
    for field in ("read_only", "destructive", "idempotent", "open_world"):
        value = getattr(annotations, field, None)
        if isinstance(value, bool):
            result[field] = value
    return result or None


def _parameters_schema(instance: llm.APIInstance, tool: llm.Tool) -> dict[str, Any]:
    """Convert a tool's parameter schema to JSON Schema."""
    parameters = getattr(tool, "parameters", None)
    if parameters is None:
        return {"type": "object", "properties": {}}

    try:
        schema = probatio.to_openapi(
            parameters,
            custom_serializer=instance.custom_serializer,
        )
    except Exception as err:  # noqa: BLE001 - a broken tool must not break listing
        _LOGGER.warning(
            "Could not serialize parameters for tool %s from API %s: %s",
            tool.name,
            instance.api.id,
            err,
        )
        return {"type": "object"}

    if not isinstance(schema, dict):
        return {"type": "object"}
    return schema


def _make_bridge_tool(
    instance: llm.APIInstance,
    tool: llm.Tool,
) -> BridgeTool:
    """Create a bridge tool wrapper."""
    return BridgeTool(
        api_id=instance.api.id,
        api_name=instance.api.name,
        requires_admin=instance.api.requires_admin,
        instance=instance,
        tool=tool,
        parameters=_parameters_schema(instance, tool),
        annotations=_annotations_to_dict(tool),
    )


async def _async_get_api_tools(
    hass: HomeAssistant,
    api: llm.API,
    llm_context: llm.LLMContext,
    selection: ToolSelection | None,
    *,
    config_flow_discovery: bool = False,
) -> ApiTools | None:
    """Return the allowed tools of an authorized API instance.

    Configuration flow HTTP endpoints are administrator-only, but their flow
    context does not include the user ID of the administrator running the flow.
    During config flow discovery, admin-only APIs are therefore initialized
    directly so they can appear in the catalog. Runtime calls always go through
    the authorized helper.
    """
    try:
        if (
            config_flow_discovery
            and api.requires_admin
            and (llm_context.context is None or llm_context.context.user_id is None)
        ):
            instance = await api.async_get_api_instance(llm_context)
        else:
            instance = await llm.async_get_authorized_api_instance(api, llm_context)
    except Unauthorized:
        _LOGGER.debug("Not authorized to inspect LLM API %s", api.id)
        return None
    except Exception as err:  # noqa: BLE001 - skip a broken API during discovery
        _LOGGER.debug(
            "Could not initialize LLM API %s: %s", api.id, err, exc_info=True
        )
        return None

    tools: list[BridgeTool] = []
    for tool in instance.tools:
        if _is_own_tool(tool):
            continue
        if selection is not None and not selection_allows(
            selection, api.id, tool.name
        ):
            continue
        tools.append(_make_bridge_tool(instance, tool))

    tools.sort(key=lambda item: item.name.casefold())
    return ApiTools(
        api_id=api.id,
        api_name=api.name,
        requires_admin=api.requires_admin,
        tools=tools,
    )


async def async_discover_apis(
    hass: HomeAssistant,
    llm_context: llm.LLMContext,
    *,
    config_flow_discovery: bool = False,
) -> list[ApiTools]:
    """Discover registered LLM APIs and their tools.

    With config_flow_discovery enabled, admin-only APIs are included even though
    the administrator-only config flow does not carry a user ID in its context.
    """
    apis = sorted(
        llm.async_get_apis(hass),
        key=lambda api: (api.name.casefold(), api.id),
    )
    result: list[ApiTools] = []
    for api in apis:
        api_tools = await _async_get_api_tools(
            hass,
            api,
            llm_context,
            None,
            config_flow_discovery=config_flow_discovery,
        )
        if api_tools is not None:
            result.append(api_tools)
    return result


async def async_list_selected_tools(
    hass: HomeAssistant,
    selection: ToolSelection,
    llm_context: llm.LLMContext,
) -> list[BridgeTool]:
    """Return all enabled tools that are currently available."""
    apis_by_id = {api.id: api for api in llm.async_get_apis(hass)}
    tools: list[BridgeTool] = []
    for api_id in sorted(selection):
        api = apis_by_id.get(api_id)
        if api is None:
            continue
        api_tools = await _async_get_api_tools(hass, api, llm_context, selection)
        if api_tools is not None:
            tools.extend(api_tools.tools)
    return tools


def _find_tool(instance: llm.APIInstance, tool_name: str) -> llm.Tool | None:
    """Find an exposed upstream tool by name."""
    for tool in instance.tools:
        if tool.name == tool_name and not _is_own_tool(tool):
            return tool
    return None


def _validate_tool_args(tool: llm.Tool, tool_args: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize arguments using the upstream tool schema."""
    args = dict(tool_args)
    schema = getattr(tool, "parameters", None)
    if schema is None or not callable(schema):
        return args
    try:
        validated = schema(args)
    except Exception as err:  # noqa: BLE001 - normalize all schema errors
        raise InvalidToolArgumentsError(
            f"Invalid arguments for tool '{tool.name}': {err}"
        ) from err
    if not isinstance(validated, dict):
        raise InvalidToolArgumentsError(
            f"Tool '{tool.name}' did not validate arguments as an object."
        )
    return validated


async def _async_invoke_tool(
    instance: llm.APIInstance,
    tool: llm.Tool,
    tool_args: Mapping[str, Any],
    tool_input_id: str | None,
) -> llm.ToolResult:
    """Validate arguments and invoke an upstream tool."""
    validated_args = _validate_tool_args(tool, tool_args)
    input_kwargs: dict[str, Any] = {
        "tool_name": tool.name,
        "tool_args": validated_args,
    }
    if tool_input_id is not None:
        input_kwargs["id"] = tool_input_id
    result = await instance.async_call_tool(llm.ToolInput(**input_kwargs))
    if isinstance(result, llm.ToolResult):
        return result
    return llm.ToolResult(data=result)


def tool_result_error_message(result: llm.ToolResult) -> str:
    """Extract a human-readable error message from a tool result."""
    data = result.data
    if isinstance(data, Mapping):
        for key in ("error", "message"):
            value = data.get(key)
            if isinstance(value, str) and value:
                return value
    return "The external tool reported an error."


async def async_call_external_tool(
    hass: HomeAssistant,
    selection: ToolSelection,
    llm_context: llm.LLMContext,
    tool_name: str,
    tool_args: Mapping[str, Any] | None = None,
    *,
    api_id: str | None = None,
    tool_input_id: str | None = None,
) -> llm.ToolResult:
    """Call an enabled upstream tool by name, optionally scoped to one API."""
    if not selection:
        raise ToolNotAvailableError(
            "No external tools are enabled in LLM Bridge."
        )

    args = tool_args or {}
    apis_by_id = {api.id: api for api in llm.async_get_apis(hass)}

    if api_id is not None:
        if api_id not in selection:
            raise ToolNotAvailableError(
                f"LLM API '{api_id}' is not enabled in LLM Bridge."
            )
        if not selection_allows(selection, api_id, tool_name):
            raise ToolNotAvailableError(
                f"Tool '{tool_name}' is not enabled for LLM API '{api_id}'."
            )
        api = apis_by_id.get(api_id)
        if api is None:
            raise ToolNotAvailableError(f"LLM API '{api_id}' is not available.")
        instance = await llm.async_get_authorized_api_instance(api, llm_context)
        tool = _find_tool(instance, tool_name)
        if tool is None:
            raise ToolNotAvailableError(
                f"Tool '{tool_name}' is not provided by LLM API '{api_id}'."
            )
        return await _async_invoke_tool(instance, tool, args, tool_input_id)

    candidate_api_ids = sorted(
        api_id
        for api_id, names in selection.items()
        if names is None or tool_name in names
    )

    matches: list[tuple[llm.APIInstance, llm.Tool]] = []
    first_error: Exception | None = None
    for candidate_id in candidate_api_ids:
        api = apis_by_id.get(candidate_id)
        if api is None:
            continue
        try:
            instance = await llm.async_get_authorized_api_instance(api, llm_context)
        except Exception as err:  # noqa: BLE001 - report after checking other APIs
            if first_error is None:
                first_error = err
            continue
        tool = _find_tool(instance, tool_name)
        if tool is not None:
            matches.append((instance, tool))

    if not matches:
        if first_error is not None:
            raise first_error
        raise ToolNotAvailableError(
            f"Tool '{tool_name}' is not enabled or is not available."
        )

    if len(matches) > 1:
        providers = ", ".join(sorted(instance.api.id for instance, _ in matches))
        raise AmbiguousToolError(
            f"Tool '{tool_name}' is provided by multiple LLM APIs ({providers}). "
            "Pass api_id to choose one."
        )

    instance, tool = matches[0]
    return await _async_invoke_tool(instance, tool, args, tool_input_id)
