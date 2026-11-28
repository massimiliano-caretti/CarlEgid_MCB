"""
The environments of a chat's code project (T46: .carlegid/environment.yaml, engine/sandbox/environments), for the
Code project dialog. Owner only (they run commands on this computer); the chat must be the caller's own and have a
code folder open.

  GET    /api/chat/{id}/environments                       the file's text, its environments with their state
                                                           (setup cached, secrets missing), what this computer can
                                                           isolate with (detected: podman / docker / bubblewrap)
  PUT    /api/chat/{id}/environments                       {text}: validated, then written (an invalid file: 422)
  POST   /api/chat/{id}/environments/{name}/setup          {force, pull}: runs the setup (cached unless force; pull:
                                                           the person agrees to download a missing base image) and
                                                           answers with its log
  GET    /api/chat/{id}/environments/{name}/log            the last setup log
  PUT    /api/chat/{id}/environments/secrets/{secret}      {value}: stored in the secret store (never answered back)
  DELETE /api/chat/{id}/environments/secrets/{secret}      removed
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.dependencies import current_user_id, get_services, owned_conversation, require_owner
from engine.core.i18n import msg
from engine.api.contracts import typed
from engine.api.contracts.chat_state import ProjectEnvironments
from engine.core.service_views import ConversationStorage, SettingsView

router = APIRouter(prefix="/api", tags=["environments"], dependencies=[Depends(require_owner)])


class EnvironmentText(BaseModel):
    text: str = Field(default="", max_length=64 * 1024)


class SetupRequest(BaseModel):
    force: bool = False
    pull: bool = False


class SecretValue(BaseModel):
    value: str = Field(min_length=1, max_length=16 * 1024)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _project(services: ConversationStorage, conversation_id: str, user_id: str | None) -> Path:
    folder = (owned_conversation(services, conversation_id, user_id).get("code_folder") or "").strip()
    if not folder or not Path(folder).is_dir():
        raise HTTPException(status_code=409, detail=msg("Open a code project in this chat first"))
    return Path(folder)


def _log_dir(services: SettingsView) -> Path:
    return Path(services.settings.paths.data_dir) / "environments" / "logs"


def _isolation(services: SettingsView) -> dict:
    from engine.sandbox.core import detection
    from engine.sandbox.core.container import engine_for

    engine = engine_for(services.settings.agent)
    return {"container_engine": Path(engine).name if engine else "", "bubblewrap": detection.bwrap_works()}


def _state(services: SettingsView, project: Path) -> dict:
    from engine.agents.delegation.container_tasks import secret_store
    from engine.sandbox.core.container import engine_for, image_present
    from engine.sandbox.environments import setup, spec

    state = {"file": str(spec.FILE), "text": "", "environments": [], "error": "", "isolation": _isolation(services)}
    try:
        state["text"] = spec.read_text(project)
        environments = spec.parse_text(state["text"])
    except spec.EnvironmentUnusable as exc:
        state["error"] = str(exc)
        return state
    engine = engine_for(services.settings.agent)
    for environment in environments.values():
        key = setup.setup_key(environment, project)
        if environment.uses_container:
            image = setup.image_tag(environment, project, key) if environment.setup else environment.base
            ready = bool(engine) and image_present(engine, image)
            base_present = bool(engine) and image_present(engine, environment.base)
        else:
            ready = not environment.setup or (setup.cache_folder(environment, project, key) / setup.READY_MARKER).is_file()
            base_present = True
        missing = [name for name in environment.secrets if not secret_store(services, name).source()]
        state["environments"].append({**environment.public(), "key": key, "ready": ready, "base_present": base_present,
                                      "secrets_missing": missing,
                                      "has_log": setup.log_path(_log_dir(services), project, environment).is_file()})
    return state


def _environment(project: Path, name: str):
    from engine.sandbox.environments import spec

    try:
        return spec.find(project, name)
    except spec.EnvironmentUnusable as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from None


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@router.get("/chat/{conversation_id}/environments", **typed(ProjectEnvironments))
async def list_environments(conversation_id: str, user_id: str | None = Depends(current_user_id),
                            services: ConversationStorage = Depends(get_services)):
    return await asyncio.to_thread(_state, services, _project(services, conversation_id, user_id))


@router.put("/chat/{conversation_id}/environments", **typed(ProjectEnvironments))
async def save_environments(conversation_id: str, body: EnvironmentText, user_id: str | None = Depends(current_user_id),
                            services: ConversationStorage = Depends(get_services)):
    from engine.sandbox.environments import spec

    project = _project(services, conversation_id, user_id)
    try:
        spec.save_text(project, body.text)
    except spec.EnvironmentUnusable as exc:
        raise HTTPException(status_code=422, detail=exc.args[0]) from None
    return await asyncio.to_thread(_state, services, project)


@router.post("/chat/{conversation_id}/environments/{name}/setup")
async def run_setup(conversation_id: str, name: str, body: SetupRequest, user_id: str | None = Depends(current_user_id),
                    services: ConversationStorage = Depends(get_services)):
    from engine.agents.delegation import container_tasks
    from engine.sandbox.environments import setup, spec

    project = _project(services, conversation_id, user_id)
    environment = _environment(project, name)
    problem = await asyncio.to_thread(container_tasks.isolation_problem, environment, services.settings.agent)
    if problem:
        raise HTTPException(status_code=409, detail=problem)
    try:
        result = await setup.ensure_setup(environment, project, agent=services.settings.agent, log_dir=_log_dir(services),
                                          runner=container_tasks.SETUP_RUNNER, force=body.force, pull=body.pull)
    except spec.EnvironmentUnusable as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from None
    return result.public()


@router.get("/chat/{conversation_id}/environments/{name}/log")
async def setup_log(conversation_id: str, name: str, user_id: str | None = Depends(current_user_id),
                    services: ConversationStorage = Depends(get_services)):
    from engine.sandbox.environments import setup

    project = _project(services, conversation_id, user_id)
    return {"log": setup.read_log(setup.log_path(_log_dir(services), project, _environment(project, name)), 20000)}


@router.put("/chat/{conversation_id}/environments/secrets/{secret}")
async def store_secret(conversation_id: str, secret: str, body: SecretValue,
                       user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    from engine.agents.delegation.container_tasks import secret_store
    from engine.sandbox.environments.spec import VARIABLE

    _project(services, conversation_id, user_id)
    if not VARIABLE.match(secret):
        raise HTTPException(status_code=422, detail=msg("The secret name {variable} is not valid", variable=secret[:64]))
    try:
        secret_store(services, secret).save(body.value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"name": secret, "stored": True}


@router.delete("/chat/{conversation_id}/environments/secrets/{secret}")
async def delete_secret(conversation_id: str, secret: str, user_id: str | None = Depends(current_user_id),
                        services: ConversationStorage = Depends(get_services)):
    from engine.agents.delegation.container_tasks import secret_store
    from engine.sandbox.environments.spec import VARIABLE

    _project(services, conversation_id, user_id)
    if not VARIABLE.match(secret):
        raise HTTPException(status_code=422, detail=msg("The secret name {variable} is not valid", variable=secret[:64]))
    secret_store(services, secret).delete()
    return {"name": secret, "stored": False}
