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
  /worktree [start|status|merge|discard]   the chat in an isolated git worktree (engine/coding/workspace/
                         chat_worktree.py); merge and discard only after "yes" (the routes need confirm=true).
                         --worktree starts it before the first turn; the end of an ask / run says what to do next
  /rewind [point]        the restore points of the file changes, newest first; with a point, its files go back to
                         before it after "yes" (POST .../checkpoints/{point}/restore)
  /compact               POST .../compact: the conversation summarised now (the messages stay in the history)
  /tasks [stop <id>]     the chat's background tasks (GET /api/chat/{id}/background-tasks) and their state
  /remote [TARGET|off]   the chat on a folder of another computer over SSH (--remote before the first turn):
                         carlegid_cli/remote_folder.py
  /agents-board [id]     the projects run by several agents (GET /api/projects/agents), or one of them as
                         `carlegid project show` prints it: the same ids as the web board, VS Code and ACP. /board
                         is the same unless the chat has a file command or skill named "board": that one wins
  /agents [NAME|off]     GET /api/agents: the custom agents, domain agents and roles (PC-7.3) this user may call;
                         with a name, that agent answers the next messages (as --agent NAME); "off" goes back
"""

from __future__ import annotations

import argparse
from typing import Any, Callable

from carlegid_cli import remote_folder
from carlegid_cli.client import EngineError
from carlegid_cli.render import BOLD, GREEN, RED, YELLOW, terminal_safe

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
  /worktree [start|status|merge|discard]   work in an isolated git worktree, then merge or discard it
  /rewind [point]        the restore points of the file changes; with a point, undo the files from there
  /compact               summarise the conversation now (the messages stay in the history)
  /tasks [stop <id>]     the background tasks of this chat
  /remote [target|off]   work on a folder of another computer (host:/path) over SSH, or on this one again
  /agents-board [id]     the projects run by several agents, or one of them (carlegid project); also /board
                         when the project has no command or skill of that name
  /agents [name|off]     the agents and roles you can call; with a name, it answers your next messages
  /help                  this help
  /quit                  exit (also Ctrl+D)
Input: end a line with \\ to continue it; a line starting with ``` opens a block closed by ```.
Ctrl+C interrupts the current answer."""

NAMES = ("fork", "commands", "worktree", "rewind", "compact", "tasks", "remote", "board", "agents-board",
         "agents")
YES = {"y", "yes", "s", "si", "sì"}
MAX_LISTED = 12                       # files and entries printed in one list (the rest counted)
STATE_MARKS = {"running": ("●", "*"), "exited": ("✓", "+"), "failed": ("✗", "x"), "stopped": ("■", "-")}


# --------------------------------------------------------------------------- #
# Flags of ask / run / chat
# --------------------------------------------------------------------------- #

def add_arguments(common: argparse.ArgumentParser) -> None:
    common.add_argument("--fork-session", dest="fork_session", action="store_true",
                        help="with --resume / --chat / --continue: continue in a fork of that chat (it stays as it is)")
    common.add_argument("--worktree", action="store_true",
                        help="the chat works in an isolated git worktree of its code folder (--project PATH or --cwd)")
    remote_folder.add_arguments(common)            # --remote, --accept-host-key (PC-3.3)


def prepare(session: Any, args: argparse.Namespace) -> bool:
    """--fork-session and --worktree, before the first turn; False = an error was printed."""
    try:
        if getattr(args, "fork_session", False):
            if not session.conversation_id:
                session.error("--fork-session needs the chat to fork: --resume ID, --chat ID or --continue")
                return False
            if not fork(session, ""):
                return False
        if getattr(args, "worktree", False):
            start_worktree(session)
        remote_folder.prepare(session, args, input if session.options.prompter is not None else None)
    except EngineError as exc:
        session.error(exc.detail)
        return False
    return True


def finish(session: Any, args: argparse.Namespace) -> None:
    """After an ask / run with --worktree: the branch, the changed files and how to merge or discard them."""
    if not getattr(args, "worktree", False) or not session.conversation_id:
        return
    try:
        state = session.client.get(f"/api/conversations/{session.conversation_id}/worktree")
    except EngineError as exc:
        session.error(exc.detail)
        return
    if state.get("active"):
        show_worktree(session, state)
        session.info(f"Your folder is untouched. To bring the changes in: carlegid chat --resume "
                     f"{session.conversation_id}, then /worktree merge (or /worktree discard).")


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
        elif name == "worktree":
            self.worktree(argument)
        elif name == "rewind":
            self.rewind(argument)
        elif name == "compact":
            self.compact()
        elif name == "tasks":
            self.tasks(argument)
        elif name in ("board", "agents-board"):
            own = name == "board" and getattr(session, "conversation_id", None)
            if own and self.run_file_command(name, f"/board {argument}".rstrip()):
                return                              # the chat's own command named board wins (/agents-board stays)
            from carlegid_cli import project

            for line in project.board_text(session.client, argument.strip()).splitlines():
                session.info(terminal_safe(line))
        elif name == "agents":
            self.agents(argument)
        elif name == "remote":
            try:
                remote_folder.command(session, argument, self.ask)
            except EngineError as exc:
                session.error(exc.detail)

    def confirm(self, question: str) -> bool:
        try:
            return self.ask(f"{question} Type yes to go on: ").strip().lower() in YES
        except (EOFError, KeyboardInterrupt):
            self.session.out.write("\n")
            return False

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

    # -- worktree -------------------------------------------------------------

    def worktree(self, argument: str) -> None:
        session = self.session
        action = (argument.split() or ["status"])[0].lower()
        if action == "start":
            start_worktree(session)
            return
        conversation_id = session.conversation_id
        if not conversation_id:
            session.info("no chat yet: /worktree start (with a code folder open) or carlegid chat --worktree")
            return
        path = f"/api/conversations/{conversation_id}/worktree"
        state = session.client.get(path)
        if action not in {"status", "merge", "discard"}:
            session.info("usage: /worktree [start|status|merge|discard]")
            return
        if not state.get("active"):
            session.info("this chat is not working in a worktree (/worktree start opens one)")
            return
        show_worktree(session, state)
        if action == "merge":
            if not state.get("change_count"):
                session.info("nothing to merge")
            elif self.confirm(f"Write the {state.get('change_count')} changed files into "
                              f"{state.get('source') or 'your folder'}?"):
                result = session.client.post(f"{path}/merge", {"confirm": True})
                written = result.get("written") or []
                undo = f" (undo: /rewind {result['checkpoint_id']})" if result.get("checkpoint_id") else ""
                session.info(f"{mark(session, 'exited')} merged: {len(written)} files written{undo}", GREEN)
        elif action == "discard":
            if self.confirm("End the worktree? The copy goes to CarlEgid's trash and your folder is not touched."):
                result = session.client.post(f"{path}/discard", {"confirm": True})
                kept = "the branch is kept (it has commits)" if result.get("branch_kept") else "the branch is deleted"
                session.info(f"{mark(session, 'stopped')} worktree ended, the copy is in the trash; {kept}", GREEN)

    # -- restore points ---------------------------------------------------------

    def rewind(self, argument: str) -> None:
        session = self.session
        if not session.conversation_id:
            session.info("no chat yet: nothing to rewind")
            return
        path = f"/api/conversations/{session.conversation_id}/checkpoints"
        points = list(session.client.get(path) or [])
        if not points:
            session.info("no restore points in this chat (a turn makes one when it changes a file)")
            return
        if not argument:
            session.info("Restore points, newest first (/rewind <point> undoes the files from there):", BOLD)
            for point in sorted(points, key=lambda p: p.get("id", 0), reverse=True)[:MAX_LISTED]:
                when = str(point.get("created_at") or "")[:16].replace("T", " ")
                label = " ".join(str(point.get("label") or "").split())[:60]
                session.info(terminal_safe(f"  {point.get('id'):>4}  {when}  {label}  ({files_text(point)})"), "")
            return
        chosen = next((p for p in points if str(p.get("id")) == argument.strip()), None)
        if chosen is None:
            session.info(f"no restore point {argument.strip()} (/rewind lists them)", YELLOW)
            return
        if not self.confirm(f"Bring {files_text(chosen)} back to before point {chosen['id']}? "
                            "The changes of the later turns are undone too."):
            session.info("nothing changed")
            return
        restored = session.client.post(f"{path}/{chosen['id']}/restore", {}).get("restored") or []
        session.info(f"{mark(session, 'exited')} restored {len(restored)} files", GREEN)

    # -- compaction -------------------------------------------------------------

    def compact(self) -> None:
        session = self.session
        if not session.conversation_id:
            session.info("no chat yet: nothing to summarise")
            return
        session.info("summarising the conversation...")
        result = session.client.post(f"/api/conversations/{session.conversation_id}/compact", {})
        ok = bool(result.get("compacted"))
        text = terminal_safe(str(result.get("message") or ("summarised" if ok else "not summarised")))
        session.info(f"{mark(session, 'exited' if ok else 'failed')} {text}", GREEN if ok else YELLOW)

    # -- background tasks -------------------------------------------------------

    def tasks(self, argument: str) -> None:
        session = self.session
        if not session.conversation_id:
            session.info("no chat yet: no background tasks")
            return
        path = f"/api/chat/{session.conversation_id}/background-tasks"
        words = argument.split()
        if words[:1] == ["stop"]:
            if len(words) < 2:
                session.info("usage: /tasks stop <id>")
                return
            result = session.client.post(f"{path}/{words[1]}/stop", {})
            session.info(f"{mark(session, 'stopped')} stopped" if result.get("stopped") else "it was not running")
            return
        tasks = list(session.client.get(path).get("tasks") or [])
        if not tasks:
            session.info("no background tasks in this chat")
            return
        for task in tasks:
            status = str(task.get("status") or "?")
            code = f" (exit code {task['exit_code']})" if task.get("exit_code") is not None else ""
            label = task.get("label") or task.get("kind")
            line = f"  {mark(session, status)} {status:<8} {task.get('id')}  {label}{code}"
            session.info(terminal_safe(line), RED if status == "failed" else "")
            if task.get("output_path"):
                session.info(terminal_safe(f"      output: {task['output_path']}"))

    # -- agents and roles --------------------------------------------------------

    def agents(self, argument: str) -> None:
        """The agents this user may call (custom, domain, roles); a name chooses one, "off" the chat again."""
        session = self.session
        name = argument.strip().lstrip("@").lower()
        if name in {"off", "none"}:
            session.agent = None
            session.info("no agent: CarlEgid answers")
            return
        data = session.client.get("/api/agents" + (f"?conversation_id={session.conversation_id}"
                                                   if session.conversation_id else ""))
        groups = (("custom agent", data.get("agents") or []), ("domain agent", data.get("domain_agents") or []),
                  ("role", data.get("roles") or []))
        known = {str(item.get("name")) for _, items in groups for item in items if isinstance(item, dict)}
        if name:
            if name not in known:
                session.info(f"no agent named {name} here (see /agents)", YELLOW)
                return
            session.agent = name
            session.info(f"{name} answers your next messages (/agents off to stop)", GREEN)
            return
        if not known:
            session.info("no agents to call here")
            return
        for kind, items in groups:
            for item in items:
                if isinstance(item, dict):
                    line = f"  @{item.get('name')}  [{kind}]  {item.get('description') or item.get('label') or ''}"
                    session.info(terminal_safe(line.rstrip()), BOLD if session.agent == item.get("name") else "")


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


def start_worktree(session: Any) -> None:
    conversation_id = session.ensure_conversation()
    state = session.client.post(f"/api/conversations/{conversation_id}/worktree", {})
    session.info(f"{mark(session, 'running')} working in an isolated worktree on branch {state.get('branch') or '?'}; "
                 "your folder is untouched until you merge", GREEN)


def show_worktree(session: Any, state: dict) -> None:
    count = int(state.get("change_count") or 0)
    session.info(terminal_safe(f"worktree: branch {state.get('branch') or '?'} at {state.get('path') or '?'}; "
                               f"{count} files changed"), BOLD)
    for change in (state.get("changes") or [])[:MAX_LISTED]:
        session.info(terminal_safe(f"  {change.get('status', '?'):<9} {change.get('path')}"), "")
    if count > MAX_LISTED:
        session.info(f"  ... and {count - MAX_LISTED} more")


def files_text(point: dict) -> str:
    files = [str(name).replace("\\", "/").rsplit("/", 1)[-1] for name in point.get("files") or []]
    shown = ", ".join(files[:4]) + (f" and {len(files) - 4} more" if len(files) > 4 else "")
    return f"{len(files)} files: {shown}" if files else "no files"


def mark(session: Any, state: str) -> str:
    """A state's symbol next to its word: Unicode on a UTF-8 terminal, else an ASCII one."""
    unicode_mark, ascii_mark = STATE_MARKS.get(state, ("·", "."))
    encoding = str(getattr(session.err, "encoding", "") or "").lower().replace("-", "")
    return unicode_mark if encoding.startswith("utf8") else ascii_mark
