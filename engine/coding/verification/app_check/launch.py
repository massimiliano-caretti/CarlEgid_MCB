"""Starting the app on a free port (in the sandbox when asked) and waiting until it answers."""

from __future__ import annotations

import asyncio
import os
import secrets
import shlex
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

from engine.coding.verification.app_check.common import ANSI, LOCAL_URL, logger


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


# --------------------------------------------------------------------------- #
# Running the app
# --------------------------------------------------------------------------- #

class RunningApp:
    """A started app: its process, its log, and how to stop it."""

    def __init__(self, process: asyncio.subprocess.Process, log_path: Path,
                 stop: Callable[[], Awaitable[Any]] | None = None):
        self.process = process
        self.log_path = log_path
        self._stop = stop

    @property
    def returncode(self) -> int | None:
        return self.process.returncode

    def log_text(self, limit: int = 40_000) -> str:
        """The last `limit` bytes of the app's output (only those are read: it is polled while the app starts, and a
        chatty dev server can write megabytes)."""
        try:
            with self.log_path.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                handle.seek(max(0, handle.tell() - limit))
                data = handle.read(limit)
        except OSError:
            return ""
        return ANSI.sub("", data.decode(errors="replace"))

    async def stop(self) -> None:
        if self._stop is not None:
            try:
                await self._stop()
            except Exception as exc:
                logger.info("App not stopped by its launcher: %s", exc)
        await terminate(self.process)


async def terminate(process: asyncio.subprocess.Process) -> None:
    """Stops the app and every process it started (process group / tree), then waits for it."""
    if process.returncode is not None:
        return
    try:
        if os.name == "nt":
            killer = await asyncio.create_subprocess_exec("taskkill", "/F", "/T", "/PID", str(process.pid),
                                                          stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await killer.wait()
        else:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
                return
            except asyncio.TimeoutError:
                os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        await asyncio.wait_for(process.wait(), timeout=10)
    except asyncio.TimeoutError:
        pass


Launcher = Callable[[str, Path, dict[str, str], Path], Awaitable[RunningApp]]


async def launch_local(command: str, cwd: Path, env: dict[str, str], log_path: Path,
                       base_env: dict[str, str] | None = None) -> RunningApp:
    """
    Starts the command in its own process group, output to log_path (no sandbox: the agent passes one).
    base_env: the environment to start from (default: the engine's; sandbox plans pass one without secrets).
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    options: dict[str, Any] = {}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP          # type: ignore[attr-defined]
    else:
        options["start_new_session"] = True
        if Path("/bin/bash").exists():
            options["executable"] = "/bin/bash"
    with log_path.open("wb") as handle:
        process = await asyncio.create_subprocess_shell(
            command, cwd=str(cwd), env={**(os.environ if base_env is None else base_env), **env}, stdout=handle, stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.DEVNULL, **options)
    return RunningApp(process, log_path)


def sandboxed_launcher(context, writable: list[Path] | None = None) -> Launcher:
    """
    Launcher of the agent: the app runs in the chat's sandbox (writes only in the project and the work folders)
    as a background process of the chat terminal (engine/coding/workspace/shell_sessions.py: listed, stopped with the chat).
    """
    async def launch(command: str, cwd: Path, env: dict[str, str], log_path: Path) -> RunningApp:
        from engine.sandbox.core import PURPOSE_APP, plan_for

        # network on: the headless browser of the engine must reach the app's port
        plan = plan_for(context, purpose=PURPOSE_APP, writable=[cwd, *(writable or [])], cwd=cwd, include_project=False)
        shells = getattr(context.services, "shells", None)
        if shells is not None and os.name == "posix":
            name = f"app-check-{secrets.token_hex(3)}"
            # the plan wraps the line and gives its environment (no secrets, also in limits-only mode)
            line = shlex.join(["env", *[f"{key}={value}" for key, value in env.items()], "/bin/bash", "-c", command])
            background = await shells.start_background(context.conversation_id, name, line, cwd, log_path.parent,
                                                       plan=plan)
            try:
                background.announce_exit = False     # CarlEgid's own check: its exit is never an agent notice
            except AttributeError:
                pass
            return RunningApp(background.process, background.log_path,
                              stop=lambda: shells.stop_background(context.conversation_id, name))
        wrapped = shlex.join(plan.prefix + ["/bin/bash", "-c", command]) if plan.prefix else command
        return await launch_local(wrapped, cwd, env, log_path, base_env=plan.environment())
    return launch


def _answers(url: str) -> bool:
    """True when something answers HTTP at the URL (any status: a 404 or 500 page is still an answer)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))          # local: never through a proxy
    try:
        with opener.open(urllib.request.Request(url, method="GET"), timeout=2) as response:
            response.read(64)
        return True
    except urllib.error.HTTPError:
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def printed_urls(log: str) -> list[str]:
    """Local URLs the app printed (for apps that ignore PORT and choose their own)."""
    found = []
    for match in LOCAL_URL.finditer(log):
        url = match.group(0).rstrip(".,;)").replace("0.0.0.0", "127.0.0.1")
        if url not in found:
            found.append(url)
    return found


async def wait_until_ready(app: RunningApp, url: str, timeout_s: float, ready_text: str = "") -> tuple[str | None, str]:
    """(URL that answers, "") or (None, reason)."""
    deadline = time.monotonic() + timeout_s
    candidates = [url]
    parts = urlsplit(url)
    if parts.hostname in ("127.0.0.1", "localhost"):
        other = "localhost" if parts.hostname == "127.0.0.1" else "127.0.0.1"
        candidates.append(url.replace(f"//{parts.hostname}", f"//{other}", 1))
    while time.monotonic() < deadline:
        if app.returncode is not None:
            return None, f"the app exited with code {app.returncode}"
        log = app.log_text()
        if not ready_text or ready_text in log:
            for candidate in candidates + [u for u in printed_urls(log) if u not in candidates]:
                if await asyncio.to_thread(_answers, candidate):
                    if app.returncode is not None:        # the answer comes from another server (port in use)
                        return None, f"the app exited with code {app.returncode}"
                    return candidate, ""
        await asyncio.sleep(0.4)
    return None, f"the app did not answer within {timeout_s:.0f} s"
