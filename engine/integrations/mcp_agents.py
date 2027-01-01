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
  background  `background: true` (MCP plan block D, 2026-12-01): the same run goes to the background of the MCP
              session's chat (engine/agents/delegation/background.py BackgroundAgents: the chat's background tasks,
              the agents map, the GPU slots, the chat model first) and the call answers at once with an opaque job
              handle (JOB_PREFIX, high entropy, valid JOB_TTL_S; unknown = a tool error, expired = one that says so).
              Two companion tools, offered with ask_agent, take the handle:
                ask_agent_status  the status row: the agent's own result (agent, status, report, files, refused) once
                                  it ended, and `task_state` (working, completed, failed, cancelled), a field of its
                                  own, so the agent's `status` (COMPLETE, PARTIAL, ...) is never overloaded;
                ask_agent_stop    stops a working run (cooperative: an ended run is answered as it is).
              AskAgentTool.mcp_job names them: a 2026-07-28 client that declares the tasks extension gets a task
              (carlegid_cli/mcp_tasks.py: the CLI asks for background=true itself; tasks/get reads task_state,
              tasks/cancel is ask_agent_stop). The jobs live in this engine process (a restart forgets them, as it
              forgets the background runs): at most MAX_JOBS kept, at most MAX_WORKING working at once. A finished
              run never wakes the chat (notify_on_exit off): its result is read through the handle.
"""

from __future__ import annotations

import logging
import secrets
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable

from engine.core import stream_events
from engine.tools.framework.base import ERROR_PROTOCOL, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import (AgentCatalogue, AgentJobs, PermissionsSandbox, Scheduling, SettingsView,
                                       ToolCatalogue)

logger = logging.getLogger(__name__)

TOOL_NAME = "ask_agent"
STATUS_TOOL = "ask_agent_status"
STOP_TOOL = "ask_agent_stop"
COMPANIONS = (STATUS_TOOL, STOP_TOOL)
TOOL_NAMES = (TOOL_NAME, *COMPANIONS)
MAX_TASK_CHARS = 8000
JOB_PREFIX = "aaj_"
JOB_TTL_S = 24 * 3600                # a background run's handle (and its result) answers this long after the start
MAX_JOBS = 32                        # jobs kept in memory (the oldest ended ones go first)
MAX_WORKING = 4                      # background runs working at once through MCP (they queue on the GPU slots)
ISO = "%Y-%m-%dT%H:%M:%SZ"
WORKING, COMPLETED, FAILED, CANCELLED = "working", "completed", "failed", "cancelled"
TASK_STATES = (WORKING, COMPLETED, FAILED, CANCELLED)
# What the agent reads above its task: why some actions fail and what to do about them
MCP_NOTE = ("[This task comes from another program through MCP, outside CarlEgid's window: nobody can confirm an "
            "action now. An action that needs the user's confirmation is refused; do not retry it. Do what you can "
            "and say in your report what you could not do and why.]")
# The structured result of every successful call (MCP outputSchema; describe=true answers status "described")
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "agent": {"type": "string", "description": "The agent that answered"},
        "status": {"type": "string", "description": "COMPLETE, PARTIAL, BLOCKED... of the run, or described; a "
                                                    "background run: started, running, stopped or failed until it "
                                                    "ends"},
        "report": {"type": "string", "description": "The agent's report (or its full description)"},
        "files": {"type": "array", "items": {"type": "string"}, "description": "Files the agent wrote"},
        "refused": {"type": "array", "items": {"type": "string"},
                    "description": "Actions refused because they needed the user's confirmation"},
        "job": {"type": "string", "description": "background=true: the job handle"},
    },
    "required": ["agent", "status", "report", "files", "refused"],
}
# ask_agent_status / ask_agent_stop: the same result (the start's job fields are not repeated), with where the run is.
# A row also carries job_issued_at / job_expires_at; like every field not declared, they are allowed (no
# additionalProperties: false), and declaring them would only lengthen the client's tools/list
STATUS_SCHEMA = {
    "type": "object",
    "properties": {
        **{key: value for key, value in OUTPUT_SCHEMA["properties"].items() if key != "job"},
        "task_state": {"type": "string", "enum": list(TASK_STATES),
                       "description": "Where the run is (the agent's own outcome stays in status)"},
        "handle": {"type": "string"},
        "progress": {"type": "string"},
    },
    "required": [*OUTPUT_SCHEMA["required"], "task_state", "handle"],
}
HANDLE_SCHEMA = {"type": "object",
                 "properties": {"handle": {"type": "string",
                                           "description": "The job handle ask_agent background=true returned"}},
                 "required": ["handle"]}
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
    # The 2026-07-28 tasks extension (carlegid_cli/mcp_tasks.py): every call that answers a job handle is a task (no
    # operation names it); the CLI sets `background` itself for a client that declares the extension
    mcp_job = {"operations": (), "prefix": JOB_PREFIX, "status": (STATUS_TOOL, ""), "cancel": (STOP_TOOL, ""),
               "background": "background"}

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
                "background": {"type": "boolean",
                               "description": "true: start the run and answer at once with a job handle; "
                                              "ask_agent_status gives where it is and, once ended, its result; "
                                              "ask_agent_stop stops it"},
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


class AskAgentStatusTool(Tool):
    """ask_agent_status(handle): where a background ask_agent run is and, once it ended, its result."""

    name = STATUS_TOOL
    group = "agents"
    read_only = True
    description = ("Where a background ask_agent run is (task_state: working, completed, failed or cancelled) and, "
                   "once it ended, the agent's result as ask_agent gives it: status, report, files, refused actions.")
    input_schema = HANDLE_SCHEMA
    output_schema = STATUS_SCHEMA
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:   # run_call calls call() instead
        return ToolResult.failure("ask_agent_status runs only through CarlEgid's MCP server")


class AskAgentStopTool(Tool):
    """ask_agent_stop(handle): stops a background ask_agent run."""

    name = STOP_TOOL
    group = "agents"
    # It changes no file and no data, it only ends a run this server started: offered wherever ask_agent is, also
    # to a read-only session; the hint says it acts all the same
    read_only = True
    description = ("Stops a background ask_agent run (what it already did stays; nothing more runs) and answers "
                   "where it is; a run that already ended is answered as it is.")
    input_schema = HANDLE_SCHEMA
    output_schema = STATUS_SCHEMA
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                  open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:   # run_call calls call() instead
        return ToolResult.failure("ask_agent_stop runs only through CarlEgid's MCP server")


def companions() -> dict[str, Tool]:
    """The tools offered with ask_agent: they follow and stop its background runs."""
    return {STATUS_TOOL: AskAgentStatusTool(), STOP_TOOL: AskAgentStopTool()}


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

    context.computer_access = computer_access
    context.model_name = str(conversation.get("model") or "") or services.settings.ollama.default_model
    context.delegation_depth = MAX_DEPTH                       # no nested delegation: no helper tool is built
    context.read_only_agent = not may_modify(serve_options(services.settings), name)
    if custom is not None:
        context.custom_agent_definition = custom              # run as offered (engine/agents/custom/turn.py)
    label = custom.label or custom.name if custom is not None else agent.label
    if arguments.get("background") is True:
        return await start_job(services, context, name, label, task)
    refused: list[str] = []
    context.emit = refusing_emit(services, context.emit, refused)
    outcome = await run_specialist_outcome(name, f"{MCP_NOTE}\n\n{task}", context)
    ok, output, structured = answer_of(name, label, outcome, refused)
    return ToolResult(ok=ok, output=output, files=list(outcome.files or []), structured=structured if ok else None)


def answer_of(name: str, label: str, outcome: Any, refused: list[str]) -> tuple[bool, str, dict]:
    """(ok, text, structured result) of a finished run, as ask_agent answers it (not ok: a tool error)."""
    from engine.agents.delegation.outcome import ERROR, NO_MODEL, STATUS_TEXT

    status = str(STATUS_TEXT.get(outcome.status, outcome.status))
    parts = [f"[{label}] status: {status}"]
    if outcome.report:
        parts.append(outcome.report.strip())
    if refused:
        parts.append(REFUSED_NOTE.format(actions=", ".join(dict.fromkeys(refused))))
    structured = {"agent": name, "status": status, "report": (outcome.report or "").strip(),
                  "files": [str(path) for path in outcome.files or []], "refused": list(dict.fromkeys(refused))}
    return outcome.status not in (ERROR, NO_MODEL), "\n\n".join(parts), structured


# --------------------------------------------------------------------------- #
# Background runs: the job handle, ask_agent_status, ask_agent_stop
# --------------------------------------------------------------------------- #

def _iso(instant: float) -> str:
    return time.strftime(ISO, time.gmtime(instant))


class AgentJob:
    """One background ask_agent run (module docstring): its handle, its background task, once ended its result."""

    def __init__(self, agent: str, label: str, conversation_id: str, user_id: str | None):
        self.handle = JOB_PREFIX + secrets.token_urlsafe(24)
        self.agent, self.label, self.conversation_id, self.user_id = agent, label, conversation_id, user_id
        self.issued = time.time()
        self.expires = self.issued + JOB_TTL_S
        self.entry: Any = None              # the chat's BackgroundTask (engine/agents/runs/background_registry.py)
        self.refused: list[str] = []
        self.ok: bool | None = None         # None until the run ended with an outcome
        self.output = ""
        self.structured: dict | None = None
        self.files: list = []

    def ended_with(self, ok: bool, output: str, structured: dict, files: list) -> None:
        self.ok, self.output, self.structured, self.files = ok, output, structured, list(files)

    def state(self) -> str:
        """working, completed, failed or cancelled: the run's outcome first, then its background task."""
        if self.ok is not None:
            return COMPLETED if self.ok else FAILED
        status = str(getattr(self.entry, "status", "running"))
        if status == "running":
            return WORKING
        return CANCELLED if status == "stopped" else FAILED    # ended without an outcome: an error in the run

    def progress(self, state: str) -> str:
        if state == WORKING:
            return f"the {self.label} agent is working ({int(time.time() - self.issued)} s)"
        if state == CANCELLED:
            return f"the {self.label} agent was stopped"
        if state == FAILED and self.ok is None:
            return f"the {self.label} agent failed: {getattr(self.entry, 'summary', '') or 'unknown error'}"
        return f"the {self.label} agent ended: {(self.structured or {}).get('status', state)}"

    def row(self) -> dict:
        """The status row: the agent's own result (once it ended) and task_state, a field of its own."""
        state = self.state()
        if self.structured is not None:
            row = dict(self.structured)
        else:
            row = {"agent": self.agent, "status": {WORKING: "running", CANCELLED: "stopped"}.get(state, "failed"),
                   "report": self.progress(state) if state == FAILED else "", "files": [],
                   "refused": list(dict.fromkeys(self.refused))}
        row.update(task_state=state, handle=self.handle, progress=self.progress(state),
                   job_issued_at=_iso(self.issued), job_expires_at=_iso(self.expires))
        return row


_JOBS: "OrderedDict[str, AgentJob]" = OrderedDict()


def _prune() -> None:
    """At most MAX_JOBS kept: the oldest ended jobs go first, a working one never; long-expired ones go too."""
    now = time.time()
    for handle, job in list(_JOBS.items()):
        if job.state() != WORKING and now > job.expires + JOB_TTL_S:
            del _JOBS[handle]
    for handle, job in list(_JOBS.items()):
        if len(_JOBS) < MAX_JOBS:
            break
        if job.state() != WORKING:
            del _JOBS[handle]


async def start_job(services: AgentJobs, context: ToolContext, name: str, label: str, task: str) -> ToolResult:
    """ask_agent background=true: the run starts in the background of the chat; the answer is its job handle."""
    from engine.agents.delegation.background import controller
    from engine.agents.runs.agent_runs import short_task
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    _prune()
    working = sum(1 for job in _JOBS.values() if job.state() == WORKING)
    if working >= MAX_WORKING:
        return ToolResult.failure(f"background runs working already: {working} (the most at once): wait for one "
                                  "(ask_agent_status) or stop one (ask_agent_stop)")
    job = AgentJob(name, label, context.conversation_id, context.user_id)

    async def work(run_context: ToolContext) -> Any:
        # detached() made the run's own context (nothing streamed, every dialog refused); its refusals listed here
        run_context.emit = refusing_emit(services, run_context.emit, job.refused)
        outcome = await run_specialist_outcome(name, f"{MCP_NOTE}\n\n{task}", run_context)
        job.ended_with(*answer_of(name, label, outcome, job.refused), list(outcome.files or []))
        return outcome

    _, job.entry = await controller(services).start(name, task, context, work=work,
                                                    label=f"MCP {name}: {short_task(task)}")
    job.entry.notify_on_exit = False         # read through the handle: never a wake of the chat's model
    _JOBS[job.handle] = job
    structured = {"agent": name, "status": "started", "report": "", "files": [], "refused": [],
                  "task_state": WORKING, "job": job.handle, "issued_at": _iso(job.issued),
                  "expires_at": _iso(job.expires), "ttl_s": JOB_TTL_S, "progress": job.progress(WORKING)}
    return ToolResult(f"[{label}] started in the background. Job handle: {job.handle} (valid "
                      f"{JOB_TTL_S // 3600} h): ask_agent_status gives where it is and its result, ask_agent_stop "
                      "stops it.", structured=structured)


def _job(arguments: dict, context: ToolContext) -> tuple[AgentJob | None, ToolResult | None]:
    handle = str(arguments.get("handle") or "").strip()
    job = _JOBS.get(handle)
    if job is None or job.user_id != context.user_id:
        return None, ToolResult.failure(f"unknown job handle {handle[:16]!r}: no background ask_agent run has it")
    if time.time() > job.expires:
        return None, ToolResult.failure("the job handle has expired: ask the agent again")
    return job, None


def status_result(job: AgentJob) -> ToolResult:
    """The status row; once the run ended, its text and files as ask_agent would have answered them."""
    row = job.row()
    text = job.output if job.ok is not None else f"[{job.label}] {row['progress']} (task_state: {row['task_state']})"
    return ToolResult(text, files=list(job.files), structured=row)


async def job_status(arguments: dict, context: ToolContext) -> ToolResult:
    job, refusal = _job(arguments, context)
    return refusal or status_result(job)


async def job_stop(services: Scheduling, arguments: dict, context: ToolContext) -> ToolResult:
    """ask_agent_stop: a working run is stopped (its task cancelled: nothing more runs); an ended one is answered."""
    job, refusal = _job(arguments, context)
    if refusal:
        return refusal
    if job.state() == WORKING and job.entry is not None:
        await services.background_tasks.stop(job.conversation_id, job.entry.id)
    return status_result(job)


async def call(services: AgentJobs, conversation: dict, context: ToolContext, tool: Tool, arguments: dict,
               computer_access: bool) -> ToolResult:
    """One call of ask_agent or of a companion (engine/integrations/mcp_server.py _run_call)."""
    if tool.name == STATUS_TOOL:
        return await job_status(arguments, context)
    if tool.name == STOP_TOOL:
        return await job_stop(services, arguments, context)
    if isinstance(tool, AskAgentTool):
        return await ask(services, conversation, context, tool, arguments, computer_access)
    return ToolResult.failure(f"Unknown tool: {tool.name}", ERROR_PROTOCOL)
