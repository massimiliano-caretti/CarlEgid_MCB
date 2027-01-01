"""
Settings > Song generator: which ComfyUI music generator generate_music uses (engine/integrations/comfyui/
music_choice.py). Owner only. Nothing is installed or downloaded from here.

  GET /api/music-model   the generator in force and each one with its installed state and missing files
  PUT /api/music-model   {generator}: ace_step_v1 | ace_step_15, only an installed one; saved in
                         <data_dir>/music_model.json and applied at once
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.integrations import MusicModel
from engine.api.dependencies import get_services, require_owner
from engine.core.service_views import SettingsView
from engine.integrations.comfyui import music_choice

router = APIRouter(prefix="/api/music-model", tags=["media"], dependencies=[Depends(require_owner)])


class MusicModelBody(BaseModel):
    generator: str


@router.get("", **typed(MusicModel))
async def get_music_model(services: SettingsView = Depends(get_services)):
    return music_choice.view(services.settings.comfyui)


@router.put("", **typed(MusicModel))
async def set_music_model(body: MusicModelBody, services: SettingsView = Depends(get_services)):
    try:
        music_choice.save(services.settings.paths.data_dir, services.settings.comfyui, body.generator)
    except music_choice.MusicChoiceError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return music_choice.view(services.settings.comfyui)
