"""
PC-5.3, the evaluation gate of the Training page (interface/js/components/training_gate.js), owner only: after a run,
the base and the tuned model answer the same held-out prompts and the cases of one benchmark the owner picks, a judge
model compares each pair in both orders, and a verdict (better / not better / inconclusive, with its numbers and the
samples judged) is written to <run>/eval_gate.json (engine/domains/science/mlresearch/training/gate_*.py). Export and
Hub publishing of the run are then offered only with a "better" verdict (training.py export, model_hub.py publish:
423 otherwise, unless the page sends `anyway` after its confirmation). The modules load at the first call.

  GET  /api/training/gates                    the verdict of every run that has one, the gate running (or the last
                                              one), the settings; with mlresearch.training_gate_auto on it also starts
                                              the gate of the newest finished run that has none (its three models
                                              known, no chat turn running): the only automatic start
  GET  /api/training/gate/catalog             the models a gate can compare, the benchmarks, the settings
  POST /api/training/gate/stop                stops the gate running (the answer in progress ends; no verdict)
  GET  /api/training/runs/{handle}/gate       the run's record with its samples, the export lock, the models proposed
  POST /api/training/runs/{handle}/gate {base_model, tuned_model, judge_model, source, benchmark, prompts, confirm}
                                              428 without confirm (what would run, the estimate); 409 while a chat turn
                                              runs, a training run holds the GPU or another gate runs; 400 for a
                                              model missing or twice, no held-out prompt, an unknown benchmark
"""

from __future__ import annotations

import asyncio
import importlib

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.agents.chat.runner import ChatRunner
from engine.api.contracts import typed
from engine.api.contracts.training import TrainingGateCatalog, TrainingGateJob, TrainingGates, TrainingGateView
from engine.api.dependencies import get_chat_runner, get_services, require_owner
from engine.core.service_views import ModelAccess
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/training", tags=["training"], dependencies=[Depends(require_owner)])
PACKAGE = "engine.domains.science.mlresearch.training"


class GateBody(BaseModel):
    base_model: str = ""
    tuned_model: str = ""
    judge_model: str = ""
    source: str = "holdout"
    benchmark: str = "smoke"
    prompts: int = 24
    confirm: bool = False


def _module(name: str):
    return importlib.import_module(f"{PACKAGE}.{name}")


def _chat_running(runner: ChatRunner):
    return lambda: bool(runner.active_conversations())


async def _models(services: ModelAccess) -> list:
    return _module("gate_job").gate_models(await services.models.list_models())


def _run_dir(services: ModelAccess, handle: str):
    run_dir, refusal = _module("gate_page").run_dir_of(services.settings, handle)
    if run_dir is None:
        raise HTTPException(status_code=404, detail=refusal)
    return run_dir


@router.get("/gates", **typed(TrainingGates))
async def gates(access: Access = Depends(require_owner), services: ModelAccess = Depends(get_services),
                runner: ChatRunner = Depends(get_chat_runner)):
    page, job = _module("gate_page"), _module("gate_job")
    settings = page.settings_of(services.settings)
    started = ""
    if settings["auto"] and not job.running() and not runner.active_conversations():
        candidate = await asyncio.to_thread(page.auto_candidate, services, await _models(services))
        if candidate is not None:
            run_dir, chosen = candidate
            request = job.GateRequest(chosen["base"], chosen["tuned"], chosen["judge"], "holdout",
                                      settings["benchmark"], settings["prompts"])
            sources = await asyncio.to_thread(_module("gate_samples").source_counts, services.settings, run_dir)
            if not sources["holdout"]:
                request.source = "eval"
            try:
                prepared = await job.check(services, run_dir, request, _chat_running(runner))
                job.start(services, run_dir, request, prepared, _chat_running(runner), access.user_id)
                started = run_dir.name
            except job.Refused:                    # not now (a model missing, nothing held out): the page asks again
                pass
    return {"gates": await asyncio.to_thread(page.summaries, services.settings), "job": job.state(),
            "settings": settings, "started": started}


@router.get("/gate/catalog", **typed(TrainingGateCatalog))
async def gate_catalog(services: ModelAccess = Depends(get_services)):
    page = _module("gate_page")
    models, benchmarks = await asyncio.gather(_models(services),
                                              asyncio.to_thread(_module("gate_samples").benchmarks))
    return {"models": page.model_rows(models), "benchmarks": benchmarks,
            "settings": page.settings_of(services.settings)}


@router.post("/gate/stop", **typed(TrainingGateJob))
async def gate_stop():
    job = _module("gate_job")
    return {"stopped": job.stop(), "job": job.state()}


@router.get("/runs/{handle}/gate", **typed(TrainingGateView))
async def run_gate(handle: str, services: ModelAccess = Depends(get_services)):
    run_dir = await asyncio.to_thread(_run_dir, services, handle)
    view = await asyncio.to_thread(_module("gate_page").view, services, run_dir, await _models(services))
    state = _module("gate_job").state()
    return {**view, "job": state if state and state.get("run") == run_dir.name else None}


@router.post("/runs/{handle}/gate", **typed(TrainingGateJob))
async def start_gate(handle: str, body: GateBody, access: Access = Depends(require_owner),
                     services: ModelAccess = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    job = _module("gate_job")
    run_dir = await asyncio.to_thread(_run_dir, services, handle)
    request = job.GateRequest(body.base_model.strip(), body.tuned_model.strip(), body.judge_model.strip(),
                              body.source, body.benchmark, body.prompts)
    try:
        prepared = await job.check(services, run_dir, request, _chat_running(runner))
        if not body.confirm:
            minutes = max(1, round(job.estimate_seconds(len(prepared["prompts"]), len(prepared["cases"])) / 60))
            raise HTTPException(status_code=428, detail=(
                f"confirm first: the evaluation gate of {run_dir.name}: {len(prepared['prompts'])} prompts and "
                f"{len(prepared['cases'])} benchmark cases on {request.base} and {request.tuned}, judged by "
                f"{request.judge}, about {minutes} min"))
        return {"job": job.start(services, run_dir, request, prepared, _chat_running(runner), access.user_id)}
    except job.Refused as refusal:
        raise HTTPException(status_code=refusal.status, detail=refusal.text) from None
