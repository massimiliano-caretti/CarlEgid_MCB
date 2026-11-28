"""
MCP-W: the MCP servers of the Internet (the owner, 2026-10-24: "a second icon next to WEB, MCP-W, on and green by
default, with a light when CarlEgid uses it"; servers found in the network, added on request into a local MCP_W
folder).

  options(settings)        integrations.mcp_web with its defaults and the owner's switch from the interface
  enabled(settings)        CarlEgid may use them (the MCP-W chip); off = web_search uses only the ddgs engines, no
                           registry search, no install
  set_enabled(settings, on) the chip's switch, saved in <data_dir>/mcp_web.json (0600, atomic) and applied at once
  load_saved(settings)     at start, the saved switch over the configuration files
  install_dir(settings)    where an added server is installed: install_dir, default <data_dir>/MCP_W
  RemoteMcp(url, timeout)  one long-lived session to a remote MCP server (Streamable HTTP): opened on the first call,
                           reused by the next ones (a call costs the request alone, no handshake: Parallel Search's
                           initialize took 0.21 s, a search 0.53-1.37 s, measured 2026-10-24), closed after IDLE_S
                           without calls or when it breaks (the next call opens a new one). Every call is an MCP-W use
                           for the activity light (net_activity kind "mcp").

Nothing here runs unless a caller asks: no connection at start.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

SECTION = "mcp_web"
FILE_NAME = "mcp_web.json"
FOLDER = "MCP_W"
BROKEN = object()                  # queued by a call whose transport failed: the session ends
CONCURRENT_CALLS = 4               # calls of one remote session answering together
IDLE_S = 300.0                         # a session without calls this long is closed (the next call opens a new one)


def options(settings: Any) -> dict[str, Any]:
    from engine.core.settings.loading import integration_options

    return integration_options(settings, SECTION)


def enabled(settings: Any) -> bool:
    try:
        return bool(options(settings).get("enabled", True))
    except Exception:
        return False


def install_dir(settings: Any) -> Path:
    configured = str(options(settings).get("install_dir") or "").strip()
    return Path(os.path.expanduser(configured)) if configured else Path(settings.paths.data_dir) / FOLDER


def _saved_path(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / FILE_NAME


def set_enabled(settings: Any, on: bool) -> bool:
    """The chip's switch: applied now and saved for the next starts."""
    section = settings.integrations.setdefault(SECTION, {})
    section["enabled"] = bool(on)
    path = _saved_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"enabled": bool(on)}), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    return bool(on)


def load_saved(settings: Any) -> bool:
    """The switch saved from the interface over the configuration (False when there is none or it is unreadable)."""
    try:
        saved = json.loads(_saved_path(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(saved, dict) or not isinstance(saved.get("enabled"), bool):
        return False
    settings.integrations.setdefault(SECTION, {})["enabled"] = saved["enabled"]
    return True


class RemoteMcp:
    """A long-lived session to one remote MCP server (module docstring)."""

    def __init__(self, url: str, timeout_s: float = 20.0, label: str = ""):
        self.url = url
        self.timeout_s = float(timeout_s)
        self.label = label or (urlparse(url).hostname or url)
        self._queue: asyncio.Queue | None = None
        self._worker: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.tools: list[Any] = []

    async def call(self, name: str, arguments: dict[str, Any]) -> Any:
        """tools/call on the server (opens the session when needed); raises on failure or timeout."""
        from engine.core.platform import net_activity

        loop = asyncio.get_running_loop()
        if self._worker is None or self._worker.done() or self._loop is not loop:
            self._queue, self._loop = asyncio.Queue(), loop
            from engine.core.temporary_scope import outside
            with outside():                 # it serves every later call too: never a temporary chat's scope
                self._worker = loop.create_task(self._serve(), name=f"mcp-web {self.label}")
        reply: asyncio.Future = loop.create_future()
        await self._queue.put((name, arguments, reply))
        with net_activity.using(f"{self.label}: {name}", kind="mcp"):
            try:
                return await asyncio.wait_for(asyncio.shield(reply), self.timeout_s + 15.0)
            except asyncio.TimeoutError:
                self.close()                              # a stuck session is not reused
                raise

    async def _serve(self) -> None:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        queue = self._queue
        pending: tuple | None = None
        running: dict[asyncio.Task, asyncio.Future] = {}      # the calls answering now -> their callers' replies
        broken: list[BaseException] = []                     # a call's transport failure: the session is not reused
        limit = asyncio.Semaphore(CONCURRENT_CALLS)

        async def answer(session, name: str, arguments: dict, reply: asyncio.Future) -> None:
            async with limit:
                try:
                    result = await session.call_tool(name, arguments, read_timeout_seconds=self.timeout_s)
                except Exception as exc:  # noqa: BLE001 - this call's own failure reaches only its caller
                    if not reply.done():
                        reply.set_exception(exc)
                    if getattr(exc, "error", None) is None:      # not the server's JSON-RPC error: the transport broke,
                        broken.append(exc)                       # the session ends and the next call opens a new one
                        queue.put_nowait(BROKEN)
                    return
            if not reply.done():
                reply.set_result(result)

        try:
            async with streamable_http_client(self.url) as streams:
                read, write = streams[0], streams[1]
                async with ClientSession(read, write, read_timeout_seconds=self.timeout_s) as session:
                    await asyncio.wait_for(session.initialize(), self.timeout_s)
                    while True:
                        try:
                            pending = await asyncio.wait_for(queue.get(), IDLE_S)
                        except asyncio.TimeoutError:
                            if running:
                                continue                  # idle only when no call is still answering
                            return                        # idle: closed, the next call opens a new session
                        if pending is BROKEN:
                            pending = None
                            raise broken[0]
                        name, arguments, reply = pending
                        # calls of one session run together (JSON-RPC ids keep them apart): a slow search does not
                        # hold the next fetch (the owner, 2026-11-27, MCP performance)
                        task = asyncio.create_task(answer(session, name, arguments, reply))
                        running[task] = reply
                        task.add_done_callback(lambda done: running.pop(done, None))
                        pending = None
        except asyncio.CancelledError:
            _fail(list(running.values()), RuntimeError(f"MCP-W session to {self.label} closed"), running)
            raise
        except BaseException as exc:                      # the SDK raises exception groups: the caller gets the cause
            cause = _root_cause(exc)
            logger.info("MCP-W session to %s closed: %s", self.label, cause)
            error = cause if isinstance(cause, Exception) else RuntimeError(str(cause))
            _fail([pending[2]] if pending is not None else [], error, running)
            for item in _drain(queue):
                if not item[2].done():
                    item[2].set_exception(error)

    def close(self) -> None:
        if self._worker is not None and not self._worker.done():
            self._worker.cancel()
        self._worker = None


def _fail(replies: list, error: Exception, running: dict) -> None:
    """The session ended: every call still answering and every reply given gets the error."""
    for task, reply in list(running.items()):
        task.cancel()
        replies.append(reply)
    for reply in replies:
        if not reply.done():
            reply.set_exception(error)


def _drain(queue: asyncio.Queue | None) -> list:
    items = []
    while queue is not None and not queue.empty():
        items.append(queue.get_nowait())
    return items


def _root_cause(exc: BaseException) -> BaseException:
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


__all__ = ["FOLDER", "RemoteMcp", "enabled", "install_dir", "load_saved", "options", "set_enabled"]
