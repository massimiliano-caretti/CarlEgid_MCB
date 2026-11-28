"""
Workflows of a chat (engine/agents/workflows): the files it can run, its runs, the run page, stop and resume. The
owner's only (workflows run only with access to the computer); every route checks that the chat is the caller's.

  GET  /api/chat/{id}/workflows                       the workflow files of the chat's project and of the owner, the
                                                      unusable ones with their problems, the chat's runs
  GET  /api/chat/{id}/workflows/runs/{run}            the run page: progress per step, outputs, failures, cost, report
  POST /api/chat/{id}/workflows/runs/{run}/stop       stops a running run (saved as stopped; it never wakes the chat)
  POST /api/chat/{id}/workflows/runs/{run}/resume     a failed or stopped run starts again from its last completed
                                                      step, in the background (409 with the reason when it cannot)
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from engine.api.contracts import typed
from engine.api.contracts.chat import Stopped, WorkflowCatalogue, WorkflowResumed, WorkflowRunPage
from engine.api.dependencies import current_user_id, get_services, owned_conversation, require_owner
from engine.app.container import EngineServices
from engine.core.i18n import msg
from engine.core.service_views import ChatAgenda, ConversationStorage, SettingsView

router = APIRouter(prefix="/api", tags=["workflows"], dependencies=[Depends(require_owner)])


def _run(services: SettingsView, conversation_id: str, run_id: str):
    from engine.agents.workflows import state

    found = state.load(services, conversation_id, run_id)
    if found is None:
        raise HTTPException(status_code=404, detail=msg("Workflow run not found"))
    return found


@router.get("/chat/{conversation_id}/workflows", **typed(WorkflowCatalogue))
async def list_workflows(conversation_id: str, user_id: str | None = Depends(current_user_id),
                         services: ConversationStorage = Depends(get_services)):
    from engine.agents.workflows import discovery, state

    conversation = owned_conversation(services, conversation_id, user_id)
    folder = conversation.get("code_folder")
    workflows, errors = await asyncio.to_thread(discovery.discover, Path(folder) if folder else None)
    runs = [{"run_id": run.run_id, "workflow": run.workflow, "status": run.status, "failed_step": run.failed_step,
             "created": run.created, "updated": run.updated, "cost": run.cost()}
            for run in state.runs_of(services, conversation_id)]
    return {"workflows": [workflow.summary() for workflow in workflows], "errors": errors, "runs": runs}


@router.get("/chat/{conversation_id}/workflows/runs/{run_id}", **typed(WorkflowRunPage))
async def workflow_run(conversation_id: str, run_id: str, user_id: str | None = Depends(current_user_id),
                       services: ConversationStorage = Depends(get_services)):
    from engine.agents.workflows import state

    owned_conversation(services, conversation_id, user_id)
    found = _run(services, conversation_id, run_id)
    return {**found.to_dict(), "page": state.page(found)}


@router.post("/chat/{conversation_id}/workflows/runs/{run_id}/stop", **typed(Stopped))
async def stop_workflow(conversation_id: str, run_id: str, user_id: str | None = Depends(current_user_id),
                        services: ChatAgenda = Depends(get_services)):
    from engine.agents.workflows import starter

    owned_conversation(services, conversation_id, user_id)
    _run(services, conversation_id, run_id)
    return {"stopped": await starter.stop(services, conversation_id, run_id)}


@router.post("/chat/{conversation_id}/workflows/runs/{run_id}/resume", **typed(WorkflowResumed))
async def resume_workflow(conversation_id: str, run_id: str, user_id: str | None = Depends(current_user_id),
                          services: EngineServices = Depends(get_services)):
    from engine.agents.workflows import discovery, starter
    from engine.agents.workflows.definition import WorkflowError

    conversation = owned_conversation(services, conversation_id, user_id)
    _run(services, conversation_id, run_id)
    try:
        state = starter.resumable(services, conversation_id, run_id)
        context = starter.context_of(services, conversation, state)
        workflow = await asyncio.to_thread(discovery.find, state.workflow, context.project_root)
        if not discovery.trusted(workflow, context.project_root, services.settings):
            raise WorkflowError([msg("The owner has not allowed the workflows of this project yet: start it from the "
                                     "chat")])
        started, _ = await starter.resume(context, workflow, state)
    except WorkflowError as exc:
        raise HTTPException(status_code=409, detail="; ".join(exc.problems)) from exc
    return {"run_id": started}
