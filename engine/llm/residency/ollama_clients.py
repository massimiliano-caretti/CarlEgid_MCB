"""
Who else is asking the same Ollama something right now (process probe; complements external_turns' /api/ps one).

Live 2026-10-24 (chat 00000000, 17:37): a turn routed to lfm2.5:8b waited more than 10 minutes for its first token
while another program (a judge script of another application, `judge.py ollama:qwen3.5:4b ...`) kept
qwen3.5:4b busy with long generations. external_turns saw nothing: Ollama moves a model's expires_at when a request
ENDS, so a request in progress looks idle, and qwen3.5:4b had also been used by CarlEgid itself a minute before (own
use is never waited for). The status line said "GPU memory used by other programs: none; Ollama also holds
qwen3.5:4b": true, and no help.

foreign_requests(url) -> [Client(pid, name)] | None
  The processes, other than CarlEgid (this process and its children), with an ESTABLISHED TCP connection to the
  Ollama port of `url`. The runner's CPU was measured as a second condition and dropped: at 18:03 the judge's
  request was QUEUED in Ollama (runners at 2% of a core, the connection open), exactly the case to see. An idle
  keep-alive connection of another client also counts; the wait it may cause is bounded (residency.external_wait_s)
  and its status line names the program. None = cannot be told (no psutil, a remote Ollama, connections not
  readable without privileges as on macOS): the callers keep their /api/ps rules. ~50 ms.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0")


@dataclass(frozen=True)
class Client:
    pid: int
    name: str


def _port(url: str) -> int | None:
    if not url:
        return None                                   # no Ollama URL known (tests, a client without one)
    parsed = urlparse(url if "//" in url else f"http://{url}")
    if (parsed.hostname or "") not in LOCAL_HOSTS:
        return None                                   # a remote Ollama: its clients are not on this machine
    return parsed.port or 11434


def _own_pids(psutil) -> set[int]:
    me = psutil.Process(os.getpid())
    return {me.pid, *(child.pid for child in me.children(recursive=True))}


def _label(psutil, pid: int) -> str:
    try:
        args = psutil.Process(pid).cmdline()
    except Exception:
        return f"pid {pid}"
    module = args[args.index("-m") + 1] if "-m" in args[:-1] else ""
    script = module or next((os.path.basename(a) for a in args[1:] if a.endswith(".py")), "")
    return script or (os.path.basename(args[0]) if args else f"pid {pid}")


def foreign_requests(url: str) -> list[Client] | None:
    """The module docstring (blocking: call it in a thread)."""
    port = _port(url or "")
    if port is None:
        return None
    try:
        import psutil

        connections = psutil.net_connections(kind="tcp")
        own = _own_pids(psutil)
    except Exception as exc:                          # no psutil, or AccessDenied (macOS without root)
        logger.debug("Ollama clients not readable: %s", exc)
        return None
    pids = sorted({c.pid for c in connections if c.pid and c.pid not in own and c.raddr
                   and c.raddr.port == port and c.status == psutil.CONN_ESTABLISHED})
    return [Client(pid, _label(psutil, pid)) for pid in pids if not _manages_models(psutil, pid)]


def _manages_models(psutil, pid: int) -> bool:
    """The ollama command line pulling, listing or removing models (live 2026-10-25: `ollama pull lfm2.5:24b`
    held a chat turn for five minutes): it uses no model, nobody's turn to wait for."""
    try:
        args = psutil.Process(pid).cmdline()
    except Exception:
        return False
    return bool(args) and os.path.basename(args[0]) == "ollama" and any(a in MANAGEMENT for a in args[1:3])


MANAGEMENT = ("pull", "push", "list", "ls", "ps", "show", "cp", "rm", "create", "stop", "--version", "-v")


def foreign_ollama_runners(url: str, pids, psutil=None) -> dict[int, str]:
    """The GPU processes among `pids` that belong to ANOTHER Ollama server, by pid -> label for the status line.

    Live 2026-11-17 (chat 00000000, 10:45-11:15): a second Ollama of another application (TOTO_CARLEGID,
    OLLAMA_HOST=127.0.0.1:11435, OLLAMA_KEEP_ALIVE=-1) kept a 6.5 GB runner in the GPU for hours; qwen3.5:9b had
    5% of its layers in GPU memory (3 tokens/s instead of 43) and the status line said "GPU memory used by other
    programs: none", because every process named ollama / llama-server was taken for CarlEgid's own Ollama. A
    runner is now foreign when the `ollama serve` it descends from listens on another port than CarlEgid's (read
    from its OLLAMA_HOST, default 11434). When that cannot be read (a server of another user, no psutil, a remote
    Ollama) the runner keeps counting as Ollama's own, as before.
    """
    port = _port(url or "")
    if port is None:
        return {}
    try:
        if psutil is None:
            import psutil
    except Exception:
        return {}
    found: dict[int, str] = {}
    for pid in pids:
        server = _serving_ancestor(psutil, pid)
        other = _server_port(psutil, server) if server else None
        if other is not None and other != port:
            found[pid] = f"another Ollama server (port {other}, pid {server})"
    return found


def _serving_ancestor(psutil, pid: int, depth: int = 4) -> int | None:
    """The pid of the `ollama serve` process that is `pid` or one of its parents (None = not under one)."""
    try:
        process = psutil.Process(pid)
        for _ in range(depth):
            args = process.cmdline()
            if args and os.path.basename(args[0]).startswith("ollama") and "serve" in args[1:3]:
                return process.pid
            process = process.parent()
            if process is None:
                return None
    except Exception:
        return None
    return None


def _server_port(psutil, pid: int) -> int | None:
    """The port an `ollama serve` listens on, from its OLLAMA_HOST (None = its environment is not readable)."""
    try:
        host = psutil.Process(pid).environ().get("OLLAMA_HOST", "")
    except Exception:
        return None
    return ollama_host_port(host)


def ollama_host_port(host: str) -> int:
    """OLLAMA_HOST as Ollama reads it: "", "0.0.0.0", "127.0.0.1:11435", ":11435", "http://host:port"."""
    host = (host or "").strip()
    if not host:
        return 11434
    parsed = urlparse(host if "//" in host else f"http://{host}")
    try:
        return parsed.port or 11434
    except ValueError:
        return 11434


__all__ = ["Client", "foreign_ollama_runners", "foreign_requests", "ollama_host_port"]
