"""
Container backend of the task sandbox (Podman / Docker): an OPTIONAL profile, off by default (owner decision D108).

agent.sandbox_backend chooses the isolation of the task profile:

  bubblewrap  (default) bubblewrap; where it cannot isolate, a container only when agent.sandbox_container is auto and
              the image is ALREADY on the computer (the fallback that existed before), otherwise resource limits only
  container   always a container: no engine installed or the image not pulled yet = the run is REFUSED (fail closed)
              with what to do; CarlEgid never falls back silently to an unisolated run
  auto        bubblewrap when it works, otherwise a container when an engine is installed (refused, like
              "container", while its image is missing), otherwise resource limits only

The engine: agent.sandbox_container_engine (auto = podman, then docker: podman runs rootless without a root daemon).
The image (agent.sandbox_container_image) is downloaded ONLY by pull_image(), the explicit first-use step the user
starts (Settings > Folder permissions "Download the sandbox image", with its size) or the `<engine> pull` command shown by
the doctor; a run never pulls (`--pull never`).

What a container run sees mirrors the task profile: the image's file system (thrown away with the container), the working, scratch and
approved folders read-write and the toolchains / approved reads read-only, all at their host paths; an empty HOME
and /tmp; a per-project cache folder (pip / uv / npm caches: the requirements are downloaded once per project) at
CACHE_MOUNT; no capabilities, no new privileges; network "none" unless the policy opens it; GPU only when the run
asks for it AND agent.sandbox_container_gpu is on; the resource limits as --memory / --memory-swap / --pids-limit
and ulimits (CPU time, open files, file size). The secret variables of the environment are never passed. Every
container carries the label carlegid.run=<id>: a run that times out or is cancelled is removed by that label
(remove_containers), so no container outlives its run.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.platform import net_activity
from engine.sandbox.core.profiles import logger
from engine.sandbox.core import detection as _detection_module   # patched names: read at call time

if TYPE_CHECKING:
    from engine.sandbox.core.limits import ResourceLimits

BACKEND_BUBBLEWRAP, BACKEND_CONTAINER, BACKEND_AUTO = "bubblewrap", "container", "auto"
BACKENDS = (BACKEND_BUBBLEWRAP, BACKEND_CONTAINER, BACKEND_AUTO)
# What select_backend() decides for one run
USE_BUBBLEWRAP, USE_CONTAINER, USE_NONE, USE_REFUSED = "bubblewrap", "container", "none", "refused"
ENGINES = ("podman", "docker")
RUN_LABEL = "carlegid.run"
CACHE_MOUNT = "/var/cache/carlegid"
# Compressed download sizes (MB) of the images the settings document, for the first-use message
IMAGE_SIZES_MB = {"python:3.12-slim": 43}
PULL_TIMEOUT_S = 1800
PROBE_TIMEOUT_S = 20
REFUSAL_SCRIPT = "import sys; sys.stderr.write(sys.argv[1] + '\\n'); sys.exit(126)"


def normalize_backend(agent: Any) -> str:
    text = str(getattr(agent, "sandbox_backend", BACKEND_BUBBLEWRAP) or BACKEND_BUBBLEWRAP).strip().lower()
    return text if text in BACKENDS else BACKEND_BUBBLEWRAP


def engine_for(agent: Any = None) -> str | None:
    """The engine program: the one the settings name, or podman then docker (auto); None = none installed."""
    wanted = str(getattr(agent, "sandbox_container_engine", "auto") or "auto").strip().lower()
    if wanted in ENGINES:
        return shutil.which(wanted)
    return _detection_module.container_runtime()


def image_of(agent: Any) -> str:
    return str(getattr(agent, "sandbox_container_image", "") or "").strip()


def image_size_mb(image: str) -> int | None:
    """The documented compressed size of the image (None = not known)."""
    short = image.rsplit("/", 1)[-1]
    return IMAGE_SIZES_MB.get(short)


def image_present(engine: str | None, image: str) -> bool:
    """The image is already on the computer (`image inspect`; cached, cleared after a pull)."""
    if not engine or not image:
        return False
    key = f"container:{engine}:{image}"
    cache = _detection_module._probe_cache
    if key not in cache:
        try:
            cache[key] = subprocess.run([engine, "image", "inspect", image], capture_output=True,
                                        timeout=PROBE_TIMEOUT_S).returncode == 0
        except (OSError, subprocess.SubprocessError):
            cache[key] = False
    return cache[key]


def engine_rootless(engine: str | None) -> bool | None:
    """True when the engine runs without root (rootless podman / rootless docker); None = unknown."""
    if not engine:
        return None
    key = f"rootless:{engine}"
    cache = _detection_module._probe_cache
    if key not in cache:
        name = Path(engine).name
        argv = [engine, "info", "--format", "{{.Host.Security.Rootless}}" if name == "podman" else "{{json .SecurityOptions}}"]
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=PROBE_TIMEOUT_S)
            text = (done.stdout or "").strip().lower()
            cache[key] = None if done.returncode else (text == "true" if name == "podman" else "rootless" in text)
        except (OSError, subprocess.SubprocessError):
            cache[key] = None
    return cache[key]


def first_use_text(engine: str, image: str) -> str:
    """The run refusal while the image is missing: what it is, its size, how to download it (the user's choice)."""
    size = image_size_mb(image)
    weight = f"about {size} MB" if size else "size not known in advance"
    return (f"[sandbox refused: the container sandbox is selected (agent.sandbox_backend) but its image {image} is not "
            f"on this computer yet ({weight} to download). CarlEgid never downloads it by itself: ask the user to "
            f"download it once from Settings > Folder permissions (\"Download the sandbox image\") or with "
            f"`{Path(engine).name} pull {image}`, or to switch agent.sandbox_backend back to bubblewrap. Nothing ran.]")


def missing_engine_text() -> str:
    return ("[sandbox refused: the container sandbox is selected (agent.sandbox_backend: container) but neither podman "
            "nor docker is installed (or agent.sandbox_container_engine names one that is missing). Ask the user to "
            "install Podman (preferred, rootless) or Docker, or to switch agent.sandbox_backend back to bubblewrap. "
            "Nothing ran.]")


def select_backend(agent: Any = None) -> tuple[str, str]:
    """
    The isolation of a task-profile run: (USE_BUBBLEWRAP | USE_CONTAINER | USE_NONE | USE_REFUSED, refusal text).
    USE_NONE = resource limits only (warned and confirmed per project, as before); USE_REFUSED = nothing runs.
    """
    backend = normalize_backend(agent)
    if backend == BACKEND_CONTAINER:
        engine = engine_for(agent)
        if not engine:
            return USE_REFUSED, missing_engine_text()
        image = image_of(agent)
        if not image_present(engine, image):
            return USE_REFUSED, first_use_text(engine, image)
        return USE_CONTAINER, ""
    if _detection_module.bwrap_works():
        return USE_BUBBLEWRAP, ""
    if backend == BACKEND_AUTO:
        engine = engine_for(agent)
        if not engine:
            return USE_NONE, ""
        image = image_of(agent)
        if not image_present(engine, image):
            return USE_REFUSED, first_use_text(engine, image)
        return USE_CONTAINER, ""
    # bubblewrap backend that cannot isolate: the earlier fallback (an image already pulled, sandbox_container auto)
    return (USE_CONTAINER, "") if _detection_module.container_ready(agent) else (USE_NONE, "")


def refusal_prefix(text: str) -> list[str]:
    """A prefix that runs nothing: whatever command follows, it prints the refusal and exits 126 (fail closed)."""
    return [sys.executable, "-c", REFUSAL_SCRIPT, text]


def is_refusal(prefix: list[str]) -> bool:
    return len(prefix) >= 4 and prefix[1:3] == ["-c", REFUSAL_SCRIPT]


def new_run_id() -> str:
    return uuid.uuid4().hex[:16]


def run_id_of(argv: list[str]) -> str:
    """The carlegid.run label of a container command line ("" = not a container run)."""
    for part in argv:
        if part.startswith(f"{RUN_LABEL}="):
            return part.split("=", 1)[1]
    return ""


def cache_dir(project: Path | None) -> Path | None:
    """
    The per-project cache folder (pip / uv / npm downloads) mounted at CACHE_MOUNT; None = not creatable. A temporary
    chat's run gets one inside the chat's tmp/ (the container writes it from its own process: it goes with the chat).
    """
    if project is None:
        return None
    from engine.core.temporary_scope import current
    layout = current()
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "carlegid" / "sandbox-container" \
        if layout is None else Path(layout.tmp_dir) / "sandbox-container"
    folder = base / hashlib.sha256(os.path.realpath(project).encode("utf-8")).hexdigest()[:16]
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("Container sandbox: no cache folder for %s: %s", project, exc)
        return None
    return folder


def _limit_arguments(limits: "ResourceLimits | None") -> list[str]:
    if limits is None:
        return []
    arguments: list[str] = []
    if limits.memory_mb:
        arguments += ["--memory", f"{limits.memory_mb}m", "--memory-swap", f"{limits.memory_mb}m"]   # no swap
    if limits.processes:
        arguments += ["--pids-limit", str(limits.processes)]
    if limits.cpus:
        arguments += ["--cpus", f"{limits.cpus:g}"]
    if limits.cpu_s:
        arguments += ["--ulimit", f"cpu={limits.cpu_s}:{limits.cpu_s + 5}"]     # soft: SIGXCPU, hard: SIGKILL
    if limits.open_files:
        arguments += ["--ulimit", f"nofile={limits.open_files}:{limits.open_files}"]
    if limits.file_size_mb:
        size = limits.file_size_mb * 1024 * 1024
        arguments += ["--ulimit", f"fsize={size}:{size}"]
    return arguments


def container_arguments(engine: str, image: str, workspace: Path, writable: list[Path], readable: list[Path], cwd: Path,
                        network: bool, gpu: bool, agent: Any = None, scratch: Path | None = None,
                        limits: "ResourceLimits | None" = None, cache: Path | None = None,
                        run_id: str | None = None, tmp: Path | None = None) -> list[str]:
    """
    `<engine> run` arguments equivalent to the task profile; the command follows the image name. tmp: the chat's own
    /tmp folder (chat_tmp.py), mounted at /tmp and /var/tmp as with bubblewrap (None: empty private ones).
    """
    from engine.sandbox.core.chat_tmp import MOUNTS as TMP_MOUNTS
    from engine.sandbox.core.mounts import _existing, _under, home_toolchains, ipc_free

    home = Path(os.path.realpath(Path.home()))
    name = Path(engine).name
    arguments = [engine, "run", "--rm", "-i", "--init", "--pull", "never",
                 "--label", "carlegid.sandbox=1", "--label", f"{RUN_LABEL}={run_id or new_run_id()}",
                 "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                 *(["--tmpfs", "/tmp", "--tmpfs", "/var/tmp"] if tmp is None
                   else [part for sub, target in TMP_MOUNTS for part in ("-v", f"{tmp / sub}:{target}")]),
                 "--tmpfs", str(home)]
    if not network:
        arguments += ["--network", "none"]                      # on: the engine's default (rootless: pasta / slirp)
    if name == "podman":
        arguments += ["--userns", "keep-id"]                    # files written in the project keep the user's owner
    elif hasattr(os, "getuid"):
        arguments += ["--user", f"{os.getuid()}:{os.getgid()}"]
    if gpu and bool(getattr(agent, "sandbox_container_gpu", False)):
        arguments += ["--gpus", "all"] if name == "docker" else ["--device", "nvidia.com/gpu=all"]
    arguments += _limit_arguments(limits)
    toolchains = home_toolchains(getattr(agent, "python_executable", None), list(getattr(agent, "sandbox_toolchains", None) or []))
    # never the host's /run (docker.sock, the buses, /run/user): an approved folder there is left out (mounts.ipc_free)
    rw = _existing([workspace, *([scratch] if scratch else []), *ipc_free(writable)])
    ro = [path for path in _existing([*toolchains, *ipc_free(readable)]) if not any(_under(path, w) for w in rw)]
    for path in ro:
        arguments += ["-v", f"{path}:{path}:ro"]
    for path in rw:
        arguments += ["-v", f"{path}:{path}"]
    bound = [*rw, *ro]
    # The starting folder must exist inside: bound read-only when nothing covers it (never a folder holding HOME)
    if cwd.exists() and not any(_under(cwd, path) for path in bound) \
            and not any(_under(path, cwd) for path in [home, *bound]) and ipc_free([cwd]):
        arguments += ["-v", f"{cwd}:{cwd}:ro"]
    environment = [("HOME", str(home)), ("MPLCONFIGDIR", "/tmp/matplotlib"), ("CARLEGID_SANDBOX", "container"),
                   ("CARLEGID_NETWORK", "on" if network else "off"), ("PYTHONUNBUFFERED", "1"), ("MPLBACKEND", "Agg")]
    if scratch:
        environment.append(("CARLEGID_SCRATCH", str(scratch)))
    if cache is not None:
        arguments += ["-v", f"{cache}:{CACHE_MOUNT}"]
        environment += [("XDG_CACHE_HOME", CACHE_MOUNT), ("PIP_CACHE_DIR", f"{CACHE_MOUNT}/pip"),
                        ("UV_CACHE_DIR", f"{CACHE_MOUNT}/uv"), ("npm_config_cache", f"{CACHE_MOUNT}/npm")]
    for key, value in environment:
        arguments += ["-e", f"{key}={value}"]
    arguments += ["-w", str(cwd), image]
    return arguments


def with_run(argv: list[str], engine: str, run_id: str, extra_env: dict[str, str] | None = None) -> list[str]:
    """
    The container command of ONE run: its own carlegid.run label (a plan may run several commands) and the
    caller's extra variables passed into the container (secret-looking and host-IPC names never).
    """
    from engine.sandbox.core.mounts import SECRET_ENV, is_socket_variable

    result = [f"{RUN_LABEL}={run_id}" if part.startswith(f"{RUN_LABEL}=") else part for part in argv]
    try:
        at = result.index(engine) + 2                           # right after "<engine> run"
    except ValueError:
        return result
    extra = [item for key, value in (extra_env or {}).items()
             if not SECRET_ENV.search(key) and not is_socket_variable(key) for item in ("-e", f"{key}={value}")]
    return [*result[:at], *extra, *result[at:]]


def remove_containers(engine: str, run_id: str) -> int:
    """Removes (killing first) the containers of a run; returns how many. Never raises."""
    if not engine or not run_id:
        return 0
    try:
        found = subprocess.run([engine, "ps", "-aq", "--filter", f"label={RUN_LABEL}={run_id}"], capture_output=True,
                               text=True, timeout=PROBE_TIMEOUT_S).stdout.split()
        if found:
            subprocess.run([engine, "rm", "-f", *found], capture_output=True, timeout=PROBE_TIMEOUT_S * 3)
        return len(found)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Container sandbox: run %s not removed: %s", run_id, exc)
        return 0


def pull_image(agent: Any = None) -> dict[str, Any]:
    """
    THE first-use download of the sandbox image (the only place CarlEgid pulls one), started by the user.
    Returns {"ok", "engine", "image", "size_mb", "detail"}.
    """
    engine, image = engine_for(agent), image_of(agent)
    result: dict[str, Any] = {"ok": False, "engine": Path(engine).name if engine else "", "image": image,
                              "size_mb": image_size_mb(image), "detail": ""}
    if not engine or not image:
        result["detail"] = "no container engine installed" if not engine else "no sandbox image configured"
        return result
    if image_present(engine, image):
        result.update(ok=True, detail="already present")
        return result
    logger.info("Container sandbox: pulling %s with %s (asked by the user, ~%s MB)", image, engine, result["size_mb"] or "?")
    try:
        with net_activity.using(f"{Path(engine).name} pull"):   # the WEB icon
            done = subprocess.run([engine, "pull", image], capture_output=True, text=True, timeout=PULL_TIMEOUT_S)
        result["ok"] = done.returncode == 0
        result["detail"] = ((done.stderr or done.stdout or "").strip().splitlines() or [""])[-1][:300]
    except (OSError, subprocess.SubprocessError) as exc:
        result["detail"] = str(exc)[:300]
    _detection_module._probe_cache.pop(f"container:{engine}:{image}", None)
    return result


def container_status(agent: Any = None) -> dict[str, Any]:
    """Engine, image and rootless state of the container profile (Settings, doctor)."""
    engine, image = engine_for(agent), image_of(agent)
    present = image_present(engine, image) if engine else False
    backend = normalize_backend(agent)
    return {"backend_setting": backend, "runtime": Path(engine).name if engine else "", "image": image,
            "image_present": present, "image_size_mb": image_size_mb(image),
            "rootless": engine_rootless(engine) if engine else None,
            "pull_offer": False,
            "gpu": bool(getattr(agent, "sandbox_container_gpu", False))}
