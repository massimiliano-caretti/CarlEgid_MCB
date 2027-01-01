"""
"Record a workflow into a skill" (engine/memory/workflow_recording.py), owner only:

  GET  /api/workflow-recording/{conversation_id}         {recording, started_at}
  POST /api/workflow-recording/{conversation_id}/start   the recording of the chat starts now
  POST /api/workflow-recording/{conversation_id}/stop    {terminal_commands?: [...]} -> the proposed SKILL.md as a
                                                          proposal card on the chat's last answer ({proposal: null}
                                                          when nothing was recorded); saved only on its confirmation
                                                          (POST /api/proposals/{id}/confirm)
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.records import WorkflowRecordingResult, WorkflowRecordingState
from engine.api.dependencies import current_user_id, get_services, owned_conversation, require_owner
from engine.core.service_views import ChatMemory

router = APIRouter(prefix="/api/workflow-recording", tags=["proposals"], dependencies=[Depends(require_owner)])


class StopBody(BaseModel):
    terminal_commands: list[str] = Field(default_factory=list, max_length=500)   # a terminal panel's own commands


def _state(recording) -> dict:
    return {"recording": recording is not None, "started_at": recording.started_at if recording else None}


@router.get("/{conversation_id}", **typed(WorkflowRecordingState))
async def recording_state(conversation_id: str, user_id: str | None = Depends(current_user_id),
                          services: ChatMemory = Depends(get_services)):
    from engine.memory.workflow_recording import recorder_of

    owned_conversation(services, conversation_id, user_id)
    return _state(recorder_of(services).get(conversation_id, user_id))


@router.post("/{conversation_id}/start", **typed(WorkflowRecordingState))
async def start_recording(conversation_id: str, user_id: str | None = Depends(current_user_id),
                          services: ChatMemory = Depends(get_services)):
    from engine.api.routes.knowledge.proposals import _project_folder
    from engine.memory.workflow_recording import recorder_of

    conversation = owned_conversation(services, conversation_id, user_id)
    folder = _project_folder(services, conversation)
    return _state(recorder_of(services).start(conversation_id, user_id, str(folder) if folder else None))


@router.post("/{conversation_id}/stop", **typed(WorkflowRecordingResult))
async def stop_recording(conversation_id: str, body: StopBody | None = None,
                         user_id: str | None = Depends(current_user_id),
                         services: ChatMemory = Depends(get_services)):
    from engine.memory.proposals import public
    from engine.memory.workflow_recording import propose_recorded_skill, recorder_of

    owned_conversation(services, conversation_id, user_id)
    recording = recorder_of(services).stop(conversation_id, user_id)
    if recording is None:
        return {"recording": False, "proposal": None}
    proposal = await propose_recorded_skill(services, recording, (body.terminal_commands if body else None) or [])
    return {"recording": False, "proposal": public(proposal) if proposal else None}
