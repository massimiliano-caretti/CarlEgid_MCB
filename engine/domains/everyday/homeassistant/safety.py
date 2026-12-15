"""
What is security- or safety-relevant in a home: such actions ALWAYS ask the user (an explicit dialog that full access,
"always allow" and an "auto" policy never answer) and are refused in a CarlEgid run nobody can confirm (automation,
schedule, channel) unless the owner wrote that exact rule (homeassistant.unattended_rules: "entity_id:service").

Relevant (critical_reason returns why, "" otherwise):
  - whole domains: lock, alarm_control_panel, valve, water_heater, siren;
  - covers that are garage doors, gates or doors (device_class garage / gate / door, or the name says so);
  - anything whose id or name says heater, oven, stove, boiler, valve, gas, garage, gate (Italian words too):
    a smart plug feeding a heater is a "switch" for Home Assistant;
  - a scene whose members include such an entity, and scene.apply / scene.create setting such an entity;
  - a script run (or an automation triggered) whose actions reach such an entity, as Home Assistant's own search of
    related items reports it; when that search is not available the actions cannot be checked, so the run asks too;
  - system services: homeassistant.restart / stop, every hassio service, recorder purge, backup restore, and the
    services that run code on the server (shell_command, python_script, pyscript);
  - the entities the owner adds in homeassistant.critical_entities.
Reading states never counts; only the service calls.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

CRITICAL_DOMAINS = {
    "lock": "a lock", "alarm_control_panel": "an alarm panel", "valve": "a valve", "water_heater": "a water heater",
    "siren": "a siren",
}
CRITICAL_COVER_CLASSES = {"garage": "a garage door", "gate": "a gate", "door": "a door"}
CRITICAL_SERVICES = {
    ("homeassistant", "restart"): "restarting Home Assistant", ("homeassistant", "stop"): "stopping Home Assistant",
    ("recorder", "purge"): "deleting recorded history", ("recorder", "purge_entities"): "deleting recorded history",
    ("backup", "restore"): "restoring a backup",
}
CRITICAL_SERVICE_DOMAINS = {"hassio": "the Supervisor (add-ons, host, backups)",
                            "shell_command": "running a command on the Home Assistant host",
                            "python_script": "running a Python script on the Home Assistant server",
                            "pyscript": "running a Python script on the Home Assistant server"}
# Services that only manage a script / an automation (they never run its actions)
SCRIPT_MANAGEMENT = {"turn_off", "reload", "toggle_off"}
AUTOMATION_RUNS = {"trigger"}
# Words of ids / friendly names (whole words or parts of snake_case ids), English and Italian
CRITICAL_WORDS = re.compile(
    r"(?:^|[\s_.\-])(heater|oven|stove|boiler|valve|gas|garage|gate|"
    r"heating|radiators?|water[\s_]main|"
    r"stufa|stufe|stufetta|forno|caldaia|scaldabagno|valvola|rubinetto|cancello|basculante|serratura|"
    r"radiatore|radiatori|termosifone|termosifoni|portone|serranda|serrande|apri[\s_]porta)(?=$|[\s_.\-\d])",
    re.IGNORECASE)
READ_ONLY_SERVICES = {"reload", "get_forecasts", "get_events"}
# Service fields that name targets: never taken from the model's data (only the resolved names are targets), so a
# floor or a label can never widen a call past the entities that were checked
TARGET_FIELDS = ("entity_id", "area_id", "device_id", "floor_id", "label_id", "target")
# Services whose data sets entities directly ({"entities": {"lock.door": "unlocked"}}): those entities are checked
SCENE_SETTERS = {("scene", "apply"), ("scene", "create")}


def _name(entity: dict | None) -> str:
    if not entity:
        return ""
    return str((entity.get("attributes") or {}).get("friendly_name") or "")


def entity_reason(entity_id: str, entity: dict | None = None, extra: Iterable[str] = ()) -> str:
    """Why this entity is security- or safety-relevant ("" = it is not)."""
    domain = entity_id.split(".", 1)[0]
    if entity_id in set(extra):
        return f"{entity_id} is in your list of entities that always ask"
    if domain in CRITICAL_DOMAINS:
        return f"{entity_id} is {CRITICAL_DOMAINS[domain]}"
    attributes = (entity or {}).get("attributes") or {}
    if domain == "cover" and str(attributes.get("device_class") or "") in CRITICAL_COVER_CLASSES:
        return f"{entity_id} is {CRITICAL_COVER_CLASSES[attributes['device_class']]}"
    match = CRITICAL_WORDS.search(entity_id.split(".", 1)[-1]) or CRITICAL_WORDS.search(_name(entity))
    if match:
        return f"{entity_id} looks like a {match.group(1).lower()} (security / safety relevant)"
    return ""


def runs_actions(domain: str, service: str, entity_id: str) -> bool:
    """The call runs the actions of a script / automation entity (a script started, an automation triggered)."""
    kind = entity_id.split(".", 1)[0]
    if kind == "script":
        return service not in SCRIPT_MANAGEMENT
    return kind == "automation" and service in AUTOMATION_RUNS


def run_targets(domain: str, service: str, entity_ids: Iterable[str]) -> list[str]:
    """The scripts / automations whose actions the call runs: script.<name> called as a service included."""
    ids = list(entity_ids)
    if domain == "script" and service not in ("turn_on", "toggle", *SCRIPT_MANAGEMENT):
        ids = [f"script.{service}", *ids]             # script.goodnight: the service IS the script, whatever targets
    return [entity_id for entity_id in ids if runs_actions(domain, service, entity_id)]


def applied_entities(domain: str, service: str, data: dict | None) -> list[str]:
    """The entities a scene.apply / scene.create call sets through its data ("entities": {id: state})."""
    entities = (data or {}).get("entities") if (domain, service) in SCENE_SETTERS else None
    return [str(entity_id) for entity_id in entities] if isinstance(entities, dict) else []


def critical_reason(domain: str, service: str, entity_ids: Iterable[str], states: dict[str, dict],
                    extra: Iterable[str] = (), related: dict[str, list[str] | None] | None = None,
                    data: dict | None = None) -> str:
    """Why this service call must always be confirmed ("" = normal permission flow). related: the entities each
    script / automation of the call acts on (None for one whose actions could not be looked up); data: the call's
    fields (the entities a scene.apply sets are checked)."""
    if (domain, service) in CRITICAL_SERVICES:
        return CRITICAL_SERVICES[(domain, service)]
    if domain in CRITICAL_SERVICE_DOMAINS:
        return CRITICAL_SERVICE_DOMAINS[domain]
    if service in READ_ONLY_SERVICES:
        return ""
    if domain in CRITICAL_DOMAINS:
        return f"the {domain} service acts on {CRITICAL_DOMAINS[domain]}"
    extra = list(extra)
    entity_ids = list(entity_ids) + applied_entities(domain, service, data)
    runs = set(run_targets(domain, service, entity_ids))
    reasons = []
    for entity_id in dict.fromkeys([*entity_ids, *sorted(runs)]):
        reason = entity_reason(entity_id, states.get(entity_id), extra)
        if not reason and entity_id.startswith("scene."):
            members = (states.get(entity_id, {}).get("attributes") or {}).get("entity_id") or []
            inner = [entity_reason(member, states.get(member), extra) for member in members]
            reason = next((f"the scene {entity_id} sets {r}" for r in inner if r), "")
        if not reason and entity_id in runs:
            members = (related or {}).get(entity_id)
            if members is None:
                reason = (f"what {entity_id} does could not be checked (its actions may reach locks, alarms, "
                          "heaters or gates)")
            else:
                inner = [entity_reason(member, states.get(member), extra) for member in members
                         if member != entity_id]
                reason = next((f"{entity_id} acts on {r}" for r in inner if r), "")
        if reason:
            reasons.append(reason)
    return "; ".join(reasons[:5])


ENTITY_ID = re.compile(r"^[a-z_][a-z0-9_]*\.[a-z0-9_]+$")


def config_entities(config: Any) -> list[str]:
    """The entity ids an automation / script / scene YAML mentions (every string value shaped like one)."""
    found: list[str] = []
    stack = [config]
    while stack and len(found) < 1000:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
        elif isinstance(item, str):
            found.extend(part for part in re.split(r"[\s,]+", item.strip()) if ENTITY_ID.match(part))
    return list(dict.fromkeys(found))


def config_reason(config: Any, states: dict[str, dict], extra: Iterable[str] = ()) -> str:
    """Why a configuration write deserves a warning: the security- or safety-relevant entities it acts on."""
    extra = list(extra)
    reasons = [r for r in (entity_reason(e, states.get(e), extra) for e in config_entities(config)) if r]
    return "; ".join(reasons[:5])


def unattended_allowed(rules: Iterable[str], domain: str, service: str, entity_ids: list[str]) -> bool:
    """Every entity of the call is covered by an exact "entity_id:service" rule of the owner."""
    allowed = {str(rule).strip().lower() for rule in rules or ()}
    if not entity_ids:
        return f"{domain}.{service}".lower() in allowed
    return all(f"{entity_id}:{service}".lower() in allowed or f"{entity_id}:{domain}.{service}".lower() in allowed
               for entity_id in entity_ids)


def describe_change(domain: str, service: str, data: dict[str, Any]) -> str:
    """One line of the preview: what the call changes."""
    details = ", ".join(f"{key}={value}" for key, value in data.items() if key not in TARGET_FIELDS)
    return f"{domain}.{service}" + (f" ({details})" if details else "")
