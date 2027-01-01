"""
A project's own MCP servers: the `.mcp.json` of the open code folder (Claude Code's format, mcp_project_file.py),
offered as connectors of the MCP bridge ONLY after the owner approved that project's server list.

Consent (agent.project_mcp, on by default; off = the file is never read):
  - the first owner turn of a chat bound to a folder with a `.mcp.json` asks ONE permission dialog listing every
    server (the command it runs or the address it reaches, the environment variables it reads, never their values);
    always asked, also with "approve everything": the file is code written by whoever wrote the project;
  - the answer is stored per project with the sha256 of the file (<data_dir>/mcp/project_consent.json): an
    approved list joins the bridge, a denied one is never asked again while the file stays the same; ANY change of
    the file asks again (the old approval no longer counts, its servers leave the bridge). A dialog that expires or
    is dismissed stores nothing (asked again next time);
  - network users, chats without computer access and turns nobody can answer are never asked and never get them.
Approved servers run like the owner's connectors with three fixed rules: `start: on_demand` (offered from the
remembered tool list, started at the first call; the very first time once to read the list), `permission: ask`
(every call asks, whatever the file says) and `project_root`: their tools are offered and run only in chats of
that project (scoped_tools, McpTool.run). `${VAR}` values are expanded from the engine's environment only now,
for approved servers (mcp_project_file.expand_config); a stdio server runs in the project folder.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg
from engine.integrations.mcp_project_file import describe_server, expand_config, read_project_servers
from engine.core.service_views import McpAccess, McpTools

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

PERMISSION_TOOL = "project_mcp_servers"
STORE_NAME = "project_consent.json"
STATUS_NONE, STATUS_PENDING, STATUS_APPROVED, STATUS_DENIED = "none", "pending", "approved", "denied"
CONNECTOR_NAME = re.compile(r"[^a-z0-9_-]+")

_locks: dict[str, asyncio.Lock] = {}
_tasks: set[asyncio.Task] = set()
_store_lock = threading.Lock()


def _real(path: Path | str) -> str:
    return os.path.realpath(os.path.expanduser(str(path)))


def enabled(settings: Any) -> bool:
    return getattr(getattr(settings, "agent", None), "project_mcp", True) is not False


# --------------------------------------------------------------------------- #
# The consent records
# --------------------------------------------------------------------------- #

def store_path(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / "mcp" / STORE_NAME


def load_consents(settings: Any) -> dict[str, dict[str, Any]]:
    """{project realpath: {"digest", "approved", "servers", "at"}}; {} when there is none or it is unreadable."""
    try:
        data = json.loads(store_path(settings).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_consents(settings: Any, data: dict[str, dict[str, Any]]) -> None:
    path = store_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def record_consent(settings: Any, root: Path | str, digest: str, approved: bool, servers: list[str]) -> None:
    with _store_lock:
        data = load_consents(settings)
        data[_real(root)] = {"digest": digest, "approved": bool(approved), "servers": list(servers),
                             "at": int(time.time())}
        _save_consents(settings, data)


def forget_consent(settings: Any, root: Path | str) -> bool:
    with _store_lock:
        data = load_consents(settings)
        if data.pop(_real(root), None) is None:
            return False
        _save_consents(settings, data)
        return True


def project_status(settings: Any, root: Path | str) -> dict[str, Any]:
    """What the project's file holds and where its consent stands (status none | pending | approved | denied)."""
    found = read_project_servers(root)
    record = load_consents(settings).get(_real(root)) or {}
    if not found.servers:
        status = STATUS_NONE
    elif record.get("digest") != found.digest:
        status = STATUS_PENDING                       # never answered, or the file changed since the answer
    else:
        status = STATUS_APPROVED if record.get("approved") else STATUS_DENIED
    return {"root": _real(root), "file": str(found.path), "digest": found.digest, "status": status,
            "servers": [{"name": name, "connector": connector_name(root, name), "summary": describe_server(name, config)}
                         for name, config in found.servers.items()],
            "problems": [str(problem) for problem in found.problems], "answered_at": record.get("at")}


# --------------------------------------------------------------------------- #
# Connector configurations for the bridge
# --------------------------------------------------------------------------- #

def connector_name(root: Path | str, name: str) -> str:
    """The bridge name of a project server: its own name and a short mark of the project (unique per project)."""
    mark = hashlib.sha256(_real(root).encode("utf-8")).hexdigest()[:4]
    clean = CONNECTOR_NAME.sub("-", name.lower()).strip("-_") or "server"
    return f"{clean[:24]}-{mark}"


def project_configs(settings: Any, root: Path | str, environ: dict[str, str] | None = None) -> dict[str, dict]:
    """The bridge configurations of one APPROVED, unchanged project file ({} otherwise)."""
    record = load_consents(settings).get(_real(root)) or {}
    if not record.get("approved"):
        return {}
    found = read_project_servers(root)
    if not found.servers or found.digest != record.get("digest"):
        return {}
    configs = {}
    for name, config in found.servers.items():
        missing: list[str] = []
        built = expand_config(config, environ, missing)
        if missing:
            logger.info("Project MCP server %s of %s: unset variables %s", name, root, ", ".join(missing))
        built.update({"start": "on_demand", "permission": "ask", "project_root": _real(root), "source": ".mcp.json",
                      "digest": found.digest})
        if built.get("command"):
            built["cwd"] = _real(root)
        configs[connector_name(root, name)] = built
    return configs


def approved_configs(settings: Any, environ: dict[str, str] | None = None) -> dict[str, dict]:
    """Every approved project's servers (a project whose file changed or vanished gives none)."""
    if not enabled(settings):
        return {}
    configs: dict[str, dict] = {}
    for root, record in load_consents(settings).items():
        if isinstance(record, dict) and record.get("approved") and Path(root).is_dir():
            configs.update(project_configs(settings, root, environ))
    return configs


def connector_configs(services: McpAccess) -> dict[str, dict]:
    """Every connector the bridge runs: settings.yaml, the interface's (imported ones expanded), approved projects
    and the running chats' request servers (mcp_chat.py; a configured connector keeps its name)."""
    from engine.integrations.external_import.mcp_servers import expanded_imports
    from engine.integrations.mcp_chat import active_configs

    merged = expanded_imports(services.mcp_config.merged_with(services.settings.mcp_servers))
    return {**active_configs(), **approved_configs(services.settings), **merged}


async def apply_to_bridge(services: McpTools) -> None:
    """The bridge follows the new consent: added or removed project connectors only (the others keep running)."""
    bridge = getattr(services, "mcp", None)
    if bridge is None or not hasattr(bridge, "sync"):
        return
    try:
        await bridge.sync(connector_configs(services), services.tools, services.permissions)
    except Exception as exc:                            # a help: the chat and the other connectors go on
        logger.warning("Project MCP servers not applied: %s", exc)


# --------------------------------------------------------------------------- #
# The turn: scope and the one question
# --------------------------------------------------------------------------- #

def in_scope(config: dict | None, project_root: Path | str | None) -> bool:
    """A connector of a project is used only in that project's chats; every other connector everywhere."""
    scope = (config or {}).get("project_root")
    return not scope or (project_root is not None and _real(project_root) == scope)


def call_refusal(config: dict | None, project_root: Path | str | None) -> str:
    """Why a call of this connector's tool is refused here ("" = allowed): another project, or a changed file."""
    scope = (config or {}).get("project_root")
    if not scope:
        return ""
    if not in_scope(config, project_root):
        return msg("This MCP server belongs to the project {root}: its tools work only in that project's chats.",
                   root=scope)
    if read_project_servers(scope).digest != config.get("digest"):
        return msg("The project's .mcp.json changed since you approved it: its servers are asked about again in "
                   "the next message.")
    return ""


def scoped_tools(tools: list, project_root: Path | str | None) -> list:
    """`tools` without the MCP tools of another project's servers."""
    return [tool for tool in tools
            if in_scope(getattr(getattr(tool, "_connection", None), "config", None), project_root)]


def _connected(services: McpAccess, root: Path | str) -> bool:
    """Does the bridge run a connector of this project now?"""
    real = _real(root)
    return any((getattr(c, "config", None) or {}).get("project_root") == real
               for c in getattr(getattr(services, "mcp", None), "connections", None) or [])


async def offer_project_servers(services: McpTools, context: "ToolContext", root: Path | str | None) -> str:
    """
    Asks the owner once about the folder's `.mcp.json` when its list is new or changed; returns the status.
    Never asks a network user, a chat without computer access or a turn nobody can answer.
    """
    settings = getattr(services, "settings", None)
    if root is None or not enabled(settings):
        return STATUS_NONE
    state = await asyncio.to_thread(project_status, settings, root)
    if state["status"] != STATUS_PENDING:
        return state["status"]
    if state["answered_at"] is not None and _connected(services, root):
        await apply_to_bridge(services)                 # the file changed: the old approval's servers leave first
    permissions = getattr(services, "permissions", None)
    if (permissions is None or getattr(context, "restricted", True) or not getattr(context, "computer_access", False)
            or not getattr(context, "interactive", False)):
        return STATUS_PENDING
    lock = _locks.setdefault(state["root"], asyncio.Lock())
    async with lock:                                    # one dialog per project, even for parallel chats
        state = await asyncio.to_thread(project_status, settings, root)
        if state["status"] != STATUS_PENDING:
            return state["status"]
        summary = msg("The project {root} lists MCP servers in .mcp.json. Allow CarlEgid to offer them? Each one "
                      "starts only when a tool of it is used, every call asks you, and they work only in this "
                      "project's chats. A change of the file asks again.\n\n{servers}", root=state["root"],
                      servers="\n".join(server["summary"] for server in state["servers"]))
        report: dict = {}
        allowed = await permissions.request(
            context.conversation_id, PERMISSION_TOOL, {"root": state["root"], "digest": state["digest"]}, summary,
            context.emit, force_ask=True, always_ask=True, report=report,
            warning=msg("A server of this list runs as a program of your account, outside CarlEgid's sandbox."))
        if not report.get("answered", True):
            return STATUS_PENDING                       # expired or dismissed: asked again next time
        record_consent(settings, state["root"], state["digest"], bool(allowed),
                       [server["name"] for server in state["servers"]])
        logger.info("Project MCP servers of %s %s", state["root"], "approved" if allowed else "denied")
    if allowed:
        task = asyncio.create_task(apply_to_bridge(services))   # started in the background: the turn does not wait
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    return STATUS_APPROVED if allowed else STATUS_DENIED
