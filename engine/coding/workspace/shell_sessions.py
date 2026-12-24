"""
Persistent shells per chat and background processes.

  ShellSession   a bash process that stays open: current folder, environment
                 variables, activated virtual environments persist from one
                 command to the next (like a real terminal)
  background processes  long commands (development servers, watchers) started with
                 a name: their output goes to a log file that can be read when needed
                 (the tool shows the head of the log the first time, then a short tail)

Idle sessions close by themselves (close_idle, called by the scheduler). Finished background processes are
forgotten too: close_idle drops those started more than IDLE_TIMEOUT_S ago (their log files stay on disk), and a chat
keeps at most MAX_FINISHED_PER_CHAT finished entries (the oldest go first), so the manager does not grow with every
command a long-running engine ever started. Running processes are never dropped.

Exit notices: take_exited() hands each process that ended by itself to the agent loop once (agent.background_exit_notes,
engine/agents/loop/turn_notices.py), so the model does not keep working as if a crashed server were running. A process
started by shell_session is also an entry of the chat's background tasks (engine/agents/runs/background_registry.py):
its end wakes the idle chat (agent.background_wake); the "noticed" flag is shared, so it is reported once either way.

Isolation: the tool (tools/shell_session_tools.py) passes the sandbox plan of the chat (tools/sandbox.py,
purpose "session"): the bash process itself runs inside the bubblewrap + resource limits prefix, with the secret
environment variables removed, so every command typed into it is contained (also after "always allow").
A session is reused only while its plan covers what the next command needs (session_for).

Shared terminal (T44, engine/coding/workspace/terminal_feed.py): every command sent to a chat's shell, with its
output as it arrives and its exit code, is also written to the chat's bounded transcript (transcript()), which the web
interface's terminal panel streams; the commands the person typed there wait in note_user_run() until the agent loop
takes them (take_user_runs) as a step note.

Output: kept as head + tail (CappedOutput) and the end marker is searched only in the newest bytes, so a command
printing hundreds of MB neither fills the memory nor freezes the event loop. A command interrupted by Stop (or a
timeout) closes the shell: it never keeps running and mixing its output into the next command.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import shlex
import time
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.workspace.terminal_feed import (MAX_USER_RUNS, LiveEcho, TerminalTranscript, UserRun, command_header,
                                                   exit_footer)
from engine.core.platform import spawn
from engine.core.platform.os_support import interactive_shell_argv, is_windows, kill_tree, resolve_shell, shell_argv

IDLE_TIMEOUT_S = 1800
MAX_FINISHED_PER_CHAT = 16        # finished background entries a chat keeps listing
READ_CHUNK = 65536


@dataclass
class BackgroundProcess:
    name: str
    command: str
    process: asyncio.subprocess.Process
    log_path: Path
    started: float = field(default_factory=time.time)
    observed: bool = False          # the model has seen its log once: later views show the tail (ds4)
    announce_exit: bool = True      # its exit may be told to the agent (take_exited); False for CarlEgid's own checks (app_check)
    exit_noticed: bool = False      # the agent already knows it ended (an exit note, or logs / list showed it)
    plan: object = None             # the SandboxPlan it runs under (a container backend's containers are removed on stop)
    task: object = None             # its entry of the chat's background tasks (engine/agents/runs/background_registry.py)

    def mark_noticed(self) -> None:
        """The agent knows it ended: neither a step note nor a background wake reports it again."""
        self.exit_noticed = True
        if self.task is not None:
            self.task.mark_noticed()


async def release_container(plan) -> None:
    """Killing a container engine's client leaves the container running: remove the plan's containers (container.py)."""
    if plan is not None and getattr(plan, "container_engine", ""):
        await asyncio.shield(asyncio.to_thread(plan.release_container))


async def prepare_plan(plan, cwd: Path) -> None:
    """The chat's session container when the plan has one (engine/sandbox/session): its prefix becomes the exec."""
    if plan is not None and getattr(plan, "session", None) is not None:
        from engine.sandbox.session.binding import prepare
        await prepare(plan, None, cwd, needs_bash=True)


def _environment(base: dict[str, str] | None) -> dict[str, str]:
    return {**(os.environ if base is None else base), "PYTHONUNBUFFERED": "1"}


class ShellSession:
    def __init__(self, process: asyncio.subprocess.Process, plan=None):
        self.process = process
        self.plan = plan                    # tools/sandbox.SandboxPlan the shell runs under (None = the caller's own)
        self.lock = asyncio.Lock()
        self.last_used = time.time()
        self.cwd = ""
        self.transcript: TerminalTranscript | None = None   # the chat's shared transcript (set by the manager)

    @classmethod
    async def start(cls, cwd: Path, prefix: list[str] | None = None, env: dict[str, str] | None = None,
                    plan=None) -> "ShellSession":
        """prefix: sandbox + limits argv the bash process runs under; env: its environment (default: the engine's)."""
        # spawn.start: the child starts from a worker thread (PERF1), not by uvloop's fork on the loop (~40 ms at 1 GB)
        process = await spawn.start(
            *(prefix or []), *interactive_shell_argv(), cwd=str(cwd), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True,
            env={**_environment(env), "TERM": "dumb", "PAGER": "cat", "GIT_PAGER": "cat"},
        )
        return cls(process, plan)

    @property
    def alive(self) -> bool:
        return self.process.returncode is None

    async def run(self, command: str, timeout_s: float, by_user: bool = False) -> tuple[int | None, str, str]:
        """
        Runs the command; returns (exit code, output, current folder). Code None = timed out: the shell is then
        closed (the command would otherwise keep running in it and mix its output into the next command's answer).
        by_user: typed by the person in the terminal panel (the transcript says who ran it).
        """
        if self.transcript is not None:
            self.transcript.append(command_header(command, by_user))
        if self.plan is not None:                       # the tool's card says which sandbox the terminal runs in
            from engine.sandbox.core.run_cards import note_run
            note_run(self.plan)
        echo = LiveEcho(self.transcript, len(f"__CARLEGID_END_{'0' * 12}__") - 1)
        try:
            code, output, cwd = await self._run(command, timeout_s, echo)
        finally:
            echo.end()
        if self.transcript is not None:
            self.transcript.append(exit_footer(code))
        return code, output, cwd

    async def _run(self, command: str, timeout_s: float, echo: LiveEcho) -> tuple[int | None, str, str]:
        from engine.tools.code.execution import CappedOutput

        token = secrets.token_hex(6)
        marker = f"__CARLEGID_END_{token}__".encode()
        # The marker is assembled by printf: an echo of the line itself (set -x, set -v) never contains it
        # The command's stdin is detached: a child reading stdin (read, a prompt, python) would eat the marker line
        # from the shell's own stdin and the call would hang to its timeout; { } runs in this shell (cd, export stay)
        script = f"{{ {command}\n}} </dev/null\nprintf '\\n__CARLEGID_END_%s__ %s %s\\n' '{token}' \"$?\" \"$PWD\"\n"
        if not resolve_shell().posix:           # Windows PowerShell: the same marker, joined at run time
            script = (f"{command}\n$__carlegid_code = if ($?) {{ if ($LASTEXITCODE) {{ $LASTEXITCODE }} else {{ 0 }} }} "
                      f"else {{ 1 }}; Write-Output (\"`n__CARLEGID_END_\" + '{token}' + \"__ $__carlegid_code \" + "
                      f"$PWD.Path)\n")
        async with self.lock:
            self.last_used = time.time()
            try:
                self.process.stdin.write(script.encode())
                await self.process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                return -1, "[the shell has closed]", ""
            captured = CappedOutput()
            window = b""                    # the newest bytes only: the marker is never searched in the whole output
            after: bytes | None = None      # bytes after the marker (exit code and folder) once it has been seen
            deadline = time.monotonic() + timeout_s
            try:
                while after is None or b"\n" not in after:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        await self.close()
                        return None, captured.text(), ""
                    try:
                        chunk = await asyncio.wait_for(self.process.stdout.read(READ_CHUNK), timeout=remaining)
                    except asyncio.TimeoutError:
                        await self.close()
                        return None, captured.text(), ""
                    if not chunk:
                        return -1, captured.text() + "\n[the shell has closed]", ""
                    if after is not None:
                        after += chunk
                        continue
                    window = window[-(len(marker) - 1):] + chunk
                    index = window.find(marker)
                    if index < 0:
                        captured.add(chunk)
                        echo.feed(chunk)
                        continue
                    # Bytes of this chunk before the marker are output; the rest is "<code> <folder>\n"
                    before = len(window) - len(chunk)               # bytes of the window that came from earlier chunks
                    captured.add(chunk[:max(0, index - before)])
                    echo.feed(chunk[:max(0, index - before)])
                    echo.end(max(0, before - index))                # a marker begun in an earlier chunk is not shown
                    after = window[index + len(marker):]
            except asyncio.CancelledError:
                # Stop: the command would keep running in this shell and its output would end up in the next
                # command's answer. The shell is closed instead (the next command starts a new one).
                await asyncio.shield(self.close())
                raise
            output = captured.data()
            if index < before:              # the marker began in an earlier chunk: drop its first bytes from the output
                output = output[:len(output) - (before - index)]
            parts = after.decode(errors="replace").strip().split(" ", 1)
            code = int(parts[0]) if parts and parts[0].lstrip("-").isdigit() else -1
            self.cwd = parts[1].split("\n", 1)[0] if len(parts) > 1 else self.cwd
            return code, output.decode(errors="replace").rstrip("\n"), self.cwd

    async def close(self) -> None:
        if self.alive:
            try:
                kill_tree(self.process.pid)
            except ProcessLookupError:
                pass
            await self.process.wait()
        await release_container(self.plan)


class ShellSessionManager:
    def __init__(self):
        self._sessions: dict[str, ShellSession] = {}
        self._background: dict[str, dict[str, BackgroundProcess]] = {}
        self._transcripts: dict[str, TerminalTranscript] = {}
        self._user_runs: dict[str, list[UserRun]] = {}

    async def session(self, conversation_id: str, cwd: Path, plan=None) -> ShellSession:
        """
        The chat's shell. plan (tools/sandbox.SandboxPlan): the shell runs under its prefix and environment; a running
        shell whose plan does not cover it (e.g. started before a profile change) is replaced, in its last folder.
        """
        current = self._sessions.get(conversation_id)
        folder = ""
        await prepare_plan(plan, cwd)
        if current is not None and current.alive and plan is not None and \
                (current.plan is None or not current.plan.covers(plan)):
            folder = current.cwd if current.cwd and Path(current.cwd).is_dir() else ""
            await self.reset(conversation_id)
            current = None
        if current is None or not current.alive:
            current = await ShellSession.start(cwd, plan.prefix if plan is not None else None,
                                               plan.environment() if plan is not None else None, plan)
            self._sessions[conversation_id] = current
            if folder and Path(folder) != Path(cwd):
                await current.run(f"cd -- {shlex.quote(folder)}", 10)       # back to where the replaced shell was
            current.transcript = self.transcript(conversation_id)
        return current

    # ------------------------------------------------------------ shared terminal (T44)
    def transcript(self, conversation_id: str) -> TerminalTranscript:
        """The chat's shell transcript (created empty: the panel can open before the first command)."""
        return self._transcripts.setdefault(conversation_id, TerminalTranscript())

    def peek_transcript(self, conversation_id: str) -> TerminalTranscript | None:
        return self._transcripts.get(conversation_id)

    def note_user_run(self, conversation_id: str, run: UserRun) -> None:
        """A command the person ran in the panel: the agent is told at its next step (the newest MAX_USER_RUNS)."""
        runs = self._user_runs.setdefault(conversation_id, [])
        runs.append(run)
        del runs[:-MAX_USER_RUNS]

    def take_user_runs(self, conversation_id: str) -> list[UserRun]:
        """The person's commands the agent has not been told about yet, oldest first; each is returned once."""
        return self._user_runs.pop(conversation_id, [])

    def current(self, conversation_id: str) -> ShellSession | None:
        session = self._sessions.get(conversation_id)
        return session if session is not None and session.alive else None

    async def reset(self, conversation_id: str) -> None:
        session = self._sessions.pop(conversation_id, None)
        if session:
            await session.close()

    # ------------------------------------------------------------ background
    async def start_background(self, conversation_id: str, name: str, command: str, cwd: Path, log_dir: Path,
                               plan=None) -> BackgroundProcess:
        """plan (tools/sandbox.SandboxPlan): the command runs under its prefix and environment (None: as given)."""
        processes = self._background.setdefault(conversation_id, {})
        if name in processes and processes[name].process.returncode is None:
            raise ValueError(f"a process named '{name}' is already running")
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{name}.log"
        await prepare_plan(plan, cwd)
        handle = log_path.open("wb")
        try:
            env = _environment(plan.environment() if plan is not None else None)
            if plan is not None and plan.prefix:       # spawn.start: started off the loop (PERF1)
                process = await spawn.start(
                    *plan.prefix, *shell_argv(command), cwd=str(cwd), stdout=handle,
                    stderr=asyncio.subprocess.STDOUT, stdin=asyncio.subprocess.DEVNULL, start_new_session=True, env=env)
            elif not is_windows():                    # Popen(shell=True, executable=...): [shell, "-c", command]
                process = await spawn.start(
                    command, shell=True, executable=resolve_shell().program, cwd=str(cwd), stdout=handle,
                    stderr=asyncio.subprocess.STDOUT, stdin=asyncio.subprocess.DEVNULL, start_new_session=True, env=env)
            else:                               # Windows: Git Bash / WSL bash / PowerShell, by explicit argv
                process = await spawn.start(
                    *shell_argv(command), cwd=str(cwd), stdout=handle, stderr=asyncio.subprocess.STDOUT,
                    stdin=asyncio.subprocess.DEVNULL, env=env)
        finally:
            handle.close()
        processes[name] = BackgroundProcess(name, command, process, log_path, plan=plan)
        if plan is not None:
            from engine.sandbox.core.run_cards import note_run
            note_run(plan)
        self._forget_finished(conversation_id)
        return processes[name]

    def adopt_background(self, conversation_id: str, name: str, command: str, process, log_path: Path,
                         plan=None) -> BackgroundProcess:
        """A process already running (a run_shell command moved to the background, engine/tools/code/
        background_commands.py: its output is copied to log_path) becomes a background process of the chat."""
        processes = self._background.setdefault(conversation_id, {})
        if name in processes and processes[name].process.returncode is None:
            raise ValueError(f"a process named '{name}' is already running")
        processes[name] = BackgroundProcess(name, command, process, log_path, plan=plan)
        self._forget_finished(conversation_id)
        return processes[name]

    def _forget_finished(self, conversation_id: str, older_than_s: float | None = None) -> None:
        """Drops finished entries: those started before the age limit, then the oldest beyond the per-chat cap."""
        processes = self._background.get(conversation_id)
        if processes is None:
            return
        finished = sorted((p for p in processes.values() if p.process.returncode is not None), key=lambda p: p.started)
        now = time.time()
        stale = [p for p in finished if older_than_s is not None and now - p.started > older_than_s]
        stale += [p for p in finished if p not in stale][:max(0, len(finished) - len(stale) - MAX_FINISHED_PER_CHAT)]
        for process in stale:
            processes.pop(process.name, None)
        if not processes:
            self._background.pop(conversation_id, None)

    def background(self, conversation_id: str) -> dict[str, BackgroundProcess]:
        return self._background.get(conversation_id, {})

    def take_exited(self, conversation_id: str) -> list[BackgroundProcess]:
        """
        The chat's background processes that ended and the agent has not been told about yet, oldest first; each is
        returned once (marked noticed). Processes stopped with stop_background are gone and never returned.
        """
        exited = [p for p in self._background.get(conversation_id, {}).values()
                  if p.process.returncode is not None and p.announce_exit and not p.exit_noticed]
        for process in exited:
            process.mark_noticed()
        return sorted(exited, key=lambda p: p.started)

    async def stop_background(self, conversation_id: str, name: str) -> bool:
        process = self._background.get(conversation_id, {}).pop(name, None)
        if not process:
            return False
        if process.task is not None:
            process.task.mark_stopped()             # stopped on purpose: no background wake for it
        if process.process.returncode is None:
            try:
                kill_tree(process.process.pid, force=False)
                await asyncio.wait_for(process.process.wait(), timeout=5)
            except (ProcessLookupError, asyncio.TimeoutError):
                try:
                    kill_tree(process.process.pid)
                except ProcessLookupError:
                    pass
        await release_container(process.plan)
        return True

    async def close_conversation(self, conversation_id: str) -> None:
        await self.reset(conversation_id)
        for name in list(self._background.get(conversation_id, {})):
            await self.stop_background(conversation_id, name)
        self._transcripts.pop(conversation_id, None)
        self._user_runs.pop(conversation_id, None)

    async def close_idle(self, idle_s: float = IDLE_TIMEOUT_S) -> None:
        """Closes the shells idle for idle_s (0 = every idle one); running background processes stay until the chat
        stops them, old finished ones go."""
        for conversation_id, session in list(self._sessions.items()):
            # A command still running (timeouts up to an hour) is not idle: last_used is its start time
            if time.time() - session.last_used > idle_s and not session.lock.locked():
                await self.reset(conversation_id)
        for conversation_id in list(self._background):
            self._forget_finished(conversation_id, IDLE_TIMEOUT_S)
        for conversation_id in list(self._transcripts):          # a chat without a shell keeps no transcript
            if conversation_id not in self._sessions:
                self._transcripts.pop(conversation_id, None)

    async def shutdown(self) -> None:
        for conversation_id in set(self._sessions) | set(self._background):
            await self.close_conversation(conversation_id)
