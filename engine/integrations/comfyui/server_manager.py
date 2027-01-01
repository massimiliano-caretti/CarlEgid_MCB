"""
Starting and checking the ComfyUI server.

If ComfyUI is not already running and `autostart` is on, it is started as a
child process using the dedicated Python environment (~/miniforge3/envs/comfyui)
and we wait until it answers. The process log goes to data/comfyui.log.

Its PID is written next to the log (comfyui.pid): when the engine crashed, the ComfyUI it had started keeps
running with its VRAM and nobody stops it. The next engine finds the PID file at start and stops that process
(only after checking it is really that ComfyUI: same program and folder); it is started again when needed.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
from pathlib import Path
from urllib.parse import urlparse

import httpx

from engine.core.i18n import msg
from engine.core.platform.os_support import LINUX, current_os, kill_tree, process_cmdline, process_cwd
from engine.core.settings import ComfyUISettings
from engine.core.platform.http_client import make_client

logger = logging.getLogger(__name__)


class ComfyUIServerManager:
    def __init__(self, settings: ComfyUISettings, log_file: Path):
        self._settings = settings
        self._log_file = log_file
        self._process: subprocess.Popen | None = None
        self._start_lock = asyncio.Lock()
        self._pid_file = log_file.with_name("comfyui.pid")
        self.reap_orphan()

    def _is_our_comfyui(self, pid: int) -> bool:
        """The process is a ComfyUI started from the configured folder (never an unrelated process with a reused PID)."""
        try:
            if current_os() != LINUX:       # no /proc: psutil when installed, else unknown (never killed blindly)
                argv, folder = process_cmdline(pid), process_cwd(pid)
                if argv is None or folder is None:
                    return False
                cmdline, cwd = [part.encode() for part in argv], folder.resolve()
            else:
                cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
                cwd = Path(os.readlink(f"/proc/{pid}/cwd")).resolve()
        except (OSError, ValueError):
            return False                    # gone, not ours, or no /proc (other systems): never killed blindly
        root = Path(os.path.expanduser(str(self._settings.root_dir))).resolve()
        return cwd == root and any(Path(part.decode(errors="replace")).name == "main.py" for part in cmdline[1:3])

    def reap_orphan(self) -> bool:
        """Stops the ComfyUI an earlier (crashed) engine started; True when one was stopped."""
        try:
            pid = int(self._pid_file.read_text(encoding="utf-8").split()[0])
        except (OSError, ValueError, IndexError):
            return False
        stopped = False
        if pid > 1 and pid != os.getpid() and self._is_our_comfyui(pid):
            try:
                kill_tree(pid, force=False)             # started with its own session: the whole group
                stopped = True
                logger.warning("Stopped the ComfyUI (PID %s) left running by an earlier engine", pid)
            except (ProcessLookupError, PermissionError):
                pass
        try:
            self._pid_file.unlink()
        except OSError:
            pass
        return stopped

    def ended_here(self) -> bool:
        """The ComfyUI this engine started has exited (killed, crashed, out of memory): its prompts are lost."""
        return self._process is not None and self._process.poll() is not None

    def started_here(self) -> bool:
        """This engine started the ComfyUI that runs now (its VRAM is CarlEgid's to free; no network probe)."""
        return self._process is not None and self._process.poll() is None

    async def is_running(self) -> bool:
        try:
            async with make_client("local", timeout=3) as client:
                return (await client.get(f"{self._settings.base_url}/system_stats")).status_code == 200
        except httpx.HTTPError:
            return False

    async def ensure_running(self, on_status=None) -> None:
        """Makes sure ComfyUI answers; starts it if needed."""
        if await self.is_running():
            if self.ended_here():       # ours died and another ComfyUI answers on the port: not ours (ended_here False)
                self._process = None
            return
        async with self._start_lock:
            if await self.is_running():
                return
            if not self._settings.autostart:
                raise RuntimeError("ComfyUI is not running and automatic start is disabled.")
            if on_status:
                await on_status(msg("Starting ComfyUI (the first time it can take a minute)..."))
            self._start_process()
            await self._wait_until_ready()

    def _start_process(self) -> None:
        parsed = urlparse(self._settings.base_url)
        command = [
            str(self._settings.python_executable), "main.py",
            "--listen", parsed.hostname or "127.0.0.1", "--port", str(parsed.port or 8188),
            *self._settings.extra_args,
        ]
        logger.info("Starting ComfyUI: %s", " ".join(command))
        from engine.core.temporary_scope import outside
        with outside():                 # it serves every chat: never a temporary chat's folders
            self._log_file.parent.mkdir(parents=True, exist_ok=True)
            # The child process inherits the descriptor: our handle can be closed right away
            with self._log_file.open("ab") as log_handle:
                self._process = subprocess.Popen(
                    command, cwd=self._settings.root_dir, stdout=log_handle, stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            try:
                self._pid_file.write_text(f"{self._process.pid}\n", encoding="utf-8")
            except OSError as exc:
                logger.debug("ComfyUI PID file not written: %s", exc)

    async def _wait_until_ready(self) -> None:
        deadline = asyncio.get_running_loop().time() + self._settings.startup_timeout_s
        while asyncio.get_running_loop().time() < deadline:
            if self._process and self._process.poll() is not None:
                raise RuntimeError(f"ComfyUI exited at startup: see {self._log_file}")
            if await self.is_running():
                logger.info("ComfyUI ready")
                return
            await asyncio.sleep(2)
        raise RuntimeError(f"ComfyUI did not answer within {self._settings.startup_timeout_s:.0f}s: see {self._log_file}")

    def stop(self) -> None:
        """Stops ComfyUI only if it was started by this engine."""
        if self._process and self._process.poll() is None:
            self._process.terminate()
        if self._process is not None:
            try:
                self._pid_file.unlink()
            except OSError:
                pass

    def stop_and_wait(self, timeout_s: float = 30.0) -> bool:
        """
        Stops the ComfyUI this engine started and waits until it has exited (killed after timeout_s), so the next
        ensure_running() starts a fresh one (self_heal.py). False when this engine runs none (never another's).
        """
        process = self._process
        if process is None or process.poll() is not None:
            return False
        self.stop()
        try:
            process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            logger.warning("ComfyUI (PID %s) did not stop within %.0f s: killed", process.pid, timeout_s)
            process.kill()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                logger.warning("ComfyUI (PID %s) still running after the kill", process.pid)
        return True
