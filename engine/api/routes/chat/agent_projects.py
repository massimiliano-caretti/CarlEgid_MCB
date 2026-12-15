"""
Projects run by several agents over sessions and days (PC-7.1, engine/agents/projects): the board, the CLI
(`carlegid project`), ACP and VS Code read and act on the same project and task ids here.

  GET    /api/projects/agents                               the caller's projects (newest first)
  POST   /api/projects/agents                               {goal, title?, folder?, conversation_id?, model?,
                                                            permissions?: {mode, tools}, budget?: {seconds, tokens,
                                                            attempts}, plan?: [tasks], run?, long_run?,
                                                            long_run_hours?}: a new project (a long run: A63-01,
                                                            agent.project_long_runs)
  GET    /api/projects/agents/{id}                          the project: tasks, budget, patch, decisions log
  POST   /api/projects/agents/{id}/run                      the coordinator starts (or resumes) the project
  POST   /api/projects/agents/{id}/stop                     the project stops (its running tasks too); a long run
                                                            pauses (Run resumes it within its deadline)
  POST   /api/projects/agents/{id}/cancel                   a long run is cancelled: stopped, never resumed by itself
  POST   /api/projects/agents/{id}/tasks/{task}/stop        one worker stops
  POST   /api/projects/agents/{id}/tasks/{task}/reopen      {note?}: a blocked, failed or stopped task waits again
  POST   /api/projects/agents/{id}/tasks/{task}/rebase      {note?}: "Rebase and retry" a conflict of the patch: the
                                                            later task waits for the earlier one and runs again
  POST   /api/projects/agents/{id}/tasks/{task}/replan      {tasks}: the user's plan replaces that task's branch
  GET    /api/projects/agents/{id}/patch                    the integrated patch: its state, its diff and each
                                                            file's hunks (the ids apply takes)
  POST   /api/projects/agents/{id}/patch                    the patch prepared again from the done tasks
  POST   /api/projects/agents/{id}/checks                   the integration checks of the ready patch run again (on
                                                            exactly the combined change, in a scratch worktree)
  POST   /api/projects/agents/{id}/apply                    {confirm: true, unverified?, hunks?}: the patch written
                                                            into the folder; a patch its checks did not verify only
                                                            with unverified: true (409 otherwise); hunks ({path: [hunk
                                                            ids]}): only those, a part being always unverified
  POST   /api/projects/agents/{id}/undo                     {confirm: true}: the applied patch undone from its
                                                            restore point; the patch is ready again
  POST   /api/projects/agents/{id}/discard                  the patch thrown away
  DELETE /api/projects/agents/{id}                          the project, its log and its saved patch (not while it runs)

Every route is scoped to the caller's account (another account's project is a 404). Running a project, a code folder
and applying a patch use this computer: the owner only, as workflows. Nothing here approves a permission: the workers
run with at most the project's permissions and the chat's policy (a request nobody can answer is refused).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.agent_projects import (AgentProjectApplied, AgentProjectDeleted, AgentProjectList,
                                                 AgentProjectPatch, AgentProjectUndone, AgentProjectView)
from engine.api.dependencies import get_access, get_chat_runner, get_services, owned_conversation
from engine.core.i18n import msg
from engine.core.service_views import AgentJobs, ChatWorkspace, ConversationStorage, SettingsView
from engine.security.auth.access_policy import Access

if TYPE_CHECKING:
    from engine.agents.projects.model import Project
    from engine.agents.projects.store import ProjectStore

router = APIRouter(prefix="/api/projects/agents", tags=["agent projects"])
# engine/agents/projects (and the workflow engine it reuses) is imported by the handlers, on the first request:
# nothing of it at the engine's start-up


class AgentProjectBody(BaseModel):
    goal: str = Field(..., min_length=1, max_length=8000)
    title: str = Field("", max_length=200)
    folder: str = Field("", max_length=1000)
    conversation_id: str = Field("", max_length=64)
    model: str = Field("", max_length=200)
    permissions: dict[str, Any] = Field(default_factory=dict)
    budget: dict[str, int] = Field(default_factory=dict)
    plan: list[dict[str, Any]] | None = Field(None, max_length=40)
    run: bool = False
    long_run: bool = False                  # a long run (A63-01): deadline, checkpoints, resumed after a restart
    long_run_hours: float = Field(0, ge=0, le=24)       # 0 = agent.project_long_run_hours


class AgentNoteBody(BaseModel):
    note: str = Field("", max_length=2000)


class AgentPlanBody(BaseModel):
    tasks: list[dict[str, Any]] = Field(..., min_length=1, max_length=40)


class AgentConfirmBody(BaseModel):
    confirm: bool = False
    unverified: bool = False                # the user applies a patch its checks did not verify, knowingly
    hunks: dict[str, list[str]] | None = Field(None, max_length=200)    # {path: [hunk ids]}: only these (PC-8.13)


def _owner(access: Access) -> None:
    if not access.owner:
        raise HTTPException(status_code=403, detail=msg("Running a project uses this computer: only its owner can"))


def _store(services: ConversationStorage) -> ProjectStore:
    from engine.agents.projects.store import ProjectStore

    store = ProjectStore(services.database)
    if _long_runs_on(services):                         # a long run's progress in the views (A63-01)
        from engine.agents.projects.long_run import LongRunStore

        store.long_runs = LongRunStore(services.database)
    return store


def _long_runs_on(services: SettingsView) -> bool:
    from engine.agents.projects.long_run import enabled

    return enabled(getattr(services, "settings", None))


def _project(store: ProjectStore, project_id: str, access: Access) -> Project:
    from engine.agents.projects import runtime

    project = store.get(project_id, access.user_id)
    if project is None:
        raise HTTPException(status_code=404, detail=msg("Project not found"))
    return runtime.reconcile(store, project)


def _refused(exc: Exception) -> HTTPException:
    problems = getattr(exc, "problems", None)               # a PlanError: what is wrong in the plan
    return HTTPException(status_code=400 if problems else 409, detail="; ".join(problems or [str(exc)]))


@router.get("", **typed(AgentProjectList))
async def list_projects(access: Access = Depends(get_access), services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import views

    from engine.agents.projects import long_run

    store = _store(services)
    listed = {"projects": [views.summary_view(store, project) for project in store.list(access.user_id)]}
    if store.long_runs is not None:                     # off: the answer as before
        settings = getattr(services, "settings", None)
        listed["long_runs"] = {"enabled": True, "default_hours": long_run.default_hours(settings),
                               "max_hours": long_run.MAX_HOURS}
    return listed


@router.post("", **typed(AgentProjectView))
async def create_project(body: AgentProjectBody, access: Access = Depends(get_access),
                         services: AgentJobs = Depends(get_services), runner=Depends(get_chat_runner)):
    from engine.agents.projects import actions, plan, views

    if body.folder or body.run:
        _owner(access)
    if body.long_run and not _long_runs_on(services):
        raise HTTPException(status_code=400, detail=msg("Long runs are off: turn them on in the settings "
                                                        "(agent.project_long_runs)"))
    if body.conversation_id:
        owned_conversation(services, body.conversation_id, access.user_id)   # type: ignore[arg-type]
    try:
        project = actions.create(services, access.user_id, body.model_dump())  # type: ignore[arg-type]
    except (actions.ProjectError, plan.PlanError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    store = _store(services)
    if body.run:
        await _start(services, runner, store, project)
    return views.project_view(store, project)


@router.get("/{project_id}", **typed(AgentProjectView))
async def get_project(project_id: str, access: Access = Depends(get_access),
                      services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import views

    store = _store(services)
    return views.project_view(store, _project(store, project_id, access))


async def _start(services: AgentJobs, runner: Any, store: ProjectStore, project: Project) -> None:
    from engine.agents.projects import runtime

    try:
        await runtime.start(services, runner, store, project)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{project_id}/run", **typed(AgentProjectView))
async def run_project(project_id: str, access: Access = Depends(get_access),
                      services: AgentJobs = Depends(get_services), runner=Depends(get_chat_runner)):
    from engine.agents.projects import views

    _owner(access)
    store = _store(services)
    project = _project(store, project_id, access)
    await _start(services, runner, store, project)
    return views.project_view(store, project)


@router.post("/{project_id}/stop", **typed(AgentProjectView))
async def stop_project(project_id: str, access: Access = Depends(get_access),
                       services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import actions, runtime, views

    store = _store(services)
    project = _project(store, project_id, access)
    if store.long_runs is not None and store.long_runs.get(project.id) is not None:
        await runtime.pause(store, project)             # a long run pauses: Run resumes it in its window
    elif await runtime.stop(project.id):
        store.log(project.id, actions.YOU, "stop", "project stopped")
    return views.project_view(store, store.load(project.id) or project)     # as the stop left it


@router.post("/{project_id}/cancel", **typed(AgentProjectView))
async def cancel_project(project_id: str, access: Access = Depends(get_access),
                         services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import runtime, views

    store = _store(services)
    project = _project(store, project_id, access)
    if store.long_runs is None or not await runtime.pause(store, project, cancel=True):
        raise HTTPException(status_code=409, detail=msg("Only a long run can be cancelled: stop the project instead"))
    return views.project_view(store, store.load(project.id) or project)


@router.post("/{project_id}/tasks/{task_id}/stop", **typed(AgentProjectView))
async def stop_task(project_id: str, task_id: str, access: Access = Depends(get_access),
                    services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import runtime, views

    store = _store(services)
    project = _project(store, project_id, access)
    if not runtime.stop_task(project.id, task_id):
        raise HTTPException(status_code=409, detail=msg("That task is not running"))
    return views.project_view(store, project)


@router.post("/{project_id}/tasks/{task_id}/reopen", **typed(AgentProjectView))
async def reopen_task(project_id: str, task_id: str, body: AgentNoteBody, access: Access = Depends(get_access),
                      services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import actions, views

    store = _store(services)
    project = _project(store, project_id, access)
    try:
        actions.reopen(store, project, task_id, body.note)
    except LookupError:
        raise HTTPException(status_code=404, detail=msg("Task not found")) from None
    except actions.ProjectError as exc:
        raise _refused(exc) from exc
    return views.project_view(store, project)


@router.post("/{project_id}/tasks/{task_id}/rebase", **typed(AgentProjectView))
async def rebase_task(project_id: str, task_id: str, body: AgentNoteBody, access: Access = Depends(get_access),
                      services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import actions, views

    store = _store(services)
    project = _project(store, project_id, access)
    try:
        actions.rebase(services, store, project, task_id, body.note)
    except LookupError:
        raise HTTPException(status_code=404, detail=msg("Task not found")) from None
    except actions.ProjectError as exc:
        raise _refused(exc) from exc
    return views.project_view(store, project)


@router.post("/{project_id}/tasks/{task_id}/replan", **typed(AgentProjectView))
async def replan_task(project_id: str, task_id: str, body: AgentPlanBody, access: Access = Depends(get_access),
                      services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import actions, plan, views

    store = _store(services)
    project = _project(store, project_id, access)
    try:
        actions.replan(store, project, task_id, body.tasks)
    except LookupError:
        raise HTTPException(status_code=404, detail=msg("Task not found")) from None
    except plan.PlanError as exc:
        raise _refused(exc) from exc
    return views.project_view(store, project)


@router.get("/{project_id}/patch", **typed(AgentProjectPatch))
async def project_patch(project_id: str, access: Access = Depends(get_access),
                        services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import integration

    store = _store(services)
    project = _project(store, project_id, access)
    return {"integration": dict(project.integration), "diff": integration.diff(services, project),
            "files": integration.hunks(services, project)}


@router.post("/{project_id}/patch", **typed(AgentProjectPatch))
async def prepare_patch(project_id: str, access: Access = Depends(get_access),
                        services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import actions, integration

    store = _store(services)
    project = _project(store, project_id, access)
    try:
        state = actions.prepare(services, store, project)
    except actions.ProjectError as exc:
        raise _refused(exc) from exc
    return {"integration": state, "diff": integration.diff(services, project)}


@router.post("/{project_id}/apply", **typed(AgentProjectApplied))
async def apply_patch(project_id: str, body: AgentConfirmBody, access: Access = Depends(get_access),
                      services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import actions, views

    _owner(access)
    if not body.confirm:
        raise HTTPException(status_code=400, detail=msg("Applying the patch needs your confirmation"))
    store = _store(services)
    project = _project(store, project_id, access)
    try:
        written = actions.apply(services, store, project, unverified=body.unverified, hunk_ids=body.hunks)
    except actions.ProjectError as exc:
        raise _refused(exc) from exc
    return {"written": written, "project": views.project_view(store, project)}


@router.post("/{project_id}/undo", **typed(AgentProjectUndone))
async def undo_patch(project_id: str, body: AgentConfirmBody, access: Access = Depends(get_access),
                     services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import actions, views

    _owner(access)
    if not body.confirm:
        raise HTTPException(status_code=400, detail=msg("Undoing the applied patch needs your confirmation"))
    store = _store(services)
    project = _project(store, project_id, access)
    try:
        restored = actions.undo(services, store, project)
    except actions.ProjectError as exc:
        raise _refused(exc) from exc
    return {"restored": restored, "project": views.project_view(store, project)}


@router.post("/{project_id}/checks", **typed(AgentProjectView))
async def check_patch(project_id: str, access: Access = Depends(get_access),
                      services: AgentJobs = Depends(get_services)):
    from engine.agents.projects import runtime, views

    _owner(access)
    store = _store(services)
    project = _project(store, project_id, access)
    try:
        await runtime.start_checks(services, store, project)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return views.project_view(store, project)


@router.post("/{project_id}/discard", **typed(AgentProjectView))
async def discard_patch(project_id: str, access: Access = Depends(get_access),
                        services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import actions, views

    store = _store(services)
    project = _project(store, project_id, access)
    try:
        actions.discard(services, store, project)
    except actions.ProjectError as exc:
        raise _refused(exc) from exc
    return views.project_view(store, project)


@router.delete("/{project_id}", **typed(AgentProjectDeleted))
async def delete_project(project_id: str, access: Access = Depends(get_access),
                         services: ChatWorkspace = Depends(get_services)):
    from engine.agents.projects import actions

    store = _store(services)
    project = _project(store, project_id, access)
    try:
        actions.delete(services, store, project)
    except actions.ProjectError as exc:
        raise _refused(exc) from exc
    return {"deleted": True}
