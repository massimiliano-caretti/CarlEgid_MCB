"""
The Gallery (UNS-12, interface/js/components/gallery_page.js): one read-only list of the caller's chats, the images,
videos, audio and files of those chats, artifacts and indexed documents (engine/storage/gallery.py).

  GET /api/gallery?kind=image,video&q=&from=&to=&cursor=&limit=
        kind    any of chat, image, video, audio, file, artifact, document (none = every kind)
        q       a part of the name (a chat's title, a file's name, an artifact's title, a document's file name)
        from    the period's start (ISO date-time, inclusive), to: its end (exclusive)
        cursor  the "next" of the page before; limit: 1-200 (60)

Every caller sees only their own things (a chat of theirs in any chat space), as the chat list and the Artifacts page
show them; temporary chats never; the files of no chat (the system's) only the owner. Nothing is changed here: the
page opens each thing where it lives.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query

from engine.api.contracts import typed
from engine.api.contracts.gallery import GalleryPage
from engine.api.dependencies import get_access, get_services
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/gallery", tags=["gallery"])


@router.get("", **typed(GalleryPage))
async def gallery_page(kind: str | None = None, q: str = "", from_: str | None = Query(None, alias="from"),
                       to: str | None = None, cursor: str | None = None, limit: int = Query(60, ge=1, le=200),
                       access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    from engine.storage import gallery                     # lazy: no cost at start-up

    try:
        return await asyncio.to_thread(gallery.page, services.database, access.user_id, owner=access.owner, kinds=kind,
                                       query=q, date_from=from_, date_to=to, cursor=cursor, limit=limit)
    except gallery.GalleryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
