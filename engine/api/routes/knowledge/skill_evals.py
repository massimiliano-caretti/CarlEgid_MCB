"""
The Skill Creator's evaluation routes (SKC-2, engine/memory/skill_evals/), owner only. A skill is named by the path of
its SKILL.md as the discovery found it (conversation_id: one of the owner's chats, whose open project is looked in too).
Every run, grade, draft or comparison starts from one of these calls (the owner's click), one job at a time.

  GET  /api/skill-evals/overview?path=&conversation_id=   the skill, its cases, iterations, queries, job, models
  PUT  /api/skill-evals/case            {path, case}       writes evals/<case>/ (the skill folder must be editable)
  POST /api/skill-evals/case/remove     {path, name, confirm}   removes evals/<name>/ (428 until confirmed)
  POST /api/skill-evals/runs            {path, cases, repetitions, model, baseline, iteration}   the runs' job
  GET  /api/skill-evals/job             the job running or the last one;  POST /api/skill-evals/job/cancel
  GET  /api/skill-evals/iteration?path=&number=            one iteration for the review page
  GET  /api/skill-evals/file?path=&iteration=&case=&config=&run=&name=   one output file of a run
  PUT  /api/skill-evals/feedback        {path, iteration, case, text}    the owner's note on a case
  POST /api/skill-evals/improve         {path, iteration, model}         the model drafts a new SKILL.md (job)
  POST /api/skill-evals/improve/apply   {path, description, body, base_hash, confirm}   saved through the skills
                                        editor (428 until confirmed, 409 when the file changed); a new iteration
  POST /api/skill-evals/compare         {path, case, a: {iteration, config}, b: {...}, model}   blind judge (job)
  POST /api/skill-evals/queries/generate {path, model, count}   the model writes trigger queries (job)
  PUT  /api/skill-evals/queries         {path, queries}   the owner's reviewed queries
  POST /api/skill-evals/triggers/measure  {path, description, criterion}   accuracy on the real trigger, embeddings only
  POST /api/skill-evals/triggers/optimize {path, model, rounds, criterion}  the description loop (job)
  GET  /api/skill-evals/package?path=   the .skill archive (the folder at the root of the zip)

agent.skill_evals off: 404 everywhere. The engine package is imported at the first call, never at start.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from engine.agents.chat.runner import ChatRunner
from engine.api.contracts import typed
from engine.api.contracts.skill_evals import (
    SkillEvalApplied,
    SkillEvalCase,
    SkillEvalFeedback,
    SkillEvalIteration,
    SkillEvalJob,
    SkillEvalMeasure,
    SkillEvalOverview,
    SkillEvalQueries,
    SkillEvalRemoved,
)
from engine.api.dependencies import get_chat_runner, get_services, owned_conversation, require_owner
from engine.core.i18n import msg
from engine.core.service_views import TurnServices  # resolved at runtime: FastAPI reads the annotations
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/skill-evals", tags=["memory"], dependencies=[Depends(require_owner)])


class Ref(BaseModel):
    path: str
    conversation_id: str | None = None


class CaseBody(Ref):
    case: dict


class RemoveBody(Ref):
    name: str
    confirm: bool = False


class RunsBody(Ref):
    cases: list[str] = Field(default_factory=list)
    repetitions: int = 0
    model: str = ""
    baseline: str = "without_skill"
    iteration: int | None = None


class FeedbackBody(Ref):
    iteration: int
    case: str
    text: str = ""


class ImproveBody(Ref):
    iteration: int
    model: str = ""


class ApplyBody(Ref):
    description: str = ""
    body: str | None = None
    base_hash: str = ""
    confirm: bool = False


class Side(BaseModel):
    iteration: int
    config: str


class CompareBody(Ref):
    case: str
    a: Side
    b: Side
    model: str = ""


class GenerateBody(Ref):
    model: str = ""
    count: int = 20


class QueriesBody(Ref):
    queries: list[dict]


class MeasureBody(Ref):
    description: str = ""
    criterion: str = "listed"


class OptimizeBody(Ref):
    model: str = ""
    rounds: int = 5
    criterion: str = "listed"


def _enabled(services: TurnServices) -> None:
    if not getattr(services.settings.agent, "skill_evals", True):
        raise HTTPException(status_code=404, detail=msg("The Skill Creator's evaluations are off (agent.skill_evals)"))


def _project_root(services: TurnServices, access: Access, conversation_id: str | None) -> Path | None:
    if not conversation_id:
        return None
    folder = owned_conversation(services, conversation_id, access.user_id).get("code_folder")
    return Path(folder) if folder else None


def _target(services: TurnServices, access: Access, path: str, conversation_id: str | None):
    from engine.memory.skill_editor.editor import EditorError
    from engine.memory.skill_evals import target

    _enabled(services)
    try:
        return target.locate(services, path, _project_root(services, access, conversation_id))
    except EditorError as error:
        raise HTTPException(status_code=error.status, detail=error.message) from error


def _editable(found: Any) -> None:
    if not found.editable:
        raise HTTPException(status_code=403, detail=msg("This skill is read-only (a plugin's or a built-in one)"))


def _chat_running(runner: ChatRunner):
    return lambda: bool(runner.active_conversations())


async def _models(services: TurnServices, conversation_id: str | None, access: Access) -> tuple[list[str], str]:
    """The local chat models with tools, and the default: the chat's model, else the configured one."""
    from engine.llm.catalogue.model_registry import runs_locally

    try:
        found = await services.models.list_models()
    except Exception:                                   # no model server: the page still opens
        found = []
    names = sorted({m.name for m in found if m.has_tools and (runs_locally(m) or getattr(m, "stays_local", False))})
    default = ""
    if conversation_id:
        default = str(owned_conversation(services, conversation_id, access.user_id).get("model") or "")
    return names, default or services.settings.ollama.default_model


def _grader(services: TurnServices, model: str) -> str:
    return str(getattr(services.settings.agent, "skill_evals_grader_model", "") or "") or model


def _start(kind: str, name: str, work, total: int = 0) -> dict:
    from engine.memory.skill_evals import jobs

    try:
        return {"job": jobs.start(kind, name, work, total=total)}
    except jobs.JobBusy as exc:
        raise HTTPException(status_code=409, detail=msg("A Skill Creator job is running: wait for it or cancel it")) \
            from exc


def _iteration(root: Path, number: int) -> None:
    from engine.memory.skill_evals import workspace

    if number not in workspace.iterations(root):
        raise HTTPException(status_code=404, detail=msg("Iteration not found"))


@router.get("/overview", **typed(SkillEvalOverview))
async def overview(path: str, conversation_id: str | None = None, access: Access = Depends(require_owner),
                   services: TurnServices = Depends(get_services)):
    from engine.memory.skill_evals import review

    found = _target(services, access, path, conversation_id)
    models, default = await _models(services, conversation_id, access)
    return await asyncio.to_thread(review.overview, found, found.root(services.settings), services.settings, models,
                                   default)


@router.put("/case", **typed(SkillEvalCase))
async def save_case(body: CaseBody, access: Access = Depends(require_owner), services: TurnServices = Depends(get_services)):
    from engine.memory.skill_evals import cases

    found = _target(services, access, body.path, body.conversation_id)
    _editable(found)
    try:
        return {"case": await asyncio.to_thread(cases.write_case, found.folder, body.case, found.name)}
    except cases.CaseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/case/remove", **typed(SkillEvalRemoved))
async def remove_case(body: RemoveBody, access: Access = Depends(require_owner), services: TurnServices = Depends(get_services)):
    from engine.memory.skill_evals import cases

    found = _target(services, access, body.path, body.conversation_id)
    _editable(found)
    if not body.confirm:
        raise HTTPException(status_code=428, detail=msg("Removing the test case {name} needs your confirmation",
                                                        name=body.name))
    return {"removed": await asyncio.to_thread(cases.remove_case, found.folder, body.name)}


@router.post("/runs", **typed(SkillEvalJob))
async def start_runs(body: RunsBody, access: Access = Depends(require_owner), services: TurnServices = Depends(get_services),
                     runner: ChatRunner = Depends(get_chat_runner)):
    from engine.memory.skill_evals import cases, jobs, review, runs

    found = _target(services, access, body.path, body.conversation_id)
    if jobs.running():
        raise HTTPException(status_code=409, detail=msg("A Skill Creator job is running: wait for it or cancel it"))
    settings = review.settings_of(services.settings)
    _, default = await _models(services, body.conversation_id, access)
    model = body.model.strip() or default
    chosen = cases.runnable(cases.load_cases(found.folder, found.name)["cases"], body.cases)
    try:
        plan = runs.make_plan(found, found.root(services.settings), chosen, iteration=body.iteration,
                              baseline=body.baseline, repetitions=body.repetitions or settings["repetitions"],
                              model=model, grader_model=_grader(services, model), max_steps=settings["max_steps"],
                              timeout_s=settings["run_timeout_s"], computer_access=settings["computer_access"])
    except runs.PlanError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def work(progress: dict, stopping: asyncio.Event) -> dict:
        return await runs.run_iteration(services, found, plan, progress, stopping, _chat_running(runner),
                                        user_id=access.user_id)

    return _start("runs", found.name, work, len(plan.cases) * len(plan.configs) * plan.repetitions)


@router.get("/job", **typed(SkillEvalJob))
async def job_state():
    from engine.memory.skill_evals import jobs

    return {"job": jobs.state()}


@router.post("/job/cancel", **typed(SkillEvalJob))
async def job_cancel():
    from engine.memory.skill_evals import jobs

    jobs.cancel()
    return {"job": jobs.state()}


@router.get("/iteration", **typed(SkillEvalIteration))
async def iteration(path: str, number: int, conversation_id: str | None = None, access: Access = Depends(require_owner),
                    services: TurnServices = Depends(get_services)):
    from engine.memory.skill_evals import review

    found = _target(services, access, path, conversation_id)
    view = await asyncio.to_thread(review.iteration_view, found, found.root(services.settings), number)
    if view is None:
        raise HTTPException(status_code=404, detail=msg("Iteration not found"))
    return view


@router.get("/file")
async def run_file(path: str, iteration: int, case: str, config: str, name: str, run: str = "",
                   conversation_id: str | None = None, access: Access = Depends(require_owner),
                   services: TurnServices = Depends(get_services)):
    from engine.memory.skill_evals import review

    found = _target(services, access, path, conversation_id)
    file = review.file_path(found.root(services.settings), iteration, case, config, run, name)
    if file is None:
        raise HTTPException(status_code=404, detail=msg("File not found"))
    # served as an attachment-safe type: an SVG or HTML output never runs as a page of CarlEgid
    kind = "image/png" if file.suffix.lower() == ".png" else "image/jpeg" if file.suffix.lower() in (".jpg", ".jpeg") \
        else "image/gif" if file.suffix.lower() == ".gif" else "image/webp" if file.suffix.lower() == ".webp" \
        else "application/octet-stream"
    return FileResponse(file, media_type=kind, filename=file.name,
                        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})


@router.put("/feedback", **typed(SkillEvalFeedback))
async def save_feedback(body: FeedbackBody, access: Access = Depends(require_owner),
                        services: TurnServices = Depends(get_services)):
    from engine.memory.skill_evals import workspace

    found = _target(services, access, body.path, body.conversation_id)
    root = found.root(services.settings)
    _iteration(root, body.iteration)
    if workspace.inside(workspace.iteration_dir(root, body.iteration), body.case) is None:
        raise HTTPException(status_code=400, detail=msg("Unknown test case"))
    notes = workspace.save_feedback(workspace.iteration_dir(root, body.iteration), body.case, body.text)
    return {"feedback": notes}


@router.post("/improve", **typed(SkillEvalJob))
async def start_improve(body: ImproveBody, access: Access = Depends(require_owner), services: TurnServices = Depends(get_services),
                        runner: ChatRunner = Depends(get_chat_runner)):
    from engine.memory.skill_evals import improve, jobs
    from engine.memory.skill_evals.model_ask import asker

    found = _target(services, access, body.path, body.conversation_id)
    _editable(found)
    root = found.root(services.settings)
    _iteration(root, body.iteration)
    model = _grader(services, body.model.strip() or (await _models(services, body.conversation_id, access))[1])

    async def work(progress: dict, stopping: asyncio.Event) -> dict:
        await jobs.wait_turn(services, _chat_running(runner), progress, stopping)
        progress["current"] = "drafting"
        return await improve.draft(found, root, body.iteration, asker(services), model)

    return _start("improve", found.name, work, 1)


def _apply(services: TurnServices, access: Access, body: ApplyBody, fields: dict) -> dict:
    from engine.memory.skill_editor.editor import EditorError
    from engine.memory.skill_evals import improve

    found = _target(services, access, body.path, body.conversation_id)
    _editable(found)
    try:
        return improve.apply(services, found, found.root(services.settings), fields, base_hash=body.base_hash,
                             confirm=body.confirm, user_id=access.user_id, actor=access.user_id or "owner")
    except EditorError as error:
        raise HTTPException(status_code=error.status, detail=error.message) from error


@router.post("/improve/apply", **typed(SkillEvalApplied))
async def apply_improvement(body: ApplyBody, access: Access = Depends(require_owner),
                            services: TurnServices = Depends(get_services)):
    if body.body is None or not body.body.strip():
        raise HTTPException(status_code=400, detail=msg("The improved instructions are empty"))
    return _apply(services, access, body, {"description": body.description, "body": body.body})


@router.post("/compare", **typed(SkillEvalJob))
async def start_compare(body: CompareBody, access: Access = Depends(require_owner), services: TurnServices = Depends(get_services),
                        runner: ChatRunner = Depends(get_chat_runner)):
    from engine.memory.skill_evals import cases, improve, jobs
    from engine.memory.skill_evals.model_ask import asker

    found = _target(services, access, body.path, body.conversation_id)
    root = found.root(services.settings)
    for side in (body.a, body.b):
        _iteration(root, side.iteration)
    case = next((c for c in cases.load_cases(found.folder, found.name)["cases"] if c["name"] == body.case),
                {"name": body.case, "prompt": "", "expected_outcome": ""})
    model = _grader(services, body.model.strip() or (await _models(services, body.conversation_id, access))[1])

    async def work(progress: dict, stopping: asyncio.Event) -> dict:
        await jobs.wait_turn(services, _chat_running(runner), progress, stopping)
        progress["current"] = body.case
        return await improve.compare(root, case, body.a.model_dump(), body.b.model_dump(), asker(services), model)

    return _start("compare", found.name, work, 1)


@router.post("/queries/generate", **typed(SkillEvalJob))
async def generate_queries(body: GenerateBody, access: Access = Depends(require_owner),
                           services: TurnServices = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    from engine.memory.skill_evals import jobs, optimize
    from engine.memory.skill_evals.model_ask import asker

    found = _target(services, access, body.path, body.conversation_id)
    root = found.root(services.settings)
    model = _grader(services, body.model.strip() or (await _models(services, body.conversation_id, access))[1])

    async def work(progress: dict, stopping: asyncio.Event) -> dict:
        await jobs.wait_turn(services, _chat_running(runner), progress, stopping)
        progress["current"] = "queries"
        queries = await optimize.generate_queries(found, asker(services), model, max(8, min(int(body.count), 40)))
        return {"queries": optimize.save_queries(root, queries)}

    return _start("queries", found.name, work, 1)


@router.put("/queries", **typed(SkillEvalQueries))
async def save_queries(body: QueriesBody, access: Access = Depends(require_owner), services: TurnServices = Depends(get_services)):
    from engine.memory.skill_evals import optimize

    found = _target(services, access, body.path, body.conversation_id)
    return {"queries": optimize.save_queries(found.root(services.settings), body.queries)}


@router.post("/triggers/measure", **typed(SkillEvalMeasure))
async def measure(body: MeasureBody, access: Access = Depends(require_owner), services: TurnServices = Depends(get_services)):
    from engine.memory.skill_evals import improve, optimize, triggers

    found = _target(services, access, body.path, body.conversation_id)
    if found.skill is None:
        raise HTTPException(status_code=400, detail=msg("The skill file cannot be used: fix it first"))
    queries = optimize.load_queries(found.root(services.settings))
    if not queries:
        raise HTTPException(status_code=400, detail=msg("Write or generate the trigger queries first"))
    description = improve.clean_description(body.description) or found.skill.description
    prepared = await triggers.prepare(services, found, queries, access.user_id)
    result = (await triggers.measure(services, prepared, [description], body.criterion))[0]
    return {**result, "notes": prepared.notes}


@router.post("/triggers/optimize", **typed(SkillEvalJob))
async def start_optimize(body: OptimizeBody, access: Access = Depends(require_owner),
                         services: TurnServices = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    from engine.memory.skill_evals import jobs, optimize
    from engine.memory.skill_evals.model_ask import asker

    found = _target(services, access, body.path, body.conversation_id)
    queries = optimize.load_queries(found.root(services.settings))
    if len(queries) < 4:
        raise HTTPException(status_code=400, detail=msg("Write or generate the trigger queries first"))
    model = _grader(services, body.model.strip() or (await _models(services, body.conversation_id, access))[1])

    async def work(progress: dict, stopping: asyncio.Event) -> dict:
        async def on_round(label: str) -> None:
            await jobs.wait_turn(services, _chat_running(runner), progress, stopping)
            progress["current"] = label
            progress["done"] = min(progress["done"] + 1, progress["total"])

        return await optimize.optimize(services, found, queries, asker(services), model, user_id=access.user_id,
                                       rounds=body.rounds, criterion=body.criterion, on_round=on_round)

    return _start("optimize", found.name, work, max(1, min(int(body.rounds), optimize.MAX_ROUNDS)) + 1)


@router.post("/triggers/apply", **typed(SkillEvalApplied))
async def apply_description(body: ApplyBody, access: Access = Depends(require_owner),
                            services: TurnServices = Depends(get_services)):
    if not body.description.strip():
        raise HTTPException(status_code=400, detail=msg("The description is needed"))
    return _apply(services, access, body, {"description": body.description})


@router.get("/package")
async def package(path: str, conversation_id: str | None = None, access: Access = Depends(require_owner),
                  services: TurnServices = Depends(get_services)):
    from engine.memory.skill_editor import creator, editor

    found = _target(services, access, path, conversation_id)
    try:                                                  # the one standard export (SKC-1): strict, secrets redacted
        name, data = await asyncio.to_thread(creator.export_archive, str(found.folder / "SKILL.md"))
    except editor.EditorError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}.skill"'})
