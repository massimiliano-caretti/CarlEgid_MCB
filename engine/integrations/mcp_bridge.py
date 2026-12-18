"""
MCP bridge (Model Context Protocol): CarlEgid as a client of MCP servers.

Every server configured in settings.yaml (section `mcp_servers`) is started
(stdio) or reached over HTTP; its tools become tools of the agent with the
name `mcp__<server>__<tool>`. Examples of servers: GitHub, filesystem,
databases, Google Drive, Notion, browser...

Configuration of a server:
    name:
      command: npx                       # or url: http://localhost:8000/mcp
      args: ["-y", "@modelcontextprotocol/server-filesystem", "/home/user/Documents"]
      env: {KEY: value}                  # optional
      env_file: ~/.config/carlegid/github.env   # optional: credentials file (KEY=VALUE lines or a JSON object),
                                         # re-read at every start of the server (rotated tokens are picked up)
      permission: ask                    # ask (default) | auto
      enabled: true

Every connection lives in its own asynchronous task for the whole life of the engine (settings
integrations.mcp_bridge, engine/core/settings/loading.py INTEGRATION_DEFAULTS):
  - the session opens in the server's protocol era (discover_probe: server/discover first, then initialize; a server
    that speaks only the stateless 2026-07-28 revision is reachable): engine/integrations/mcp_client_era.py;
  - tools/list is read page by page (nextCursor, at most MAX_LIST_PAGES pages);
  - notifications/tools/list_changed (follow_list_changed): the list is read again and the connector's own tools
    are replaced (the collision rules of _register_tools apply again, another connector's or CarlEgid's tool is
    never touched); at 2026-07-28 the notification arrives on a subscriptions/listen stream;
  - a server that stops (its process exits, the stream closes; a Streamable HTTP server that no longer answers the
    check every http_check_s seconds): its tools are removed at once, so the model is never
    offered a dead tool; with `reconnect` the connection is started again after 1, 2, 4... s (at most
    reconnect_max_s), at most reconnect_attempts times in a row, and its tools come back when it answers.
What the server may ask back (roots, logging, sampling, elicitation): engine/integrations/mcp_client_features.py.
The remote tools themselves (names, descriptions, hints, calls): engine/integrations/mcp_remote_tool.py.
diagnose_server() starts a separate test instance of a server and reports every step (start, handshake,
tool list) with its timing and the last lines the server wrote on stderr ("Diagnose" in Settings).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

from engine.core.i18n import mark
from engine.integrations import mcp_client_era, mcp_client_features
from engine.integrations.mcp_on_demand import ToolListCache, connection_class, on_demand
# McpTool and the naming helpers live in mcp_remote_tool.py; imported here for the callers of this module
from engine.integrations.mcp_remote_tool import (MAX_TOOL_NAME, McpTool, field, remote_server_address,  # noqa: F401
                                                 tool_name_for, tool_names_for)

if TYPE_CHECKING:
    from engine.security.permissions.permission_manager import PermissionManager
    from engine.tools.framework.registry import ToolRegistry

logger = logging.getLogger(__name__)


def era_key(name: str, config: dict) -> str:
    """The server's identity for the era memory (mcp_client_era): its name and where it runs."""
    return f"{name}|{config.get('url') or config.get('command') or ''}"

CONNECT_TIMEOUT_S = 60
DIAGNOSE_TIMEOUT_S = 45
STDERR_LINES = 20
MAX_LIST_PAGES = 50                 # a server that keeps answering with a nextCursor: the rest is not read
RECONNECT_STABLE_S = 60.0           # a session that lasted this long resets the count of reconnection attempts
# Defaults of integrations.mcp_bridge (the engine passes the settings; scripts and tests get these)
DEFAULT_OPTIONS = {"reconnect": True, "reconnect_attempts": 6, "reconnect_max_s": 60.0, "follow_list_changed": True,
                   "description_chars": 600, "destructive_hint_confirms": False, "discover_probe": True,
                   "http_check_s": 30, "timeout_s": 300, "parallel_reads": True, "sampling": "ask", "elicitation": "ask",
                   "pin_tools": True, "pin_programs": True, "builtin_duplicates": "both",
                   "duplicate_ranking": "latency", "sandbox_new_connectors": True}
# State of a connection, shown in the interface (constant labels: translated there)
STATUS_STARTING = mark("starting")                # also while a stopped server waits to be started again
STATUS_CONNECTED = mark("connected")
STATUS_ERROR = mark("error")
STATUS_SIGN_IN = mark("sign-in required")
STATUS_DISABLED = mark("disabled")


def innermost_exception(exc: BaseException) -> BaseException:
    """The real cause inside the ExceptionGroups created by anyio task groups."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


class CredentialsFileError(ValueError):
    """The credentials file of a connector cannot be read."""


def load_env_file(path: str) -> dict[str, str]:
    """
    Variables of a credentials file: a JSON object, or KEY=VALUE lines ("export " prefix, quotes and
    # comments allowed). Read again at every start of the server.
    """
    file = Path(os.path.expanduser(str(path)))
    try:
        text = file.read_text(encoding="utf-8")
    except OSError as exc:
        raise CredentialsFileError(f"credentials file not readable: {file} ({exc.strerror or exc})") from exc
    if text.lstrip().startswith("{"):
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise CredentialsFileError(f"credentials file is not valid JSON: {file}") from exc
        return {str(key): str(value) for key, value in data.items() if value is not None}
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key.strip():
            values[key.strip()] = value
    return values


# Engine variables a stdio server may need besides the MCP default ones (HOME, PATH, USER...): locale, proxy,
# temporary folder. Never the whole engine environment: it holds secrets (Telegram token, email/CalDAV passwords)
# and the servers are often third-party code (npx).
INHERITED_ENV = ("LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR", "TEMP", "TMP",
                 "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
                 "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "DISPLAY", "WAYLAND_DISPLAY")


def server_environment(config: dict) -> dict[str, str]:
    """
    Environment of a stdio server: the MCP default variables plus a few harmless ones of the engine, the inline
    env, then the credentials file (read now).
    """
    from mcp.client.stdio import get_default_environment
    environment = {**get_default_environment(), **{k: os.environ[k] for k in INHERITED_ENV if k in os.environ},
                   **{k: str(v) for k, v in (config.get("env") or {}).items()}}
    if config.get("env_file"):
        environment.update(load_env_file(config["env_file"]))
    return environment


def oauth_account(config: dict) -> str:
    """The account whose sign-in a connector uses (the one that completed it; the owner by default)."""
    from engine.integrations.mcp_oauth import OWNER_KEY
    return str((config.get("oauth") or {}).get("account") or OWNER_KEY)


def _http_transport(config: dict, oauth=None, name: str = ""):
    """Streamable HTTP or legacy SSE, with the connector's headers, the SSRF guard and OAuth (mcp_http.py)."""
    from engine.integrations.mcp_http import http_transport
    return http_transport(config, oauth, name, STATUS_SIGN_IN)


def open_transport(config: dict, errlog=None, oauth=None, name: str = ""):
    """Transport of a server: HTTP (streamable or SSE) for url, otherwise a stdio subprocess (stderr to errlog)."""
    if config.get("url"):
        return _http_transport(config, oauth, name)
    from mcp import StdioServerParameters
    from mcp.client.stdio import stdio_client
    from engine.integrations.mcp_sandbox import wrap
    environment = server_environment(config)
    command, args = wrap(config, config["command"], [str(a) for a in config.get("args") or []], environment)
    parameters = StdioServerParameters(command=command, args=args, env=environment,
                                       cwd=str(config["cwd"]) if config.get("cwd") else None)
    return stdio_client(parameters, errlog=errlog or sys.stderr)


class WatchedStream:
    """
    The transport's read stream, telling the connection when it ends: a server whose process exits leaves the SDK's
    session open (only the pending requests fail with "Connection closed"), so the end of the stream is the signal.
    """

    def __init__(self, stream, closed: asyncio.Event):
        self._stream, self._closed = stream, closed

    async def __aenter__(self):
        await self._stream.__aenter__()
        return self

    async def __aexit__(self, *exc_info):
        self._closed.set()
        return await self._stream.__aexit__(*exc_info)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return await self._stream.__anext__()
        except BaseException:
            self._closed.set()                    # end of the stream (StopAsyncIteration), closed or broken
            raise

    def __getattr__(self, name: str):
        return getattr(self._stream, name)


async def list_all_tools(session) -> list:
    """Every tool of the server: tools/list page by page (nextCursor), at most MAX_LIST_PAGES pages."""
    import mcp.types as types

    tools: list = []
    cursor, seen = None, set()
    for _ in range(MAX_LIST_PAGES):
        result = await session.list_tools(params=types.PaginatedRequestParams(cursor=cursor) if cursor else None)
        tools += list(result.tools)
        cursor = field(result, "next_cursor", "nextCursor")
        if not cursor or cursor in seen:              # the last page (or a server that repeats a cursor)
            return tools
        seen.add(cursor)
    logger.warning("MCP tools/list: more than %d pages, the rest is not read", MAX_LIST_PAGES)
    return tools


async def first_of(*events: asyncio.Event) -> None:
    """Returns as soon as one of the events is set."""
    waiters = [asyncio.ensure_future(event.wait()) for event in events]
    try:
        await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()


class McpServerConnection:
    def __init__(self, name: str, config: dict, on_connected=None, oauth=None, options: dict | None = None,
                 on_disconnected=None, on_tools_changed=None):
        self.name = name
        self.config = config
        self.oauth = oauth                    # McpOAuthManager, for the connectors that sign in
        self.options = {**DEFAULT_OPTIONS, **(options or {})}       # integrations.mcp_bridge
        self.on_connected = on_connected      # callback(connection) when the tools are listed (also after a timeout)
        self.on_disconnected = on_disconnected    # callback(connection) when a connected session ends
        self.on_tools_changed = on_tools_changed  # callback(connection, previous tools) after list_changed
        self.session = None
        self.protocol_version = ""            # of the current session (2026-07-28 = the stateless era)
        self.tools: list[McpTool] = []        # its tools in the registry (a refused name is left out)
        self.collisions: list[str] = []       # tools left out because their name was taken (shown in describe())
        self.status = STATUS_STARTING
        self.error: str | None = None
        self._ready = asyncio.Event()
        self._stop = asyncio.Event()
        self._list_changed = asyncio.Event()
        self._task: asyncio.Task | None = None

    def _transport(self):
        return open_transport(self.config, oauth=self.oauth, name=self.name)   # the credentials file is read again at every start

    async def _on_message(self, message) -> None:
        """Notifications of the server (the SDK's message_handler): list_changed is handled by _watch."""
        import mcp.types as types
        if isinstance(message, types.ToolListChangedNotification):
            self._list_changed.set()

    async def _serve(self) -> bool:
        """One session with the server, until stop() or until the server goes away. True when it connected."""
        from mcp import ClientSession
        from engine.integrations.mcp_provenance import verify
        connected = False
        try:
            await verify(self)                    # its program pinned like its tools (SR26-29; stat-cached, no rehash)
            async with self._transport() as (read_stream, write_stream):
                closed = asyncio.Event()
                async with ClientSession(WatchedStream(read_stream, closed), write_stream,
                                         message_handler=self._on_message,
                                         **mcp_client_features.session_callbacks(self)) as session:
                    probe = bool(self.options.get("discover_probe"))
                    self.protocol_version = await mcp_client_era.handshake(session, probe, era_key(self.name, self.config))
                    self._set_tools(await list_all_tools(session))
                    self.session = session
                    self.status, self.error = STATUS_CONNECTED, None
                    connected = True
                    if self.on_connected and not self._stop.is_set():
                        self.on_connected(self)       # a server connecting after CONNECT_TIMEOUT_S gets its tools too
                    self._ready.set()
                    unanswered = await self._watch(session, closed)
                    if not self._stop.is_set():
                        self.error = "the server does not answer" if unanswered else "the server closed the connection"
                        self.status = STATUS_ERROR
                        logger.warning("MCP server %s: %s", self.name, self.error)
        except Exception as exc:  # a faulty MCP server must not stop the engine
            root = innermost_exception(exc)
            if isinstance(root, PermissionError) and str(root) == STATUS_SIGN_IN:
                self.status, self.error = STATUS_SIGN_IN, STATUS_SIGN_IN
            else:
                self.status, self.error = STATUS_ERROR, f"{type(root).__name__}: {root}"
            logger.warning("MCP server %s not available: %s", self.name, self.error)
        finally:
            self.session = None
            if connected:
                if self.on_disconnected:
                    self.on_disconnected(self)    # no dead tool is ever offered
                self.tools = []                   # nor shown as the connector's tools while it is down
            self._ready.set()
        return connected

    async def _watch(self, session, closed: asyncio.Event) -> bool:
        """
        Waits for stop() or the end of the stream; re-reads the tool list at each list_changed notification. A
        2026-07-28 session gets its announcements on a subscriptions/listen stream, an HTTP server is asked every
        http_check_s seconds (mcp_client_era.py). True when the HTTP check found the server gone.
        """
        helpers: list[asyncio.Task] = []
        if mcp_client_era.is_modern(session) and self.options.get("follow_list_changed"):
            helpers.append(asyncio.create_task(
                mcp_client_era.follow_list_changes(session, self._list_changed, self.name)))
        interval = float(self.options.get("http_check_s") or 0)
        check = None
        if self.config.get("url") and interval > 0:
            check = asyncio.create_task(mcp_client_era.watch_http(session, closed, interval, self.name))
            helpers.append(check)
        try:
            await self._follow(session, closed)
        finally:
            for helper in helpers:
                helper.cancel()
            await asyncio.gather(*helpers, return_exceptions=True)
        return bool(check is not None and check.done() and not check.cancelled() and check.exception() is None
                    and check.result())

    async def _follow(self, session, closed: asyncio.Event) -> None:
        """The loop of _watch: stop(), the end of the stream, or a new tool list to read."""
        while not self._stop.is_set() and not closed.is_set():
            await first_of(self._stop, closed, self._list_changed)
            if not self._list_changed.is_set() or self._stop.is_set() or closed.is_set():
                continue
            self._list_changed.clear()
            if not self.options.get("follow_list_changed"):
                continue
            try:
                definitions = await list_all_tools(session)
            except Exception as exc:  # noqa: BLE001 - the old list stays; a dead server ends the session anyway
                logger.warning("MCP server %s: tools/list after list_changed failed: %s", self.name, exc)
                continue
            previous = self.tools
            self._set_tools(definitions)
            if self.on_tools_changed and not self._stop.is_set():
                self.on_tools_changed(self, previous)

    async def _supervise(self) -> None:
        """
        _serve(), and when a server that was connected goes away, _serve() again after 1, 2, 4... s (option
        reconnect): at most reconnect_attempts sessions in a row that end within RECONNECT_STABLE_S. A server that
        never connected keeps its error, as before (a wrong command is not retried).
        """
        failures, ever_connected = 0, False
        while True:
            began = time.monotonic()
            connected = await self._serve()
            ever_connected = ever_connected or bool(connected)
            if self._stop.is_set() or not ever_connected or not self.options.get("reconnect"):
                return
            if self.status == STATUS_SIGN_IN:
                return                                # the owner has to sign in again
            failures = 0 if connected and time.monotonic() - began >= RECONNECT_STABLE_S else failures + 1
            if failures > int(self.options.get("reconnect_attempts") or 0):
                logger.warning("MCP server %s: not started again after %d attempts", self.name, failures - 1)
                return
            delay = min(float(2 ** max(failures - 1, 0)), float(self.options.get("reconnect_max_s") or 60.0))
            self.status = STATUS_STARTING
            self._ready.clear()                       # a call waits for this reconnect, never a second one (review 2026-10-29)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
                return
            except asyncio.TimeoutError:
                logger.info("MCP server %s: starting it again", self.name)

    def _set_tools(self, definitions: list) -> None:
        self.collisions = []
        self.tools = self._build_tools(definitions)
        if self.options.get("pin_tools", True):
            from engine.integrations import mcp_pinning
            mcp_pinning.mark(self.name, self.tools)      # a definition changed since its approval asks again

    def _build_tools(self, definitions: list) -> list[McpTool]:
        """The server's tools with their names (tool_names_for); a remote name listed twice is kept once, logged."""
        names = tool_names_for(self.name, [definition.name for definition in definitions])
        tools: dict[str, McpTool] = {}
        for definition in definitions:
            name = names[definition.name]
            if name in tools:
                self._collision(definition.name, name, f"the server lists {definition.name!r} more than once")
                continue
            tools[name] = McpTool(self, definition, name)
        return list(tools.values())

    def _collision(self, remote: str, name: str, reason: str) -> None:
        logger.warning("MCP server %s: tool %r not registered as %s: %s", self.name, remote, name, reason)
        self.collisions.append(f"{remote}: {reason}")

    async def start(self) -> None:
        from engine.core.temporary_scope import outside
        with outside():                     # the server serves every chat: its session and program never a chat's
            self._task = asyncio.create_task(self._supervise())
        try:
            await asyncio.wait_for(self._ready.wait(), timeout=CONNECT_TIMEOUT_S)
        except asyncio.TimeoutError:
            self.status, self.error = STATUS_ERROR, mark("connection timed out")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=10)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()


class McpBridge:
    def __init__(self, servers_config: dict[str, dict], oauth=None, options: dict | None = None,
                 cache_path: Path | None = None):
        self._config = servers_config or {}
        self.cache_path = cache_path          # the on-demand connectors' remembered tool lists (None: not kept)
        self.oauth = oauth                    # McpOAuthManager (sign-in of remote servers), None in scripts
        self.options = {**DEFAULT_OPTIONS, **(options or {})}       # integrations.mcp_bridge
        self.connections: list[McpServerConnection] = []
        # start / reload / stop never overlap: two concurrent starts would orphan MCP subprocesses
        self._lock = asyncio.Lock()

    async def start(self, registry: "ToolRegistry", permissions: "PermissionManager") -> None:
        async with self._lock:
            if self.connections:          # already started: a new configuration goes through reload()
                return
            await self._start(registry, permissions)

    def _register_tools(self, connection: McpServerConnection, registry: "ToolRegistry",
                        permissions: "PermissionManager") -> None:
        if connection not in self.connections:            # stopped by a reload meanwhile
            return
        policy = "auto" if connection.config.get("permission") == "auto" else "ask"
        registered = []
        for tool in connection.tools:
            owner = registry.get(tool.name)
            if owner is not None and owner is not tool:
                # Never a silent replacement: the tool already holding the name (another connector's, CarlEgid's own)
                # keeps it, this one stays out and the connector's state says why
                holder = f"the server {owner._connection.name}" if isinstance(owner, McpTool) else "a CarlEgid tool"
                connection._collision(tool._remote_name, tool.name, f"the name is already used by {holder}")
                continue
            registry.register(tool)
            permissions.set_policy(tool.name, policy)
            registered.append(tool)
        connection.tools = registered

    @staticmethod
    def _unregister_tools(tools: list[McpTool], registry: "ToolRegistry") -> None:
        for tool in tools:
            if registry.get(tool.name) is tool:       # only its own registrations, never another's tool
                registry.unregister(tool.name)

    def _replace_tools(self, connection: McpServerConnection, previous: list[McpTool], registry: "ToolRegistry",
                       permissions: "PermissionManager") -> None:
        """After list_changed: the connector's previous tools leave the registry, the new list is registered."""
        self._unregister_tools(previous, registry)
        self._register_tools(connection, registry, permissions)

    async def _start(self, registry: "ToolRegistry", permissions: "PermissionManager", running: set | None = None) -> None:
        for name, config in self._config.items():
            if name in (running or ()) or not isinstance(config, dict) or not config.get("enabled", True):
                continue
            if not config.get("command") and not config.get("url"):
                logger.warning("MCP server %s: 'command' or 'url' is missing", name)
                continue
            # start: on_demand (I217 M4 c, mcp_on_demand.py): offered from the remembered list, run only while used
            kind, extra = McpServerConnection, {}
            if on_demand(config):
                kind, extra = connection_class(), {"cache": ToolListCache(self.cache_path)}
            connection = kind(
                name, config, on_connected=lambda conn: self._register_tools(conn, registry, permissions),
                oauth=self.oauth, options=self.options,
                on_disconnected=lambda conn: None if getattr(conn, "_stopping_idle", False)
                else self._unregister_tools(conn.tools, registry),
                on_tools_changed=lambda conn, previous: self._replace_tools(conn, previous, registry, permissions),
                **extra)
            self.connections.append(connection)
            await connection.start()
            logger.info("MCP server %s: %s, %d tools", name, connection.status, len(connection.tools))

    async def stop(self) -> None:
        async with self._lock:
            await self._stop_all()

    async def _stop_all(self) -> None:
        stopping, self.connections = self.connections, []
        for connection in stopping:
            await connection.stop()

    async def reload(self, servers_config: dict[str, dict], registry: "ToolRegistry", permissions: "PermissionManager") -> None:
        """Applies a new configuration: stops every connector, removes its tools, starts the new set."""
        async with self._lock:
            stopping, self.connections = self.connections, []
            for connection in stopping:
                self._unregister_tools(connection.tools, registry)
            for connection in stopping:
                await connection.stop()
            self._config = servers_config or {}
            await self._start(registry, permissions)

    async def sync(self, servers_config: dict[str, dict], registry: "ToolRegistry", permissions: "PermissionManager") -> None:
        """A new configuration touching only the connectors added, removed or changed (the others keep running)."""
        async with self._lock:
            new = servers_config or {}
            kept = [c for c in self.connections if new.get(c.name) == c.config]
            stopping, self.connections = [c for c in self.connections if c not in kept], kept
            for connection in stopping:
                self._unregister_tools(connection.tools, registry)
                await connection.stop()
            self._config = new
            await self._start(registry, permissions, running={c.name for c in kept})

    def describe(self) -> list[dict]:
        return [{"name": c.name, "status": c.status, "error": c.error, "collisions": list(c.collisions),
                 "log": list(getattr(c, "server_log", ())),          # its last notifications/message lines
                 "tools": [{"name": t.name, "title": t.remote.title, "description": t.remote.description}
                           for t in c.tools]}
                for c in self.connections]


# --------------------------------------------------------------------------- #
# Diagnostics ("Diagnose" button of a connector in Settings)
# --------------------------------------------------------------------------- #

def _last_lines(handle, count: int = STDERR_LINES) -> list[str]:
    try:
        handle.flush()
        handle.seek(0)
        return [line.rstrip() for line in handle.read().splitlines() if line.strip()][-count:]
    except (OSError, ValueError):
        return []


async def diagnose_server(name: str, config: dict, timeout: float = DIAGNOSE_TIMEOUT_S, oauth=None,
                          options: dict | None = None) -> dict:
    """
    Starts a TEST instance of a server (the running connection is not touched) and reports each step:
    start (process / HTTP connection), handshake (server/discover or initialize, as the connection opens it
    (options = integrations.mcp_bridge): server name, version, protocol), tool list,
    each with its time in ms, plus the last lines written on stderr and the error that stopped it.
    """
    from mcp import ClientSession

    options = {**DEFAULT_OPTIONS, **(options or {})}
    steps: list[dict] = []
    tools: list[str] = []
    server: dict = {}
    error = None
    started = time.monotonic()
    clock = started
    transport = "http" if config.get("url") else "stdio"

    def step(label: str, ok: bool, detail: str = "") -> None:
        nonlocal clock
        now = time.monotonic()
        steps.append({"step": label, "ok": ok, "ms": int((now - clock) * 1000), "detail": detail})
        clock = now

    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errlog:
        stage = "start"
        try:
            if not config.get("command") and not config.get("url"):
                raise ValueError("'command' or 'url' is missing")
            async with asyncio.timeout(timeout):
                async with open_transport(config, errlog=errlog, oauth=oauth, name=name) as (read_stream, write_stream):
                    step("start", True, config.get("url") or str(config.get("command")))
                    stage = "handshake"
                    async with ClientSession(read_stream, write_stream) as session:
                        protocol = await mcp_client_era.handshake(session, bool(options.get("discover_probe")),
                                                                  era_key(name, config))
                        info = session.server_info
                        server = {"name": field(info, "name", default=""), "version": field(info, "version", default=""),
                                  "protocol": protocol}
                        label = " ".join(part for part in (server["name"], server["version"]) if part)
                        step("handshake", True, f"{label} (protocol {server['protocol']})".strip())
                        stage = "tools"
                        listing = await session.list_tools()
                        tools = [definition.name for definition in listing.tools]
                        step("tools", True, f"{len(tools)} tools")
        except BaseException as exc:          # TimeoutError, ExceptionGroups of anyio, a server that exits...
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            if isinstance(exc, asyncio.CancelledError) and not isinstance(exc, TimeoutError):
                raise
            root = innermost_exception(exc)
            if isinstance(root, (TimeoutError, asyncio.TimeoutError)):
                error = f"no answer within {int(timeout)} s"
            else:
                error = f"{type(root).__name__}: {root}"
            step(stage, False, error)
        stderr = _last_lines(errlog)
    return {"name": name, "ok": error is None, "transport": transport, "steps": steps, "server": server,
            "tools": tools, "stderr": stderr, "error": error, "total_ms": int((time.monotonic() - started) * 1000),
            "env_file": bool(config.get("env_file"))}
