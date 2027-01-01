"""
Live artifacts (docs/ARTIFACTS.md §7 "Live versions", "Compare versions"): registered after the artifacts router
(engine/app/features.py).

  GET /api/artifacts/{id}/live                         Server-Sent Events: "hello" {version} at once, then "version"
                                                       {version, author} at every new version and "gone" when it is
                                                       deleted or no longer shared with the caller (live_versions.py);
                                                       ": keepalive" every KEEPALIVE_S. 404 with
                                                       interface.artifact_live_push off
  GET /api/artifacts/{id}/versions/{n}/page?against=m  the version's page as served and whether a viewer showing
                                                       version m may change it in place (live_pages.py)
  GET /api/artifacts/{id}/versions/{n}/visual-diff?against=m   the rendered comparison (visual_diff.py)

Every route answers 404 for an artifact the caller may not see (the owner, or an account it is shared with).
"""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from engine.api.contracts import typed
from engine.api.contracts.artifacts import ArtifactPage, ArtifactVisualDiff
from engine.api.dependencies import get_access, get_services
from engine.api.routes.files.artifacts import _run, _service, _viewer
from engine.assistant.artifacts import live_pages, live_versions, visual_diff
from engine.assistant.artifacts.store import ArtifactError
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import Access

router = APIRouter(tags=["artifacts"])
KEEPALIVE_S = 20.0


def _event(kind: str, data: dict) -> str:
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def updates(service, viewer, artifact_id: str, version: int, keepalive_s: float = KEEPALIVE_S):
    """The stream of one viewer (see the module doc); access is checked again before each version is told."""
    listener = live_versions.FEED.listen(artifact_id)
    try:
        yield _event("hello", {"version": version})
        while True:
            notice = await listener.next(keepalive_s)
            if notice is None:
                if listener.closed:
                    return
                yield ": keepalive\n\n"
                continue
            if notice.kind == "deleted":
                yield _event("gone", {"deleted": True})
                return
            try:
                await asyncio.to_thread(service.get_as, artifact_id, viewer)
            except ArtifactError:
                yield _event("gone", {"deleted": False})
                return
            yield _event("version", {"version": notice.version, "author": notice.author})
    finally:
        live_versions.FEED.leave(listener)


@router.get("/api/artifacts/{artifact_id}/live")
async def live(artifact_id: str, access: Access = Depends(get_access),
               services: ConversationStorage = Depends(get_services)):
    if getattr(getattr(services.settings, "interface", None), "artifact_live_push", True) is False:
        raise HTTPException(status_code=404, detail=msg("Live versions are off"))
    service, viewer = _service(services), _viewer(access)
    record = await _run(service.get_as, artifact_id, viewer)
    return StreamingResponse(updates(service, viewer, record["id"], int(record["current_version"])),
                             media_type="text/event-stream", headers={"Cache-Control": "no-cache",
                                                                      "X-Accel-Buffering": "no"})


@router.get("/api/artifacts/{artifact_id}/versions/{number}/page", **typed(ArtifactPage))
async def version_page(artifact_id: str, number: int, against: int | None = None, access: Access = Depends(get_access),
                       services: ConversationStorage = Depends(get_services)):
    return await _run(live_pages.page_of, _service(services), artifact_id, _viewer(access), number, against)


@router.get("/api/artifacts/{artifact_id}/versions/{number}/visual-diff", **typed(ArtifactVisualDiff))
async def version_visual_diff(artifact_id: str, number: int, against: int | None = None,
                              access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    return await _run(visual_diff.compare, _service(services), artifact_id, _viewer(access), number, against)
