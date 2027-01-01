"""
A workflow run as a background task of the chat, on the machinery of the background sub-agents (T21,
engine/agents/delegation/background.py):

  - registered in the chat's background tasks (kind "agent", label "workflow <name>", command = its run id, output =
    its run page <workspace>/<chat>/.subagents/runs/<run>.md); the start answers at once and the turn goes on; when
    the run ends the chat is told once, by a step note or by a wake of the idle chat (its report in one line);
  - every agent step is a sub-agent run with the chat's context, copied for a run that outlives the turn (detached):
    the chat's permission policy applies to every tool call, and a permission nobody can answer is refused at once
    (named in the report). A workflow never grants anything: it has no permission key of its own;
  - one GPU: every sub-agent takes a slot of agent.background_agents_max (shared with delegate_task background=true)
    and waits while a chat turn holds its model (wait_for_model); a fan-out is as wide as max_concurrency, the slots
    and the hardware allow: an Ollama with one slot per model (no OLLAMA_NUM_PARALLEL) runs them one after another;
  - stop: through the registry (the run is cancelled, saved as "stopped", nothing reported); resume: a failed or
    stopped run starts again from its last completed step, if its file did not change since (digest).
Only the main agent of the owner's chats starts workflows (never a sub-agent, a network user or a plan-mode turn).
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from engine.agents.delegation.background import SUMMARY_CHARS, controller, detached, wait_for_model
from engine.agents.runs.background_registry import KIND_AGENT, BackgroundTask
from engine.agents.workflows import state as run_state
from engine.agents.workflows.definition import Workflow, WorkflowError
from engine.agents.workflows.runner import AgentResult, WorkflowRunner
from engine.core.ids import new_id
from engine.core.service_views import BackgroundWork, Scheduling, ToolTurn

logger = logging.getLogger(__name__)

RUN_PREFIX = "workflow"
CHECK_TIMEOUT_S = 300
STARTED = ("Started workflow {name} as run {run} in the background ({steps} steps). You will be told when it "
           "finishes: continue with other work, do not wait for it or check on it.")


# --------------------------------------------------------------------------- #
# What may start
# --------------------------------------------------------------------------- #

def refusal(context: Any) -> str:
    """Why a workflow cannot start in this context ("" = it can)."""
    if getattr(context, "restricted", False) or not getattr(context, "computer_access", True):
        return "workflows run only in the owner's chats with access to the computer"
    if getattr(context, "delegation_depth", 0) or getattr(context, "agent_label", None):
        return "only the main agent can start a workflow"
    if getattr(context, "plan_mode", False):
        return "a workflow cannot start in a read-only / plan-mode turn"
    if getattr(context, "fork", False):
        return "a fork cannot start a workflow"
    return ""


def agents_of(workflow: Workflow) -> list[str]:
    names = []
    for step in workflow.steps:
        for item in (step, *step.children, step.body, step.until):
            if item is not None and item.agent and item.agent not in names:
                names.append(item.agent)
    if workflow.report.agent and workflow.report.agent not in names:
        names.append(workflow.report.agent)
    return names


def unknown_agents(workflow: Workflow, context: Any) -> list[str]:
    from engine.agents.specialists.specialist_runner import near_agent
    from engine.tools.orchestration.delegation import kind_known

    return [name for name in agents_of(workflow)
            if name != "explorer" and not kind_known(name, context) and not near_agent(name, context)]


def inputs_of(workflow: Workflow, given: dict | None) -> dict[str, Any]:
    """The run's input values; loose text (`_text`) fills the first required input not given."""
    given = {str(key): value for key, value in dict(given or {}).items()}
    loose = given.pop("_text", None)
    if loose is not None:
        empty = next((item.name for item in workflow.inputs if item.name not in given and item.required), None)
        empty = empty or next((item.name for item in workflow.inputs if item.name not in given), None)
        if empty is None:
            raise WorkflowError([f"the workflow {workflow.name} takes no free text: {loose}"])
        given[empty] = loose
    return workflow.input_values(given)


def one_line(text: str) -> str:
    """The report in one line, as a background sub-agent's summary."""
    text = " ".join(str(text or "").split())
    return text if len(text) <= SUMMARY_CHARS else text[:SUMMARY_CHARS - 3] + "..."


def _facts(context: Any) -> dict[str, Any]:
    root = getattr(context, "project_root", None)
    return {"model": getattr(context, "model_name", ""), "project_root": str(root) if root else "",
            "user_id": getattr(context, "user_id", None), "effort": getattr(context, "effort", "normal"),
            "language": getattr(context, "language", "")}


# --------------------------------------------------------------------------- #
# The work of the steps
# --------------------------------------------------------------------------- #

def hardware_width(services: BackgroundWork, model_name: str, requested: int) -> int:
    """How many sub-agents of a fan-out may work at once: max_concurrency, the background slots, the hardware."""
    limit = controller(services).limit()
    width = min(requested, limit) if requested else limit
    residency = getattr(services, "residency", None)
    if residency is not None and getattr(residency, "enabled", True) and model_name:
        try:
            if not residency.second_slot_available():
                width = 1                       # one Ollama slot per model: they queue
        except Exception as exc:
            logger.debug("Workflow fan-out: slots not known: %s", exc)
    return max(1, width)


def agent_work(context: Any, own: Any):
    """agent(agent, task) of the runner: one sub-agent run on a background slot, its outcome as an AgentResult."""
    from engine.agents.delegation.outcome import FINISHED, STATUS_TEXT
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    services: BackgroundWork = context.services

    async def run(agent: str, task: str) -> AgentResult:
        async with controller(services).slots():
            await wait_for_model(services, context.model_name)
            outcome = await run_specialist_outcome(agent, task, own, accept=True)
        ok = outcome.status == FINISHED
        return AgentResult(text=outcome.report or "", ok=ok, run_id=outcome.run_id, seconds=outcome.seconds,
                           error="" if ok else STATUS_TEXT.get(outcome.status, outcome.status),
                           steps=outcome.steps, tool_calls=outcome.tool_calls)

    return run


def command_work(context: Any):
    """command(command) of the runner: a screened command in the chat's sandbox (the recipes' checks)."""
    from engine.agents.recipes.runner import NOT_RUN, PASSED, check_context, run_command

    services: ToolTurn = context.services

    async def run(command: str):
        conversation = services.conversations.get_conversation(context.conversation_id) or {
            "id": context.conversation_id}
        if getattr(context, "project_root", None) is not None:
            conversation = {**conversation, "code_folder": str(context.project_root)}
        result = await run_command(command, check_context(services, conversation, context.user_id, False),
                                   CHECK_TIMEOUT_S)
        if result["status"] == NOT_RUN:
            return None
        return result["status"] == PASSED, (result["output"] or result["detail"] or "")[-600:]

    return run


def structure_work(context: Any):
    from engine.agents.chat.structured_output import structure_answer

    services: BackgroundWork = context.services

    async def run(text: str, schema: dict):
        async with controller(services).slots():
            await wait_for_model(services, context.model_name)
            result = await structure_answer(services.ollama, context.model_name, text, schema)
        return result["data"] if result.get("ok") else None

    return run


# --------------------------------------------------------------------------- #
# Start, stop, resume
# --------------------------------------------------------------------------- #

async def start(context: Any, workflow: Workflow, inputs: dict | None = None,
                resume: run_state.RunState | None = None, agent=None) -> tuple[str, BackgroundTask]:
    """Registers and starts the run; (run id, its background task). WorkflowError when it cannot start.
    agent: the runner's agent function (tests); the sub-agents of the chat otherwise."""
    problem = refusal(context)
    if problem:
        raise WorkflowError([problem])
    unknown = unknown_agents(workflow, context) if agent is None else []
    if unknown:
        from engine.agents.specialists.specialist_runner import available_agents
        raise WorkflowError([f"unknown agent {', '.join(unknown)} (available: {available_agents(context)})"])
    services: BackgroundWork = context.services
    turn = getattr(context, "delegation", None)
    if resume is not None:
        run_id, state = resume.run_id, resume
    else:
        values = inputs_of(workflow, inputs)
        run_id = turn.new_run_id(RUN_PREFIX) if turn is not None else f"{RUN_PREFIX}-{new_id()[:6]}"
        state = run_state.RunState(run_id, workflow.name, path=workflow.path, digest=workflow.digest,
                                   conversation_id=context.conversation_id, inputs=values, context=_facts(context))
    refused: list[str] = []
    own = detached(context, run_id, refused)
    runner = WorkflowRunner(workflow, state, agent=agent or agent_work(context, own), command=command_work(context),
                            structure=structure_work(context),
                            width=lambda requested: hardware_width(services, context.model_name, requested),
                            save=lambda current: run_state.save(services, current))
    page = run_state.page_path(services, context.conversation_id, run_id)
    holder: dict[str, BackgroundTask] = {}

    async def run() -> int:
        from engine.agents.runs import agent_runs

        agent_runs.install_background(context.conversation_id, context.user_id)   # outlives the turn: map only
        try:
            await runner.run()
        except asyncio.CancelledError:
            raise
        except Exception as exc:                 # the chat is told it failed, never the engine
            logger.warning("Workflow run %s failed: %s", run_id, exc)
            state.status, state.error = run_state.FAILED, f"{type(exc).__name__}: {exc}"
            run_state.save(services, state)
        text = state.report or state.error or "(no report)"
        if refused:
            text += " (permissions refused: " + ", ".join(sorted(set(refused))) + ")"
        holder["task"].summary = one_line(text)
        return 0 if state.status == run_state.DONE else 1

    job = asyncio.get_running_loop().create_task(run(), name=f"workflow-{run_id}")

    async def wait() -> int:
        return await job

    async def stop() -> bool:
        if job.done():
            return False
        job.cancel()
        return True

    entry = services.background_tasks.register(
        context.conversation_id, KIND_AGENT, f"workflow {workflow.name}", command=run_id,
        output_path=str(page) if page else "", user_id=context.user_id,
        restricted=bool(getattr(context, "restricted", False)), wait=wait, stop=stop)
    holder["task"] = entry
    recorder = getattr(turn, "recorder", None)
    if recorder is not None:
        recorder.decision("workflow", f"{run_id} ({workflow.name}) started in the background", run=run_id)
    return run_id, entry


def running_task(services: Scheduling, conversation_id: str, run_id: str) -> BackgroundTask | None:
    return next((task for task in services.background_tasks.tasks(conversation_id)
                 if task.kind == KIND_AGENT and task.command == run_id and task.running), None)


async def stop(services: Scheduling, conversation_id: str, run_id: str) -> bool:
    task = running_task(services, conversation_id, run_id)
    return bool(task is not None and await services.background_tasks.stop(conversation_id, task.id))


def resumable(services: Scheduling, conversation_id: str, run_id: str, workflow_name: str = "") -> run_state.RunState:
    """The failed or stopped run to resume ("last": the newest of that workflow); WorkflowError otherwise."""
    if run_id == "last":
        found = [run for run in run_state.runs_of(services, conversation_id)
                 if run.workflow == workflow_name and run.status in (run_state.FAILED, run_state.STOPPED)]
        if not found:
            raise WorkflowError([f"no failed or stopped run of {workflow_name} in this chat"])
        state = found[0]
    else:
        state = run_state.load(services, conversation_id, run_id)
        if state is None:
            raise WorkflowError([f"no workflow run {run_id} in this chat"])
    if running_task(services, conversation_id, state.run_id) is not None:
        raise WorkflowError([f"run {state.run_id} is still running"])
    if state.status == run_state.DONE:
        raise WorkflowError([f"run {state.run_id} completed: start the workflow again for a new run"])
    return state


async def resume(context: Any, workflow: Workflow, state: run_state.RunState, agent=None) -> tuple[str, BackgroundTask]:
    if state.digest and state.digest != workflow.digest:
        raise WorkflowError([f"{workflow.path or workflow.name} changed since run {state.run_id}: start it again"])
    return await start(context, workflow, resume=state, agent=agent)


def context_of(services: ToolTurn, conversation: dict, state: run_state.RunState):
    """A chat context rebuilt from a run's saved facts (a resume from the run page, outside any turn)."""
    from engine.agents.delegation.turn import from_chat
    from engine.tools.framework.base import ToolContext

    facts = state.context or {}

    async def ignore(event) -> None:
        return None

    root = facts.get("project_root") or conversation.get("code_folder") or ""
    context = ToolContext(conversation_id=conversation["id"], model_name=str(facts.get("model") or
                                                                              conversation.get("model") or ""),
                          services=services, emit=ignore, computer_access=True, user_id=facts.get("user_id"),
                          project_root=Path(root) if root else None)
    context.effort = str(facts.get("effort") or "normal")
    context.language = str(facts.get("language") or "")
    context.delegation = from_chat(services, conversation["id"], "", language=context.language, effort=context.effort)
    return context


# --------------------------------------------------------------------------- #
# The entry point of the tool and of "/workflow:<name>"
# --------------------------------------------------------------------------- #

async def launch(context: Any, name: str, inputs: dict | None = None, resume_run: str = "") -> tuple[bool, str]:
    """(started, text for the model): finds the workflow, asks the owner's consent once for a foreign project's
    file, starts a new run or resumes resume_run ("last" = the newest failed / stopped run of that workflow)."""
    from engine.agents.workflows import discovery

    services: Scheduling = context.services
    if not discovery.enabled(services.settings):
        return False, "workflows are off (agent.workflows)"
    problem = refusal(context)
    if problem:
        return False, problem
    try:
        workflow = await asyncio.to_thread(discovery.find, name, getattr(context, "project_root", None))
        if not await discovery.ensure_trusted(context, workflow):
            return False, (f"the owner did not allow the workflows of this project ({workflow.path}): it looks "
                           "cloned or downloaded")
        if resume_run:
            state = resumable(services, context.conversation_id, resume_run, workflow.name)
            run_id, _ = await resume(context, workflow, state)
            done = [key for key in state.order if state.step(key).status == run_state.DONE]
            return True, (f"Resumed workflow {workflow.name} run {run_id} in the background from step "
                          f"{state.failed_step or 'the first not completed'} (reusing {', '.join(done) or 'nothing'})."
                          " You will be told when it finishes.")
        run_id, _ = await start(context, workflow, inputs)
    except WorkflowError as exc:
        return False, f"workflow {name}: " + "; ".join(exc.problems)
    return True, STARTED.format(name=workflow.name, run=run_id, steps=len(workflow.steps))
