"""Helpers shared by the tools."""

from __future__ import annotations

import re
import time

from engine.domains.everyday.homeassistant import yaml_io
from engine.domains.everyday.homeassistant.access import OWNER_ONLY, open_session
from engine.domains.everyday.homeassistant.client import HAError
from engine.domains.everyday.homeassistant.home import Home
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.core.service_views import PermissionsSandbox


AGENT_NAME = "homeassistant"
GROUP = "home"
KINDS = ("automation", "script", "scene")
MAX_OUTPUT = 12000
STRING_LIST = {"type": "array", "items": {"type": "string"}}


def audit(context: ToolContext, tool: str, details: dict, outcome: str, summary: str) -> None:
    """Every action on the home in the audit log (an error of the log never stops the tool)."""
    try:
        services: PermissionsSandbox = context.services
        services.audit.record(f"homeassistant:{tool}", details, outcome, summary, context.conversation_id,
                                      context.user_id, agent=AGENT_NAME)
    except Exception:
        pass


async def confirm(context: ToolContext, tool: str, arguments: dict, summary: str, warning: str = "",
                  details: dict | None = None) -> bool:
    """An explicit dialog that full access, "always allow" and an "auto" policy never answer."""
    services: PermissionsSandbox = context.services
    return await services.permissions.request(
        context.conversation_id, tool, arguments, summary, context.emit, always_ask=True, warning=warning,
        destructive_checked=True, extra={"homeassistant": details or {}})




class HATool(DomainTool):
    group = GROUP
    owner_tool = False                      # True: refused to the network users the owner opened the agent to

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        plan = self.permission_plan(arguments, context)
        deferred = False                    # this call's normal dialog was left to the tool (PermissionPlan)
        if plan is not None and plan.confirms_itself:   # taken at once: never left pending when the call stops early
            services: PermissionsSandbox = context.services
            deferred = bool(services.permissions.take_deferred(context.conversation_id, self.name, arguments))
        if self.owner_tool and context.restricted:
            return ToolResult.failure(OWNER_ONLY)
        session, problem = await open_session(context, self.purpose(arguments))
        if session is None:
            return ToolResult.failure(problem)
        # per call, on the session: a flag on the tool instance could be read by another call running at the same time
        session.deferred = deferred
        try:
            async with session.client as client:
                return await self.act(client, session, arguments, context)
        except HAError as exc:
            return ToolResult.failure(str(exc))
        except (ValueError, TypeError) as exc:
            return ToolResult.failure(f"{type(exc).__name__}: {exc}")

    def purpose(self, arguments: dict) -> str:
        return self.description.split(".")[0].lower()

    async def act(self, client, session, arguments: dict, context: ToolContext) -> ToolResult:
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# Automations, scripts, scenes
# --------------------------------------------------------------------------- #

def _items(home: Home, kind: str) -> list:
    return sorted((e for e in home.entities.values() if e.domain == kind), key=lambda e: e.entity_id)


def _config_id(home: Home, kind: str, item: str) -> tuple[str, str]:
    """(config id, entity id) of an automation / script / scene named by id, entity id or name."""
    item = str(item or "").strip()
    if not item:
        return "", ""
    candidates = _items(home, kind)
    for entity in candidates:
        identifier = str(entity.attributes.get("id") or "") if kind != "script" else entity.entity_id.split(".", 1)[1]
        if item in (identifier, entity.entity_id, entity.entity_id.split(".", 1)[1]):
            return identifier, entity.entity_id
    result = home.resolve(item, kind)
    if len(result.entities) == 1:
        entity = result.entities[0]
        identifier = str(entity.attributes.get("id") or "") if kind != "script" else entity.entity_id.split(".", 1)[1]
        return identifier, entity.entity_id
    return item, ""


async def validate(client, kind: str, config: dict) -> list[str]:
    """Home Assistant's own validation of a draft ([] = valid)."""
    if not isinstance(config, dict):
        return ["the configuration must be a mapping"]
    if kind == "scene":
        return [] if isinstance(config.get("entities"), dict) and config["entities"] else ["a scene needs entities"]
    if kind == "automation":
        parts = {"triggers": config.get("triggers", config.get("trigger")),
                 "conditions": config.get("conditions", config.get("condition")),
                 "actions": config.get("actions", config.get("action"))}
        if not parts["triggers"] or not parts["actions"]:
            return ["an automation needs triggers and actions"]
    else:
        if not config.get("sequence"):
            return ["a script needs a sequence"]
        parts = {"actions": config.get("sequence")}
    payload = {key: value for key, value in parts.items() if value is not None}
    try:
        async with client.ws() as ws:
            result = await ws.call("validate_config", **payload)
    except HAError as exc:
        return [f"Home Assistant could not validate it: {exc}"]
    return [f"{key}: {value.get('error')}" for key, value in (result or {}).items()
            if isinstance(value, dict) and not value.get("valid", False)]


def _parse_yaml(text: str) -> dict:
    data = yaml_io.loads(str(text or ""))
    if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
        data = data[0]                                  # one item copied from automations.yaml
    if not isinstance(data, dict):
        raise ValueError("the YAML must describe ONE automation / script / scene (a mapping)")
    return data


def _new_id(kind: str, config: dict, item: str) -> str:
    if item:
        return item
    if kind == "script":
        slug = re.sub(r"[^a-z0-9_]+", "_", str(config.get("alias") or "").lower()).strip("_")
        return slug or f"carlegid_{int(time.time())}"
    return str(config.get("id") or int(time.time() * 1000))
