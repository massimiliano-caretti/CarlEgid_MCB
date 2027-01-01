"""
One message to Claude Code or Codex through their own command-line programs, and the agent's answer.

  modes    chat  into the named chat (`claude -p --resume <id>`, `codex exec resume <id>`): the exchange stays in it,
                 and the owner sees it when the chat is opened again. Refused for a chat open in a window: that
                 window would never show the message, and its next turn would split the conversation.
           fork  a new chat with the named chat's whole history (`--resume <id> --fork-session`, `codex exec fork`):
                 the original is never touched. The way to talk to a chat that is open.
           new   a fresh chat in a folder; kept only with keep=true (else `--no-session-persistence` /
                 `--ephemeral`: nothing left behind). The relay's drafting step uses it.
  rights   read-only unless agent_bridge.allow_edits: Claude gets Read / Grep / Glob only (dontAsk: anything else is
           refused, never asked), Codex the read-only sandbox with approvals "never". With allow_edits Claude may also
           edit files (acceptEdits; never Bash) and Codex works in its workspace-write sandbox. Never the agents'
           "bypass" modes.
  process  the program is run directly (no shell), in the chat's own folder, the prompt on stdin (never on the
           command line, where `ps` would show it), with a minimal environment (none of CarlEgid's variables or
           secrets), in its own process group stopped whole at the timeout; the events stream in (live progress).
  guards   (refusal()) the message's size, the chat open or being written, max_sends_per_hour per chat, the relay
           streak (max_relay_streak bridge messages in a row without the owner typing there: two agents never talk
           on and on by themselves), the folder present. One message at a time per chat, two at a time in all.
  log      <data>/agent_bridge/sent.jsonl: when, which agent, mode, chat, size, SHA-256, outcome, seconds, cost. Never
           the text.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import hashlib
import json
import os
import shutil
import signal
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from engine.integrations.agent_bridge import chats as chat_store
from engine.integrations.agent_bridge.transcripts import BRIDGE_MARK, Chat, lines_backward, one_line
from engine.core.platform import spawn

MODES = ("chat", "fork", "new")
CLAUDE_READ_TOOLS = "Read,Grep,Glob"
CLAUDE_EDIT_TOOLS = "Read,Grep,Glob,Edit,Write,MultiEdit,NotebookEdit"
USER_BINS = ("~/.npm-global/bin", "~/.local/bin")
CODEX_EXTENSIONS = "~/.vscode/extensions"
WRITING_S = 5.0                              # a chat changed this recently is being written: not now
STOP_GRACE_S = 5.0
STDERR_TAIL = 6000
LINE_LIMIT = 32 * 1024 * 1024
LOG_BUDGET = 2 * 1024 * 1024
KEEP_ENV = ("HOME", "USER", "LOGNAME", "PATH", "LANG", "LANGUAGE", "TZ", "SHELL", "TMPDIR", "XDG_RUNTIME_DIR",
            "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "HTTPS_PROXY", "HTTP_PROXY",
            "NO_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "no_proxy", "all_proxy", "SSL_CERT_FILE",
            "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "REQUESTS_CA_BUNDLE")
AGENT_ENV = {"claude": ("ANTHROPIC_", "CLAUDE_CONFIG_DIR"), "codex": ("CODEX_HOME", "OPENAI_BASE_URL")}

_locks: dict[int, tuple[dict[str, asyncio.Lock], asyncio.Semaphore]] = {}
AT_ONCE = 2


def _guards() -> tuple[dict[str, asyncio.Lock], asyncio.Semaphore]:
    """The per-chat locks and the global limit of the running event loop (asyncio primitives belong to one loop)."""
    loop = id(asyncio.get_running_loop())
    if loop not in _locks:
        _locks.clear()                       # a new loop (a restart, a test): the old loop's primitives are dead
        _locks[loop] = ({}, asyncio.Semaphore(AT_ONCE))
    return _locks[loop]


@dataclass
class Outcome:
    ok: bool
    reply: str = ""
    error: str = ""
    chat_id: str = ""                        # the chat the exchange is in (the fork's or the new chat's id)
    seconds: float = 0.0
    cost_usd: float | None = None
    steps: list[str] = field(default_factory=list)   # what the agent did, one short line each


# --------------------------------------------------------------------------- #
# Programs and environment
# --------------------------------------------------------------------------- #

def binary(settings: Any, agent: str) -> str | None:
    """The agent's program: the configured path, else the PATH and the user folders; Codex also inside the newest VS
    Code extension (openai.chatgpt-*/bin/<platform>/codex)."""
    configured = str((getattr(chat_store.section(settings), "binaries", None) or {}).get(agent) or "").strip()
    if configured:
        path = Path(configured).expanduser()
        return str(path) if path.is_file() and os.access(path, os.X_OK) else None
    found = shutil.which(agent)
    if found:
        return found
    for folder in USER_BINS:
        path = Path(folder).expanduser() / agent
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    if agent == "codex":
        candidates = sorted(Path(CODEX_EXTENSIONS).expanduser().glob("openai.chatgpt-*/bin/*/codex"),
                            key=lambda path: path.stat().st_mtime if path.exists() else 0, reverse=True)
        for path in candidates:
            if os.access(path, os.X_OK):
                return str(path)
    return None


def environment(settings: Any, agent: str) -> dict[str, str]:
    """The child's environment: the basics, the agent's own variables, nothing of CarlEgid's."""
    prefixes = AGENT_ENV[agent]
    env = {key: value for key, value in os.environ.items()
           if key in KEEP_ENV or key.startswith("LC_") or any(key.startswith(prefix) for prefix in prefixes)}
    extra = [str(Path(folder).expanduser()) for folder in USER_BINS]
    env["PATH"] = os.pathsep.join([*(env.get("PATH") or "/usr/local/bin:/usr/bin:/bin").split(os.pathsep), *extra])
    env.update({"TERM": "dumb", "NO_COLOR": "1", "CI": "1"})
    home = chat_store.home_of(settings, agent)
    if agent == "claude" and home != Path("~/.claude").expanduser():
        env["CLAUDE_CONFIG_DIR"] = str(home)
    if agent == "codex" and home != Path("~/.codex").expanduser():
        env["CODEX_HOME"] = str(home)
    return env


def compose(text: str, relayed_from: str = "") -> str:
    """The message as sent: the bridge's mark first (the receiver knows its origin; the streak guard counts it)."""
    origin = f" · a reply written by {relayed_from} to your last messages" if relayed_from else ""
    return f"{BRIDGE_MARK} · sent on the owner's request{origin}]\n\n{text.strip()}"


def _model(settings: Any, agent: str) -> str:
    return str((getattr(chat_store.section(settings), "models", None) or {}).get(agent) or "").strip()


def claude_argv(program: str, settings: Any, mode: str, chat_id: str, keep: bool, name: str) -> list[str]:
    edits = bool(getattr(chat_store.section(settings), "allow_edits", False))
    argv = [program, "-p", "--output-format", "stream-json", "--verbose",
            "--permission-mode", "acceptEdits" if edits else "dontAsk",
            "--allowedTools", CLAUDE_EDIT_TOOLS if edits else CLAUDE_READ_TOOLS, "--disallowedTools", "Bash"]
    if mode in ("chat", "fork"):
        argv += ["--resume", chat_id]
    if mode == "fork":
        argv += ["--fork-session"]
    if mode == "new" and not keep:
        argv += ["--no-session-persistence"]
    if name and (mode == "fork" or keep):
        argv += ["--name", name]
    if _model(settings, "claude"):
        argv += ["--model", _model(settings, "claude")]
    return argv


def codex_argv(program: str, settings: Any, mode: str, chat_id: str, keep: bool, last_message: Path) -> list[str]:
    edits = bool(getattr(chat_store.section(settings), "allow_edits", False))
    options = ["-c", f'sandbox_mode="{"workspace-write" if edits else "read-only"}"', "-c", 'approval_policy="never"',
               "--skip-git-repo-check", "--json", "-o", str(last_message)]
    if _model(settings, "codex"):
        options += ["-m", _model(settings, "codex")]
    if mode == "chat":
        return [program, "exec", "resume", *options, chat_id, "-"]
    if mode == "fork":
        return [program, "exec", "fork", *options, chat_id, "-"]
    return [program, "exec", *options, *([] if keep else ["--ephemeral"]), "-"]


# --------------------------------------------------------------------------- #
# The events of the two programs
# --------------------------------------------------------------------------- #

def _step_of_tool(name: str, arguments: Any) -> str:
    arguments = arguments if isinstance(arguments, dict) else {}
    what = next((str(arguments[key]) for key in ("file_path", "path", "pattern", "command", "query", "url")
                 if arguments.get(key)), "")
    return one_line(f"{name} {what}".strip(), 120)


class Events:
    """What the stream told: the reply, the chat's id, the cost, the error, the steps (for the live progress)."""

    def __init__(self, agent: str, on_step: Callable[[str], None] | None):
        self.agent, self.on_step = agent, on_step
        self.reply, self.chat_id, self.error, self.cost = "", "", "", None
        self.steps: list[str] = []
        self.texts: list[str] = []

    def _step(self, text: str) -> None:
        if text and len(self.steps) < 200:
            self.steps.append(text)
            if self.on_step:
                self.on_step(text)

    def feed(self, line: str) -> None:
        try:
            item = json.loads(line)
        except ValueError:
            return
        if not isinstance(item, dict):
            return
        (self._claude if self.agent == "claude" else self._codex)(item)

    def _claude(self, item: dict) -> None:
        kind = item.get("type")
        if item.get("session_id") and not self.chat_id:
            self.chat_id = str(item["session_id"])
        if kind == "assistant":
            content = (item.get("message") or {}).get("content") if isinstance(item.get("message"), dict) else None
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    self._step(_step_of_tool(str(block.get("name") or "tool"), block.get("input")))
                elif isinstance(block, dict) and block.get("type") == "text" and str(block.get("text") or "").strip():
                    self.texts.append(str(block["text"]).strip())
        elif kind == "result":
            self.chat_id = str(item.get("session_id") or self.chat_id)
            if isinstance(item.get("total_cost_usd"), (int, float)):
                self.cost = float(item["total_cost_usd"])
            if item.get("is_error") or str(item.get("subtype") or "success") != "success":
                self.error = one_line(str(item.get("result") or item.get("subtype") or "the answer failed"), 600)
            else:
                self.reply = str(item.get("result") or "")

    def _codex(self, item: dict) -> None:
        kind = str(item.get("type") or "")
        if kind == "thread.started" and item.get("thread_id"):
            self.chat_id = str(item["thread_id"])
        thing = item.get("item") if isinstance(item.get("item"), dict) else {}
        if kind == "item.started" and thing.get("type") == "command_execution":
            self._step(one_line(f"$ {thing.get('command') or ''}", 120))
        elif kind == "item.completed" and thing.get("type") == "agent_message" and str(thing.get("text") or "").strip():
            self.texts.append(str(thing["text"]).strip())
        elif kind == "item.completed" and thing.get("type") == "file_change":
            changes = thing.get("changes") if isinstance(thing.get("changes"), list) else []
            self._step(one_line("edit " + ", ".join(str(change.get("path")) for change in changes
                                                     if isinstance(change, dict)), 120))
        elif kind in ("turn.failed", "error"):
            error = item.get("error") if isinstance(item.get("error"), dict) else item
            self.error = one_line(str(error.get("message") or kind), 600)


# --------------------------------------------------------------------------- #
# Running a program
# --------------------------------------------------------------------------- #

async def _stop(process: asyncio.subprocess.Process) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, sig)
        try:
            await asyncio.wait_for(process.wait(), STOP_GRACE_S)
            return
        except asyncio.TimeoutError:
            continue


async def run_program(argv: list[str], cwd: Path, prompt: str, env: dict[str, str], timeout_s: float,
                      events: Events) -> tuple[int | None, str, bool]:
    """(the exit code, the end of stderr, timed out): the prompt on stdin, the events fed as they come."""
    process = await spawn.start(
        *argv, cwd=str(cwd), env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, start_new_session=True, limit=LINE_LIMIT)
    tail: collections.deque[bytes] = collections.deque()
    tail_size = 0

    async def errors() -> None:
        nonlocal tail_size
        assert process.stderr is not None
        while chunk := await process.stderr.read(65536):
            tail.append(chunk)
            tail_size += len(chunk)
            while tail_size > STDERR_TAIL and len(tail) > 1:
                tail_size -= len(tail.popleft())

    async def output() -> None:
        assert process.stdout is not None
        while True:
            try:
                line = await process.stdout.readline()
            except (asyncio.LimitOverrunError, ValueError):
                await process.stdout.read(LINE_LIMIT)          # an oversized event: skipped
                continue
            if not line:
                return
            events.feed(line.decode("utf-8", "replace"))

    async def feed() -> None:
        assert process.stdin is not None
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            process.stdin.write(prompt.encode("utf-8"))
            await process.stdin.drain()
            process.stdin.close()

    timed_out = False
    try:
        await asyncio.wait_for(asyncio.gather(feed(), output(), errors(), process.wait()), timeout_s)
    except asyncio.TimeoutError:
        timed_out = True
        await _stop(process)
    except asyncio.CancelledError:
        await _stop(process)                               # the owner pressed Stop: the agent stops too
        raise
    return process.returncode, b"".join(tail).decode("utf-8", "replace")[-STDERR_TAIL:], timed_out


# --------------------------------------------------------------------------- #
# Guards and log
# --------------------------------------------------------------------------- #

def log_path(data_dir: Path) -> Path:
    return Path(data_dir) / "agent_bridge" / "sent.jsonl"


def sent_last_hour(data_dir: Path, chat_id: str) -> int:
    path, since, count = log_path(data_dir), time.time() - 3600, 0
    if not path.is_file():
        return 0
    for line in lines_backward(path, LOG_BUDGET):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if float(item.get("at") or 0) < since:
            break
        count += item.get("chat") == chat_id
    return count


def write_log(data_dir: Path, record: dict) -> None:
    path = log_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)


def refusal(settings: Any, data_dir: Path, agent: str, mode: str, chat: Chat | None, text: str,
            internal: bool = False) -> str:
    """Why this message cannot go now ("" = it can). internal: the relay's drafting prompt (CarlEgid's own text
    around the transcript, bounded by max_read_chars), not held to max_send_chars."""
    options = chat_store.section(settings)
    if mode not in MODES:
        return f"unknown mode {mode!r}: chat, fork or new"
    if not text.strip():
        return "the message is empty"
    limit = int(getattr(options, "max_send_chars", 20000))
    if internal:
        limit = int(getattr(options, "max_read_chars", 40000)) + limit
    if len(text) > limit:
        return f"the message has {len(text)} characters: at most {limit} (agent_bridge.max_send_chars)"
    if mode == "new":
        return ""
    if chat is None:
        return "no chat named: give the chat's name or id (or mode new)"
    if chat.agent != agent:
        return f"«{chat.title}» is a {chat_store.LABELS[chat.agent]} chat, not a {chat_store.LABELS[agent]} one"
    if mode == "chat" and chat.open:
        return (f"«{chat.title}» is open in a window: a message written into it would not appear there, and the "
                "window's next turn would split the conversation. Close that chat's tab first, or use mode fork (a "
                "new chat with the same history; the original is not touched)")
    if mode == "chat" and chat_store.age_s(chat) < WRITING_S:
        return f"«{chat.title}» is being written right now: try again in a few seconds"
    if mode == "chat":
        hourly = int(getattr(options, "max_sends_per_hour", 20))
        if sent_last_hour(data_dir, chat.id) >= hourly:
            return f"{hourly} messages already went to «{chat.title}» in the last hour (agent_bridge.max_sends_per_hour)"
        streak, most = chat_store.bridge_streak(chat_store.last_messages(settings, chat, 40)), \
            int(getattr(options, "max_relay_streak", 6))
        if streak >= most:
            return (f"the last {streak} messages of «{chat.title}» all came through the bridge, none typed by the "
                    "owner: the owner has to write in that chat before the bridge writes there again "
                    "(agent_bridge.max_relay_streak)")
    return ""


def folder_for(chat: Chat | None, folder: str) -> tuple[Path | None, str]:
    """The folder the agent runs in: the chat's own (Claude finds a session only from its folder), else `folder`."""
    raw = (chat.cwd if chat is not None and chat.cwd else "") or folder
    if not raw:
        return None, "no folder: the chat records none; give one"
    path = Path(raw).expanduser()
    if not path.is_dir():
        return None, f"the folder {path} does not exist (the chat's project was moved or deleted)"
    return path.resolve(), ""


# --------------------------------------------------------------------------- #
# Sending
# --------------------------------------------------------------------------- #

async def send(settings: Any, data_dir: Path, agent: str, text: str, mode: str, chat: Chat | None, folder: str = "",
               keep: bool = False, name: str = "", on_step: Callable[[str], None] | None = None,
               internal: bool = False) -> Outcome:
    """One message and the agent's answer (the guards first: refusal())."""
    problem = refusal(settings, data_dir, agent, mode, chat, text, internal)
    if problem:
        return Outcome(False, error=problem)
    program = binary(settings, agent)
    if program is None:
        return Outcome(False, error=f"{chat_store.LABELS[agent]} is not installed on this computer (or "
                                    f"agent_bridge.binaries.{agent} is wrong)")
    cwd, problem = folder_for(chat if mode != "new" else None, folder or (chat.cwd if chat else ""))
    if cwd is None:
        return Outcome(False, error=problem)
    chat_locks, at_once = _guards()
    key = chat.id if chat is not None and mode == "chat" else f"new-{time.monotonic_ns()}"
    lock = chat_locks.setdefault(key, asyncio.Lock())
    if lock.locked():
        return Outcome(False, error="another message to this chat is still waiting for its answer")
    options = chat_store.section(settings)
    events = Events(agent, on_step)
    started = time.monotonic()
    async with lock, at_once:
        scratch = Path(tempfile.mkdtemp(prefix="bridge-"))
        try:
            os.chmod(scratch, 0o700)
            last = scratch / "last_message.txt"
            argv = (claude_argv(program, settings, mode, chat.id if chat else "", keep, name) if agent == "claude"
                    else codex_argv(program, settings, mode, chat.id if chat else "", keep, last))
            try:
                code, stderr, timed_out = await run_program(argv, cwd, text, environment(settings, agent),
                                                            float(getattr(options, "timeout_s", 900)), events)
            except OSError as exc:                         # the program cannot start (moved, not executable)
                return Outcome(False, error=f"{chat_store.LABELS[agent]} could not start: {exc.strerror or exc}")
            reply = events.reply or (last.read_text(encoding="utf-8").strip() if last.is_file() else "") \
                or "\n\n".join(events.texts[-1:])
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        if key.startswith("new-"):
            chat_locks.pop(key, None)
    seconds = round(time.monotonic() - started, 1)
    chat_id = events.chat_id or (chat.id if chat is not None and mode == "chat" else "")
    error = ""
    if timed_out:
        error = f"no answer within {int(getattr(options, 'timeout_s', 900))} s: stopped"
    elif events.error:
        error = events.error
    elif code not in (0, None) or not reply:
        error = one_line(stderr.strip().splitlines()[-1] if stderr.strip() else f"exit code {code}", 600)
    write_log(data_dir, {"at": time.time(), "agent": agent, "mode": mode, "chat": chat.id if chat else "",
                         "new_chat": chat_id if mode != "chat" else "", "chars": len(text),
                         "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "ok": not error,
                         "seconds": seconds, "cost_usd": events.cost})
    if error:
        return Outcome(False, reply=reply, error=error, chat_id=chat_id, seconds=seconds, cost_usd=events.cost,
                       steps=events.steps)
    return Outcome(True, reply=reply, chat_id=chat_id, seconds=seconds, cost_usd=events.cost, steps=events.steps)
