"""
Delegation tool: the orchestrator hands a task to a specialist agent.

The specialist works with its own agentic loop (ephemeral transcript),
its own model (if configured) and a restricted set of tools.
The user sees its tool calls and the files it produces in the chat;
the orchestrator gets the final report back.
"""

from __future__ import annotations

import asyncio
import logging
import sys

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

ISOLATED_PROPERTY = {
    "type": "boolean",
    "description": "Isolated project copy; returns the diff",
}


def isolation_refusal(context: ToolContext) -> str:
    """Why isolated work cannot start in this context ("" = it can)."""
    if context.restricted or not context.computer_access:
        return "ERROR: isolated work needs access to the computer"
    if context.project_root is None:
        return "ERROR: isolated work needs an open project (open_project)"
    if context.agent_label:
        return "ERROR: only the main agent can start isolated work"
    return ""


def kind_known(name: str, context: ToolContext) -> bool:
    """The agent name runs as it is (a specialist, a domain or a custom agent), as run_specialist_outcome resolves it;
    False: a near name, which runs the agent it means (review 2026-10-29: it was judged a non-writer)."""
    from engine.agents.specialists.specialist_runner import SPECIALISTS, _usable_domain_agents

    if name in SPECIALISTS or any(agent.name == name for agent in _usable_domain_agents(context)):
        return True
    from engine.agents.custom.turn import custom_specialist

    return custom_specialist(name, context) is not None


def plan_writers(tasks: list[dict], context: ToolContext) -> list[str]:
    """
    One writer at a time per working tree (delegate_parallel). The mode of every task: "isolated" (asked: worktree,
    diff returned), "in_place" (the open project, as delegate_task), "forced_isolated" (a further editor: worktree) or
    "serial" (in place, but never at the same time as another serial writer).
    Which agents write is their tools' own declaration (engine/agents/delegation/writers.py): the FIRST writer not
    marked isolated works in the project; a further one that EDITS the project's files runs isolated when isolation is
    possible here; any other further writer (it writes files by running code, commands or write_file, or isolation is
    not possible: no open project, a sub-agent, no computer access) takes turns with the first one instead of running
    alongside it. Explorers and agents that never write are never touched.
    """
    from engine.agents.delegation.writers import agent_write_kind
    from engine.tools.framework.base import PROJECT_EDITS

    modes, first_writer = [], None
    can_isolate = not isolation_refusal(context)
    for spec in tasks:
        if spec.get("isolated") is True:
            modes.append("isolated")
            continue
        name = str(spec.get("agent"))
        if not kind_known(name, context):          # a near name runs the real agent: judged as that agent
            from engine.agents.specialists.specialist_runner import near_agent

            name = near_agent(name, context) or name
        kind = agent_write_kind(name, context)
        if not kind:
            modes.append("in_place")
        elif first_writer is None:
            first_writer = len(modes)
            modes.append("in_place" if can_isolate else "serial")
        else:
            modes.append("forced_isolated" if can_isolate and kind == PROJECT_EDITS else "serial")
    if "serial" in modes and first_writer is not None:
        modes[first_writer] = "serial"           # the first writer takes its turn too
    return modes


async def run_isolated_specialist(agent: str, task: str, context: ToolContext) -> tuple[str, dict | None]:
    """
    Specialist in an isolated worktree (see agents/arena_runner.py): the project is not touched, the changes
    come back as a diff with an Arena card to apply them (with a restore point) or discard them.
    Returns (text for the model, card or None).
    """
    from engine.agents.specialists.arena_runner import describe_attempt, run_isolated_delegation
    from engine.coding.strategies.arena import STATUS_READY, arena_card

    refusal = isolation_refusal(context)
    if refusal:
        return refusal, None
    record = await run_isolated_delegation(context, agent, task)
    attempt = record.attempts[0]
    services: SettingsView = context.services
    limit = services.settings.agent.max_tool_output_chars
    text = (f"Report of the {agent} agent (isolated copy: NOTHING applied to the project yet):\n"
            f"{attempt.report or attempt.error or '(no report)'}\n\n{describe_attempt(attempt, limit // 2)}")
    if record.status != STATUS_READY:
        return text + "\n\nNo file was changed.", None
    from engine.agents.delegation.run_merge import merge_hint

    hint = await asyncio.to_thread(merge_hint, context.services, context.conversation_id, context.project_root)
    return (text + f"\n\nThe user can apply or discard these changes from the card in the chat; if the user asks, "
            f"arena(action='apply', arena_id='{record.id}', attempt=1) applies them.{hint}"), arena_card(record)


# The `agent` argument: ONE fixed schema for every turn of every chat (prompt cache: the tool definitions sit at the
# start of the prompt). The agents a turn may use beyond the built-in specialists (domain agents and custom agents
# offered on demand, custom agents always listed) are named in the prompt / turn note, never in a per-turn enum; the
# runner checks the name (an unknown agent gets the list of the available ones). The text says the value is an
# agent's exact NAME and where the other names are (the turn note's "Agents available for this request" section,
# engine/domains/framework/on_demand.py): small models rarely called the tool when the domain agents' names appeared
# only there. Static text, byte-identical in every turn; delegate_parallel shares it
AGENT_PROPERTY = {
    "type": "string",
    "description": "Agent: coder, researcher, documents, media, computer, email, or one under \"Agents available\"",
}

# Background runs (engine/agents/delegation/background.py): the tool answers at once, the report comes later
BACKGROUND_PROPERTY = {"type": "boolean", "description": "Background; reported when done"}

# Forks (engine/agents/delegation/fork.py): the sub-agent starts from the main agent's own conversation (the agent
# argument is then ignored). Both texts are kept this short on purpose: every token of this schema is in every turn
FORK_PROPERTY = {"type": "boolean", "description": "Inherit your conversation"}

CONTINUE_PROPERTY = {
    "type": "string",
    "description": "Run id of an earlier run of this chat (from its outcome header) to continue, the task as follow-up",
}
# agent.delegation_resume off: `continue` is offered only while a run of the chat works (delegation/inbox.py), and
# reaches only such a run. Short on purpose: it is in every turn of a chat with a run at work
LIVE_RUN_PROPERTY = {"type": "string", "description": "Id of a run still working: the task is sent to it"}


def render_outcome(outcome, context: ToolContext) -> str:
    """The text the main agent reads for one delegation: outcome header + report, or the report alone when off."""
    from engine.agents.delegation.options import acceptance_enabled, resume_enabled

    services: SettingsView = context.services
    settings = services.settings
    if not acceptance_enabled(settings):
        return f"Report of the {outcome.agent} agent:\n{outcome.report}"
    resumable = resume_enabled(settings) and not context.delegation_depth and bool(outcome.run_id)
    return outcome.text_for_model(resumable)


def forward_question(result: ToolResult, outcome, context: ToolContext) -> ToolResult:
    """
    A run that ended WAITING (it asked the user a question): the main turn ends right here on that question, with its
    clickable options, instead of letting the main model write an answer the run never gave. The main agent's own
    delegations are remembered for the chat's next turn, whose message continues the same run (delegation/waiting.py).
    Any other outcome: the result unchanged.
    """
    from engine.agents.delegation.outcome import QUESTION

    if getattr(outcome, "status", "") != QUESTION or not getattr(outcome, "question", ""):
        return result
    result.end_turn = True
    result.end_text = outcome.question
    result.choices = list(outcome.choices) or None
    result.choice_previews = list(outcome.choice_previews) if outcome.choice_previews and outcome.choices else None
    result.choice_questions = list(getattr(outcome, "choice_questions", None) or []) or None
    turn = getattr(context, "delegation", None)
    if turn is not None and not getattr(context, "delegation_depth", 0) and getattr(context, "interactive", False):
        from engine.agents.delegation import waiting

        run = turn.waiting_run(outcome.run_id)
        if run is not None:
            waiting.remember(context.conversation_id, run, outcome.question, outcome.choices)
    return result


def outcome_result(outcome, context: ToolContext, prefix: str = "") -> ToolResult:
    """The ToolResult of one delegate_task run: the outcome text, its files, a question to the user forwarded."""
    services: SettingsView = context.services
    limit = services.settings.agent.max_tool_output_chars
    result = ToolResult(truncate(prefix + render_outcome(outcome, context), limit), files=outcome.files)
    return forward_question(result, outcome, context)


async def answer_waiting_run(run, answer: str, context: ToolContext, question: str = "") -> ToolResult:
    """The user's answer to the question a run asked in the previous turn: the same run continues with it."""
    from engine.agents.delegation.waiting import ANSWER_NOTE
    from engine.agents.specialists.specialist_runner import continue_specialist

    outcome = await continue_specialist(run, answer, context, note=ANSWER_NOTE.format(question=question, answer=answer),
                                        steps=run.max_steps or None)
    return outcome_result(outcome, context)


def with_resume(tool: Tool, prop: dict | None = None) -> Tool:
    """A copy of delegate_task with the `continue` parameter (agent.delegation_resume; prop: LIVE_RUN_PROPERTY for a
    chat with a run at work and resume off); other tools unchanged."""
    import copy

    if tool.name != "delegate_task":
        return tool
    clone = copy.copy(tool)
    schema = copy.deepcopy(tool.input_schema)
    schema.setdefault("properties", {})["continue"] = prop or CONTINUE_PROPERTY
    clone.input_schema = schema
    return clone


def names_domain_agent(agent: str) -> bool:
    """
    A domain agent is named: its own tools do the work, so fork=true is dropped (a fork has the main agent's tools
    only). Live 2026-11-14: a small model sent agent="football" with every flag true; the fork had no football tool and
    wrote a script with invented odds.
    """
    from engine.domains.framework import registry

    dropped = bool(agent) and registry.get(agent) is not None
    if dropped:
        logger.info("delegate_task: fork=true dropped, the domain agent %s runs with its own tools", agent)
    return dropped


async def start_fork(task: str, arguments: dict, context: ToolContext) -> ToolResult:
    """delegate_task(fork=true): a sub-agent on a snapshot of the main agent's conversation, now or in the background."""
    from engine.agents.delegation.fork import FORK_LABEL, fork_state, run_fork

    if arguments.get("isolated") is True:
        return ToolResult.failure("a fork works in the open project: drop isolated")
    state = fork_state(context, arguments)          # taken now: a background fork extends this very request
    if isinstance(state, str):
        return ToolResult.failure(state)
    if arguments.get("background") is True:
        return await start_background(FORK_LABEL, task, context, lambda own: run_fork(state, task, own))
    return outcome_result(await run_fork(state, task, context), context)


async def resumable_run(run_id: str, agent: str, context: ToolContext):
    """The run continue=<run_id> names: live in this turn, or restored from disk (run_records.py); a str says why
    not, with the chat's resumable runs."""
    from engine.agents.delegation import run_records

    services: SettingsView = context.services
    kept = context.delegation.kept_run(run_id)
    reason = ""
    if kept is None:
        record = run_records.load(services, context.conversation_id, run_id)
        if record is None:
            reason = "unknown or expired"
        else:
            kept = await run_records.restore(record, context)
            reason = "" if kept is not None else f"its model {record.model} is not available"
    if kept is not None and agent and kept.agent != agent:
        kept, reason = None, f"it is a run of {kept.agent}, not {agent}"
    if kept is not None:
        return kept
    runs = run_records.listing(run_records.resumable(services, context.conversation_id))
    return (f"run {run_id} cannot be continued ({reason}). Resumable runs of this chat: {runs}. Pass one of them as "
            "continue, or delegate without continue for a new run")


async def message_live_run(run_id: str, text: str, context: ToolContext) -> ToolResult | None:
    """delegate_task(continue=<run>) on a run that still works: the task goes to its inbox, read at its next step
    (delegation/inbox.py). None: no run of the chat works under that id (the follow-up path decides)."""
    if not runs_at_work(context.conversation_id):
        return None
    from engine.agents.delegation import inbox

    if inbox.find(context.conversation_id, run_id) is None:
        return None
    if getattr(context, "delegation_depth", 0):
        return ToolResult.failure("only the main agent can write to a run at work")
    sent = inbox.post(context.conversation_id, run_id, text, source=inbox.SOURCE_MAIN, user_id=context.user_id,
                      owner=False, restricted=bool(context.restricted))
    if sent.status == inbox.REFUSED:
        return ToolResult.failure(f"not sent to {run_id}: {sent.reason}")
    if sent.status != inbox.QUEUED:
        return None
    return ToolResult(f"Sent to {sent.run_id} ({sent.agent}), still at work: it reads it at its next step. Its "
                      "report reaches you when it finishes: do not wait for it.")


def runs_at_work(conversation_id: str) -> bool:
    """A sub-agent run of this chat is at work (delegation/inbox.py; never imported before the first one: False)."""
    inbox = sys.modules.get("engine.agents.delegation.inbox")
    return bool(inbox is not None and inbox.live_runs(conversation_id))


def ended_run(run_id: str, context: ToolContext) -> bool:
    """A run of this chat that ended (any other id with resume off is ignored, as before: a new run starts)."""
    if "engine.agents.delegation.inbox" not in sys.modules:
        return False
    from engine.agents.delegation import inbox
    return inbox.state_of(context.services, context.conversation_id, run_id)[0] in (inbox.FINISHED, inbox.WAITING)


async def start_background(agent: str, task: str, context: ToolContext, work=None, label: str = "") -> ToolResult:
    """delegate_task(background=true): the run starts as a background task of the chat; the turn goes on."""
    from engine.agents.delegation.background import STARTED, controller

    agents = controller(context.services)
    refusal = agents.refusal(agent, context)
    if refusal:
        return ToolResult.failure(refusal)
    if work is None and agent != "explorer" and not kind_known(agent, context):
        from engine.agents.specialists.specialist_runner import available_agents, near_agent

        if not near_agent(agent, context):           # told now, not in the report much later
            return ToolResult.failure(f"Unknown agent: {agent}. Available: {available_agents(context)}")
    run_id, _ = await agents.start(agent, task, context, work, label=label)
    from engine.agents.delegation import inbox
    live = inbox.find(context.conversation_id, run_id)
    return ToolResult(STARTED.format(run=run_id, agent=agent),          # its card: write to it from the chat
                      cards=[inbox.card(context.conversation_id, live, label or agent)] if live is not None else None)


def _parallel_text(outcome, context: ToolContext) -> str:
    """One report of delegate_parallel: the bare report as before, or the outcome header + report."""
    from engine.agents.delegation.options import acceptance_enabled

    services: SettingsView = context.services
    if not acceptance_enabled(services.settings):
        return outcome.report
    return render_outcome(outcome, context).replace(f"Report of the {outcome.agent} agent:\n", "", 1)


class DelegateTaskTool(Tool):
    name = "delegate_task"
    group = "agents"
    # A read-only / plan-mode turn keeps it: the sub-agent inherits plan_mode (specialist_runner.py) and can only
    # read; isolated work (a worktree) is refused there
    plan_safe = True
    input_schema = {
        "type": "object",
        "properties": {
            "agent": AGENT_PROPERTY,
            "task": {
                "type": "string",
                "description": "Self-contained task: goal, data, file paths, result format",
            },
            "isolated": ISOLATED_PROPERTY,
            "background": BACKGROUND_PROPERTY,
            "fork": FORK_PROPERTY,
        },
        "required": ["agent", "task"],
    }
    description = (
        "Hands a task to an agent that carries it out with its own tools and returns a report. Example: "
        'delegate_task({"agent": "mathematics", "task": "..."})'
    )

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        # Local import: avoids circular dependencies between agents and tools
        from engine.agents.delegation.helpers import helper_allowed, repeat_refusal
        from engine.agents.delegation.options import resume_enabled
        from engine.agents.specialists.specialist_runner import continue_specialist, run_specialist_outcome
        from engine.domains.framework.gate_moves import helper_refusal

        if getattr(context, "fork", False):           # no recursive forks, no delegation from a fork
            from engine.agents.delegation.fork import REFUSAL
            return ToolResult.failure(REFUSAL)
        agent = str(arguments.get("agent", "")).strip()
        task = str(arguments.get("task", "")).strip()
        if not task:
            return ToolResult.failure("empty task")
        if not helper_allowed(context, agent):
            return ToolResult.failure(f"{agent} is not one of the helper agents you may call")
        # a delegated run: itself, the depth, its helper budget; a chat turn: an agent that already came back incomplete
        refusal = helper_refusal(context, agent) or repeat_refusal(context, agent)
        if refusal:
            return ToolResult.failure(refusal)
        from engine.agents.strategy.selector.gate import extra_agent_refusal
        refusal = extra_agent_refusal(context, "delegation")  # LAB-2: measured not to pay its cost on this model
        if refusal and not str(arguments.get("continue") or "").strip():
            return ToolResult.failure(refusal)
        services: SettingsView = context.services
        settings = services.settings
        limit = settings.agent.max_tool_output_chars
        resume_id = str(arguments.get("continue") or "").strip()
        if resume_id and context.delegation is not None:
            sent = await message_live_run(resume_id, task, context)      # a run still at work: its inbox
            if sent is not None:
                return sent
            if not resume_enabled(settings) and ended_run(resume_id, context):
                return ToolResult.failure(f"run {resume_id} is not working any more (its report reaches you as a "
                                          "note): delegate without continue for a new run")
        if resume_id and context.delegation is not None and resume_enabled(settings):
            kept = await resumable_run(resume_id, agent, context)
            if isinstance(kept, str):
                return ToolResult.failure(kept)
            outcome = await continue_specialist(kept, task, context)
            return outcome_result(outcome, context)
        if arguments.get("fork") is True and not names_domain_agent(agent):
            return await start_fork(task, arguments, context)
        if arguments.get("background") is True:
            if arguments.get("isolated") is True:
                return ToolResult.failure("isolated work cannot run in the background: drop one of the two")
            return await start_background(agent, task, context)
        if arguments.get("isolated") is True:
            if context.plan_mode:
                return ToolResult.failure("isolated work is not available in a read-only / plan-mode turn: delegate "
                                          "without isolated (the agent can only read and explore)")
            text, card = await run_isolated_specialist(agent, task, context)
            return ToolResult(truncate(text, limit), ok=not text.startswith("ERROR"), cards=[card] if card else None)
        outcome = await run_specialist_outcome(agent, task, context, accept=True)
        return outcome_result(outcome, context)


class DelegateParallelTool(Tool):
    name = "delegate_parallel"
    group = "agents"
    input_schema = {
        "type": "object",
        "properties": {
            "tasks": {
                "type": "array",
                "description": "Independent tasks to run at the same time",
                "items": {
                    "type": "object",
                    "properties": {
                        "agent": AGENT_PROPERTY,
                        "task": {"type": "string", "description": "Self-contained task"},
                        "isolated": ISOLATED_PROPERTY,
                    },
                    "required": ["agent", "task"],
                },
            },
        },
        "required": ["tasks"],
    }
    description = (
        "Launches SEVERAL specialist agents IN PARALLEL on independent tasks (e.g. a researcher searching "
        "while a media agent makes images) and returns all the reports. Only for tasks that "
        "do not depend on each other's results; at most 4 tasks. isolated=true: a coder works in a copy of the open "
        "project and returns its diff to apply or discard."
    )

    MAX_PARALLEL_TASKS = 4

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        import asyncio

        if getattr(context, "fork", False):
            from engine.agents.delegation.fork import REFUSAL
            return ToolResult.failure(REFUSAL)
        from engine.agents.runs import agent_runs
        from engine.agents.delegation.outcome import QUESTION
        from engine.agents.specialists.specialist_runner import run_specialist_outcome

        tasks = [t for t in (arguments.get("tasks") or []) if isinstance(t, dict) and str(t.get("task", "")).strip()]
        if not tasks:
            return ToolResult.failure("no valid task")
        from engine.agents.strategy.selector.gate import extra_agent_refusal
        refusal = extra_agent_refusal(context, "delegation")  # LAB-2: measured not to pay its cost on this model
        if refusal:
            return ToolResult.failure(refusal)
        dropped = tasks[self.MAX_PARALLEL_TASKS:]
        tasks = tasks[: self.MAX_PARALLEL_TASKS]
        await context.status(msg("Launching {count} agents in parallel: {agents}", count=len(tasks),
                                 agents=", ".join(t.get("agent", "?") for t in tasks)))

        modes = plan_writers(tasks, context)           # one writer per working tree
        if "forced_isolated" in modes:
            await context.status(msg("Several agents would edit the project at once: the others work in an isolated copy"))
        writer_lock = asyncio.Lock()                    # "serial" writers: one at a time in the same folder

        from engine.agents.delegation.helpers import helper_allowed, repeat_refusal
        from engine.domains.framework.gate_moves import helper_refusal

        async def run_one(spec: dict, mode: str) -> tuple[str, list, dict | None, object]:
            agent, task = str(spec.get("agent")), str(spec["task"])
            if not helper_allowed(context, agent):
                return f"ERROR: {agent} is not one of the helper agents you may call", [], None, None
            refusal = helper_refusal(context, agent) or repeat_refusal(context, agent)
            if refusal:
                return f"ERROR: {refusal}", [], None, None
            if mode in ("isolated", "forced_isolated"):   # in a worktree: the diff comes back with an Arena card
                text, card = await run_isolated_specialist(agent, task, context)
                if mode == "forced_isolated":
                    text = "(Run in an isolated copy: another agent of this call was editing the project.)\n" + text
                return text, [], card, None
            if mode == "serial":
                # Listed as queued while it waits for the writer before it (the run inside reuses the entry)
                with agent_runs.track(agent, "specialist", task, agent_runs.QUEUED):
                    async with writer_lock:
                        outcome = await run_specialist_outcome(agent, task, context, accept=True)
                return _parallel_text(outcome, context), outcome.files, None, outcome
            outcome = await run_specialist_outcome(agent, task, context, accept=True)
            return _parallel_text(outcome, context), outcome.files, None, outcome

        outcomes = await asyncio.gather(*(run_one(t, m) for t, m in zip(tasks, modes)), return_exceptions=True)
        reports, files, cards = [], [], []
        asking = None                                   # the first run that asked the user: the turn ends on it
        for index, (spec, outcome) in enumerate(zip(tasks, outcomes), 1):
            if isinstance(outcome, BaseException):
                reports.append(f"### {index}. {spec.get('agent')}: ERROR {type(outcome).__name__}: {outcome}")
                continue
            report, produced, card, run = outcome
            reports.append(f"### {index}. {spec.get('agent')}\n{report}")
            files += produced
            if card:
                cards.append(card)
            if asking is None and getattr(run, "status", "") == QUESTION and getattr(run, "question", ""):
                asking = run
        if dropped:                                     # the model must know they never ran
            reports.append(f"NOT RUN: {len(dropped)} more task(s) beyond the limit of {self.MAX_PARALLEL_TASKS} per call ("
                           + ", ".join(str(t.get("agent") or "?") for t in dropped) + "): delegate them in another call.")
        output = "\n\n".join(reports)
        services: SettingsView = context.services
        result = ToolResult(truncate(output, services.settings.agent.max_tool_output_chars * 2), files=files,
                            cards=cards or None)
        return forward_question(result, asking, context)
