"""
PC-8.11: the environment record of a green check (engine/coding/verification/environment_record.py) and running
the same check again in it (environment_rerun.py). Owner only (the commands run on this computer); the chat must be
the caller's own.

  GET  /api/chat/{id}/environment-records/{record_id}         the record, its one-line summary and whether this
                                                               computer still offers that environment (the reasons)
  POST /api/chat/{id}/environment-records/{record_id}/rerun   {confirm: true}: the recorded commands again, in the
                                                               same sandbox; 409 with the reasons when the
                                                               environment changed; 400 without the confirmation
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.runs import EnvironmentRecordView, EnvironmentRerun
from engine.api.dependencies import current_user_id, get_services, owned_conversation, require_owner
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

router = APIRouter(prefix="/api", tags=["environments"], dependencies=[Depends(require_owner)])


class RerunRequest(BaseModel):
    confirm: bool = False


def _record(services: ConversationStorage, record_id: str) -> dict:
    from engine.coding.verification.environment_record import find

    record = find(services.settings.paths.data_dir, record_id)
    if record is None:
        raise HTTPException(status_code=404, detail=msg("Environment record not found"))
    return record


@router.get("/chat/{conversation_id}/environment-records/{record_id}", **typed(EnvironmentRecordView))
async def environment_record(conversation_id: str, record_id: str, user_id: str | None = Depends(current_user_id),
                             services: ConversationStorage = Depends(get_services)):
    from engine.coding.verification.environment_record import summary
    from engine.coding.verification.environment_rerun import availability

    owned_conversation(services, conversation_id, user_id)
    record = await asyncio.to_thread(_record, services, record_id)
    reasons = await asyncio.to_thread(availability, record, services.settings)
    return {"record": record, "summary": summary(record), "available": not reasons, "reasons": reasons}


@router.post("/chat/{conversation_id}/environment-records/{record_id}/rerun", **typed(EnvironmentRerun))
async def rerun_environment_record(conversation_id: str, record_id: str, body: RerunRequest,
                                   user_id: str | None = Depends(current_user_id),
                                   services: ConversationStorage = Depends(get_services)):
    from engine.coding.verification.environment_rerun import EnvironmentChanged, rerun
    from engine.tools.framework.base import ToolContext

    conversation = owned_conversation(services, conversation_id, user_id)
    if not body.confirm:
        raise HTTPException(status_code=400, detail=msg("Running it again needs your explicit confirmation"))
    record = await asyncio.to_thread(_record, services, record_id)

    async def no_events(event) -> None:
        return None

    context = ToolContext(conversation_id=conversation["id"], model_name="", services=services, emit=no_events,
                          user_id=user_id, project_root=Path(record["project"]))
    try:
        return await rerun(record, context)
    except EnvironmentChanged as exc:
        raise HTTPException(status_code=409, detail=" · ".join(exc.reasons)) from exc
