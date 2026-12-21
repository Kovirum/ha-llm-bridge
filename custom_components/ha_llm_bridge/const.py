"""Constants for LLM Bridge."""

DOMAIN = "ha_llm_bridge"
NAME = "LLM Bridge"

CONFIG_ENTRY_VERSION = 2

# Config entry option key. The stored format is:
# {"tools": {"<api_id>": ["tool_a", "tool_b"], "<other_api>": ["*"]}}
CONF_TOOLS = "tools"

# Legacy option key used by configuration entries created before version 2.
LEGACY_CONF_LLM_HASS_API = "llm_hass_api"

# Wildcard stored in a tool list to expose every tool of an API, including
# tools that only become available later or depend on the request context.
ALL_TOOLS = "*"

CONF_APIS = "apis"
CONF_ALL_TOOLS = "all_tools"

# Optional bridge-local descriptions. The stored format is:
# {
#   "descriptions": {
#     "apis": {"<api_id>": "description"},
#     "tools": {"<api_id>": {"<tool_name>": "description"}}
#   }
# }
CONF_DESCRIPTIONS = "descriptions"
CONF_API_DESCRIPTIONS = "apis"
CONF_TOOL_DESCRIPTIONS = "tools"
MAX_DESCRIPTION_LENGTH = 500

SERVICE_LIST_APIS = "list_apis"
SERVICE_LIST_TOOLS = "list_tools"
SERVICE_CALL_TOOL = "call_tool"

LLM_TOOL_LIST_APIS = f"{DOMAIN}__list_apis"
LLM_TOOL_LIST_TOOLS_IN_API = f"{DOMAIN}__list_tools_in_api"
LLM_TOOL_LIST = f"{DOMAIN}__list_external_tools"
LLM_TOOL_CALL = f"{DOMAIN}__call_external_tool"
