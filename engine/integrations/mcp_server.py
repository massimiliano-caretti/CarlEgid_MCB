"""
MCP server mode: a chosen subset of CarlEgid's tools offered to other MCP clients (`carlegid mcp-serve`).

The protocol side is in the CLI (integrations/cli/carlegid_cli/mcp_serve.py: JSON-RPC 2.0 over stdio, standard
library only); this module is the engine side, reached through two owner-only routes (engine/api/routes/integrations/mcp_serve.py).
Nothing here runs unless the user starts `carlegid mcp-serve`: the engine only answers the CLI.

  exposed_tools()  which tools are offered (settings `integrations.mcp_serve`):
                     tools            names to offer; empty = DEFAULT_TOOLS (local, read-only) plus the tools named
                                      in allow_modifying; also the domain
                                      tools of DOMAIN_TOOLS (the fine-tuning tools, D116)
                     allow_modifying  a tool that can change something (read_only False) is offered only when it is
                                      ALSO named here: listing it in `tools` alone is not enough
                   Tools that end a turn, enable tools, start sub-agents or change the turn's own state are never
                   offered (the same exclusions as code mode, engine/agents/loop/turn_tools.py), nor are the tools a
                   network user could not use (the routes are owner-only anyway).
  run_call()       one call through the agent loop's OWN permission path (ToolExecutionMixin._run_tool_safely in
                   engine/agents/loop/tools.py): the project's toolbox / preset, path permission rules, the injection
                   caution, the confidential-chat gate, the tool's own confirmations and the permission dialog; the
                   destructive guard and the deletion guard run inside the tools as in a chat turn. Nothing is
                   pre-approved for MCP: a tool with policy "ask" asks. The dialogs travel as permission_request events
                   to the CLI, which asks the MCP client (elicitation); no answer is a refusal. Every call is written
                   to the audit log (agent label "mcp") and its output passes the secret masking. A project preset
                   that turns computer access off keeps the computer tools unavailable in its chats, as in a turn.
                   Before that: an unknown tool or arguments that are not an object are protocol errors
                   (error_kind "protocol"). Inside it, the loop's own checks (engine/agents/loop/argument_check.py:
                   prepare_arguments, so also the tool's expand_arguments, as for a model's call) run once, always
                   strict for MCP (DirectCall): arguments that violate the input schema (or the
                   arguments of the operation the call names) are refused without running, error_kind
                   "invalid_input" (MCP: "Servers MUST validate all tool inputs"); a structured payload that does not
                   conform to the output schema makes the call an execution error. At the end (structured_result): a
                   tool that advertises an outputSchema and returned no structured payload is an execution error too
                   ("Servers MUST provide structured results that conform to this schema").
  describe()       the descriptors: Tool.definition().to_mcp() (declared annotations over the derived ones); a tool
                   with `mcp_note` also gets its per-operation schemas (engine/integrations/mcp_descriptors.py); the
                   CLI shapes them per version.
  jobs()           I213 M3: the offered tools whose operations start long-running jobs (a tool's `mcp_job`) and the
                   offered calls that serve their status and their cancellation: the CLI answers those operations
                   with a 2026-07-28 task when the client declares the tasks extension (carlegid_cli/mcp_tasks.py).
  resources        I213 M4: resources/list and resources/read of the runs' results: engine/integrations/mcp_resources.py.
  codicebook       off by default (integrations.mcp_serve.codicebook): the owner's notebooks, notebook_list / read / runs,
                   and notebook_edit / notebook_run when allow_modifying names them (engine/integrations/mcp_notebooks.py)

  ask_agent       off by default (integrations.mcp_serve.ask_agent): one custom or domain agent works on a task, read-only
                   unless allowed, without nested delegation, and with every dialog refused (engine/integrations/
                   mcp_agents.py); background=true answers a job handle that ask_agent_status and ask_agent_stop,
                   offered with it, take (its mcp_job: a 2026-07-28 task).

The calls of one MCP session run in one CarlEgid chat (created by the CLI, its code folder = the folder the client
started `carlegid mcp-serve` in): relative paths, the workspace and the "always allow in this chat" grants are that
chat's, and the chat appears in the history with the audit entries.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.agents.loop.argument_check import (
    argument_refusal, checked_result, prepare_arguments, structured_check,
)
from engine.agents.loop.direct_call import DirectCall
from engine.agents.loop.turn_tools import CODE_MODE_EXCLUDED
from engine.core import stream_events
from engine.core.ids import new_id
from engine.core.settings import integration_options
from engine.tools.framework.base import ERROR_PROTOCOL, Tool, ToolContext, ToolResult
from engine.tools.framework.validation import OUTPUT_STRICT
from engine.core.service_views import McpCall, McpTools, PermissionsSandbox

logger = logging.getLogger(__name__)

AGENT_LABEL = "mcp"
SETTINGS_SECTION = "mcp_serve"
# Offered when `tools` is empty: local, read-only, useful to an editor or another agent
DEFAULT_TOOLS = ("read_file", "list_directory", "find_files", "search_code", "file_outline", "inspect_file",
                 "git_status", "git_diff", "git_log", "search_documents", "chart_check", "pdf_info")
# Never offered, even when named: they belong to a model's turn, not to a single call from outside
NEVER_EXPOSED = frozenset(CODE_MODE_EXCLUDED | {"code_mode", "run_helper", "show_to_user", "show_data",
                                                 "speak_replies", "wait_for"})
MAX_OUTPUT_CHARS = 100_000
_IN_FLIGHT: dict[str, int] = {}    # chat id -> MCP calls running in it now (they share one turn of grants)
HTTP_SCOPES = ("full", "read_only")      # the API key scopes the HTTP transport accepts (UNS-25)
# Domain agents' own tools that may be offered when named in `tools` (D116, 2026-10-21: the fine-tuning tools of the ML
# Research agent; finetune_run also needs allow_modifying, its start / resume ask through the client): name -> module
DOMAIN_TOOLS = {"finetune_read": "engine.domains.science.mlresearch.tools.finetune",
                "finetune_run": "engine.domains.science.mlresearch.tools.finetune"}
# Argus's tools (docs/ARGUS.md), offered when named in `tools`; the analyses run on this chat's model
DOMAIN_TOOLS.update({name: "engine.domains.humanities.argus.main_tools" for name in (
    "argus_analyze_text", "argus_analyze_audio", "argus_compare_sources", "argus_extract_techniques", "argus_report")})


def serve_options(settings) -> dict[str, Any]:
    """integrations.mcp_serve with its defaults (the route reads revision_2026 here too)."""
    return integration_options(settings, SETTINGS_SECTION)


def _names(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [part for part in value.split(",")]
    return [str(name).strip() for name in value or [] if str(name).strip()]


def _domain_tool(name: str, services: PermissionsSandbox) -> Tool | None:
    """
    A domain tool of DOMAIN_TOOLS, built from its module (only when named: nothing else of the agent loads; never while
    the feature it requires is off: engine/core/features.py gated). Its default permission is the one a domain agent's
    tools have: a read-only tool runs, the others ask (a policy the owner set in settings.yaml wins).
    """
    import importlib

    from engine.core.features import gated

    module = DOMAIN_TOOLS.get(name)
    if module is None:
        return None
    found = next((value for value in vars(importlib.import_module(module)).values()
                  if isinstance(value, type) and issubclass(value, Tool) and getattr(value, "name", "") == name), None)
    if found is None or not gated([found], services.settings):     # its own feature off (the fine-tuning's)
        return None
    tool = found()
    permissions = getattr(services, "permissions", None)
    if permissions is not None and hasattr(permissions, "set_default_policy"):
        permissions.set_default_policy(name, "auto" if tool.read_only else "ask")
    return tool


def http_options(settings) -> dict[str, Any]:
    """The Streamable HTTP transport of `carlegid mcp-serve --http` (UNS-25; the CLI serves it, off by default)."""
    options = serve_options(settings)
    return {"enabled": options.get("http") is True, "host": str(options.get("http_host") or "127.0.0.1"),
            "port": int(options.get("http_port") or 8789), "origins": _names(options.get("http_origins")),
            "allow_network": options.get("http_allow_network") is True,
            "sessions": max(1, int(options.get("http_sessions") or 8)),
            "oauth": options.get("http_oauth") is True,                   # MCPP-C4 (mcp_authorization.py)
            "public_url": str(options.get("http_public_url") or "").strip().rstrip("/")}


def oauth_access_ttl_s(settings) -> float:
    """How long an OAuth access token of `carlegid mcp-serve --http` lives (1 minute to a day; 15 minutes)."""
    try:
        minutes = int(serve_options(settings).get("http_oauth_access_minutes") or 15)
    except (TypeError, ValueError):
        minutes = 15
    return float(min(max(minutes, 1), 1440) * 60)


def oauth_approve_url(settings, request_id: str) -> str:
    """The page where the owner answers an authorization request: CarlEgid's interface (?mcp_approve=<id>)."""
    from urllib.parse import quote

    base = str(serve_options(settings).get("http_approve_url") or "").strip().rstrip("/")
    if not base:
        server = settings.server
        https = bool(getattr(server, "lan_access", False)) and bool(getattr(server, "https", True))
        base = f"{'https' if https else 'http'}://127.0.0.1:{int(getattr(server, 'interface_port', 8781))}"
    return f"{base}/?mcp_approve={quote(request_id, safe='')}"


def exposed_tools(services: McpTools, read_only: bool = False) -> dict[str, Tool]:
    """
    name -> tool offered to MCP clients (registry order of `tools`, unknown names skipped); read_only: only the tools
    that change nothing (a read_only API key's HTTP session, UNS-25).
    """
    options = serve_options(services.settings)
    modifying = set(_names(options.get("allow_modifying")))
    wanted = _names(options.get("tools")) or [*DEFAULT_TOOLS, *sorted(modifying - set(DEFAULT_TOOLS))]
    offered: dict[str, Tool] = {}
    for name in wanted:
        tool = services.tools.get(name) or _domain_tool(name, services)
        if tool is None or name in NEVER_EXPOSED or name.startswith("mcp__"):
            continue                         # connectors of CarlEgid are not re-exported (their own servers exist)
        if not tool.read_only and name not in modifying:
            continue
        offered[name] = tool
    from engine.integrations import mcp_agents
    ask_agent = mcp_agents.tool_for(services, options)       # off by default (integrations.mcp_serve.ask_agent)
    if ask_agent is not None and not (read_only and not ask_agent.read_only):
        offered[ask_agent.name] = ask_agent
        offered.update(mcp_agents.companions())               # its background runs: status and stop
    if getattr(getattr(services.settings, "llm_wiki", None), "enabled", False) is True:
        from engine.assistant.llm_wiki.register import mcp_tools     # the LLM Wiki's tools (LW1), off = untouched
        # the same rule as every other tool: one that changes something (wiki_add) only when allow_modifying names it
        offered.update({name: tool for name, tool in mcp_tools(services).items() if tool.read_only or name in modifying})
    from engine.integrations.mcp_notebooks import mcp_tools as notebook_tools   # CodiCEBook (codicebook, off = none)
    offered.update({name: tool for name, tool in notebook_tools(services, options).items()
                    if tool.read_only or name in modifying})
    return {name: tool for name, tool in offered.items() if tool.read_only} if read_only else offered


def describe(tools: dict[str, Tool]) -> list[dict[str, Any]]:
    """
    The MCP tool descriptors: Tool.definition().to_mcp() (name, title, description, inputSchema, outputSchema,
    annotations, the unset ones omitted), exactly the canonical definition. Its annotations are the tool's declared
    hints over the ones CarlEgid derives from facts it knows (definition.derived_annotations: readOnlyHint, and
    openWorldHint for outward / offline-only tools; destructiveHint and idempotentHint only when declared, so an absent
    hint keeps the protocol's cautious default). CarlEgid's operational metadata (ToolOps) is never exported. The CLI
    keeps only the fields of the negotiated protocol version.
    """
    from engine.integrations.mcp_descriptors import detailed

    return [detailed(tool, tool.definition().to_mcp()) for tool in tools.values()]


def jobs(tools: dict[str, Tool]) -> dict[str, dict[str, Any]]:
    """
    tool name -> {"operations", "prefix", "status": {"tool", "operation"}, "cancel": {...}[, "background"]} for every
    offered tool whose `mcp_job` names offered status and cancel tools (a job nobody could follow or stop is not a
    task). Empty operations: every call of the tool that answers a job handle is one (ask_agent background=true);
    an empty status / cancel operation: that tool takes {"handle"} alone; "background": the boolean argument the CLI
    sets for a client that declares the tasks extension (the tool answers at once with a job instead of its result).
    """
    found: dict[str, dict[str, Any]] = {}
    for name, tool in tools.items():
        job = getattr(tool, "mcp_job", None)
        if not isinstance(job, dict):
            continue
        status, cancel = tuple(job.get("status") or ()), tuple(job.get("cancel") or ())
        if len(status) == 2 and len(cancel) == 2 and status[0] in tools and cancel[0] in tools:
            found[name] = {"operations": list(job.get("operations") or ()), "prefix": str(job.get("prefix") or ""),
                           "status": {"tool": status[0], "operation": status[1]},
                           "cancel": {"tool": cancel[0], "operation": cancel[1]}}
            if job.get("background"):
                found[name]["background"] = str(job["background"])
    return found


def structured_result(tool: Tool, result: ToolResult, arguments: Any = None) -> ToolResult:
    """
    The MCP side of structured output, after the loop's check (argument_check.checked_result, strict for MCP): a
    successful result of a tool that advertises an outputSchema must carry structuredContent ("If an output schema is
    provided: Servers MUST provide structured results that conform to this schema", spec 2025-06-18 and 2025-11-25
    server/tools; the SDK client raises "has an output schema but did not return structured content"). A tool that
    returned none: its output read as a JSON object, checked by the same validation.check_structured; nothing usable
    makes the call an execution error, never a success without its structured result.
    """
    if not result.ok or result.structured is not None or tool.definition().output_schema is None:
        return result
    try:
        value = json.loads(result.output or "")
    except ValueError:
        value = None
    if not isinstance(value, dict):
        return ToolResult.failure(f"{tool.name} declares an output schema but returned no structured result")
    result.structured = value
    return structured_check(tool, {"arguments": arguments}, result, OUTPUT_STRICT)


def mask_structured(result: ToolResult) -> int:
    """The secrets inside the strings of a structured result masked like the text output; returns how many."""
    from engine.coding.verification.security_gate import mask_secrets

    count = 0

    def walk(value: Any) -> Any:
        nonlocal count
        if isinstance(value, str):
            masked, hits = mask_secrets(value)
            count += len(hits)
            return masked if hits else value
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        return value

    result.structured = walk(result.structured)
    return count


def result_event(name: str, result: ToolResult) -> dict[str, Any]:
    """The `tool_result` event of /api/mcp-serve/call (the CLI turns it into the MCP CallToolResult)."""
    event: dict[str, Any] = {"name": name, "ok": result.ok, "output": result.output or "",
                             "files": [str(path) for path in result.files or []],
                             "error_kind": result.error_kind}    # "" on success, base.py ERROR_PROTOCOL / ...
    if result.ok and result.structured is not None:
        event["structured"] = result.structured
        if isinstance(result.structured.get("job"), str) and result.structured.get("ttl_s"):
            event["job"] = {key: result.structured.get(key) for key in ("job", "issued_at", "expires_at", "ttl_s")}
    if result.ok and result.resources:
        event["resources"] = list(result.resources)          # I213 M4: resource links (small texts embedded)
    return event


def call_context(services: PermissionsSandbox, conversation: dict, user_id: str | None,
                 emit: Callable[[stream_events.StreamEvent], Awaitable[None]], tools: dict[str, Tool]) -> ToolContext:
    """The ToolContext of an MCP call: the owner's chat, its code folder, nobody at the CarlEgid window."""
    folder = conversation.get("code_folder")
    root = Path(folder) if folder and Path(folder).is_dir() else None
    context = ToolContext(conversation_id=conversation["id"], model_name="", services=services, emit=emit,
                          computer_access=True, user_id=user_id, restricted=False, project_root=root)
    context.interactive = False          # a tool's own questions are not asked: the client answers only permissions
    context.plan_mode = bool(conversation.get("plan_mode"))    # the chat's read-only ("Plan first") mode holds here too
    context.active_tools = list(tools)
    if root is not None:
        # The folder the client works in is trusted like a project opened in CarlEgid (chat_runner does the same)
        services.guard.for_conversation(conversation["id"]).trust_folder(root)
    return context


async def run_call(services: McpCall, conversation: dict, user_id: str | None, name: str, arguments: Any,
                   emit: Callable[[stream_events.StreamEvent], Awaitable[None]], read_only: bool = False) -> ToolResult:
    """One MCP tools/call through the full permission path (see the module docstring)."""

    tools = exposed_tools(services, read_only=read_only)
    if name not in tools:
        return ToolResult.failure(f"Unknown tool: {name} (not offered by this CarlEgid MCP server)", ERROR_PROTOCOL)
    if not isinstance(arguments, dict):
        return ToolResult.failure("tool arguments must be a JSON object", ERROR_PROTOCOL)
    from engine.agents.tool_choice import toolbox
    from engine.tools.framework.registry import COMPUTER_ACCESS_GROUPS

    computer_access = not toolbox.blocks(toolbox.policy_for_conversation(services, conversation), "computer_access")
    if not computer_access and tools[name].group in COMPUTER_ACCESS_GROUPS:
        # The chat's project preset turns computer access off: its tools are not offered there (as in a chat turn)
        return ToolResult.failure(f"the project of this chat turns computer access off: {name} is not available")
    context = call_context(services, conversation, user_id, emit, tools)
    runner = DirectCall(services, context, tools, AGENT_LABEL)
    chat = conversation["id"]
    if not _IN_FLIGHT.get(chat):
        services.permissions.begin_turn(chat)                 # "this turn" grants never outlive the calls running now
    _IN_FLIGHT[chat] = _IN_FLIGHT.get(chat, 0) + 1            # calls running together share one turn (their grants)
    try:
        return await _run_call(services, conversation, name, arguments, tools, context, runner, computer_access)
    finally:
        _IN_FLIGHT[chat] -= 1
        if not _IN_FLIGHT[chat]:
            del _IN_FLIGHT[chat]


async def _run_call(services: McpTools, conversation: dict, name: str, arguments: dict, tools: dict[str, Tool], context: Any,
                    runner: Any, computer_access: bool) -> ToolResult:
    from engine.coding.verification.loop_hooks import mask_tool_output
    from engine.integrations import mcp_agents

    call = {"id": f"mcp-{new_id()}", "name": name, "arguments": dict(arguments)}
    # The loop's own preparation, once (strict for MCP): the ONE normalised dict (AR-3) and the tool's
    # expand_arguments (AR-5), so the dialog, the audit and the tool see what a model's call would carry
    prepare_arguments(runner, [call])
    if name in mcp_agents.TOOL_NAMES:
        # The owner turned ask_agent on: the call itself asks nothing (nor do its status and stop), the agent's own
        # actions follow mcp_agents.py. It skips _run_tool_safely, so the loop's checks are applied here (the same
        # functions, once)
        result = argument_refusal(runner, tools[name], call) or checked_result(
            runner, tools[name], call, await mcp_agents.call(services, conversation, context, tools[name],
                                                             call["arguments"], computer_access))
        denied = False
    else:
        result, denied = await runner._run_tool_safely(call)     # the arguments and the result checked inside
    result = structured_result(tools[name], result, call["arguments"])
    mask_tool_output(result)
    if result.structured is not None and mask_structured(result):
        # the masked payload is a new value: still conforming, or an execution error
        result = structured_check(tools[name], call, result, OUTPUT_STRICT)
    runner._record_audit(call, result, denied)
    if isinstance(result.output, str) and len(result.output) > MAX_OUTPUT_CHARS:
        result.output = result.output[:MAX_OUTPUT_CHARS] + f"\n… ({len(result.output) - MAX_OUTPUT_CHARS} more characters)"
    return result
