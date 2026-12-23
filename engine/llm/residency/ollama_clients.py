"""
Who else is asking the same Ollama something right now (process probe; complements external_turns' /api/ps one).

Live 2026-10-24 (17:37): a turn routed to lfm2.5:8b waited more than 10 minutes for its first token
while another program (a judge script of another application, `judge.py ollama:qwen3.5:4b ...`) kept
qwen3.5:4b busy with long generations. external_turns saw nothing: Ollama moves a model's expires_at when a request
ENDS, so a request in progress looks idle, and qwen3.5:4b had also been used by CarlEgid itself a minute before (own
use is never waited for). The status line said "GPU memory used by other programs: none; Ollama also holds
qwen3.5:4b": true, and no help.

foreign_requests(url) -> [Client(pid, name)] | None
  The processes, other than CarlEgid (this process and its children), with an ESTABLISHED TCP connection to the
  Ollama port of `url`. The runner's CPU was measured as a second condition and dropped: at 18:03 the judge's
  request was QUEUED in Ollama (runners at 2% of a core, the connection open), exactly the case to see. None =
  cannot be told (no psutil, a remote Ollama, connections not readable without privileges as on macOS): the callers
  keep their /api/ps rules. ~50 ms.

An idle keep-alive connection is not a request (live 2026-12-13, 23:25: the CarlEgid used every day kept a pooled
connection open to Ollama after an embedding, and a coding bench's staging copy waited its whole 240 s budget,
twice, for a "turn" nobody was taking). Where the kernel's TCP figures are readable (Linux `ss -ti`: milliseconds
since the socket last sent and last received data), a connection counts only while a request is outstanding (its
client sent after it last received: queued, or a long answer not streamed) or data arrived within RECENT_MS (an
answer streaming in). Unreadable figures keep the connection counting, as before.

A quick look is not a request either (live 2026-12-23, 16:54-17:50: another program's engine asked Ollama something
every 15 s and had its answer in the same millisecond; "data arrived within RECENT_MS" counted each look, so a
coding trial waited 55 minutes for a quiet that never came). Data that arrived less than QUICK_MS after the last
request went out is that request's whole answer: the connection is idle again. A streaming answer keeps receiving
long after its request went out, so it still counts.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0")
RECENT_MS = 5000                # data received this recently: an answer is streaming in
QUICK_MS = 1000                 # ...unless it came this soon after the request: a quick look, already answered
_SOCKET = re.compile(r"\S+:(\d+)\s+\S+:(\d+)\s*$")
_LAST = re.compile(r"\blast(snd|rcv):(\d+)")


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
    foreign = [c for c in connections if c.pid and c.pid not in own and c.raddr and c.raddr.port == port
               and c.status == psutil.CONN_ESTABLISHED]
    idle = idle_client_ports(port) if foreign else set()
    pids = sorted({c.pid for c in foreign if not (c.laddr and c.laddr.port in idle)})
    return [Client(pid, _label(psutil, pid)) for pid in pids if not _manages_models(psutil, pid)]


def idle_client_ports(port: int) -> set[int]:
    """The client-side ports of connections to `port` that carry no request now (module docstring); empty when the
    kernel's figures cannot be read, so every connection keeps counting."""
    ss = shutil.which("ss")
    if ss is None:
        return set()
    try:
        out = subprocess.run([ss, "-Htin", "state", "established", f"( dport = :{port} )"], capture_output=True,
                             text=True, timeout=2.0).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return parse_idle(out, port)


def parse_idle(text: str, port: int) -> set[int]:
    """`ss -Htin` output -> the idle client ports (an address line, then its indented figures line)."""
    idle: set[int] = set()
    client = None
    for line in text.splitlines():
        found = _SOCKET.search(line) if not line[:1].isspace() else None
        if found:
            client = int(found.group(1)) if int(found.group(2)) == port else None
            continue
        figures = dict((k, int(v)) for k, v in _LAST.findall(line))
        if client is not None and {"snd", "rcv"} <= figures.keys():
            # idle: its last data came in after (or with) its last request went out, and not just now, or just
            # now but right after its request (a quick look, answered at once)
            answered = figures["rcv"] <= figures["snd"]
            if answered and (figures["rcv"] >= RECENT_MS or figures["snd"] - figures["rcv"] < QUICK_MS):
                idle.add(client)
            client = None
    return idle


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

    Live 2026-11-17 (10:45-11:15): a second Ollama of another application (TOTO_CARLEGID,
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


__all__ = ["Client", "foreign_ollama_runners", "foreign_requests", "idle_client_ports", "ollama_host_port", "parse_idle"]
