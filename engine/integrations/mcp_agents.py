"""
CarlEgid's agents for MCP clients: the `ask_agent(agent, task)` tool of `carlegid mcp-serve`.

The agents offered: first the owner's CUSTOM agents (custom assistants, agent files of the home folder, plugin
agents: engine/agents/custom; 2026-11-28, MCP plan block D), then the built-in domain agents while they are on. A
custom agent runs exactly as when delegate_task delegates to it (its allowlist, disallowedTools, permissionMode,
maxTurns, mcpServers, skills), with the same MCP limits below; agent.custom_agents off = none is offered.

Off by default (integrations.mcp_serve.ask_agent). When it is on, engine/integrations/mcp_server.py offers one more
tool, built here and never registered among CarlEgid's own tools (a chat never sees it):

  schema      `agent` is an enum of the active domain agents (engine/domains/framework/registry.py), narrowed by
              integrations.mcp_serve.agents when that lists names; the description is COMPACT: one line per agent
              from its descriptor (engine/domains/framework/descriptor.py): the one-sentence summary and whether it
              may change files / data HERE (read-only unless named in agents_modifying and it has writing tools)
              and goes online. `describe: true` returns one agent's full description (inputs, results, limits,
              network, what it may change here) without running it: the details are on demand. The description
              names no CarlEgid tool (the client has none of them).
  run         the agent works exactly as when the main agent delegates to it (specialist_runner.run_specialist_outcome:
              its own tools, playbook, model and step budget) in the MCP session's chat, with these limits:
                - read-only unless allowed: an agent not named in integrations.mcp_serve.agents_modifying gets only
                  its read-only tools, and its loop refuses anything else (the read-only request mode);
                - no nested delegation: the run starts at the deepest delegation level, so no helper tool is built;
                - nobody can answer a dialog: every permission request of the run (permission dialog, destructive
                  confirmation, the OK to an online service) is refused at once as unanswered, so nothing is remembered
                  as the user's choice; the agent is told so in its task, and the result lists what was refused.
                  The context is not interactive: an online service without a standing OK is refused by
                  engine/domains/framework/online.py itself, and the agent's questions are not asked;
                - the owner only (the routes are owner-only) and every agent's own rules: an agent turned off, or one
                  the registry would not run here, is refused; a project preset without computer access keeps the
                  computer tools out of the run.
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from engine.core import stream_events
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.core.service_views import AgentCatalogue, PermissionsSandbox, SettingsView, ToolCatalogue

logger = logging.getLogger(__name__)

TOOL_NAME = "ask_agent"
MAX_TASK_CHARS = 8000
# What the agent reads above its task: why some actions fail and what to do about them
MCP_NOTE = ("[This task comes from another program through MCP, outside CarlEgid's window: nobody can confirm an "
            "action now. An action that needs the user's confirmation is refused; do not retry it. Do what you can "
            "and say in your report what you could not do and why.]")
# The structured result of every successful call (MCP outputSchema; describe=true answers status "described")
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "agent": {"type": "string", "description": "The agent that answered"},
        "status": {"type": "string", "description": "COMPLETE, PARTIAL, BLOCKED... of the run, or described"},
        "report": {"type": "string", "description": "The agent's report (or its full description)"},
        "files": {"type": "array", "items": {"type": "string"}, "description": "Files the agent wrote"},
        "refused": {"type": "array", "items": {"type": "string"},
                    "description": "Actions refused because they needed the user's confirmation"},
    },
    "required": ["agent", "status", "report", "files", "refused"],
}
REFUSED_NOTE = ("Actions refused because they need a confirmation, which no dialog can give over MCP: {actions}. "
                "Ask for them in a CarlEgid chat, where you can confirm them.")


def _names(value: Any) -> list[str]:
    from engine.integrations.mcp_server import _names as names
    return [name.lower() for name in names(value)]


def enabled(options: dict[str, Any]) -> bool:
    return bool(options.get("ask_agent", False))


def offered_agents(services: SettingsView, options: dict[str, Any]) -> list:
    """The domain agents ask_agent offers (registry order): active for the owner, narrowed by `agents` when set."""
    from engine.domains.framework import registry

    wanted = set(_names(options.get("agents")))
    return [agent for agent in registry.active_agents(services.settings, restricted=False)
            if not wanted or agent.name in wanted]


def offered_custom_agents(services: AgentCatalogue, options: dict[str, Any]) -> list:
    """
    The owner's custom agents ask_agent offers (assistants, home agent files, plugins; a project's agent files are
    not: the MCP session has no open project of its own), narrowed by `agents`; built-in names are never shadowed.
    """
    from engine.agents.custom.turn import enabled, library_of
    from engine.agents.specialists.specialists import EXPLORER, SPECIALISTS
    from engine.domains.framework.registry import domain_names

    if not enabled(services.settings):
        return []
    try:
        found = library_of(services).available(None, include_files=True)
    except Exception as exc:  # noqa: BLE001 - an unreadable folder never breaks tools/list
        logger.warning("Custom agents for ask_agent not read: %s", exc)
        return []
    wanted = set(_names(options.get("agents")))
    reserved = set(SPECIALISTS) | domain_names() | {EXPLORER.name}
    return [agent for agent in found if agent.name not in reserved and (not wanted or agent.name in wanted)]


def custom_line(definition: Any, may_change: bool) -> str:
    """One custom agent of the compact list: name, description, what it may do HERE."""
    from engine.domains.framework.descriptor import one_line

    marks = ["custom agent", "can change files/data" if may_change and not definition.read_only else "read-only"]
    about = one_line(definition.description) or definition.label or definition.name
    return f"- {definition.name}: {about[:160]} [{', '.join(marks)}]"


def custom_details(definition: Any, allowed_to_modify: bool) -> str:
    """The full description of a custom agent (describe=true), with what it may change through this server."""
    tools = "the generalist set (files, code, git, web)" if definition.tools is None else (
        ", ".join(definition.tools) or "none")
    lines = [f"{definition.name} ({definition.label or definition.name}): {definition.description or '(no description)'}",
             f"Custom agent ({definition.source}{': ' + definition.path if definition.path else ''}).",
             f"Tools: {tools}"]
    if definition.disallowed:
        lines.append(f"Taken away: {', '.join(definition.disallowed)}")
    if definition.mcp_servers:
        lines.append(f"Connectors: {', '.join(definition.mcp_servers)}")
    if definition.skills:
        lines.append(f"Skills: {', '.join(definition.skills)}")
    if definition.max_steps:
        lines.append(f"At most {definition.max_steps} steps")
    if definition.read_only or not allowed_to_modify:
        lines.append("Through MCP here: READ-ONLY (only its tools that change nothing).")
    else:
        lines.append("Through MCP here: it may change files and data; every action that needs a confirmation is refused.")
    if definition.instructions.strip():
        lines.append("Instructions (summary): " + " ".join(definition.instructions.split())[:400])
    return "\n".join(lines)


def may_modify(options: dict[str, Any], agent_name: str) -> bool:
    return agent_name in set(_names(options.get("agents_modifying")))


def agent_line(descriptor, may_change: bool) -> str:
    """One agent of the compact list: name, summary, what it may do HERE (MCP), whether it goes online."""
    marks = ["can change files/data" if may_change and not descriptor.reads_only else "read-only"]
    if descriptor.network:
        marks.append("online")
    return f"- {descriptor.name}: {descriptor.summary} [{', '.join(marks)}]"


class AskAgentTool(Tool):
    """The ask_agent tool of one tools/list (its schema is built from the registry at that moment)."""

    name = TOOL_NAME
    group = "agents"
    output_schema = OUTPUT_SCHEMA

    def __init__(self, agents: list, modifying: set[str], services: ToolCatalogue | None = None,
                 customs: list | None = None):
        from engine.domains.framework.descriptor import for_domain

        self.customs = {definition.name: definition for definition in customs or []}
        self.agents = {**{name: None for name in self.customs}, **{agent.name: agent for agent in agents}}
        self.modifying = set(modifying)
        self.descriptors = {agent.name: for_domain(agent, services) for agent in agents}
        self.read_only = not any(name in self.modifying and not getattr(self.customs.get(name), "read_only", False)
                                 for name in self.agents)
        lines = [custom_line(self.customs[name], name in self.modifying) if name in self.customs
                 else agent_line(self.descriptors[name], name in self.modifying) for name in self.agents]
        self.description = (
            "Asks one of CarlEgid's expert agents (local models and tools on the user's computer) to work on a task "
            "and returns its report and the files it wrote. Give the whole task in one message (data, file paths, "
            "the result you want): the agent cannot ask you questions. Actions that need the user's confirmation "
            "are refused and listed in the result. read-only = it gets only its reading tools here; online = it may "
            "use the network (web pages or the services it declares; one that needs the user's OK is refused unless "
            "already allowed). describe=true returns the "
            "agent's full description (inputs, results, limits) without running it."
            + "\nAgents:\n" + "\n".join(lines))
        self.input_schema = {
            "type": "object",
            "properties": {
                "agent": {"type": "string", "enum": list(self.agents), "description": "The agent that does the task"},
                "task": {"type": "string", "description": "The complete task, with every detail the agent needs"},
                "describe": {"type": "boolean",
                             "description": "true: return the agent's full description instead of running it "
                                            "(task not needed)"},
            },
            "required": ["agent"],
        }

    def details(self, name: str) -> str:
        """The full description of one offered agent, with what it may change through this server."""
        if name in self.customs:
            return custom_details(self.customs[name], name in self.modifying)
        return self.descriptors[name].details(allowed_to_modify=name in self.modifying)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:   # run_call calls ask() instead
        return ToolResult.failure("ask_agent runs only through CarlEgid's MCP server")


def tool_for(services: ToolCatalogue, options: dict[str, Any]) -> AskAgentTool | None:
    """The ask_agent tool, or None (off, or no agent to offer)."""
    if not enabled(options):
        return None
    customs = offered_custom_agents(services, options)
    agents = offered_agents(services, options)
    if not agents and not customs:
        return None
    names = [definition.name for definition in customs] + [agent.name for agent in agents]
    return AskAgentTool(agents, {name for name in names if may_modify(options, name)}, services, customs)


def refusing_emit(services: PermissionsSandbox, emit: Callable[[stream_events.StreamEvent], Awaitable[None]],
                  refused: list[str]) -> Callable[[stream_events.StreamEvent], Awaitable[None]]:
    """The run's emit: every permission request is refused at once (and not sent to the client); the rest passes."""

    async def run_emit(event: stream_events.StreamEvent) -> None:
        if event.type == "permission_request":
            tool = str(event.data.get("tool") or "?")
            refused.append(tool)
            services.permissions.refuse_unanswerable(str(event.data.get("request_id") or ""))
            return
        if event.type == "permission_resolved":
            return
        await emit(event)

    return run_emit


async def ask(services: PermissionsSandbox, conversation: dict, context: ToolContext, tool: AskAgentTool, arguments: dict,
              computer_access: bool) -> ToolResult:
    """One ask_agent call (see the module docstring)."""
    from engine.agents.delegation.helpers import MAX_DEPTH
    from engine.agents.delegation.outcome import ERROR, NO_MODEL, STATUS_TEXT
    from engine.domains.framework import registry
    from engine.agents.specialists.specialist_runner import run_specialist_outcome
    from engine.integrations.mcp_server import serve_options

    name = str(arguments.get("agent") or "").strip().lower()
    task = arguments.get("task")
    if name not in tool.agents:
        return ToolResult.failure(f"agent {name!r} is not offered by this CarlEgid MCP server. "
                                  f"Agents: {', '.join(tool.agents)}")
    custom = tool.customs.get(name)
    agent = registry.get(name) if custom is None else None
    if custom is None and (agent is None or not registry.usable(agent, services.settings, bool(context.restricted),
                                                                 context.user_id)):
        return ToolResult.failure(f"the {name} agent is not available now")
    if arguments.get("describe") is True:
        details = tool.details(name)
        return ToolResult(details, structured={"agent": name, "status": "described", "report": details, "files": [],
                                               "refused": []})
    if not isinstance(task, str) or not task.strip():
        return ToolResult.failure("task must be a non-empty string (or describe=true for the agent's description)")
    task = task.strip()[:MAX_TASK_CHARS]

    refused: list[str] = []
    context.emit = refusing_emit(services, context.emit, refused)
    context.computer_access = computer_access
    context.model_name = str(conversation.get("model") or "") or services.settings.ollama.default_model
    context.delegation_depth = MAX_DEPTH                       # no nested delegation: no helper tool is built
    context.read_only_agent = not may_modify(serve_options(services.settings), name)
    if custom is not None:
        context.custom_agent_definition = custom              # run as offered (engine/agents/custom/turn.py)
    outcome = await run_specialist_outcome(name, f"{MCP_NOTE}\n\n{task}", context)

    label = custom.label or custom.name if custom is not None else agent.label
    parts = [f"[{label}] status: {STATUS_TEXT.get(outcome.status, outcome.status)}"]
    if outcome.report:
        parts.append(outcome.report.strip())
    if refused:
        parts.append(REFUSED_NOTE.format(actions=", ".join(dict.fromkeys(refused))))
    ok = outcome.status not in (ERROR, NO_MODEL)
    files = [str(path) for path in outcome.files or []]
    structured = {"agent": name, "status": str(STATUS_TEXT.get(outcome.status, outcome.status)),
                  "report": (outcome.report or "").strip(), "files": files,
                  "refused": list(dict.fromkeys(refused))} if ok else None
    return ToolResult(ok=ok, output="\n\n".join(parts), files=list(outcome.files or []), structured=structured)
