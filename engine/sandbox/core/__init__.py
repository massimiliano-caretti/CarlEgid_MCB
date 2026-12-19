"""
Sandbox for the code written and run by the agent (scripts, shell commands, tests, hooks, apps).

Profiles (agent.sandbox in settings.yaml):

  task       (default) reproducible, least-privilege environment for code the AGENT runs:
             - system folders read-only (the whole file system is mounted read-only first)
             - the user's HOME is hidden (an empty tmpfs) except: the open project and the extra folders the
               call needs (read-write), the chat's working folder and scratch folder (read-write), the download
               caches of the package managers (agent.sandbox_cache_allowlist, read-write: ~/.cache/pip,
               ~/.npm/_cacache, ~/.cargo/registry, ~/.m2/repository, ~/.gradle/caches, ~/.nuget/packages, the go
               module cache, model caches; never their bin/config/init/credential files) and the toolchains
               that live in HOME (conda/pyenv/nvm/rustup/sdkman..., the bin folders of the PATH inside HOME with
               their lib folders, the environment of the agent's Python: read-only). Virtual environments inside
               the project are part of it. An approved write or delete of an entry directly in HOME binds that
               entry alone, never HOME (a delete is completed on the host: complete_home_deletes).
             - programs installed in HOME that CarlEgid finds (program_binds.py): the targets of the links in
               those bin folders (~/.local/bin/blender -> ~/.local/opt/blender/...: their install folder) and the
               folders of engine/core/platform/program_paths.py (also appended to the PATH), read-only; never a
               private place (keys, keyrings, mail, Trash, configuration, caches, CarlEgid's data folder) nor a
               folder holding one, and only the program file of a project folder (.git / .env)
             - /tmp and /var/tmp: the chat's own persistent folders (chat_tmp.py: <working folder>/.tmp/tmp and
               .tmp/var-tmp), kept from one command of the chat to the next, separate from the host's /tmp and from
               every other chat, under a size cap (runs outside a chat: empty tmpfs ones)
             - the host's /run hidden whole (an empty tmpfs: no docker.sock or podman socket, no system or session
               D-Bus, no /run/user with its ssh-agent, gpg-agent, keyring, pulse/pipewire, wayland; a run with
               network gets the resolver file /etc/resolv.conf points to back, read-only: mounts.host_ipc_masks);
               secret-looking environment variables removed (TOKEN, SECRET, PASSWORD, API_KEY, ...) and those
               pointing at host IPC (XDG_RUNTIME_DIR, DOCKER_HOST, DISPLAY, the bus addresses...: mounts.SOCKET_ENV)
             - network per action: OFF by default for tests, scripts, shell commands, the persistent terminal and
               its background processes (agent.sandbox_network_projects or a "network for this project" grant turn
               it on for a project; the model can ask for it with a reason, which opens a permission dialog), ON
               for package installs and app checks; agent.sandbox_network_limited (off by default) gives those runs the
               "limited" network instead: a host allowlist, GET / HEAD only, through CarlEgid's filtering proxy, the
               only way out of the run's network namespace (engine/sandbox/network/proxy.py)
             - without network: the sockets that resolve names from outside the namespace hidden too
               (systemd-resolved, the system bus, avahi, nscd: mounts.RESOLVER_PATHS); with the WEB button red the
               run goes through the network trap instead of an empty namespace (engine/sandbox/network/trap.py)
             - GPU devices only when requested (otherwise a minimal /dev)
             - its own PID namespace, killed with the engine
  workspace  compatibility profile (the behaviour before "task"): reads the whole system and HOME, writes
             only in the working folder, the project, /tmp (private) and the library caches; network and GPU on
  off        no sandbox (the code has the same permissions as the user)

Resource limits (all profiles except "off", where available, adaptive to the machine):
  systemd-run --user --scope with MemoryMax / MemorySwapMax / TasksMax when a systemd user session exists
  (an out-of-memory kill is then reported as such); prlimit (or `ulimit` in bash when prlimit is missing)
  for CPU time, open files, the largest file a run may write (RLIMIT_FSIZE) and, without systemd, data size
  (RLIMIT_DATA: unlike the address space it does not break V8/JVM/Go reservations) and processes. Values 0 in
  the settings = automatic (from RAM / CPUs / free disk space).

Host calls (plan_for isolate=False: approved git remotes, system packages, process control, sudo) skip the file
system isolation but keep the limits, and keep only the secret-looking variables their reason needs
(HOST_SECRETS: the SSH agent and forge tokens for git remotes, registry tokens for installs, nothing otherwise).

Backend of the task profile (agent.sandbox_backend, container.py): bubblewrap (default), container (Podman /
Docker, opt-in: the image is downloaded only when the user asks, a run is refused until it is there) or auto
(bubblewrap when it works, else a container when an engine is installed).

Fallbacks (never silent): without bubblewrap (or when it cannot create namespaces, e.g. a restricted
kernel, macOS, Windows) the code runs with the resource limits only; a warning is logged once (at engine start-up,
with the reason: e.g. AppArmor's restriction on unprivileged user namespaces and its one-time fix) and shown in
Settings > Folder permissions with the install hint (sandbox_status()), and the first impact-aware call of each
project asks a confirmation (impact category "no_sandbox", permissions/path_rules.py; "Allow for this project"
remembers the answer).

Every run of run_sandboxed() is logged (logger + <working folder>/logs/sandbox_runs.jsonl): profile, network,
limits, exit reason (timeout / out of memory / CPU time / killed / open files / processes) and the dependency
changes detected in the project (manifests and lockfiles, packages installed in the project's venvs and
node_modules).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: dependency_watch, profiles, detection, limits, exits, mounts, plan, runner. Every
# name of the old module stays importable from here: its imports, then its definitions (re-exports).
import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

from engine.sandbox.core.dependency_watch import (
    MANIFESTS,
    MAX_LISTED_PACKAGES,
    VENV_NAMES,
    _hash,
    _node_modules,
    _site_packages,
    dependency_changes,
    dependency_snapshot,
)
from engine.sandbox.core.profiles import (
    NETWORK_ON_PURPOSES,
    PROFILES,
    PROFILE_HOST,
    PROFILE_OFF,
    PROFILE_TASK,
    PROFILE_WORKSPACE,
    PURPOSE_APP,
    PURPOSE_HOOK,
    PURPOSE_INSTALL,
    PURPOSE_SCRIPT,
    PURPOSE_SESSION,
    PURPOSE_SHELL,
    PURPOSE_TESTS,
    logger,
    normalize_profile,
)
from engine.sandbox.core.detection import (
    APPARMOR_PROFILE_PATH,
    CONTAINER_RUNTIMES,
    USERNS_SYSCTL,
    _warn_once,
    _warned,
    install_hint,
    sandbox_status,
    systemd_scope_works,
    total_memory_mb,
)
from engine.sandbox.core.limits import (
    ResourceLimits,
    _user_process_count,
    default_file_size_mb,
)
from engine.sandbox.core.exits import (
    EXIT_CPU,
    EXIT_FILES,
    EXIT_FILE_SIZE,
    EXIT_KILLED,
    EXIT_MEMORY,
    EXIT_OOM,
    EXIT_PROCESSES,
    EXIT_TEXT,
    EXIT_TIMEOUT,
    _unit_result,
    classify_exit,
    exit_text,
)
from engine.sandbox.core.mounts import (
    CACHE_SUBFOLDERS,
    DEFAULT_CACHE_ALLOWLIST,
    DEFAULT_HIDDEN_PATHS,
    DEFAULT_TOOLCHAINS,
    ENVIRONMENT_MARKERS,
    HOST_SECRETS,
    NEVER_WRITABLE_CONTAINERS,
    NEVER_WRITABLE_NAMES,
    NEVER_WRITABLE_PARTS,
    PREFIX_LIBRARY_DIRS,
    SECRET_ENV,
    WRITABLE_HOME_CACHES,
    _bin_folder_binds,
    _binds,
    _container_arguments,
    _existing,
    _task_arguments,
    _under,
    _unique_dirs,
    cache_paths,
    home_toolchains,
    host_secret_pattern,
)
from engine.sandbox.core.plan import (
    GPU_IMPORTS,
    LIMITED_ALL,
    LIMITED_OFF,
    LIMITED_OFFLINE,
    SandboxPlan,
    _backend_name,
    gpu_wanted,
    limited_network_hosts,
    project_matches,
    project_network_allowed,
    sandbox_prefix_for,
)
from engine.sandbox.core import container  # the optional container backend (agent.sandbox_backend)
from engine.sandbox.core.runner import (
    CallSandbox,
    RUN_LOG_NAME,
    SandboxRun,
    _under_any,
    call_sandbox,
    complete_home_deletes,
    record_run,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "_probe_cache": "detection",
    "bwrap_path": "detection",
    "bwrap_works": "detection",
    "apparmor_fix_command": "detection",
    "apparmor_restricts_userns": "detection",
    "bwrap_failure": "detection",
    "log_degraded_isolation": "detection",
    "namespaces_warning": "detection",
    "read_sysctl": "detection",
    "container_ready": "detection",
    "container_runtime": "detection",
    "isolation_available": "detection",
    "runs_unisolated": "detection",
    "limits_prefix": "limits",
    "new_unit_name": "limits",
    "plan_for": "plan",
    "run_sandboxed": "runner",
    "sandbox_prefix": "mounts",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
