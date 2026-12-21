# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.4.0-beta.3] - 2026-12-21

### Fixed

- Clearing a prefilled API description now removes the saved description instead of keeping the old value through a schema default.
- Tool description fields now show the saved override, or the upstream tool description when no override exists, and clearing the field restores the upstream description.
- Description fields use non-binding suggested values, so unchanged upstream descriptions are not saved as unnecessary overrides.

### Changed

- Options changes are applied to the loaded config entry runtime data in place instead of reloading the entry. Services are no longer unregistered and re-registered after editing descriptions or tool access, preventing stale response-only service metadata in already open Home Assistant pages.

## [0.4.0-beta.2] - 2026-12-21

### Fixed

- Added the missing config flow and options flow translations for both English and Russian, restoring headings, menu labels, form labels, descriptions, and validation errors for the new options menu and description editor.

## [0.4.0-beta.1] - 2026-12-21

### Added

- Cascading API discovery through `ha_llm_bridge.list_apis` and `ha_llm_bridge__list_apis`, returning only authorized APIs with at least one currently available enabled tool, their names, descriptions, and exposed tool counts.
- Scoped tool discovery through the optional `api_id` field of `ha_llm_bridge.list_tools` and the new `ha_llm_bridge__list_tools_in_api` LLM tool.
- Optional bridge-local API descriptions and per-tool description overrides, configurable under **Configure > Descriptions** and exposed in discovery responses without affecting allowlist visibility or permissions.
- Config flow menu separating tool access configuration from description editing.

### Changed

- LLM tool instructions prefer the API-to-tools-to-call cascade while keeping the flat `ha_llm_bridge__list_external_tools` tool and calls without `api_id` compatible.
- Discovery results are built per request without cross-request caching so authorization and context-dependent tool sets remain current. API summaries count tools without serializing their parameter schemas.
- Existing service and LLM tool names, response formats, and invocation behavior are preserved.

## [0.3.1] - 2026-12-15

### Added

- `requires_admin` metadata in tool discovery results.
- Clear `admin only` marker for administrator-restricted LLM APIs in the configuration flow.

### Fixed

- Admin-only LLM APIs, including the built-in Home Assistant API and KNX, are listed in the configuration flow again. Configuration flow discovery handles the missing flow user ID while runtime authorization checks remain enforced for every call.

## [0.3.0] - 2026-12-15

### Added

- Per-tool allowlist configuration for every LLM API, including an "Expose all tools" wildcard for dynamic tool sets.
- Optional `api_id` argument for `ha_llm_bridge.call_tool` and `ha_llm_bridge__call_external_tool` to resolve tool name collisions.
- JSON parameter schemas, upstream API IDs, and tool annotations in tool discovery results.
- HACS packaging with the integration located under `custom_components/ha_llm_bridge`.
- English documentation and English/Russian UI translations.

### Changed

- An empty selection now exposes no APIs or tools.
- Configuration entries are migrated from API-level selection to tool-level selection.
- The integration now targets Home Assistant 2026.12+ and uses its authorized LLM API instances, Probatio schemas, and tool naming rules.
- LLM platform tools are now named `ha_llm_bridge__list_external_tools` and `ha_llm_bridge__call_external_tool`.
- Tool arguments are validated before invocation, and upstream tool errors are reported as failures instead of successful responses.
- LLM Bridge's own tools are excluded from discovery and invocation.
- Configuration changes reload the integration automatically.

### Removed

- Legacy voluptuous schema conversion and global mutable state in `hass.data`.
- Implicit "all APIs" mode and YAML-only setup behavior.

[0.4.0-beta.3]: https://github.com/Kovirum/ha-llm-bridge/releases/tag/v0.4.0-beta.3
[0.4.0-beta.2]: https://github.com/Kovirum/ha-llm-bridge/releases/tag/v0.4.0-beta.2
[0.4.0-beta.1]: https://github.com/Kovirum/ha-llm-bridge/releases/tag/v0.4.0-beta.1
[0.3.1]: https://github.com/Kovirum/ha-llm-bridge/releases/tag/v0.3.1
[0.3.0]: https://github.com/Kovirum/ha-llm-bridge/releases/tag/v0.3.0
