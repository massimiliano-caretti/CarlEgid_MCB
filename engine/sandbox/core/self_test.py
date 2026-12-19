"""
SR26-22: the sandbox's EFFECTIVE self-test. The settings say what the sandbox should do and detection.py says what
this computer offers; this runs one harmless probe through the very prefix a tool call gets (sandbox_prefix of the
configured profile, network off: bubblewrap with its seccomp launcher, or the container) and reads, from inside, what
actually holds:

  network    no interface but the loopback (/proc/net/dev of the probe's own network namespace: nothing is sent)
  resolver   the resolver sockets of mounts.RESOLVER_PATHS are hidden (empty inside)
  ipc        the host's sockets under /run (docker.sock, podman, the buses, /run/user's agents) are not there inside
             (mounts.host_ipc_masks; their paths come from the host, the probe only tests that each exists)
  seccomp    the seccomp filter is loaded (/proc/self/status "Seccomp: 2"); "off" when agent.sandbox_seccomp is off
  abstract   SBX-IPC-2, a second probe WITH network (the namespace a run with network shares with the host): a connect
             to an abstract Unix socket this engine listens on is refused (Landlock's scope, ipc_scope.py); "off" on a
             kernel without the scope (Landlock ABI < 6): there, with network on, the host's abstract sockets stay
             reachable. A container has its own network namespace. Nothing is sent: a connect only
  home       HOME is hidden: inside it, only what the sandbox binds on purpose (toolchains, caches)

  run(agent)        the test now (bounded by TIMEOUT_S, never on the event loop: callers use a thread), cached
  cached(agent)     the last result, "stale" when the sandbox settings changed since (None: never run)

Result state: working (every check holds) | degraded (a check failed, or a protection is off or missing here) |
unsupported (no isolation on this computer, or the sandbox refuses to run) | unknown (the probe could not run or
read, or no result yet) | off (agent.sandbox is off: nothing to test). The probe writes nothing and reaches nothing:
an empty temporary folder is its workspace, removed afterwards (only when empty).
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

WORKING, DEGRADED, UNSUPPORTED, UNKNOWN, OFF = "working", "degraded", "unsupported", "unknown", "off"
PASS, FAIL = "pass", "fail"
CHECKS = ("network", "resolver", "ipc", "abstract", "seccomp", "home")
MAX_SOCKETS = 200               # host sockets whose absence the probe checks (found under /run, a few levels deep)
TIMEOUT_S = 20.0
BIND_OPTIONS = {"--bind", "--ro-bind", "--dev-bind", "--bind-try", "--ro-bind-try", "--dev-bind-try"}
# The probe: plain sh and coreutils (every system has them; no Python needed inside). Each section starts with "@@".
PROBE = ('echo "@@net"; cat /proc/net/dev 2>/dev/null || echo "@@unreadable"; '
         'echo "@@seccomp"; grep "^Seccomp:" /proc/self/status 2>/dev/null || echo "@@unreadable"; '
         'echo "@@home"; ls -A "$HOME" 2>/dev/null || echo "@@unreadable"; '
         'for d in "$@"; do case "$d" in s:*) echo "@@socket ${d#s:}"; [ -S "${d#s:}" ] && echo visible;; '
         '*) echo "@@resolver $d"; ls -A "$d" 2>/dev/null;; esac; done; echo "@@end"')

_lock = threading.Lock()
_cache: dict[str, Any] = {}


def config_key(agent: Any) -> str:
    """What the result depends on: a change of any of these makes the cached result stale."""
    from engine.sandbox.core.detection import bwrap_path

    return "|".join(str(value) for value in (
        getattr(agent, "sandbox", "task"), getattr(agent, "sandbox_backend", "bubblewrap"),
        getattr(agent, "sandbox_container", "auto"), bool(getattr(agent, "sandbox_seccomp", True)), bwrap_path()))


def cached(agent: Any) -> dict[str, Any] | None:
    result = _cache.get("result")
    if result is None:
        return None
    return {**result, "stale": result.get("key") != config_key(agent)}


def forget() -> None:
    """Tests: no result."""
    _cache.clear()


# --------------------------------------------------------------------------- #
# Reading the probe's output (pure: tested on fabricated outputs)
# --------------------------------------------------------------------------- #

def sections(output: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    current = None
    for line in output.splitlines():
        if line.startswith("@@") and line not in ("@@unreadable",):
            current = line[2:].strip()
            found[current] = []
        elif current is not None:
            found[current].append(line)
    return found


def allowed_home_names(prefix: list[str], home: Path) -> set[str]:
    """The first names under HOME of every folder the prefix binds on purpose (bubblewrap or container options)."""
    targets: list[str] = []
    for index, word in enumerate(prefix):
        if word in BIND_OPTIONS and index + 2 < len(prefix):
            targets.append(prefix[index + 2])
        elif word in ("-v", "--volume") and index + 1 < len(prefix):
            parts = prefix[index + 1].split(":")
            if len(parts) >= 2:
                targets.append(parts[1])
    names = set()
    for target in targets:
        try:
            relative = Path(target).relative_to(home)
        except ValueError:
            continue
        if relative.parts:
            names.add(relative.parts[0])
    return names


def judge(output: str, allowed: set[str], seccomp_expected: bool) -> dict[str, dict[str, Any]]:
    """Each check's verdict {state: pass | fail | unknown | off, detail} from the probe's output."""
    found = sections(output)
    checks: dict[str, dict[str, Any]] = {}
    net = found.get("net")
    if net is None or any("@@unreadable" in line for line in net):
        checks["network"] = {"state": UNKNOWN, "detail": "interfaces not readable"}
    else:
        names = [line.split(":", 1)[0].strip() for line in net if ":" in line]
        others = [name for name in names if name and name != "lo"]
        checks["network"] = {"state": FAIL, "detail": f"interfaces: {', '.join(others)}"} if others \
            else {"state": PASS, "detail": "loopback only"}
    seccomp = found.get("seccomp")
    value = next((line.split(":", 1)[1].strip() for line in seccomp or [] if line.startswith("Seccomp:")), None)
    if not seccomp_expected:
        checks["seccomp"] = {"state": OFF, "detail": "agent.sandbox_seccomp is off"}
    elif value is None:
        checks["seccomp"] = {"state": UNKNOWN, "detail": "seccomp mode not readable"}
    else:
        checks["seccomp"] = {"state": PASS if value == "2" else FAIL, "detail": f"seccomp mode {value}"}
    home = found.get("home")
    if home is None or any("@@unreadable" in line for line in home):
        checks["home"] = {"state": UNKNOWN, "detail": "HOME not readable"}
    else:
        seen = sorted({line.strip() for line in home if line.strip()} - allowed)
        checks["home"] = {"state": FAIL, "detail": f"{len(seen)} entries of HOME visible"} if seen \
            else {"state": PASS, "detail": "only the bound toolchains and caches"}
    resolver = {name[len("resolver "):]: lines for name, lines in found.items() if name.startswith("resolver ")}
    visible = sorted(path for path, lines in resolver.items() if any(line.strip() for line in lines))
    if "end" not in found:
        checks["resolver"] = {"state": UNKNOWN, "detail": "the probe stopped early"}
    else:
        checks["resolver"] = {"state": FAIL, "detail": f"visible: {', '.join(visible)}"} if visible \
            else {"state": PASS, "detail": f"{len(resolver)} hidden" if resolver else "none on this computer"}
    sockets = {name[len("socket "):]: lines for name, lines in found.items() if name.startswith("socket ")}
    reachable = sorted(path for path, lines in sockets.items() if any(line.strip() == "visible" for line in lines))
    if "end" not in found:
        checks["ipc"] = {"state": UNKNOWN, "detail": "the probe stopped early"}
    else:
        checks["ipc"] = {"state": FAIL, "detail": f"visible: {', '.join(reachable[:5])}"} if reachable \
            else {"state": PASS, "detail": f"{len(sockets)} hidden" if sockets else "none on this computer"}
    return checks


def judge_abstract(output: str, scope: dict[str, Any]) -> dict[str, Any]:
    """The abstract check from the network-on probe's answer ("connected" | "refused <errno>") and the scope's status."""
    answer = (output or "").strip().splitlines()[-1:] or [""]
    words = answer[0].split()
    state, detail = str(scope.get("state") or ""), str(scope.get("detail") or "")
    if words[:1] == ["refused"]:
        errno = words[1] if len(words) > 1 else "?"
        return {"state": PASS, "detail": f"Landlock scope ({detail})" if errno == "1" else f"not reachable (errno {errno})"}
    if words[:1] != ["connected"]:
        return {"state": UNKNOWN, "detail": "the network-on probe did not answer"}
    if state == "unsupported":
        return {"state": OFF, "detail": f"no Landlock scope here ({detail}): with network on, the host's abstract "
                                        "sockets stay reachable"}
    return {"state": FAIL, "detail": f"a host abstract socket answered with network on ({detail or state})"}


def overall(checks: dict[str, dict[str, Any]]) -> str:
    states = [item["state"] for item in checks.values()]
    if FAIL in states or OFF in states:
        return DEGRADED
    if UNKNOWN in states or len(states) < len(CHECKS):
        return UNKNOWN
    return WORKING


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def _resolver_dirs() -> list[str]:
    from engine.sandbox.core.mounts import RESOLVER_PATHS

    found: list[str] = []
    for path in RESOLVER_PATHS:
        real = os.path.realpath(path)
        if os.path.isdir(real) and real not in found:
            found.append(real)
    return found


def _host_sockets() -> list[str]:
    """Sockets of this computer under /run (a few levels deep: docker.sock, podman, dbus, /run/user/<uid>/...)."""
    import stat

    from engine.sandbox.core.mounts import RUN_FOLDERS

    found: list[str] = []
    for top in dict.fromkeys(os.path.realpath(folder) for folder in RUN_FOLDERS):
        for folder, dirs, files in os.walk(top):
            if folder.count(os.sep) - top.count(os.sep) >= 3:
                dirs[:] = []
            for name in files:
                path = os.path.join(folder, name)
                try:
                    if stat.S_ISSOCK(os.lstat(path).st_mode):
                        found.append(path)
                except OSError:
                    continue
                if len(found) >= MAX_SOCKETS:
                    return found
    return found


def _abstract(agent: Any, workspace: Path, timeout_s: float) -> dict[str, Any]:
    """The abstract check: the very prefix of a run WITH network, a connect to this engine's abstract socket."""
    from engine.sandbox.core import ipc_scope
    from engine.sandbox.core.mounts import sandbox_prefix

    prefix = sandbox_prefix(getattr(agent, "sandbox", "task"), workspace, network=True, gpu=False, agent=agent)
    if not prefix:
        return {"state": UNKNOWN, "detail": "no prefix with network"}
    name = f"carlegid-selftest-{uuid.uuid4().hex}"
    server = socket.socket(socket.AF_UNIX)
    try:
        server.bind("\0" + name)
        server.listen(1)
        done = subprocess.run([*prefix, sys.executable, "-I", "-S", "-c", ipc_scope.PROBE, name], capture_output=True,
                              timeout=timeout_s, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"state": UNKNOWN, "detail": f"the network-on probe could not run ({exc.__class__.__name__})"}
    finally:
        server.close()
    return judge_abstract(done.stdout.decode("utf-8", errors="replace"), ipc_scope.status())


def _unsupported(agent: Any) -> tuple[str, str] | None:
    """(state, reason) when there is nothing to probe: the sandbox off, no isolation, or a refusing backend."""
    from engine.sandbox.core.container import USE_NONE, USE_REFUSED, select_backend
    from engine.sandbox.core.detection import bwrap_failure
    from engine.sandbox.core.profiles import PROFILE_OFF, normalize_profile

    if normalize_profile(getattr(agent, "sandbox", "task")) == PROFILE_OFF:
        return OFF, "sandbox_off"
    use, _refusal = select_backend(agent)
    if use == USE_REFUSED:
        return UNSUPPORTED, "backend_refused"
    if use == USE_NONE:
        return UNSUPPORTED, f"no_isolation:{bwrap_failure()}"
    return None


def _probe(agent: Any, timeout_s: float) -> dict[str, Any]:
    from engine.sandbox.core.container import USE_CONTAINER, select_backend
    from engine.sandbox.core.mounts import sandbox_prefix

    backend = "container" if select_backend(agent)[0] == USE_CONTAINER else "bubblewrap"
    workspace = Path(tempfile.mkdtemp(prefix="carlegid-sandbox-test-"))
    try:
        prefix = sandbox_prefix(getattr(agent, "sandbox", "task"), workspace, network=False, gpu=False, agent=agent)
        if not prefix:
            return {"state": UNSUPPORTED, "reason": "no_prefix", "backend": backend, "checks": {}}
        try:
            sockets = [f"s:{path}" for path in _host_sockets()]
            done = subprocess.run([*prefix, "/bin/sh", "-c", PROBE, "sh", *_resolver_dirs(), *sockets],
                                  capture_output=True, timeout=timeout_s, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return {"state": UNKNOWN, "reason": "timeout", "backend": backend, "checks": {}}
        except OSError as exc:
            return {"state": UNKNOWN, "reason": f"error:{exc.__class__.__name__}", "backend": backend, "checks": {}}
        output = done.stdout.decode("utf-8", errors="replace")
        if done.returncode != 0 or "@@end" not in output:
            return {"state": UNKNOWN, "reason": f"exit:{done.returncode}", "backend": backend, "checks": {}}
        home = Path(os.path.realpath(Path.home()))
        from engine.sandbox.core.seccomp import program

        expected = bool(getattr(agent, "sandbox_seccomp", True)) or backend == "container"
        checks = judge(output, allowed_home_names(prefix, home), expected)
        if backend == "bubblewrap" and expected and program() is None:
            checks["seccomp"] = {"state": OFF, "detail": "no seccomp filter for this processor"}
        checks["abstract"] = _abstract(agent, workspace, timeout_s) if backend == "bubblewrap" \
            else {"state": PASS, "detail": "the container's own network namespace"}
        return {"state": overall(checks), "reason": "", "backend": backend, "checks": checks}
    finally:
        try:
            workspace.rmdir()                       # only when empty: the probe writes nothing
        except OSError:
            pass


def run(agent: Any, timeout_s: float = TIMEOUT_S) -> dict[str, Any]:
    """The self-test now (blocking: call it in a thread), its result cached and returned."""
    with _lock:
        started = time.monotonic()
        key = config_key(agent)
        try:
            skipped = _unsupported(agent)
            result = {"state": skipped[0], "reason": skipped[1], "backend": "", "checks": {}} if skipped \
                else _probe(agent, timeout_s)
        except Exception as exc:                    # noqa: BLE001 - a self-test never raises: unknown, with the type
            result = {"state": UNKNOWN, "reason": f"error:{exc.__class__.__name__}", "backend": "", "checks": {}}
        result.update(key=key, checked_at=time.time(), duration_ms=round((time.monotonic() - started) * 1000))
        _cache["result"] = result
        return {**result, "stale": False}


__all__ = ["CHECKS", "DEGRADED", "OFF", "UNKNOWN", "UNSUPPORTED", "WORKING", "cached", "judge", "overall", "run"]
