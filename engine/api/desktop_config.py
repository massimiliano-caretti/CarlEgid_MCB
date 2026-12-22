"""
The Desktop mode's fields of GET /api/config (engine/api/routes/system/system.py), for the local owner only: what the
interface shows next to the chat's Desktop chip. Reading the settings only, nothing of engine/tools/desktop imported.

  desktop_agent     the chip in the chat's top bar (desktop_agent.enabled, DESK-02)
  desktop_voice     the voice next to the chip (desktop_agent.voice, DESK-10): {continuous, reply}, None while off
  desktop_clients   Settings > Desktop clients (desktop_agent.client_interface inside enabled, DESK-14)
  desktop_overlay   the overlay on the screen: bar, pointer, ink, state (desktop_agent.overlay, DESK-05)
"""

from __future__ import annotations

from typing import Any


def _on(settings: Any, switch: str) -> bool:
    section = getattr(settings, "desktop_agent", None)
    return getattr(section, "enabled", False) is True and getattr(section, switch, False) is True


def desktop_flags(settings: Any, owner_here: bool) -> dict[str, Any]:
    """The fields; all off (False / None) unless the local owner asks."""
    voice = None
    if owner_here and _on(settings, "voice"):
        section = settings.desktop_agent
        voice = {"continuous": section.voice_continuous is True, "reply": section.voice_reply is not False}
    return {"desktop_agent": owner_here and _on(settings, "enabled"), "desktop_voice": voice,
            "desktop_clients": owner_here and _on(settings, "client_interface"),
            "desktop_overlay": owner_here and _on(settings, "overlay")}
