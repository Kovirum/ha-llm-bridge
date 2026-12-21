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

from .const import (
    ALL_TOOLS,
    CONF_API_DESCRIPTIONS,
    CONF_DESCRIPTIONS,
    CONF_TOOL_DESCRIPTIONS,
    CONF_TOOLS,
    DOMAIN,
    MAX_DESCRIPTION_LENGTH,
)

_LOGGER = logging.getLogger(__name__)

# Maps an API ID to the tools that may be exposed from it.
# None means every tool of that API is allowed.
type ToolSelection = dict[str, frozenset[str] | None]

# JSON-serializable representation of a selection as stored in entry options.
type RawToolSelection = dict[str, list[str]]

# Configured descriptions keyed by API ID and by API ID + tool name.
type ApiDescriptions = dict[str, str]
type ToolDescriptions = dict[str, dict[str, str]]
type RawDescriptions = dict[str, dict[str, Any]]


def normalize_description(value: Any) -> str:
    """Normalize a bridge-local description for model-facing output."""
    if not isinstance(value, str):
        return ""
    collapsed = " ".join(value.split())
    if len(collapsed) <= MAX_DESCRIPTION_LENGTH:
        return collapsed
    return f"{collapsed[: MAX_DESCRIPTION_LENGTH - 1].rstrip()}…"


def parse_descriptions(options: Mapping[str, Any]) -> BridgeDescriptions:
    """Parse stored bridge-local descriptions from entry options."""
    raw = options.get(CONF_DESCRIPTIONS)
    if not isinstance(raw, Mapping):
        return BridgeDescriptions({}, {})

    api_descriptions: ApiDescriptions = {}
    raw_apis = raw.get(CONF_API_DESCRIPTIONS)
    if isinstance(raw_apis, Mapping):
        for api_id, value in raw_apis.items():
            if not isinstance(api_id, str) or not api_id:
                continue
            if description := normalize_description(value):
                api_descriptions[api_id] = description

    tool_descriptions: ToolDescriptions = {}
    raw_tools = raw.get(CONF_TOOL_DESCRIPTIONS)
    if isinstance(raw_tools, Mapping):
        for api_id, tools in raw_tools.items():
            if (
                not isinstance(api_id, str)
                or not api_id
                or not isinstance(tools, Mapping)
            ):
                continue
            normalized_tools: dict[str, str] = {}
            for tool_name, value in tools.items():
                if not isinstance(tool_name, str) or not tool_name:
                    continue
                if description := normalize_description(value):
                    normalized_tools[tool_name] = description
            if normalized_tools:
                tool_descriptions[api_id] = normalized_tools

    return BridgeDescriptions(api_descriptions, tool_descriptions)


def serialize_descriptions(descriptions: BridgeDescriptions) -> RawDescriptions:
    """Serialize bridge-local descriptions into the stored options format."""
    result: RawDescriptions = {}
    if descriptions.apis:
        result[CONF_API_DESCRIPTIONS] = {
            api_id: descriptions.apis[api_id] for api_id in sorted(descriptions.apis)
        }
    tools: dict[str, dict[str, str]] = {}
    for api_id in sorted(descriptions.tools):
        api_tools = descriptions.tools[api_id]
        if api_tools:
            tools[api_id] = {name: api_tools[name] for name in sorted(api_tools)}
    if tools:
        result[CONF_TOOL_DESCRIPTIONS] = tools
    return result


class BridgeError(HomeAssistantError):
    """Base error raised by LLM Bridge."""


class ToolNotAvailableError(BridgeError):
    """Raised when a requested tool is not enabled or does not exist."""


class AmbiguousToolError(BridgeError):
    """Raised when a tool name matches more than one enabled API."""


class InvalidToolArgumentsError(BridgeError):
    """Raised when tool arguments do not match the tool's schema."""


@dataclass(frozen=True, slots=True)
class BridgeDescriptions:
    """Bridge-local descriptions that decorate already visible items."""

    apis: ApiDescriptions
    tools: ToolDescriptions

    def api_description(self, api_id: str, native: Any = None) -> str:
        """Return the effective description for an API."""
        if description := self.apis.get(api_id):
            return description
        return native if isinstance(native, str) else ""

    def tool_description(
        self,
        api_id: str,
        tool_name: str,
        native: Any = None,
    ) -> str:
        """Return the effective description for a tool."""
        if description := self.tools.get(api_id, {}).get(tool_name):
            return description
        return native if isinstance(native, str) else ""


@dataclass(slots=True)
class BridgeRuntimeData:
    """Runtime data stored on the config entry."""

    selection: ToolSelection
    descriptions: BridgeDescriptions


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
    description_override: str | None = None

    @property
    def name(self) -> str:
        """Return the upstream tool name."""
        return self.tool.name

    @property
    def description(self) -> str:
        """Return the effective tool description."""
        if self.description_override is not None:
            return self.description_override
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


@dataclass(slots=True)
class ApiSummary:
    """A discoverable LLM API with its exposed tool count."""

    api_id: str
    name: str
    description: str
    tool_count: int

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable summary of the API."""
        return {
            "api_id": self.api_id,
            "name": self.name,
            "description": self.description,
            "tool_count": self.tool_count,
        }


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


def get_loaded_bridge_data(hass: HomeAssistant) -> BridgeRuntimeData:
    """Return the runtime data of the loaded config entry, if any."""
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        runtime_data = getattr(entry, "runtime_data", None)
        if isinstance(runtime_data, BridgeRuntimeData):
            return runtime_data
        return BridgeRuntimeData(
            parse_selection(entry.options),
            parse_descriptions(entry.options),
        )
    return BridgeRuntimeData({}, BridgeDescriptions({}, {}))


def get_loaded_selection(hass: HomeAssistant) -> ToolSelection:
    """Return the selection of the loaded config entry, if any."""
    return get_loaded_bridge_data(hass).selection


def get_loaded_descriptions(hass: HomeAssistant) -> BridgeDescriptions:
    """Return the descriptions of the loaded config entry, if any."""
    return get_loaded_bridge_data(hass).descriptions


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
    descriptions: BridgeDescriptions,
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
        description_override=descriptions.tools.get(instance.api.id, {}).get(tool.name),
    )


async def _async_resolve_api_tools(
    hass: HomeAssistant,
    api: llm.API,
    llm_context: llm.LLMContext,
    selection: ToolSelection | None,
    *,
    config_flow_discovery: bool = False,
) -> tuple[llm.APIInstance, list[llm.Tool]] | None:
    """Return an authorized API instance and its allowed tools.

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

    tools: list[llm.Tool] = []
    for tool in instance.tools:
        if _is_own_tool(tool):
            continue
        if selection is not None and not selection_allows(
            selection, api.id, tool.name
        ):
            continue
        tools.append(tool)

    tools.sort(key=lambda item: item.name.casefold())
    return instance, tools


async def _async_get_api_tools(
    hass: HomeAssistant,
    api: llm.API,
    llm_context: llm.LLMContext,
    selection: ToolSelection | None,
    descriptions: BridgeDescriptions | None = None,
    *,
    config_flow_discovery: bool = False,
) -> ApiTools | None:
    """Return an API together with wrappers for its allowed tools."""
    resolved = await _async_resolve_api_tools(
        hass,
        api,
        llm_context,
        selection,
        config_flow_discovery=config_flow_discovery,
    )
    if resolved is None:
        return None
    instance, selected_tools = resolved
    effective_descriptions = descriptions or BridgeDescriptions({}, {})
    return ApiTools(
        api_id=api.id,
        api_name=api.name,
        requires_admin=api.requires_admin,
        tools=[
            _make_bridge_tool(instance, tool, effective_descriptions)
            for tool in selected_tools
        ],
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


async def async_list_apis(
    hass: HomeAssistant,
    selection: ToolSelection,
    llm_context: llm.LLMContext,
    descriptions: BridgeDescriptions | None = None,
) -> list[ApiSummary]:
    """Return authorized APIs that currently expose at least one enabled tool."""
    if not selection:
        return []

    effective_descriptions = descriptions or BridgeDescriptions({}, {})
    apis_by_id = {api.id: api for api in llm.async_get_apis(hass)}
    result: list[ApiSummary] = []
    for api_id in sorted(selection):
        api = apis_by_id.get(api_id)
        if api is None:
            continue
        resolved = await _async_resolve_api_tools(
            hass,
            api,
            llm_context,
            selection,
        )
        if resolved is None:
            continue
        _, tools = resolved
        if not tools:
            continue
        result.append(
            ApiSummary(
                api_id=api.id,
                name=api.name,
                description=effective_descriptions.api_description(
                    api.id,
                    getattr(api, "description", None),
                ),
                tool_count=len(tools),
            )
        )
    return result


async def async_list_selected_tools(
    hass: HomeAssistant,
    selection: ToolSelection,
    llm_context: llm.LLMContext,
    descriptions: BridgeDescriptions | None = None,
    *,
    api_id: str | None = None,
) -> list[BridgeTool]:
    """Return enabled tools that are currently available.

    Without api_id, all selected APIs are scanned. With api_id, only that API is
    initialized and missing, disabled, or unauthorized APIs share one error.
    """
    effective_descriptions = descriptions or BridgeDescriptions({}, {})
    apis_by_id = {api.id: api for api in llm.async_get_apis(hass)}

    if api_id is not None:
        api = apis_by_id.get(api_id)
        if api is None or api_id not in selection:
            raise ToolNotAvailableError(f"LLM API '{api_id}' is not available.")
        api_tools = await _async_get_api_tools(
            hass,
            api,
            llm_context,
            selection,
            effective_descriptions,
        )
        if api_tools is None:
            raise ToolNotAvailableError(f"LLM API '{api_id}' is not available.")
        return api_tools.tools

    tools: list[BridgeTool] = []
    for selected_api_id in sorted(selection):
        api = apis_by_id.get(selected_api_id)
        if api is None:
            continue
        api_tools = await _async_get_api_tools(
            hass,
            api,
            llm_context,
            selection,
            effective_descriptions,
        )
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
