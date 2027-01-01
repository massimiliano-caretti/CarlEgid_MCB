"""
The protocol eras on the bridge's side (CarlEgid as an MCP client, engine/integrations/mcp_bridge.py), checked against
modelcontextprotocol.io/specification/2026-07-28/ (basic/versioning, basic/transports/stdio, server/discover,
server/tools, basic/patterns) on 2026-10-15. Settings integrations.mcp_bridge:

  discover_probe  the connection opens with the SDK's era probe (mcp.client._probe.negotiate_auto, the policy of its
                  own Client in mode "auto"): server/discover first, then initialize on any error that is not a
                  recognized modern one, or on no answer within the SDK's probe timeout (10 s). "A client that
                  supports both modern (per-request-metadata) MCP versions and a legacy version that requires an
                  initialize handshake SHOULD probe with server/discover before sending any other request" and "The
                  server returns any other error, or does not respond within a reasonable timeout: the server is
                  legacy. Fall back to the initialize handshake" (basic/transports/stdio "Backward Compatibility");
                  -32022 naming a version both sides speak is a modern server, never a fallback. A server that speaks
                  only 2026-07-28 is reachable this way. Off: initialize only, as before (such a server then fails
                  to connect: "Legacy | Modern: Fails", basic/versioning).
  follow_list_changed  at 2026-07-28 the server announces a new tool list only on a subscriptions/listen stream
                  ("servers that declared the listChanged capability SHOULD send a notification to clients that have
                  opened a subscriptions/listen stream with toolsListChanged: true", server/tools): one is opened
                  when the server's capabilities declare tools.listChanged. The handshake revisions keep the session
                  notification (mcp_bridge.McpServerConnection._on_message).
  http_check_s    a connected Streamable HTTP server is asked every this many seconds whether it still answers:
                  server/discover at 2026-07-28 (clients "MAY call it", server/discover; ping is not a 2026-07-28
                  request), ping for the handshake revisions. Over stdio the end of the stream says that the process
                  died; over HTTP nothing does until a request fails (the SDK's transport only fails the next POST),
                  so a dead server kept its tools offered (an open 2026-07-28 subscriptions/listen stream is the exception:
                  the transport fails to reopen it and that ends the session, measured with SDK 2.3.0; the check
                  covers the handshake sessions and a modern one without that stream). No answer within HTTP_CHECK_TIMEOUT_S, a refused
                  connection or an HTTP error ends the session: the tools are removed at once and `reconnect` starts it
                  again. A JSON-RPC error the server sends (it answered) is not a failure. 0 = never asked.
  era memory     (I219-15, the external report of 2026-10-25: a legacy server waits the probe's ~10 s at EVERY
                  connection) the era a server answered in is remembered per server (name + url / command) for
                  ERA_DAYS in <data>/mcp/eras.json: a remembered legacy server opens with initialize at once; a failed
                  connection forgets it (the next one probes again), and the memory expires, so an upgraded server
                  is found. Modern servers are remembered too (they probe as before: their probe is one round trip).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path

logger = logging.getLogger(__name__)

HTTP_CHECK_TIMEOUT_S = 15.0
ERA_DAYS = 7.0
LEGACY, MODERN = "legacy", "modern"


def _eras_file() -> Path | None:
    try:
        from engine.core.settings import get_settings
        return Path(get_settings().paths.data_dir) / "mcp" / "eras.json"
    except Exception:                                # no settings (a script): nothing remembered
        return None


def _eras() -> dict:
    path = _eras_file()
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path and path.is_file() else {}
    except (OSError, ValueError):
        return {}


def remembered(key: str) -> str:
    """The era the server answered in within ERA_DAYS ("" = unknown)."""
    entry = _eras().get(key) or {} if key else {}
    return str(entry.get("era") or "") if time.time() - float(entry.get("at") or 0) < ERA_DAYS * 86400 else ""


def remember(key: str, era: str) -> None:
    """Records (era) or forgets ("") the server's era; never raises."""
    path = _eras_file()
    if not key or path is None:
        return
    eras = _eras()
    if era:
        eras[key] = {"era": era, "at": time.time()}
    else:
        eras.pop(key, None)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(eras, indent=1, sort_keys=True), encoding="utf-8")
    except OSError as exc:
        logger.debug("MCP eras not saved: %s", exc)
# JSON-RPC errors that are an answer of the server (it is alive, it only refuses the method or its params)
ANSWERED_CODES = frozenset({-32601, -32602})


async def handshake(session, probe: bool, key: str = "") -> str:
    """Opens the session in the server's era (module docstring); returns the protocol version in use. key: the
    server's identity for the era memory ("" = none)."""
    if probe and key and remembered(key) == LEGACY:
        probe = False                                # it answered only the handshake before: no 10 s probe
    try:
        version = await _handshake(session, probe)
    except BaseException:
        remember(key, "")                            # a failure: probe again next time
        raise
    remember(key, MODERN if is_modern(session) else LEGACY)
    return version


async def _handshake(session, probe: bool) -> str:
    if probe:
        try:
            from mcp.client._probe import negotiate_auto
        except ImportError:                          # an SDK without the 2026-07-28 revision: the handshake only
            negotiate_auto = None
        if negotiate_auto is not None:
            await negotiate_auto(session)
            return str(getattr(session, "protocol_version", "") or "")
    result = await session.initialize()
    return str(getattr(session, "protocol_version", None) or getattr(result, "protocol_version", "") or "")


def is_modern(session) -> bool:
    """True when the session speaks 2026-07-28 (it adopted a server/discover result)."""
    return getattr(session, "discover_result", None) is not None


async def follow_list_changes(session, changed: asyncio.Event, name: str) -> None:
    """2026-07-28: a subscriptions/listen stream for tools/list_changed; each announcement sets `changed`."""
    tools = getattr(getattr(session, "server_capabilities", None), "tools", None)
    if not getattr(tools, "list_changed", False):
        return
    from mcp.client.subscriptions import ToolsListChanged, listen
    try:
        async with listen(session, tools_list_changed=True) as subscription:
            async for event in subscription:
                if isinstance(event, ToolsListChanged):
                    changed.set()
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - the tool list stays as read; a dead server ends the session anyway
        logger.info("MCP server %s: no tool list announcements (%s)", name, exc)


async def answers(session) -> bool:
    """One liveness question (module docstring, http_check_s): True when the server answered."""
    from mcp.shared.exceptions import MCPError
    try:
        if is_modern(session):
            await asyncio.wait_for(session.send_discover(session.protocol_version), HTTP_CHECK_TIMEOUT_S)
        else:
            await asyncio.wait_for(session.send_ping(), HTTP_CHECK_TIMEOUT_S)
        return True
    except asyncio.CancelledError:
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise                                    # our own cancellation (the session is ending)
        return False                                 # the transport's task group failed: the server is gone
    except MCPError as exc:
        return exc.code in ANSWERED_CODES
    except Exception:  # noqa: BLE001 - timeout, connection refused, a broken transport
        return False


async def watch_http(session, closed: asyncio.Event, interval: float, name: str) -> bool:
    """Asks the server every `interval` seconds; sets `closed` and returns True when it no longer answers."""
    while not closed.is_set():
        try:
            await asyncio.wait_for(closed.wait(), timeout=interval)
            return False
        except asyncio.TimeoutError:
            pass
        if not await answers(session):
            logger.warning("MCP server %s: the server does not answer, its tools are removed", name)
            closed.set()
            return True
    return False
