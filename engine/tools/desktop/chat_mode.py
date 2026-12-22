"""
The mode picker next to the chat's Desktop chip (DESK chat): the mode of that chat's desktop sessions, picked by the
local owner only (PUT /api/system/desktop-agent/mode); the model never sets it (chat_desktop.py only reads it).
Imported on use only (the chip's routes, the desktop tools with desktop_agent.enabled on), never at start-up.

  chat_mode()       guide until the owner picks another one (kept across restarts: chat_store.py)
  set_mode()        Direct only where it is offered (desktop_agent.direct_control, a desktop that tells the owner's
                    input from the agent's, and a platform that confirms the keyboard and the pointer:
                    modes.direct_refusal), In background only where the platform confirms the accessibility
                    (modes.background_refusal); a running session of another mode ends at once (a
                    session never changes its own mode), a session released at a turn's end is never resumed: the
                    chat's next desktop step opens a new one in the new mode (its per-app grants asked again)
  chat_state()      the chip's state (session.chat_state) with the mode, why Diretta or In background is greyed out,
                    and this desktop's capability matrix (DESK-15: platforms/)
"""

from __future__ import annotations

from engine.tools.desktop import chat_store
from engine.tools.desktop import modes as desktop_modes
from engine.tools.desktop import session as desk


def chat_mode(chat_id: str) -> str:
    return chat_store.mode(chat_id)


def direct_refusal(section, env: dict | None = None, xinput2=None) -> tuple[str, str]:
    """("", "") when a direct-control session may open here, else (code, why): "off" = desktop_agent.direct_control
    is off; "takeover" = this desktop cannot tell the owner's own input from the agent's (Wayland, no XInput2);
    "platform" = this desktop's platform does not confirm the keyboard and the pointer (DESK-15)."""
    why = desktop_modes.direct_refusal(section, env, xinput2)
    if not why:
        return "", ""
    if not getattr(section, "direct_control", False):
        return "off", why
    return ("takeover" if desktop_modes.takeover_detectable(env, xinput2)[0] is False else "platform"), why


def background_refusal(env: dict | None = None) -> tuple[str, str]:
    """("", "") when a background session may open here, else ("platform", why): this desktop's platform does not
    confirm the accessible input and the accessibility tree (DESK-15)."""
    why = desktop_modes.background_refusal(env)
    return ("platform", why) if why else ("", "")


def set_mode(chat_id: str, mode: str, section, *, env: dict | None = None, xinput2=None) -> dict:
    """The owner's pick. SessionRefused: an unknown mode, or Direct / In background where it is not offered (the mode
    is unchanged)."""
    if mode not in desktop_modes.MODES:
        raise desk.SessionRefused(f"unknown desktop mode {mode!r}")
    if mode == desktop_modes.DIRECT:
        code, why = direct_refusal(section, env, xinput2)
        if code:
            raise desk.SessionRefused(why)
    if mode == desktop_modes.BACKGROUND:
        code, why = background_refusal(env)
        if code:
            raise desk.SessionRefused(why)
    previous = chat_mode(chat_id)
    chat_store.set_mode(chat_id, mode)
    if previous != mode:
        desk.forget_resume(chat_id)
    running = desk._SESSIONS.get(chat_id)
    if running is not None and running.state == desk.ACTIVE and running.scope.mode != mode:
        running.journal.write("mode_changed", previous=previous, mode=mode)
        running.cancel(f"the owner changed the mode to {mode}")
    return chat_state(chat_id, section, env=env, xinput2=xinput2)


def platform_view(env: dict | None = None) -> dict:
    """This desktop's capability matrix for the chip (DESK-15): the platform, each capability's state, the modes
    offered. The words are the interface's (translated there); the details stay in the doctor."""
    from engine.tools.desktop.platforms import choose

    matrix = choose.current(env)
    return {"id": matrix.platform, "label": matrix.label, "offered": list(matrix.offered()),
            "capabilities": [{"id": item.id, "state": item.state} for item in matrix.capabilities]}


def chat_state(chat_id: str, section, *, env: dict | None = None, xinput2=None) -> dict:
    code, why = direct_refusal(section, env, xinput2)
    background, background_why = background_refusal(env)
    return {**desk.chat_state(chat_id), "mode": chat_mode(chat_id), "direct": code, "direct_why": why,
            "background": background, "background_why": background_why, "platform": platform_view(env)}


def forget_all() -> None:
    chat_store.forget_all()
