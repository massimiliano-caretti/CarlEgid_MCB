"""
The Agent Gate's moves beyond the turn's own decision (engine/domains/framework/agent_gate.py holds the rules):

  tie_break        agent.gate_tie_break: a tier-B turn with 2-3 candidates asks the chat's resident model ONE short
                   continuation of the turn's first request (same prefix: a warm cache, never a separate cold call) to
                   name the agent among the listed ones, only when the model's MEASURED speeds make the continuation
                   cheap; a single name becomes the first move. Off by default;
  open_run         a delegated run's record against ITS helpers (deterministic sources only): kept on the run's loop,
                   recorded on the Run page, tier A with agent.gate_auto_delegate scheduled as the run's first move;
  helper_refusal   why a delegated run may not make a helper call: itself, a depth beyond the helpers', or its budget
                   of helper calls (agent.gate_helper_budget) used up; a permitted call is counted;
  on_feedback      a thumbs-down on an answer of a turn CarlEgid delegated by itself records a false positive for the
                   user (gate_learning.py); another rating of the same message undoes it.
"""

from __future__ import annotations

import logging
import re
from types import SimpleNamespace
from typing import Any

from engine.domains.framework import on_demand
from engine.domains.framework.agent_gate import (
    DECISION, FIRST_MOVE_NOTE, SCOPE_RUN, Candidate, GateRecord, classify, gather, helper_budget, learning_enabled,
)
from engine.core.service_views import ChatAgenda, ModelAccess, SettingsView

logger = logging.getLogger(__name__)

TIE_BREAK_TOKENS = 16                     # the continuation answers with one name
TIE_BREAK_MAX_S = 2.0                     # "fast": the continuation costs less than this by the measured speeds
TIE_BREAK_QUESTION = ("Before answering: which ONE of these agents should handle the request above? Answer with its "
                      'exact name only, or "none": {names}')
RUN_FIRST_MOVE_NOTE = (
    "[System note] This part of your task belongs to your helper agent {agent}: it was delegated as the first step "
    "(the {tool} call above). Continue from its result; do not redo its work."
)


# --------------------------------------------------------------------------- #
# Tie-break (agent.gate_tie_break)
# --------------------------------------------------------------------------- #

async def model_is_fast(services: ModelAccess, model_name: str) -> bool:
    """The measured speeds say the tie-break continuation costs less than TIE_BREAK_MAX_S (unmeasured = not fast)."""
    from engine.agents.strategy.strategy_budget import Speeds, current_machine, store_for

    try:
        speeds = Speeds.from_entry(store_for(services).entry(model_name, await current_machine(services)))
    except Exception as exc:
        logger.debug("Agent gate: speeds of %s not read: %s", model_name, exc)
        return False
    if speeds is None or not speeds.gen_tps:
        return False
    return TIE_BREAK_TOKENS / speeds.gen_tps + float(speeds.overhead_s or 0) <= TIE_BREAK_MAX_S


async def tie_break(loop: Any, record: GateRecord) -> None:
    """One short continuation of the turn's first request: the model names the agent among the candidates."""
    from engine.agents.loop import harness_delegation as harness

    services, model = loop._services, loop._config.model
    if not await model_is_fast(services, model.name):
        record.guards.append("tie-break: model not fast")
        return
    names = record.names
    try:
        parts = await loop._prompt_parts()
        options, messages = await loop._step_messages(parts, loop._turn_note_for(parts))
        question = {"role": "user", "content": TIE_BREAK_QUESTION.format(names=", ".join(names))}
        reply = await services.ollama.chat(model.name, messages + [question], None, False,
                                           {**options, "num_predict": TIE_BREAK_TOKENS})
    except Exception as exc:                          # the tie-break is a help: the turn goes on as tier B
        logger.info("Agent gate tie-break skipped: %s", exc)
        return
    text = str((reply or {}).get("content") or "").lower()
    picked = [name for name in names if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text)]
    record.reasons.append(f"tie-break answer: {text[:40]!r}")
    if len(picked) == 1:
        harness.schedule(loop, picked[0], "agent gate tie-break: the model named it", note=FIRST_MOVE_NOTE)


# --------------------------------------------------------------------------- #
# Sub-agents: a delegated run's helper decision (depth at most 2, never the caller, a budget per run)
# --------------------------------------------------------------------------- #

def _helper_candidates(helpers: tuple[str, ...]) -> list[Candidate]:
    from engine.agents.specialists.specialists import SPECIALISTS
    from engine.domains.framework.registry import get

    found = []
    for name in helpers:
        agent = get(name)
        if agent is not None:
            found.append(Candidate(agent.name, agent.description, "domain", agent.triggers, agent.files,
                                   agent.examples, summary=agent.offer_line, boundary=agent.boundary, label=agent.label))
        elif name in SPECIALISTS:
            found.append(Candidate(name, SPECIALISTS[name].summary, "builtin"))
    return found


async def open_run(loop: Any, domain: Any, task: str, context: Any) -> GateRecord | None:
    """
    The record of a delegated run against its helpers (deterministic sources only): kept on the run's loop
    (`loop.gate_record`), recorded on the Run page; tier A with agent.gate_auto_delegate schedules the helper call
    as the run's first move (one helper call of its budget).
    """
    from engine.agents.intent.detectors import action_of
    from engine.agents.loop.harness_delegation import explicit_request, schedule

    candidates = _helper_candidates(tuple(getattr(domain, "helpers", ()) or ()))
    if not candidates:
        return None
    services: SettingsView = context.services
    settings = services.settings
    decision = await gather(None, candidates, task)
    record = GateRecord(scope=SCOPE_RUN)
    names = frozenset(c.name for c in candidates)
    request = SimpleNamespace(plan_mode=bool(getattr(context, "plan_mode", False)), autonomous=False,
                              fixed_tools=None, channel=None, restricted=bool(getattr(context, "restricted", False)))
    classify(record, decision, candidates, task, on_demand.file_names_in(task), explicit_request(task, names),
             action_of(task), request, settings)
    budget = helper_budget(settings)
    if record.auto and budget and int(getattr(context, "helper_calls", 0) or 0) >= budget:
        record.auto = False
        record.guards.append("helper budget")
    loop.gate_record = record
    recorder = getattr(getattr(context, "delegation", None), "recorder", None)
    if recorder is not None:
        try:
            recorder.decision(DECISION, f"agent gate ({getattr(domain.agent, 'name', 'run')}): tier {record.summary()}",
                              run=str(getattr(context, "agent_label", "") or ""), **record.to_dict())
        except Exception as exc:
            logger.debug("Agent gate run decision not recorded: %s", exc)
    if record.auto and record.chosen and getattr(loop, "harness_call", None) is None:
        schedule(loop, record.chosen, "agent gate tier A (helper): " + "; ".join(record.reasons), task=task,
                 note=RUN_FIRST_MOVE_NOTE)
    return record


def helper_refusal(context: Any, agent: str) -> str:
    """
    Why a delegated run may not make this helper call ("" = it may; the call is then counted): itself, a depth
    beyond the helpers', its step budget spent, or the run's budget of helper calls (agent.gate_helper_budget) used up.
    """
    from engine.agents.delegation.helpers import MAX_DEPTH, budget_refusal

    depth = int(getattr(context, "delegation_depth", 0) or 0)
    if not depth:
        return ""
    if depth > MAX_DEPTH:
        return f"{agent}: a helper agent never delegates further"
    if agent == str(getattr(context, "agent_label", "") or ""):
        return f"{agent}: an agent cannot delegate to itself"
    steps = budget_refusal(context, agent)            # the caller's step budget spent: no helper starts
    if steps:
        return steps
    budget = helper_budget(getattr(getattr(context, "services", None), "settings", None))
    used = int(getattr(context, "helper_calls", 0) or 0)
    if budget and used >= budget:
        return f"{agent}: this run already made its {budget} helper call(s) (agent.gate_helper_budget)"
    try:
        context.helper_calls = used + 1
    except AttributeError:                            # a read-only context view: the budget is not enforced
        pass
    return ""


# --------------------------------------------------------------------------- #
# Learning: a thumbs-down on an answer CarlEgid delegated by itself
# --------------------------------------------------------------------------- #

def on_feedback(services: ChatAgenda, user_id: str | None, message: dict, rating: str | None) -> None:
    """
    The user's rating of an assistant message: "down" on a turn the gate auto-delegated records a false positive for
    this user (the request's terms, the agent); any other rating of that message undoes it. Never raises.
    """
    from engine.domains.framework import gate_learning

    if not learning_enabled(getattr(services, "settings", None)):
        return
    store = getattr(services, "task_store", None)
    if store is None or not message:
        return
    try:
        run = store.run_for_seq(message.get("conversation_id"), int(message.get("seq") or 0))
        if run is None:
            return
        agent = next((str(e.get("chosen") or "") for e in store.events(run["id"])
                      if e.get("type") == DECISION and e.get("auto") and e.get("chosen")), "")
        if not agent:
            return
        if rating == "down":
            gate_learning.mark(services, user_id, run["id"], gate_learning.FALSE_POSITIVE, agent,
                               run.get("request_text") or "")
        else:
            gate_learning.unmark(services, user_id, run["id"], gate_learning.FALSE_POSITIVE)
    except Exception as exc:
        logger.debug("Agent gate feedback not recorded: %s", exc)
