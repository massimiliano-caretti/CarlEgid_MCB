"""
Routes of the automations: "turn this chat into an automation".

  POST   /api/conversations/{id}/automation-proposal   the fast model proposes name, skill and schedule
  POST   /api/automations                              saves skill + scheduled task linked together
  POST   /api/automations/test                         "Run once now" of the proposal, before saving
  GET    /api/automations/{task_id}                    task and skill, for the edit dialog
  PUT    /api/automations/{task_id}                    edits the automation (skill text included)
  POST   /api/automations/{task_id}/run                runs a saved automation now
  DELETE /api/automations/{task_id}?delete_skill=      deletes the task and, if asked, its skill
  GET    /api/automations/{task_id}/history            FEAT-7: its versions in the Git repository (who, when, what)
  POST   /api/automations/{task_id}/restore            {sha}: that version saved again through the normal edit
  GET    /api/automations/git                          the switch (owner); PUT {enabled} turns it on / off, on writes
                                                       every automation once; POST /api/automations/git/push sends
                                                       the commits to the owner's remote

Pause / resume use PATCH /api/tasks/{id} like every scheduled task. The owner-only rules are
those of routes_tasks.py: computer events (folder, email), pre-approved tools and email delivery.
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.automations import (Automation, AutomationDeleted, AutomationGit, AutomationHistory,
                                              AutomationProposal, AutomationPushed, AutomationStarted)
from engine.api.contracts.records import Task
from engine.api.dependencies import get_access, get_services, owned_conversation, require_owner
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.assistant.scheduler import automation_git, automations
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
        task = await automations.create_automation(services, access.user_id, access.owner, _body_data(body, services, access.user_id))
    except (AutomationError, ScheduleError, ValueError, PermissionError, KeyError) as exc:
        raise _http_error(exc) from exc
    await automation_git.keep_version(services, task, access.user, "create")
    return task


@router.post("/automations/test", **typed(AutomationStarted))
async def test_automation(body: AutomationBody, access: Access = Depends(get_access),
                          services: UnattendedRun = Depends(get_services)):
    try:
        conversation_id = automations.run_test(services, access.user_id, access.owner, _body_data(body, services, access.user_id))
    except (AutomationError, PermissionError) as exc:
        raise _http_error(exc) from exc
    return {"started": True, "conversation_id": conversation_id}


def _git_state(services: Scheduling, recorded: int = 0) -> dict:
    options = automation_git.options(services.settings)
    return {"enabled": automation_git.enabled(services.settings), "folder": str(automation_git.repo_dir(services.settings)),
            "remote": bool(str(options.get("remote") or "").strip()), "recorded": recorded}


class GitSwitchBody(BaseModel):
    enabled: bool


@router.get("/automations/git", dependencies=[Depends(require_owner)], **typed(AutomationGit))
async def automation_git_state(services: Scheduling = Depends(get_services)):
    return _git_state(services)


@router.put("/automations/git", dependencies=[Depends(require_owner)], **typed(AutomationGit))
async def set_automation_git(body: GitSwitchBody, access: Access = Depends(get_access),
                             services: ChatAgenda = Depends(get_services)):
    """The owner's switch, kept in settings.local.yaml; turned on, every automation is written once ("snapshot")."""
    from engine.api.routes.system.invites import _settings_file
    from engine.core.settings.local_edit import write_local_values

    try:
        await asyncio.to_thread(write_local_values, [(("integrations", "automation_git", "enabled"), body.enabled)],
                                _settings_file(), services.settings.paths.data_dir / "settings_backups", "automation-git")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from None
    services.settings.integrations.setdefault("automation_git", {})["enabled"] = body.enabled
    recorded = 0
    if body.enabled:
        rows = await asyncio.to_thread(services.scheduler.tasks.database.query,
                                       "SELECT id FROM scheduled_tasks WHERE skill_id IS NOT NULL")
        for row in rows:
            task = services.scheduler.tasks.get(row["id"])
            owner = services.users.get(task["user_id"]) if task and task.get("user_id") else None
            recorded += bool(await automation_git.keep_version(services, task, owner or access.user, "snapshot"))
    return _git_state(services, recorded)


@router.post("/automations/git/push", dependencies=[Depends(require_owner)], **typed(AutomationPushed))
async def push_automation_git(services: Scheduling = Depends(get_services)):
    try:
        return {"result": await asyncio.to_thread(automation_git.push, services.settings)}
    except automation_git.GitProblem as exc:
        raise HTTPException(status_code=400, detail=msg("The automations could not be sent: {reason}",
                                                        reason=str(exc))) from None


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
    await automation_git.keep_version(services, updated, access.user, "edit")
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
    if task.get("skill_id"):                              # the last version keeps the skill text it ran with
        await automation_git.keep_version(services, task, access.user, "edit")
    result = automations.delete_automation(services, task, delete_skill)
    if result["deleted"] and automation_git.enabled(services.settings):
        await asyncio.to_thread(automation_git.record_quietly, services.settings, task, "",
                                automation_git.author_of(access.user), "delete")
    return result


@router.get("/automations/{task_id}/history", **typed(AutomationHistory))
async def automation_history(task_id: str, access: Access = Depends(get_access),
                             services: ChatAgenda = Depends(get_services)):
    _owned_automation(services, task_id, access.user_id)
    on = automation_git.enabled(services.settings)
    versions = await asyncio.to_thread(automation_git.history, services.settings, task_id) if on else []
    return {"enabled": on, "owner": access.owner, "versions": versions}


class RestoreBody(BaseModel):
    sha: str


@router.post("/automations/{task_id}/restore", **typed(Task))
async def restore_automation(task_id: str, body: RestoreBody, access: Access = Depends(get_access),
                             services: UnattendedRun = Depends(get_services)):
    task = _owned_automation(services, task_id, access.user_id)
    if not automation_git.enabled(services.settings):
        raise HTTPException(status_code=409, detail=msg("The version history of the automations is off"))
    try:
        old = await asyncio.to_thread(automation_git.version, services.settings, task_id, body.sha)
        restored = await automations.update_automation(services, task, access.owner, automation_git.edit_data(old))
    except automation_git.GitProblem as exc:
        raise HTTPException(status_code=400, detail=msg("This version cannot be restored: {reason}",
                                                        reason=str(exc))) from None
    except (AutomationError, ScheduleError, ValueError, PermissionError, KeyError) as exc:
        raise _http_error(exc) from exc
    if restored is None:
        raise HTTPException(status_code=404, detail=msg("Task not found"))
    await automation_git.keep_version(services, restored, access.user, f"restore {body.sha[:8]}")
    return restored
