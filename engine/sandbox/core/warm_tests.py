"""
Warm test runner (agent.warm_test_runner; docs/documenti_di_piano/PLAN_CODING_BEAT_OPENHANDS.md G2.3): a pytest run of the coding loop
answered by a server that keeps the interpreter, pytest and its plugins imported, instead of a fresh
`python -m pytest` that imports them again every time (bench 2026-12-12: ~1 s of a run in the agent's environment is
the plugins' imports, 6-11 runs a task).

The server (engine/sandbox/helpers/pytest_warm.py) starts under the call's own sandbox plan (the same prefix and the
same environment run_process would give the command) and forks one child per run, which runs pytest exactly as
`python -m pytest <args>` does. It never imports a module of the project, so an edited module, a changed conftest.py
or a new test file is read fresh by every child: there is no module cache to go stale. What could still differ from a
cold run makes the call cold, never a guess:

  the command        only [python, -m, pytest, ...] (coverage runs, other frameworks, a shell line: cold)
  the plan           no container, no session container, no refusal; a live view of the output (on_output): cold
  the environment    one server per (interpreter, folder, environment, sandbox plan): another one starts another server
  the dependencies   the folders of sys.path outside the project (their entries) and every file the server preloaded
                     (size and time) are compared at every run: a package installed, removed or upgraded restarts it
  the configuration  pytest.ini, pyproject.toml, setup.cfg, tox.ini and every conftest.py (bounded walk): a change
                     restarts it (they are read fresh anyway; restarting costs one cold start and removes all doubt)
  a shadowing file   a file or folder in the project (or a PYTHONPATH folder) named like a module the server preloaded
                     would win in a cold run: cold
  an unsafe start    a module of the project imported by a plugin, or a thread left running: cold for that server
  anything else      a reply that is not a result, a crash, a busy server (another run in progress): cold

A run that passes the server's time limit is killed with its process group and reported as run_process reports a
timeout; a stopped turn kills the server. At most MAX_SERVERS servers, closed after IDLE_S without a run.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SCRIPT = Path(__file__).resolve().parents[1] / "helpers" / "pytest_warm.py"
MAX_SERVERS = 3
IDLE_S = 600.0
START_TIMEOUT_S = 90.0
REPLY_MARGIN_S = 30.0                   # the server enforces the run's own limit; this only catches a hung server
REPLY_LIMIT_BYTES = 64 * 2**20
CONFIG_FILES = ("pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini", "conftest.py", ".pytest.ini")
SKIPPED_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", "env", ".tox", ".nox", "dist", "build",
                          ".mypy_cache", ".pytest_cache", ".ruff_cache", "site-packages", ".carlegid", ".idea"})
MAX_WALKED_DIRS = 4000


def enabled(agent: Any) -> bool:
    """agent.warm_test_runner (on unless set to false; off without settings, as in tools run outside a chat)."""
    return agent is not None and bool(getattr(agent, "warm_test_runner", True)) and os.name == "posix" \
        and hasattr(os, "fork")


def pytest_args(command: Any) -> list[str] | None:
    """The pytest arguments of `python -m pytest ...` (None: any other command)."""
    if not isinstance(command, (list, tuple)) or len(command) < 3 or list(command[1:3]) != ["-m", "pytest"]:
        return None
    if not Path(str(command[0])).name.startswith("python"):
        return None
    return [str(part) for part in command[3:]]


def plan_allows(plan: Any) -> bool:
    return not (getattr(plan, "refusal", "") or getattr(plan, "container_engine", "")
                or getattr(plan, "session", None) is not None)


# --------------------------------------------------------------------------- #
# Freshness
# --------------------------------------------------------------------------- #

def _stat(path: str) -> tuple:
    try:
        info = os.stat(path)
        return path, info.st_mtime_ns, info.st_size
    except OSError:
        return path, None, None


def dependency_stamp(site_dirs: list[str], files: list[str]) -> str:
    """The sys.path folders outside the project (their entries) and every preloaded file: size and time."""
    digest = hashlib.sha1()
    for path in [*site_dirs, *files]:
        digest.update(repr(_stat(path)).encode())
    return digest.hexdigest()


def config_stamp(cwd: Path) -> str | None:
    """pytest's configuration files and every conftest.py of the folder (None: too large a tree to tell)."""
    digest, walked = hashlib.sha1(), 0
    for folder, directories, names in os.walk(cwd):
        walked += 1
        if walked > MAX_WALKED_DIRS:
            return None
        directories[:] = sorted(d for d in directories if d not in SKIPPED_DIRS and not d.startswith("."))
        for name in sorted(names):
            if name == "conftest.py" or (folder == str(cwd) and name in CONFIG_FILES):
                digest.update(repr(_stat(os.path.join(folder, name))).encode())
    return digest.hexdigest()


def module_names(folder: Path) -> set[str]:
    """The top-level module names a folder offers on sys.path (files and packages)."""
    names = set()
    try:
        entries = os.listdir(folder)
    except OSError:
        return names
    for entry in entries:
        if entry.endswith((".py", ".pyc", ".so", ".pyd")):
            names.add(entry.split(".", 1)[0])
        elif "." not in entry and os.path.isdir(os.path.join(folder, entry)):
            names.add(entry)
    return names


def shadowed(cwd: Path, env: dict[str, str], preloaded: set[str]) -> set[str]:
    """Preloaded modules a file of the project (or of a PYTHONPATH folder) would replace in a cold run."""
    folders = [cwd] + [Path(p) for p in str(env.get("PYTHONPATH") or "").split(os.pathsep) if p]
    found = set()
    for folder in folders:
        found |= module_names(folder) & preloaded
    return found


# --------------------------------------------------------------------------- #
# The servers
# --------------------------------------------------------------------------- #

@dataclass
class Server:
    key: tuple
    process: Any
    plan: Any
    cwd: Path
    env: dict[str, str]
    unsafe: str = ""
    top_level: set[str] = field(default_factory=set)
    site_dirs: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    stamp: tuple = ()
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_used: float = field(default_factory=time.monotonic)
    runs: int = 0
    preload_s: float = 0.0
    loop: Any = None                        # the event loop its pipes belong to

    @property
    def alive(self) -> bool:
        return self.process is not None and self.process.returncode is None

    def usable(self) -> bool:
        """Alive and on this event loop (a server of another loop cannot be talked to: it is killed)."""
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if self.alive and self.loop is not None and self.loop is not current:
            _kill_elsewhere(self.process)
            self.process = None
        return self.alive


@dataclass
class Stats:
    warm: int = 0
    starts: int = 0
    cold: dict[str, int] = field(default_factory=dict)

    def declined(self, reason: str) -> None:
        self.cold[reason] = self.cold.get(reason, 0) + 1


class WarmPool:
    """The engine's warm pytest servers (one pool per process)."""

    def __init__(self, script: Path = SCRIPT, max_servers: int = MAX_SERVERS, idle_s: float = IDLE_S):
        self.script, self.max_servers, self.idle_s = Path(script), max_servers, idle_s
        self.servers: dict[tuple, Server] = {}
        self.stats = Stats()
        self._lock: asyncio.Lock | None = None
        self._lock_loop: Any = None

    # -- the run ------------------------------------------------------------

    async def run(self, plan: Any, command: list[str], cwd: Path, timeout_s: float,
                  extra_env: dict[str, str] | None = None) -> tuple[int, str] | None:
        """(exit code, output) as run_process would give them, or None: run it cold."""
        args = pytest_args(command)
        if args is None or not plan_allows(plan):
            return None
        from engine.sandbox.core.process import OUTPUT_HEAD_BYTES, OUTPUT_TAIL_BYTES, process_env
        cwd = Path(os.path.realpath(cwd))
        env = process_env(plan.environment(), extra_env)
        key = (os.path.realpath(str(command[0])), str(cwd), _env_digest(env), _plan_key(plan))
        server = await self._server(key, plan, str(command[0]), cwd, env)
        if server is None:
            return None
        if server.lock.locked():
            self.stats.declined("busy")
            return None
        async with server.lock:
            config = await asyncio.to_thread(config_stamp, cwd)
            dependencies = await asyncio.to_thread(dependency_stamp, server.site_dirs, server.files)
            if config is None:
                self.stats.declined("tree too large")
                return None
            if (dependencies, config) != server.stamp:
                logger.info("Warm tests: dependencies or configuration changed in %s, server restarted", cwd)
                await self.close(key)
                server = await self._server(key, plan, str(command[0]), cwd, env)
                if server is None:
                    return None
            hidden = await asyncio.to_thread(shadowed, cwd, env, server.top_level)
            if hidden:
                self.stats.declined("shadowing file")
                logger.info("Warm tests: %s would replace preloaded modules: cold run", sorted(hidden)[:5])
                return None
            return await self._ask(server, args, timeout_s, OUTPUT_HEAD_BYTES, OUTPUT_TAIL_BYTES)

    async def _ask(self, server: Server, args: list[str], timeout_s: float, head: int, tail: int):
        request = {"argv": args, "timeout": timeout_s, "head": head, "tail": tail}
        try:
            server.process.stdin.write((json.dumps(request) + "\n").encode())
            await server.process.stdin.drain()
            line = await asyncio.wait_for(server.process.stdout.readline(), timeout=timeout_s + REPLY_MARGIN_S)
            reply = json.loads(line or b"{}")
        except asyncio.TimeoutError:
            await self.close(server.key)
            return -1, f"Timed out after {timeout_s:.0f} seconds: process terminated."
        except asyncio.CancelledError:
            await asyncio.shield(self.close(server.key))
            raise
        except (OSError, ValueError, ConnectionError) as exc:
            logger.warning("Warm tests: no answer from the server (%s): cold run", exc)
            await self.close(server.key)
            self.stats.declined("server error")
            return None
        if "code" not in reply or "output" not in reply:
            logger.warning("Warm tests: the server refused the run (%s): cold run", str(reply.get("error"))[:200])
            await self.close(server.key)
            self.stats.declined("server error")
            return None
        server.runs += 1
        server.last_used = time.monotonic()
        self.stats.warm += 1
        output = base64.b64decode(reply["output"]).decode(errors="replace")
        if reply.get("timed_out"):
            message = f"Timed out after {timeout_s:.0f} seconds: process terminated."
            partial = output.strip()
            return -1, f"{message}\n--- output before the timeout ---\n{partial}" if partial else message
        return int(reply["code"]), output

    # -- the servers ----------------------------------------------------------

    def _pool_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock, self._lock_loop = asyncio.Lock(), loop
        return self._lock

    async def _server(self, key: tuple, plan: Any, python: str, cwd: Path, env: dict[str, str]) -> Server | None:
        async with self._pool_lock():
            await self._close_idle()
            server = self.servers.get(key)
            if server is not None and server.unsafe:
                self.stats.declined("unsafe")
                return None
            if server is not None and server.usable():
                return server
            if server is not None:
                await self.close(key)
            while len(self.servers) >= self.max_servers:
                oldest = min(self.servers.values(), key=lambda item: item.last_used)
                await self.close(oldest.key)
            return await self._start(key, plan, python, cwd, env)

    async def _start(self, key: tuple, plan: Any, python: str, cwd: Path, env: dict[str, str]) -> Server | None:
        from engine.core.platform import spawn
        started = time.monotonic()
        try:
            process = await spawn.start(
                *list(getattr(plan, "prefix", None) or []), python, str(self.script), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, cwd=str(cwd), env=env,
                start_new_session=True, limit=REPLY_LIMIT_BYTES)
        except (OSError, ValueError) as exc:
            logger.warning("Warm tests: the server did not start (%s): cold run", exc)
            self.stats.declined("start failed")
            return None
        server = Server(key, process, plan, cwd, env, loop=asyncio.get_running_loop())
        self.servers[key] = server
        try:
            line = await asyncio.wait_for(process.stdout.readline(), timeout=START_TIMEOUT_S)
            ready = json.loads(line or b"{}")
        except (asyncio.TimeoutError, ValueError, OSError) as exc:
            ready = {"unsafe": f"no ready line ({type(exc).__name__})"}
        if not ready.get("ready") or ready.get("unsafe"):
            server.unsafe = str(ready.get("unsafe") or "the server did not start")
            logger.info("Warm tests: cold runs in %s (%s)", cwd, server.unsafe[:200])
            await self._stop(server)
            self.stats.declined("unsafe")
            return None
        server.top_level = set(ready.get("top_level") or [])
        server.site_dirs = list(ready.get("site_dirs") or [])
        server.files = sorted(_preloaded_files(ready))
        server.preload_s = float(ready.get("preload_s") or 0.0)
        config = await asyncio.to_thread(config_stamp, cwd)
        server.stamp = (await asyncio.to_thread(dependency_stamp, server.site_dirs, server.files), config)
        self.stats.starts += 1
        logger.info("Warm tests: server ready in %s (%.2f s, %d modules preloaded)", cwd, time.monotonic() - started,
                    len(server.top_level))
        return server

    async def _close_idle(self) -> None:
        now = time.monotonic()
        for key, server in list(self.servers.items()):
            if not server.unsafe and (not server.alive or now - server.last_used > self.idle_s) \
                    and not server.lock.locked():
                await self.close(key)

    async def close(self, key: tuple) -> None:
        server = self.servers.pop(key, None)
        if server is not None:
            await self._stop(server)

    async def close_all(self) -> None:
        for key in list(self.servers):
            await self.close(key)

    def discard_folder(self, folder: Path) -> None:
        """A run changed the dependencies of `folder`: its servers start again at the next run."""
        for key, server in list(self.servers.items()):
            if Path(key[1]) == Path(os.path.realpath(folder)) and server.process is not None:
                server.stamp = ()                            # stale: restarted by the next run

    @staticmethod
    async def _stop(server: Server) -> None:
        process, server.process = server.process, None
        if process is None:
            return
        try:
            same_loop = server.loop is None or server.loop is asyncio.get_running_loop()
        except RuntimeError:
            same_loop = False
        if not same_loop:                                    # its pipes belong to another loop: killed, not awaited
            _kill_elsewhere(process)
        elif process.returncode is None:
            from engine.core.platform.processes import terminate_process_group
            try:
                process.stdin.close()
            except Exception:
                pass
            await terminate_process_group(process, wait_s=5.0)
        unit = getattr(server.plan, "unit", None)
        if unit:
            from engine.sandbox.core.exits import release_unit
            await asyncio.to_thread(release_unit, unit)


def _kill_elsewhere(process: Any) -> None:
    """Kills a server whose pipes belong to another (maybe closed) event loop and closes those pipes here."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        pass
    for stream in (process.stdin, getattr(process.stdout, "_transport", None)):
        transport = getattr(stream, "transport", stream)
        pipe = transport.get_extra_info("pipe") if transport is not None else None
        try:
            if pipe is not None:
                pipe.close()                                 # the transport's own close finds nothing left to close
        except Exception:
            pass


def _env_digest(env: dict[str, str]) -> str:
    return hashlib.sha1(json.dumps(sorted(env.items())).encode()).hexdigest()


def _plan_key(plan: Any) -> tuple:
    try:
        return tuple(plan.key())
    except Exception:
        return (repr(getattr(plan, "prefix", None)),)


def _preloaded_files(ready: dict) -> list[str]:
    return [str(path) for path in ready.get("files") or [] if path]


POOL = WarmPool()


async def run(plan: Any, command: list[str], cwd: Path, timeout_s: float,
              extra_env: dict[str, str] | None = None) -> tuple[int, str] | None:
    """The warm run of `command` under `plan`, or None (run it cold). Never raises but on cancellation."""
    try:
        return await POOL.run(plan, command, cwd, timeout_s, extra_env)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                          # a help: the cold run is always there
        logger.warning("Warm tests failed: %s: cold run", exc, exc_info=True)
        POOL.stats.declined("error")
        return None


__all__ = ["POOL", "WarmPool", "config_stamp", "dependency_stamp", "enabled", "plan_allows", "pytest_args", "run",
           "shadowed"]
