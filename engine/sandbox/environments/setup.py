"""
The setup of an environment: run once, cached by a key, reused by every task of the project until the key changes.

The key (setup_key) is a hash of what the setup's result depends on: the base, the setup script, the plain variables,
the network policy, the project's folder and the content of its dependency manifests (requirements.txt,
package-lock.json, ... of engine/sandbox/core/dependency_watch.py). Secrets and resources are never part of it.

  container (podman / docker)  the setup runs in a container of the base image (project read-only at its path, the
                               environment's network, all capabilities dropped, no new privileges, never a pull) and
                               the container is committed as the image `localhost/carlegid-env-<project>-<name>:<key>`;
                               the runs use that image. A missing base image is pulled only when the person asks (the
                               "Run setup" button of the interface with its download note); a task never pulls
  host (bubblewrap)            the setup runs in the task sandbox with ONE writable folder, the environment's cache
                               ($CARLEGID_ENV_CACHE: ~/.cache/carlegid/environments/<project>-<name>-<key>/; a
                               `python -m venv $CARLEGID_ENV_CACHE/venv` or an `npm ci --prefix ...` there) and the
                               project read-only; the runs see it read-only with its venv / node_modules on the PATH

The setup never gets a secret (so no secret can end up in an image layer or in the cache), its output goes to the
environment's log file (the interface shows it), and a failed or interrupted setup leaves no image, no container and
no half-made cache behind. Commands go through a CommandRunner (tests use a fake one: no engine is needed).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.core.i18n import msg
from engine.core.platform import net_activity, spawn
from engine.sandbox.core.dependency_watch import MANIFESTS, _hash
from engine.sandbox.core.mounts import SECRET_ENV
from engine.sandbox.environments.spec import EnvironmentUnusable, EnvironmentSpec

logger = logging.getLogger(__name__)

KEY_VERSION = 1
READY_MARKER = ".carlegid-env-ready.json"
LOG_TAIL_CHARS = 4000
# argv, cwd, environment, timeout, log file -> exit code (output appended to the log file)
CommandRunner = Callable[[list[str], Path, dict[str, str], float, Path], Awaitable[int]]


# --------------------------------------------------------------------------- #
# Keys, names and folders
# --------------------------------------------------------------------------- #

def project_hash(project_root: Path) -> str:
    return hashlib.sha256(os.path.realpath(project_root).encode("utf-8")).hexdigest()[:10]


def setup_key(spec: EnvironmentSpec, project_root: Path) -> str:
    """What the setup's result depends on (never a secret, never the resources)."""
    root = Path(project_root)
    manifests = {name: _hash(root / name) for name in MANIFESTS if (root / name).is_file()}
    data = {"v": KEY_VERSION, "base": spec.base, "setup": spec.setup, "env": list(spec.env), "network": spec.network,
            "domains": list(spec.domains), "project": project_hash(root), "manifests": manifests}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def image_tag(spec: EnvironmentSpec, project_root: Path, key: str) -> str:
    return f"localhost/carlegid-env-{project_hash(project_root)}-{spec.name.lower()}:{key}"


def cache_root() -> Path:
    """The environments' caches; a temporary chat's setup builds its own inside the chat's tmp/ (gone with it)."""
    from engine.core.temporary_scope import current
    layout = current()
    if layout is not None:
        return Path(layout.tmp_dir) / "environments"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "carlegid" / "environments"


def cache_folder(spec: EnvironmentSpec, project_root: Path, key: str) -> Path:
    return cache_root() / f"{project_hash(project_root)}-{spec.name}-{key}"


def log_path(log_dir: Path, project_root: Path, spec: EnvironmentSpec) -> Path:
    return Path(log_dir) / f"{project_hash(project_root)}-{spec.name}.log"


def read_log(path: Path, chars: int = LOG_TAIL_CHARS) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-chars:]


@dataclass
class SetupResult:
    ok: bool
    cached: bool
    key: str
    image: str = ""                     # container: the image of the runs
    cache: Path | None = None           # host: the cache folder of the runs
    engine: str = ""
    log: Path | None = None
    detail: str = ""
    seconds: float = 0.0
    commands: list[list[str]] = field(default_factory=list, repr=False)

    def public(self) -> dict[str, Any]:
        return {"ok": self.ok, "cached": self.cached, "key": self.key, "image": self.image,
                "cache": str(self.cache) if self.cache else "", "engine": Path(self.engine).name if self.engine else "",
                "detail": self.detail, "seconds": round(self.seconds, 1),
                "log": read_log(self.log) if self.log else ""}


# --------------------------------------------------------------------------- #
# Running the commands
# --------------------------------------------------------------------------- #

async def process_runner(argv: list[str], cwd: Path, env: dict[str, str], timeout: float, log: Path) -> int:
    """The real runner: output to the log, killed at the timeout or when cancelled."""
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as handle:
        shown = argv if len(argv) <= 8 else [*argv[:2], "..."]          # a container command line: its verb only
        handle.write(("$ " + " ".join(shown) + "\n").encode("utf-8"))
        handle.flush()
        process = await spawn.start(*argv, cwd=str(cwd), env=env, stdout=handle,      # off the loop (PERF1)
                                    stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        try:
            return await asyncio.wait_for(process.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            handle.write(f"\n[setup stopped: time limit of {timeout:.0f} s]\n".encode("utf-8"))
            return -1
        except asyncio.CancelledError:
            process.kill()
            await asyncio.shield(process.wait())         # reaped now (no loop child watcher behind spawn.start)
            raise


def clean_environment(spec: EnvironmentSpec) -> dict[str, str]:
    """The engine's environment without its secret-looking variables, with the environment's plain ones."""
    env = {name: value for name, value in os.environ.items() if not SECRET_ENV.search(name)}
    env.update(dict(spec.env))
    return env


def _write_log_header(log: Path, spec: EnvironmentSpec, key: str) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] setup of environment {spec.name} (key {key}, base "
                   f"{spec.base}, network {spec.network})\n", encoding="utf-8")


def _append(log: Path, text: str) -> None:
    with log.open("a", encoding="utf-8") as handle:
        handle.write(text.rstrip("\n") + "\n")


# --------------------------------------------------------------------------- #
# Container setup: an image layer
# --------------------------------------------------------------------------- #

def setup_container_argv(engine: str, spec: EnvironmentSpec, project_root: Path, name: str, run_id: str,
                         endpoint: Any = None) -> list[str]:
    """`<engine> run` of the setup: no secret, the project read-only, the environment's network and resources."""
    from engine.sandbox.core.container import RUN_LABEL

    project = Path(os.path.realpath(project_root))
    argv = [engine, "run", "--name", name, "--label", "carlegid.sandbox=1", "--label", f"{RUN_LABEL}={run_id}",
            "--pull", "never", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--tmpfs", "/tmp",
            "--network", "none", "-v", f"{project}:{project}:ro", "-w", str(project)]
    if spec.cpus:
        argv += ["--cpus", f"{spec.cpus:g}"]
    if spec.memory_mb:
        argv += ["--memory", f"{spec.memory_mb}m", "--memory-swap", f"{spec.memory_mb}m"]
    for key, value in spec.env:
        argv += ["-e", f"{key}={value}"]
    command = ["/bin/sh", "-c", spec.setup]
    if endpoint is not None:
        from engine.sandbox.environments.runtime import RELAY_PYTHON
        from engine.sandbox.network.proxy import RELAY_SCRIPT

        argv += ["-v", f"{endpoint.folder}:{endpoint.folder}:ro", "-v", f"{RELAY_SCRIPT.parent}:{RELAY_SCRIPT.parent}:ro"]
        command = [*endpoint.relay_argv(RELAY_PYTHON), *command]
    return [*argv, spec.base, *command]


async def _container_setup(spec: EnvironmentSpec, project_root: Path, key: str, engine: str, log: Path,
                           runner: CommandRunner, force: bool, pull: bool) -> SetupResult:
    from engine.sandbox.core.container import image_present, new_run_id
    from engine.sandbox.core import detection

    result = SetupResult(False, False, key, engine=engine, log=log)
    tag = image_tag(spec, project_root, key) if spec.setup else spec.base
    if not force and image_present(engine, tag):
        result.ok, result.cached, result.image = True, True, tag
        return result
    _write_log_header(log, spec, key)
    env = clean_environment(spec)
    if not image_present(engine, spec.base):
        if not pull:
            raise EnvironmentUnusable(msg("The image {image} is not on this computer: download it with Run setup in "
                                       "Code project > Environments, or with `{engine} pull {image}`.",
                                       image=spec.base, engine=Path(engine).name))
        result.commands.append([engine, "pull", spec.base])
        with net_activity.using(f"{Path(engine).name} pull"):   # the WEB icon
            code = await runner([engine, "pull", spec.base], project_root, env, spec.setup_timeout_s, log)
        detection._probe_cache.pop(f"container:{engine}:{spec.base}", None)
        if code != 0:
            result.detail = f"the image {spec.base} could not be downloaded (exit {code})"
            return result
    if not spec.setup:
        result.ok, result.image = True, spec.base
        return result
    endpoint = None
    if spec.hosts():
        from engine.sandbox.network.proxy import endpoint_for

        endpoint = endpoint_for(spec.hosts())
    run_id = new_run_id()
    name = f"carlegid-envsetup-{key[:8]}-{run_id[:6]}"
    argv = setup_container_argv(engine, spec, project_root, name, run_id, endpoint)
    committed = False
    try:
        result.commands.append(argv)
        code = await runner(argv, project_root, env, spec.setup_timeout_s, log)
        if code != 0:
            result.detail = f"the setup script failed (exit {code})"
            return result
        result.commands.append([engine, "commit", name, tag])
        code = await runner([engine, "commit", name, tag], project_root, env, 600, log)
        if code != 0:
            result.detail = f"the setup's container could not be saved as an image (exit {code})"
            return result
        committed = True
        detection._probe_cache.pop(f"container:{engine}:{tag}", None)
        result.ok, result.image = True, tag
        return result
    finally:
        # Never a container left behind (committed or not); an interrupted setup leaves no image either
        await asyncio.shield(runner([engine, "rm", "-f", name], project_root, env, 120, log))
        result.commands.append([engine, "rm", "-f", name])
        if not committed:
            logger.info("Environment %s: setup not committed (%s)", spec.name, result.detail or "interrupted")


# --------------------------------------------------------------------------- #
# Host setup: a cache folder
# --------------------------------------------------------------------------- #

def host_setup_argv(spec: EnvironmentSpec, project_root: Path, folder: Path, agent: Any,
                    endpoint: Any = None, readable: list[Path] | None = None) -> list[str]:
    """The sandboxed command of a host setup: the cache folder its only writable place, the project read-only (and
    `readable`, read-only too: a CodiCEBook's setup reads the agent's interpreter to make its venv, never writes it)."""
    from engine.sandbox.core import limits as limits_module, mounts
    from engine.sandbox.core.limits import ResourceLimits
    from engine.sandbox.core.profiles import PROFILE_TASK
    from engine.sandbox.environments.runtime import RunEnvironment

    view = RunEnvironment(spec).agent_view(agent)
    limits = RunEnvironment(spec).adjust_limits(ResourceLimits.from_settings(view, spec.setup_timeout_s))
    prefix = mounts.sandbox_prefix(PROFILE_TASK, folder, extra_writable=[folder], cwd=Path(project_root),
                                   network=False, readable=[Path(project_root), *(readable or [])], agent=view,
                                   limits=limits,
                                   limited=endpoint.folder if endpoint is not None else None)
    if not prefix:
        from engine.sandbox.core.detection import install_hint

        raise EnvironmentUnusable(msg("bubblewrap cannot isolate commands on this computer, so the environment {name} "
                                   "cannot run. Install it ({hint}) or use a container image as base.",
                                   name=spec.name, hint=install_hint() or "bubblewrap"))
    wrapper, _ = limits_module.limits_prefix(limits, None)
    relay = endpoint.relay_argv(sys.executable) if endpoint is not None else []
    return [*wrapper, *prefix, *relay, "/bin/sh", "-c", spec.setup]


async def _host_setup(spec: EnvironmentSpec, project_root: Path, key: str, agent: Any, log: Path,
                      runner: CommandRunner, force: bool, readable: list[Path] | None = None) -> SetupResult:
    result = SetupResult(False, False, key, log=log)
    if not spec.setup:
        result.ok, result.cached = True, True
        return result
    folder = cache_folder(spec, project_root, key)
    marker = folder / READY_MARKER
    if not force and marker.is_file():
        result.ok, result.cached, result.cache = True, True, folder
        return result
    _write_log_header(log, spec, key)
    endpoint = None
    if spec.hosts():
        from engine.sandbox.network.proxy import endpoint_for

        endpoint = endpoint_for(spec.hosts())
    argv = host_setup_argv(spec, project_root, folder, agent, endpoint, readable)
    shutil.rmtree(folder, ignore_errors=True)           # CarlEgid's own cache folder, never a user folder
    folder.mkdir(parents=True, exist_ok=True)
    env = {**clean_environment(spec), "CARLEGID_ENV_CACHE": str(folder)}
    done = False
    try:
        result.commands.append(argv)
        code = await runner(argv, Path(project_root), env, spec.setup_timeout_s, log)
        if code != 0:
            result.detail = f"the setup script failed (exit {code})"
            return result
        marker.write_text(json.dumps({"key": key, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}), encoding="utf-8")
        done = True
        result.ok, result.cache = True, folder
        return result
    finally:
        if not done:
            shutil.rmtree(folder, ignore_errors=True)   # no half-made cache is ever reused


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

def container_engine(agent: Any) -> str:
    """The engine program for an image environment; EnvironmentUnusable when none is installed."""
    from engine.sandbox.core.container import engine_for

    engine = engine_for(agent)
    if not engine:
        raise EnvironmentUnusable(msg("Neither Podman nor Docker is installed: an environment with an image as base needs "
                                   "one. Install Podman (preferred) or Docker, or use base: host."))
    return engine


async def ensure_setup(spec: EnvironmentSpec, project_root: Path, *, agent: Any, log_dir: Path,
                       runner: CommandRunner | None = None, force: bool = False, pull: bool = False,
                       readable: list[Path] | None = None) -> SetupResult:
    """The environment ready to run (cached when its key did not change); raises EnvironmentUnusable when it cannot.
    readable: more folders a host setup reads (read-only)."""
    started = time.monotonic()
    key = setup_key(spec, project_root)
    log = log_path(log_dir, project_root, spec)
    run = runner or process_runner
    if spec.uses_container:
        result = await _container_setup(spec, Path(project_root), key, container_engine(agent), log, run, force, pull)
    else:
        result = await _host_setup(spec, Path(project_root), key, agent, log, run, force, readable)
    result.seconds = time.monotonic() - started
    if not result.cached and result.log is not None and result.log.exists():
        _append(result.log, f"[setup {'done' if result.ok else 'failed'} in {result.seconds:.1f} s"
                            f"{': ' + result.detail if result.detail else ''}]")
    return result
