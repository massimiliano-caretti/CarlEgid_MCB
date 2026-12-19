"""
A local (stdio) MCP connector inside CarlEgid's task sandbox (engine/sandbox/core/mounts.py sandbox_prefix, bubblewrap).

`sandbox: true` in a connector (the default of every server MCP-W installs into MCP_W, engine/integrations/
mcp_install.py, and of a local connector added by hand since SR26-28, mcp_isolation.py; a connector added before keeps
working as it did): the process sees the system read-only, its own folder (cwd, MCP_W/<name>) writable, an empty HOME
and /tmp, the toolchains (Python environments) read-only, no other process; the network stays on (most servers of the
Internet need it). The engine's secret variables are unset, except the connector's own (its env and env_file): they
reach the server through its environment, never as command arguments (which `ps` would show). The variables that
point at the host's IPC (XDG_RUNTIME_DIR, the session bus, DISPLAY, DOCKER_HOST...: mounts.SOCKET_ENV) are unset
whatever the connector's environment says: the host's /run is hidden too. A connector enrolled by
hand also sees its `sandbox_write` paths writable (the folders chosen for it) and its `sandbox_read` paths read-only.

When bubblewrap cannot isolate on this machine the server is NOT started unisolated: the connector fails with the
reason (Settings shows it), because the owner asked for the sandbox.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any


class SandboxUnavailable(RuntimeError):
    """bubblewrap cannot isolate on this machine: the sandboxed connector does not start."""


def _existing(paths: Any) -> list[Path]:
    """The permitted paths that exist now (a folder removed since is never created again by the sandbox)."""
    return [Path(str(path)) for path in paths or [] if str(path).strip() and Path(str(path)).exists()]


def wanted(config: dict) -> bool:
    return bool(config.get("sandbox"))


def wrap(config: dict, command: str, args: list[str], environment: dict[str, str] | None) -> tuple[str, list[str]]:
    """(command, args) of the server run inside the sandbox (unchanged when the connector does not ask for it)."""
    if not wanted(config):
        return command, args
    from engine.sandbox.core.mounts import is_socket_variable, sandbox_prefix

    folder = Path(str(config.get("cwd") or "")).expanduser()
    if "sandbox_write" in config and str(config.get("cwd") or "").strip():
        folder.mkdir(parents=True, exist_ok=True)       # an enrolled connector's own folder (mcp_isolation.py)
    if not str(config.get("cwd") or "").strip() or not folder.is_dir():
        raise SandboxUnavailable("a sandboxed connector needs its folder (cwd)")
    readable = [Path(sys.prefix), Path(sys.base_prefix), *_existing(config.get("sandbox_read"))]
    prefix = sandbox_prefix("task", folder, extra_writable=_existing(config.get("sandbox_write")), cwd=folder,
                            network=True, readable=readable)
    if not prefix:
        raise SandboxUnavailable("bubblewrap cannot isolate on this computer (Settings > Sandbox says why)")
    own = set(environment or {})
    kept: list[str] = []
    skip = False
    for index, argument in enumerate(prefix):
        if skip:
            skip = False
            continue
        if argument == "--unsetenv" and index + 1 < len(prefix) and prefix[index + 1] in own \
                and not is_socket_variable(prefix[index + 1]):
            skip = True                                  # its own key stays in its environment (never a host-IPC one)
            continue
        kept.append(argument)
    return kept[0], [*kept[1:], command, *args]


__all__ = ["SandboxUnavailable", "wanted", "wrap"]
