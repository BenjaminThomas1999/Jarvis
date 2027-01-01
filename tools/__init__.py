"""Ollama tool schemas, dispatch and resource lifecycle."""

from . import home_assistant, web
from .coros import coros
from .frigate import frigate_search, frigate_snapshot
from .home_assistant import ha_call_service, ha_get_services, ha_get_states
from .memory import memory_search
from .source import source_read
from .web import web_fetch, web_search


def tool(name: str, description: str, properties: dict, required: list[str]):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


TOOLS = [
    tool(
        "web_search",
        "Search the internet for current information, news and research.",
        {"query": {"type": "string", "description": "Search query."}},
        ["query"],
    ),
    tool(
        "web_fetch",
        "Fetch and read a web page, usually one returned by web_search.",
        {"url": {"type": "string", "description": "HTTP or HTTPS URL."}},
        ["url"],
    ),
    tool(
        "memory_search",
        "Search Jarvis's Markdown memory database for relevant personal context, previous decisions and projects.",
        {"query": {"type": "string", "description": "What to search for."}},
        ["query"],
    ),
    tool(
        "ha_get_states",
        "Retrieve current Home Assistant entity states. Use this before selecting devices, people, sensors, automations, media players or helpers. Filter by domain when useful.",
        {
            "offset": {"type": "integer"},
            "query": {"type": "string"},
            "domain": {
                "type": "string",
                "description": "Optional entity domain filter, e.g. person, binary_sensor, automation, media_player, todo, timer.",
            },
        },
        [],
    ),
    tool(
        "ha_get_services",
        "Discover Home Assistant services and their fields. Use this when unsure about a service or its parameters. Optionally filter by domain.",
        {
            "offset": {"type": "integer"},
            "query": {"type": "string"},
            "domain": {
                "type": "string",
                "description": "Optional service domain filter.",
            },
        },
        [],
    ),
    tool(
        "ha_call_service",
        (
            "Call a permitted Home Assistant service. Use exact entity IDs from ha_get_states. "
            "For notify, set domain='notify', service to the exact mobile_app_* service, "
            "omit entity_id, and provide service_data with message and optional title. "
            "For todo, timers, counters, automations, media and Assist Satellite use the relevant "
            "service domain and inspect ha_get_services for required fields."
        ),
        {
            "domain": {
                "type": "string",
                "description": "Home Assistant service domain.",
            },
            "service": {"type": "string", "description": "Service name."},
            "entity_id": {
                "oneOf": [
                    {"type": "string"},
                    {"type": "array", "items": {"type": "string"}},
                ],
                "description": "Exact entity ID or IDs. Omit for notification and global shopping-list services.",
            },
            "service_data": {
                "type": "object",
                "description": "Service parameters excluding entity_id. Use fields documented by ha_get_services.",
            },
        },
        ["domain", "service"],
    ),
]

TOOL_FUNCTIONS = {
    "web_search": web_search,
    "web_fetch": web_fetch,
    "memory_search": memory_search,
    "ha_get_states": ha_get_states,
    "ha_get_services": ha_get_services,
    "ha_call_service": ha_call_service,
}


def close_clients():
    web.close()
    home_assistant.close()


def register(fn, description, strings="", numbers="", required=""):
    fields = {key: {"type": "string"} for key in strings.split()}
    fields.update({key: {"type": "integer"} for key in numbers.split()})
    TOOLS.append(tool(fn.__name__, description, fields, required.split()))
    TOOL_FUNCTIONS[fn.__name__] = fn


register(
    source_read,
    "List, search or read numbered Jarvis source lines.",
    "path query",
    "start limit",
)
register(
    frigate_search,
    "Search recorded detections (default last 60 minutes) or sample live MQTT briefly. before is ISO time.",
    "camera label zone name before",
    "minutes limit live_seconds",
)
register(
    frigate_snapshot,
    "Inspect the matching local snapshot using vision.",
    "camera event_id question",
    required="camera event_id",
)
register(
    coros,
    "Refresh running and fitness history, or use saved training summaries if offline.",
    "",
    "days",
)
