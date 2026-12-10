"""
The persistent Julia session of a chat: one long-lived `julia` process per chat (Julia compiles on first use, so a
new process for every step would pay the compile latency again and again).

  execute(chat, code, ...)   runs the code in the chat's process (started on first use under the sandbox plan of the
                             call; a running process whose plan does not cover the call is restarted, and the reply
                             says so); the reply: {"ok", "output", "result", "error", "seconds", "notice"}
  reset(chat)                kills the process (and its children) of the chat: the variables are lost
  status(chat)               running or not, since when, the plan's network / GPU
  close_idle()               processes unused for julia.session_idle_minutes are stopped (scheduler job)
  shutdown_all()             at exit

The process is engine/sandbox/helpers/julia_kernel.jl (protocol in its header). A call that exceeds its time limit kills
the process (a running Julia computation cannot be interrupted safely) and says the session was restarted. A stopped
turn (cancellation) kills it too: its reply would otherwise be read as the next call's.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.platform.os_support import kill_tree
from engine.core.platform import spawn

KERNEL_SCRIPT = Path(__file__).resolve().parents[3] / "sandbox" / "helpers" / "julia_kernel.jl"
MARKER = "@@CarlEgid@@"
# A reply line is MARKER + a random tag of the session + json: a program printing "@@CarlEgid@@{...}" no longer passes
# for the reply (it would shift every later reply); the kernel gets the tag in this variable, never in its argv. The
# name avoids "TOKEN": the sandbox strips variables that look secret (review 2026-10-29)
REPLY_TAG_ENV = "CARLEGID_JULIA_REPLY_TAG"
CODE_HEADER = "@@CARLEGID_CODE@@"
DEFAULT_IDLE_S = 30 * 60
STARTUP_TIMEOUT_S = 180.0                 # Julia + Revise on a cold depot can take a while: measured per machine
MAX_OUTPUT_CHARS = 200_000
REPLY_LIMIT_BYTES = 16 * 1024 * 1024


@dataclass
class JuliaProcess:
    process: asyncio.subprocess.Process
    lock: asyncio.Lock
    started: float
    last_used: float
    plan: Any = None
    project: str = ""
    argv: list[str] = field(default_factory=list)
    marker: str = ""          # MARKER + the session's tag: the only prefix _read_reply accepts (review 2026-10-29)


def julia_argv(executable: str, project: Path | None, threads: str, sysimage: str = "") -> list[str]:
    """The command line of a session process (no startup file, no history, no colours: plain text for the model)."""
    argv = [executable, "--startup-file=no", "--history-file=no", "--color=no", "--banner=no", "-q"]
    if threads:
        argv.append(f"--threads={threads}")
    if project is not None:
        argv.append(f"--project={project}")
    if sysimage and Path(os.path.expanduser(sysimage)).is_file():
        argv.append(f"--sysimage={os.path.expanduser(sysimage)}")
    return argv


class JuliaSessionManager:
    def __init__(self):
        self._sessions: dict[str, JuliaProcess] = {}
        # one start lock PER CHAT: a cold start (up to STARTUP_TIMEOUT_S) of one chat never holds up the others
        self._start_locks: dict[str, asyncio.Lock] = {}

    def running(self, chat: str) -> bool:
        session = self._sessions.get(chat)
        return bool(session and session.process.returncode is None)

    def status(self, chat: str) -> dict[str, Any]:
        session = self._sessions.get(chat)
        if not session or session.process.returncode is not None:
            return {"running": False}
        plan = session.plan
        return {"running": True, "since_s": round(time.time() - session.started), "project": session.project,
                "network": getattr(plan, "network_label", "") if plan is not None else "",
                "gpu": bool(getattr(plan, "gpu", False)), "pid": session.process.pid}

    async def _start(self, chat: str, argv: list[str], cwd: Path, plan: Any, extra_env: dict[str, str],
                     project: str) -> tuple[JuliaProcess | None, str]:
        prefix = list(getattr(plan, "prefix", []) or []) if plan is not None else []
        base = plan.environment() if plan is not None and hasattr(plan, "environment") else dict(os.environ)
        tag = secrets.token_hex(16)
        process = await spawn.start(
            *prefix, *argv, str(KERNEL_SCRIPT), str(cwd),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            cwd=cwd, start_new_session=True, limit=REPLY_LIMIT_BYTES, env={**base, **extra_env, REPLY_TAG_ENV: tag})
        session = JuliaProcess(process, asyncio.Lock(), time.time(), time.time(), plan, project, argv,
                               marker=MARKER + tag)
        self._sessions[chat] = session
        try:
            ready = await asyncio.wait_for(self._read_reply(session), timeout=STARTUP_TIMEOUT_S)
        except asyncio.TimeoutError:
            await self.reset(chat)
            return None, f"the Julia session did not start within {STARTUP_TIMEOUT_S:.0f}s"
        except (ValueError, asyncio.LimitOverrunError) as exc:           # a malformed or oversized first reply
            await self.reset(chat)
            return None, f"the Julia session did not start ({type(exc).__name__}: {exc})"[:2000]
        except asyncio.CancelledError:
            await asyncio.shield(self.reset(chat))
            raise
        if not ready.get("ok"):
            await self.reset(chat)
            return None, "the Julia session did not start: " + (ready.get("error") or ready.get("output") or "")[:2000]
        return session, ""

    async def execute(self, chat: str, code: str, *, argv: list[str], cwd: Path, timeout_s: float, plan: Any = None,
                      extra_env: dict[str, str] | None = None, project: str = "") -> dict[str, Any]:
        notice = ""
        # check and start atomically: two calls of a chat never start two processes
        async with self._start_locks.setdefault(chat, asyncio.Lock()):
            session = self._sessions.get(chat)
            if session and session.process.returncode is None:
                covers = plan is None or (session.plan is not None and session.plan.covers(plan))
                if not covers or session.argv != argv:
                    await self.reset(chat)
                    session = None
                    notice = ("The Julia session was restarted (other access, project or options for this call): the "
                              "earlier variables are lost.")
            if not session or session.process.returncode is not None:
                session, problem = await self._start(chat, argv, cwd, plan, dict(extra_env or {}), project)
                if session is None:
                    return {"ok": False, "output": "", "result": None, "error": problem, "seconds": 0.0,
                            "notice": notice}
        async with session.lock:
            session.last_used = time.time()
            data = code.encode("utf-8")
            try:
                session.process.stdin.write(f"{CODE_HEADER} {len(data)}\n".encode() + data)
                await session.process.stdin.drain()
                reply = await asyncio.wait_for(self._read_reply(session), timeout=timeout_s)
            except asyncio.TimeoutError:
                await self.reset(chat)
                reply = {"ok": False, "output": "", "result": None, "seconds": timeout_s,
                         "error": f"Timed out after {timeout_s:.0f}s: the Julia session was stopped and will restart at "
                                  "the next call (the variables are lost)."}
            except (BrokenPipeError, ConnectionResetError, ValueError, asyncio.LimitOverrunError) as exc:
                await self.reset(chat)
                reply = {"ok": False, "output": "", "result": None, "seconds": 0.0,
                         "error": f"the Julia session failed ({type(exc).__name__}): restarted, the variables are lost."}
            except asyncio.CancelledError:
                await asyncio.shield(self.reset(chat))
                raise
            session.last_used = time.time()
        if notice:
            reply["notice"] = notice
        return reply

    @staticmethod
    async def _read_reply(session: JuliaProcess) -> dict[str, Any]:
        output: list[str] = []
        size = 0
        while True:
            line = await session.process.stdout.readline()
            if not line:
                text = "".join(output)
                return {"ok": False, "output": text[-MAX_OUTPUT_CHARS:], "result": None, "seconds": 0.0,
                        "error": "the Julia process ended unexpectedly" + (f":\n{text[-3000:]}" if text else "")}
            text = line.decode("utf-8", errors="replace")
            # only the session's own marker: without a tag nothing is a reply (never the bare MARKER) (review 2026-10-29)
            if len(session.marker) > len(MARKER) and text.startswith(session.marker):
                reply = json.loads(text[len(session.marker):])
                if not isinstance(reply, dict):
                    raise ValueError("malformed reply of the Julia session")
                reply["output"] = "".join(output)
                return reply
            if size < MAX_OUTPUT_CHARS:
                output.append(text)
                size += len(text)

    async def reset(self, chat: str) -> bool:
        """Stops the chat's process; True when one was running."""
        session = self._sessions.pop(chat, None)
        if not session or session.process.returncode is not None:
            return False
        try:
            kill_tree(session.process.pid)          # the process group on POSIX, taskkill /T /F on Windows
        except (ProcessLookupError, PermissionError, AttributeError):
            try:
                session.process.kill()
            except ProcessLookupError:
                pass
        await session.process.wait()
        return True

    async def close_idle(self, idle_s: float = DEFAULT_IDLE_S) -> None:
        now = time.time()
        for chat, session in list(self._sessions.items()):
            if now - session.last_used > idle_s and not session.lock.locked():
                await self.reset(chat)

    async def shutdown(self) -> None:
        for chat in list(self._sessions):
            await self.reset(chat)


MANAGER = JuliaSessionManager()


def manager() -> JuliaSessionManager:
    return MANAGER


async def shutdown_all() -> None:
    await MANAGER.shutdown()


def idle_seconds(settings: Any) -> float:
    minutes = getattr(getattr(settings, "julia", None), "session_idle_minutes", 30)
    try:
        return max(float(minutes), 1.0) * 60.0
    except (TypeError, ValueError):
        return DEFAULT_IDLE_S
