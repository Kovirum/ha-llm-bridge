# LLM Bridge

LLM Bridge is a Home Assistant custom integration that exposes tools registered by Home Assistant LLM APIs to callers that cannot use the native LLM tool registry directly.

It provides two access paths over the same, explicitly configured set of tools:

- **Home Assistant actions (services)** for scripts, automations, and third-party integrations that can only call actions.
- **LLM tools** for tool-calling assistants that use a Home Assistant LLM API.

LLM Bridge does not implement tools itself and does not replace an LLM provider. It discovers tools from the LLM APIs already registered in Home Assistant and forwards only the APIs and individual tools that you enable.

## Requirements

- Home Assistant **2026.12 or newer**.
- At least one loaded integration that registers an LLM API with tools.

## Installation

### HACS

LLM Bridge is available on the Home Assistant Marketplace:

[![image](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=kovirum&repository=ha-llm-bridge&category=integration)

### Manual installation

Copy `custom_components/ha_llm_bridge` from [latest release](https://github.com/kovirum/ha-llm-bridge/releases/latest) into the `custom_components` [directory ](https://developers.home-assistant.io/docs/creating_integration_file_structure/#where-home-assistant-looks-for-integrations) of your Home Assistant configuration, then restart Home Assistant.

## How it works

Home Assistant integrations register LLM APIs and their tools through `homeassistant.helpers.llm`. Other parts of Home Assistant normally reach those tools only through an LLM conversation pipeline.

LLM Bridge reads the same registry and adds two adapters:

| Consumer | Interface | What it receives |
| --- | --- | --- |
| Scripts, automations, third-party integrations | `ha_llm_bridge.list_tools` and `ha_llm_bridge.call_tool` | Tool descriptions, JSON parameter schemas, and tool results |
| Tool-calling LLM flows | `ha_llm_bridge__list_external_tools` and `ha_llm_bridge__call_external_tool` | A discovery tool and a generic call tool |

The adapter for LLM flows is intentionally generic. An LLM can first list the enabled tools together with their parameter schemas, then call the required tool with its arguments. Tool-calling names are prefixed with `ha_llm_bridge__` as required by current Home Assistant versions.

LLM Bridge's own tools are never listed or forwarded, so a model cannot recursively call the bridge through itself.

## Configuration

Add **LLM Bridge** from **Settings > Devices & services > Add integration**.

Configuration is a two-step flow:

1. **Select LLM APIs.** Choose the APIs whose tools may be exposed.
2. **Select tools for each API.** For every selected API, choose individual tools or enable **Expose all tools**.

Rules:

- **An empty selection exposes nothing.** This applies both to APIs and to tools. There is no implicit "all APIs" mode.
- Selecting an API does not automatically expose it. It is exposed only if at least one tool is selected, or if **Expose all tools** is enabled.
- **Expose all tools** stores a wildcard for that API. It keeps working when the API adds tools later or when its tool list depends on the request context.
- Explicit tool selections are stored by tool name. If a selected tool is temporarily unavailable for a request, it is simply omitted from that request. Tools added later are not enabled automatically unless the API uses the wildcard.
- Changing options automatically reloads the integration.
- If a previously configured API or tool is currently unavailable, it stays visible in the options flow and can be kept or removed.
- **Admin-only APIs remain visible to administrators.** APIs with `requires_admin=True`, such as the built-in Home Assistant API or the KNX API, are listed in the admin-only configuration flow with an `admin only` marker. Selecting one only adds it to the allowlist; every runtime request still checks that the caller is an administrator. There is no separate toggle because the configuration flow itself is only available to administrators.

The stored options use this format:

```json
{
  "tools": {
    "assist": ["HassTurnOn", "GetLiveContext"],
    "homeassistant": ["*"]
  }
}
```

## Services

The service domain is `ha_llm_bridge`.

### `ha_llm_bridge.list_tools`

Returns the enabled tools that are currently available. The service supports response data only.

Each tool entry contains:

- `api_id` and `api_name`: the LLM API that provides the tool.
- `requires_admin`: `true` when the API only accepts administrator callers.
- `name`, `title`, and `description`: the upstream tool metadata.
- `parameters`: the JSON Schema of the tool arguments, generated from the upstream schema.
- `annotations`: tool safety annotations when the upstream tool provides them.

Example response:

```json
{
  "tools": [
    {
      "api_id": "assist",
      "api_name": "Device control",
      "requires_admin": false,
      "name": "HassTurnOn",
      "description": "Turns on/opens a device or entity",
      "parameters": {
        "type": "object",
        "properties": {
          "name": {"type": "string"}
        },
        "required": ["name"]
      }
    }
  ]
}
```

### `ha_llm_bridge.call_tool`

Calls an enabled tool.

| Field | Required | Description |
| --- | --- | --- |
| `tool_name` | Yes | Name of the tool. |
| `api_id` | No | API that provides the tool. Required only when multiple enabled APIs provide the same tool name. |
| `tool_args` | No | Arguments matching the tool's `parameters` schema. Defaults to `{}`. |

Tool arguments are validated against the upstream schema before the tool is called. Unknown, disabled, ambiguous, or unauthorized tools return a service validation error. If the upstream tool reports an error result, the service fails with an error instead of returning that result as a success.

## Using the services in scripts

The following script pair exposes the bridge to an LLM that can call Home Assistant scripts as tools. Set the script `alias` or `name` to `list_external_tools` and `call_external_tool` as required by your setup.

```yaml
list_external_tools:
  alias: list_external_tools
  description: >-
    Returns the external LLM tools enabled in LLM Bridge with their API IDs,
    names, descriptions, and parameter schemas. Use this before calling
    call_external_tool.
  fields: {}
  sequence:
    - action: ha_llm_bridge.list_tools
      response_variable: _function_result

call_external_tool:
  alias: call_external_tool
  description: >-
    Calls an external LLM tool by name. Call list_external_tools first to
    discover available tools and their arguments.
  fields:
    tool_name:
      description: Name of the tool to call.
      required: true
      selector:
        text:
    api_id:
      description: >-
        Optional API ID. Required when more than one enabled API provides a
        tool with the same name.
      required: false
      selector:
        text:
    tool_args:
      description: Arguments passed to the tool.
      required: false
      selector:
        object:
  sequence:
    - action: ha_llm_bridge.call_tool
      data:
        tool_name: "{{ tool_name }}"
        api_id: "{{ api_id | default('') }}"
        tool_args: "{{ tool_args | default({}) }}"
      response_variable: _function_result
```

A direct service call with arguments:

```yaml
action: ha_llm_bridge.call_tool
data:
  tool_name: HassTurnOn
  api_id: assist
  tool_args:
    name: Kitchen light
response_variable: result
```

## LLM tools

LLM Bridge contributes two tools to Home Assistant LLM APIs:

- `ha_llm_bridge__list_external_tools` returns the enabled tools with `api_id`, `api_name`, `requires_admin`, `name`, description, JSON parameter schema, and annotations.
- `ha_llm_bridge__call_external_tool` accepts `tool_name`, an optional `api_id`, and an optional `tool_args` object.

The bridge does not expose tools that are not selected in the configuration, and it does not expose its own tools.

## Permissions and context

- **Permissions are checked on every request.** Admin-only LLM APIs are accessed through Home Assistant's authorized API instance mechanism. If the caller is not an administrator, those APIs are unavailable and are omitted from discovery. A service call without a user in its context cannot access admin-only APIs. Selecting an admin-only API in the configuration flow does not grant access to non-administrators.
- **Configuration flows are administrator-only.** Admin-only APIs are shown in the API selection step with an `admin only` marker so administrators can configure them, including Home Assistant's own API. Tool discovery inside configuration flows bypasses the admin check only for building this catalog; runtime discovery and invocation always enforce authorization.
- **Service calls keep the action call context.** The upstream tool receives the service call's context. The request language comes from the Home Assistant configuration. The device ID is not set, and the assistant identifier is `conversation`. Scripts and automations without an administrator user in their context cannot call admin-only APIs; call them from an administrator context, such as an authenticated administrator session or API token.
- **LLM tool calls keep the incoming LLM context unchanged.** Tool availability and permission checks see the same context as the originating conversation.
- **Configuration is an allowlist, not a security boundary between tools.** Anyone who can call `ha_llm_bridge.call_tool` or invoke the bridge's LLM tools can use every tool you enabled. Enable only the APIs and tools that the caller should be able to use, and review tool annotations before exposing destructive tools.

## Migrating from 0.2.x

Version 0.3.0 changes how configuration is stored. Config entries are migrated automatically from version 1 to version 2:

- Each API selected in the old `llm_hass_api` option is migrated to **Expose all tools** for that API, preserving access to the tools it provided.
- An empty old selection remains empty. The previous code treated an empty selection as no APIs despite the old UI text; the new behavior is explicit and consistent.
- Existing service names and the `tool_name`/`tool_args` fields are preserved. The optional `api_id` field was added for disambiguating tool names.
- The LLM platform tools now use the `ha_llm_bridge__` prefix required by Home Assistant 2026.12 and later. Update prompts or scripts that refer to the old unprefixed LLM tool names.
- The integration now requires Home Assistant 2026.12 or newer and uses the current LLM tool schema, authorization, and tool naming APIs.

## Troubleshooting

- **`list_tools` returns an empty list.** Check that the integration has a config entry, that at least one API and one tool are selected, and that the caller is allowed to use that API.
- **A tool is enabled but missing from the list.** The upstream API may not provide that tool for the current context, or the caller may not have permission to use the API. For tools that appear only in some contexts, enable **Expose all tools** for the API.
- **`api_id` is required.** Two or more enabled APIs provide a tool with the same name. Call `list_tools` and pass the required `api_id`.
- **A tool call fails with invalid arguments.** Compare `tool_args` with the `parameters` JSON Schema returned by `list_tools`.
- **Admin-only tools are unavailable.** Service calls must carry the context of an administrator user, and LLM calls must originate from an administrator conversation. Admin-only APIs such as `homeassistant` are listed in the configuration flow with an `admin only` marker; if one is missing there, check that its integration is loaded and registered an LLM API.
