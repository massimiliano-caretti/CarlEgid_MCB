"""
The page reads live data through one of CarlEgid's connectors (the `connectors` capability): an interactive artifact
like a dashboard over the owner's to-do list, calendar or database.

    capabilities {"connectors": ["todoist", "github"]}        (or {"connectors": {"names": [...]}})
    page         await carlegid.connectors.call("todoist", "list_tasks", {filter: "today"})

OFF unless ALL hold, every call checked again here (never trusted from the page):
  - the artifact declared the capability AND named that connector;
  - its OWNER allowed that connector for this artifact (artifact_permissions, capability "connector:<name>"; only
    the owner decides, "no" is kept too, no row = off); a viewer who is not the owner calls it only when the owner
    also allowed it for the people he shares the artifact with ("connector:<name>:shared", off by default);
  - the connector is on in CarlEgid (its `connector_<name>` tool is registered: Settings > Connectors);
  - the operation is a READ of that connector: a write is refused whatever the connector's `writes` setting says,
    and an operation the tool does not offer is refused too; its arguments are checked against the schema;
  - the rate limits: CALLS_PER_MINUTE per viewer and artifact, CALLS_PER_HOUR per artifact.

The call runs the connector directly (ConnectorTool.call, no permission dialog: the owner's grant for this artifact
is the decision), with the owner's credentials. The answer is UNTRUSTED data written by someone else (an e-mail, a
card): it is returned as data, marked untrusted, at most MAX_RESULT_CHARS of JSON (cut and said so beyond that).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from engine.assistant.artifacts.runtime import CONNECTORS
from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused, require, require_owner
from engine.assistant.artifacts.runtime.ask import (PERMISSION_ALLOWED, PERMISSION_UNSET, AskLimiter,
                                                    Permissions)
from engine.core.i18n import msg

logger = logging.getLogger(__name__)

CALLS_PER_MINUTE = 30
CALLS_PER_HOUR = 600
MAX_RESULT_CHARS = 200_000
MAX_DECLARED = 12
MAX_ARGS_CHARS = 8000
TOOL_PREFIX = "connector_"
LIMITER = AskLimiter(CALLS_PER_MINUTE, CALLS_PER_HOUR)


def permission_name(connector: str, shared: bool = False) -> str:
    return f"connector:{connector}" + (":shared" if shared else "")


def declared_connectors(artifact: dict[str, Any]) -> list[str]:
    """The connector names the artifact declared (lower case, at most MAX_DECLARED, the order kept)."""
    raw = (artifact.get("capabilities") or {}).get(CONNECTORS)
    if isinstance(raw, dict):
        raw = raw.get("names") if "names" in raw else [name for name, on in raw.items() if on]
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return []
    names: list[str] = []
    for name in raw:
        clean = str(name or "").strip().lower()[:40]
        if clean and clean.replace("_", "").replace("-", "").isalnum() and clean not in names:
            names.append(clean)
    return names[:MAX_DECLARED]


def tool_of(registry: Any, name: str) -> Any:
    """The registered connector tool (None: the connector is off, or not a native connector)."""
    from engine.integrations.connectors.tool import ConnectorTool
    tool = registry.get(TOOL_PREFIX + name) if registry is not None else None
    return tool if isinstance(tool, ConnectorTool) else None


def reads_of(tool: Any) -> list[str]:
    """The read operations the tool offers (never a write)."""
    return [name for name, operation in getattr(tool, "_operations", {}).items() if not operation.write]


def grants(database: Any, registry: Any, opened: Opened) -> list[dict[str, Any]]:
    """Each declared connector: its label, whether it is on, the owner's decisions, its read operations."""
    permissions = Permissions(database)
    rows = []
    for name in declared_connectors(opened.artifact):
        tool = tool_of(registry, name)
        rows.append({"name": name, "label": tool.spec.label if tool else name, "available": tool is not None,
                     "allowed": permissions.state(opened.artifact_id, permission_name(name)),
                     "shared": permissions.state(opened.artifact_id, permission_name(name, True)),
                     "operations": reads_of(tool) if tool else []})
    return rows


def decide(database: Any, opened: Opened, name: str, allowed: bool, shared: bool | None = None) -> dict[str, str]:
    """The owner's decision for one declared connector (and, when given, for the people he shares it with)."""
    require(opened, CONNECTORS)
    require_owner(opened)
    name = str(name or "").strip().lower()
    if name not in declared_connectors(opened.artifact):
        raise RuntimeRefused(403, msg("This artifact did not declare the connector {name}", name=name[:40]))
    permissions = Permissions(database)
    state = permissions.decide(opened.artifact_id, allowed, opened.viewer.author, permission_name(name))
    shared_state = permissions.state(opened.artifact_id, permission_name(name, True))
    if shared is not None:
        shared_state = permissions.decide(opened.artifact_id, bool(shared and allowed), opened.viewer.author,
                                          permission_name(name, True))
    return {"capability": permission_name(name), "state": state, "shared": shared_state}


def check_allowed(database: Any, opened: Opened, name: str) -> None:
    """RuntimeRefused(403) unless the artifact declared this connector and its owner allowed it for this viewer."""
    require(opened, CONNECTORS)
    if name not in declared_connectors(opened.artifact):
        raise RuntimeRefused(403, msg("This artifact did not declare the connector {name}", name=name[:40]))
    permissions = Permissions(database)
    state = permissions.state(opened.artifact_id, permission_name(name))
    if state != PERMISSION_ALLOWED:
        raise RuntimeRefused(403, msg("The owner of the artifact has not allowed it to use the connector {name} yet",
                                      name=name) if state == PERMISSION_UNSET else
                             msg("The owner of the artifact did not allow it to use the connector {name}", name=name))
    if not opened.viewer.is_owner and permissions.state(opened.artifact_id,
                                                        permission_name(name, True)) != PERMISSION_ALLOWED:
        raise RuntimeRefused(403, msg("Only the owner of the artifact can use its connector {name}", name=name))


def _answer(name: str, operation: str, data: Any) -> dict[str, Any]:
    text = json.dumps(data, ensure_ascii=False, default=str)
    if len(text) <= MAX_RESULT_CHARS:
        return {"connector": name, "operation": operation, "untrusted": True, "truncated": False,
                "data": json.loads(text)}
    return {"connector": name, "operation": operation, "untrusted": True, "truncated": True,
            "data": text[:MAX_RESULT_CHARS]}


async def call(database: Any, registry: Any, opened: Opened, connector: Any, operation: Any, args: Any,
               limiter: AskLimiter | None = None) -> dict[str, Any]:
    """The connector's answer {connector, operation, untrusted, truncated, data}, after every check (module doc)."""
    name = str(connector or "").strip().lower()[:40]
    check_allowed(database, opened, name)
    tool = tool_of(registry, name)
    if tool is None:
        raise RuntimeRefused(503, msg("The connector {name} is not on in CarlEgid", name=name))
    wanted = str(operation or "").strip()[:80]
    found = getattr(tool, "_operations", {}).get(wanted)
    known = next((op for op in tool.spec.operations if op.name == wanted), None)
    if (found or known) is not None and (found or known).write:
        raise RuntimeRefused(403, msg("An artifact can only read through a connector: {operation} changes data",
                                      operation=wanted))
    if found is None:
        raise RuntimeRefused(400, msg("Unknown operation of the connector {name}: {operation}", name=name,
                                      operation=wanted))
    if args is None:
        args = {}
    if not isinstance(args, dict) or len(json.dumps(args, ensure_ascii=False, default=str)) > MAX_ARGS_CHARS:
        raise RuntimeRefused(400, msg("The arguments of a connector call must be a small object"))
    from engine.tools.framework.arguments import tool_argument_check
    checked = tool_argument_check(tool, {"operation": wanted, "args": args}, strict=True)
    if checked.malformed or checked.violations:
        raise RuntimeRefused(400, msg("Invalid arguments: {problems}", problems="; ".join(checked.violations)[:300]))
    if not (limiter or LIMITER).take(opened.artifact_id, opened.viewer.key):
        raise RuntimeRefused(429, msg("Too many connector calls from this artifact: try again in a minute"))
    from engine.integrations.connectors.spec import ConnectorError
    arguments = checked.arguments.get("args") if isinstance(checked.arguments, dict) else args
    try:
        data = await tool.call(found, dict(arguments or {}), tool.default_profile if tool.profiles else "")
    except ConnectorError as exc:
        raise RuntimeRefused(502, msg("The connector {name} answered with an error: {error}", name=name,
                                      error=str(exc)[:300])) from exc
    except Exception as exc:                       # the service down, a missing library: said, never raised further
        logger.warning("Artifact connector call failed (%s.%s): %s", name, wanted, exc)
        raise RuntimeRefused(502, msg("The connector {name} could not answer: {error}", name=name,
                                      error=str(exc)[:200])) from exc
    return _answer(name, wanted, data)
