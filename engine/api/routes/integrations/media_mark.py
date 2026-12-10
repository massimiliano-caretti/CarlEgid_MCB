"""
Settings > Generated media, owner only: the machine-readable "AI-generated" mark of the images, videos, music and
speech CarlEgid generates (engine/storage/ai_mark.py, EU AI Act Art. 50(2), LC-1).

  GET /api/media/ai-mark   {on}: media.ai_mark
  PUT /api/media/ai-mark   {on}: written into config/settings.local.yaml (a copy of the old file kept), applied at
                           once. Off leaves only the OWNER's own generations unmarked (his personal use); a network
                           user's are always marked, whatever this says
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.integrations import AiMark
from engine.api.dependencies import get_services, require_owner
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/media", tags=["media"], dependencies=[Depends(require_owner)])

BACKUP_TAG = "media-ai-mark"


class AiMarkBody(BaseModel):
    on: bool


@router.get("/ai-mark", **typed(AiMark))
async def get_ai_mark(services: SettingsView = Depends(get_services)):
    from engine.storage import ai_mark

    return {"on": ai_mark.enabled(services.settings)}


@router.put("/ai-mark", **typed(AiMark))
async def set_ai_mark(body: AiMarkBody, services: SettingsView = Depends(get_services)):
    """media.ai_mark on or off: the owner's settings.local.yaml, applied at once (no restart)."""
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path
    from engine.core.settings.local_edit import write_local_values

    settings = services.settings
    try:
        await asyncio.to_thread(write_local_values, [(("media", "ai_mark"), body.on)], local_config_path(config_file()),
                                settings.paths.data_dir / "settings_backups", BACKUP_TAG)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from None
    settings.media.ai_mark = body.on
    return {"on": body.on}
