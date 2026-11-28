"""
A delegated run that asked the user a question, carried to the chat's next turn.

When a sub-agent ends WAITING (it called ask_user), the delegation tool ends the main turn with the sub-agent's
question and its clickable options (engine/tools/orchestration/delegation.py forward_question) and remembers the run here, per
chat. The user's next message is its answer: the chat runner takes the run back (take) and the main loop's opening
call continues THE SAME run (its transcript, its step budget) with that answer before the main model writes anything
(AgentLoop.opening_call). A regenerated / edited message, an unattended turn or a plan turn drops it instead.

In memory only (the run's loop and transcript cannot be stored): a restart forgets it, and the user's answer is then
an ordinary message. Turns of chats without a waiting run are untouched.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from engine.agents.delegation.turn import KeptRun

MAX_AGE_SECONDS = 6 * 3600           # an answer much later than this is a new request, not the answer
MAX_WAITING = 64                     # chats with a waiting run kept at once (the oldest is dropped)
# The question goes with the answer: a small window may have dropped the ask_user exchange from the run's transcript
ANSWER_NOTE = "[The user's answer to your question \"{question}\"] {answer}"


@dataclass
class WaitingRun:
    run: KeptRun
    question: str
    choices: list[str] = field(default_factory=list)
    created: float = field(default_factory=time.monotonic)


_WAITING: dict[str, WaitingRun] = {}


def remember(conversation_id: str, run: KeptRun, question: str, choices: list[str] | None = None) -> None:
    """The run waits for the user's answer in this chat (one per chat: a later question replaces it)."""
    if not conversation_id:
        return
    _WAITING.pop(conversation_id, None)
    _WAITING[conversation_id] = WaitingRun(run, question, list(choices or []))
    while len(_WAITING) > MAX_WAITING:
        _WAITING.pop(next(iter(_WAITING)))


def peek(conversation_id: str) -> WaitingRun | None:
    waiting = _WAITING.get(conversation_id)
    if waiting is not None and time.monotonic() - waiting.created > MAX_AGE_SECONDS:
        _WAITING.pop(conversation_id, None)
        return None
    return waiting


def take(conversation_id: str) -> WaitingRun | None:
    """The chat's waiting run, removed (None when there is none or it is too old)."""
    waiting = peek(conversation_id)
    _WAITING.pop(conversation_id, None)
    return waiting


def answers_it(request: Any) -> bool:
    """The turn can carry the user's answer: a new message typed or clicked in an attended, non-plan turn."""
    return not (getattr(request, "regenerate", False) or getattr(request, "edit_message_id", None)
                or getattr(request, "autonomous", False) or getattr(request, "channel", None)
                or getattr(request, "restricted", False) or getattr(request, "fixed_tools", None) is not None
                or getattr(request, "resume_state", None)
                or (getattr(request, "plan_mode", False) and not getattr(request, "plan_approved", False)))


def attach_answer(loop: Any, request: Any, context: Any, answer: str) -> bool:
    """
    The chat's waiting run, if any, continues with this turn's message as the user's answer: set as the main loop's
    opening call (a delegate_task call with continue=<run>). Any other kind of turn drops the waiting run.
    True when the loop got the opening call.
    """
    waiting = take(context.conversation_id)
    if waiting is None or not answers_it(request) or not getattr(context, "interactive", False):
        return False
    from engine.core.ids import new_id

    run = waiting.run
    call = {"id": new_id(), "name": "delegate_task",
            "arguments": {"agent": run.agent, "task": answer, "continue": run.run_id}}

    async def execute():
        from engine.tools.orchestration.delegation import answer_waiting_run
        return await answer_waiting_run(run, answer, context, waiting.question)

    loop.opening_call = (call, execute)
    turn = getattr(context, "delegation", None)
    recorder = getattr(turn, "recorder", None)
    if recorder is not None:
        recorder.decision("delegation_answer", f"the user's answer continues {run.run_id}", agent=run.agent,
                          run=run.run_id)
    return True


def clear() -> None:
    """Tests: no waiting run anywhere."""
    _WAITING.clear()
