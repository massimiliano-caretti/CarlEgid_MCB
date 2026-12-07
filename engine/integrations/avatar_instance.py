"""
CarlEgid's own avatar instance (owner 2026-11-11: "carlegid usa sì la libreria ma in modo indipendente all'interno di
carlegid"): the animated photograph of engine/integrations/avatar_photo.py is a PRIVATE `<COMMAND> serve` of the
avatar app that CarlEgid starts, watches and stops, never the owner's own avatar studio (its default port 8765): its
lip-sync, faces, mode and photograph never show up in, or fight with, the owner's studio.

  the instance   `<command> serve --host 127.0.0.1 --port <port> --mute --image <photo>`, its 3D state in CarlEgid's
                 own folder (env STORAGE_ENV = storage_dir, "" = the media folder's
                 avatar/heads, folders(); the avatar app's default, the owner's, is never used), working folder its avatar/
                 (no stray config file of the app read), log <data_dir>/logs/avatar_photo.log, PID <data_dir>/run/avatar_photo.pid.
                 --mute: the voice plays in the interface; the mouth still moves (lip_sync / set_talking).
  base_url(...)  where every operation goes: integrations.avatar_photo.url when set (an avatar app CarlEgid does not
                 start, only on purpose), else the private instance http://127.0.0.1:<port>
  ensure(...)    started when first needed (and at engine start, warm_up), answering within START_TIMEOUT_S; a dead
                 one is started again; head_3d (a saved 3D head) loaded read-only once it answers. Cheap when it
                 runs (no network probe). A missing command, a busy port or a failed start: False, logged, retried
                 after RETRY_S; the drawn companion stays, nothing fails.
  stop()         at engine shutdown: the process group terminated (killed after STOP_GRACE_S), never started again
  An instance left running by a crashed engine (its PID file, checked to be a `<COMMAND> serve` on our port) is
  stopped before a new one starts.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx

from engine.core.platform import program_paths
from engine.core.platform.http_client import LOCAL, make_client
from engine.core.platform.os_support import kill_tree, process_cmdline

logger = logging.getLogger(__name__)

HOST = "127.0.0.1"
START_TIMEOUT_S = 60.0                # a first start reads and analyses her photo
POLL_S = 0.5
PROBE_TIMEOUT_S = 2.0
HEAD_TIMEOUT_S = 60.0                 # loading a saved 3D head
RETRY_S = 60.0                        # a failed start is tried again after this long
STOP_GRACE_S = 5.0
# The avatar app's own names (a separate program): its command and the environment variables it reads
COMMAND = "avasynper_mcb"
STORAGE_ENV = "AVASYNPER_MCB__HEAD3D__STORAGE_DIR"
CONFIG_ENV = "AVASYNPER_MCB_CONFIG"


# --------------------------------------------------------------------------- #
# Where the instance lives (URL, folders, command)
# --------------------------------------------------------------------------- #

def private(found: dict) -> bool:
    """The avatar is CarlEgid's own instance (no explicit url)."""
    return not str(found.get("url") or "").strip()


def base_url(found: dict) -> str:
    explicit = str(found.get("url") or "").strip()
    return explicit.rstrip("/") if explicit else f"http://{HOST}:{int(found['port'])}"


LEGACY_HOME = "avatar_photo"           # <data_dir>/avatar_photo/heads: the shared place of before 2026-11-25
RESTORED = "current.npz"               # the head the avatar app restores from its storage folder at its start


def media_folder(data_dir: Path, face: str = "person") -> Path:
    """The avatar's part of a home's media folder: hers (the reference person's, engine/storage/media_home.py) or,
    for CarlEgid's own face or a person without a folder of her own, CarlEgid's."""
    from engine.core import persons
    from engine.storage import media_home

    home = (media_home.person_home(data_dir, persons.MAIN) if face == "person" else None) or \
        media_home.system_home(data_dir)
    return media_home.media_of(home) / "avatar"


def folders(found: dict, data_dir: Path | None, face: str = "person") -> dict[str, Path] | None:
    """{home, storage, legacy_storage, log, pid} under CarlEgid's data folder; None without one (never the avatar app's own
    default). The animated photograph's material is the person's (the owner, 2026-11-25): her media folder's
    avatar/heads (CarlEgid's own head: his); legacy_storage, the shared place of before, is still read until the
    migration moves it (engine/maintenance/media_migration), and is the storage itself while it holds the head the
    instance restores (RESTORED) and her media folder does not. media_home not configured: the place of before."""
    if data_dir is None:
        return None
    from engine.storage import media_home

    root = Path(data_dir).expanduser().resolve()
    configured = str(found.get("storage_dir") or "").strip()
    legacy = root / LEGACY_HOME / "heads"
    if configured:                                       # chosen on purpose: exactly that folder, as before
        home, storage = root / LEGACY_HOME, Path(configured).expanduser().resolve()
    elif media_home.governs(root):
        home = media_folder(root, face)
        storage = home / "heads"
        if (legacy / RESTORED).is_file() and not (storage / RESTORED).is_file():
            storage = legacy                             # her head of before, restored at the start, until migrated
    else:
        home, storage = root / LEGACY_HOME, legacy
    return {"home": home, "storage": storage, "legacy_storage": legacy,
            "log": root / "logs" / "avatar_photo.log", "pid": root / "run" / "avatar_photo.pid"}


def command(found: dict, photo: Path | None) -> list[str] | None:
    """The serve command line, or None when its program is not installed."""
    words = shlex.split(str(found.get("command") or COMMAND))
    program = program_paths.which(words[0]) if words else None     # PATH, then the extra program folders
    if program is None:
        return None
    line = [program, *words[1:], "serve", "--host", HOST, "--port", str(int(found["port"])), "--mute"]
    return [*line, "--image", str(photo)] if photo is not None else line


# --------------------------------------------------------------------------- #
# The process: start, watch, restart, stop
# --------------------------------------------------------------------------- #

class AvatarInstance:
    def __init__(self, spawn=subprocess.Popen):
        self._spawn = spawn                       # replaced by a fake in the tests
        self._process: Any = None
        self._pid_file: Path | None = None
        self._ready = False
        self._failed_at = float("-inf")
        self._missing_logged = False
        self._closed = False                      # the engine is stopping: never started again
        self.starts = 0                           # successful starts: a new one holds her photo and head again
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _guard(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock, self._lock_loop = asyncio.Lock(), loop
        return self._lock

    async def ensure(self, found: dict, data_dir: Path | None, photo: Path | None = None, mode: str = "2d") -> bool:
        """The private instance answers (started or started again when needed); True for an explicit url."""
        if not private(found):
            return True                           # an avatar app chosen on purpose: not CarlEgid's to start
        if not found.get("enabled") or self._closed:
            return False
        if self._ready and self.running():
            return True
        async with self._guard():
            if self._ready and self.running():
                return True
            if self._closed:
                return False
            if self._process is not None:
                logger.warning("CarlEgid's avatar instance exited (code %s): starting it again",
                               self._process.poll())
                self._process, self._ready = None, False
            if time.monotonic() - self._failed_at < RETRY_S:
                return False
            self._ready = await self._start(found, data_dir, photo, mode)
            if not self._ready:
                self._failed_at = time.monotonic()
            else:
                self.starts += 1
            return self._ready

    async def _start(self, found: dict, data_dir: Path | None, photo: Path | None, mode: str) -> bool:
        where = folders(found, data_dir)
        if where is None:
            logger.warning("CarlEgid's avatar instance not started: no CarlEgid data folder for its state")
            return False
        line = await asyncio.to_thread(command, found, photo)    # a program lookup on disk: 263 ms on a busy disk
        if line is None:
            log = logger.info if not self._missing_logged else logger.debug
            log("The avatar app is not installed (%s not found): the drawn companion stays", found.get("command"))
            self._missing_logged = True
            return False
        url = base_url(found)
        if await asyncio.to_thread(self.reap_orphan, where["pid"], int(found["port"])):
            deadline = time.monotonic() + STOP_GRACE_S
            while time.monotonic() < deadline and await answers(url):    # its port freed
                await asyncio.sleep(POLL_S)
        if await answers(url):
            logger.error("CarlEgid's avatar instance port %s is taken by another program: set "
                         "integrations.avatar_photo.port to a free one", found["port"])
            return False
        try:
            await asyncio.to_thread(self._launch, line, where)
        except OSError as exc:
            logger.warning("CarlEgid's avatar instance did not start: %s", exc)
            return False
        logger.info("Starting CarlEgid's avatar instance on %s (state in %s): %s", url, where["storage"],
                    shlex.join(line))
        if not await self._wait(url, where["log"]):
            await self._terminate()
            return False
        await self._load_head(found, url, mode)
        logger.info("CarlEgid's avatar instance ready on %s", url)
        return True

    def _launch(self, line: list[str], where: dict[str, Path]) -> None:
        for folder in (where["home"], where["storage"], where["log"].parent, where["pid"].parent):
            folder.mkdir(parents=True, exist_ok=True)
        environment = {**os.environ, STORAGE_ENV: str(where["storage"])}
        environment.pop(CONFIG_ENV, None)         # the owner's own config file is not this instance's
        with where["log"].open("ab") as log_handle:           # the child inherits the descriptor
            self._process = self._spawn(line, cwd=str(where["home"]), env=environment, stdout=log_handle,
                                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        self._pid_file = where["pid"]
        try:
            where["pid"].write_text(f"{self._process.pid}\n", encoding="utf-8")
        except OSError as exc:
            logger.debug("Avatar instance PID file not written: %s", exc)

    async def _wait(self, url: str, log: Path) -> bool:
        deadline = time.monotonic() + START_TIMEOUT_S
        while time.monotonic() < deadline:
            if not self.running():
                logger.warning("CarlEgid's avatar instance exited at start: see %s", log)
                return False
            if await answers(url):
                return True
            await asyncio.sleep(POLL_S)
        logger.warning("CarlEgid's avatar instance did not answer within %.0f s: see %s", START_TIMEOUT_S, log)
        return False

    async def _load_head(self, found: dict, url: str, mode: str) -> None:
        """head_3d read-only into the instance (load_avatar_3d writes nothing to it), then the chosen mode again
        (loading switches to 3D)."""
        head = str(found.get("head_3d") or "").strip()
        if not head:
            return
        path = Path(head).expanduser().resolve()
        if not path.is_file():
            logger.warning("integrations.avatar_photo.head_3d %s does not exist: no 3D head", path)
            return
        reply = await operation(url, "load_avatar_3d", {"path": str(path)}, HEAD_TIMEOUT_S)
        if not (reply and reply.get("ok", True)):
            logger.warning("CarlEgid's avatar instance did not load the 3D head %s: %s", path, (reply or {}).get("error"))
        await operation(url, "set_mode", {"mode": mode}, PROBE_TIMEOUT_S)

    async def stop(self) -> None:
        """At engine shutdown: stops the instance this engine started (nothing else); never started again."""
        self._closed = True
        await self._terminate()

    async def _terminate(self) -> None:
        process, self._process, self._ready = self._process, None, False
        if process is not None and process.poll() is None:
            try:
                kill_tree(process.pid, force=False)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                await asyncio.to_thread(process.wait, STOP_GRACE_S)
            except subprocess.TimeoutExpired:
                kill_tree(process.pid, force=True)
            logger.info("CarlEgid's avatar instance stopped")
        if self._pid_file is not None:
            self._pid_file.unlink(missing_ok=True)

    def reap_orphan(self, pid_file: Path, port: int) -> bool:
        """Stops the instance a crashed engine left running (only a `<COMMAND> serve` on our port)."""
        try:
            pid = int(pid_file.read_text(encoding="utf-8").split()[0])
        except (OSError, ValueError, IndexError):
            return False
        argv = process_cmdline(pid) if pid > 1 and pid != os.getpid() else None
        ours = bool(argv) and any(COMMAND in part for part in argv) and "serve" in argv \
            and str(port) in argv
        if ours:
            try:
                kill_tree(pid, force=False)
                logger.warning("Stopped CarlEgid's avatar instance (PID %s) left running by an earlier engine", pid)
            except (ProcessLookupError, PermissionError):
                ours = False
        pid_file.unlink(missing_ok=True)
        return ours


# --------------------------------------------------------------------------- #
# HTTP helpers (no dependency on avatar_photo: it imports this module)
# --------------------------------------------------------------------------- #

async def answers(url: str) -> bool:
    try:
        async with make_client(LOCAL, timeout=PROBE_TIMEOUT_S) as client:
            return (await client.get(f"{url}/embed")).status_code == 200
    except httpx.HTTPError:
        return False


async def operation(url: str, name: str, arguments: dict, timeout: float) -> dict | None:
    try:
        async with make_client(LOCAL, timeout=timeout) as client:
            reply = await client.post(f"{url}/api/operations/{name}", json=arguments)
        return reply.json() if reply.status_code < 500 else None
    except (httpx.HTTPError, ValueError):
        return None


INSTANCE = AvatarInstance()
