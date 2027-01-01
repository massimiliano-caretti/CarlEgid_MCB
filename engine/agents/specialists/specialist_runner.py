"""
Execution of a specialist agent (called by delegate_task).

The explorer behind the explore tool (engine/tools/orchestration/explore.py; no longer a specialist offered to
delegate_task since D49, but still run by name for the team mode and the forked skills) runs differently:
fresh context, read-only tools only, the resident model, its own read tracker (its reads never count as
"read before edit" for the main agent) and a compact, capped conclusion instead of a free report.

Every run is listed among the running sub-agents of the turn while it works (agents/agent_runs.py, the
"● 2 agents running" line under the input box).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.runs import agent_runs
from engine.agents.loop import chat_budget
from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
from engine.agents.delegation import accept_run
from engine.agents.delegation.accept_run import report_check_of as _report_check
from engine.agents.delegation.acceptance import RETRY_MIN_STEPS, computing_tools, deterministic_problems
from engine.agents.delegation.brief import build_brief
from engine.agents.delegation.budget import configured_steps, step_budget
from engine.agents.delegation.budget import turn_effort as _turn_effort
from engine.agents.delegation.helpers import budget_refusal, charge, remaining_steps
from engine.agents.delegation.model_policy import choose_run_model
from engine.agents.delegation.packs import with_packs
from engine.agents.delegation.skills import with_skill
from engine.agents.delegation.options import acceptance_enabled, resume_enabled
from engine.agents.delegation.outcome import ERROR, FINISHED, NO_MODEL, QUESTION, SpecialistOutcome
from engine.agents.delegation.outcome import from_loop as outcome_from_loop
from engine.agents.delegation import inbox, run_records, unattended
from engine.agents.delegation.authority import inherit
from engine.agents.delegation.progress import ProgressFile
from engine.agents.delegation.turn import KeptRun
from engine.agents.prompts.prompts import PromptParts, build_specialist_prompt, shared_working_memory, specialist_dynamic_note
from engine.agents.specialists import coder_context
from engine.agents.specialists.explorer_conclusion import EXPLORER_MAX_TOKENS, compact_conclusion
from engine.agents.specialists.specialists import EXPLORER, EXPLORER_TOOLS, SPECIALISTS
from engine.agents.runs.transcripts import EphemeralTranscript
from engine.core.i18n import msg
from engine.llm.catalogue.model_registry import runs_locally
from engine.core.service_views import ChatActivity, ModelAccess, SettingsView, TurnServices
from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

SPECIALIST_MAX_STEPS = 20
EXPLORER_LABEL = "explorer"
# Step budget of the explorer per thoroughness (each step is one model call)
EXPLORER_STEPS = {"quick": 6, "medium": 12, "thorough": 20}
EXPLORER_OPTIONS = {"temperature": 0.2}
EXPLORER_FINAL_REQUEST = (
    "[Your exploration budget is over] Write your FINAL answer NOW from what you have already read, without "
    "calling tools, in the required sections (## Answer, ## References, ## Snippets, ## Open questions). Put "
    "what you could not verify under Open questions."
)


@dataclass
class IsolatedRun:
    """Overrides for a specialist working in an isolated copy of the project (Arena, isolated delegation)."""
    project_root: Path                    # the worktree: root of paths, searches and tests
    services: Any                         # view of the services without restore points (see agents/arena_runner.py)
    label: str                            # e.g. "coder #2": shown next to its tool calls
    excluded_tools: frozenset[str] = frozenset()
    options: dict = field(default_factory=dict)    # sampling of this attempt (merged over the coding options)
    max_steps: int | None = None
    kind: str = "isolated"                # kind shown in the list of the running sub-agents (e.g. "team")


def specialist_tuning(agent: str, settings, custom=None) -> tuple[str, bool | None]:
    """
    (effort, think) of a sub-agent run: agent.specialists.<name>.effort / .think (the owner's settings) win over the
    `effort` / `think` keys of a custom agent's file. ("", None) when neither is set: the run is exactly as before
    (the ToolContext's default effort, think off).
    """
    from engine.agents.custom.definition import clean_effort, clean_think

    configured = ((getattr(getattr(settings, "agent", None), "specialists", None) or {}).get(agent) or {})
    effort = clean_effort(configured.get("effort")) or ""
    think = clean_think(configured.get("think")) if configured.get("think") is not None else None
    if custom is not None:
        effort = effort or getattr(custom, "effort", "") or ""
        think = think if think is not None else getattr(custom, "think", None)
    return effort, think


async def choose_specialist_model(agent: str, context: ToolContext):
    """Model configured for the specialist if it exists and supports tools, otherwise the one of the chat."""
    services: ModelAccess = context.services
    configured = (services.settings.agent.specialists.get(agent) or {}).get("model") or ""
    if configured:
        model = await services.models.get(configured)
        if model and runs_locally(model) and model.has_tools:
            return model
    return await services.models.get(context.model_name)


async def run_specialist(agent: str, task: str, context: ToolContext,
                         isolation: IsolatedRun | None = None) -> tuple[str, list[Path]]:
    """Runs the specialist and returns (report, produced files). isolation: work in a worktree instead of the project."""
    outcome = await run_specialist_outcome(agent, task, context, isolation)
    return outcome.report, outcome.files


def _max_steps(agent: str, context: ToolContext, services: ModelAccess, model: Any, domain: Any,
               isolation: IsolatedRun | None) -> int:
    """Step budget of a run (engine/agents/delegation/budget.py; the coder keeps agent.coding_max_steps)."""
    settings = services.settings.agent
    if agent == "coder":
        steps = settings.coding_max_steps
    else:
        steps = step_budget(_turn_effort(context), agent_minimum=domain.agent.max_steps if domain is not None else 0,
                            configured=configured_steps(services.settings, agent),
                            context_tokens=services.context_builder.context_window(model))
    if isolation:
        steps = isolation.max_steps or steps
    remaining = remaining_steps(getattr(context, "delegation_loop", None))      # a helper: the caller's budget
    return min(steps, remaining) if remaining is not None else steps


def _usable_domain_agents(context: ToolContext) -> list:
    """The domain agents of this context, from their manifests (names, labels, triggers: no agent.py imported)."""
    from engine.domains.framework.registry import active_manifests
    services: SettingsView = context.services
    return active_manifests(services.settings, bool(context.restricted), getattr(context, "user_id", None))


def near_agent(name: str, context: ToolContext) -> str | None:
    """The one built-in or domain agent a near name means (engine/domains/framework/agent_names.py), or None."""
    from engine.domains.framework import agent_names

    agents = [(spec, {spec}) for spec in SPECIALISTS]
    agents += [(agent.name, agent_names.vocabulary(agent.name, agent.label, agent.triggers))
               for agent in _usable_domain_agents(context)]
    return agent_names.closest(name, agents)


def available_agents(context: ToolContext) -> str:
    """The names delegate_task accepts in this turn: the built-in specialists its profile equips, then the domain
    agents."""
    from engine.agents.specialists.specialists import usable

    registry = getattr(getattr(context, "services", None), "tools", None)
    return ", ".join([*(name for name, spec in SPECIALISTS.items() if usable(spec, registry)),
                      *(agent.name for agent in _usable_domain_agents(context))])


async def run_specialist_outcome(agent: str, task: str, context: ToolContext, isolation: IsolatedRun | None = None,
                                 accept: bool = False) -> SpecialistOutcome:
    """
    Runs the specialist and returns its structured outcome (engine/agents/delegation/outcome.py). accept: the
    delegation tools ask for the acceptance check and its one retry (engine/agents/delegation/acceptance.py).
    """
    started = time.monotonic()
    spent = budget_refusal(context, agent)       # a helper whose caller's step budget is spent: not one step more
    if spent:
        return SpecialistOutcome(agent, f"ERROR: {spent}", status=ERROR)
    from engine.security.auth.quotas import turn_refusal
    if over := turn_refusal(context.services, context.user_id, entry="agent"):      # PC-4.4: the daily quota
        return SpecialistOutcome(agent, f"ERROR: {over}", status=ERROR)
    if agent == EXPLORER_LABEL:                 # read-only, isolated read tracker, capped conclusion
        if isolation is not None:
            context = _context_with_root(context, isolation.project_root)
        result = await run_explorer(task, context)
        explored = SpecialistOutcome(agent, result.conclusion, steps=result.steps, model=result.model,
                                     seconds=time.monotonic() - started, kind=EXPLORER_LABEL,
                                     status=ERROR if result.error else FINISHED)
        _telemetry(context.services, context.user_id, explored)
        return explored
    spec = SPECIALISTS.get(agent)
    custom = None
    domain = None
    if not spec:
        # A built-in domain agent (engine/domains/framework): its own tools, playbook and model; delegation only to the
        # helpers it declares (engine/agents/delegation/helpers.py)
        from engine.domains.framework.registry import domain_run, probe_dependencies
        services: SettingsView = context.services
        await probe_dependencies(agent, services.settings)     # off the event loop (subprocess probes)
        domain = domain_run(agent, context)
        if domain is not None:
            spec = domain.spec
    if not spec:
        # A custom agent (agent.custom_agents_delegate): same machinery, its allowlist, no nested delegation
        from engine.agents.custom.turn import custom_specialist
        found = custom_specialist(agent, context)
        if found is None:
            # A near name ("bioinformatician", "bioinformatico" -> bioinformatics): the one agent it means runs
            meant = near_agent(agent, context)
            if meant and meant != agent:
                logger.info("delegate_task: agent %r read as %r", agent, meant)
                return await run_specialist_outcome(meant, task, context, isolation, accept)
            return SpecialistOutcome(agent, f"Unknown agent: {agent}. Available: {available_agents(context)}",
                                     status=ERROR)
        spec, custom = found

    services = isolation.services if isolation else context.services
    from engine.agents.specialists.specialists import unequipped
    profile = getattr(getattr(services.settings, "features", None), "profile", "")      # no tools in this profile
    if refused := unequipped(agent, services.tools, profile, lambda: available_agents(context)):
        return SpecialistOutcome(agent, refused, status=ERROR)
    # Preferred or required model (engine/agents/delegation/model_policy.py, agent.specialists.<name>.model_required)
    choice = await choose_run_model(agent, context, effort=_turn_effort(context), domain=domain, custom=custom)
    if choice.refused:
        _record(context, "delegation_model", choice.refused, agent=agent)
        return SpecialistOutcome(agent, choice.refused, status=NO_MODEL)
    model, avoided = choice.model, choice.avoided
    if not model or not model.has_tools:
        return SpecialistOutcome(agent, "No model with tool support is available for this specialist.", status=NO_MODEL)

    tools = services.tools.select(list(spec.tool_names), computer_access=context.computer_access,
                                  exclude=set(isolation.excluded_tools) if isolation else None)
    if custom is not None:
        from engine.agents.custom.turn import filter_tools
        tools = filter_tools(tools, custom)
    if domain is not None:                                 # the tools that exist only in this agent's runs
        own = {tool.name for tool in domain.extra_tools}
        tools = [tool for tool in tools if tool.name not in own] + domain.extra_tools
    from engine.integrations.mcp_remote_tool import agent_mcp_tools      # connectors given to this agent (agents:)
    tools = tools + [tool for tool in agent_mcp_tools(services.tools, agent, context.computer_access) if tool not in tools]
    from engine.agents.delegation.turn import image_refs
    viewer = services.tools.get("analyze_image") if custom is None else None
    if viewer is not None and image_refs(getattr(context, "delegation", None)) and viewer not in tools:
        tools = tools + [viewer]                          # the person's pictures are in the brief: the agent can read them
    read_only_run = bool(getattr(context, "read_only_agent", False)) or bool(custom is not None and custom.read_only)
    if read_only_run:                    # asked from outside (MCP ask_agent), or permissionMode plan: nothing that changes
        tools = [tool for tool in tools if tool.read_only]
    tools, ask_removed = unattended.without_ask(tools, context)     # nobody can answer: no question that stops it
    label = isolation.label if isolation else agent
    prefix = _stable_prefix(services.settings)             # RT-7 agent.stable_agent_prefix (None = off, as before)
    if prefix is not None:                                 # the tools in the order of its previous run in the chat
        tools = prefix.stable_tools(context.conversation_id, label, model.name, tools)
    sub_context = ToolContext(
        conversation_id=context.conversation_id, model_name=model.name, services=services,
        emit=context.emit, computer_access=context.computer_access, agent_label=label,
        user_updates=context.user_updates, user_id=context.user_id, restricted=context.restricted,
        project_root=isolation.project_root if isolation else context.project_root,
        plan_mode=context.plan_mode,                       # a sub-agent never escapes the plan mode
        extra_roots=() if isolation else tuple(getattr(context, "extra_roots", None) or ()),   # /add-dir folders
    )
    if domain is not None:
        # The user of an interactive turn can answer a domain agent's questions (the OK to an online service)
        sub_context.interactive = bool(getattr(context, "interactive", False))
        sub_context.language = getattr(context, "language", "")
        sub_context.delegation_helpers = domain.helpers
    if read_only_run:                                      # the loop also refuses any other call (a hidden tool)
        sub_context.plan_mode = True
        sub_context.read_only_request = True
    sub_context.delegation = getattr(context, "delegation", None)
    sub_context.delegation_depth = int(getattr(context, "delegation_depth", 0) or 0) + 1
    inherit(context, sub_context)                          # never broader: allowed-tools, perimeter, unattended
    effort, think = specialist_tuning(agent, services.settings, custom if custom is not None else domain)
    if effort:
        sub_context.effort = effort                        # absent: the ToolContext default, as before
    if avoided:                                            # no model swap on one GPU (agent.delegation_model_residency)
        await context.status(msg("Agent {agent}: {wanted} would replace the loaded model, {model} runs it instead",
                                 agent=agent, wanted=avoided, model=model.name))
        _record(context, "delegation_model", f"{avoided} not loaded for {agent}: {model.name} instead", agent=agent,
                wanted=avoided, model=model.name)
    if choice.notice:                                      # a required model: swap accepted, or its fallback
        await context.status(choice.notice)
        _record(context, "delegation_model", choice.notice, agent=agent, model=model.name)
    await context.status(msg("Agent {agent} at work with {model}", agent=agent, model=model.name))
    # The install line names install_package only to a specialist that has it among its tools
    system_prompt = build_specialist_prompt(spec.role_prompt, sub_context.workspace,
                                            installs=any(tool.name == "install_package" for tool in tools),
                                            domain=domain is not None)
    ranked = ""                                            # RT-7: the coder's task-ranked repo map, in the note
    if agent == coder_context.CODER and prefix is not None:
        system_prompt, ranked = await coder_context.extend_parts(system_prompt, task, model, tools, sub_context,
                                                                 services)
    elif agent == coder_context.CODER:                     # coding method, project notes, repo map (coder_context.py)
        system_prompt = await coder_context.extend(system_prompt, task, model, tools, sub_context, services)

    async def build_prompt() -> PromptParts:
        # The main agent's working memory, capped to a share of this sub-agent's window
        shared = shared_working_memory(services.working_memory.active(context.conversation_id), window)
        note = specialist_dynamic_note(shared)
        return PromptParts(system_prompt, prefix.with_ranked_map(note, ranked) if prefix is not None else note)

    window = services.context_builder.context_window(model)
    first_message = build_brief(task, getattr(context, "delegation", None), services.settings, window)
    first_message = with_packs(first_message, agent, task, context, services, window)   # the main turn's procedures
    first_message = await with_skill(first_message, agent, task, context, services, window, custom is not None,
                                     isolation.kind if isolation else "")
    first_message = unattended.with_assume_line(first_message, ask_removed)
    transcript = EphemeralTranscript(first_message, window)
    seen_updates = len(context.user_updates()) if context.user_updates else 0

    progress = ProgressFile.for_run(getattr(getattr(services.settings, "paths", None), "workspace_dir", None),
                                    context.conversation_id, agent, task)

    async def receive_user_updates() -> bool:
        """Safe point of the specialist: saves its progress, reads the new messages of the user (not consumed)."""
        nonlocal seen_updates
        progress.update(loop)                              # an engine restart keeps what it did (delegation/progress.py)
        gate = getattr(context, "step_gate", None)         # a background run: the chat's turn first (one GPU)
        if gate is not None:
            await gate(loop._config.model.name)
        fresh = agent_runs.take_inbox()                    # sent to this agent from the agents map (AGM-1)
        if context.user_updates:
            updates = context.user_updates()
            fresh += updates[seen_updates:]
            seen_updates = len(updates)
        for text in fresh:
            transcript.add_user_note(text)
        return inbox.deliver(loop, transcript) or bool(fresh)    # from the chat, the main agent, a rule just set

    # The code specialist works with the method of the coding mode (analysis, progress check)
    coding = agent == "coder"
    settings = services.settings.agent
    max_steps = _max_steps(agent, context, services, model, domain, isolation)
    if custom is not None and custom.max_steps:
        max_steps = max(1, min(max_steps, custom.max_steps))     # an agent file's maxTurns only lowers it
    options = dict(settings.coding_options) if coding else {}
    if isolation:
        options.update(isolation.options)
    loop = AgentLoop(
        services,
        AgentConfig(model=model, tools=tools, think=bool(think), max_steps=max_steps, options=options,
                    stream_to_user=False, agent_label=label, coding=coding),
        transcript, sub_context, build_prompt,
        on_safe_point=receive_user_updates,
    )
    sub_context.delegation_loop = loop                     # its helpers charge their steps to this run
    from engine.domains.framework.gate_moves import open_run
    await open_run(loop, domain, task, sub_context)         # which helper the task belongs to (agent gate, per run)
    loop.forward_question = accept                         # the delegation tools show its question in the main turn
    kind = "custom" if custom is not None else "domain" if domain is not None else "specialist"
    turn = getattr(context, "delegation", None)
    run_id = getattr(context, "run_id_hint", "")           # a background run is named before it starts
    run_id = run_id or (turn.new_run_id(agent) if turn is not None and not isolation else "")
    computing = None
    if domain is not None:
        computing = computing_tools({tool.name for tool in domain.extra_tools}, set(spec.tool_names))
    try:
        with agent_runs.run(label, isolation.kind if isolation else kind, task, loop=loop, inbox=True) as listed, \
                inbox.opened(context, run_id, agent, loop, board_id=listed) as mailbox:   # messages while it works
            await inbox.show_card(context, mailbox)
            report = await loop.run()
            outcome = _outcome(agent, loop, report, started, run_id, kind, computing, model.name)
            if accept and acceptance_enabled(services.settings):
                check = _report_check(domain, transcript)
                outcome = await accept_run.accept(outcome, loop, task, context, started, computing, model.name,
                                                  domain is not None, check)
            outcome.last_call = chat_budget.turn_of(loop) is not None and not getattr(context, "delegation_depth", 0)
            outcome.report += mailbox.leftover_note()      # a message that came after its last step is not lost
    except Exception:
        progress.finish()                                  # a failed run is not an interrupted one (a cancel/stop keeps it)
        raise
    finally:                                               # a helper's steps count for its caller, failed runs included
        charge(getattr(context, "delegation_loop", None), loop.steps)
    progress.finish()                                      # ended normally: nothing to report after a restart
    agent_runs.settle(listed, outcome.report, waiting=outcome.status == QUESTION, run=run_id)   # the agents map
    _telemetry(services, context.user_id, outcome, getattr(loop, "prompt_tokens", 0), getattr(loop, "output_tokens", 0))
    if getattr(context, "delegation_depth", 0):
        outcome.helper_of = str(getattr(context, "agent_label", "") or "")
    if turn is not None and run_id:
        kept = KeptRun(run_id, agent, loop, produced=len(loop.produced_files), max_steps=max_steps, kind=kind)
        if resume_enabled(services.settings):
            turn.keep_run(kept)
            run_records.save(services, context.conversation_id, kept)    # a later turn may continue it
        if outcome.status == QUESTION:
            turn.hold_waiting(kept)                        # the user's answer may continue it (delegation/waiting.py)
        if accept:
            turn.record(outcome.to_dict())
    return outcome


def _telemetry(services: ChatActivity, user_id: str | None, outcome: SpecialistOutcome, prompt_tokens: int = 0,
               output_tokens: int = 0) -> None:
    """The run's row of the sub-agents' telemetry (usage_stats.record_agent_run); a failure never touches the run."""
    usage = getattr(services, "usage", None)
    if usage is None:
        return
    try:
        usage.record_agent_run(user_id, outcome, prompt_tokens, output_tokens)
    except Exception as exc:                               # noqa: BLE001 - telemetry, never the run
        logger.debug("Agent run telemetry not recorded: %s", exc)


def _stable_prefix(settings: Any):
    """engine/agents/specialists/agent_prefix.py when agent.stable_agent_prefix is on (else None: never imported)."""
    if not getattr(getattr(settings, "agent", None), "stable_agent_prefix", False):
        return None
    from engine.agents.specialists import agent_prefix
    return agent_prefix


def _record(context: ToolContext, kind: str, text: str, **data: Any) -> None:
    """A decision on the run page of the turn (when the turn has one)."""
    recorder = getattr(getattr(context, "delegation", None), "recorder", None)
    if recorder is not None:
        recorder.decision(kind, text, **data)


def _outcome(agent: str, loop: AgentLoop, report: str, started: float, run_id: str, kind: str,
             computing: set[str] | None, model: str) -> SpecialistOutcome:
    return outcome_from_loop(agent, loop, report, [Path(f["path"]) for f in loop.produced_files],
                             seconds=time.monotonic() - started, run_id=run_id, kind=kind, computing=computing,
                             model=model)


async def continue_specialist(run: KeptRun, follow_up: str, context: ToolContext, *, note: str = "",
                              steps: int | None = None) -> SpecialistOutcome:
    """
    A follow-up to a run on its own transcript: the main agent's, to a finished run of this turn
    (agent.delegation_resume), or the user's answer to the question a run asked in the previous turn (note + its own
    step budget, engine/agents/delegation/waiting.py).
    """
    started = time.monotonic()
    loop = run.loop
    _rebind(loop, context)
    before = loop.steps
    if steps is None:
        steps = max(RETRY_MIN_STEPS, step_budget(_turn_effort(context)) // 2)
    await context.status(msg("Agent {agent} continues its work", agent=run.agent))
    with agent_runs.run(run.agent, run.kind, follow_up, loop=loop, inbox=True) as listed, \
            inbox.opened(context, run.run_id, run.agent, loop, board_id=listed) as mailbox:
        report = await loop.continue_with(note or f"[Follow-up from the main agent] {follow_up}", steps)
        report += mailbox.leftover_note()
    files = [Path(f["path"]) for f in loop.produced_files[run.produced:]]
    run.produced = len(loop.produced_files)
    outcome = outcome_from_loop(run.agent, loop, report, files, seconds=time.monotonic() - started, run_id=run.run_id,
                                kind=run.kind, model=loop._config.model.name)
    outcome.max_steps = before + steps                     # loop.steps counts the whole run, this budget only the rest
    outcome.problems = deterministic_problems(outcome)
    outcome.accepted = not outcome.problems
    agent_runs.settle(listed, outcome.report, waiting=outcome.status == QUESTION, run=run.run_id)
    turn = getattr(context, "delegation", None)
    if turn is not None:
        services: SettingsView = context.services
        if resume_enabled(services.settings):
            turn.keep_run(run)                             # a run carried over from the previous turn joins this one
            run_records.save(services, context.conversation_id, run)
        if outcome.status == QUESTION:
            turn.hold_waiting(run)
        turn.record(outcome.to_dict())
    return outcome


def _rebind(loop: AgentLoop, context: ToolContext) -> None:
    """A run continued in a later turn streams to that turn and reads its user updates and delegation state."""
    sub_context = loop._ctx
    sub_context.emit = context.emit
    sub_context.user_updates = context.user_updates
    sub_context.delegation = getattr(context, "delegation", None)
    loop.forward_question = True


# --------------------------------------------------------------------------- #
# Explorer: context-isolated, read-only exploration with a capped conclusion
# --------------------------------------------------------------------------- #

class ExplorerServices:
    """
    View of the engine services for the explorer: everything is shared except the read tracker (its reads must
    NOT satisfy "read before edit" for the main agent, which must read the exact region itself) and the
    restore points (it never writes anyway).
    """

    checkpoints = None

    def __init__(self, base: TurnServices):
        from engine.coding.workspace.read_tracker import FileReadTracker

        self._base = base
        self.file_reads = FileReadTracker()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._base, name)


@dataclass
class ExploreResult:
    conclusion: str
    steps: int = 0
    model: str = ""
    error: str = ""


def _context_with_root(context: ToolContext, root: Path | None) -> ToolContext:
    clone = ToolContext(
        conversation_id=context.conversation_id, model_name=context.model_name, services=context.services,
        emit=context.emit, computer_access=context.computer_access, agent_label=context.agent_label,
        user_updates=context.user_updates, user_id=context.user_id, restricted=context.restricted,
        project_root=root, plan_mode=context.plan_mode,
    )
    clone.effort = getattr(context, "effort", "normal")
    return inherit(context, clone)


async def choose_explorer_model(context: ToolContext):
    """
    The resident model of the turn (no swap). A model configured for the explorer
    (agent.specialists.explorer.model) is used only when it fits next to the loaded one (engine/llm/residency/residency.py).
    """
    services: ModelAccess = context.services
    configured = (getattr(services.settings.agent, "specialists", {}) or {}).get(EXPLORER_LABEL, {}) or {}
    name = str(configured.get("model") or "")
    if name and name != context.model_name:
        residency = getattr(services, "residency", None)
        try:
            fits = residency is None or await residency.fits_alongside(name)
        except Exception:
            fits = False
        model = await services.models.get(name) if fits else None
        if model is not None and model.has_tools:
            return model
    return await services.models.get(context.model_name)


def explorer_task(question: str, scope: str = "", thoroughness: str = "medium", steps: int = 12,
                  project_root: Path | None = None) -> str:
    lines = [f"Question: {question.strip()}"]
    if project_root:          # v2 task 03: told only the chat folder, the explorer listed it until the step limit
        lines.append(f"Project root: {project_root} (the code is here; the working folder holds no project code).")
    if scope.strip():
        lines.append(f"Scope: look first in {scope.strip()} (relative to the project root); go outside only if needed.")
    depth = {"quick": "QUICK look: locate the answer with as few reads as possible.",
             "medium": "Normal depth: verify the main path of the code.",
             "thorough": "THOROUGH: follow all relevant usages and edge paths before answering."}.get(thoroughness, "")
    lines.append(f"{depth} You have at most {steps} steps.")
    return "\n".join(lines)


async def run_explorer(question: str, context: ToolContext, scope: str = "", thoroughness: str = "medium",
                       max_tokens: int = EXPLORER_MAX_TOKENS) -> ExploreResult:
    """
    Runs the read-only explorer with its own fresh context and step budget; returns only a compact conclusion.
    The main transcript never sees the explorer's tool results (ephemeral transcript).
    """
    thoroughness = thoroughness if thoroughness in EXPLORER_STEPS else "medium"
    model = await choose_explorer_model(context)
    if not model or not model.has_tools:
        return ExploreResult("No model with tool support is available for the explorer.", error="no model")
    services = ExplorerServices(context.services)
    tools = [tool for tool in services.tools.select(list(EXPLORER_TOOLS), computer_access=context.computer_access)
             if tool.read_only]
    sub_context = ToolContext(
        conversation_id=context.conversation_id, model_name=model.name, services=services,  # type: ignore[arg-type]
        emit=context.emit, computer_access=context.computer_access, agent_label=EXPLORER_LABEL,
        user_id=context.user_id, restricted=context.restricted, project_root=context.project_root,
        plan_mode=True,                                    # the loop itself refuses anything that is not read-only
    )
    sub_context.effort = getattr(context, "effort", "normal")
    inherit(context, sub_context)
    effort, think = specialist_tuning(EXPLORER_LABEL, services.settings)
    sub_context.effort = effort or sub_context.effort       # agent.specialists.explorer.effort (absent: the turn's)
    steps = EXPLORER_STEPS[thoroughness]
    await context.status(msg("Agent {agent} at work with {model}", agent=EXPLORER_LABEL, model=model.name))
    system_prompt = build_specialist_prompt(EXPLORER.role_prompt, context.workspace,
                                            installs=False)        # read-only: no install_package

    async def build_prompt() -> PromptParts:
        return PromptParts(system_prompt, specialist_dynamic_note(""))

    options = {**dict(getattr(services.settings.agent, "coding_options", {}) or {}), **EXPLORER_OPTIONS}
    task = explorer_task(question, scope, thoroughness, steps, context.project_root)
    from engine.coding.turn.project_knowledge import explorer_digest
    digest = explorer_digest(context.project_root)          # confirmed engineering knowledge: where to start looking
    if digest:
        task += f"\n\n{digest}"
    transcript = EphemeralTranscript(task, services.context_builder.context_window(model))
    gate = getattr(context, "step_gate", None)             # a background run: the chat's turn first (one GPU)

    async def gated() -> bool:
        if gate is not None:
            await gate(model.name)
        return inbox.deliver(loop, transcript)            # a message from the main conversation, at its next step

    loop = AgentLoop(services, AgentConfig(model=model, tools=tools, think=bool(think), max_steps=steps, options=options,
                                           stream_to_user=False, agent_label=EXPLORER_LABEL),
                     transcript, sub_context, build_prompt, on_safe_point=gated)
    with agent_runs.run(EXPLORER_LABEL, EXPLORER_LABEL, question, loop=loop, inbox=True) as listed, \
            inbox.opened(context, getattr(context, "run_id_hint", ""), EXPLORER_LABEL, loop, board_id=listed) as box:
        report = await loop.run()
        if loop.closed_by_system:                       # budget over: one last call writes the conclusion
            try:
                report = await loop.side_query(EXPLORER_FINAL_REQUEST, max_answer_tokens=max_tokens) or report
            except Exception as exc:                    # the partial notice is still better than nothing
                report = f"{report}\n(conclusion not written: {type(exc).__name__})"
        report += box.leftover_note()
    return ExploreResult(compact_conclusion(report, max_tokens), steps=loop.steps, model=model.name)
