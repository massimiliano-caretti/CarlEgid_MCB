"""
DESK-13: how a desktop note is born. Imported on use only (a chip-on chat's turn: prepare.py and cleanup.py; the
proposals route), never at start-up.

  the owner says it     in a chat with the Desktop chip on, the owner's own plain message "ricorda per <program>:
                        <text>" (also "ricordati / memorizza", "remember for / in <program>: <text>"; "per questa app"
                        / "for this app": the program of the chat's last desktop target) is kept at once as a note of
                        that program and answered with one line: no model turn. The program must be named as such
                        ("per l'app gedit", "for the program gedit"), already have notes, or be the target of a step in
                        this run of CarlEgid; anything else (e.g. "ricorda per domani: ...") goes to the model as before
  the model proposes    with desktop_agent.note_proposals on, the model may end its reply with ONE line
                        desk-note "<program>": <text>; at the turn's end it becomes a proposal card (Save / Edit /
                        Dismiss, engine/memory/proposals.py): kept only when the owner saves it (confirm(), local owner
                        only). At most one per turn and MAX_PENDING waiting; the owner's own turns only
  never                 a note about confirmations, permissions, the mode, the gate or the Stop
                        (app_notes.policy_refusal), nor anything in a temporary chat: the reply says it was not kept
"""

from __future__ import annotations

import re

from engine.core.i18n import localized, mark, msg
from engine.core.service_views import ChatMemory
from engine.tools.desktop import app_notes

KIND = "desktop_note"
MAX_PENDING = 5
THIS_APP = {"questa app", "questa applicazione", "questo programma", "qui", "this app", "this program", "here"}
SAID = re.compile(
    r"^\s*(?P<verb>ricorda(?:ti)?|memorizza|remember|note)\s+(?P<prep>per|in|su|nel|nella|for|in)\s+"
    r"(?P<named>(?:l['’]\s*|la |il |lo )?(?:app|applicazione|programma)\s+|(?:the )?(?:app|program)\s+)?"
    r"(?P<app>[^:\n]{1,60}?)\s*:\s*(?P<text>\S.*)$", re.IGNORECASE | re.DOTALL)
PROPOSED = re.compile(r"^\s*desk-note\s+\"(?P<app>[^\"\n]{1,60})\"\s*:\s*(?P<text>\S[^\n]*)$", re.MULTILINE)

KEPT = mark("Noted for {app}: “{text}”. I will use it when I work in {app}.")
NOT_KEPT_POLICY = mark("Not kept: a note can never change the confirmations, the permissions, the mode or the Stop.")
NOT_KEPT_TEMPORARY = mark("Not kept: a temporary chat keeps nothing.")
NOT_KEPT = mark("Not kept: {why}.")
NO_APP = mark("Which program is it for? None has been used in this chat yet: name it, for example “{example}”.")
EXAMPLE = {"it": "ricorda per l'app gedit: salva con ctrl+s", "en": "remember for the app gedit: save with ctrl+s"}


def parse(message: str) -> tuple[str, str, str, bool] | None:
    """(program as written, text, language, named as a program) of a "ricorda per <program>: <text>"; None: not one."""
    found = SAID.match(str(message or ""))
    if not found:
        return None
    language = "en" if found.group("verb").lower() in ("remember", "note") else "it"
    return found.group("app").strip(), found.group("text").strip(), language, bool(found.group("named"))


def _program(chat: str, said: str, named: bool) -> str | None:
    """The program the note is for ("" = "this app" with none known yet), None: not a desktop note."""
    from engine.tools.desktop import app_context

    if said.casefold() in THIS_APP:
        return app_context.current(chat)
    recent = {app_notes.app_key(app) for app in app_context.recent()}
    if named or app_notes.known(said) or app_notes.app_key(said) in recent:
        return said
    return None


async def answer(runner, turn) -> bool:
    """True when this turn was a "ricorda per <program>: ..." of the owner, kept (or refused) and answered here."""
    from engine.tools.desktop import chat_store, instant

    services, request, chat = turn.services, turn.request, turn.conversation_id
    chat_store.bind(services.settings)
    if not chat_store.on(chat) or not instant.plain_owner_request(request):
        return False
    parsed = parse(request.message)
    if parsed is None:
        return False
    said, text, language, named = parsed
    context = instant._context(turn)
    from engine.tools.desktop import chat_desktop
    from engine.tools.desktop import session as desk

    if chat_desktop.requester_origin(context) != desk.LOCAL_OWNER:
        return False
    app_notes.bind(services.settings)
    program = _program(chat, said, named)
    if program is None:
        return False
    if not program:
        reply = localized(msg(NO_APP, example=EXAMPLE[language]), language)
    else:
        reply = keep(program, text, "said", language)
    from engine.core import stream_events

    runner._record_user_message(request, chat)
    await turn.emit(stream_events.history(services.conversations.list_messages(chat), full=False))
    message = services.conversations.add_message(chat, "assistant", reply)
    await turn.emit(stream_events.message_end(message))
    return True


def keep(program: str, text: str, source: str, language: str = "en") -> str:
    """The note kept, or why not, as the owner's one-line reply."""
    try:
        note = app_notes.add(program, text, source)
    except app_notes.NotKept as exc:
        why = str(exc)
        if why == app_notes.POLICY_REFUSAL:
            return localized(msg(NOT_KEPT_POLICY), language)
        if "temporary chat" in why:
            return localized(msg(NOT_KEPT_TEMPORARY), language)
        return localized(msg(NOT_KEPT, why=why), language)
    return localized(msg(KEPT, app=app_notes.clean(program, 80), text=note["text"]), language)


# --------------------------------------------------------------------------- #
# The model's proposal: a card the owner saves
# --------------------------------------------------------------------------- #

def proposed(text: str) -> tuple[str, str] | None:
    """The reply's last desk-note line: (program, note), or None."""
    found = list(PROPOSED.finditer(str(text or "")))
    if not found:
        return None
    return found[-1].group("app").strip(), app_notes.clean(found[-1].group("text"), app_notes.MAX_NOTE_CHARS)


async def turn_end(turn) -> dict | None:
    """At the end of a chip-on chat's model turn: its desk-note line as a proposal card (None: none made)."""
    from engine.core import temporary_scope

    services, request, chat = turn.services, turn.request, turn.conversation_id
    section = getattr(services.settings, "desktop_agent", None)
    if getattr(section, "note_proposals", True) is False or temporary_scope.keeps_nothing():
        return None
    found = proposed(getattr(turn, "final_text", "") or "")
    if found is None or app_notes.policy_refusal(found[1]) or not app_notes.app_key(found[0]):
        return None
    from engine.tools.desktop import plan_turn

    if not plan_turn.owner_request(request) or getattr(request, "restricted", False):
        return None
    from engine.memory.proposals import PENDING, attach_to_last_answer, proposal_card, proposal_store

    store = proposal_store(services)
    pending = store.list(request.user_id, PENDING, KIND)
    if len(pending) >= MAX_PENDING or store.find_pending(request.user_id, KIND, found[1], app=found[0]):
        return None
    proposal = store.create(KIND, request.user_id, chat, found[1], app=found[0], target_label=found[0])
    await attach_to_last_answer(services, chat, proposal_card(proposal), turn.emit)
    return proposal


def is_desktop_note(proposal: dict | None) -> bool:
    return bool(proposal) and proposal.get("kind") == KIND


def confirm(services: ChatMemory, proposal_id: str, user_id: str | None, text: str | None) -> dict:
    """The owner saved the card (the text may be edited): the note is kept, the proposal confirmed. NotKept: why not
    (the proposal stays pending)."""
    from engine.memory.proposals import CONFIRMED, proposal_store

    store = proposal_store(services)
    proposal = store.get(proposal_id)
    if not is_desktop_note(proposal) or proposal.get("user_id") != user_id:
        raise app_notes.NotKept("this proposal does not exist")
    app_notes.bind(services.settings)
    note = app_notes.add(str(proposal.get("app") or ""), text if text and text.strip() else proposal["text"],
                         "proposal")
    return store.resolve(proposal_id, CONFIRMED, text=note["text"]) or proposal


async def after_turn(turn) -> None:
    """cleanup.py, once a chip-on chat's turn note was built (app_context loaded): the notes of the turn leave the
    chat, the model tokens of a turn that used the desktop count for the chat's limit (limits.py), and its desk-note
    line becomes a proposal card."""
    import sys

    from engine.tools.desktop import chat_store

    from engine.tools.desktop import app_context

    chat, loop = turn.conversation_id, getattr(turn, "loop", None)
    app_context.end_turn(chat, getattr(turn, "transcript", None))   # the notes it was given leave the chat
    if not chat_store.on(chat) or loop is None:
        return
    limits = sys.modules.get("engine.tools.desktop.limits")
    if limits is not None:
        limits.turn_tokens(chat, int(getattr(loop, "prompt_tokens", 0) or 0) + int(getattr(loop, "output_tokens", 0)
                                                                                  or 0))
    await turn_end(turn)
