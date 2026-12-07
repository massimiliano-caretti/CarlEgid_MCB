"""
The stray-message check of a chat turn (agent.stray_message_check, default on; off = no note, nothing saved): the
note of this turn, decided before the first request (engine/agents/chat/turn_phases/context.py) and fixed for it.

Across turns the check keeps one part, "stray", in the task store's state of the turn's run:

  turn N     the message may be a mistake (stray_message.assess)  -> the ask note; part {stage: "asked", ...}
  turn N+1   the answer: "ignore it, go on" (9 languages) or the ignore option  -> the ignore note naming the work
             in progress; any other answer -> no note (the model reads the card's answer). Part stage "ignored" /
             "answered", kept for EXPLAIN_TURNS more turns
  later      an event explains the text (the chat renamed to it, a "/" command run with it, a folder or file created
             with that name) -> the explained note, once; part stage "explained" (nothing more)

It is the task's one clarifying question (engine/agents/intent/clarify.py): the turn that asks and the turn of its
answer mark the Intent Contract's question as spent (TurnState.stray_asked -> AgentLoop.clarify_spent), and a task
whose question was already asked gets the no-question variant. Never on autonomous, network-user or engine-started
turns (callbacks, chat messages, background wakes), resumes, approved plans or "/" invocations.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from engine.agents.intent import stray_context as C
from engine.agents.intent import stray_message as S
from engine.agents.intent import stray_notes as N
from engine.agents.intent.stray_words import IGNORE_ANSWERS
from engine.core.service_views import ChatAgenda
from engine.storage.conversation_store.turn_snapshot import chat_messages

logger = logging.getLogger(__name__)

PART = "stray"
ASKED, IGNORED, ANSWERED, EXPLAINED = "asked", "ignored", "answered", "explained"
EXPLAIN_TURNS = 3                    # turns after the question in which an event may still explain the text
IGNORE_OPTION = re.compile(r"\b(?:ignor\w*|non considerar\w*|lascia perdere|forget|disregard|oublie\w*|olvida\w*|"
                           r"vergiss|esquece\w*)\b|игнор|忽略|無視", re.IGNORECASE)


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "stray_message_check", True))


def applies(request: Any) -> bool:
    """Somebody who typed the message is there to answer: never autonomous, network-user or engine-started turns."""
    return not (getattr(request, "autonomous", False) or getattr(request, "restricted", False)
                or getattr(request, "callback", None) or getattr(request, "chat_message", None)
                or getattr(request, "background_task", None) or getattr(request, "resume", False)
                or getattr(request, "plan_approved", False) or getattr(request, "regenerate", False))


# --------------------------------------------------------------------------- #
# The state kept with the previous turn
# --------------------------------------------------------------------------- #

def previous_state(store: Any, conversation_id: str, run_id: str | None) -> tuple[dict | None, dict | None]:
    """(the previous run of the chat, the latest "stray" part of the last few runs: a background wake in between
    keeps none)."""
    if store is None:
        return None, None
    try:
        runs = [run for run in store.runs(conversation_id) if run.get("id") != run_id]
        for run in reversed(runs[-(EXPLAIN_TURNS + 2):]):
            state = store.state(run["id"]).get(PART)
            if isinstance(state, dict):
                return runs[-1], state
        return (runs[-1] if runs else None), None
    except Exception as exc:                          # a help: no state, no note
        logger.warning("Stray-message state not read: %s", exc)
        return None, None


def is_ignore_answer(text: str, options: list[str]) -> bool:
    """The answer says to drop the stray message: the ignore option picked, or "ignore it / go on" written."""
    key = S.name_key(text)
    picked = [label for label in options if S.name_key(label) == key]
    if picked:
        return bool(IGNORE_OPTION.search(picked[0]))
    return bool(IGNORE_ANSWERS.search(text))


def explaining_event(state: dict, text: str, conversation: dict, folders: list[Path]) -> str:
    """What explains the earlier text now ("" = nothing yet)."""
    earlier, key = str(state.get("text") or ""), S.name_key(state.get("text") or "")
    title = str(conversation.get("title") or "")
    if key and S.name_key(title) == key and S.name_key(state.get("title") or "") != key:
        return f'the chat was renamed to "{title}" (it was the new name of the chat)'
    if text.strip().startswith("/") and earlier and earlier.strip() in text:
        return f"the user ran the command {text.strip()[:120]}"
    if not state.get("existed"):
        created = C.existing_names(earlier, folders)
        if created:
            return f"a {created[0].kind} with that name now exists: {created[0].detail}"
    return ""


# --------------------------------------------------------------------------- #
# The note of the turn
# --------------------------------------------------------------------------- #

def _pending_note(state: dict, text: str, options: list[str], work: str, explained: str) -> tuple[list[str], dict]:
    """Notes and the new part for a turn after the question."""
    notes, stage = [], state.get("stage")
    if stage == ASKED:
        stage = IGNORED if is_ignore_answer(text, options) else ANSWERED
        if stage == IGNORED:
            notes.append(N.ignore_note(state.get("text", ""), work or state.get("work", "")))
    if explained:
        notes.append(N.explained_note(state.get("text", ""), explained))
        return notes, {**state, "stage": EXPLAINED, "turns_left": 0}
    return notes, {**state, "stage": stage, "turns_left": int(state.get("turns_left") or 0) - 1}


def _question_spent(task_store: Any, conversation_id: str, run_id: str | None) -> bool:
    """The task's one clarifying question was already asked (the Intent Contract of the previous turn)."""
    from engine.agents.intent import previous_contract

    contract = previous_contract(task_store, conversation_id, run_id)
    return bool(contract is not None and (contract.clarify_asked or contract.clarify == "ask"))


def for_turn(services: ChatAgenda, task_store: Any, turn: Any, user_text: str) -> str:
    """The stray-message note of the turn ("" = none); its state is saved with the turn's run."""
    request, conversation = turn.request, turn.conversation
    if not enabled(services.settings) or not applies(request) or not conversation \
            or getattr(turn, "invocation", None) is not None:
        return ""
    recorder = getattr(turn, "recorder", None)
    run_id = getattr(recorder, "run_id", None)
    previous_run, state = previous_state(task_store, turn.conversation_id, run_id)
    earlier, current = C.split_messages(chat_messages(services, turn.conversation_id))
    if current is not None and current.get("attachments"):
        return ""                                    # a file or an image gives the message its meaning
    folders = C.folders_to_look_in(turn.project_root, turn.extra_roots)
    situation = C.situation_of(services, turn.conversation_id, earlier, previous_run, bool(turn.coding_task),
                               getattr(request, "language", None))
    notes: list[str] = []
    part: dict | None = None
    if state and state.get("stage") in (ASKED, IGNORED, ANSWERED) and int(state.get("turns_left") or 0) > 0:
        explained = explaining_event(state, user_text, conversation, folders)
        notes, part = _pending_note(state, user_text, C.card_options(C.last_answer(earlier)), situation.work,
                                    explained)
        turn.stray_asked = state.get("stage") == ASKED          # the answer turn: the question is spent
    if not turn.stray_asked:
        from engine.agents.custom.slash_invocation import BUILTIN_COMMANDS

        ambiguity = S.assess(user_text, situation, lambda text: C.context_names(
            services, text, conversation=conversation, earlier=earlier, user_id=request.user_id, folders=folders,
            commands=BUILTIN_COMMANDS), known_commands=BUILTIN_COMMANDS)
        if ambiguity is not None:
            spent = _question_spent(task_store, turn.conversation_id, run_id)
            notes.append(N.ask_note(ambiguity, situation, may_ask=not spent))
            part = {"stage": ASKED, "text": user_text[:400], "kind": ambiguity.kind, "work": situation.work,
                    "title": str(conversation.get("title") or ""), "turns_left": EXPLAIN_TURNS,
                    "existed": bool(C.existing_names(user_text, folders))}
            turn.stray_asked = True                              # no second question in this turn
            if recorder is not None:
                recorder.decision("stray_message", f"possibly a mistake ({ambiguity.kind})",
                                  ambiguity=ambiguity.kind, asks=not spent)
    if recorder is not None and part is not None:
        recorder.set_part(PART, part)
    return "\n\n".join(notes)
