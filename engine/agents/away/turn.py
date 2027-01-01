"""
Away mode in a chat turn (SG-9): where the turn, ask_user and the loop meet the away desk (desk.py).

  begin            prepare phase: a message that says "I'm away, go on" (phrases.py) puts the chat away; any other
                   message the user writes brings him back (the first one after the interface's toggle hands the work
                   over and keeps the mode). Turns the engine starts by itself (automations, wakes, resumes, remote
                   channels) change nothing
  user_wrote       the same for a message written while a turn works (an interjection)
  loop_notes       the step note of a turn that runs away (TURN_NOTE) and of the first turn after the return card
  hold_question    ask_user while away: the questions are queued and the model is told to go on (no card, no end)
  held_action      the loop's message for a call whose permission was held (security/permissions/away_hold.py)
  notify           end of a turn: "N things wait for your return" through the notifications already configured

Zero cost when nobody is away: one attribute read and one set lookup per turn, the phrase check on the message.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.agents.away import desk as away_desk
from engine.agents.away.phrases import says_away
from engine.core.service_views import PermissionsSandbox, TurnServices

logger = logging.getLogger(__name__)

TURN_NOTE = (
    "The user is away from the computer and asked you to go on alone. Do everything you can that does not need them, "
    "without waiting. For a choice only they can make, call ask_user as usual with your recommended option, adding "
    "\"why\" (why the answer matters) and \"blocks\" (what waits for it): the question is held for their return and "
    "you continue at once. Actions that need their permission are held too and do not run. End with a short summary: "
    "what you did, and what waits for their answers.")
RETURN_NOTE = (
    "The user is back and answered what was held while they were away (their message: \"question → answer\" lines; "
    "✓ = an action they allowed, ✗ = one they refused). Carry on with the work that waited for it: make each allowed "
    "action again with exactly the same arguments as before (it runs without another dialog; a deletion still asks "
    "once more), never the refused ones.")
HELD_QUESTION = (
    "Held for the user's return: they are away, so {what} queued with your recommended option and will be answered "
    "in one batch when they are back. Do NOT wait and do not ask it again: go on now with everything that does not "
    "depend on the answer; leave undone only what needs it, and say in your final answer what waits for it.")
HELD_FULL = ("Not queued: the list of questions waiting for the user's return is full. Do not ask more: go on with "
             "what does not need an answer and name the open choices in your final answer.")
HELD_ACTION = (
    "NOT RUN - held for the user's return: they are away, so this action waits for their permission (nothing was "
    "decided for them). Do not retry it and do not work around it: go on with everything that does not need it, and "
    "name it in your final answer as waiting for their OK.")


def _hold_of(services: PermissionsSandbox | None):
    return getattr(getattr(services, "permissions", None), "away", None)


def is_away(services: PermissionsSandbox | None, conversation_id: str) -> bool:
    hold = _hold_of(services)
    return bool(hold is not None and hold.chats and hold.of(conversation_id))


# --------------------------------------------------------------------------- #
# Entering and leaving with the user's messages
# --------------------------------------------------------------------------- #

def _written_by_the_user(request: Any) -> bool:
    """A message the user wrote now (not an automation, a wake, a resume, a remote channel or a benchmark)."""
    return not (getattr(request, "autonomous", False) or getattr(request, "channel", None)
                or getattr(request, "fixed_tools", None) is not None or getattr(request, "background_task", None)
                or getattr(request, "chat_message", None) or getattr(request, "callback", None)
                or getattr(request, "resume", False) or getattr(request, "temporary", False))


def user_wrote(services: PermissionsSandbox, conversation_id: str, user_id: str | None, text: str) -> bool:
    """The user wrote `text` in the chat: away when it says so, back otherwise. True when the chat is now away."""
    hold = _hold_of(services)
    if hold is None or not conversation_id:
        return False
    answers = getattr(getattr(services, "permissions", None), "answers", None)
    if answers is not None:
        answers.seen(conversation_id)               # a dialog waits its whole time again (answer_wait.py)
    if says_away(text):
        desk = away_desk.desk_of(services)
        if desk is not None and desk.enter(conversation_id, user_id, away_desk.VIA_PHRASE):
            logger.info("Away mode on in %s (the user's message)", conversation_id)
        return True
    if not hold.of(conversation_id):
        return False
    desk = away_desk.desk_of(services)
    if desk is None or desk.hand_over(conversation_id):
        return True
    desk.leave(conversation_id)
    logger.info("Away mode off in %s (the user wrote again)", conversation_id)
    return False


def begin(services: PermissionsSandbox, request: Any, conversation_id: str, text: str) -> bool:
    """The prepare phase: True when this turn runs while the user is away."""
    if not _written_by_the_user(request):
        return is_away(services, conversation_id)
    return user_wrote(services, conversation_id, getattr(request, "user_id", None), text)


def loop_notes(services: PermissionsSandbox, conversation_id: str, away: bool) -> list[str]:
    """The step notes of the turn: TURN_NOTE while away, RETURN_NOTE once after the return card was answered."""
    hold = _hold_of(services)
    if hold is None or hold.desk is None:
        return []
    notes = [TURN_NOTE] if away else []
    if hold.desk.take_return(conversation_id):
        notes.append(RETURN_NOTE)
    return notes


# --------------------------------------------------------------------------- #
# ask_user and the loop while away
# --------------------------------------------------------------------------- #

def _in_progress(conversation_id: str) -> str:
    """The todo item at work: what a question asked now holds up when the model did not say it."""
    from engine.agents.review.todos import IN_PROGRESS, TODO_STORE

    try:
        return next((item.text for item in TODO_STORE.board(conversation_id).items if item.status == IN_PROGRESS), "")
    except Exception:
        return ""


def hold_question(context: Any, arguments: dict, questions: list[dict]):
    """
    ask_user while the user is away: every question queued, the model told to go on (a ToolResult without a card,
    the turn does not end). None when the user is not away (the question is asked as usual).
    """
    from engine.tools.framework.base import ToolResult

    services: PermissionsSandbox = context.services
    conversation_id = str(getattr(context, "conversation_id", "") or "")
    if not is_away(services, conversation_id):
        return None
    desk = away_desk.desk_of(services)
    first = questions[0]
    recommended = first.get("recommended")
    why = str(arguments.get("why") or "") or (
        first["options"][recommended]["description"] if isinstance(recommended, int) else "")
    blocks = str(arguments.get("blocks") or "") or _in_progress(conversation_id)
    held = [desk.hold_question(conversation_id, question, why if question is first else "",
                               blocks if question is first else "") for question in questions]
    if not any(held):
        return ToolResult(HELD_FULL)
    what = "the question is" if len(questions) == 1 else f"the {len(questions)} questions are"
    return ToolResult(HELD_QUESTION.format(what=what))


def held_action(services: PermissionsSandbox, conversation_id: str, tool_name: str, arguments: dict) -> str:
    """HELD_ACTION when the permission of this call was just held (a tool that asked inside its own run); "" otherwise."""
    permissions = getattr(services, "permissions", None)
    hold = getattr(permissions, "away", None)
    if hold is None or not hold.chats:
        return ""
    return HELD_ACTION if hold.took_held(permissions._deferral_key(conversation_id, tool_name, arguments)) else ""


# --------------------------------------------------------------------------- #
# The end of a turn
# --------------------------------------------------------------------------- #

def notify(services: TurnServices, request: Any, conversation_id: str) -> None:
    """Something new waits for the user's return: one notice through the channels already set up (bell, push)."""
    hold = _hold_of(services)
    if hold is None or hold.desk is None or not hold.desk.count(conversation_id):
        return
    waiting = hold.desk.unnotified(conversation_id)
    attention = getattr(services, "attention", None)
    if not waiting or attention is None:
        return
    from engine.agents.chat.attention import AWAY_HELD
    from engine.core.i18n import msg

    try:
        attention.needs_user(AWAY_HELD, conversation_id, getattr(request, "user_id", None),
                             msg("{count} questions or actions wait for your answer.",
                                 count=hold.desk.count(conversation_id)),
                             unattended=True, restricted=bool(getattr(request, "restricted", False)),
                             temporary=bool(getattr(request, "temporary", False)))
    except Exception as exc:                               # a notice never breaks the turn
        logger.warning("Away notice not sent: %s", exc)
