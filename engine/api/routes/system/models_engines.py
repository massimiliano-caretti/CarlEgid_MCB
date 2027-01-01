"""
Settings > Models and engines (the owner's page, engine selector block E3a): one row per task with its model, its
engine, Automatic or a manual choice, and the state. Owner only. Nothing of the page is imported until a route is
called; reading never loads a model, never uses the GPU and never asks a server over the network (the rows:
engine/api/models_engines.py).

  GET /api/models-and-engines              every task's row, the engine selector's state
  PUT /api/models-and-engines {key, value} one choice of WRITABLE (knowledge.reranker, knowledge.pdf_extractor,
                                           knowledge.ocr, knowledge.granite_docling, speech.stt_parakeet,
                                           audio.separation_device, engines.selector, comfyui.music_generator):
                                           checked, written into config/settings.local.yaml as text (a backup of the
                                           old file first, engine/core/settings/local_edit.py) and applied at once;
                                           the song generator through its own file (data/music_model.json)
  POST /api/models-and-engines/coding-proposal/{id}/accept    the coding model the bench measured better on this
                                           computer (the page's coding_proposal, engine/api/coding_model_proposal.py)
                                           becomes router.agent_model: written the same guarded way, given to the
                                           running router; 409 when it is no longer the page's proposal
  POST /api/models-and-engines/coding-proposal/{id}/dismiss   hidden until new bench results make another proposal
                                           (data/coding_model_proposal.json)

A chat model's engine (Automatic or Ollama / llama.cpp / colibrì / vLLM) is the engine selector's per-user preference,
the same the chat bar shows: the page writes it with PUT /api/models/{model}/engine (routes/system/engines.py).
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, StrictBool, StrictStr

from engine.api.contracts import typed
from engine.api.contracts.models_engines import ModelsAndEngines, ModelsAndEnginesChanged
from engine.api.dependencies import get_access, get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import ModelAccess, TaskEngines

router = APIRouter(prefix="/api/models-and-engines", tags=["models"], dependencies=[Depends(require_owner)])


class TaskChoiceChange(BaseModel):
    key: str = Field(max_length=60)
    value: StrictBool | Annotated[StrictStr, Field(max_length=40)]   # never "yes" read as true


@router.get("", **typed(ModelsAndEngines))
async def models_and_engines(services: TaskEngines = Depends(get_services), access: Any = Depends(get_access)):
    from engine.api import models_engines

    return await models_engines.page(services, access.user_id)


def _write(services: ModelAccess, key: str, value: Any) -> str | None:
    from engine.api import models_engines
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path

    try:
        return models_engines.write(services.settings, key, value, local_config_path(config_file()),
                                    services.settings.paths.data_dir / "settings_backups")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.put("", **typed(ModelsAndEnginesChanged))
async def change(body: TaskChoiceChange, services: TaskEngines = Depends(get_services),
                 access: Any = Depends(get_access)):
    from engine.api import models_engines

    try:
        value = models_engines.checked(body.key, body.value)
    except (KeyError, ValueError):                  # not one of this page's choices, or a value it does not take
        raise HTTPException(status_code=400, detail=msg("Invalid value for {field}", field=body.key)) from None
    changed = models_engines.current(services.settings, body.key) != value
    backup = await asyncio.to_thread(_write, services, body.key, value) if changed else None
    if changed:
        await models_engines.after_write(services, body.key)
    page = await models_engines.page(services, access.user_id)
    return {**page, "written": body.key if changed else "", "backup": backup}


async def _answer(services: TaskEngines, user_id: str | None, proposal_id: str, accept: bool) -> dict[str, Any]:
    """The owner's answer to the page's coding model proposal, then the page again."""
    from engine.api import coding_model_proposal as proposals, models_engines

    found = (await models_engines.page(services, user_id)).get("coding_proposal")
    if not found or found.get("id") != proposal_id:
        raise HTTPException(status_code=409, detail=msg("This proposal is no longer open: open the page again."))
    backup = None
    if accept:
        backup = await asyncio.to_thread(_write, services, proposals.KEY, found["model"])
        await models_engines.after_write(services, proposals.KEY)
    await asyncio.to_thread(proposals.decide, services.settings.paths.data_dir, found,
                            proposals.ACCEPTED if accept else proposals.DISMISSED, str(user_id or ""))
    page = await models_engines.page(services, user_id)
    return {**page, "written": proposals.KEY if accept else "", "backup": backup}


ProposalId = Annotated[str, Path(max_length=64)]


@router.post("/coding-proposal/{proposal_id}/accept", **typed(ModelsAndEnginesChanged))
async def accept_coding_model(proposal_id: ProposalId, services: TaskEngines = Depends(get_services),
                              access: Any = Depends(get_access)):
    return await _answer(services, access.user_id, proposal_id, accept=True)


@router.post("/coding-proposal/{proposal_id}/dismiss", **typed(ModelsAndEnginesChanged))
async def dismiss_coding_model(proposal_id: ProposalId, services: TaskEngines = Depends(get_services),
                               access: Any = Depends(get_access)):
    return await _answer(services, access.user_id, proposal_id, accept=False)
