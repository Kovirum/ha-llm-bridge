"""Config flow for LLM Bridge."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import probatio

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
)

from .const import (
    ALL_TOOLS,
    CONF_ALL_TOOLS,
    CONF_APIS,
    CONF_DESCRIPTIONS,
    CONF_TOOLS,
    CONFIG_ENTRY_VERSION,
    DOMAIN,
    MAX_DESCRIPTION_LENGTH,
    NAME,
)
from .core import (
    BridgeDescriptions,
    BridgeRuntimeData,
    RawToolSelection,
    async_discover_apis,
    create_llm_context,
    parse_descriptions,
    parse_selection,
    serialize_descriptions,
    serialize_selection,
)


@dataclass(slots=True)
class _FlowApi:
    """An API and its currently available tools for configuration flows."""

    api_id: str
    name: str
    tools: dict[str, str] = field(default_factory=dict)
    available: bool = True
    requires_admin: bool = False


def _shorten(text: str, limit: int) -> str:
    """Collapse whitespace and shorten text for selector labels."""
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    return f"{collapsed[: limit - 1].rstrip()}..."


def _tool_label(name: str, description: str, available: bool) -> str:
    """Build a readable selector label for a tool."""
    label = f"{name}: {_shorten(description, 110)}" if description else name
    label = _shorten(label, 160)
    if not available:
        label = f"{label} (currently unavailable)"
    return label


def _api_label(entry: _FlowApi) -> str:
    """Build a readable selector label for an API."""
    if not entry.available:
        return f"{entry.api_id} (currently unavailable)"
    label = f"{entry.name} ({entry.api_id})"
    if entry.requires_admin:
        label = f"{label} - admin only"
    return label


class _BridgeSelectionFlowMixin:
    """Shared two-step API and tool selection flow."""

    hass: Any
    context: Any

    def _ensure_state(self) -> None:
        """Initialize per-flow state on first use."""
        if getattr(self, "_bridge_state_ready", False):
            return
        self._bridge_state_ready = True
        self._bridge_apis: dict[str, _FlowApi] = {}
        self._bridge_catalog_loaded = False
        self._bridge_pending_apis: list[str] = []
        self._bridge_position = 0
        self._bridge_new_selection: RawToolSelection = {}
        descriptions = parse_descriptions(self._flow_options())
        self._bridge_api_descriptions: dict[str, str] = dict(descriptions.apis)
        self._bridge_tool_descriptions: dict[str, dict[str, str]] = {
            api_id: dict(tools) for api_id, tools in descriptions.tools.items()
        }
        self._bridge_description_api_id: str | None = None
        self._bridge_description_tool_name: str | None = None

    def _current_descriptions(self) -> BridgeDescriptions:
        """Return a snapshot of descriptions edited in this flow."""
        return BridgeDescriptions(
            dict(self._bridge_api_descriptions),
            {
                api_id: dict(tools)
                for api_id, tools in self._bridge_tool_descriptions.items()
            },
        )

    def _collapse_description(self, value: Any) -> str:
        """Collapse whitespace in a description input."""
        return " ".join(value.split()) if isinstance(value, str) else ""

    def _description_too_long(self, value: str) -> bool:
        """Return whether a collapsed description exceeds the length limit."""
        return len(value) > MAX_DESCRIPTION_LENGTH

    def _native_tool_description(self, api_id: str, tool_name: str) -> str:
        """Return the upstream description of a tool, when currently known."""
        entry = self._bridge_apis.get(api_id)
        if entry is None:
            return ""
        return entry.tools.get(tool_name, "")

    def _clear_tool_description(self, api_id: str, tool_name: str) -> None:
        """Remove a tool description override, restoring the upstream text."""
        api_tools = self._bridge_tool_descriptions.get(api_id)
        if api_tools is None:
            return
        api_tools.pop(tool_name, None)
        if not api_tools:
            self._bridge_tool_descriptions.pop(api_id, None)

    def _flow_options(self) -> dict[str, Any]:
        """Return the currently stored options used to seed the flow."""
        raise NotImplementedError

    def _finish_flow(self, selection: RawToolSelection) -> ConfigFlowResult:
        """Create the config entry or save the options."""
        raise NotImplementedError

    def _flow_selection(self) -> RawToolSelection:
        """Return the current stored selection in raw form."""
        return serialize_selection(parse_selection(self._flow_options()))

    def _flow_user_id(self) -> str | None:
        """Return the user ID of the user running the flow."""
        context = getattr(self, "context", None)
        if not isinstance(context, dict):
            return None
        user_id = context.get("user_id")
        return user_id if isinstance(user_id, str) else None

    async def _async_load_catalog(self) -> None:
        """Load currently available APIs and tools once per flow."""
        self._ensure_state()
        if self._bridge_catalog_loaded:
            return
        llm_context = create_llm_context(
            self.hass,
            user_id=self._flow_user_id(),
        )
        discovered = await async_discover_apis(
            self.hass,
            llm_context,
            config_flow_discovery=True,
        )
        self._bridge_apis = {
            api.api_id: _FlowApi(
                api_id=api.api_id,
                name=api.api_name,
                tools={tool.name: tool.description for tool in api.tools},
                requires_admin=api.requires_admin,
            )
            for api in discovered
        }
        self._bridge_catalog_loaded = True

    def _api_entries(self) -> list[_FlowApi]:
        """Return selectable APIs, including configured APIs that are missing."""
        entries = dict(self._bridge_apis)
        for api_id in self._flow_selection():
            if api_id not in entries:
                entries[api_id] = _FlowApi(
                    api_id=api_id,
                    name=api_id,
                    available=False,
                )
        return sorted(
            entries.values(),
            key=lambda item: (not item.available, item.name.casefold(), item.api_id),
        )

    def _tool_names_for(self, api_id: str, existing: list[str]) -> list[str]:
        """Return selectable tool names, keeping stale saved tools visible."""
        entry = self._bridge_apis.get(api_id)
        available_names = sorted(entry.tools) if entry is not None else []
        available_set = set(available_names)
        existing_names = sorted(
            {
                name
                for name in existing
                if isinstance(name, str) and name and name != ALL_TOOLS
            }
        )
        return available_names + [
            name for name in existing_names if name not in available_set
        ]

    async def _async_step_apis(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        """Select the APIs to expose, then ask for their tools."""
        await self._async_load_catalog()
        entries = self._api_entries()

        if user_input is not None:
            chosen = {str(value) for value in (user_input.get(CONF_APIS) or [])}
            selected_ids = [entry.api_id for entry in entries if entry.api_id in chosen]
            if not selected_ids:
                return self._finish_flow({})
            self._bridge_pending_apis = selected_ids
            self._bridge_position = 0
            self._bridge_new_selection = {}
            return await self.async_step_tools()

        current = self._flow_selection()
        options = [
            SelectOptionDict(
                value=entry.api_id,
                label=_api_label(entry),
            )
            for entry in entries
        ]
        default_apis = [entry.api_id for entry in entries if entry.api_id in current]

        return self.async_show_form(
            step_id=step_id,
            data_schema=probatio.Schema(
                {
                    probatio.Optional(CONF_APIS, default=default_apis): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            multiple=True,
                        )
                    ),
                }
            ),
        )

    async def async_step_tools(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Select the individual tools to expose for one API."""
        self._ensure_state()
        api_id = self._bridge_pending_apis[self._bridge_position]
        existing = list(self._flow_selection().get(api_id, []))

        if user_input is not None:
            if user_input.get(CONF_ALL_TOOLS):
                self._bridge_new_selection[api_id] = [ALL_TOOLS]
            else:
                chosen_values = {
                    str(value) for value in (user_input.get(CONF_TOOLS) or [])
                }
                chosen_tools = [
                    name
                    for name in self._tool_names_for(api_id, existing)
                    if name in chosen_values
                ]
                if chosen_tools:
                    self._bridge_new_selection[api_id] = chosen_tools

            self._bridge_position += 1
            if self._bridge_position >= len(self._bridge_pending_apis):
                return self._finish_flow(self._bridge_new_selection)

            api_id = self._bridge_pending_apis[self._bridge_position]
            existing = list(self._flow_selection().get(api_id, []))

        entry = self._bridge_apis.get(api_id)
        available_tools = entry.tools if entry is not None else {}
        selectable_names = self._tool_names_for(api_id, existing)

        tool_options = [
            SelectOptionDict(
                value=name,
                label=_tool_label(
                    name,
                    available_tools.get(name, ""),
                    name in available_tools,
                ),
            )
            for name in selectable_names
        ]

        all_tools_default = ALL_TOOLS in existing
        if existing:
            default_tools = [
                name
                for name in existing
                if isinstance(name, str) and name and name != ALL_TOOLS
            ]
        else:
            default_tools = sorted(available_tools)

        api_name = entry.name if entry is not None else api_id
        return self.async_show_form(
            step_id="tools",
            data_schema=probatio.Schema(
                {
                    probatio.Optional(
                        CONF_ALL_TOOLS,
                        default=all_tools_default,
                    ): BooleanSelector(),
                    probatio.Optional(
                        CONF_TOOLS,
                        default=default_tools,
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=tool_options,
                            multiple=True,
                        )
                    ),
                }
            ),
            description_placeholders={
                "api_name": api_name,
                "api_id": api_id,
            },
        )

    async def async_step_descriptions_api(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Choose an API whose bridge-local descriptions should be edited."""
        await self._async_load_catalog()
        entries = self._api_entries()
        if not entries:
            return self.async_abort(reason="no_apis")

        options = [
            SelectOptionDict(value=entry.api_id, label=_api_label(entry))
            for entry in entries
        ]
        valid_ids = {entry.api_id for entry in entries}

        if user_input is not None:
            api_id = str(user_input.get("api_id") or "")
            if api_id in valid_ids:
                self._bridge_description_api_id = api_id
                return await self.async_step_descriptions_menu()
            return self.async_show_form(
                step_id="descriptions_api",
                data_schema=probatio.Schema(
                    {
                        probatio.Required("api_id"): SelectSelector(
                            SelectSelectorConfig(options=options)
                        ),
                    }
                ),
                errors={"api_id": "invalid_api"},
            )

        default_api = self._bridge_description_api_id
        if default_api not in valid_ids:
            default_api = entries[0].api_id
        return self.async_show_form(
            step_id="descriptions_api",
            data_schema=probatio.Schema(
                {
                    probatio.Optional(
                        "api_id",
                        default=default_api,
                    ): SelectSelector(
                        SelectSelectorConfig(options=options)
                    ),
                }
            ),
        )

    async def async_step_descriptions_menu(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Choose which description of the selected API to edit."""
        api_id = self._bridge_description_api_id
        if api_id is None:
            return await self.async_step_descriptions_api()

        entry = self._bridge_apis.get(api_id)
        api_name = entry.name if entry is not None else api_id
        return self.async_show_menu(
            step_id="descriptions_menu",
            menu_options=[
                "description_api",
                "description_tool",
                "descriptions_done",
            ],
            description_placeholders={
                "api_name": api_name,
                "api_id": api_id,
            },
        )

    async def async_step_description_api(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Edit the optional description of one API."""
        api_id = self._bridge_description_api_id
        if api_id is None:
            return await self.async_step_descriptions_api()

        current = self._bridge_api_descriptions.get(api_id, "")
        entry = self._bridge_apis.get(api_id)
        api_name = entry.name if entry is not None else api_id

        if user_input is not None:
            raw = self._collapse_description(user_input.get("description"))
            if self._description_too_long(raw):
                return self._show_api_description_form(
                    api_id,
                    api_name,
                    raw,
                    errors={"description": "description_too_long"},
                )
            if raw:
                self._bridge_api_descriptions[api_id] = raw
            else:
                self._bridge_api_descriptions.pop(api_id, None)
            return await self.async_step_descriptions_menu()

        return self._show_api_description_form(api_id, api_name, current)

    def _show_api_description_form(
        self,
        api_id: str,
        api_name: str,
        current: str,
        *,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Show the API description form with a non-binding suggested value."""
        schema = probatio.Schema(
            {
                probatio.Optional("description"): TextSelector(
                    TextSelectorConfig(multiline=True)
                ),
            }
        )
        schema = self.add_suggested_values_to_schema(
            schema,
            {"description": current},
        )
        return self.async_show_form(
            step_id="description_api",
            data_schema=schema,
            description_placeholders={
                "api_name": api_name,
                "api_id": api_id,
            },
            errors=errors,
        )

    async def async_step_description_tool(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Choose a tool whose bridge-local description should be edited."""
        await self._async_load_catalog()
        api_id = self._bridge_description_api_id
        if api_id is None:
            return await self.async_step_descriptions_api()

        existing = list(self._flow_selection().get(api_id, []))
        stored = self._bridge_tool_descriptions.get(api_id, {})
        names = self._tool_names_for(api_id, [*existing, *stored])
        if not names:
            return await self.async_step_descriptions_menu()

        entry = self._bridge_apis.get(api_id)
        native = entry.tools if entry is not None else {}
        options = [
            SelectOptionDict(
                value=name,
                label=_tool_label(
                    name,
                    stored.get(name) or native.get(name, ""),
                    name in native or name in stored,
                ),
            )
            for name in names
        ]

        if user_input is not None:
            tool_name = str(user_input.get("tool") or "")
            if tool_name in names:
                self._bridge_description_tool_name = tool_name
                return await self.async_step_description_tool_value()
            return self.async_show_form(
                step_id="description_tool",
                data_schema=probatio.Schema(
                    {
                        probatio.Required("tool"): SelectSelector(
                            SelectSelectorConfig(options=options)
                        ),
                    }
                ),
                description_placeholders={"api_id": api_id},
                errors={"tool": "invalid_tool"},
            )

        default_tool = self._bridge_description_tool_name
        if default_tool not in names:
            default_tool = names[0]
        return self.async_show_form(
            step_id="description_tool",
            data_schema=probatio.Schema(
                {
                    probatio.Optional(
                        "tool",
                        default=default_tool,
                    ): SelectSelector(
                        SelectSelectorConfig(options=options)
                    ),
                }
            ),
            description_placeholders={"api_id": api_id},
        )

    async def async_step_description_tool_value(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Edit the optional description of one tool."""
        api_id = self._bridge_description_api_id
        tool_name = self._bridge_description_tool_name
        if api_id is None:
            return await self.async_step_descriptions_api()
        if tool_name is None:
            return await self.async_step_description_tool()

        native = self._native_tool_description(api_id, tool_name)
        stored = self._bridge_tool_descriptions.get(api_id, {}).get(tool_name)
        current = stored if stored is not None else native

        if user_input is not None:
            raw = self._collapse_description(user_input.get("description"))
            native_collapsed = self._collapse_description(native)
            if raw == native_collapsed:
                self._clear_tool_description(api_id, tool_name)
            elif self._description_too_long(raw):
                return self._show_tool_description_form(
                    api_id,
                    tool_name,
                    raw,
                    errors={"description": "description_too_long"},
                )
            elif raw:
                self._bridge_tool_descriptions.setdefault(api_id, {})[
                    tool_name
                ] = raw
            else:
                self._clear_tool_description(api_id, tool_name)
            self._bridge_description_tool_name = None
            return await self.async_step_descriptions_menu()

        return self._show_tool_description_form(api_id, tool_name, current)

    def _show_tool_description_form(
        self,
        api_id: str,
        tool_name: str,
        current: str,
        *,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Show the tool description form with a non-binding suggested value."""
        schema = probatio.Schema(
            {
                probatio.Optional("description"): TextSelector(
                    TextSelectorConfig(multiline=True)
                ),
            }
        )
        schema = self.add_suggested_values_to_schema(
            schema,
            {"description": current},
        )
        return self.async_show_form(
            step_id="description_tool_value",
            data_schema=schema,
            description_placeholders={
                "api_id": api_id,
                "tool_name": tool_name,
            },
            errors=errors,
        )

    async def async_step_descriptions_done(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Save descriptions and finish the options flow."""
        return self._finish_flow(self._flow_selection())


class LLMBridgeConfigFlow(_BridgeSelectionFlowMixin, ConfigFlow, domain=DOMAIN):
    """Handle the initial configuration of LLM Bridge."""

    VERSION = CONFIG_ENTRY_VERSION

    def _flow_options(self) -> dict[str, Any]:
        """Return empty options while creating a new entry."""
        return {}

    def _finish_flow(self, selection: RawToolSelection) -> ConfigFlowResult:
        """Create the config entry with the selected tools."""
        return self.async_create_entry(
            title=NAME,
            data={},
            options={CONF_TOOLS: selection},
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the first step of the config flow."""
        return await self._async_step_apis("user", user_input)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> LLMBridgeOptionsFlow:
        """Return the options flow."""
        return LLMBridgeOptionsFlow()


class LLMBridgeOptionsFlow(_BridgeSelectionFlowMixin, OptionsFlow):
    """Handle options for LLM Bridge."""

    def _flow_options(self) -> dict[str, Any]:
        """Return the options of the entry being edited."""
        return self.config_entry.options

    def _finish_flow(self, selection: RawToolSelection) -> ConfigFlowResult:
        """Save options and apply them without a service-disrupting reload."""
        self._ensure_state()
        options: dict[str, Any] = {CONF_TOOLS: selection}
        if descriptions := serialize_descriptions(self._current_descriptions()):
            options[CONF_DESCRIPTIONS] = descriptions
        self.config_entry.runtime_data = BridgeRuntimeData(
            selection=parse_selection(options),
            descriptions=parse_descriptions(options),
        )
        return self.async_create_entry(title="", data=options)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose whether to edit tool access or descriptions."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["select_tools", "descriptions_api"],
        )

    async def async_step_select_tools(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Open the API and tool selection flow from the options menu."""
        return await self.async_step_select_apis()

    async def async_step_select_apis(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit which APIs and tools are exposed."""
        return await self._async_step_apis("select_apis", user_input)
