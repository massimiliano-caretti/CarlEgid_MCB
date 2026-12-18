"""
Forks (delegate_task fork=true): a sub-agent whose context is the main agent's conversation so far instead of the
short brief (delegation/brief.py). Its first request is the main loop's LAST request byte for byte (system prompt,
turn note, messages, tool definitions and options), plus two messages: the main agent's delegate_task call and a tool
result carrying the fork's task; so the model's prompt cache serves the whole shared part.

The tool definitions stay the parent's (the same bytes: removing one would change the start of the prompt and cost
the cache), but a fork cannot delegate: delegate_task / delegate_parallel refuse its calls (no recursive forks).
The snapshot is taken when the call runs (fork_state), so a background fork (background=true) extends the request the
main agent had made when it asked, even if it starts later.
"""

from __future__ import annotations

import copy
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.runs.transcripts import EphemeralTranscript
from engine.core.service_views import SettingsView, TurnServices

logger = logging.getLogger(__name__)

FORK_LABEL = "fork"
FORK_KIND = "fork"
FORK_STEPS = 12
FORK_NOTE = ("[Fork] You are now a fork of the agent above: the same conversation and tools, working on your own. Do "
             "ONLY this task, do not delegate, and end with a short report for the main agent. Task: {task}")
REFUSAL = "a fork cannot delegate: do this part of the work yourself"


# --------------------------------------------------------------------------- #
# The parent's request as the fork's fixed prefix
# --------------------------------------------------------------------------- #

class ForkTranscript(EphemeralTranscript):
    """The parent's last request (system message included) as it was sent, then the fork's own messages."""

    def __init__(self, prefix: list[dict], task: str, own: list[dict], context_tokens: int):
        super().__init__(task, context_tokens)
        self._prefix = prefix
        self._messages = list(own)

    async def build_messages(self, system_prompt, model, num_ctx=None, reserved_tokens: int = 0,
                             turn_start: bool = False) -> list[dict]:
        return [*self._prefix, *self._messages]

    def window_state(self, model):
        return None                                  # never trimmed: the prefix is the parent's own window


@dataclass
class ForkState:
    """What the fork copies from its parent at the moment of the call."""
    prefix: list[dict]
    options: dict
    tools: list
    schema_cache: Any
    model: Any
    system: str
    turn_note: str
    think: bool
    coding: bool
    call: dict = field(default_factory=dict)


def fork_state(context: Any, arguments: dict) -> ForkState | str:
    """The snapshot of the main loop (or why there is none: a str)."""
    turn = getattr(context, "delegation", None)
    parent = getattr(turn, "main_loop", None)
    if getattr(context, "delegation_depth", 0) or getattr(context, "fork", False):
        return "only the main agent can fork"
    if parent is None or getattr(parent, "_last_request", None) is None:
        return "nothing to fork yet: no request of this turn was made"
    messages, options = parent._last_request
    config = parent._config
    call = {"role": "assistant", "content": "",
            "tool_calls": [{"function": {"name": "delegate_task", "arguments": dict(arguments)}}]}
    return ForkState(copy.deepcopy(messages), dict(options or {}), list(parent._tools.values()), parent._schema_cache,
                     config.model, parent._stable_prompt or "", parent._turn_note or "", bool(config.think),
                     bool(config.coding), call)


# --------------------------------------------------------------------------- #
# The fork's run
# --------------------------------------------------------------------------- #

def fork_loop(state: ForkState, task: str, context: Any, max_steps: int = FORK_STEPS):
    """The AgentLoop of the fork, on its parent's snapshot."""
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.prompts.prompts import PromptParts
    from engine.tools.framework.base import ToolContext

    services: TurnServices = context.services
    own = [state.call, {"role": "tool", "content": FORK_NOTE.format(task=task), "tool_name": "delegate_task"}]
    transcript = ForkTranscript(state.prefix, task, own, services.context_builder.context_window(state.model))
    sub_context = ToolContext(
        conversation_id=context.conversation_id, model_name=state.model.name, services=services, emit=context.emit,
        computer_access=context.computer_access, agent_label=FORK_LABEL, user_updates=context.user_updates,
        user_id=context.user_id, restricted=context.restricted, project_root=context.project_root,
        plan_mode=context.plan_mode, extra_roots=tuple(getattr(context, "extra_roots", None) or ()))
    sub_context.effort = getattr(context, "effort", "normal")
    sub_context.delegation = getattr(context, "delegation", None)
    sub_context.delegation_depth = int(getattr(context, "delegation_depth", 0) or 0) + 1
    sub_context.fork = True                            # delegate_task / delegate_parallel refuse its calls
    from engine.agents.delegation.authority import inherit
    inherit(context, sub_context)                      # never broader than its parent; a background fork asks nobody

    async def build_prompt() -> PromptParts:
        return PromptParts(state.system, state.turn_note)

    gate = getattr(context, "step_gate", None)         # a background fork: the chat's turn first (one GPU)

    async def gated() -> bool:
        if gate is not None:
            await gate(state.model.name)
        from engine.agents.delegation.inbox import deliver
        return deliver(loop, transcript)                # a message from the main conversation, at its next step

    loop = AgentLoop(services, AgentConfig(model=state.model, tools=state.tools, think=state.think, max_steps=max_steps,
                                           options=dict(state.options), stream_to_user=False, agent_label=FORK_LABEL,
                                           coding=state.coding, initial_analysis=False, fixed_tools=True),
                     transcript, sub_context, build_prompt, on_safe_point=gated)
    loop._stable_prompt, loop._turn_note = state.system, state.turn_note
    loop._recall_tool_decided = True                   # the parent's tool list as it is: nothing offered on top
    loop._schema_cache = state.schema_cache            # the very definitions the parent sent
    sub_context.delegation_loop = loop
    return loop


async def run_fork(state: ForkState, task: str, context: Any):
    """Runs the fork; its SpecialistOutcome (kept for continue=<run> like any run)."""
    from engine.agents.delegation.options import resume_enabled
    from engine.agents.delegation.outcome import from_loop
    from engine.agents.delegation.turn import KeptRun
    from engine.agents.runs import agent_runs
    from engine.core.i18n import msg

    services: SettingsView = context.services
    started = time.monotonic()
    turn = getattr(context, "delegation", None)
    run_id = getattr(context, "run_id_hint", "") or (turn.new_run_id(FORK_LABEL) if turn is not None else "")
    loop = fork_loop(state, task, context)
    await context.status(msg("Agent {agent} at work with {model}", agent=FORK_LABEL, model=state.model.name))
    from engine.agents.delegation import inbox
    with agent_runs.run(FORK_LABEL, FORK_KIND, task, loop=loop, inbox=True) as listed, \
            inbox.opened(context, run_id, FORK_LABEL, loop, board_id=listed) as mailbox:
        await inbox.show_card(context, mailbox)
        report = await loop.run()
        report += mailbox.leftover_note()
    agent_runs.settle(listed, report, run=run_id)
    outcome = from_loop(FORK_LABEL, loop, report, [Path(f["path"]) for f in loop.produced_files],
                        seconds=time.monotonic() - started, run_id=run_id, kind=FORK_KIND, model=state.model.name)
    if turn is not None and run_id:
        kept = KeptRun(run_id, FORK_LABEL, loop, produced=len(loop.produced_files), max_steps=FORK_STEPS,
                       kind=FORK_KIND)
        if resume_enabled(services.settings):
            from engine.agents.delegation import run_records
            turn.keep_run(kept)
            run_records.save(services, context.conversation_id, kept)
        turn.record(outcome.to_dict())
    return outcome
