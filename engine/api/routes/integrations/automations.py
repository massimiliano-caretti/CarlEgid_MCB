"""
Routes of the automations: "turn this chat into an automation".

  POST   /api/conversations/{id}/automation-proposal   the fast model proposes name, skill and schedule
  POST   /api/automations                              saves skill + scheduled task linked together
  POST   /api/automations/test                         "Run once now" of the proposal, before saving
  GET    /api/automations/{task_id}                    task and skill, for the edit dialog
  PUT    /api/automations/{task_id}                    edits the automation (skill text included)
  POST   /api/automations/{task_id}/run                runs a saved automation now
  DELETE /api/automations/{task_id}?delete_skill=      deletes the task and, if asked, its skill

Pause / resume use PATCH /api/tasks/{id} like every scheduled task. The owner-only rules are
those of routes_tasks.py: computer events (folder, email), pre-approved tools and email delivery.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.automations import Automation, AutomationDeleted, AutomationProposal, AutomationStarted
from engine.api.contracts.records import Task
from engine.api.dependencies import get_access, get_services, owned_conversation
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.assistant.scheduler import automations
from engine.assistant.scheduler.automations import AutomationError
from engine.assistant.scheduler.schedule_rules import ScheduleError
from engine.core.service_views import ChatAgenda, ConversationStorage, Scheduling, ToolTurn, UnattendedRun

router = APIRouter(prefix="/api", tags=["automations"])


class ParameterBody(BaseModel):
    name: str
    value: str = ""
    description: str = ""


class AutomationBody(BaseModel):
    name: str
    skill_text: str
    parameters: list[ParameterBody] = Field(default_factory=list)
    schedule_type: str = "manual"
    schedule: dict = Field(default_factory=dict)
    allowed_tools: list[str] = Field(default_factory=list)     # pre-approved tools (owner only)
    delivery: str = "push"                                       # notification | push | email (email: owner only)
    source_conversation_id: str | None = None
    webhooks: list[str] = Field(default_factory=list)          # signed outbound webhooks to call at the end (owner only)
    inbound_trigger: bool = False                                # may be started by POST /v1/triggers/{id} (a trigger key)


def _owned_automation(services: Scheduling, task_id: str, user_id: str | None) -> dict:
    task = services.scheduler.tasks.get(task_id)
    if not task or task["user_id"] != user_id:
        raise HTTPException(status_code=404, detail=msg("Task not found"))
    return task


def _http_error(exc: Exception) -> HTTPException:
    """Errors of the automations -> HTTP (texts created with msg() keep their translation data in args[0])."""
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=exc.args[0])
    if isinstance(exc, KeyError):                                 # missing field of the schedule: technical text
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=400, detail=exc.args[0] if exc.args else str(exc))


@router.post("/conversations/{conversation_id}/automation-proposal", **typed(AutomationProposal))
async def automation_proposal(conversation_id: str, access: Access = Depends(get_access),
                              services: ToolTurn = Depends(get_services)):
    conversation = owned_conversation(services, conversation_id, access.user_id)
    try:
        return await automations.propose_automation(services, conversation, access.owner)
    except AutomationError as exc:
        raise _http_error(exc) from exc


def _body_data(body: AutomationBody, services: ConversationStorage, user_id: str | None) -> dict:
    data = body.model_dump()
    source = data.get("source_conversation_id")
    if source:                                                    # only a chat of the user can be the source
        conversation = services.conversations.get_conversation(source)
        if not services.conversations.belongs_to(conversation, user_id):
            data["source_conversation_id"] = None
    return data


@router.post("/automations", **typed(Task))
async def create_automation(body: AutomationBody, access: Access = Depends(get_access),
                            services: UnattendedRun = Depends(get_services)):
    try:
        return await automations.create_automation(services, access.user_id, access.owner, _body_data(body, services, access.user_id))
    except (AutomationError, ScheduleError, ValueError, PermissionError, KeyError) as exc:
        raise _http_error(exc) from exc


@router.post("/automations/test", **typed(AutomationStarted))
async def test_automation(body: AutomationBody, access: Access = Depends(get_access),
                          services: UnattendedRun = Depends(get_services)):
    try:
        conversation_id = automations.run_test(services, access.user_id, access.owner, _body_data(body, services, access.user_id))
    except (AutomationError, PermissionError) as exc:
        raise _http_error(exc) from exc
    return {"started": True, "conversation_id": conversation_id}


@router.get("/automations/{task_id}", **typed(Automation))
async def get_automation(task_id: str, access: Access = Depends(get_access), services: ChatAgenda = Depends(get_services)):
    task = _owned_automation(services, task_id, access.user_id)
    skill = services.skills.get(task["skill_id"]) if task.get("skill_id") else None
    if skill and skill["user_id"] != access.user_id:
        skill = None
    return {"task": task, "skill": skill, "owner": access.owner}


@router.put("/automations/{task_id}", **typed(Task))
async def update_automation(task_id: str, body: AutomationBody, access: Access = Depends(get_access),
                            services: UnattendedRun = Depends(get_services)):
    task = _owned_automation(services, task_id, access.user_id)
    try:
        updated = await automations.update_automation(services, task, access.owner, body.model_dump())
    except (AutomationError, ScheduleError, ValueError, PermissionError, KeyError) as exc:
        raise _http_error(exc) from exc
    if updated is None:                                   # deleted meanwhile: 404, never a typed 500
        raise HTTPException(status_code=404, detail=msg("Task not found"))
    return updated


@router.post("/automations/{task_id}/run", **typed(AutomationStarted))
async def run_automation(task_id: str, access: Access = Depends(get_access), services: ChatAgenda = Depends(get_services)):
    task = _owned_automation(services, task_id, access.user_id)
    if task["kind"] != "agent_task":
        raise HTTPException(status_code=400, detail=msg("Only tasks carried out by CarlEgid can be run now"))
    try:
        conversation_id = automations.run_saved_now(services, task)
    except AutomationError as exc:
        raise _http_error(exc) from exc
    return {"started": True, "conversation_id": conversation_id}


@router.delete("/automations/{task_id}", **typed(AutomationDeleted))
async def delete_automation(task_id: str, delete_skill: bool = False, access: Access = Depends(get_access),
                            services: ChatAgenda = Depends(get_services)):
    task = _owned_automation(services, task_id, access.user_id)
    return automations.delete_automation(services, task, delete_skill)
