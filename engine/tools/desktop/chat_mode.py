"""
The mode picker next to the chat's Desktop chip (DESK chat): the mode of that chat's desktop sessions, picked by the
local owner only (PUT /api/system/desktop-agent/mode); the model never sets it (chat_desktop.py only reads it).
Imported on use only (the chip's routes, the desktop tools with desktop_agent.enabled on), never at start-up.

  chat_mode()       guide until the owner picks another one (in memory: guide again after a restart)
  set_mode()        Direct only where it is offered (desktop_agent.direct_control, and a desktop that tells the owner's
                    input from the agent's: modes.direct_refusal); a running session of another mode ends at once (a
                    session never changes its own mode): the chat's next desktop step opens one in the new mode
  chat_state()      the chip's state (session.chat_state) with the mode and why Diretta is greyed out
"""

from __future__ import annotations

import threading

from engine.tools.desktop import modes as desktop_modes
from engine.tools.desktop import session as desk

_CHAT_MODES: dict[str, str] = {}                    # chat id -> the mode the owner picked (guide when absent)
_LOCK = threading.Lock()


def chat_mode(chat_id: str) -> str:
    return _CHAT_MODES.get(chat_id, desktop_modes.GUIDE)


def direct_refusal(section, env: dict | None = None, xinput2=None) -> tuple[str, str]:
    """("", "") when a direct-control session may open here, else (code, why): "off" = desktop_agent.direct_control
    is off; "takeover" = this desktop cannot tell the owner's own input from the agent's (Wayland, no XInput2)."""
    why = desktop_modes.direct_refusal(section, env, xinput2)
    if not why:
        return "", ""
    return ("off" if not getattr(section, "direct_control", False) else "takeover"), why


def set_mode(chat_id: str, mode: str, section, *, env: dict | None = None, xinput2=None) -> dict:
    """The owner's pick. SessionRefused: an unknown mode, or Direct where it is not offered (the mode is unchanged)."""
    if mode not in desktop_modes.MODES:
        raise desk.SessionRefused(f"unknown desktop mode {mode!r}")
    if mode == desktop_modes.DIRECT:
        code, why = direct_refusal(section, env, xinput2)
        if code:
            raise desk.SessionRefused(why)
    with _LOCK:
        previous = _CHAT_MODES.get(chat_id, desktop_modes.GUIDE)
        _CHAT_MODES[chat_id] = mode
    running = desk._SESSIONS.get(chat_id)
    if running is not None and running.state == desk.ACTIVE and running.scope.mode != mode:
        running.journal.write("mode_changed", previous=previous, mode=mode)
        running.cancel(f"the owner changed the mode to {mode}")
    return chat_state(chat_id, section, env=env, xinput2=xinput2)


def chat_state(chat_id: str, section, *, env: dict | None = None, xinput2=None) -> dict:
    code, why = direct_refusal(section, env, xinput2)
    return {**desk.chat_state(chat_id), "mode": chat_mode(chat_id), "direct": code, "direct_why": why}


def forget_all() -> None:
    with _LOCK:
        _CHAT_MODES.clear()
