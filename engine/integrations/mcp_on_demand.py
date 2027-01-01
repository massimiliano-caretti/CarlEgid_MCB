"""
MCP connectors started on demand (I217 M4 c): a server configured with `start: on_demand` does not run all the time.

    mcp_servers:
      github:
        command: npx
        args: [...]
        start: on_demand        # always (default: as before) | on_demand
        idle_stop_s: 300        # on_demand: stopped after this many seconds without a call

  - its tool list is remembered (data/mcp/tools_cache.json, per server, with a hash of its configuration): at the
    next engine start the tools are offered from that list WITHOUT starting the server;
  - the first call starts it (the call waits for the connection), and it stops again after idle_stop_s seconds
    without a call (a call in progress is never cut); its tools stay offered while it is stopped;
  - when it starts and lists other tools than the remembered ones, the registry and the list are updated;
  - without a remembered list (the first time, or the configuration changed) it starts once to read the list, which
    is saved, then it stops when idle like any other on-demand connector.
The connection itself (handshake, eras, list_changed, reconnect) is McpServerConnection's (mcp_bridge.py).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any

from engine.core.i18n import mark

logger = logging.getLogger(__name__)

DEFAULT_IDLE_STOP_S = 300.0
STATUS_IDLE = mark("on demand: not running")


def on_demand(config: dict) -> bool:
    return str(config.get("start") or "always").strip().lower() == "on_demand"


# --------------------------------------------------------------------------- #
# The remembered tool lists
# --------------------------------------------------------------------------- #

def config_hash(config: dict) -> str:
    """What makes a remembered list stale: the connector's configuration (command, args, url, env...)."""
    stable = {key: value for key, value in config.items() if key not in ("start", "idle_stop_s", "permission")}
    return hashlib.sha256(json.dumps(stable, sort_keys=True, default=str).encode()).hexdigest()


class ToolListCache:
    """{server: {"config": hash, "tools": [definitions as JSON]}} in one file; None = not remembered."""

    def __init__(self, path: Path | None):
        self.path = path

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8")) if self.path and self.path.is_file() else {}
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def get(self, name: str, config: dict) -> list | None:
        entry = self._read().get(name)
        if not isinstance(entry, dict) or entry.get("config") != config_hash(config):
            return None
        import mcp.types as types

        try:
            return [types.Tool.model_validate(item) for item in entry.get("tools") or []]
        except Exception:                                  # an older SDK's shape: read the list again
            return None

    def put(self, name: str, config: dict, definitions: list) -> None:
        if self.path is None:
            return
        data = self._read()
        data[name] = {"config": config_hash(config), "saved_at": time.time(),
                      "tools": [item.model_dump(mode="json", by_alias=True, exclude_none=True) for item in definitions]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")


# --------------------------------------------------------------------------- #
# The connection
# --------------------------------------------------------------------------- #

def connection_class():
    """OnDemandConnection, defined over mcp_bridge.McpServerConnection (imported late: no import cycle)."""
    from engine.integrations.mcp_bridge import CONNECT_TIMEOUT_S, STATUS_CONNECTED, McpServerConnection

    class OnDemandConnection(McpServerConnection):
        """A connector that runs only while it is used (module docstring)."""

        def __init__(self, *args: Any, cache: ToolListCache, **kwargs: Any):
            super().__init__(*args, **kwargs)
            self.cache = cache
            self.idle_stop_s = float(self.config.get("idle_stop_s") or DEFAULT_IDLE_STOP_S)
            self._calls = 0
            self._last_used = time.monotonic()
            self._idle_task: asyncio.Task | None = None
            self._stopping_idle = False                     # read by the bridge: an idle stop keeps the tools
            self._from_cache = False
            self._start_lock = asyncio.Lock()

        # -- the bridge's start: from the remembered list, or once to read it ---------------------------------

        async def start(self) -> None:
            from engine.integrations.mcp_provenance import verify
            await verify(self)                              # a changed program asks before the first call too
            remembered = self.cache.get(self.name, self.config)
            if remembered is None:
                await self._run()                           # the first time: read the list, then idle-stop
                return
            self._from_cache = True
            try:
                self._set_tools(remembered)
            finally:
                self._from_cache = False
            self.status = STATUS_IDLE
            if self.on_connected:
                self.on_connected(self)                     # offered at once, nothing started

        async def _run(self) -> None:
            """One start of the server; its tools offered so far (remembered) are replaced by the ones it lists."""
            running = self._task
            if running is not None and not running.done():   # never two connections at once (review 2026-10-29)
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)
            self._stop, self._ready = asyncio.Event(), asyncio.Event()
            previous, connected = list(self.tools), self.on_connected
            if previous and self.on_tools_changed:
                self.on_connected = lambda conn: self.on_tools_changed(conn, previous)
            try:
                await super().start()
            finally:
                self.on_connected = connected
            if self.status == STATUS_CONNECTED:
                self._watch_idle()

        def _set_tools(self, definitions: list) -> None:
            super()._set_tools(definitions)
            if not self._from_cache:                         # listed by the server itself: remember it
                self.cache.put(self.name, self.config, definitions)
                self._watch_idle()                           # also after an automatic reconnect (review 2026-10-29)

        # -- a call: started when needed, kept while in use ---------------------------------------------------

        async def ensure_session(self):
            async with self._start_lock:
                running = self._task
                if self.session is None and running is not None and not running.done():
                    try:                                    # a reconnect in progress: wait for it (review 2026-10-29)
                        await asyncio.wait_for(self._ready.wait(), timeout=CONNECT_TIMEOUT_S)
                    except asyncio.TimeoutError:
                        pass
                if self.session is None:
                    logger.info("MCP server %s: started on demand", self.name)
                    await self._run()
            self._last_used = time.monotonic()
            return self.session

        def call_started(self) -> None:
            self._calls += 1
            self._last_used = time.monotonic()

        def call_finished(self) -> None:
            self._calls = max(0, self._calls - 1)
            self._last_used = time.monotonic()

        def _watch_idle(self) -> None:
            if self._idle_task is None or self._idle_task.done():
                from engine.core.temporary_scope import outside
                with outside():             # it watches the server for every chat: never a temporary chat's scope
                    self._idle_task = asyncio.create_task(self._idle_loop())

        async def _idle_loop(self) -> None:
            while True:                                      # started from _set_tools, just before the session is set
                await asyncio.sleep(min(self.idle_stop_s, 5.0))
                if self.session is None:
                    return                                   # a reconnect watches again when it lists the tools
                if self._calls == 0 and time.monotonic() - self._last_used >= self.idle_stop_s:
                    await self._stop_idle()
                    return

        async def _stop_idle(self) -> None:
            """Stops the server; its tools stay registered (they start it again on their next call)."""
            kept = list(self.tools)
            self._stopping_idle = True
            try:
                await super().stop()
            finally:
                self._stopping_idle = False
            self.tools, self.status, self.error = kept, STATUS_IDLE, None
            logger.info("MCP server %s: stopped after %.0f s without a call", self.name, self.idle_stop_s)

        async def stop(self) -> None:
            if self._idle_task is not None:
                self._idle_task.cancel()
            await super().stop()

    return OnDemandConnection
