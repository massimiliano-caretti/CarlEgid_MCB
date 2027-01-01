"""
Routes of the library: custom agents (agent files + custom assistants), saved prompts and recipes.

Access rules (decided per route, tested in tests/unit/agents/custom/test_agents_routes.py and tests/unit/assistant/scheduler/test_agents_recipes.py):
  GET  /api/agents                       per-user: a network user sees only the custom assistants (the same list the
                                         profiles route already gives everyone); the owner also sees the agent files
                                         of the home folder and of the open project of one of THEIR chats; and every
                                         caller gets `domain_agents`, the built-in domain agents it may use (the
                                         owner-only ones only for the owner or a network user they were opened to),
                                         and the owner `roles`, CarlEgid's callable roles (engine/agents/roles) not
                                         shadowed by one of their own agents
  GET  /api/agents/{name}/export         per-user, same visibility (an agent file of the owner's disk never reaches
                                         a network user)
  POST /api/agents/import                owner only (it creates a custom assistant, like POST /api/profiles)
  POST /api/agents/{name}/eval           owner only: the per-agent evaluation on data/agent_evals/<name>.jsonl, in the
                                         background (engine/agents/custom/agent_eval.py); GET /api/agents/eval/{job}
                                         its progress and result; GET /api/agents/{name}/evals its history
  GET  /api/skill-folders                per-user: the SKILL.md folders of the home and of the open project of one of
                                         the caller's chats; a network user gets an empty list
  /api/prompts...                        per-user: every operation is on the caller's own prompts only
  GET  /api/recipes                      owner only (the recipe files of data/recipes, installed by the packages)
  POST /api/recipes/validate             per-user (parses only, runs nothing)
  POST /api/recipes/run | /start         per-user, but a recipe with checks (they run commands) or a project folder is
                                         the owner's only; a conversation must be the caller's own
  POST /api/recipes/schedule             owner only
  POST /api/graphs/interrupt             per-user, in one of the caller's chats: a pause of a script's graph
                                         (carlegid_sdk.graph, PC-6.2) as a permission dialog of that chat, always
                                         asked; Server-Sent Events: permission_request / permission_resolved, then
                                         graph_decision {allowed, answered, decision, by, content} and done
                                         (engine/agents/recipes/graph_interrupt.py). When the client goes away the
                                         dialog is withdrawn
  GET  /api/graphs/pending               per-user: the caller's own graph pauses waiting for a decision (the web
                                         interface's card, engine/agents/recipes/graph_pauses.py); answered at
                                         POST /api/permissions/{request_id}
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from engine.agents.custom.definition import SOURCE_ASSISTANT, AgentFileError, parse_agent_file, render_agent_file
from engine.agents.custom.saved_prompts import PromptError, render
from engine.agents.custom.turn import enabled as agents_enabled
from engine.agents.custom.turn import library_of
from engine.api.dependencies import current_user_id, get_access, get_chat_runner, get_services, owned_conversation, require_owner
from engine.security.auth.access_policy import Access
from engine.core import stream_events
from engine.core.i18n import msg
from engine.api.contracts.library import (
    AgentEvalHistory, AgentEvalStarted, AgentEvalState, AgentImported, GraphPauses, RecipeFile, RecipeStarted,
    RecipeValidation, SavedPrompt, SavedPromptDetail,
)
from engine.api.contracts.records import Deleted
from engine.api.contracts.system import Agents
from engine.api.contracts import typed
from engine.core.service_views import AgentCatalogue, ChatAgenda, ChatAgents, ChatApprovals, ChatMemory, \
    ConversationStorage, SettingsView, ToolCatalogue, ToolJobs, ToolTurn

router = APIRouter(prefix="/api", tags=["library"])


# --------------------------------------------------------------------------- #
# Custom agents
# --------------------------------------------------------------------------- #

def _project_root(services: ConversationStorage, access: Access, conversation_id: str | None) -> Path | None:
    """The open project of one of the caller's chats (never for a network user)."""
    if access.restricted or not conversation_id:
        return None
    folder = owned_conversation(services, conversation_id, access.user_id).get("code_folder")
    return Path(folder) if folder else None


@router.get("/agents", **typed(Agents))
async def list_agents(conversation_id: str | None = None, access: Access = Depends(get_access),
                      services: ChatAgents = Depends(get_services)):
    from engine.domains.framework import registry as domain_registry

    from engine.agents.specialists.specialists import SPECIALISTS, usable

    from engine.agents.roles import registry as roles

    library = library_of(services)
    root = _project_root(services, access, conversation_id)
    include_files = not access.restricted
    enabled = agents_enabled(services.settings)
    registry = getattr(services, "tools", None)          # one the profile left without its tools: not listed
    agents = library.available(root, include_files)
    return {"enabled": enabled,
            "agents": [d.to_dict() for d in agents],
            # the callable roles (PC-7.3), the owner's only like the agent files; a name of theirs wins
            "roles": roles.menu_entries({d.name for d in agents}) if enabled and include_files else [],
            "errors": library.file_agents(root)[1] if include_files else [],
            # the built-in domain agents this caller may use (the "@" menu lists them after the custom agents)
            "domain_agents": domain_registry.menu_entries(services.settings, access.restricted, access.user_id),
            # the built-in specialists CarlEgid may start by itself (delegate_task): the idle menu of Agents-L lists them
            "built_in": [spec.name for spec in SPECIALISTS.values() if usable(spec, registry)] if enabled else []}


@router.get("/agents/{name}/export")
async def export_agent(name: str, conversation_id: str | None = None, access: Access = Depends(get_access),
                       services: ChatAgents = Depends(get_services)):
    definition = library_of(services).get(name, _project_root(services, access, conversation_id),
                                         include_files=not access.restricted)
    if definition is None:
        raise HTTPException(status_code=404, detail=msg("Agent not found"))
    return Response(render_agent_file(definition), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{definition.name}.md"'})


@router.get("/skill-folders")
async def list_skill_folders(conversation_id: str | None = None, access: Access = Depends(get_access),
                             services: ChatMemory = Depends(get_services)):
    """
    The portable SKILL.md folders (engine/memory/agent_skills.py) of the home and of the open project of one of the
    caller's chats. Per user: a network user gets an empty list (the folders live on the owner's disk).
    """
    from engine.memory import agent_skills

    enabled = agent_skills.enabled(services.settings)
    if access.restricted or not enabled:
        return {"enabled": enabled, "skills": [], "errors": []}
    skills, errors = agent_skills.library_of(services).discover(_project_root(services, access, conversation_id))
    return {"enabled": True, "skills": [skill.to_dict() for skill in skills], "errors": errors}


class AgentImportBody(BaseModel):
    text: str
    overwrite: bool = False


@router.post("/agents/import", dependencies=[Depends(require_owner)], **typed(AgentImported))
async def import_agent(body: AgentImportBody, services: AgentCatalogue = Depends(get_services)):
    """An agent file becomes a custom assistant (the same object); its tools still only restrict."""
    try:
        definition = parse_agent_file(body.text, source=SOURCE_ASSISTANT, fallback_name="agent")
    except AgentFileError as exc:
        raise HTTPException(status_code=400, detail=msg("Agent file not valid: {error}", error=str(exc))) from exc
    profiles = services.profiles
    existing = next((p for p in profiles.list() if p.id == definition.name), None)
    if existing is not None and (existing.builtin or not body.overwrite):
        raise HTTPException(status_code=409, detail=msg("An assistant named {name} already exists", name=definition.name))
    # tools: None = every tool ([] for a profile); () = no tool at all, kept as an allowlist that matches nothing
    tools = [] if definition.tools is None else (list(definition.tools) or ["none"])
    try:
        profile = profiles.upsert(definition.label or definition.name, definition.description, definition.instructions,
                                  dict(definition.options), definition.name, model=definition.model, tools=tools,
                                  starters=list(definition.starters), emoji=definition.emoji,
                                  collection=definition.collection, verification=definition.verification)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return {"assistant": profile.to_dict(), "ignored": list(definition.ignored)}


# --------------------------------------------------------------------------- #
# Saved prompts (personal)
# --------------------------------------------------------------------------- #

class PromptBody(BaseModel):
    name: str = ""
    title: str = ""
    text: str
    description: str = ""


class RestoreBody(BaseModel):
    version: int


class RenderBody(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


def _prompt_or_404(services: AgentCatalogue, prompt_id: str, user_id: str | None) -> dict:
    prompt = services.saved_prompts.get(prompt_id, user_id)
    if prompt is None:
        raise HTTPException(status_code=404, detail=msg("Prompt not found"))
    return prompt


@router.get("/prompts", **typed(list[SavedPrompt]))
async def list_prompts(user_id: str | None = Depends(current_user_id), services: AgentCatalogue = Depends(get_services)):
    return services.saved_prompts.list(user_id)


@router.get("/prompts/{prompt_id}", **typed(SavedPromptDetail))
async def get_prompt(prompt_id: str, user_id: str | None = Depends(current_user_id),
                     services: AgentCatalogue = Depends(get_services)):
    return _prompt_or_404(services, prompt_id, user_id)


@router.post("/prompts", **typed(SavedPromptDetail))
async def create_prompt(body: PromptBody, user_id: str | None = Depends(current_user_id),
                        services: AgentCatalogue = Depends(get_services)):
    try:
        return services.saved_prompts.save(user_id, body.name, body.text, body.title, body.description)
    except PromptError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.put("/prompts/{prompt_id}", **typed(SavedPromptDetail))
async def update_prompt(prompt_id: str, body: PromptBody, user_id: str | None = Depends(current_user_id),
                        services: AgentCatalogue = Depends(get_services)):
    _prompt_or_404(services, prompt_id, user_id)
    try:
        return services.saved_prompts.save(user_id, body.name, body.text, body.title, body.description, prompt_id=prompt_id)
    except PromptError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.post("/prompts/{prompt_id}/restore", **typed(SavedPromptDetail))
async def restore_prompt(prompt_id: str, body: RestoreBody, user_id: str | None = Depends(current_user_id),
                         services: AgentCatalogue = Depends(get_services)):
    _prompt_or_404(services, prompt_id, user_id)
    try:
        return services.saved_prompts.restore(prompt_id, user_id, body.version)
    except PromptError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.post("/prompts/{prompt_id}/render")
async def render_prompt(prompt_id: str, body: RenderBody, user_id: str | None = Depends(current_user_id),
                        services: AgentCatalogue = Depends(get_services)):
    prompt = _prompt_or_404(services, prompt_id, user_id)
    try:
        return {"text": render(prompt["text"], body.values)}
    except PromptError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.delete("/prompts/{prompt_id}", **typed(Deleted))
async def delete_prompt(prompt_id: str, user_id: str | None = Depends(current_user_id),
                        services: AgentCatalogue = Depends(get_services)):
    return {"deleted": services.saved_prompts.delete(prompt_id, user_id)}


# --------------------------------------------------------------------------- #
# Recipes
# --------------------------------------------------------------------------- #

class RecipeBody(BaseModel):
    recipe: str                                            # the YAML text
    params: dict[str, Any] = Field(default_factory=dict)
    conversation_id: str | None = None                     # continue in this chat (the caller's own)
    project_folder: str | None = None                      # open project of the run (owner only)
    model: str | None = None
    language: str | None = None


class ScheduleRecipeBody(RecipeBody):
    title: str = ""
    schedule_type: str
    schedule: dict[str, Any] = Field(default_factory=dict)


def _parse(text: str):
    from engine.agents.recipes.recipe import RecipeError, parse_recipe

    try:
        return parse_recipe(text)
    except RecipeError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


def _prepare_run(body: RecipeBody, access: Access, services: ConversationStorage):
    """(rendered recipe, project folder) after the access rules; HTTP errors otherwise."""
    from engine.agents.recipes.recipe import RecipeError, render

    recipe = _parse(body.recipe)
    if access.restricted and recipe.runs_commands:            # also the checks of its inline sub-recipes
        raise HTTPException(status_code=403, detail=msg("Recipe checks run commands: only the owner of CarlEgid can run them"))
    if access.restricted and any(sub.path for sub in recipe.sub_recipes):
        raise HTTPException(status_code=403, detail=msg("Sub-recipe files are reserved for the owner of CarlEgid"))
    folder = None
    if body.project_folder:
        if access.restricted:
            raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))
        folder = Path(body.project_folder).expanduser()
        if not folder.is_dir():
            raise HTTPException(status_code=400, detail=msg("Folder not found: {path}", path=str(folder)))
        folder = folder.resolve()
    if body.conversation_id:
        owned_conversation(services, body.conversation_id, access.user_id)
    try:
        return render(recipe, body.params), folder
    except RecipeError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


RECIPES_DIR_NAME = "recipes"            # data/recipes/<name>.yaml (where the packages install the recipes)
MAX_LISTED_RECIPES = 200


@router.get("/recipes", dependencies=[Depends(require_owner)], **typed(list[RecipeFile]))
async def list_recipes(services: SettingsView = Depends(get_services)):
    """The recipe files of data/recipes (owner only: files of the owner's data folder), with their text."""
    from engine.agents.recipes.recipe import RecipeError, parse_recipe

    folder = services.settings.paths.data_dir / RECIPES_DIR_NAME
    items = []
    for file in sorted(folder.glob("*.y*ml"))[:MAX_LISTED_RECIPES] if folder.is_dir() else []:
        try:
            text = file.read_text(encoding="utf-8")
            recipe = parse_recipe(text)
            items.append({"file": file.name, "title": recipe.title, "description": recipe.description, "text": text})
        except (OSError, RecipeError) as exc:
            items.append({"file": file.name, "error": str(exc)})
    return items


@router.post("/recipes/validate", **typed(RecipeValidation))
async def validate_recipe(body: RecipeBody, services: ToolCatalogue = Depends(get_services)):
    """The recipe as CarlEgid reads it: parameters, extensions (mapped or not), checks and what is not supported."""
    from engine.agents.recipes.recipe import validation

    return validation(_parse(body.recipe), services.tools.all())


@router.post("/recipes/run")
async def run_recipe_stream(body: RecipeBody, access: Access = Depends(get_access),
                            services: ToolTurn = Depends(get_services), runner=Depends(get_chat_runner)):
    """The recipe run as a stream of chat events (the CLI: carlegid run --recipe)."""
    from engine.agents.recipes.runner import run_recipe

    rendered, folder = _prepare_run(body, access, services)
    stream = run_recipe(runner, services, rendered, user_id=access.user_id,
                        user_display_name=access.user["display_name"] if access.user else None,
                        restricted=access.restricted, conversation_id=body.conversation_id, project_folder=folder,
                        model=body.model, language=body.language)
    return StreamingResponse(stream, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/recipes/start", **typed(RecipeStarted))
async def start_recipe(body: RecipeBody, access: Access = Depends(get_access),
                       services: ToolJobs = Depends(get_services), runner=Depends(get_chat_runner)):
    """The recipe run in the background (web UI): the chat opens and follows its turns."""
    from engine.agents.recipes.runner import run_recipe

    rendered, folder = _prepare_run(body, access, services)
    conversation_id = body.conversation_id or services.conversations.create_conversation(
        title=f"📜 {rendered.recipe.title}"[:120], user_id=access.user_id, model=body.model)["id"]

    async def work(progress) -> None:
        async for sse in run_recipe(runner, services, rendered, user_id=access.user_id,
                                    user_display_name=access.user["display_name"] if access.user else None,
                                    restricted=access.restricted, conversation_id=conversation_id,
                                    project_folder=folder, model=body.model, language=body.language):
            event = json.loads(sse[len("data: "):])
            if event.get("type") == "status":            # shown in the Activity panel next to the job
                await progress(str(event.get("text") or ""))

    services.scheduler.start_background_job(rendered.recipe.title, "recipe", access.user_id, work)
    return {"conversation_id": conversation_id}


@router.post("/recipes/schedule", dependencies=[Depends(require_owner)])
async def schedule_recipe(body: ScheduleRecipeBody, access: Access = Depends(get_access),
                          services: ChatAgenda = Depends(get_services)):
    from engine.assistant.scheduler.schedule_rules import ScheduleError

    rendered, folder = _prepare_run(body, access, services)            # validated now, rendered again at each run
    automation = {"recipe_params": {k: str(v) for k, v in body.params.items()}, "recipe_folder": str(folder or "")}
    try:
        return services.scheduler.tasks.create(access.user_id, body.title or rendered.recipe.title, "recipe", body.recipe,
                                               body.schedule_type, body.schedule, automation=automation,
                                               allow_recipe=True)
    except (ScheduleError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


# --------------------------------------------------------------------------- #
# Graph interrupts: a script's graph paused for the person's decision (PC-6.2)
# --------------------------------------------------------------------------- #

class GraphInterruptBody(BaseModel):
    conversation_id: str
    graph: str = Field(min_length=1, max_length=120)
    run_id: str = Field(min_length=1, max_length=64)
    node: str = Field(min_length=1, max_length=120)
    when: Literal["before", "after"] = "before"
    question: str = Field(default="", max_length=2000)
    state: dict[str, Any] = Field(default_factory=dict)
    editable: list[str] = Field(default_factory=list, max_length=50)
    types: dict[str, Any] = Field(default_factory=dict)     # editable key -> JSON Schema (the web card's form)


@router.post("/graphs/interrupt")
async def graph_interrupt(body: GraphInterruptBody, access: Access = Depends(get_access),
                          services: ChatApprovals = Depends(get_services)):
    """The pause as a permission dialog of the caller's chat; the stream ends with the decision (or none)."""
    from engine.agents.recipes import graph_interrupt as interrupt

    conversation = owned_conversation(services, body.conversation_id, access.user_id)
    if len(json.dumps(body.state, ensure_ascii=False, default=str)) > interrupt.MAX_STATE_CHARS or \
            len(json.dumps(body.types, ensure_ascii=False, default=str)) > interrupt.MAX_TYPES_CHARS:
        raise HTTPException(status_code=413, detail=msg("Payload too large"))
    arguments = interrupt.dialog_arguments(body.graph, body.run_id, body.node, body.when, body.question, body.state,
                                           [str(name)[:120] for name in body.editable], body.types)

    async def events():
        queue: asyncio.Queue = asyncio.Queue()

        async def emit(event) -> None:
            await queue.put(event)

        async def decide():
            try:
                return await interrupt.decide(services, conversation["id"], access.user_id, arguments, emit)
            finally:
                await queue.put(None)

        decision = asyncio.create_task(decide())
        try:
            while (event := await queue.get()) is not None:
                yield event.to_sse()
            yield decision.result().to_sse()
            yield stream_events.done().to_sse()
        finally:
            if not decision.done():
                decision.cancel()                               # client gone: the pending dialog is withdrawn

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/graphs/pending", **typed(GraphPauses))
async def graph_pauses(access: Access = Depends(get_access), services: ChatApprovals = Depends(get_services)):
    """The caller's graph pauses waiting for a decision (the web interface's card; answered at /api/permissions)."""
    from engine.agents.recipes import graph_pauses as pauses

    return {"pauses": pauses.pending(services, access.user_id)}


# --------------------------------------------------------------------------- #
# The per-agent evaluation (MCP plan block D)
# --------------------------------------------------------------------------- #

@router.post("/agents/{name}/eval", dependencies=[Depends(require_owner)], **typed(AgentEvalStarted))
async def start_agent_eval(name: str, access: Access = Depends(get_access), services: ToolTurn = Depends(get_services)):
    from engine.agents.custom import agent_eval

    try:
        return {"job": agent_eval.start(services, name, access.user_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/agents/eval/{job}", dependencies=[Depends(require_owner)], **typed(AgentEvalState))
async def agent_eval_state(job: str):
    from engine.agents.custom import agent_eval

    found = agent_eval.state(job)
    if found is None:
        raise HTTPException(status_code=404, detail="no such evaluation")
    return found


@router.get("/agents/{name}/evals", dependencies=[Depends(require_owner)], **typed(AgentEvalHistory))
async def agent_eval_history(name: str, services: SettingsView = Depends(get_services)):
    from engine.agents.custom import agent_eval

    try:
        return {"evaluations": agent_eval.history(services.settings, name)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
