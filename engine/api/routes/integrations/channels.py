"""
Routes of the remote chat channels (Settings > Integrations and the chat header), owner only.

  GET    /api/channels                              every channel: availability, configuration, pairing, errors
  PUT    /api/channels/{name}/config                credentials (stored protected, never in settings.yaml) and options
  DELETE /api/channels/{name}/config                unpair and forget the credentials / options
  POST   /api/channels/{name}/pair                  one-time pairing code to send from the owner's account
  DELETE /api/channels/{name}/pair                  unpair (the channel stops answering)
  PUT    /api/channels/{name}/active                remote control on / off (the R button): pause / resume, pairing kept
  PUT    /api/channels/{name}/follow                live replica of the PC chat on / off (the channel follows the PC)
  PUT    /api/channels/{name}/binding               which chat the channel continues; mirroring of PC answers
  GET    /api/channels/conversation/{id}            channels bound to a chat and the paired ones (chat header)
  GET    /api/channels/phone/{id}                   the chat on the phone: offered, bound (continue_on_phone)
  PUT    /api/channels/phone/{id}                   "Continue on the phone": bound, its running turn streamed there
  DELETE /api/channels/phone/{id}                   "Back to the PC only": the bind ends

The channels only make outgoing connections (engine/integrations/channels/).
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.dependencies import (
    get_access, get_chat_runner, get_services, owned_conversation, recent_sign_in, require_owner,
)
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.integrations.channels.base import ChannelAdapter
from engine.integrations.channels.manager import ChannelManager
from engine.api.contracts.automations import ChatChannels, PairingCode, PhoneHandoff
from engine.api.contracts.system import Channel, Channels
from engine.api.contracts import typed
from engine.core.service_views import ChannelBridges, ConversationStorage

router = APIRouter(prefix="/api/channels", tags=["channels"])


class ConfigBody(BaseModel):
    secret: str | None = None
    options: dict[str, Any] = Field(default_factory=dict)


class ActiveBody(BaseModel):
    on: bool


class BindingBody(BaseModel):
    conversation_id: str | None = None
    mirror: bool | None = None


def manager_for(services: ChannelBridges, runner=None) -> ChannelManager:
    manager = getattr(services, "channels", None)
    if manager is None:
        manager = ChannelManager(services, runner)
        telegram = getattr(services, "telegram", None)
        if telegram is not None:
            manager.replace(telegram)                 # the bridge the Telegram routes already use
        services.channels = manager
        services.telegram = manager.get("telegram")
    return manager


def _manager(services: ChannelBridges = Depends(get_services), runner=Depends(get_chat_runner)) -> ChannelManager:
    return manager_for(services, runner)


def _adapter(manager: ChannelManager, name: str) -> ChannelAdapter:
    adapter = manager.get(name)
    if adapter is None:
        raise HTTPException(status_code=404, detail=msg("Unknown channel: {name}", name=name))
    return adapter


@router.get("", **typed(Channels))
async def channels(_: Access = Depends(require_owner), manager: ChannelManager = Depends(_manager)):
    return {"channels": manager.statuses()}


@router.put("/{name}/config", dependencies=[Depends(recent_sign_in)], **typed(Channel))
async def configure(name: str, body: ConfigBody, _: Access = Depends(require_owner), manager: ChannelManager = Depends(_manager)):
    adapter = _adapter(manager, name)
    try:
        return await adapter.configure(body.secret, body.options)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.delete("/{name}/config", dependencies=[Depends(recent_sign_in)], **typed(Channel))
async def forget(name: str, _: Access = Depends(require_owner), manager: ChannelManager = Depends(_manager)):
    adapter = _adapter(manager, name)
    await adapter.forget()
    return adapter.status()


@router.post("/{name}/pair", **typed(PairingCode))
async def pair(name: str, access: Access = Depends(require_owner), manager: ChannelManager = Depends(_manager)):
    adapter = _adapter(manager, name)
    try:
        code = await adapter.begin_pairing(access.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return {**adapter.status(), "code": code}


@router.delete("/{name}/pair", **typed(Channel))
async def unpair(name: str, _: Access = Depends(require_owner), manager: ChannelManager = Depends(_manager)):
    adapter = _adapter(manager, name)
    await adapter.unpair()
    return adapter.status()


@router.put("/{name}/active", **typed(Channel))
async def set_active(name: str, body: ActiveBody, _: Access = Depends(require_owner),
                     manager: ChannelManager = Depends(_manager)):
    adapter = _adapter(manager, name)
    try:
        return await adapter.set_active(body.on)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.put("/{name}/follow", **typed(Channel))
async def set_follow(name: str, body: ActiveBody, _: Access = Depends(require_owner),
                     manager: ChannelManager = Depends(_manager)):
    return _adapter(manager, name).set_follow(body.on)


@router.put("/{name}/binding", **typed(Channel))
async def bind(name: str, body: BindingBody, access: Access = Depends(require_owner),
               manager: ChannelManager = Depends(_manager), services: ConversationStorage = Depends(get_services)):
    adapter = _adapter(manager, name)
    if not adapter.load_state().paired:
        raise HTTPException(status_code=400, detail=msg("Pair the {channel} channel first", channel=adapter.label))
    if body.conversation_id is not None:
        owned_conversation(services, body.conversation_id, access.user_id)
    try:
        return adapter.bind_conversation(body.conversation_id, body.mirror)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.get("/conversation/{conversation_id}", **typed(ChatChannels))
async def conversation_channels(conversation_id: str, access: Access = Depends(get_access),
                                manager: ChannelManager = Depends(_manager), services: ConversationStorage = Depends(get_services)):
    if not access.owner:
        return {"bound": [], "paired": []}            # the channels belong to the owner
    owned_conversation(services, conversation_id, access.user_id)
    return {"bound": manager.bindings(conversation_id), "paired": manager.paired()}


# --------------------------------------------------------------------------- #
# The same chat on the phone (integrations.telegram.continue_on_phone, engine/integrations/channels/telegram_phone.py)
# --------------------------------------------------------------------------- #

def _phone(manager: ChannelManager) -> Any:
    adapter = manager.get("telegram")
    phone = getattr(adapter, "phone", None)
    if phone is None or not phone.enabled:
        raise HTTPException(status_code=404, detail=msg("Continuing a chat on the phone is turned off "
                                                        "(integrations.telegram.continue_on_phone)"))
    return phone


@router.get("/phone/{conversation_id}", **typed(PhoneHandoff))
async def phone_status(conversation_id: str, access: Access = Depends(require_owner),
                       manager: ChannelManager = Depends(_manager), services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    return _phone(manager).status(conversation_id, access.user_id)


@router.put("/phone/{conversation_id}", **typed(PhoneHandoff))
async def phone_bind(conversation_id: str, access: Access = Depends(require_owner),
                     manager: ChannelManager = Depends(_manager), services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    try:
        return await _phone(manager).bind(conversation_id, access.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.delete("/phone/{conversation_id}", **typed(PhoneHandoff))
async def phone_release(conversation_id: str, access: Access = Depends(require_owner),
                        manager: ChannelManager = Depends(_manager), services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    try:
        return await _phone(manager).release(conversation_id, access.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
