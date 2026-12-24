"""The HAControlTool tool."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from engine.domains.everyday.homeassistant import last_read, safety
from engine.domains.everyday.homeassistant.access import load_home
from engine.domains.everyday.homeassistant.client import HAError
from engine.domains.everyday.homeassistant.config import options
from engine.security.privacy.sensitive import deferred_dialog_caution
from engine.tools.framework.base import PermissionPlan, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.homeassistant.tools.common import HATool, MAX_OUTPUT, STRING_LIST, audit, confirm
from engine.core.service_views import PermissionsSandbox


# Services that deliver text to people or devices (phones, speakers, the services behind them): Tool.remote_destination
MESSAGE_DOMAINS = {"notify", "persistent_notification", "tts", "telegram_bot", "mobile_app"}
MESSAGE_FIELDS = ("message", "title", "text")


# --------------------------------------------------------------------------- #
# Control
# --------------------------------------------------------------------------- #

MAX_RELATED_LOOKUPS = 20


async def related_entities(client: Any, items: list[str]) -> dict[str, list[str] | None]:
    """The entities each script / automation acts on, from Home Assistant's search of related items (None for an
    item whose actions could not be looked up: the caller then treats it as security relevant)."""
    found: dict[str, list[str] | None] = {item: None for item in items}
    if not items:
        return found
    try:
        async with client.ws() as ws:
            for item in list(found)[:MAX_RELATED_LOOKUPS]:
                try:
                    result = await ws.call("search/related", item_type=item.split(".", 1)[0], item_id=item)
                except HAError:
                    continue
                if isinstance(result, dict):
                    found[item] = [str(e) for e in result.get("entity") or []]
    except HAError:
        pass
    return found



# Covers, valves and locks move for seconds, a thermostat changes its target (an attribute) and not its state: an
# immediate read-back said "closed -> closed" for a cover that was opening. The read-back waits a little for them.
SLOW_DOMAINS = ("cover", "valve", "lock", "climate", "water_heater", "humidifier", "fan", "media_player")
MOVING = ("opening", "closing", "locking", "unlocking", "jammed")
SETTLE_S = 3.0
STEP_S = 0.5
TARGETS = ("temperature", "target_temp_low", "target_temp_high", "current_position", "humidity", "percentage")


def _shown(state: dict) -> tuple[str, dict]:
    attributes = state.get("attributes") if isinstance(state.get("attributes"), dict) else {}
    return str(state.get("state")), {k: attributes[k] for k in TARGETS if k in attributes}


async def read_back(client: Any, home: Any, entity_ids: list[str], settle_s: float = SETTLE_S,
                    step_s: float = STEP_S) -> list[str]:
    """The states after a call, waiting up to settle_s for slow devices that have not changed yet."""
    before = {e: (home.entities[e].state, {k: home.entities[e].attributes[k] for k in TARGETS
                                           if k in home.entities[e].attributes}) for e in entity_ids}
    now: dict[str, tuple[str, dict]] = {}
    read: dict[str, dict] = {}
    deadline = time.monotonic() + settle_s
    pending = list(entity_ids)
    while True:
        for entity_id in pending:
            try:
                read[entity_id] = await client.state(entity_id)
                now[entity_id] = _shown(read[entity_id])
            except HAError:
                now.pop(entity_id, None)
        pending = [e for e in entity_ids if e.split(".", 1)[0] in SLOW_DOMAINS and e in now
                   and (now[e] == before[e] or now[e][0] in MOVING)]
        if not pending or time.monotonic() + step_s > deadline:
            break
        await asyncio.sleep(step_s)
    last_read.refresh(home, read)                  # the "here and now" note's memory of the home (owner's full read)
    lines = []
    for entity_id in entity_ids:
        if entity_id not in now:
            continue
        (old, old_attr), (new, new_attr) = before[entity_id], now[entity_id]
        line = f"- {entity_id}: {old} -> {new}"
        changed = [f"{k} {old_attr.get(k)} -> {v}" for k, v in new_attr.items() if old_attr.get(k) != v]
        if changed:
            line += f" ({'; '.join(changed)})"
        if new in MOVING:
            line += " (still moving: the final state comes later)"
        elif entity_id in pending:
            line += f" (unchanged after {settle_s:.0f} s: it may still be acting, check with ha_state)"
        lines.append(line)
    return lines


class HAControlTool(HATool):
    name = "ha_control"
    read_only = False
    description = ("Home Assistant: call a service on devices named in natural language (turn_on / turn_off / toggle, "
                   "set_temperature, set_cover_position, open_cover, lock / unlock, media, scene.turn_on, script.*, "
                   "notify.*). Names are resolved to entities first (ambiguous or unknown names stop the call); every "
                   "call asks the user, and locks, alarms, garage doors, gates, heaters, valves and mass changes get "
                   "an explicit confirmation that full access never answers. Changes the real home; the states are "
                   "read back after the call. To read states only: ha_state.")
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True)
    input_schema = {"type": "object", "properties": {
        "service": {"type": "string", "description": "\"turn_off\" or \"domain.service\" (\"climate.set_temperature\")"},
        "targets": {**STRING_LIST, "description": "device names or entity ids"},
        "area": {"type": "string", "description": "act on the entities of this area (with domain)"},
        "domain": {"type": "string", "description": "light, switch, cover, climate... when service has none"},
        "data": {"type": "object", "additionalProperties": {},
                 "description": "service fields, e.g. {\"temperature\": 20}, {\"message\": ...}; target fields "
                                "(entity_id, area_id...) are ignored: targets come from targets / area"},
        "return_response": {"type": "boolean", "default": False,
                            "description": "Also return the service's response data (services that give one)"}},
        "required": ["service"]}

    def permission_plan(self, arguments, context):
        # the tool shows the dialog itself, with the resolved entities (and the explicit confirmation when needed)
        return PermissionPlan(confirms_itself=True)

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return True                 # acts on the real home: every call asks, even with full access (D64)

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        """
        A notification (notify.*, persistent_notification, a text-to-speech or any service given a message) carries
        text written from the chat to phones, speakers or the services behind them: in a confidential chat it asks.
        """
        service = str(arguments.get("service") or "").strip().lower()
        domain = service.split(".", 1)[0] if "." in service else str(arguments.get("domain") or "").strip().lower()
        data = arguments.get("data") if isinstance(arguments.get("data"), dict) else {}
        carries_text = any(isinstance(data.get(key), str) and data.get(key).strip() for key in MESSAGE_FIELDS)
        if domain in MESSAGE_DOMAINS or carries_text:
            return f"Home Assistant {service or domain}"
        return ""

    def purpose(self, arguments):
        return f"{arguments.get('service', '')} on {', '.join(map(str, arguments.get('targets') or [])) or arguments.get('area', '')}"

    async def act(self, client, session, arguments, context):
        services: PermissionsSandbox = context.services
        permissions = services.permissions
        settings = options(services.settings)
        service_text = str(arguments.get("service") or "").strip()
        if not re.fullmatch(r"(?:[a-z0-9_]+\.)?[a-z0-9_]+", service_text):
            return ToolResult.failure("service must be like \"turn_off\" or \"light.turn_off\"")
        domain_hint = str(arguments.get("domain") or "").strip()
        service_domain, service = service_text.split(".", 1) if "." in service_text else ("", service_text)
        data = dict(arguments.get("data") or {})
        for key in safety.TARGET_FIELDS:
            data.pop(key, None)                      # targets come only from the resolved names
        if session.access is not None and not session.access.control:
            return ToolResult.failure("you may read the states of your areas, not control them (owner's setting)")
        home = await load_home(client, session.access)
        targets = [str(t) for t in arguments.get("targets") or [] if str(t).strip()]
        area = str(arguments.get("area") or "")
        hint = domain_hint or (service_domain if service_domain not in ("", "homeassistant") else "")
        entities = []
        if targets or area:
            entities, problems = home.resolve_many(targets, hint, area)
            if problems:
                return ToolResult.failure("Nothing was done. " + "; ".join(problems)
                                          + ". Ask the user which device they mean.")
            if not entities:
                return ToolResult.failure("Nothing was done: no entity matches.")
        elif session.access is not None:
            return ToolResult.failure("name the devices: a service without targets is reserved to the owner")
        groups: dict[str, list[str]] = {}
        for entity in entities:
            call_domain = service_domain or entity.domain
            if service_domain and service_domain not in ("homeassistant", entity.domain) and service_domain not in (
                    "notify", "script", "scene", "automation", "persistent_notification"):
                return ToolResult.failure(f"{entity.entity_id} is a {entity.domain}, not a {service_domain}: "
                                          "nothing was done")
            if session.access is not None and service_domain not in ("", "homeassistant", entity.domain):
                # script.x / scene.x / notify.x "on" a permitted light would run something outside the user's areas
                return ToolResult.failure(f"{service_text} is not a service of {entity.entity_id}: a network user "
                                          "calls only the services of their own devices. Nothing was done.")
            groups.setdefault(call_domain, []).append(entity.entity_id)
        if not entities:
            if not service_domain:
                return ToolResult.failure("a service without targets needs its domain (\"notify.mobile_app_x\")")
            groups[service_domain] = []
        available = {item.get("domain"): set((item.get("services") or {}).keys()) for item in await client.services()}
        for call_domain in groups:
            if service not in available.get(call_domain, set()):
                known = ", ".join(sorted(available.get(call_domain, set()))) or "none"
                return ToolResult.failure(f"{call_domain}.{service} does not exist on this Home Assistant "
                                          f"(services of {call_domain}: {known}). Nothing was done.")
        states = {e.entity_id: {"attributes": e.attributes, "state": e.state} for e in home.entities.values()}
        all_ids = [entity_id for ids in groups.values() for entity_id in ids]
        related = await related_entities(client, [entity_id for d, ids in groups.items()
                                                  for entity_id in safety.run_targets(d, service, ids)])
        reason = "; ".join(filter(None, (safety.critical_reason(d, service, ids, states, settings.critical_entities,
                                                                related, data)
                                         for d, ids in groups.items())))
        mass = len(all_ids) > max(int(settings.mass_change_threshold or 0), 1)
        change = "; ".join(safety.describe_change(d, service, data) for d in groups)
        listing = "\n".join(f"- {home.entities[i].line()}" for i in all_ids[:200])
        summary = f"Home Assistant: {change}\n{listing}" if listing else f"Home Assistant: {change}"
        details = {"entities": all_ids, "change": change, "critical": reason, "mass": mass}
        if (reason or mass) and not context.interactive:
            if mass:                    # the owner's rule (2026-12-16): never in a run nobody can confirm, no rule opens it
                audit(context, self.name, details, "denied", "mass change refused: nobody to confirm")
                return ToolResult.failure(
                    f"Refused: a mass change of {len(all_ids)} entities needs the user's confirmation and nobody can "
                    "confirm in this run. Nothing was done. Tell the user, who can ask for it in a chat when back.")
            if not all(safety.unattended_allowed(settings.unattended_rules, d, service, ids) for d, ids in groups.items()):
                audit(context, self.name, details, "denied", "security-relevant action refused: nobody to confirm")
                return ToolResult.failure(
                    f"Refused: {reason}. Security- and safety-relevant actions need the user's confirmation and nobody "
                    "can confirm in this run. Nothing was done. The owner can allow this exact action for unattended "
                    "runs in homeassistant.unattended_rules (\"entity_id:service\").")
        elif reason or mass:
            warning = (f"Security / safety relevant: {reason}." if reason else
                       f"Mass change: {len(all_ids)} entities (preview above).")
            _, caution = deferred_dialog_caution(self, arguments, context)   # confidential chat, external content
            if caution:
                warning = f"{caution}\n\n{warning}"
            if not await confirm(context, self.name, arguments, summary, warning, details):
                audit(context, self.name, details, "denied", "the user did not confirm")
                return ToolResult.failure("The user did NOT confirm. Nothing was done; do not retry unless asked.")
        else:
            # Every control asks (D64: full access, "always allow" and an "auto" policy never approve it); the chat's
            # caution (external content, confidential data) comes back. In an unattended run the task's grants answer
            _always_ask, warning = deferred_dialog_caution(self, arguments, context)
            allowed = await permissions.request(context.conversation_id, self.name, arguments, summary, context.emit,
                                                always_ask=True, warning=warning, destructive_checked=True)
            if not allowed:
                audit(context, self.name, details, "denied", "permission denied")
                return ToolResult.failure("the user DENIED the permission for this action. Nothing was done.")
        lines = []
        response = None
        for call_domain, ids in groups.items():
            payload = {**data, **({"entity_id": ids} if ids else {})}
            try:
                response = await client.call_service(call_domain, service, payload,
                                                     bool(arguments.get("return_response")))
            except HAError as exc:
                audit(context, self.name, {**details, "domain": call_domain}, "error", str(exc))
                return ToolResult.failure(f"{call_domain}.{service} failed: {exc}" +
                                          (f" (already done: {'; '.join(lines)})" if lines else ""))
            audit(context, self.name, {"domain": call_domain, "service": service, "entities": ids, "data": data},
                  "ok", f"{call_domain}.{service} {', '.join(ids)}")
            lines.append(f"{call_domain}.{service} called" + (f" on {len(ids)} entities" if ids else ""))
        after = await read_back(client, home, all_ids[:100])
        if all_ids:
            lines.append("States now (read back from Home Assistant):")
            lines += after
        if isinstance(response, dict) and arguments.get("return_response"):
            lines.append("Response: " + json.dumps(response.get("service_response", response), ensure_ascii=False)[:4000])
        return ToolResult(truncate("\n".join(lines), MAX_OUTPUT))
