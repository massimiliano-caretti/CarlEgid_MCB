"""
The command lines of a session container (Podman or Docker: the same options for both, except the user mapping).

  run_arguments(spec)        `<engine> run -d` of the container: kept alive by a shell loop, no capabilities, no new
                             privileges, network none (or the engine's default for the networked twin), the user's
                             uid/gid (Podman: --userns keep-id, rootless; Docker: --user uid:gid, or 0:0 when Docker
                             itself is rootless, which maps the container's root to the user), the project and the
                             chat's folder read-write at their own paths, the declared read-only mounts, the project's
                             cache volume at CACHE_MOUNT (HOME and the pip / uv / npm caches live there), private /tmp
                             and /var/tmp, the sandbox's resource limits, the carlegid.* labels, never a pull
  exec_prefix(...)           `<engine> exec -i -w <folder> -e CARLEGID_EXEC=<mark> ... <name>`: the command follows
  kill_marked(...)           kills, inside the container, every process whose environment carries one mark (a
                             command that timed out or was stopped, with all it started)
  busy_probe / list_instance / remove / image_env / volume_chown / setup / shell_probe: the small ones
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from engine.sandbox.core.container import CACHE_MOUNT

if TYPE_CHECKING:
    from engine.sandbox.core.limits import ResourceLimits

LABEL_SANDBOX = "carlegid.sandbox"
LABEL_SESSION = "carlegid.session"          # value: this engine's instance (one data folder): the start-up cleanup
LABEL_CHAT, LABEL_PROJECT = "carlegid.chat", "carlegid.project"
EXEC_MARK = "CARLEGID_EXEC"
HOME_DIR = f"{CACHE_MOUNT}/home"
# PID 1 is the engine's init (--init); this loop only keeps the container alive and ends on TERM
KEEP_ALIVE = "trap 'exit 0' TERM INT; while :; do sleep 3600 & wait $!; done"
SYSTEM_BIN = (Path("/bin"), Path("/usr/bin"), Path("/usr/local/bin"), Path("/sbin"), Path("/usr/sbin"))
USER_KEEP_ID, USER_ID, USER_ROOT_MAPPED = "keep-id", "user", "root-mapped"
CACHE_VARIABLES = (("XDG_CACHE_HOME", f"{CACHE_MOUNT}/xdg"), ("PIP_CACHE_DIR", f"{CACHE_MOUNT}/pip"),
                   ("UV_CACHE_DIR", f"{CACHE_MOUNT}/uv"), ("npm_config_cache", f"{CACHE_MOUNT}/npm"))
KILL_SCRIPT = ('for p in /proc/[0-9]*; do tr "\\000" "\\n" < "$p/environ" 2>/dev/null | grep -qx "$1" '
               '&& kill -9 "${p#/proc/}" 2>/dev/null; done; exit 0')
BUSY_SCRIPT = f"grep -qs {EXEC_MARK}= /proc/[0-9]*/environ"
SHELL_PROBE = "command -v bash >/dev/null 2>&1 && echo /bin/bash || echo /bin/sh"
NAME_PART = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class ContainerSpec:
    engine: str                             # the program (path)
    name: str
    image: str
    instance: str                           # this engine's data folder, hashed
    chat: str                               # the chat, hashed (a label: never its id)
    project: Path
    workspace: Path                         # the chat's working folder (scratch inside)
    extra_rw: tuple[Path, ...] = ()         # /add-dir folders of the chat
    mounts_ro: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    network: bool = False
    volume: str = ""
    user_mode: str = USER_KEEP_ID
    limits: "ResourceLimits | None" = field(default=None, compare=False)
    image_path: str = ""                    # the image's own PATH ("" = not known: left as the image sets it)

    @property
    def writable(self) -> tuple[Path, ...]:
        return (self.project, self.workspace, *self.extra_rw)

    def covers(self, path: Path) -> bool:
        """The path is inside a folder the container has (read-write or read-only)."""
        roots = [*self.writable, *(Path(item) for item in self.mounts_ro)]
        return any(path == root or path.is_relative_to(root) for root in roots)


def container_name(instance: str, chat: str, network: bool) -> str:
    return f"carlegid-{instance[:8]}-{chat[:10]}{'-net' if network else ''}"


def volume_name(instance: str, project: str) -> str:
    return f"carlegid-cache-{instance[:8]}-{project[:12]}"


def user_arguments(mode: str) -> list[str]:
    if mode == USER_KEEP_ID:
        return ["--userns", "keep-id"]          # rootless Podman: the user's uid/gid inside, files stay the user's
    if mode == USER_ROOT_MAPPED:
        return ["--user", "0:0"]                # rootless Docker: the container's root IS the user on the host
    return ["--user", f"{os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else []


def limit_arguments(limits: "ResourceLimits | None") -> list[str]:
    """The sandbox's limits on the whole container (CPU time is per run: the runs' own timeouts bound it)."""
    if limits is None:
        return []
    arguments: list[str] = []
    if limits.memory_mb:
        arguments += ["--memory", f"{limits.memory_mb}m", "--memory-swap", f"{limits.memory_mb}m"]
    if limits.processes:
        arguments += ["--pids-limit", str(limits.processes)]
    if limits.cpus:
        arguments += ["--cpus", f"{limits.cpus:g}"]
    if limits.open_files:
        arguments += ["--ulimit", f"nofile={limits.open_files}:{limits.open_files}"]
    if limits.file_size_mb:
        size = limits.file_size_mb * 1024 * 1024
        arguments += ["--ulimit", f"fsize={size}:{size}"]
    return arguments


def environment(spec: ContainerSpec) -> list[tuple[str, str]]:
    pairs = [("HOME", HOME_DIR), *CACHE_VARIABLES, ("CARLEGID_SANDBOX", "container"),
             ("CARLEGID_NETWORK", "on" if spec.network else "off"), ("PYTHONUNBUFFERED", "1"), ("MPLBACKEND", "Agg"),
             ("MPLCONFIGDIR", "/tmp/matplotlib"), ("CARLEGID_SCRATCH", str(spec.workspace / "scratch"))]
    if spec.image_path:
        pairs.append(("PATH", f"{HOME_DIR}/.local/bin:{spec.image_path}"))     # `pip install --user` programs
    return [*pairs, *spec.env]


def run_arguments(spec: ContainerSpec, once: str = "") -> list[str]:
    """`<engine> run -d ...`: the session container, started once (see the module docstring). With `once`, the same
    container runs that one command and is removed (`run --rm`): the networked setup (setup_online)."""
    start = ["--rm", "--name", f"{spec.name}-setup"] if once else ["-d", "--name", spec.name]
    arguments = [spec.engine, "run", *start, "--init", "--pull", "never",
                 "--label", f"{LABEL_SANDBOX}=1", "--label", f"{LABEL_SESSION}={spec.instance}",
                 "--label", f"{LABEL_CHAT}={spec.chat}", "--label", f"{LABEL_PROJECT}={spec.project.name[:60]}",
                 "--cap-drop", "ALL", "--security-opt", "no-new-privileges", *user_arguments(spec.user_mode)]
    if not spec.network:
        arguments += ["--network", "none"]
    arguments += ["--tmpfs", "/tmp", "--tmpfs", "/var/tmp", *limit_arguments(spec.limits)]
    if spec.volume:
        arguments += ["-v", f"{spec.volume}:{CACHE_MOUNT}"]
    for path in spec.mounts_ro:
        arguments += ["-v", f"{path}:{path}:ro"]
    for path in spec.writable:
        arguments += ["-v", f"{path}:{path}"]
    for key, value in environment(spec):
        arguments += ["-e", f"{key}={value}"]
    return [*arguments, "-w", str(spec.project), "--entrypoint", "/bin/sh", spec.image, "-c", once or KEEP_ALIVE]


def setup_online(spec: ContainerSpec, command: str) -> list[str]:
    """One setup command in a short container WITH the network: same image, user, folders, cache volume, limits."""
    return run_arguments(replace(spec, network=True), once=command)


def exec_prefix(engine: str, name: str, cwd: Path, mark: str, env: dict[str, str] | None = None) -> list[str]:
    """`<engine> exec` of one command (or of a persistent shell): the command follows the container's name."""
    arguments = [engine, "exec", "-i", "-w", str(cwd), "-e", f"{EXEC_MARK}={mark}"]
    for key, value in (env or {}).items():
        arguments += ["-e", f"{key}={value}"]
    return [*arguments, name]


def with_mark(prefix: list[str], mark: str) -> list[str]:
    """The same exec with another mark (one per run: a plan may run several commands)."""
    return [f"{EXEC_MARK}={mark}" if part.startswith(f"{EXEC_MARK}=") else part for part in prefix]


def kill_marked(engine: str, name: str, mark: str) -> list[str]:
    return [engine, "exec", name, "/bin/sh", "-c", KILL_SCRIPT, "sh", f"{EXEC_MARK}={mark}"]


def busy_probe(engine: str, name: str) -> list[str]:
    """Exit 0 when a command (or a persistent shell) still runs in the container."""
    return [engine, "exec", name, "/bin/sh", "-c", BUSY_SCRIPT]


def shell_probe(engine: str, name: str) -> list[str]:
    return [engine, "exec", name, "/bin/sh", "-c", SHELL_PROBE]


def setup(engine: str, name: str, project: Path, command: str) -> list[str]:
    return [engine, "exec", "-i", "-w", str(project), name, "/bin/sh", "-c", command]


def list_instance(engine: str, instance: str) -> list[str]:
    return [engine, "ps", "-a", "--filter", f"label={LABEL_SESSION}={instance}", "--format", "{{.Names}}"]


def remove(engine: str, names: list[str]) -> list[str]:
    return [engine, "rm", "-f", *names]


def image_present(engine: str, image: str) -> list[str]:
    return [engine, "image", "inspect", "--format", "{{.Id}}", image]


def image_env(engine: str, image: str) -> list[str]:
    return [engine, "image", "inspect", "--format", "{{json .Config.Env}}", image]


def volume_chown(engine: str, image: str, volume: str) -> list[str]:
    """Rootful Docker only: a new volume belongs to root; one short root step gives it to the user (no network)."""
    owner = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "0:0"
    return [engine, "run", "--rm", "--pull", "never", "--network", "none", "--cap-drop", "ALL", "--cap-add", "CHOWN",
            "--user", "0:0", "--label", f"{LABEL_SANDBOX}=1", "-v", f"{volume}:{CACHE_MOUNT}",
            "--entrypoint", "chown", image, owner, CACHE_MOUNT]


def program_in_image(program: str, spec: ContainerSpec) -> bool:
    """An absolute program path the container has: under its folders, or a system folder of the image."""
    path = Path(program)
    return spec.covers(path) or any(path.parent == folder for folder in SYSTEM_BIN)


PYTHON_NAME = re.compile(r"^python(3(\.\d+)?)?$")


def translated_program(argv: list[str], spec: ContainerSpec) -> list[str] | None:
    """
    The command as the container runs it, None = it cannot (a program of this computer the container does not have).
    A Python interpreter of this computer (run_tests' and run_python's) becomes the image's python3: the session's
    code runs with the image's own toolchain, which is the point of the project's image.
    """
    if not argv or not os.path.isabs(argv[0]) or program_in_image(argv[0], spec):
        return list(argv)
    if PYTHON_NAME.match(Path(argv[0]).name):
        return ["python3", *argv[1:]]
    return None


__all__ = ["ContainerSpec", "container_name", "exec_prefix", "kill_marked", "run_arguments", "translated_program",
           "volume_name", "with_mark"]
