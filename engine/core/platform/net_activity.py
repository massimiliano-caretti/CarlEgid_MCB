"""
Is CarlEgid using the Internet right now? (the owner, 2026-10-23: a WEB icon, grey, green while CarlEgid is online, in
the web interface and in the VS Code extension; TODO item 8b).

Two sources, counted together:
  - every httpx request to a host that is not local (install(): the transports of httpx and of httpx2, the MCP SDK's
    own copy, async and sync, are wrapped once at start, so the clients built anywhere in the engine count). A streamed answer counts
    until its body is closed; an entry never closed expires after STALE_S;
  - the tools of the "web" group while they run (using(name)): web_search reaches the Internet through its own client
    (ddgs / primp), not httpx.
MCP-W (engine/integrations/mcp_web.py): what CarlEgid does with the MCP servers of the Internet (Parallel Search, the
official registry, a remote connector) is begun with kind="mcp": it counts for the WEB view too (it is Internet use),
and snapshot()["mcp"] reports it on its own (the light of the Agents-W chip). Its "what" is "<server>: <tool>" (or
the server alone): mcp_sources() splits it per server, with when each one was last used (the Agents-W list).
Local hosts never count: localhost, IP literals that are loopback / private / link-local, a name without a dot, and
.local / .lan / .home / .internal names (Ollama, ComfyUI, Home Assistant, the machines of the home network).

snapshot() -> {"active", "recent" (active or ended RECENT_S ago), "what": [up to MAX_WHAT names: tools first, then
hosts], "since", "last_at"}: GET
/api/system/network (engine/api/routes/system/network_activity.py). A request costs one dict update and a cached host
check (no DNS, no I/O); nothing is logged or stored.
"""

from __future__ import annotations

import ipaddress
import itertools
import sys
import threading
import time
from contextlib import contextmanager, nullcontext
from functools import lru_cache
from typing import Any, Iterator


RECENT_S = 8.0               # "recent": a request this long ago still lights WEB (the owner, 2026-11-06: a 2 s weather read lit
                             # it for 3 s and he never saw it; 1.5 s before)
STALE_S = 1800.0              # an entry never closed (a stream nobody closed) stops counting after this
MAX_WHAT = 4
LOCAL_SUFFIXES = (".local", ".lan", ".home", ".internal", ".localhost", ".home.arpa")

_lock = threading.Lock()
_active: dict[int, tuple[str, float, bool, str]] = {}   # token -> (what, started, is_tool, kind: web | mcp)
_ids = itertools.count(1)
_since: float | None = None
_last_at: dict[str, float] = {}                     # kind -> when its last entry ended
_mcp_last: dict[str, float] = {}                    # MCP server ("<server>: <tool>" before the colon) -> last use ended
_installed = False


@lru_cache(maxsize=512)
def is_local(host: str) -> bool:
    """A host of this computer or of the home network (module docstring)."""
    name = (host or "").strip("[]").lower().rstrip(".")
    if not name or name == "localhost" or "." not in name and ":" not in name:
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return name.endswith(LOCAL_SUFFIXES)
    return address.is_loopback or address.is_private or address.is_link_local or address.is_unspecified


def begin(what: str, tool: bool = False, kind: str = "web") -> int:
    global _since
    now = time.time()
    with _lock:
        token = next(_ids)
        if not _active:
            _since = now
        _active[token] = (what, now, tool, kind)
    return token


def end(token: int) -> None:
    with _lock:
        entry = _active.pop(token, None)
        if entry is not None:
            now = time.time()
            _last_at["web"] = now
            if entry[3] != "web":
                _last_at[entry[3]] = now
            if entry[3] == "mcp":
                _mcp_last[_server_of(entry[0])[0]] = now


@contextmanager
def using(what: str, kind: str = "web") -> Iterator[None]:
    """A tool that reaches the Internet runs (the "web" group), or an MCP-W use (kind "mcp")."""
    token = begin(what, tool=True, kind=kind)
    try:
        yield
    finally:
        end(token)


def tool_use(tool: Any, online: str = ""):
    """
    using(name) for a tool of the "web" group, or using(online) when the agent loop found that the call reaches the
    Internet through a program (engine/agents/loop/online_use.py); else a context that does nothing.
    """
    if getattr(tool, "group", "") == "web":
        return using(tool.name)
    return using(online) if online else nullcontext()


def snapshot(now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    with _lock:
        for token in [t for t, entry in _active.items() if now - entry[1] > STALE_S]:
            del _active[token]
        entries = sorted(_active.values(), key=lambda entry: (not entry[2], entry[1]))
        since, last_at = _since, dict(_last_at)
    view = _view(entries, last_at.get("web"), now)
    view["since"] = since if entries else None
    view["mcp"] = _view([entry for entry in entries if entry[3] == "mcp"], last_at.get("mcp"), now)
    return view


def _server_of(what: str) -> tuple[str, str]:
    """("<server>", "<tool>") of an MCP use's "what" ("MCP registry" alone: no tool)."""
    server, _, tool = what.partition(": ")
    return server, tool


def mcp_sources(now: float | None = None) -> dict[str, dict[str, Any]]:
    """Per MCP server of the Internet: {active, what (its tools running now), last_at (its last use ended)}."""
    now = time.time() if now is None else now
    with _lock:
        running = [entry[0] for entry in _active.values() if entry[3] == "mcp" and now - entry[1] <= STALE_S]
        sources = {server: {"active": False, "what": [], "last_at": at} for server, at in _mcp_last.items()}
    for what in running:
        server, tool = _server_of(what)
        source = sources.setdefault(server, {"active": False, "what": [], "last_at": None})
        source["active"] = True
        if tool and tool not in source["what"]:
            source["what"].append(tool)
    return sources


def _view(entries: list, last_at: float | None, now: float) -> dict[str, Any]:
    what = list(dict.fromkeys(entry[0] for entry in entries))[:MAX_WHAT]
    recent = bool(entries) or (last_at is not None and now - last_at <= RECENT_S)
    return {"active": bool(entries), "recent": recent, "what": what, "last_at": last_at}


def _counted_streams(module: Any) -> tuple[type, type]:
    """The body wrappers of one httpx-like module: a request stops counting when its body is closed."""

    class CountedAsync(module.AsyncByteStream):
        def __init__(self, stream: Any, token: int):
            self._stream, self._token = stream, token

        async def __aiter__(self):
            async for chunk in self._stream:
                yield chunk

        async def aclose(self) -> None:
            try:
                await self._stream.aclose()
            finally:
                end(self._token)

    class CountedSync(module.SyncByteStream):
        def __init__(self, stream: Any, token: int):
            self._stream, self._token = stream, token

        def __iter__(self):
            yield from self._stream

        def close(self) -> None:
            try:
                self._stream.close()
            finally:
                end(self._token)

    return CountedAsync, CountedSync


def _shown(request: Any, host: str) -> str:
    """The name shown for a request: a pinned https request (pinned_http) connects to an address but keeps the name
    as its TLS server name (whether it is local is decided by the address it connects to)."""
    name = request.extensions.get("sni_hostname")
    return name if isinstance(name, str) and name else host


def _wrap(module: Any) -> None:
    counted_async, counted_sync = _counted_streams(module)
    async_send = module.AsyncHTTPTransport.handle_async_request
    sync_send = module.HTTPTransport.handle_request

    async def handle_async_request(self, request):
        host = request.url.host
        if is_local(host):
            return await async_send(self, request)
        token = begin(_shown(request, host))
        try:
            response = await async_send(self, request)
        except BaseException:
            end(token)
            raise
        response.stream = counted_async(response.stream, token)
        return response

    def handle_request(self, request):
        host = request.url.host
        if is_local(host):
            return sync_send(self, request)
        token = begin(_shown(request, host))
        try:
            response = sync_send(self, request)
        except BaseException:
            end(token)
            raise
        response.stream = counted_sync(response.stream, token)
        return response

    module.AsyncHTTPTransport.handle_async_request = handle_async_request
    module.HTTPTransport.handle_request = handle_request


def install() -> None:
    """Wraps the transports of httpx and of httpx2 (the MCP SDK's own copy) once (idempotent)."""
    global _installed
    if _installed:
        return
    import importlib
    # httpcore's first request imports its anyio backend and tries "import sniffio" (optional, absent here) on the
    # event loop: 217 + 443 ms stalls at a start with a busy disk (measured). Done here, at the start, before any
    # request. httpcore repeats the attempt at every connection, and a failed import is never cached: five stats,
    # each one releasing the GIL (61 of the 237 latest stalls stood there). None in sys.modules answers ImportError at
    # once: the same "not installed", 30 -> 0.7 us alone, 0.9-4.6 ms -> below 0.01 ms beside a busy thread
    for name in ("httpcore._backends.anyio", "sniffio"):
        try:
            importlib.import_module(name)
        except ImportError:
            if name == "sniffio":
                sys.modules[name] = None  # type: ignore[assignment]
    for name in ("httpx", "httpx2"):
        try:
            _wrap(importlib.import_module(name))
        except (ImportError, AttributeError):
            continue
    _installed = True


def reset() -> None:
    """Tests: nothing active, nothing seen."""
    global _since
    with _lock:
        _active.clear()
        _last_at.clear()
        _mcp_last.clear()
        _since = None


__all__ = ["STALE_S", "begin", "end", "install", "is_local", "mcp_sources", "reset", "snapshot", "tool_use", "using"]
