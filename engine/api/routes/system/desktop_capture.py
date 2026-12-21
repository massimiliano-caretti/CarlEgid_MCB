"""
The desktop app capture on this computer, owner only (engine/tools/desktop/app_capture.py, A63-17): Settings shows it
next to the camera and screen settings. And the chat's Desktop chip (desktop_agent.enabled, DESK-02).

  GET /api/system/desktop-capture        the switches (agent.desktop_app_capture, agent.desktop_background_input) and,
                                         for the window picture, the app's text and the background input: available /
                                         unavailable / not_verified with why. Read only: probing changes nothing
  GET /api/system/desktop-agent/chat     ?conversation_id=: the chat's Desktop chip (on / off), its mode and its running
                                         session. The chip and the mode are kept across restarts (chat_store.py:
                                         data/desktop_chats.json); after a restart no session runs
  PUT /api/system/desktop-agent/chat     {conversation_id, on}: on = the chat may open a desktop session (every action
                                         still through engine/tools/desktop/gate.py); off = its session stops at once
                                         (inputs released) and no new one starts. The local owner only (this computer);
                                         404 while desktop_agent.enabled is off. engine/tools/desktop/session.py is
                                         imported here, on use: never at start-up (chat_mode.py with it)
  PUT /api/system/desktop-agent/mode     {conversation_id, mode}: the mode picker next to the chip (guide | simulation |
                                         background | direct), the local owner only; the model never sets it. Direct
                                         where it is not offered: 409 with why. A running session of another mode
                                         ends at once; the chat's next desktop step opens one in the new mode
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import DesktopAgentChat, DesktopCaptureState
from engine.api.dependencies import get_services, owned_conversation, require_owner
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage, SettingsView
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(require_owner)])


class DesktopChatBody(BaseModel):
    conversation_id: str
    on: bool


class DesktopModeBody(BaseModel):
    conversation_id: str
    mode: str


@router.get("/desktop-capture", **typed(DesktopCaptureState))
async def desktop_capture_state(services: SettingsView = Depends(get_services)):
    from engine.tools.desktop.app_capture import capability

    return await capability(services.settings)


# --------------------------------------------------------------------------- #
# The chat's Desktop chip (DESK-02)
# --------------------------------------------------------------------------- #

def _desktop_chat(services: ConversationStorage, access: Access, conversation_id: str) -> str:
    if not getattr(getattr(services.settings, "desktop_agent", None), "enabled", False):
        raise HTTPException(status_code=404, detail=msg("The desktop agent is off (desktop_agent.enabled)."))
    if not access.local:
        raise HTTPException(status_code=403, detail=msg("The desktop agent is controlled from this computer only."))
    chat = owned_conversation(services, conversation_id, access.user_id)["id"]
    from engine.tools.desktop import chat_store

    chat_store.bind(services.settings)                   # the chips and modes saved across restarts
    return chat


@router.get("/desktop-agent/chat", **typed(DesktopAgentChat))
async def desktop_agent_chat(conversation_id: str, access: Access = Depends(require_owner),
                             services: ConversationStorage = Depends(get_services)):
    chat = _desktop_chat(services, access, conversation_id)
    from engine.tools.desktop import chat_mode

    return chat_mode.chat_state(chat, services.settings.desktop_agent)


@router.put("/desktop-agent/chat", **typed(DesktopAgentChat))
async def set_desktop_agent_chat(body: DesktopChatBody, access: Access = Depends(require_owner),
                                 services: ConversationStorage = Depends(get_services)):
    chat = _desktop_chat(services, access, body.conversation_id)
    from engine.tools.desktop import chat_mode, session

    session.set_chat(chat, body.on)
    return chat_mode.chat_state(chat, services.settings.desktop_agent)


@router.put("/desktop-agent/mode", **typed(DesktopAgentChat))
async def set_desktop_agent_mode(body: DesktopModeBody, access: Access = Depends(require_owner),
                                 services: ConversationStorage = Depends(get_services)):
    chat = _desktop_chat(services, access, body.conversation_id)
    from engine.tools.desktop import chat_mode, modes, session

    if body.mode not in modes.MODES:
        raise HTTPException(status_code=422, detail=msg("Unknown desktop mode."))
    try:
        return chat_mode.set_mode(chat, body.mode, services.settings.desktop_agent)
    except session.SessionRefused:
        raise HTTPException(status_code=409, detail=msg("Direct control is not available on this desktop.")) from None
