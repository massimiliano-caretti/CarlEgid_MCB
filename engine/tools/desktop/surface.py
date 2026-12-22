"""
The same desktop session from every surface (DESK-14): the owner's `carlegid desktop ...` commands (the CLI, through
the owner's routes of engine/api/routes/system/desktop_capture.py) and the optional local interface for external
clients (surface_clients.py: loopback only, a token per client, the scopes the owner granted) run the SAME commands on
the SAME chat session as the chat: session.py, the mode the owner picked, gate.py, the trusted cards (confirm.py), the
per-program cards (app_grants.py), the journal and the stop switch (stop.py). Imported on use only (those routes, with
desktop_agent.enabled on), never at start-up. No model-facing tool is added: CarlEgid's own model is unchanged.

  run(settings, chat, command, arguments, caller)   one command -> its answer (a dict); Refused(status, why) else
  COMMANDS     doctor start status pause resume stop observe locate act annotate verify history
  Caller       OWNER (the CarlEgid interface, the CLI from this computer): what the Desktop chip and the mode picker
               may do. CLIENT (an external client): only what its scopes grant (surface_clients.py), and NEVER: turn the
               chip on, pick the mode, resume a pause or a stop. No command approves a card: a card is answered only
               by the local owner at the CarlEgid window (confirm.route_check), from no surface of this module
  start        OWNER: the chat's chip on (session.set_chat: the owner's explicit resume of a stopped desktop, as the
               chip) and, given, the mode (chat_mode.set_mode: Direct only where it is offered). CLIENT: attaches to a
               chat whose chip the owner turned on, never turns it on (refused otherwise)
  pause        the priority stop of the chat's session (or of the desktop when none runs): every input refused until
               the OWNER resumes; anyone allowed to talk to the desktop may pause it
  resume       OWNER only: the stopped desktops re-armed (the chip stays as it is)
  stop         the chat's chip off: its session stops at once (inputs released), no new one starts
  status       the chip, the mode, the session, the pause and who made it, the last step, its verdict, what waits
  history      the chat's journal lines (kinds, targets, verdicts: never a typed text, never a screen)
  observe / locate / verify / act / annotate: surface_steps.py
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from engine.tools.desktop import chat_desktop, chat_mode, chat_store
from engine.tools.desktop import modes as desktop_modes
from engine.tools.desktop import session as desk
from engine.tools.desktop import stop as desktop_stop
from engine.tools.desktop.session_claim import desktop_identity
from engine.tools.desktop.session_journal import SUFFIX, read

COMMANDS = ("doctor", "start", "status", "pause", "resume", "stop", "observe", "locate", "act", "annotate", "verify",
            "history")
READING = frozenset({"doctor", "status", "observe", "locate", "verify", "history"})
NEEDS_CHIP = frozenset({"observe", "locate", "verify", "act", "annotate"})
OWNER, CLIENT = "owner", "client"
HISTORY_DEFAULT, HISTORY_MAX = 50, 500
JOURNALS_LOOKED_AT = 20                   # the chat's most recent journals read for its history and status
TAIL_BYTES = 65536
HISTORY_FIELDS = ("t", "status", "step", "kind", "summary", "verdict", "detail", "reason", "via", "command",
                  "action", "target", "mode", "card", "risk", "app", "allowed")
ONLY_OWNER_RESUMES = ("only the owner resumes a paused or stopped desktop (the Desktop chip in the CarlEgid window, or "
                      "`carlegid desktop resume` in their own terminal): no client or secondary agent does")
ONLY_OWNER_STARTS = ("only the owner turns Desktop on for a chat and picks its mode (the Desktop chip and the picker "
                     "in the CarlEgid window, or `carlegid desktop start`): a client attaches to a chat already on")
CHIP_OFF = ("the Desktop chip of this chat is off: the owner turns it on (Desktop in the chat's top bar, or "
            "`carlegid desktop start`)")
BUSY = "the chat's turn is using the desktop now: try again when it ends (or pause it)"

_PAUSED: dict[str, dict] = {}             # desktop -> who paused it (cleared by the owner's resume)
_ANNOTATIONS: dict[str, dict] = {}        # chat id -> its latest annotation (shown by status)


class Refused(Exception):
    """A command that may not run: the HTTP status, why (English), a short code."""

    def __init__(self, status: int, why: str, code: str = "refused"):
        super().__init__(why)
        self.status, self.why, self.code = status, why, code


@dataclass(frozen=True)
class Caller:
    kind: str = OWNER                     # OWNER | CLIENT
    name: str = "cli"                     # cli | interface | the client's name
    client_id: str = ""

    @property
    def label(self) -> str:
        return self.name if self.kind == OWNER else f"client {self.name}"


def desktop() -> str:
    """The desktop of the chat sessions (chat_desktop.ENV: None = this one; the tests and the simulation name another)."""
    return desktop_identity(chat_desktop.ENV)


def context(settings, chat: str, goal: str = ""):
    """What chat_desktop's session and phases read of a turn: the chat, the settings, the owner's own (interactive,
    main-agent) request. Its permissions answer nothing: no card is ever approved from a surface (surface_steps.py
    takes the confirmation away from every step)."""
    from types import SimpleNamespace

    async def emit(_event) -> None:
        return None
    messages = [{"role": "user", "content": goal}]
    services = SimpleNamespace(settings=settings, permissions=None,
                               conversations=SimpleNamespace(list_messages=lambda _chat: messages))
    return SimpleNamespace(conversation_id=chat, services=services, interactive=True, restricted=False,
                           computer_access=True, delegation_depth=0, agent_label=None, emit=emit, user_updates=None)


def busy(chat: str) -> bool:
    """A turn of the chat holds its session now (a surface step never interleaves with the chat's own)."""
    running = desk._SESSIONS.get(chat)
    return running is not None and running.state == desk.ACTIVE


# --------------------------------------------------------------------------- #
# The dispatcher
# --------------------------------------------------------------------------- #

async def run(settings, chat: str, command: str, arguments: dict | None, caller: Caller) -> dict:
    if command not in COMMANDS:
        raise Refused(422, f"unknown desktop command {command!r}", "unknown")
    chat_store.bind(settings)
    arguments = dict(arguments or {})
    if command in NEEDS_CHIP and not desk.chat_on(chat):
        raise Refused(409, CHIP_OFF, "chip_off")
    if command in ("observe", "locate", "verify", "act", "annotate"):
        from engine.tools.desktop import surface_steps

        answer = await getattr(surface_steps, command)(settings, chat, arguments, caller)
    else:
        answer = await _HANDLERS[command](settings, chat, arguments, caller)
    return {"command": command, "chat_id": chat, **answer}


async def _doctor(settings, _chat: str, _arguments: dict, _caller: Caller) -> dict:
    """What this computer offers the desktop agent now (cheap checks only: nothing is captured or sent)."""
    section = settings.desktop_agent
    env = chat_desktop.ENV
    import os

    seen = os.environ if env is None else env
    session_kind = "wayland" if desktop_modes.wayland(seen) else ("x11" if seen.get("DISPLAY") else "none")
    try:
        from engine.tools.desktop import backends

        backend = backends.desktop_backend()
    except Exception as exc:                          # no display, no input program: said, never raised
        backend = f"unavailable: {exc}"[:200]
    direct = desktop_modes.direct_refusal(section, env)
    return {"status": "ok", "desktop": desktop(), "session_kind": session_kind, "input_backend": backend,
            "direct": "offered" if not direct else direct,
            "double_escape": bool(getattr(section, "double_escape", False)
                                  and desktop_stop.escape_watcher_supported()),
            "client_interface": getattr(section, "client_interface", False) is True,
            "ask_per_app": getattr(section, "ask_per_app", True) is not False,
            "modes": list(desktop_modes.MODES), "commands": list(COMMANDS)}


async def _start(settings, chat: str, arguments: dict, caller: Caller) -> dict:
    mode = str(arguments.get("mode") or "")
    if caller.kind != OWNER:
        if mode:
            raise Refused(403, ONLY_OWNER_STARTS, "owner_only")
        if not desk.chat_on(chat):
            raise Refused(403, ONLY_OWNER_STARTS, "owner_only")
        if _tripped() is not None:
            raise Refused(403, ONLY_OWNER_RESUMES, "owner_only")
        return status_of(settings, chat)              # attached: nothing changed
    if mode and mode not in desktop_modes.MODES:
        raise Refused(422, f"unknown desktop mode {mode!r}", "unknown_mode")
    desk.set_chat(chat, True)                         # the owner's chip: also his explicit resume of a stop
    _PAUSED.clear()
    if mode:
        try:
            chat_mode.set_mode(chat, mode, settings.desktop_agent, env=chat_desktop.ENV)
        except desk.SessionRefused as exc:
            raise Refused(409, str(exc), "mode_refused") from None
    return status_of(settings, chat)


async def _pause(settings, chat: str, _arguments: dict, caller: Caller) -> dict:
    """The priority stop: never waits for a model, a card or a turn; held until the owner resumes."""
    where = desktop()
    switch = desktop_stop.switch_for(where)
    if switch.tripped is None:
        _PAUSED[where] = {"by": caller.label, "kind": caller.kind, "at": round(time.time(), 3)}
    running = desk._SESSIONS.get(chat)
    if running is not None and running.state == desk.ACTIVE:
        running.journal.write("surface", via=caller.label[:80], command="pause")
        running.stop("pause", f"paused by {caller.label}")
    else:
        switch.trip("pause")
    return status_of(settings, chat)


async def _resume(settings, chat: str, _arguments: dict, caller: Caller) -> dict:
    if caller.kind != OWNER:
        raise Refused(403, ONLY_OWNER_RESUMES, "owner_only")
    desktop_stop.rearm_all()                          # the owner's explicit resume, never automatic
    _PAUSED.clear()
    return status_of(settings, chat)


async def _stop(settings, chat: str, _arguments: dict, caller: Caller) -> dict:
    running = desk._SESSIONS.get(chat)
    if running is not None and running.state == desk.ACTIVE:
        running.journal.write("surface", via=caller.label[:80], command="stop")
        _PAUSED.setdefault(running.desktop, {"by": caller.label, "kind": caller.kind, "at": round(time.time(), 3)})
    desk.set_chat(chat, False)                        # its session stops at once; no new one until the owner
    return status_of(settings, chat)


async def _status(settings, chat: str, _arguments: dict, _caller: Caller) -> dict:
    return status_of(settings, chat)


async def _history(settings, chat: str, arguments: dict, _caller: Caller) -> dict:
    try:
        limit = max(1, min(HISTORY_MAX, int(arguments.get("limit") or HISTORY_DEFAULT)))
    except (TypeError, ValueError):
        raise Refused(422, "limit must be a number", "bad_arguments") from None
    lines = [{key: record[key] for key in HISTORY_FIELDS if key in record}
             for record in journal_records(settings, chat)]
    return {"status": "ok", "lines": lines[-limit:], "total": len(lines)}


_HANDLERS = {"doctor": _doctor, "start": _start, "status": _status, "pause": _pause, "resume": _resume,
             "stop": _stop, "history": _history}


# --------------------------------------------------------------------------- #
# Status (the console view reads it every second)
# --------------------------------------------------------------------------- #

def _tripped():
    switch = desktop_stop._SWITCHES.get(desktop())    # never creates one: a status changes nothing
    return switch.tripped if switch is not None else None


def _journals(settings, chat: str) -> list[Path]:
    """The chat's journals, oldest first: its running or resumable session's, else the latest that name the chat."""
    folder = desk.agent_folder(settings) / "journal"
    if not folder.is_dir():
        return []
    try:
        paths = sorted(folder.glob(f"*{SUFFIX}"), key=lambda path: path.stat().st_mtime)[-JOURNALS_LOOKED_AT:]
    except OSError:
        return []
    mine = []
    for path in paths:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                first = handle.readline()
        except OSError:
            continue
        if f'"chat": "{chat}"' in first or f'"chat":"{chat}"' in first:
            mine.append(path)
    return mine


def journal_records(settings, chat: str) -> list[dict]:
    records: list[dict] = []
    for path in _journals(settings, chat):
        try:
            records += read(path)
        except OSError:
            continue
    return records


def _tail(settings, chat: str) -> list[dict]:
    """The last records of the chat's latest journal (a bounded read: the console asks every second)."""
    paths = _journals(settings, chat)
    if not paths:
        return []
    import json

    try:
        with paths[-1].open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - TAIL_BYTES))
            raw = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    found = []
    for line in raw.splitlines()[1 if size > TAIL_BYTES else 0:]:
        try:
            found.append(json.loads(line))
        except ValueError:
            continue
    return found


def _waiting(chat: str) -> str:
    """A card of this chat waiting for the owner, in words ("" = none)."""
    import sys

    confirm = sys.modules.get("engine.tools.desktop.confirm")
    if confirm is None:
        return ""
    for card in list(confirm.BROKER.cards.values()):
        if card.chat_id == chat and card.state == confirm.PENDING:
            return f"waiting for the owner's confirmation in the CarlEgid window: {card.action} -> {card.target}"
    return ""


def status_of(settings, chat: str) -> dict:
    state = chat_mode.chat_state(chat, settings.desktop_agent, env=chat_desktop.ENV)
    tripped = _tripped()
    paused = None
    if tripped is not None:
        who = _PAUSED.get(desktop(), {})
        paused = {"source": tripped.source, "by": who.get("by", tripped.source), "kind": who.get("kind", OWNER),
                  "at": who.get("at"), "resume": ONLY_OWNER_RESUMES}
    target = verdict = last_status = ""
    for record in _tail(settings, chat):
        if record.get("status") in ("intent", "surface") and (record.get("summary") or record.get("target")):
            target = str(record.get("target") or record.get("summary") or "")[:200]
        if record.get("verdict"):
            verdict = str(record["verdict"])
        if record.get("status") in ("done", "failed", "simulated", "guided", "stale", "confirm_refused",
                                    "injection_refused", "cancelled_not_run"):
            last_status = str(record["status"])
        if record.get("status") == "surface" and record.get("outcome"):
            last_status = str(record["outcome"])
    waiting = _waiting(chat)
    nxt = waiting or ("paused: nothing is sent until the owner resumes" if paused else
                      ("Desktop is off in this chat" if not state.get("on") else "ready for the next step"))
    return {"status": "ok", **state, "mode_label": desktop_modes.LABELS.get(state.get("mode", ""), ""),
            "paused": paused, "target": target, "last_status": last_status, "last_verdict": verdict, "next": nxt,
            "annotation": _ANNOTATIONS.get(chat), "busy": busy(chat)}


def forget() -> None:
    """Tests: no pause, no annotation remembered."""
    _PAUSED.clear()
    _ANNOTATIONS.clear()
