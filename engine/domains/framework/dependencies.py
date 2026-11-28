"""
Dependency checker of the domain agents: what is installed on THIS computer, and the exact install command for its
operating system when something is missing. It only looks: CarlEgid never installs a library or a program by itself
(the user's rule: always ask first; what the user installs is recorded in TO_DO_INSTAL/TO_DO_INSTAL.md).

Probes (cached for AVAILABILITY_TTL_S per interpreter / kind, so a library installed meanwhile shows up soon):
  python   one subprocess of the AGENT's interpreter (agent.python_executable) with importlib.util.find_spec for all
           the modules at once (the probe of engine/domains/framework/playbooks.py: nothing is imported); a
           dependency with python_setting (e.g. "mlresearch.python", the ML agent's training Python) is probed in the
           interpreter that setting names, when it is set (one probe per interpreter);
  engine   importlib.util.find_spec in the engine's own process;
  program  engine/core/program_paths.which (PATH, tools.extra_program_dirs, the carlegid_tools conda env, ~/.local/opt),
           then the bin folder of the agent's environment (agent.python_executable, e.g. its Pandoc); "a|b" = any;
  r        one Rscript call with requireNamespace for every package (all missing when Rscript is not there);
  path     the file or folder exists ("~" expanded);
  julia    the package is in the default environment of the user's Julia or in its standard library (read from the
           TOML files of the depot: no Julia process; engine/domains/computing/julia/runtime.py).

What the user and the model read:
  missing_message(dep)   "<label> is not installed: ask the user to install it (<purpose>). On Linux: `<cmd>` ..."
  report_text(statuses)  the "Tools on this computer" block of the agent's prompt (the missing ones + commands)
  require(agent, keys)   for an agent's tool: "" when everything is there, else the missing messages (the tool returns
                         them as its failure, so the model tells the user instead of failing obscurely)
"""

from __future__ import annotations

import importlib.util
import logging
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from engine.domains.framework.spec import (ENGINE, JULIA_PACKAGE, LINUX, MACOS, PATH, PROGRAM, PYTHON, R_PACKAGE, WINDOWS,
                                       Dependency)

logger = logging.getLogger(__name__)

AVAILABILITY_TTL_S = 900.0
PROBE_TIMEOUT_S = 20
OS_LABELS = {LINUX: "Linux", WINDOWS: "Windows", MACOS: "macOS"}


def current_os() -> str:
    """linux | windows | macos (the install hints and the per-OS tool choice follow it)."""
    if sys.platform.startswith("win"):
        return WINDOWS
    if sys.platform == "darwin":
        return MACOS
    return LINUX


def applies(dep: Dependency, os_name: str | None = None) -> bool:
    """The dependency is used on this OS (an OS-specific tool is not reported missing elsewhere)."""
    return not dep.oses or (os_name or current_os()) in dep.oses


def install_command(dep: Dependency, os_name: str | None = None) -> str:
    """The install command for the OS ("" when the declaration has none: then the URL is given)."""
    os_name = os_name or current_os()
    return str(dep.install.get(os_name) or dep.install.get("any") or "").strip()


def missing_message(dep: Dependency, os_name: str | None = None) -> str:
    """What the model tells the user when a dependency is missing (it never installs anything itself)."""
    os_name = os_name or current_os()
    command = install_command(dep, os_name)
    how = f"On {OS_LABELS.get(os_name, os_name)}: `{command}`" if command else (
        f"Download: {dep.url}" if dep.url else "See its documentation for the installation")
    extra = f" ({dep.url})" if command and dep.url else ""
    return (f"{dep.label} is not installed: ask the user to install it ({dep.purpose}). {how}{extra}; licence "
            f"{dep.licence or 'see its site'}. Do not install it yourself: CarlEgid installs nothing without the "
            "user's explicit OK.")


@dataclass(frozen=True)
class Status:
    dependency: Dependency
    installed: bool
    found: str = ""                         # where / which variant was found

    def to_dict(self, os_name: str | None = None) -> dict[str, Any]:
        dep = self.dependency
        return {"key": dep.key, "label": dep.label, "kind": dep.kind, "installed": self.installed, "found": self.found,
                "purpose": dep.purpose, "licence": dep.licence, "optional": dep.optional, "url": dep.url,
                "install": install_command(dep, os_name)}


# --------------------------------------------------------------------------- #
# Probes
# --------------------------------------------------------------------------- #

_cache: dict[tuple, tuple[float, Any]] = {}
_lock = threading.Lock()


def _cached(key: tuple, compute):
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < AVAILABILITY_TTL_S:
            return hit[1]
    value = compute()
    with _lock:
        _cache[key] = (now, value)
    return value


def _peek(key: tuple) -> Any:
    """The cached value of a probe, or None when it has not run (or is stale): never starts a probe."""
    with _lock:
        hit = _cache.get(key)
    return hit[1] if hit and time.monotonic() - hit[0] < AVAILABILITY_TTL_S else None


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def _agent_modules(python: str, names: tuple[str, ...]) -> frozenset[str]:
    from engine.domains.framework.playbooks import probe_modules
    return _cached(("python", python, names), lambda: probe_modules(python, list(names)))


def _engine_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _program(target: str) -> str:
    from engine.core.platform.program_paths import which
    for name in (part.strip() for part in target.split("|")):
        found = which(name) if name else None
        if found:
            return str(found)
    return ""


def _agent_env_program(python: str, target: str) -> str:
    """A program installed next to the agent's interpreter (its conda env's bin folder: e.g. the Pandoc that
    create_document uses), when agent.python_executable is an absolute path."""
    folder = Path(python).parent
    if not Path(python).is_absolute() or not folder.is_dir():
        return ""
    for name in (part.strip() for part in target.split("|")):
        for candidate in (folder / name, folder / f"{name}.exe"):
            if name and candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return ""


_R_PROBE = "for (p in commandArgs(TRUE)) cat(p, requireNamespace(p, quietly = TRUE), '\\n')"


def _r_packages(names: tuple[str, ...]) -> frozenset[str]:
    def probe() -> frozenset[str]:
        rscript = _program("Rscript")
        if not rscript:
            return frozenset()
        try:
            run = subprocess.run([rscript, "-e", _R_PROBE, "--args", *names], capture_output=True, text=True,
                                 timeout=PROBE_TIMEOUT_S, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.info("R packages not probed: %s", exc)
            return frozenset()
        return frozenset(line.split()[0] for line in run.stdout.splitlines()
                         if len(line.split()) >= 2 and line.split()[1] == "TRUE")
    return _cached(("r", names), probe)


def _julia_packages(settings: Any) -> frozenset[str]:
    def probe() -> frozenset[str]:
        from engine.domains.computing.julia.runtime import available_packages, find_julia
        return frozenset(available_packages(settings)) if find_julia(settings) else frozenset()
    return _cached(("julia",), probe)


def python_for(dep: Dependency, settings: Any, default: str) -> str:
    """The interpreter whose modules a PYTHON dependency is probed in: the one its python_setting names (e.g.
    mlresearch.python, "~" expanded) when set, else the agent's (agent.python_executable)."""
    value: Any = settings
    for part in (dep.python_setting.split(".") if dep.python_setting else []):
        value = getattr(value, part, None)
    configured = str(value or "").strip() if dep.python_setting and isinstance(value, str) else ""
    return os.path.expanduser(configured) if configured else default


def check(dependencies: Iterable[Dependency], settings: Any = None, os_name: str | None = None,
          cached_only: bool = False) -> list[Status]:
    """
    The status of every dependency that applies to this OS (probes cached; never installs anything).
    cached_only: never start a process (Python / R interpreters, Julia's depot): a dependency of a probe that has not
    run yet is left out of the result (e.g. list_agents, which must answer at once).
    """
    deps = [dep for dep in dependencies if applies(dep, os_name)]
    python = str(getattr(getattr(settings, "agent", None), "python_executable", "") or sys.executable)
    # {id(dep): interpreter} (a Dependency holds a dict: not hashable)
    interpreters = {id(dep): python_for(dep, settings, python) for dep in deps if dep.kind == PYTHON}
    modules_by_python: dict[str, tuple[str, ...]] = {}
    for dep in (d for d in deps if d.kind == PYTHON):
        interpreter = interpreters[id(dep)]
        modules_by_python[interpreter] = tuple(sorted({*modules_by_python.get(interpreter, ()), dep.target}))
    r_names = tuple(sorted({d.target for d in deps if d.kind == R_PACKAGE}))
    if cached_only:
        python_found = {interpreter: _peek(("python", interpreter, modules))
                        for interpreter, modules in modules_by_python.items()}
        r_found = _peek(("r", r_names)) if r_names else frozenset()
        julia_found = _peek(("julia",))
        deps = [dep for dep in deps if not ((dep.kind == PYTHON and python_found[interpreters[id(dep)]] is None)
                                            or (dep.kind == R_PACKAGE and r_found is None)
                                            or (dep.kind == JULIA_PACKAGE and julia_found is None))]
    else:
        python_found = {interpreter: _agent_modules(interpreter, modules)
                        for interpreter, modules in modules_by_python.items()}
        r_found = _r_packages(r_names) if r_names else frozenset()
    statuses = []
    for dep in deps:
        if dep.kind == PYTHON:
            found = dep.target in (python_found.get(interpreters[id(dep)]) or frozenset())
            where = f"{dep.python_setting} environment" if interpreters[id(dep)] != python else "agent environment"
            statuses.append(Status(dep, found, where if found else ""))
        elif dep.kind == ENGINE:
            ok = _cached(("engine", dep.target), lambda d=dep: _engine_module(d.target))
            statuses.append(Status(dep, ok, "engine environment" if ok else ""))
        elif dep.kind == PROGRAM:
            found = _cached(("program", dep.target), lambda d=dep: _program(d.target)) or \
                _cached(("program", python, dep.target), lambda d=dep: _agent_env_program(python, d.target))
            statuses.append(Status(dep, bool(found), found))
        elif dep.kind == R_PACKAGE:
            statuses.append(Status(dep, dep.target in r_found, "R" if dep.target in r_found else ""))
        elif dep.kind == JULIA_PACKAGE:
            found = dep.target in _julia_packages(settings)
            statuses.append(Status(dep, found, "Julia" if found else ""))
        elif dep.kind == PATH:
            path = Path(os.path.expanduser(dep.target))
            statuses.append(Status(dep, path.exists(), str(path) if path.exists() else ""))
        else:
            statuses.append(Status(dep, False))
    return statuses


def missing(statuses: Iterable[Status]) -> list[Dependency]:
    return [status.dependency for status in statuses if not status.installed]


def report_text(statuses: list[Status], os_name: str | None = None) -> str:
    """
    The block of the agent's prompt: only what is MISSING here and how the user installs it (the installed ones are
    summed up in one line: listing them cost thousands of tokens in the agents with many optional tools).
    """
    if not statuses:
        return ""
    os_name = os_name or current_os()
    lines = [f"## Tools on this computer ({OS_LABELS.get(os_name, os_name)})"]
    absent = [s.dependency for s in statuses if not s.installed]
    if not absent:
        lines.append("Every optional tool of your field is installed.")
        return "\n".join(lines)
    lines.append(f"{len(statuses) - len(absent)} of {len(statuses)} optional tools installed; NOT installed (if the "
                 "request needs one, say so and give the user the command; never install anything yourself and never "
                 "make up a result it would have computed):")
    lines += [f"- {missing_line(dep, os_name)}" for dep in absent]
    return "\n".join(lines)


def missing_line(dep: Dependency, os_name: str | None = None) -> str:
    """
    One missing dependency in the prompt's report: the compact form of missing_message (the header above the list
    already says "ask the user, never install it yourself"; the tool's own failure text keeps the full message).
    """
    os_name = os_name or current_os()
    command = install_command(dep, os_name)
    how = f"`{command}`" if command else (dep.url or "see its documentation")
    required = "" if dep.optional else "REQUIRED, the agent cannot work without it: "
    return f"{dep.label} ({required}{dep.purpose}): {how}; licence {dep.licence or 'see its site'}"


def require(agent: Any, keys: Iterable[str], settings: Any = None) -> str:
    """
    For an agent's tool, before it runs: "" when the named dependencies are installed, else the missing messages (the
    tool returns them as its failure text). Unknown keys are a programming error and raise KeyError.
    """
    by_key = {dep.key: dep for dep in agent.dependencies}
    wanted = [by_key[key] for key in keys]
    absent = missing(check(wanted, settings))
    return "\n".join(missing_message(dep) for dep in absent)
