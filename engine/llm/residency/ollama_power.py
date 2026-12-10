"""
The ON / OFF switch of the chat bar (web interface and VS Code): Ollama and the memory of its models.

  OFF   every loaded model is unloaded at once (chat, vision, embedding models: the GPU / RAM is freed), then the Ollama
        server itself is stopped when CarlEgid is allowed to: a server CarlEgid started, a server of the same user
        (`ollama serve`, the macOS app, the Windows tray app), or a system service through a password-less rule the
        owner set once (`sudo -n` on Linux: see SERVICE_HINT). When the service cannot be stopped without the owner's
        password, the models are still unloaded and the answer says how to allow it.
  ON    the server is started when it is not answering (a system service through the same rule, else `ollama serve`
        started by CarlEgid in the background), then the selected model — or the default one — is loaded with the
        context the memory planner chooses (the same load as the start-up warm-up).
  CarlEgid's own llama-server (the owner, 2026-12-10: the switch did not see it, so a chat on a llama.cpp model showed
  "off" while its model filled the GPU): its model counts as loaded; OFF stops it too (never under a running request);
  ON with a model it serves starts it instead of loading the model on Ollama (Ollama is then not needed).

Nothing is installed; every command is a fixed argument list (no shell). Owner only (engine/api/routes/system/ollama_power.py).
"""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import shutil
import subprocess
import time
from typing import Any, Awaitable, Callable

from engine.core.service_views import ModelAccess, ModelTools

logger = logging.getLogger(__name__)

START_WAIT_S = 25.0                      # how long ON waits for a server it started to answer
STOP_WAIT_S = 10.0                       # how long OFF waits for a stopped server to go away
UNLOAD_WAIT_S = 90.0                     # how long OFF waits for Ollama to free the models (a 30B one takes ~25 s)
# How ON loads a model: (model name of the services, async load(services, name, evict)), given by engine/app/warm_up.py
# when the engine starts (the loader needs the agent's context size: a layer above this one). None: ON starts the server
# and loads nothing.
WARM_UP: tuple[Callable[[Any], str], Callable[..., Awaitable[bool]]] | None = None

# One-time rule the owner can add so CarlEgid may stop / start a system service without a password (Linux)
SERVICE_HINT = {
    "snap": "sudo visudo -f /etc/sudoers.d/carlegid-ollama   then add the line:   "
            "{user} ALL=(root) NOPASSWD: /usr/bin/snap stop ollama, /usr/bin/snap start ollama",
    "systemd": "sudo visudo -f /etc/sudoers.d/carlegid-ollama   then add the line:   "
               "{user} ALL=(root) NOPASSWD: /usr/bin/systemctl stop ollama, /usr/bin/systemctl start ollama",
}


def _user() -> str:
    try:
        return os.getlogin()
    except OSError:
        return os.environ.get("USER") or os.environ.get("USERNAME") or "your-user"


def _run(args: list[str], timeout: float = 20.0) -> tuple[bool, str]:
    """A fixed command without a shell: (succeeded, short output)."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    return done.returncode == 0, (done.stderr or done.stdout or "").strip()[:300]


def _is_server(name: str, cmdline: list[str]) -> bool:
    """
    An Ollama SERVER process: `ollama serve` (a service, a user's terminal, the child of the desktop app). Not the
    `ollama run` / `pull` / `create` command of a user's terminal: stopping the switch must never kill those (a
    download or an interactive session of the user), nor let one of them decide how the server is managed.
    """
    program = os.path.basename(cmdline[0]).lower() if cmdline else name
    return (name.startswith("ollama") or program.startswith("ollama")) and "serve" in (arg.lower() for arg in cmdline[1:])


def _ollama_processes(servers_only: bool = False) -> list[Any]:
    """The running Ollama processes (psutil when available); servers_only: only the servers (_is_server)."""
    try:
        import psutil
    except ImportError:
        return []
    for _attempt in range(2):
        try:
            processes = list(psutil.process_iter(["name", "cmdline", "username", "exe"]))
            break
        except OSError:                                     # /proc read while another thread closed its descriptor:
            processes = []                                  # once more, then "none seen" (never a 500 to the page)
    found = []
    for proc in processes:
        try:
            name = (proc.info.get("name") or "").lower()
            cmdline = [str(arg) for arg in proc.info.get("cmdline") or []]
            if _is_server(name, cmdline) or (not servers_only and name.startswith("ollama")):
                found.append(proc)
        except Exception:                                   # a process that vanished / is not readable
            continue
    return found


def management() -> str:
    """How Ollama runs on this computer: snap | systemd | user | app | none."""
    system = platform.system()
    if system == "Darwin":
        return "app" if _ollama_processes() else "none"
    if system == "Windows":
        return "user" if _ollama_processes() else "none"
    for proc in _ollama_processes(servers_only=True):
        try:
            exe = proc.info.get("exe") or ""
            if "/snap/" in exe:
                return "snap"
            if proc.info.get("username") == "ollama" or proc.info.get("username") == "root":
                return "systemd"
            return "user"
        except Exception:
            continue
    if shutil.which("snap") and _run(["snap", "services", "ollama"], 5)[0]:
        return "snap"
    if shutil.which("systemctl") and _run(["systemctl", "cat", "ollama"], 5)[0]:
        return "systemd"
    return "none"


def own_server(services: ModelAccess) -> Any:
    """CarlEgid's llama-server backend (services.ollama.dispatch) when this engine has one, else None."""
    backend = getattr(getattr(services, "ollama", None), "dispatch", None)
    return backend if backend is not None and hasattr(backend, "stop_for_switch") else None


class OllamaPower:
    """State of the switch and the two actions; one per engine (services.ollama_power)."""

    def __init__(self, services: ModelTools):
        self.services = services
        self._started: subprocess.Popen | None = None      # a server CarlEgid started itself
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ #

    async def status(self) -> dict[str, Any]:
        ollama = self.services.ollama
        running = await ollama.is_available()
        loaded: list[str] = []
        if running:
            try:
                loaded = [m.get("name") or m.get("model") for m in await ollama.loaded_models(max_age=0)]
            except Exception:
                loaded = []
        backend = own_server(self.services)
        served_model = getattr(backend, "served_model", None) if backend is not None else None
        entry = served_model() if callable(served_model) else None
        served = (entry or {}).get("name")                    # the server running now (an /api/ps-like entry)
        on = (running and bool(loaded)) or bool(served)
        if served and served not in loaded:
            loaded = [*loaded, served]
        # management() lists the processes and may run `snap` / `systemctl` (seconds): never on the event loop
        return {"running": running, "loaded": loaded, "on": on,
                "management": await asyncio.to_thread(management), "system": platform.system()}

    # ------------------------------------------------------------------ #

    async def off(self) -> dict[str, Any]:
        """Unloads every model, then stops the server when allowed. Never raises: the answer says what happened."""
        async with self._lock:
            ollama = self.services.ollama
            unloaded: list[str] = []
            backend = own_server(self.services)
            if backend is not None:
                try:
                    stopped_model = await backend.stop_for_switch()
                except Exception as exc:                      # never raises: the answer still says the rest
                    logger.warning("Model switch OFF: llama-server not stopped: %r", exc)
                    stopped_model = None
                if stopped_model:
                    unloaded.append(stopped_model)
            if await ollama.is_available():
                for running in await ollama.loaded_models(max_age=0):
                    name = running.get("name") or running.get("model")
                    unloaded.append(name)
                    await self._unload(name)
                left = await self._wait_unloaded()
                if left:
                    logger.warning("Ollama switch OFF: still in memory after %.0f s: %s", UNLOAD_WAIT_S, left)
            stopped, note = await asyncio.to_thread(self._stop_server)
            residency = getattr(self.services, "residency", None)
            if residency is not None:
                residency.invalidate()
            logger.info("Ollama switch OFF: unloaded %s; server stopped: %s %s", unloaded or "nothing", stopped, note)
            return {"unloaded": unloaded, "server_stopped": stopped, "note": note, **(await self.status())}

    async def _unload(self, name: str) -> None:
        try:
            await self.services.ollama.unload_model(name)
        except Exception as exc:
            logger.warning("Model %s not unloaded: %r", name, exc)

    async def _wait_unloaded(self) -> list[str]:
        """Waits until Ollama lists no model (UNLOAD_WAIT_S at most). Returns the models still in memory."""
        ollama = self.services.ollama
        deadline = time.monotonic() + UNLOAD_WAIT_S
        while True:
            try:
                left = [m.get("name") or m.get("model") for m in await ollama.loaded_models(max_age=0)]
            except Exception:
                return []
            if not left or time.monotonic() >= deadline:
                return left
            await asyncio.sleep(1.0)

    def _stop_server(self) -> tuple[bool, str]:
        how = management()
        if self._started is not None and self._started.poll() is None:
            self._started.terminate()
            try:
                self._started.wait(STOP_WAIT_S)
            except subprocess.TimeoutExpired:
                self._started.kill()
            self._started = None
            return True, ""
        system = platform.system()
        if how == "snap":
            ok, out = _run(["sudo", "-n", "snap", "stop", "ollama"])
            return (True, "") if ok else (False, "models unloaded; the Ollama service needs your password to stop. "
                                          "To let CarlEgid stop / start it: " + SERVICE_HINT["snap"].format(user=_user()))
        if how == "systemd":
            ok, out = _run(["sudo", "-n", "systemctl", "stop", "ollama"])
            return (True, "") if ok else (False, "models unloaded; the Ollama service needs your password to stop. "
                                          "To let CarlEgid stop / start it: " + SERVICE_HINT["systemd"].format(user=_user()))
        if system == "Darwin":
            ok, out = _run(["osascript", "-e", 'quit app "Ollama"'])
            if ok:
                return True, ""
        if system == "Windows":
            ok_app, _ = _run(["taskkill", "/IM", "ollama app.exe", "/F"])
            ok_srv, _ = _run(["taskkill", "/IM", "ollama.exe", "/F"])
            return (ok_app or ok_srv), ""
        terminated = False
        for proc in _ollama_processes(servers_only=True):    # a user's `ollama serve`
            try:
                if proc.username() == _user() or os.name != "posix":
                    proc.terminate()
                    terminated = True
            except Exception:
                continue
        return terminated, "" if terminated else "models unloaded; the Ollama server is not stopped (not owned by you)"

    # ------------------------------------------------------------------ #

    async def on(self, model: str = "") -> dict[str, Any]:
        """Starts the server when needed, then loads the chosen (or default) model."""
        async with self._lock:
            ollama = self.services.ollama
            note = ""
            backend = own_server(self.services)
            if backend is not None and WARM_UP is not None:
                name = model or WARM_UP[0](self.services)
                if backend.handles(name):                     # served by CarlEgid's llama-server: Ollama not needed
                    try:
                        loaded = await backend.load_for_switch(name)
                    except Exception as exc:
                        logger.warning("Model switch ON: %s not started on llama-server: %s", name, exc)
                        loaded, note = False, f"model {name} not loaded: {exc}"
                    residency = getattr(self.services, "residency", None)
                    if residency is not None:
                        residency.invalidate()
                    return {"loaded_model": name if loaded else "", "note": note, **(await self.status())}
            if not await ollama.is_available():
                started, note = await asyncio.to_thread(self._start_server)
                if started:
                    deadline = time.monotonic() + START_WAIT_S
                    while time.monotonic() < deadline and not await ollama.is_available():
                        await asyncio.sleep(0.5)
                if not await ollama.is_available():
                    return {"loaded_model": "", "note": note or "Ollama did not start", **(await self.status())}
            if WARM_UP is None:
                return {"loaded_model": "", "note": note or "no model loader in this engine", **(await self.status())}
            model_name, load_model = WARM_UP
            name = model or model_name(self.services)
            try:
                loaded = await load_model(self.services, name, evict=True)
            except Exception as exc:
                logger.warning("Ollama switch ON: model %s not loaded: %s", name, exc)
                loaded, note = False, f"model {name} not loaded: {exc}"
            return {"loaded_model": name if loaded else "", "note": note, **(await self.status())}

    def _start_server(self) -> tuple[bool, str]:
        how = management()
        if how == "snap":
            ok, _ = _run(["sudo", "-n", "snap", "start", "ollama"])
            if ok:
                return True, ""
            return False, ("the Ollama service needs your password to start: run `sudo snap start ollama`, or allow "
                           "CarlEgid once: " + SERVICE_HINT["snap"].format(user=_user()))
        if how == "systemd":
            ok, _ = _run(["sudo", "-n", "systemctl", "start", "ollama"])
            if ok:
                return True, ""
            return False, ("the Ollama service needs your password to start: run `sudo systemctl start ollama`, or "
                           "allow CarlEgid once: " + SERVICE_HINT["systemd"].format(user=_user()))
        if platform.system() == "Darwin" and _run(["open", "-a", "Ollama"])[0]:
            return True, ""
        binary = shutil.which("ollama")
        if not binary:
            return False, "the `ollama` program is not installed (https://ollama.com/download)"
        flags = {}
        if os.name == "nt":
            flags["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            flags["start_new_session"] = True
        self._started = subprocess.Popen([binary, "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, **flags)
        return True, ""
