"""
The @carlegid bot's drafts (engine/integrations/forge/bot.py, agent.forge_bot). Owner only.

  GET  /api/forge-bot                       the setting, the handle and the watched repositories' bot state
  POST /api/forge-bot/check                 read the watched repositories' new comments now
  POST /api/inbox/{id}/post                 {confirm: true}: post the drafted reply as one comment on the PR / issue -
                                            the only call that writes the reply on the forge, never without confirm
  POST /api/inbox/{id}/draft-pr             {confirm: true}: commit the worktree's changes on its branch, push that
                                            branch and open a DRAFT pull request (a code task only)

Owner only (require_owner): the forge account is the owner's. A network user gets 403 on every route.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.inbox import InboxItem
from engine.api.dependencies import get_services, require_owner
from engine.core.i18n import msg
from engine.integrations.forge.bot import BotError, enabled, forge_bot, per_repo
from engine.security.auth.access_policy import Access
from engine.core.service_views import ForgeWork

router = APIRouter(tags=["integrations"])


class ConfirmBody(BaseModel):
    confirm: bool = False


def _fail(exc: BotError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.args[0] if exc.args else str(exc))


@router.get("/api/forge-bot")
async def overview(access: Access = Depends(require_owner), services: ForgeWork = Depends(get_services)):
    from engine.integrations.forge.watcher import watch_store

    bot, agent = forge_bot(services), services.settings.agent
    repos = []
    for path in watch_store(services).repos():
        state = bot.store.repo(path)
        repos.append({"path": path, "autopost": per_repo(services, "forge_bot_autopost", path),
                      "review_on_open": per_repo(services, "forge_bot_review_on_open", path),
                      "login": state.get("login", ""), "last_error": state.get("last_error", ""), "chat": state.get("chat")})
    return {"enabled": enabled(services), "handle": agent.forge_bot_handle, "allow": list(agent.forge_bot_allow or []),
            "interval_s": bot.interval_s(), "repos": repos}


@router.post("/api/forge-bot/check")
async def check_now(access: Access = Depends(require_owner), services: ForgeWork = Depends(get_services)):
    if not enabled(services):
        raise HTTPException(status_code=409, detail=msg("The @carlegid bot is turned off (agent.forge_bot)"))
    return {"drafts": len(await forge_bot(services).poll(force=True))}


@router.post("/api/inbox/{item_id}/post", **typed(InboxItem))
async def post_reply(item_id: str, body: ConfirmBody, access: Access = Depends(require_owner),
                     services: ForgeWork = Depends(get_services)):
    try:
        return await forge_bot(services).post(item_id[:64], body.confirm)
    except BotError as exc:
        raise _fail(exc) from exc


@router.post("/api/inbox/{item_id}/draft-pr", **typed(InboxItem))
async def draft_pull_request(item_id: str, body: ConfirmBody, access: Access = Depends(require_owner),
                             services: ForgeWork = Depends(get_services)):
    try:
        return await forge_bot(services).open_draft_pr(item_id[:64], body.confirm)
    except BotError as exc:
        raise _fail(exc) from exc
