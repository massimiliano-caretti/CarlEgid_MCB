"""
Routes of the Telegram bridge (Settings > Integrations), owner only.

  GET    /api/integrations/telegram           status (token present and where, paired account, errors)
  PUT    /api/integrations/telegram/token     store the bot token (checked with getMe; protected file)
  DELETE /api/integrations/telegram/token     unpair and delete the stored token
  POST   /api/integrations/telegram/pair      one-time pairing code to send to the bot
  DELETE /api/integrations/telegram/pair      unpair (the bot stops answering)

The bridge itself only makes outgoing calls to Telegram (engine/integrations/telegram_bridge.py).
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.dependencies import get_chat_runner, get_services, require_owner, recent_sign_in
from engine.security.auth.access_policy import Access
from engine.integrations.telegram_bridge import TelegramBridge
from engine.core.service_views import ChannelBridges

router = APIRouter(prefix="/api/integrations/telegram", tags=["telegram"])


class TokenBody(BaseModel):
    token: str


def bridge_for(services: ChannelBridges, runner=None) -> TelegramBridge:
    bridge = getattr(services, "telegram", None)
    if bridge is None:
        bridge = TelegramBridge(services, runner)
        services.telegram = bridge
    return bridge


def _bridge(services: ChannelBridges = Depends(get_services), runner=Depends(get_chat_runner)) -> TelegramBridge:
    return bridge_for(services, runner)


@router.get("")
async def telegram_status(_: Access = Depends(require_owner), bridge: TelegramBridge = Depends(_bridge)):
    return bridge.status()


@router.put("/token", dependencies=[Depends(recent_sign_in)])
async def set_token(body: TokenBody, _: Access = Depends(require_owner), bridge: TelegramBridge = Depends(_bridge)):
    try:
        return await bridge.set_token(body.token)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.delete("/token", dependencies=[Depends(recent_sign_in)])
async def delete_token(_: Access = Depends(require_owner), bridge: TelegramBridge = Depends(_bridge)):
    await bridge.forget_token()
    return bridge.status()


@router.post("/pair")
async def pair(access: Access = Depends(require_owner), bridge: TelegramBridge = Depends(_bridge)):
    try:
        code = await bridge.begin_pairing(access.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return {**bridge.status(), "code": code}


@router.delete("/pair")
async def unpair(_: Access = Depends(require_owner), bridge: TelegramBridge = Depends(_bridge)):
    await bridge.unpair()
    return bridge.status()
