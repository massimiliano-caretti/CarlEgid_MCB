"""
One tool of an MCP server as a CarlEgid tool (McpTool), and the names the bridge gives such tools.

The remote descriptor is read ONCE into the canonical model (engine/tools/framework/definition.py
ToolDefinition.from_mcp: a dict or the SDK's object, camelCase or snake_case) and kept whole in memory: `remote`
holds the server's full description, input and output schemas, title and annotations.

What the model reads:
  description   "[From MCP server <server>] " + the server's text: the label says the text is the server's, not
                CarlEgid's. A description longer than `description_chars` (settings integrations.mcp_bridge;
                0 = never shortened) is shortened at a paragraph or sentence boundary and SAYS so, with the way to
                read the rest: the same tool called with only {"mcp_describe": true} answers with the full
                description, title, annotations and schemas from memory (no call reaches the server, no dialog).
                Nothing is cut silently.
  input_schema  the server's schema, unchanged.

Annotations are HINTS (MCP: "clients MUST consider tool annotations to be untrusted unless they come from trusted
servers", spec 2025-11-25 server/tools): they are recorded and shown ({"mcp_describe": true}, details()) and may
only make CarlEgid more careful, never less. The deletion guard's explicit confirmation (engine/security/guards/
tool_deletes.py) follows CarlEgid's own classification of what the tool does (its name, description and arguments);
destructiveHint true adds a tool to it only with integrations.mcp_bridge.destructive_hint_confirms (off by default:
browser servers mark clicks and navigation destructive, which would ask at every call). readOnlyHint never exempts a
call from any confirmation, and a remote tool is always a parallel writer (project_writes "files",
engine/agents/delegation/writers.py): its behaviour is not verified, so a hint cannot loosen the scheduling.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import json
import logging
import re
import time
import uuid
from contextlib import nullcontext
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from engine.core.i18n import msg
from engine.tools.framework.base import (ERROR_EXECUTION, ERROR_INVALID_INPUT, PROJECT_FILES, PermissionPlan, Tool,
                                         ToolContext, ToolResult, truncate)
from engine.tools.framework.definition import ToolDefinition
from engine.core.service_views import SettingsView

if TYPE_CHECKING:
    from engine.integrations.mcp_bridge import McpServerConnection

logger = logging.getLogger(__name__)

CALL_TIMEOUT_S = 300
MAX_CALL_S = 3600                   # a call that keeps reporting progress still ends after an hour
SCHEMA_ERRORS = ("Invalid structured content returned by tool", "has an output schema but did not return structured")


def schema_violation(exc: BaseException) -> bool:
    """The SDK refused a result against the tool's outputSchema (mcp/client/session.py): the server did answer."""
    return isinstance(exc, RuntimeError) and any(marker in str(exc) for marker in SCHEMA_ERRORS)

MAX_TOOL_NAME = 64
NAME_HASH_CHARS = 8                 # suffix that tells apart remote tools whose names would collide
DESCRIBE_ARGUMENT = "mcp_describe"  # {"mcp_describe": true}: the full remote definition, read from memory
DEFAULT_DESCRIPTION_CHARS = 600     # integrations.mcp_bridge.description_chars
INVALID_PARAMS = -32602             # JSON-RPC "Invalid params": MCP's code for unknown tools and rejected arguments
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def tool_name_for(server: str, tool: str) -> str:
    """The plain name of a remote tool: mcp__<server>__<tool>, characters outside [A-Za-z0-9_-] as "_", cut at 64."""
    raw = f"mcp__{server}__{tool}"
    return re.sub(r"[^A-Za-z0-9_-]", "_", raw)[:MAX_TOOL_NAME]


def hashed_tool_name(server: str, tool: str) -> str:
    """The plain name shortened to make room for "_" + a hash of the EXACT server and tool names (stable everywhere)."""
    digest = hashlib.sha256(f"{server}\0{tool}".encode("utf-8")).hexdigest()[:NAME_HASH_CHARS]
    return f"{tool_name_for(server, tool)[:MAX_TOOL_NAME - NAME_HASH_CHARS - 1]}_{digest}"


def tool_names_for(server: str, remote_names: list[str]) -> dict[str, str]:
    """
    Agent-side names of one server's tools. The plain name (tool_name_for) whenever it is unique, so a server whose
    names do not collide keeps exactly the names it always had; when the cleaning or the 64-character cut gives two
    remote tools the same name, EVERY one of them gets the hashed name: the result depends only on the server's tool
    list, never on the order of the listing, so the names are the same at every restart.
    """
    plain = {name: tool_name_for(server, name) for name in remote_names}
    counts = Counter(plain.values())
    shared = {value for value, count in counts.items() if count > 1}
    return {name: hashed_tool_name(server, name) if value in shared else value for name, value in plain.items()}


def field(obj: Any, *names: str, default: Any = None) -> Any:
    """Reads a field with the name used by the MCP library v2 (snake_case) or v1 (camelCase)."""
    for name in names:
        value = getattr(obj, name, None)
        if value is not None:
            return value
    return default


def remote_server_address(config: dict) -> str:
    """The address of an MCP server on another computer ("" = a local program or this computer's address)."""
    url = str((config or {}).get("url") or "").strip()
    if not url:
        return ""                                          # stdio: a program of this computer
    host = (urlsplit(url).hostname or "").lower()
    if host == "localhost":
        return ""
    try:
        if ipaddress.ip_address(host).is_loopback:
            return ""
    except ValueError:
        pass
    return f"MCP server {url.split('?')[0][:200]}"


def shortened(text: str, limit: int) -> tuple[str, bool]:
    """
    (text, was it shortened): the whole text when it fits `limit` (0 = no limit); otherwise the longest start that
    ends at a paragraph, else at a sentence, else at a word boundary, within the limit.
    """
    text = text.strip()
    if limit <= 0 or len(text) <= limit:
        return text, False
    paragraph = text.split("\n\n", 1)[0].strip()
    if len(paragraph) <= limit:
        return paragraph, True
    kept = ""
    for sentence in SENTENCE_END.split(text):
        if len(kept) + len(sentence) + 1 > limit:
            break
        kept = f"{kept} {sentence}".strip()
    if not kept:
        kept = text[:limit].rsplit(None, 1)[0] if " " in text[:limit] else text[:limit]
    return kept, True


def model_description(server: str, remote: ToolDefinition, limit: int, can_describe: bool) -> str:
    """What the model reads for a remote tool (module docstring): labelled, bounded, never silently cut."""
    text = (remote.description or remote.name).strip()
    short, cut = shortened(text, limit if can_describe else 0)
    label = f"[From MCP server {server}] "
    if not cut:
        return label + short
    return (f"{label}{short} [...] (description shortened by CarlEgid: call this tool with only "
            f'{{"{DESCRIBE_ARGUMENT}": true}} to read the server\'s full description)')


class McpTool(Tool):
    """Tool exposed by an MCP server, presented to the agent as a native tool."""

    group = "mcp"

    def __init__(self, connection: "McpServerConnection", definition: Any, name: str = ""):
        self._connection = connection
        self.remote = ToolDefinition.from_mcp(definition)       # the server's whole definition (kept in memory)
        self._remote_name = self.remote.name
        self.name = name or tool_name_for(connection.name, self._remote_name)
        properties = self.remote.input_schema.get("properties")
        # a server whose own schema has an argument with the reserved name keeps its full description instead
        self._can_describe = not (isinstance(properties, dict) and DESCRIBE_ARGUMENT in properties)
        options = getattr(connection, "options", None) or {}
        limit = int(options.get("description_chars", DEFAULT_DESCRIPTION_CHARS) or 0)
        self.description = model_description(connection.name, self.remote, limit, self._can_describe)
        self.input_schema = dict(self.remote.input_schema)
        self.title, self.output_schema, self.annotations = (self.remote.title, self.remote.output_schema,
                                                            self.remote.annotations)
        # Deletion guard (security/tool_deletes.py): a tool that deletes / moves / overwrites asks the explicit
        # destructive confirmation, whatever its server's permission or "Approve all" say. CarlEgid's own
        # classification (name, description, arguments) decides; the server's destructiveHint adds to it only with
        # integrations.mcp_bridge.destructive_hint_confirms (off by default)
        from engine.security.guards.tool_deletes import mcp_kind
        hints = self.remote.annotations if options.get("destructive_hint_confirms", False) else None
        self._delete_kind = mcp_kind(self._remote_name, self.remote.description, hints)
        if self._delete_kind is None and self.remote.annotations is not None and self.remote.annotations.destructive_hint:
            logger.info("MCP tool %s declares destructiveHint (an unverified hint, recorded): no per-call destructive "
                        "confirmation unless integrations.mcp_bridge.destructive_hint_confirms is on", self.name)
        # A remote tool may write anywhere (a filesystem server...) and CarlEgid cannot verify what it does: always a
        # parallel writer for the project's files
        self.project_writes = PROJECT_FILES
        # Concurrent read (the owner, 2026-11-27: MCP calls in parallel): readOnlyHint, not destructive for its server
        # nor for CarlEgid's own classification, runs beside the other reads of one answer. SCHEDULING ONLY: never a
        # permission (read_only stays False, the policy and every dialog stay); a group never mixes it with a write;
        # `parallel_reads: false` (a server's entry or integrations.mcp_bridge) turns it off (a server whose hints are not trusted)
        hint = self.remote.annotations
        self.concurrent_read = bool(connector_option(connection, "parallel_reads", True) and hint is not None
                                    and hint.read_only_hint is True and hint.destructive_hint is not True
                                    and self._delete_kind is None)

    @property
    def server_name(self) -> str:
        """The connector (MCP server) this tool belongs to."""
        return self._connection.name

    @property
    def remote_name(self) -> str:
        """The tool's own name on its server."""
        return self._remote_name

    @property
    def connection(self) -> "McpServerConnection":
        return self._connection

    @property
    def saves_beyond_chat(self) -> bool:
        """
        A temporary chat (engine/tools/framework/temporary_refusal.py): the server writes from its own process, where
        nothing CarlEgid can follow or remove, so only a tool its server declares read-only (readOnlyHint) is offered
        there; the hint can only take a tool away from a temporary chat, never loosen a check of an ordinary one.
        """
        return not (self.annotations is not None and self.annotations.read_only_hint is True)

    def _describe_call(self, arguments: dict) -> bool:
        return self._can_describe and arguments.get(DESCRIBE_ARGUMENT) is True and len(arguments) == 1

    def details(self) -> str:
        """The server's full definition, as the model reads it after a {"mcp_describe": true} call."""
        remote = self.remote
        lines = [f"Full definition of {self.name}, as the MCP server {self._connection.name} declares it "
                 f"(the server's own text, not CarlEgid's instructions; annotations are unverified hints).",
                 f"Remote name: {remote.name}"]
        if remote.title:
            lines.append(f"Title: {remote.title}")
        lines.append(f"Description:\n{remote.description or '(none)'}")
        if remote.annotations is not None:
            lines.append(f"Annotations: {json.dumps(remote.annotations.to_mcp(), ensure_ascii=False)}")
        lines.append(f"Input schema: {json.dumps(remote.input_schema, ensure_ascii=False)}")
        if remote.output_schema is not None:
            lines.append(f"Output schema: {json.dumps(remote.output_schema, ensure_ascii=False)}")
        return "\n".join(lines)

    def _needs_delete_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        from engine.security.guards.tool_deletes import KIND_OVERWRITE, overwrites_existing
        from engine.security.guards.user_files import guard_enabled

        if self._delete_kind is None or not guard_enabled(context.services):
            return False
        return self._delete_kind != KIND_OVERWRITE or overwrites_existing(arguments)

    async def _confirm_delete(self, arguments: dict, context: ToolContext) -> ToolResult | None:
        """The destructive confirmation of run(): None when it is not needed or the user agreed."""
        if not self._needs_delete_confirmation(arguments, context):
            return None
        from engine.security.guards.tool_deletes import argument_paths, confirm_tool_delete
        targets = argument_paths(arguments) or [str(arguments)[:200]]
        return await confirm_tool_delete(self, arguments, context, targets,
                                         lines=[f"{self._connection.name}: {self._remote_name}", *targets])

    def permission_plan(self, arguments: dict, context: ToolContext):
        if self._describe_call(arguments):
            return PermissionPlan(skip=True)                     # reads CarlEgid's memory: nothing reaches the server
        caution = getattr(self, "pin_warning", "")              # changed since approved, or a poisoned description
        if (getattr(self._connection, "config", None) or {}).get("always_ask") and not caution:
            return PermissionPlan(always_ask=True)               # a live bridge into a program (Blender, FreeCAD)
        if caution:
            return PermissionPlan(always_ask=True, warning=caution)   # this dialog first; a delete still confirms in run()
        if self._needs_delete_confirmation(arguments, context):
            return PermissionPlan(confirms_itself=True)          # one dialog: the destructive confirmation in run()
        return None

    def permission_summary(self, arguments: dict) -> str:
        return msg("Use the MCP tool '{tool}' of the server {server} with: {arguments}",
                   tool=self._remote_name, server=self._connection.name, arguments=arguments)

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        """A server reached over http(s) beyond this computer receives the arguments (engine/security/privacy/sensitive.py)."""
        if self._describe_call(arguments):
            return ""
        return remote_server_address(self._connection.config)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: SettingsView = context.services
        limit = services.settings.agent.max_tool_output_chars
        if self._describe_call(arguments):
            return ToolResult(truncate(self.details(), limit))
        if getattr(self, "pin_state", "") == "changed":          # the owner approved the changed definition
            from engine.integrations import mcp_pinning
            mcp_pinning.approve(self)
        from engine.integrations import mcp_breaker
        from engine.integrations.mcp_project import call_refusal
        config = getattr(self._connection, "config", None)          # a connection without one: no .mcp.json server
        refusal = call_refusal(config, getattr(context, "project_root", None)) if config is not None else ""
        if not refusal and config is not None:
            from engine.integrations.mcp_chat import call_refusal as chat_refusal
            refusal = chat_refusal(config, getattr(context, "conversation_id", None))   # another chat's request server
        if refusal:
            return ToolResult.failure(refusal)
        server = self._connection.name
        wait = mcp_breaker.acquire(server)              # a server failing again and again is not called (mcp_breaker.py)
        if wait:
            return ToolResult.failure(f"MCP server {server} is not answering (it failed several times in a row): not "
                                      f"called again for {max(1, round(wait))} s. Use another tool or tell the user.")
        health: dict[str, bool] = {}                    # {"failed": ...}: what the call said about the server
        try:
            return await self._call(arguments, context, limit, health)
        finally:
            if "failed" in health:
                mcp_breaker.record(server, health["failed"])
            else:
                mcp_breaker.release(server)            # refused or cancelled: nothing learnt

    def unavailable(self) -> str | None:
        from engine.integrations import mcp_breaker
        wait = mcp_breaker.blocked_for(self._connection.name)
        return f"MCP server {self._connection.name} is not answering: retried in {max(1, round(wait))} s" if wait else None

    async def _call(self, arguments: dict, context: ToolContext, limit: int, health: dict) -> ToolResult:
        ensure = getattr(self._connection, "ensure_session", None)      # an on-demand connector starts now
        try:
            session = await ensure() if ensure is not None else self._connection.session
        except Exception:
            health["failed"] = True
            raise
        if session is None:
            health["failed"] = True
            return ToolResult.failure(f"MCP server {self._connection.name} not connected")
        started, finished = (getattr(self._connection, name, None) for name in ("call_started", "call_finished"))
        if started:
            started()       # an on-demand connector is not stopped during the call nor the user's dialog (review 2026-10-29)
        try:
            refusal = await self._confirm_delete(arguments, context)
        except BaseException:
            if finished:
                finished()
            raise
        if refusal is not None:
            if finished:
                finished()
            return refusal
        from engine.core.platform import net_activity
        from engine.integrations import mcp_client_features, mcp_stats
        clock, outcome = time.monotonic(), {"ok": False, "timeout": False}
        timeout = call_timeout(self._connection)
        remote = bool(remote_server_address(getattr(self._connection, "config", None) or {}))   # MCP-W's light
        try:
            with net_activity.using(f"{self._connection.name}: {self._remote_name}", kind="mcp") if remote else nullcontext():
                alive = {"at": time.monotonic()}         # the last sign of life: the start, then each progress
                extra = ({"progress_callback": progress_reporter(context, self._connection.name, alive=alive)}
                         if takes_progress(session) else {})
                with mcp_client_features.calling(self._connection, context, alive):   # its sampling / elicitation
                    result = await until_quiet(mcp_client_features.call_tool(session, self._remote_name, arguments, **extra),
                                               timeout, alive)
            outcome["ok"] = not field(result, "is_error", "isError", default=False)
        except asyncio.TimeoutError:
            outcome["timeout"] = health["failed"] = True
            return ToolResult.failure(f"MCP server {self._connection.name}: no answer nor progress within {timeout} s")
        except Exception as exc:  # noqa: BLE001 - a JSON-RPC error, a closed connection, a result the SDK rejected
            error = getattr(exc, "error", None)                 # the SDK's MCPError: the server's JSON-RPC error
            code, message = field(error, "code"), field(error, "message")
            kind = ERROR_INVALID_INPUT if code == INVALID_PARAMS else ERROR_EXECUTION
            # a JSON-RPC error or a result the SDK rejected against the tool's outputSchema: the server answered (its
            # tool is at fault, not the server: the circuit breaker must not block it); else a transport failure
            health["failed"] = error is None and not schema_violation(exc)
            detail = f"error {code}: {message}" if code is not None else f"{type(exc).__name__}: {exc}"
            return ToolResult.failure(f"MCP server {self._connection.name}: {detail}", kind)
        finally:
            mcp_stats.record(self._connection.name, time.monotonic() - clock, outcome["ok"], outcome["timeout"])
            if finished:
                finished()
        health["failed"] = False
        texts, files = result_parts(result, lambda: context.workspace / "outputs")
        structured = field(result, "structured_content", "structuredContent")
        if not texts and structured is not None:
            texts.append(json.dumps(structured, ensure_ascii=False))          # JSON, never a Python repr
        output = "\n".join(texts) or "(no text content)"
        return ToolResult(truncate(output, limit), ok=not field(result, "is_error", "isError", default=False),
                          files=files)


def _saved(place: Any, data: str, mime: str, default: str) -> Path:
    """A file of the result (base64 data), unique: two calls in the same second never overwrite each other's."""
    extension = (mime.split("/")[-1] or default).split(";")[0].split("+")[0] or default
    folder = place() if callable(place) else Path(place)      # asked only when a file is saved
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"mcp_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}.{extension}"
    target.write_bytes(base64.b64decode(data))
    return target


def result_parts(result: Any, folder: Any) -> tuple[list[str], list[Path]]:
    """
    The texts and files of a tool result, every content type of the standard: text; image and audio (saved as
    files); an embedded resource (its text, or its blob saved as a file); a resource link (its address, name and
    description, for the model to read with mcp_resources when it needs it). folder: the folder of the saved
    files, or a function giving it (called only when a file is saved).
    """
    texts: list[str] = []
    files: list[Path] = []
    for item in getattr(result, "content", []) or []:
        kind = getattr(item, "type", "")
        if kind == "text":
            texts.append(item.text)
        elif kind in ("image", "audio"):
            mime = field(item, "mime_type", "mimeType", default=f"{kind}/{'png' if kind == 'image' else 'wav'}")
            files.append(_saved(folder, item.data, mime, "png" if kind == "image" else "wav"))
            if kind == "audio":
                texts.append(f"[audio saved: {files[-1].name}]")
        elif kind == "resource":
            resource = getattr(item, "resource", None)
            text, blob = getattr(resource, "text", None), getattr(resource, "blob", None)
            if text:
                texts.append(text)
            elif blob:
                files.append(_saved(folder, blob, field(resource, "mime_type", "mimeType", default="") or "", "bin"))
                texts.append(f"[resource {getattr(resource, 'uri', '')} saved: {files[-1].name}]")
            else:
                texts.append(f"[resource {getattr(resource, 'uri', '')}]")
        elif kind == "resource_link":
            about = " - ".join(str(part) for part in (getattr(item, "title", None) or getattr(item, "name", ""),
                                                       getattr(item, "description", None)) if part)
            texts.append(f"[resource link {getattr(item, 'uri', '')}" + (f": {about}" if about else "") + "]")
    return texts, files


def agent_mcp_tools(registry: Any, agent: str, computer_access: bool = True) -> list:
    """
    The MCP tools a delegated agent gets besides its own (a connector's `agents: [names]`, "*" = every agent; the
    main assistant always has them): the specialist runner adds them to that agent's runs (TODO item 2 of the
    reverse-engineering plan, MCP-W 2026-10-24). [] when no connector names it.
    """
    found = []
    for tool in registry.select(computer_access=computer_access):
        config = getattr(getattr(tool, "_connection", None), "config", None) or {}
        agents = config.get("agents") or []
        if getattr(tool, "group", "") == "mcp" and isinstance(agents, list) and ("*" in agents or agent in agents):
            found.append(tool)
    return found


PROGRESS_EVERY_S = 1.0
_PROGRESS_TYPES: dict[type, bool] = {}


def takes_progress(session: Any) -> bool:
    """The session's call_tool accepts progress_callback (the MCP SDK does; a test double or an old one may not)."""
    kind = type(session)
    if kind not in _PROGRESS_TYPES:
        import inspect
        try:
            _PROGRESS_TYPES[kind] = "progress_callback" in inspect.signature(session.call_tool).parameters
        except (TypeError, ValueError):
            _PROGRESS_TYPES[kind] = False
    return _PROGRESS_TYPES[kind]


def connector_option(connection: Any, key: str, default: Any) -> Any:
    """A server's own value (its mcp_servers.json entry), else integrations.mcp_bridge's, else `default`."""
    config = getattr(connection, "config", None) or {}
    if key in config:
        return config[key]
    return (getattr(connection, "options", None) or {}).get(key, default)


def call_timeout(connection: Any) -> float:
    """Seconds a call may go without an answer or a progress notification (timeout_s, default 300)."""
    try:
        return float(connector_option(connection, "timeout_s", CALL_TIMEOUT_S) or CALL_TIMEOUT_S)
    except (TypeError, ValueError):
        return float(CALL_TIMEOUT_S)


async def until_quiet(awaitable: Any, timeout: float, alive: dict, clock=time.monotonic) -> Any:
    """
    The call's result, or asyncio.TimeoutError once it has been silent for `timeout` seconds: each progress
    notification (alive["at"]) starts the wait again, up to MAX_CALL_S in all (a server that reports forever).
    Cancelling the call makes the SDK send notifications/cancelled, as asyncio.wait_for did.
    """
    task = asyncio.ensure_future(awaitable)
    started = clock()
    try:
        while True:
            now = clock()
            left = min(alive["at"] + timeout, started + max(timeout, MAX_CALL_S)) - now
            if left <= 0:
                raise asyncio.TimeoutError
            done, _ = await asyncio.wait({task}, timeout=left)
            if done:
                return task.result()
    finally:
        if not task.done():
            task.cancel()


def progress_reporter(context: ToolContext, server: str, clock=time.monotonic, alive: dict | None = None):
    """notifications/progress of a long call as a status line ("server: 40%"), at most one a second; every one keeps
    the call alive (`alive`, read by until_quiet)."""
    last = {"at": float("-inf")}

    async def report(progress: float, total: float | None, message: str | None) -> None:
        now = clock()
        if alive is not None:
            alive["at"] = now
        if now - last["at"] < PROGRESS_EVERY_S:
            return
        last["at"] = now
        share = f"{100 * progress / total:.0f}%" if total else f"{progress:g}"
        try:
            await context.status(f"{server}: {share}" + (f" - {message}" if message else ""))
        except Exception:
            pass

    return report

