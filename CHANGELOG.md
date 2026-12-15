# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

[0.3.1]: https://github.com/Kovirum/ha-llm-bridge/releases/tag/v0.3.1
[0.3.0]: https://github.com/Kovirum/ha-llm-bridge/releases/tag/v0.3.0
