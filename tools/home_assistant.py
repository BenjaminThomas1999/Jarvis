"""Home Assistant REST client, permissions and actions."""

import json
import re
from pathlib import Path

import httpx

PROJECT_DIR = Path(__file__).resolve().parents[1]
HA_URL = "http://127.0.0.1:8123"
HA_TOKEN_FILE = PROJECT_DIR / "home_assistant_api_key.txt"


def page(rows, offset):
    start = max(0, offset)
    items = []
    size = 0
    for row in rows[start:]:
        size += len(json.dumps(row))
        if size > 7000:
            if not items:
                items.append(
                    {
                        "action": row.get("action"),
                        "entity_id": row.get("entity_id"),
                        "fields": list(row.get("fields", {})),
                        "state": row.get("state"),
                    }
                )
            break
        items.append(row)
    end = start + len(items)
    return json.dumps(
        {
            "items": items,
            "total": len(rows),
            "next_offset": end if end < len(rows) else None,
        },
        ensure_ascii=False,
    )


HA_HTTP: httpx.Client | None = None


def get_ha_client() -> httpx.Client:
    global HA_HTTP
    if HA_HTTP is None:
        token = ""
        try:
            token = HA_TOKEN_FILE.read_text(encoding="utf-8").strip()
        except OSError:
            pass
        if not token or token.startswith("YOUR_"):
            raise RuntimeError(
                f"Home Assistant token is missing or empty: {HA_TOKEN_FILE}"
            )
        HA_HTTP = httpx.Client(
            base_url=HA_URL,
            timeout=20,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
    return HA_HTTP


def ha_request(method: str, endpoint: str, **kwargs):
    response = get_ha_client().request(method, endpoint, **kwargs)
    response.raise_for_status()
    if response.status_code == 204 or not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        return response.text


STATE_ATTRIBUTES = {
    "friendly_name",
    "unit_of_measurement",
    "device_class",
    "icon",
    "brightness",
    "color_temp_kelvin",
    "color_temp",
    "rgb_color",
    "hs_color",
    "xy_color",
    "temperature",
    "current_temperature",
    "hvac_mode",
    "hvac_action",
    "hvac_modes",
    "current_position",
    "percentage",
    "volume_level",
    "is_volume_muted",
    "source",
    "source_list",
    "media_title",
    "media_artist",
    "media_album_name",
    "media_content_type",
    "media_duration",
    "media_position",
    "media_position_updated_at",
    "supported_features",
    "battery_level",
    "motion_detection",
    "last_seen",
    "last_triggered",
    "person_id",
    "min_temp",
    "max_temp",
    "target_temp_step",
    "home",
    "options",
    "min",
    "max",
    "step",
    "editable",
    "message",
    "remaining",
    "finishes_at",
    "next_trigger",
}


def ha_get_states(domain: str = "", query="", offset=0) -> str:
    """Return current HA states, including useful context and timestamps."""
    try:
        if domain and not re.fullmatch(r"[a-zA-Z0-9_]+", domain):
            return "Rejected: invalid domain filter."

        states = ha_request("GET", "/api/states")
        output = []
        for entity in states:
            entity_id = entity.get("entity_id", "")
            if domain and entity_id.split(".", 1)[0] != domain:
                continue
            attrs = entity.get("attributes") or {}
            item = {
                "entity_id": entity_id,
                "name": attrs.get("friendly_name", entity_id),
                "state": entity.get("state"),
                "last_changed": entity.get("last_changed"),
                "last_updated": entity.get("last_updated"),
            }
            for key in STATE_ATTRIBUTES:
                if key in attrs:
                    item[key] = attrs[key]
            if query.lower() in (entity_id + " " + str(item["name"])).lower():
                output.append(item)

        output.sort(key=lambda item: item["entity_id"])
        return page(output, offset)
    except Exception as exc:
        return f"Home Assistant error: {type(exc).__name__}: {exc}"


def ha_get_services(domain: str = "", query="", offset=0) -> str:
    """Return HA service names and their declared fields."""
    try:
        if domain and not re.fullmatch(r"[a-zA-Z0-9_]+", domain):
            return "Rejected: invalid domain filter."
        services = ha_request("GET", "/api/services")
        output = {}
        for item in services:
            name = item.get("domain", "")
            if domain and name != domain:
                continue
            output[name] = {}
            for service_name, spec in (item.get("services") or {}).items():
                fields = spec.get("fields") or {}
                output[name][service_name] = {
                    "name": spec.get("name", service_name),
                    "description": spec.get("description", ""),
                    "fields": {
                        field_name: {
                            "description": field_spec.get("description", ""),
                            "required": field_spec.get("required", False),
                            "example": field_spec.get("example"),
                            "selector": field_spec.get("selector"),
                        }
                        for field_name, field_spec in fields.items()
                    },
                }
        return page(
            [
                {
                    "action": f"{d}.{name}",
                    "allowed": _service_is_allowed(d, name),
                    **(spec if domain else {}),
                }
                for d, group in output.items()
                for name, spec in sorted(group.items())
                if query.lower() in f"{d}.{name}"
            ],
            offset,
        )
    except Exception as exc:
        return f"Home Assistant error: {type(exc).__name__}: {exc}"


# Services deliberately permitted to Jarvis. This is a capability allowlist,
# not a mirror of every service installed in Home Assistant.
HA_ALLOWED_SERVICES = {
    "light": {
        "turn_on",
        "turn_off",
        "toggle",
    },
    "switch": {
        "turn_on",
        "turn_off",
        "toggle",
    },
    "fan": {
        "turn_on",
        "turn_off",
        "toggle",
        "set_percentage",
        "increase_speed",
        "decrease_speed",
        "oscillate",
        "set_direction",
    },
    "climate": {
        "set_temperature",
        "set_hvac_mode",
        "set_preset_mode",
        "turn_on",
        "turn_off",
    },
    "cover": {
        "open_cover",
        "close_cover",
        "stop_cover",
        "set_cover_position",
    },
    "media_player": {
        "turn_on",
        "turn_off",
        "media_play",
        "media_pause",
        "media_play_pause",
        "media_stop",
        "volume_set",
        "volume_up",
        "volume_down",
        "volume_mute",
        "select_source",
        "select_sound_mode",
        "play_media",
    },
    "assist_satellite": {
        "announce",
        "ask_question",
    },
    "automation": {
        "turn_on",
        "turn_off",
        "toggle",
        "trigger",
    },
    "scene": {"turn_on"},
    "script": {"turn_on", "turn_off", "toggle"},
    "input_boolean": {"turn_on", "turn_off", "toggle"},
    "input_number": {"set_value", "increment", "decrement"},
    "input_text": {"set_value"},
    "input_select": {
        "select_option",
        "select_next",
        "select_previous",
    },
    "humidifier": {
        "turn_on",
        "turn_off",
        "set_humidity",
        "set_mode",
    },
    "vacuum": {
        "start",
        "pause",
        "stop",
        "return_to_base",
        "locate",
    },
    "notify": set(),  # Mobile-app services are checked by a strict prefix rule.
    "persistent_notification": {"create", "dismiss", "dismiss_all"},
    "todo": {"add_item", "update_item", "remove_item", "get_items"},
    "shopping_list": {
        "add_item",
        "complete_item",
        "incomplete_item",
        "remove_item",
        "clear_completed_items",
    },
    "timer": {"start", "pause", "cancel", "finish", "change"},
    "counter": {"increment", "decrement", "reset", "set_value"},
    "calendar": {"create_event", "delete_event"},
}


# These services operate on a specific HA entity. Services in the second set
# can be called without entity_id (for example notify and shopping_list).
ENTITY_REQUIRED_DOMAINS = {
    "light",
    "switch",
    "fan",
    "climate",
    "cover",
    "media_player",
    "assist_satellite",
    "automation",
    "scene",
    "script",
    "input_boolean",
    "input_number",
    "input_text",
    "input_select",
    "humidifier",
    "vacuum",
    "todo",
    "timer",
    "counter",
    "calendar",
}

NO_ENTITY_SERVICES = {
    ("shopping_list", "add_item"),
    ("shopping_list", "clear_completed_items"),
    ("persistent_notification", "dismiss_all"),
}


def _service_is_allowed(domain: str, service: str) -> bool:
    if domain == "notify":
        # Do not let the model call arbitrary notification platforms.
        # The Companion App notification services are the intended targets.
        return bool(re.fullmatch(r"mobile_app_[a-zA-Z0-9_]+", service))
    return service in HA_ALLOWED_SERVICES.get(domain, set())


def _normalise_entity_ids(entity_id: str | list[str] | None) -> list[str]:
    if entity_id is None or entity_id == "":
        return []
    if isinstance(entity_id, list):
        values = entity_id
    elif isinstance(entity_id, str):
        values = entity_id.split(",")
    else:
        raise ValueError("entity_id must be a string or list of strings")

    result = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("entity_id contains an invalid value")
        item = value.strip()
        if item not in result:
            result.append(item)
    return result


def ha_call_service(
    domain: str,
    service: str,
    entity_id: str | list[str] | None = None,
    service_data: dict | None = None,
) -> str:
    """
    Call a permitted HA service.

    For entity services, entity IDs are checked against live HA states and
    must belong to the requested domain. Notification services deliberately
    have no entity_id: the destination is selected by the service name.
    """
    if not isinstance(domain, str) or not re.fullmatch(r"[a-zA-Z0-9_]+", domain):
        return "Rejected: invalid domain."
    if not isinstance(service, str) or not re.fullmatch(r"[a-zA-Z0-9_]+", service):
        return "Rejected: invalid service name."
    if not _service_is_allowed(domain, service):
        return f"Rejected: service '{domain}.{service}' is not permitted."

    if service_data is None:
        service_data = {}
    if not isinstance(service_data, dict):
        return "Rejected: service_data must be a JSON object."
    if {
        "entity_id",
        "area_id",
        "device_id",
        "target",
        "floor_id",
        "label_id",
    }.intersection(service_data):
        return (
            "Rejected: provide entity_id as its own argument, not inside service_data."
        )

    try:
        entity_ids = _normalise_entity_ids(entity_id)
    except ValueError as exc:
        return f"Rejected: {exc}"

    needs_entity = (
        domain in ENTITY_REQUIRED_DOMAINS
        and (domain, service) not in NO_ENTITY_SERVICES
    )
    if needs_entity and not entity_ids:
        return f"Rejected: {domain}.{service} requires an entity_id."

    if domain == "notify" and entity_ids:
        return "Rejected: notify services take the destination in the service name, not entity_id."

    if domain == "shopping_list" and entity_ids:
        return "Rejected: shopping_list services do not take entity_id."

    for item in entity_ids:
        if not item.startswith(domain + "."):
            return f"Rejected: entity '{item}' does not belong to domain '{domain}'."

    try:
        before_states = {}
        if entity_ids:
            states = ha_request("GET", "/api/states")
            available = {item.get("entity_id"): item for item in states}
            missing = [item for item in entity_ids if item not in available]
            if missing:
                return "Rejected: these entities do not exist: " + ", ".join(missing)
            before_states = {item: available[item] for item in entity_ids}

        payload = dict(service_data)
        if entity_ids:
            payload["entity_id"] = entity_ids

        if domain == "automation" and service == "trigger":
            payload.setdefault("skip_condition", False)
        request_options = {"json": payload}
        # todo.get_items is a response-capable HA service. The REST API
        # requires return_response=true to return its list contents.
        if (domain, service) in {
            ("todo", "get_items"),
            ("assist_satellite", "ask_question"),
        }:
            request_options["params"] = {"return_response": "true"}

        result = ha_request(
            "POST",
            f"/api/services/{domain}/{service}",
            **request_options,
        )

        # State verification is meaningful for stateful entity services.
        # For notifications, announcements, questions and event-like services,
        # a successful HA HTTP response is the confirmation.
        verification = None
        stateful = bool(entity_ids) and not (
            (domain == "automation" and service == "trigger")
            or domain in {"notify", "assist_satellite", "todo", "shopping_list"}
        )
        if stateful:
            after_states = ha_request("GET", "/api/states")
            after_by_id = {item.get("entity_id"): item for item in after_states}
            verification = []
            for item in entity_ids:
                current = after_by_id.get(item)
                attrs = (current or {}).get("attributes") or {}
                verification.append(
                    {
                        "entity_id": item,
                        "name": attrs.get("friendly_name", item),
                        "state": (current or {}).get("state"),
                        "last_changed": (current or {}).get("last_changed"),
                        "attributes": {
                            k: v for k, v in attrs.items() if k in STATE_ATTRIBUTES
                        },
                        "before_state": before_states[item].get("state"),
                    }
                )

        if verification:
            expected = {
                "turn_on": "on",
                "turn_off": "off",
                "media_pause": "paused",
                "media_play": "playing",
                "open_cover": "open",
                "close_cover": "closed",
                "pause": "paused",
                "cancel": "idle",
                "start": "active" if domain == "timer" else None,
            }.get(service)
            for v in verification:
                wanted = expected
                if service == "toggle" and v["before_state"] in ("on", "off"):
                    wanted = "on" if v["before_state"] == "off" else "off"
                checks = {}
                if wanted:
                    checks["state"] = v["state"] == wanted
                for field, target in payload.items():
                    if field in {
                        "temperature",
                        "volume_level",
                        "brightness",
                        "percentage",
                        "position",
                        "value",
                        "option",
                        "brightness_pct",
                    }:
                        if field == "brightness_pct":
                            target = round(target * 2.55)
                        key = {
                            "brightness_pct": "brightness",
                            "position": "current_position",
                        }.get(field, field)
                        actual = (
                            v["state"]
                            if key in {"value", "option"}
                            else v["attributes"].get(key)
                        )
                        try:
                            checks[field] = abs(float(target) - float(actual)) <= (
                                1 if key == "brightness" else 0.01
                            )
                        except (TypeError, ValueError):
                            checks[field] = str(actual) == str(target)
                v["matched"] = all(checks.values()) if checks else None
        return json.dumps(
            {
                "accepted": True,
                "service": f"{domain}.{service}",
                "target_entities": entity_ids,
                "verification": verification,
                "service_response": result.get("service_response")
                if isinstance(result, dict)
                else None,
                "confirmation": (
                    "Home Assistant accepted the service call."
                    if verification is None
                    else "Home Assistant accepted the call; current entity states are included."
                ),
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    except httpx.HTTPStatusError as exc:
        body = exc.response.text[:2000]
        return (
            f"Home Assistant rejected {domain}.{service}: "
            f"HTTP {exc.response.status_code}: {body}"
        )
    except Exception as exc:
        return f"Home Assistant error: {type(exc).__name__}: {exc}"


def close():
    global HA_HTTP
    if HA_HTTP is not None:
        HA_HTTP.close()
        HA_HTTP = None
