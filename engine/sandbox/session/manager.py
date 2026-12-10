"""
The session containers of this engine (one registry, MANAGER): one per chat and network state, started at the first
command that needs it, reused by every later command and turn, stopped when idle, when the chat is deleted and when
the engine stops; none survives a crash (the next start removes this engine's labelled containers).

  ensure(wanted)        the chat's container for these needs: the running one (same project, folders, image and
                        declaration), else a new one: the image must already be on this computer (never pulled,
                        never built), then `run -d`, the shell probe and the project's setup commands, once.
                        Returns an Outcome: the container, or why not (a reason code and its detail)
  acquire / release     a command runs in it now (never stopped while one runs)
  kill_marked           the processes of one command (and all they started) killed inside the container
  close_idle(idle_s)    stops the containers unused for idle_s and running nothing (busy_probe): the scheduler
  close_conversation    the chat's containers (chat deleted); close_all at engine shutdown
  cleanup_stale         at start: the containers of this engine (label carlegid.session=<instance>) left running by
                        a previous run are removed

The containers it runs are listed in <data_dir>/session_containers.json while any runs, so a start that finds the
file cleans up even when the feature has been switched off since. The instance is a hash of the data folder: a
staging copy (its own data folder) never removes this engine's containers, nor this engine the staging copy's.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from engine.sandbox.session import commands
from engine.sandbox.session.commands import ContainerSpec
from engine.sandbox.session.declared import Declaration

logger = logging.getLogger(__name__)

RUN_TIMEOUT_S = 120                     # `run -d` of a local image (never a pull)
PROBE_TIMEOUT_S = 20
IMAGE_RECHECK_S = 30.0                  # a missing image is looked for again after this long (it may be pulled now)
FAILED_RETRY_S = 300.0                  # a container that failed to start or set up is tried again after this long
MARKER = "session_containers.json"
OUTPUT_TAIL = 600

# Why a command did not run in the session container (the plan's session.reason; the UI translates the codes)
NO_RUNTIME, IMAGE_MISSING, BUILD_NEEDED = "no_runtime", "image_missing", "build_needed"
DECLARATION_ERROR = "declaration"
START_FAILED, SETUP_FAILED = "start_failed", "setup_failed"
SETUP_NOT_ALLOWED = "the setup needs the network (setup_network: true in .carlegid/sandbox.yaml) and it was not allowed"


class Outcome(NamedTuple):
    container: "SessionContainer | None"
    reason: str = ""
    detail: str = ""


@dataclass(frozen=True)
class Wanted:
    """What a plan needs from the chat's session container."""
    chat: str                               # the conversation id
    project: Path
    workspace: Path
    extra_rw: tuple[Path, ...]
    declaration: Declaration
    network: bool
    engine: str
    limits: Any = field(default=None, compare=False)
    setup_timeout_s: float = 600.0
    setup_online: bool = field(default=False, compare=False)   # the user allowed the networked setup (binding.py)

    @property
    def key(self) -> tuple[str, bool]:
        return self.chat, self.network

    def digest(self) -> str:
        text = json.dumps([self.declaration.digest(), str(self.project), str(self.workspace),
                           [str(path) for path in self.extra_rw], self.engine])
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@dataclass
class SessionContainer:
    spec: ContainerSpec
    digest: str
    chat_id: str
    started_at: float
    last_used: float
    shell: str = "/bin/bash"                # /bin/sh when the image has no bash
    busy: int = 0
    runs: int = 0
    start_s: float = 0.0
    setup_s: float = 0.0

    def public(self) -> dict[str, Any]:
        now = time.time()
        return {"name": self.spec.name, "runtime": Path(self.spec.engine).name, "image": self.spec.image,
                "project": self.spec.project.name, "network": self.spec.network, "busy": self.busy > 0,
                "runs": self.runs, "uptime_s": int(now - self.started_at), "idle_s": int(now - self.last_used),
                "start_s": round(self.start_s, 2), "setup_s": round(self.setup_s, 2)}


def _hash(text: str, length: int = 12) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


def _tail(text: str) -> str:
    lines = [line for line in (text or "").strip().splitlines() if line.strip()]
    return "\n".join(lines[-6:])[-OUTPUT_TAIL:]


class SessionContainers:
    def __init__(self) -> None:
        self._containers: dict[tuple[str, bool], SessionContainer] = {}
        self._lock = threading.Lock()
        self._starting: dict[tuple[str, bool], threading.Lock] = {}
        self._images: dict[tuple[str, str], tuple[bool, float]] = {}
        self._failed: dict[tuple[tuple[str, bool], str], tuple[str, str, float]] = {}
        self._setup_done: set[tuple[str, str, str]] = set()    # (chat, declaration, project) set up online
        self._chowned: set[tuple[str, str]] = set()
        self.told: set[tuple[str, str]] = set()        # (chat, reason) the model was already told about
        self.instance = ""
        self.marker: Path | None = None

    # ------------------------------------------------------------------ set-up
    def configure(self, data_dir: Path | str) -> None:
        """This engine's identity (its data folder) and its list of running containers."""
        real = os.path.realpath(str(data_dir))
        self.instance = _hash(real)
        self.marker = Path(real) / MARKER

    def _run(self, argv: list[str], timeout: float = PROBE_TIMEOUT_S) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as exc:
            return subprocess.CompletedProcess(argv, 124, "", f"timed out after {exc.timeout:.0f} s")
        except OSError as exc:
            return subprocess.CompletedProcess(argv, 127, "", str(exc))

    def _remember(self) -> None:
        """The marker file: the containers running now (removed when none runs)."""
        if self.marker is None:
            return
        with self._lock:
            running = [item.spec for item in self._containers.values()]
        try:
            if not running:
                self.marker.unlink(missing_ok=True)
                return
            data = {"instance": self.instance, "engine": running[0].engine, "containers": [s.name for s in running],
                    "updated": time.strftime("%Y-%m-%dT%H:%M:%S")}
            temporary = self.marker.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
            os.replace(temporary, self.marker)
        except OSError as exc:
            logger.debug("Session containers: marker not written: %s", exc)

    # ------------------------------------------------------------------ images
    def image_present(self, engine: str, image: str) -> bool:
        """The image is here (`image inspect`): a found one stays known, a missing one is looked for again."""
        key = (engine, image)
        known = self._images.get(key)
        if known is not None and (known[0] or time.monotonic() - known[1] < IMAGE_RECHECK_S):
            return known[0]
        present = self._run(commands.image_present(engine, image)).returncode == 0
        self._images[key] = (present, time.monotonic())
        return present

    def _image_path(self, engine: str, image: str) -> str:
        done = self._run(commands.image_env(engine, image))
        try:
            variables = json.loads(done.stdout or "null") if done.returncode == 0 else None
        except ValueError:
            variables = None
        for item in variables or []:
            if isinstance(item, str) and item.startswith("PATH="):
                return item[5:]
        return ""

    # ------------------------------------------------------------------ the container of a chat
    def _start_lock(self, key: tuple[str, bool]) -> threading.Lock:
        with self._lock:
            return self._starting.setdefault(key, threading.Lock())

    def get(self, key: tuple[str, bool]) -> SessionContainer | None:
        with self._lock:
            return self._containers.get(key)

    def ensure(self, wanted: Wanted) -> Outcome:
        """The chat's running container for these needs, started now if needed (in a worker thread: it may wait)."""
        declaration, key, digest = wanted.declaration, wanted.key, wanted.digest()
        with self._start_lock(key):
            current = self.get(key)
            if current is not None and current.digest == digest:
                current.last_used = time.time()
                return Outcome(current)
            if current is not None:                    # the project, its folders or its image changed
                self.stop(key)
            failed = self._failed.get((key, digest))
            if failed is not None and time.monotonic() - failed[2] < FAILED_RETRY_S:
                return Outcome(None, failed[0], failed[1])
            if declaration.error:
                return Outcome(None, DECLARATION_ERROR, declaration.error)
            if not self.image_present(wanted.engine, declaration.image):
                return Outcome(None, BUILD_NEEDED if declaration.build else IMAGE_MISSING,
                               declaration.build or f"{Path(wanted.engine).name} pull {declaration.image}")
            outcome = self._start(wanted, digest)
            if outcome.container is None:
                self._failed[(key, digest)] = (outcome.reason, outcome.detail, time.monotonic())
            return outcome

    def user_mode(self, engine: str) -> str:
        """Podman: keep-id (rootless). Docker: the user's uid/gid, or root when Docker is rootless (= the user)."""
        if Path(engine).name != "docker":
            return commands.USER_KEEP_ID
        from engine.sandbox.core.container import engine_rootless

        return commands.USER_ROOT_MAPPED if engine_rootless(engine) else commands.USER_ID

    def _spec(self, wanted: Wanted) -> ContainerSpec:
        chat, project = _hash(wanted.chat, 10), _hash(str(wanted.project))
        return ContainerSpec(
            wanted.engine, commands.container_name(self.instance or "local", chat, wanted.network),
            wanted.declaration.image, self.instance or "local", chat, wanted.project, wanted.workspace,
            wanted.extra_rw, wanted.declaration.mounts, wanted.declaration.env, wanted.network,
            commands.volume_name(self.instance or "local", project), self.user_mode(wanted.engine), wanted.limits,
            self._image_path(wanted.engine, wanted.declaration.image))

    def _start(self, wanted: Wanted, digest: str) -> Outcome:
        spec, began = self._spec(wanted), time.monotonic()
        if spec.user_mode == commands.USER_ID and (spec.engine, spec.volume) not in self._chowned:
            done = self._run(commands.volume_chown(spec.engine, spec.image, spec.volume), RUN_TIMEOUT_S)
            if done.returncode == 0:
                self._chowned.add((spec.engine, spec.volume))
        done = self._run(commands.run_arguments(spec), RUN_TIMEOUT_S)
        if done.returncode != 0 and "already in use" in (done.stderr or ""):
            self._run(commands.remove(spec.engine, [spec.name]))          # a leftover of the same name: gone, again
            done = self._run(commands.run_arguments(spec), RUN_TIMEOUT_S)
        if done.returncode != 0:
            self._run(commands.remove(spec.engine, [spec.name]))
            logger.warning("Session container %s did not start: %s", spec.name, _tail(done.stderr or done.stdout))
            return Outcome(None, START_FAILED, _tail(done.stderr or done.stdout) or f"exit {done.returncode}")
        container = SessionContainer(spec, digest, wanted.chat, time.time(), time.time(),
                                     start_s=time.monotonic() - began)
        with self._lock:
            self._containers[wanted.key] = container
        self._remember()
        probe = self._run(commands.shell_probe(spec.engine, spec.name))
        container.shell = (probe.stdout or "").strip().splitlines()[-1] if probe.returncode == 0 and \
            (probe.stdout or "").strip() else "/bin/sh"
        failure = self._setup(container, wanted)
        if failure:
            self.stop(wanted.key)
            return Outcome(None, SETUP_FAILED, failure)
        logger.info("Session container %s started (%s, %s, network %s) in %.1f s", spec.name, spec.image,
                    Path(spec.engine).name, "on" if spec.network else "off", time.monotonic() - began)
        return Outcome(container)

    def _setup(self, container: SessionContainer, wanted: Wanted) -> str:
        """
        The project's setup commands, once, in order; the first failure ends it (returned: "" = all done). With
        setup_network they run once per chat and declaration, each in a short networked container (what they write
        lands in the project or the cache volume, which both session containers share), and only when the user
        allowed it (Wanted.setup_online).
        """
        began, spec, declaration = time.monotonic(), container.spec, wanted.declaration
        online = declaration.setup_network
        done_key = (wanted.chat, declaration.digest(), str(wanted.project))
        if online and done_key in self._setup_done:
            return ""
        if online and not wanted.setup_online:
            return SETUP_NOT_ALLOWED
        for command in declaration.setup:
            left = wanted.setup_timeout_s - (time.monotonic() - began)
            if left <= 0:
                return f"the setup took longer than {wanted.setup_timeout_s:.0f} s (sandbox.container_setup_timeout_s)"
            argv = commands.setup_online(spec, command) if online else \
                commands.setup(spec.engine, spec.name, spec.project, command)
            done = self._run(argv, left)
            if done.returncode != 0:
                return f"`{command[:200]}` ended with exit {done.returncode}: {_tail(done.stderr or done.stdout)}"
        container.setup_s = time.monotonic() - began
        if online:
            with self._lock:
                self._setup_done.add(done_key)
        return ""

    def setup_pending(self, wanted: Wanted) -> bool:
        """The chat's container would run a networked setup now (so the user is asked first: binding.prepare)."""
        if not wanted.declaration.setup_network or not wanted.declaration.setup:
            return False
        current = self.get(wanted.key)
        if current is not None and current.digest == wanted.digest():
            return False
        return (wanted.chat, wanted.declaration.digest(), str(wanted.project)) not in self._setup_done

    # ------------------------------------------------------------------ while it runs
    def acquire(self, container: SessionContainer) -> None:
        with self._lock:
            container.busy += 1
            container.runs += 1
            container.last_used = time.time()

    def release(self, container: SessionContainer) -> None:
        with self._lock:
            container.busy = max(0, container.busy - 1)
            container.last_used = time.time()

    def kill_marked(self, container: SessionContainer, mark: str) -> bool:
        """The processes of one command killed inside the container; when that cannot be done, the container goes."""
        done = self._run(commands.kill_marked(container.spec.engine, container.spec.name, mark))
        if done.returncode == 0:
            return True
        logger.warning("Session container %s: a stopped command could not be killed inside (%s): removed",
                       container.spec.name, _tail(done.stderr))
        self.forget(container)
        return False

    def forget(self, container: SessionContainer) -> None:
        """Removes the container (gone, broken or no longer wanted); the next command starts a new one."""
        with self._lock:
            for key, item in list(self._containers.items()):
                if item is container:
                    del self._containers[key]
        self._run(commands.remove(container.spec.engine, [container.spec.name]))
        self._remember()

    # ------------------------------------------------------------------ stopping
    def stop(self, key: tuple[str, bool]) -> bool:
        container = self.get(key)
        if container is None:
            return False
        self.forget(container)
        logger.info("Session container %s stopped after %d commands", container.spec.name, container.runs)
        return True

    def close_conversation(self, chat: str) -> int:
        with self._lock:
            keys = [key for key in self._containers if key[0] == chat]
        self.told = {item for item in self.told if item[0] != chat}
        return sum(self.stop(key) for key in keys)

    def close_idle(self, idle_s: float) -> int:
        """Stops the containers unused for idle_s that run nothing (0 = every idle one); returns how many."""
        now, stopped = time.time(), 0
        with self._lock:
            candidates = [(key, item) for key, item in self._containers.items()
                          if item.busy == 0 and now - item.last_used >= idle_s]
        for key, container in candidates:
            if self._run(commands.busy_probe(container.spec.engine, container.spec.name)).returncode == 0:
                continue                            # a persistent shell or a background process still runs in it
            stopped += self.stop(key)
        return stopped

    def close_all(self) -> int:
        with self._lock:
            keys = list(self._containers)
        return sum(self.stop(key) for key in keys)

    def cleanup_stale(self, engine: str | None = None) -> int:
        """At start: this engine's labelled containers left by a previous run are removed; returns how many."""
        listed: dict[str, Any] = {}
        if self.marker is not None and self.marker.is_file():
            try:
                listed = json.loads(self.marker.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                listed = {}
        program = engine or str(listed.get("engine") or "")
        if not program or not self.instance:
            return 0
        with self._lock:
            ours = {item.spec.name for item in self._containers.values()}     # started by this run: they stay
        found = [name for name in (self._run(commands.list_instance(program, self.instance)).stdout or "").split()
                 if name not in ours]
        if found:
            self._run(commands.remove(program, found), RUN_TIMEOUT_S)
            logger.info("Session containers: %d left by a previous run removed", len(found))
        with self._lock:
            running = bool(self._containers)
        if not running and self.marker is not None:
            self.marker.unlink(missing_ok=True)
        return len(found)

    # ------------------------------------------------------------------ reading
    def containers(self) -> list[SessionContainer]:
        with self._lock:
            return list(self._containers.values())

    def count(self) -> int:
        with self._lock:
            return len(self._containers)

    def snapshot(self) -> list[dict[str, Any]]:
        return [item.public() for item in self.containers()]


MANAGER = SessionContainers()


def manager() -> SessionContainers:
    return MANAGER


__all__ = ["MANAGER", "Outcome", "SessionContainer", "SessionContainers", "Wanted", "manager"]
