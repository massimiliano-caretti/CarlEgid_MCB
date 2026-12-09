"""
The session commands of the terminal chat (`carlegid chat`) and the session flags of ask / run / chat (PC-2.2, the
workflow parity with Claude Code and Codex: docs/research/2026-12-09-workflow-parity.md). Everything here calls the
engine's own routes, the ones the web interface and VS Code call, so the owner, busy and confirmation checks are the
engine's; nothing here decides a permission.

  /fork [title]          POST /api/conversations/{id}/fork at the last message: the chat goes on in the fork, the
                         original stays as it is (--fork-session does it before the first turn of ask / run / chat)
  /commands              GET /api/conversations/{id}/commands: the file commands, skills and workflows of the chat's
                         folder and of the owner; "/<name> [arguments]" sends one as the message and the engine
                         resolves it (its allowed-tools only narrow the turn, every permission is asked as always).
                         A command of this chat (the list in HELP) keeps its name
"""

from __future__ import annotations

import argparse
from typing import Any, Callable

from carlegid_cli.client import EngineError
from carlegid_cli.render import GREEN, terminal_safe

HELP = """Commands:
  /new                   start a new chat
  /list                  list the recent chats
  /switch <id|number>    continue another chat (id, id prefix or number from /list)
  /fork [title]          continue in a new chat from the last answer (this chat stays as it is)
  /project <name|path>   code folder of this computer, or a CarlEgid project ("/project off" closes it)
  /model [name]          show the models or choose one ("auto" = CarlEgid chooses)
  /effort auto|fast|normal|deep|heavy
  /continue              resume the work interrupted by a shutdown (also: write "continue")
  /dismiss               forget the interrupted work of this chat
{plan}  /commands              the file commands and skills of the project and yours; /<name> [arguments] runs one
  /help                  this help
  /quit                  exit (also Ctrl+D)
Input: end a line with \\ to continue it; a line starting with ``` opens a block closed by ```.
Ctrl+C interrupts the current answer."""

NAMES = ("fork", "commands")
STATE_MARKS = {"running": ("●", "*"), "exited": ("✓", "+"), "failed": ("✗", "x"), "stopped": ("■", "-")}


# --------------------------------------------------------------------------- #
# Flags of ask / run / chat
# --------------------------------------------------------------------------- #

def add_arguments(common: argparse.ArgumentParser) -> None:
    common.add_argument("--fork-session", dest="fork_session", action="store_true",
                        help="with --resume / --chat / --continue: continue in a fork of that chat (it stays as it is)")


def prepare(session: Any, args: argparse.Namespace) -> bool:
    """--fork-session, before the first turn; False = an error was printed."""
    try:
        if getattr(args, "fork_session", False):
            if not session.conversation_id:
                session.error("--fork-session needs the chat to fork: --resume ID, --chat ID or --continue")
                return False
            if not fork(session, ""):
                return False
    except EngineError as exc:
        session.error(exc.detail)
        return False
    return True


# --------------------------------------------------------------------------- #
# The commands of the chat
# --------------------------------------------------------------------------- #

class SessionCommands:
    """The REPL's session commands; `ask` asks a yes / no question in the terminal (False on end of input)."""

    def __init__(self, session: Any, ask: Callable[[str], str]):
        self.session = session
        self.ask = ask

    def handles(self, name: str) -> bool:
        return name in NAMES

    def run(self, name: str, argument: str) -> None:
        session = self.session
        if name == "fork":
            fork(session, argument)
        elif name == "commands":
            self.list_commands()

    # -- file commands and skills -----------------------------------------------

    def catalogue(self) -> list[dict]:
        session = self.session
        conversation_id = session.ensure_conversation()        # the list belongs to the chat's folder
        return list(session.client.get(f"/api/conversations/{conversation_id}/commands").get("commands") or [])

    def list_commands(self) -> None:
        entries = self.catalogue()
        if not entries:
            self.session.info("no file commands or skills here (.claude/commands, .agents/skills... of the project "
                              "or of your home folder)")
            return
        for entry in entries:
            hint = f" {entry['argument_hint']}" if entry.get("argument_hint") else ""
            kind = f"[{entry.get('kind', '?')}, {entry.get('source', '?')}]"
            line = f"  /{entry.get('name')}{hint}  {kind}  {entry.get('description') or ''}"
            self.session.info(terminal_safe(line.rstrip()), "")

    def run_file_command(self, name: str, line: str) -> bool:
        """'/<name> ...' when the chat's catalogue has it: sent as the message, resolved by the engine. False = none."""
        try:
            entries = self.catalogue()
        except EngineError:                       # an older engine without the list: the name stays unknown
            return False
        if not any(str(entry.get("name", "")).lower() == name for entry in entries):
            return False
        try:
            self.session.send(line)
        except KeyboardInterrupt:
            self.session.info("interrupted")
        return True



# --------------------------------------------------------------------------- #
# Shared by the flags and the commands
# --------------------------------------------------------------------------- #

def fork(session: Any, title: str) -> bool:
    """The chat goes on in a fork made at its last message; False = nothing to fork (said)."""
    if not session.conversation_id:
        session.info("no chat yet: nothing to fork")
        return False
    conversation = session.client.get_conversation(session.conversation_id)
    messages = [m for m in conversation.get("messages") or [] if m.get("id") and m.get("role") in {"user", "assistant"}]
    if not messages:
        session.error("this chat has no messages to fork yet")
        return False
    body: dict[str, Any] = {"message_id": messages[-1]["id"]}
    if title.strip():
        body["title"] = title.strip()
    forked = session.client.post(f"/api/conversations/{session.conversation_id}/fork", body)
    source, session.conversation_id = session.conversation_id, forked["id"]
    session.remember()                                         # --continue goes on in the fork
    copied = forked.get("copied", len(messages))
    session.info(terminal_safe(f"{mark(session, 'exited')} forked: chat {forked['id']} ({copied} messages); "
                               f"chat {source} stays as it is"), GREEN)
    return True


def mark(session: Any, state: str) -> str:
    """A state's symbol next to its word: Unicode on a UTF-8 terminal, else an ASCII one."""
    unicode_mark, ascii_mark = STATE_MARKS.get(state, ("·", "."))
    encoding = str(getattr(session.err, "encoding", "") or "").lower().replace("-", "")
    return unicode_mark if encoding.startswith("utf8") else ascii_mark
