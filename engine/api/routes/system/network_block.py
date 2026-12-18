"""
The WEB button (engine/core/platform/net_block.py): every signed-in user blocks the Internet for HIS own CarlEgid
(his chats, tools, automations and persons), never for the others nor for the engine itself.

  GET /api/system/network-block   {blocked, refused}: the state of this user's button
  PUT /api/system/network-block   {blocked}: pressed; saved at once and kept after a restart until pressed again
  GET /api/system/network-attempts?after=   the attempts to go online the button stopped for this user (where, what
                                  it was about to send, which chat, model and tool: engine/core/platform/net_attempts.py)
  DELETE /api/system/network-attempts       forget them (the alert's "Svuota")

The Agenti button of the chat (engine/core/platform/agents_block.py), the same way: every signed-in user blocks the
sub-agents of HIS own turns, never the others'.

  GET /api/system/agents-block    {blocked}: the state of this user's button
  PUT /api/system/agents-block    {blocked}: pressed; saved at once and kept after a restart until pressed again
"""

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.system import AgentsBlock, NetworkAttempts, NetworkAttemptsCleared, NetworkBlock
from engine.api.dependencies import current_user_id
from engine.core.platform import agents_block, net_attempts, net_block

router = APIRouter(prefix="/api/system", tags=["system"])


class NetworkBlockBody(BaseModel):
    blocked: bool


def _view(user_id: str | None) -> dict:
    return {"blocked": net_block.blocked_for(user_id), "refused": net_block.refused_count(),
            "attempts": net_attempts.summary(net_block.user_key(user_id))}


@router.get("/network-block", **typed(NetworkBlock))
async def network_block(user_id: str | None = Depends(current_user_id)):
    return _view(user_id)


@router.put("/network-block", **typed(NetworkBlock))
async def set_network_block(body: NetworkBlockBody, user_id: str | None = Depends(current_user_id)):
    net_block.set_blocked(user_id, body.blocked)
    return _view(user_id)


@router.get("/network-attempts", **typed(NetworkAttempts))
async def network_attempts(after: float = Query(0.0, ge=0), user_id: str | None = Depends(current_user_id)):
    key = net_block.user_key(user_id)
    return {"attempts": net_attempts.for_user(key, after), **net_attempts.summary(key)}


@router.delete("/network-attempts", **typed(NetworkAttemptsCleared))
async def clear_network_attempts(user_id: str | None = Depends(current_user_id)):
    return {"cleared": net_attempts.clear(net_block.user_key(user_id))}


@router.get("/agents-block", **typed(AgentsBlock))
async def agents_block_state(user_id: str | None = Depends(current_user_id)):
    return {"blocked": agents_block.blocked_for(user_id)}


@router.put("/agents-block", **typed(AgentsBlock))
async def set_agents_block(body: NetworkBlockBody, user_id: str | None = Depends(current_user_id)):
    return {"blocked": agents_block.set_blocked(user_id, body.blocked)}
