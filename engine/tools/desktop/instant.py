"""
DESK-09: instant desktop commands, without a model. In a chat with the Desktop chip on, a message that names ONE
desktop command in Italian or English ("scorri in basso", "nuova scheda", "premi ctrl+t", "scrivi la frase ...",
"apri la calcolatrice") runs at once as one step of the chat's desktop session, and the turn answers with one short
line: no model call, no model load, no turn slot. A message of several desktop steps is desk_turn.py's (the steps it
can do alone run here too, the rest go to the model in order); anything else, or anything not sure, goes to the model.

Imported by the chat turn's prepare phase only while desktop_agent.enabled is on (off: nothing of it is imported,
the turn is byte-identical); never at start-up. desktop_agent.instant_commands (true) switches it off alone.

  who        only the owner's own interactive turn on this computer: never an automation, a scheduled or woken turn,
             a delegated or custom agent, an MCP client or a script's servers, a remote channel, a user connected from
             the network or another host (chat_desktop.requester_origin, the model's own check, plus the request's
             origin); a plan-mode, read-only, edited, regenerated or resumed turn, attachments: the model's
  what       instant_grammar.py (pure): dictation, quotes, negations, repeats told apart; browser keys only with a
             known browser in front; a repeat only within 15 s; an app, a folder or a site only when exactly one
             exists. None: the model
  how        instant_steps.py: the same session, gate, mode, per-program card, trusted card, journal and stop paths
             as the model's desktop tools (the chat's Stop, the Desktop chip, Escape twice, the watchdog)
  answer     instant_replies.py: one line in the owner's language, saved as the turn's answer
  measured   TIMINGS: from the turn's start to the input (the step's own work excluded), the parse alone, the action
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections import deque
from pathlib import Path
from typing import Callable

from engine.tools.desktop import chat_store
from engine.tools.desktop import instant_grammar as grammar

logger = logging.getLogger(__name__)

FOCUS: Callable[[], str] | None = None     # tests: the focused program (None = X11)
TIMINGS: deque = deque(maxlen=200)         # the last commands' times (ms), for the bench and the tests
_LAST: dict[str, tuple[grammar.Command, float]] = {}     # chat -> its last instant command and when (monotonic)
FOLDER_WORDS = {"DESKTOP": ("scrivania", "desktop"), "DOWNLOAD": ("scaricati", "download", "downloads"),
                "DOCUMENTS": ("documenti", "documents"), "MUSIC": ("musica", "music"),
                "PICTURES": ("immagini", "pictures", "images", "foto", "photos"), "VIDEOS": ("video", "videos"),
                "TEMPLATES": ("modelli", "templates"), "PUBLICSHARE": ("pubblici", "public"),
                "HOME": ("home", "cartella home", "cartella personale", "home folder")}


def switched_on(settings) -> bool:
    section = getattr(settings, "desktop_agent", None)
    return getattr(section, "enabled", False) is True and getattr(section, "instant_commands", True) is not False


def plain_owner_request(request) -> bool:
    """A plain message the owner typed in this computer's CarlEgid window: nothing else is ever instant."""
    return not (request.regenerate or request.edit_message_id or request.resume or request.plan_approved
                or request.plan_mode or request.permission_mode == "plan" or request.read_only
                or request.attachment_ids or request.cards or request.arena_attempts or getattr(request, "research", None)
                or request.restricted or request.remote or not request.computer_access or request.autonomous
                or request.channel or request.fixed_tools is not None or request.callback or request.chat_message
                or request.background_task or request.mcp_servers or request.agent or request.agent_definition is not None
                or request.client or request.artifact_id or not isinstance(request.message, str))


def _context(turn):
    """The ToolContext the turn's prepare phase would build for these tools (the fields the desktop path reads)."""
    from engine.agents.tool_choice import toolbox
    from engine.tools.framework.base import ToolContext

    request = turn.request
    blocked = toolbox.blocks(toolbox.policy_for_conversation(turn.services, turn.conversation), "computer_access")
    context = ToolContext(conversation_id=turn.conversation_id, model_name="", services=turn.services, emit=turn.emit,
                          computer_access=request.computer_access and not request.restricted and not blocked,
                          user_id=request.user_id, restricted=request.restricted)
    context.interactive = not (request.autonomous or request.channel or request.restricted
                               or request.fixed_tools is not None)
    context.language = request.language or ""
    return context


def focused_app() -> str:
    """The program holding the keyboard focus (its X11 class and title), "" when unknown."""
    if FOCUS is not None:
        return FOCUS()
    if not os.environ.get("DISPLAY"):
        return ""
    try:
        from engine.tools.desktop import x11

        window = x11.focused_window()
    except Exception:                                  # no libX11, no X server: not a known browser
        return ""
    return f"{window.app} {window.title}" if window is not None else ""


# --------------------------------------------------------------------------- #
# What "apri ..." opens: exactly one app, folder or site, else nothing
# --------------------------------------------------------------------------- #

def _user_dirs() -> dict[str, Path]:
    found = {"HOME": Path.home()}
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "user-dirs.dirs"
    try:
        lines = config.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        hit = re.match(r'^XDG_([A-Z]+)_DIR="(.*)"\s*$', line.strip())
        if hit:
            found[hit.group(1)] = Path(hit.group(2).replace("$HOME", str(Path.home())))
    return found


def folder(name: str, explicit: bool) -> str | None:
    """A known folder ("Documenti", "Downloads", "home"), a path, or (explicit "cartella X") one folder in the home
    whose name is X; None when there is none or more than one."""
    wanted = " ".join(name.split()).casefold()
    if wanted.startswith(("/", "~")):
        path = Path(name.strip()).expanduser()
        return str(path) if path.is_dir() else None
    dirs = _user_dirs()
    for key, words in FOLDER_WORDS.items():
        if wanted in words or (key in dirs and dirs[key].name.casefold() == wanted):
            path = dirs.get(key) or Path.home() / name
            return str(path) if path.is_dir() else None
    if not explicit:
        return None
    try:
        matches = [entry for entry in Path.home().iterdir() if entry.is_dir() and entry.name.casefold() == wanted]
    except OSError:
        return None
    return str(matches[0]) if len(matches) == 1 else None


def what_opens(command: grammar.Command) -> tuple[str, str] | None:
    """(open_url | open_folder | open_app, the address / the folder / the app's name), or None: none or several. An
    app is found by its name in the language the owner used ("la calcolatrice": its Italian name)."""
    if command.open_as == "site":
        target = command.target
        return "open_url", target if target.lower().startswith(("http://", "https://")) else f"https://{target}"
    found = []
    if command.open_as in ("folder", ""):
        path = folder(command.target, command.open_as == "folder")
        if path:
            found.append(("open_folder", path))
    if command.open_as in ("app", ""):
        from engine.tools.desktop import actions, app_lookup

        if actions.desktop_entry(command.target, command.lang):
            found.append(("open_app", command.target))
        elif full := app_lookup.named(command.target, command.lang):     # "Firefox": "Firefox Web Browser"
            found.append(("open_app", full))
    return found[0] if len(found) == 1 else None


# --------------------------------------------------------------------------- #
# The turn
# --------------------------------------------------------------------------- #

def forget(chat_id: str) -> None:
    _LAST.pop(chat_id, None)


async def answer(runner, turn) -> bool:
    """True when this turn was answered here (one instant command, or every step of a desktop request: desk_turn.py),
    no model call; False: the turn goes on to the model (a desktop request's steps left to it: turn.desk_turn)."""
    services, request, chat = turn.services, turn.request, turn.conversation_id
    if getattr(getattr(services.settings, "desktop_agent", None), "enabled", False) is not True:
        return False
    chat_store.bind(services.settings)
    if not chat_store.on(chat) or not plain_owner_request(request):
        return False
    context = _context(turn)
    from engine.tools.desktop import chat_desktop
    from engine.tools.desktop import session as desk

    if chat_desktop.requester_origin(context) != desk.LOCAL_OWNER:
        return False                                   # the model's own desktop tools refuse it, as before
    began = time.monotonic()
    command = grammar.parse(request.message) if switched_on(services.settings) else None
    parse_ms = (time.monotonic() - began) * 1000
    ready = await resolved(command, chat) if command is not None else None
    if ready is not None:
        return await _run(runner, turn, context, ready[0], ready[1], parse_ms)
    from engine.tools.desktop import desk_turn            # a desktop request of several steps, or one for the model
    return await desk_turn.prepare(runner, turn, context, instant=switched_on(services.settings))


async def resolved(command: grammar.Command, chat: str) -> tuple[grammar.Command, tuple[str, str] | None] | None:
    """The command for this moment and what it opens, or None: not sure (the model's)."""
    app = await asyncio.to_thread(focused_app) if command.browser_only or command.kind == "repeat" else ""
    last, last_at = _LAST.get(chat, (None, 0.0))
    command = grammar.resolve(command, grammar.Moment(app=app, last=last, last_at=last_at, now=time.monotonic()))
    if command is None:
        return None
    opened = await asyncio.to_thread(what_opens, command) if command.kind == "open" else None
    if command.kind == "open" and opened is None:
        return None
    return command, opened


def remember(chat: str, command: grammar.Command, result) -> None:
    """The chat's last instant command, for "ancora" (only when it went through)."""
    if result.status in ("done", "guided", "simulated"):
        _LAST[chat] = (command, time.monotonic())


async def _run(runner, turn, context, command: grammar.Command, opened, parse_ms: float) -> bool:
    from engine.core import stream_events
    from engine.tools.desktop import instant_replies, instant_steps

    services, request, chat = turn.services, turn.request, turn.conversation_id
    runner._record_user_message(request, chat)
    await turn.emit(stream_events.history(services.conversations.list_messages(chat), full=False))
    result = await instant_steps.run(command, opened, context, request.message)
    ended = time.monotonic()
    remember(chat, command, result)
    timing = {"kind": command.kind, "mode": result.mode, "status": result.status, "parse_ms": round(parse_ms, 3),
              "to_action_ms": round((result.action_at - turn.started_clock) * 1000, 3) if result.action_at else None,
              "action_ms": round((ended - result.action_at) * 1000, 3) if result.action_at else None,
              "total_ms": round((ended - turn.started_clock) * 1000, 3)}
    TIMINGS.append(timing)
    session = result.session
    if session is not None and getattr(session, "state", "") == "active":
        session.journal.write("instant_command", False, **{("outcome" if key == "status" else key): value
                                                            for key, value in timing.items()})
    logger.info("Instant desktop command %s in %s: %s (%s ms to the input)", command.kind, result.mode or "-",
                result.status, timing["to_action_ms"])
    reply = instant_replies.compose(command, result, opened)
    message = services.conversations.add_message(chat, "assistant", reply)
    await turn.emit(stream_events.message_end(message))
    return True
