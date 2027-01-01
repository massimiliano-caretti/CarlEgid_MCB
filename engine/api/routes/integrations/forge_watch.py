"""
Pull request reviews of the forge watcher (engine/integrations/forge/watcher.py, integrations.forge_watch). Owner only.

  GET    /api/forge-watch                           the setting, the watched repositories, the queue and the drafts
  POST   /api/forge-watch/repos                     {path, review_open}: watch a repository (its forge CLI must work);
                                                    review_open false = the PRs open now are taken as already handled
  DELETE /api/forge-watch/repos?path=...            stop watching (CarlEgid's state only; the drafts stay)
  POST   /api/forge-watch/check                     list the open PRs now (the reviews still wait until CarlEgid is idle)
  POST   /api/forge-watch/drafts/{id}/post          {confirm: true, finding_ids}: post the draft as one review with line
                                                    comments - the only call that writes on the forge, never automatic
  POST   /api/forge-watch/drafts/{id}/dismiss       the draft is left unposted

Owner only (require_owner): the repositories are the owner's, the reviews run on the owner's model and the posting
speaks with the owner's forge account. A network user gets 403 on every route.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.integrations import ForgeWatch
from engine.api.dependencies import get_forge_watcher, get_services, require_owner
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.core.service_views import ForgeAccess
from engine.integrations.forge.watcher import ForgeWatcher, WatchError, enabled, interval_s, min_severity, watch_store

router = APIRouter(prefix="/api/forge-watch", tags=["integrations"])


class RepoBody(BaseModel):
    path: str
    review_open: bool = True


class PostBody(BaseModel):
    confirm: bool = False
    finding_ids: list[str] | None = None


def _fail(exc: WatchError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


@router.get("", **typed(ForgeWatch))
async def overview(access: Access = Depends(require_owner), services: ForgeAccess = Depends(get_services)):
    data = watch_store(services).snapshot()
    return {"enabled": enabled(services), "interval_s": interval_s(services), "min_severity": min_severity(services),
            "repos": list(data["repos"].values()), "queue": data["queue"], "drafts": data["drafts"]}


@router.post("/repos")
async def add_repo(body: RepoBody, access: Access = Depends(require_owner), services: ForgeAccess = Depends(get_services),
                   watcher: ForgeWatcher = Depends(get_forge_watcher)):
    from engine.integrations.forge.base import ForgeError
    from engine.integrations.forge.detect import detect, forge_settings

    root = Path(body.path).expanduser()
    try:
        root = root.resolve()
    except OSError:
        raise HTTPException(status_code=400, detail=msg("Folder not found")) from None
    if not root.is_dir() or not (root / ".git").exists():
        raise HTTPException(status_code=400, detail=msg("The folder is not a git repository"))
    info = await asyncio.to_thread(detect, root, forge_settings(services))
    if not info.available:
        raise HTTPException(status_code=400, detail=info.reason or msg("No forge client for this repository"))
    baseline = []
    if not body.review_open:
        try:
            baseline = await (await watcher.client(str(root))).pr_list_open(100)
        except WatchError as exc:
            raise _fail(exc) from exc
        except ForgeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    return watch_store(services).add_repo(str(root), access.user_id, info.kind, baseline)


@router.delete("/repos")
async def remove_repo(path: str, access: Access = Depends(require_owner), services: ForgeAccess = Depends(get_services)):
    if not watch_store(services).remove_repo(path):
        raise HTTPException(status_code=404, detail=msg("This repository is not watched"))
    return {"removed": path}


@router.post("/check")
async def check_now(access: Access = Depends(require_owner), services: ForgeAccess = Depends(get_services),
                    watcher: ForgeWatcher = Depends(get_forge_watcher)):
    if not enabled(services):
        raise HTTPException(status_code=409, detail=msg("Pull request reviews are turned off (integrations.forge_watch.enabled)"))
    return {"queued": await watcher.poll(force=True)}


@router.post("/drafts/{draft_id}/post")
async def post_draft(draft_id: str, body: PostBody, access: Access = Depends(require_owner),
                     watcher: ForgeWatcher = Depends(get_forge_watcher)):
    try:
        return await watcher.post(draft_id[:64], body.finding_ids, body.confirm)
    except WatchError as exc:
        raise _fail(exc) from exc


@router.post("/drafts/{draft_id}/dismiss")
async def dismiss_draft(draft_id: str, access: Access = Depends(require_owner),
                        watcher: ForgeWatcher = Depends(get_forge_watcher)):
    try:
        return watcher.dismiss(draft_id[:64])
    except WatchError as exc:
        raise _fail(exc) from exc
