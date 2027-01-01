"""
Which path the desktop tools' input takes while the desktop agent is on (docs/DESKD.md): carlegid-deskd, the Rust
helper, when a desktop session (DESK-02, session.py) is active on this X display and the helper is built here;
otherwise today's path, unchanged (xdotool / ydotool / pyautogui, backends.py).

  start_for(session)   spawns the helper for a session (its release hook ends it with the session: no helper
                       outlives the session that needed it); False = not here (not built, no X display, the spawn
                       failed: the reason is kept in why_not) and the session keeps today's path
  dispatch()           backends.py's hook: None = today's path; else the (code, output) the tool returns. A turn
                       stopped during the call sends STOP to the helper (inputs released before the call ends).
                       Once a session uses the helper it never silently falls back to another path: a takeover by
                       the owner pauses it (no automatic resume), a helper that hung or died ends with an error

Imported only by backends.py's hook, and only after session.py (the desktop agent's) is already loaded.
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
from dataclasses import dataclass, field

from engine.tools.desktop import deskd_proto as proto

SESSION_MODULE = "engine.tools.desktop.session"
MESSAGES = {
    proto.STALE_EPOCH: "stopped: a stop came before this action was sent, nothing was done",
    proto.STOPPED: "stopped during the action: every key and button was released",
    proto.PAUSED: "the owner took over the desktop: direct control is paused until he resumes it",
    proto.DRIFT: "the pointer was not where it was put (someone moved it): nothing was clicked",
    proto.STALE_OBSERVATION: "the screen layout changed since the observation: nothing was done",
}


TIMEOUT_POSITION = {"click": 4, "type_text": 1, "press_keys": 1}     # backends.py's signatures


@dataclass
class Handle:
    client: object                                   # deskd_client.DeskdClient
    session_id: str
    stops: list = field(default_factory=list)        # StopAck of every stop sent by a cancelled call


_HANDLES: dict[str, Handle] = {}
_REFUSED: dict[str, str] = {}                        # session id -> why the helper is not used for it
_LOCK = threading.Lock()


def _session_here():
    """The active desktop session on this display (one per desktop: DESK-02), or None."""
    module = sys.modules.get(SESSION_MODULE)
    if module is None:
        return None
    desktop = module.desktop_identity()
    for session in list(getattr(module, "_SESSIONS", {}).values()):
        if session.desktop == desktop and session.alive():
            return session
    return None


def session_here():
    """The active desktop session on this display, or None (take_screenshot's helper path asks)."""
    return _session_here()


def why_not(session_id: str) -> str:
    return _REFUSED.get(session_id, "")


async def start_for(session) -> bool:
    """The helper for this session, started once; False (with the reason in why_not) = today's path."""
    if session.id in _HANDLES:
        return True
    if session.id in _REFUSED:
        return False
    from engine.tools.desktop import deskd_client

    binary = deskd_client.binary_path()
    reason = ""
    if binary is None:
        reason = f"the desktop helper is not built here (python scripts/install/build_deskd.py): {deskd_client.default_path()}"
    elif not os.environ.get("DISPLAY"):
        reason = "no X display: the desktop helper drives X11 / XWayland only"
    if reason:
        _REFUSED[session.id] = reason
        return False
    try:
        client = await asyncio.to_thread(deskd_client.DeskdClient.start, binary)
    except (deskd_client.DeskdError, OSError) as exc:
        _REFUSED[session.id] = f"the desktop helper did not start: {exc}"
        return False
    handle = Handle(client, session.id)
    with _LOCK:
        _HANDLES[session.id] = handle
    session.release_hooks.append(lambda: _end(session.id))
    return True


def _end(session_id: str) -> None:
    """The session's release hook: inputs released NOW (synchronously), the helper closed in the background."""
    with _LOCK:
        handle = _HANDLES.pop(session_id, None)
    _REFUSED.pop(session_id, None)
    if handle is None:
        return
    handle.client.stop()
    threading.Thread(target=handle.client.close, name="deskd-close", daemon=True).start()


def handle_for(session_id: str) -> Handle | None:
    return _HANDLES.get(session_id)


async def dispatch(operation: str, args: tuple, kwargs: dict) -> tuple[int, str] | None:
    session = _session_here()
    if session is None or not await start_for(session):
        return None
    handle = _HANDLES.get(session.id)
    if handle is None:
        return None
    client = handle.client
    if client.dead:
        return 1, f"the desktop helper stopped ({client.dead}): direct control ended for this session"
    epoch = client.epoch                              # decided now: a stop after this point refuses it
    call = _call(client, operation, args, kwargs, epoch)
    position = TIMEOUT_POSITION[operation]
    timeout_s = float(kwargs.get("timeout_s", args[position] if len(args) > position else 15.0))
    try:
        reply = await asyncio.wait_for(call, timeout=timeout_s)
    except asyncio.TimeoutError:
        handle.stops.append(client.stop())
        return 124, f"the desktop action did not finish within {timeout_s:.0f}s: stopped, inputs released"
    except asyncio.CancelledError:
        handle.stops.append(client.stop())            # the turn stopped: release before the call ends
        raise
    except Exception as exc:                          # the helper vanished mid-call (DeskdError, OSError)
        return 1, f"the desktop helper failed: {exc}"
    if reply.ok:
        return 0, ""
    return 1, MESSAGES.get(reply.status, f"the desktop action failed ({reply.describe()})")


def _call(client, operation: str, args: tuple, kwargs: dict, epoch: int):
    if operation == "click":
        x, y, button, double = args[:4]
        return client.click(int(x), int(y), button=int(button or 1), count=2 if double else 1, epoch=epoch)
    if operation == "type_text":
        return client.type_text(str(args[0]), epoch=epoch)
    if operation == "press_keys":
        return client.keys(str(args[0]), epoch=epoch)
    raise ValueError(f"no helper route for {operation}")
