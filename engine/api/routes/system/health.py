"""
Health, operations, model guide and client configurations (Settings > Health, Settings > Integrations, `carlegid doctor`).

Every route is OWNER-ONLY: they describe this computer (hardware, folders, users, logs) or hand out the API key.

    GET  /api/system/doctor                  deterministic checks (engine/maintenance/doctor.py); ?project=PATH
    POST /api/system/doctor                  the same, body {project, mcp}: mcp=true TEST-starts every MCP connector.
                                             Starting programs is never a GET: a cross-site GET (an <img> on another
                                             page) carries no Origin to refuse, a POST does (engine/security/auth/access_policy.py)
    GET  /api/system/doctor/bundle           support bundle (checks + operations + settings), secrets redacted, as a download
    GET  /api/system/security                SR26-38, the Security status (engine/maintenance/security_status.py): the
                                             sandbox's effective self-test, local proof, sealed credentials, backup and
                                             disk encryption, private files, release signature, WEB button, network
                                             trap, audit chain; off / unavailable / unknown / failed apart, no secret
    POST /api/system/security/sandbox-test   the sandbox self-test now (bounded, in a thread): its line
    POST /api/system/security/private-files  {token}: the previewed fix of the status' private_files line (data/ 0700,
                                             settings.local.yaml and the database files 0600; never recursive)
    POST /api/system/security/audit-checkpoint {accept: true}: the audit chain as it is now becomes its checkpoint
    GET  /api/system/setup-check             EV-10, the Setup check (engine/maintenance/setup_check.py): the facts
                                             already measured (hardware, Ollama and its models, the model guide's
                                             fit, Ollama tuning, disk, llama.cpp, calibration, WEB button) and the
                                             explained recommendations; ?refresh=true reads the facts again. No
                                             download, no GPU job, no model call
    POST /api/system/setup-check/apply       {id}: the row's value written (an explicit click; never over a value
                                             set by hand); 409 when the card no longer proposes it
    POST /api/system/setup-check/reset       the values the card wrote taken back, the card shown again
    POST /api/system/setup-check/skip        {skip}: the card folded into one line (false: shown again)
    GET  /api/system/operations              models loaded, GPU, users, turns, jobs, automations, MCP, backups, errors
    GET  /api/system/monitor?requests=N      `carlegid monitor`: one cheap snapshot of now (GPU and who holds it,
                                             CPU / RAM, the running turns with their live speeds, the last turns,
                                             the newest N /v1 requests, the jobs), memory and shared caches only
                                             (engine/maintenance/live_monitor.py)
    GET  /api/system/metrics-live?requests=N the live metrics page (interface/js/components/metrics_page.js): the
                                             monitor's snapshot plus every model call's speed, latency, cache and
                                             drafting figures, the servers' own (llama-server, vLLM, Strata) and the
                                             MoE placement (engine/maintenance/live_metrics.py), one cheap request
    GET  /api/system/token-speed             the top bar's meter: live writing and newest reading tokens/s, the phase
                                             (engine/llm/speeds/inference_metrics.py speed_now), memory only
    GET  /api/system/performance             the engine's own time: chat-turn phase durations (p50 / p90 / max) and
                                             the event-loop stalls with their blocking code (engine/core/perf), and
                                             the cost to an accepted change (engine/agents/runs/solution_cost.py)
    GET  /api/system/loaded                  what holds memory now: kernels, terminals, browsers, Julia, the speech
                                             and voice models, ComfyUI, Ollama's models (engine/app/release.py)
    POST /api/system/release                 frees what is idle now (never a running kernel, transcription or turn)
    GET  /api/system/agent-capabilities      the domain agents' operations -> optional backends, found / missing /
                                             unchecked (engine/domains/framework/capability_map.py); ?agent=NAME,
                                             ?cached_only=true never starts a probe
    GET  /api/system/model-catalogue         model guide: the fit of every catalogue model on this machine, proposals
    GET  /api/system/client-configs          configurations of the coding clients (?model=, ?reveal=true shows the key)
    POST /api/system/client-configs/test     "Test connection": /v1/models as a client would ask it
    POST /api/system/client-configs/check    STR-3, {client, model}: /v1/models, one short prompt and one tool call
                                             the way that client sends them, each timed (engine/integrations/
                                             client_check.py); it runs a model, so only on the owner's click
"""

from __future__ import annotations

import asyncio

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from engine.api.contracts.owner_tools import (AuditCheckpointAccepted, ClientConfigCheck, ClientConfigProbe,
                                              ClientConfigs, LiveMetrics, LiveMonitor, ModelCatalogue, OperationsView,
                                              PrivateFilesFixed, Released, SecurityLine, SecurityStatus, SetupCheck,
                                              SetupCheckChanged, TokenSpeed)
from engine.api.dependencies import current_user_id, get_services, require_owner
from engine.core.i18n import msg
from engine.api.contracts.system import DoctorReport
from engine.api.contracts import typed
from engine.core.service_views import EngineHealth, EngineReadiness, IdleComponents, ModelAccess, SettingsView

router = APIRouter(prefix="/api/system", tags=["health"], dependencies=[Depends(require_owner)])

# Tests replace it with an ASGI transport to the app (the probe then needs no listening server)
PROBE_TRANSPORT = None


def _runner(request: Request):
    return getattr(request.app.state, "chat_runner", None)


class DoctorRequest(BaseModel):
    project: str | None = None
    mcp: bool = False                  # also a TEST start of every MCP connector (it runs their programs)


@router.get("/doctor", **typed(DoctorReport))
async def doctor(project: str | None = None, mcp: bool = False, services: EngineHealth = Depends(get_services)):
    from engine.maintenance.doctor import run_checks

    if mcp:
        # the connector test starts programs: only through POST (a cross-site GET has no Origin to check)
        raise HTTPException(status_code=405, detail=msg("Test-starting the connectors needs POST /api/system/doctor"))
    return await run_checks(services, project=project, mcp_diagnose=False)


@router.post("/doctor", **typed(DoctorReport))
async def doctor_run(body: DoctorRequest, services: EngineHealth = Depends(get_services)):
    from engine.maintenance.doctor import run_checks

    return await run_checks(services, project=body.project, mcp_diagnose=bool(body.mcp))


@router.get("/doctor/bundle")
async def doctor_bundle(request: Request, project: str | None = None, services: EngineHealth = Depends(get_services)):
    from engine.maintenance.doctor import support_bundle

    data = await support_bundle(services, _runner(request), project=project)
    stamp = str(data.get("generated_at", ""))[:19].replace(":", "").replace("-", "")
    return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="carlegid-support-{stamp}.json"'})


class SecurityFixBody(BaseModel):
    token: str


class AcceptBody(BaseModel):
    accept: bool = False


@router.get("/security", **typed(SecurityStatus))
async def security_status(request: Request, user_id: str | None = Depends(current_user_id),
                          services: EngineHealth = Depends(get_services)):
    from engine.maintenance.security_status import status

    proof = getattr(request.app.state, "local_proof", None)
    return await asyncio.to_thread(status, services.settings, getattr(services, "database", None), proof, user_id)


@router.post("/security/sandbox-test", **typed(SecurityLine))
async def security_sandbox_test(services: SettingsView = Depends(get_services)):
    from engine.maintenance.security_status import sandbox_line
    from engine.sandbox.core import self_test

    def run() -> dict:
        self_test.run(services.settings.agent)
        return sandbox_line(services.settings)

    return await asyncio.to_thread(run)


@router.post("/security/private-files", **typed(PrivateFilesFixed))
async def security_private_files(body: SecurityFixBody, services: SettingsView = Depends(get_services)):
    from engine.maintenance import private_files
    from engine.maintenance.security_status import private_paths

    try:
        return await asyncio.to_thread(lambda: private_files.fix(**private_paths(services.settings), token=body.token))
    except private_files.PreviewChanged as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from None


@router.post("/security/audit-checkpoint", **typed(AuditCheckpointAccepted))
async def security_audit_checkpoint(body: AcceptBody, services: EngineHealth = Depends(get_services)):
    from engine.maintenance import audit_checkpoint

    if not body.accept or getattr(services, "database", None) is None:
        raise HTTPException(status_code=400, detail=audit_checkpoint.not_confirmed())
    saved = await asyncio.to_thread(audit_checkpoint.accept, services.database)
    return {"lines": saved["lines"], "written_at": saved["written_at"]}


class SetupApplyBody(BaseModel):
    id: str = Field(max_length=40)


class SetupSkipBody(BaseModel):
    skip: bool = True


@router.get("/setup-check", **typed(SetupCheck))
async def setup_check(refresh: bool = False, user_id: str | None = Depends(current_user_id),
                      services: ModelAccess = Depends(get_services)):
    from engine.maintenance import setup_check as setup

    return await setup.card(services, user_id, refresh=refresh)


@router.post("/setup-check/apply", **typed(SetupCheckChanged))
async def setup_check_apply(body: SetupApplyBody, user_id: str | None = Depends(current_user_id),
                            services: ModelAccess = Depends(get_services)):
    from engine.maintenance import setup_check as setup

    try:
        return await setup.apply(services, user_id, body.id)
    except ValueError as exc:      # no longer proposed (NotApplicable), or the local settings file not safely editable
        raise HTTPException(status_code=409, detail=exc.args[0] if exc.args else str(exc)) from None


@router.post("/setup-check/reset", **typed(SetupCheckChanged))
async def setup_check_reset(user_id: str | None = Depends(current_user_id), services: ModelAccess = Depends(get_services)):
    from engine.maintenance import setup_check as setup

    try:
        return await setup.reset(services, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0] if exc.args else str(exc)) from None


@router.post("/setup-check/skip", **typed(SetupCheckChanged))
async def setup_check_skip(body: SetupSkipBody, user_id: str | None = Depends(current_user_id),
                           services: ModelAccess = Depends(get_services)):
    from engine.maintenance import setup_check as setup

    return await setup.skip(services, user_id, body.skip)


@router.get("/operations", **typed(OperationsView))
async def operations(request: Request, services: EngineHealth = Depends(get_services)):
    from engine.maintenance.doctor import operations_view

    return await operations_view(services, _runner(request))


@router.get("/monitor", **typed(LiveMonitor))
async def live_monitor(request: Request, requests: int = Query(10, ge=0, le=100),
                       services: EngineReadiness = Depends(get_services)):
    """Read only, polled by `carlegid monitor` every few seconds: nothing in it waits for a model or a slow probe."""
    from engine.api.compat import monitor
    from engine.maintenance.live_monitor import snapshot
    from engine.maintenance.machine_sample import shared_sampler

    state = request.app.state                        # one sampler per application: the monitors share its readings
    log = getattr(state, "v1_monitor", None) or monitor.request_log()
    return await snapshot(services, _runner(request), log.recent(requests), shared_sampler(state))


@router.get("/metrics-live", **typed(LiveMetrics))
async def live_metrics(request: Request, requests: int = Query(50, ge=0, le=200),
                       services: EngineReadiness = Depends(get_services)):
    """Read only, polled by the Metrics page every few seconds while it is shown (one request per refresh)."""
    from engine.api.compat import gpu_admission, monitor
    from engine.maintenance.engine_probes import shared_probes
    from engine.maintenance.live_metrics import snapshot
    from engine.maintenance.machine_sample import shared_sampler

    state = request.app.state
    return await snapshot(services, _runner(request), shared_sampler(state), shared_probes(state), requests=requests,
                          api_log=getattr(state, "v1_monitor", None) or monitor.request_log(),
                          gpu_waiters=gpu_admission.waiting())


@router.get("/token-speed", **typed(TokenSpeed))
async def token_speed():
    """Read only and in memory (a few microseconds): polled by the top bar's meter about every second."""
    from engine.llm.speeds import inference_metrics

    return inference_metrics.metrics().speed_now()


@router.get("/agent-capabilities")
async def agent_capabilities(agent: str = "", cached_only: bool = False, services: SettingsView = Depends(get_services)):
    from engine.domains.framework.capability_map import capability_report
    from engine.domains.framework.registry import get

    chosen = None
    if agent:
        found = get(agent)
        if found is None:
            raise HTTPException(status_code=404, detail=msg("Agent not found"))
        chosen = [found]
    report = await asyncio.to_thread(capability_report, services.settings, chosen, cached_only)
    return {"agents": report, "statuses": ["available", "missing", "unchecked"],
            "note": "available = found on this computer, not exercised by a run; nothing is ever installed"}


@router.get("/model-catalogue", **typed(ModelCatalogue))
async def model_catalogue(services: ModelAccess = Depends(get_services)):
    from engine.llm.catalogue.model_catalogue import catalogue_report

    return await catalogue_report(services)


@router.get("/client-configs", **typed(ClientConfigs))
async def client_configs_route(model: str = "", reveal: bool = False, services: ModelAccess = Depends(get_services)):
    from engine.integrations.client_configs import client_configs

    configs = client_configs(services.settings, model=model, reveal=reveal)
    try:
        found = await services.models.get(model) if model else None
    except httpx.TransportError:                 # Ollama is off: the configurations do not depend on it
        found = None
    configs["context_window"] = int(services.context_builder.context_window(found)) if found is not None else None
    return configs


class ProbeBody(BaseModel):
    model: str = ""


@router.post("/client-configs/test", **typed(ClientConfigProbe))
async def client_configs_test(body: ProbeBody, services: SettingsView = Depends(get_services)):
    from engine.integrations.client_configs import probe

    return await probe(services.settings, body.model, transport=PROBE_TRANSPORT)


class CheckBody(BaseModel):
    client: str
    model: str = ""


@router.post("/client-configs/check", **typed(ClientConfigCheck))
async def client_configs_check(body: CheckBody, services: SettingsView = Depends(get_services)):
    from engine.integrations.client_check import check

    try:
        return await check(services.settings, body.client, body.model, transport=PROBE_TRANSPORT)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=msg("Unknown client: {client}", client=body.client)) from exc


@router.get("/performance")
async def performance(request: Request):
    """Measuring only (I217 M0): where the engine's own time goes; nothing here changes a turn."""
    from engine.agents.runs import solution_cost
    from engine.core.perf import IDLE_HEAP, PHASES
    from engine.core.perf.lock_stats import LOCKS
    from engine.core.ports import in_use

    monitor = getattr(request.app.state, "loop_lag", None)
    services = getattr(request.app.state, "services", None)
    cache = getattr(getattr(services, "ollama", None), "embedding_cache", None)
    return {"phases": PHASES.summary(), "enabled": PHASES.enabled,
            "loop_lag": monitor.stats() if monitor is not None else None, "locks": LOCKS.summary(),
            "idle_heap": IDLE_HEAP.stats(),        # PERF-14: the full collections run between turns
            "ports": in_use(),                     # the implementation of each hot pure function (I217 M5)
            "embeddings": cache.stats() if cache is not None else None,   # I219-13: duplicates in flight, counted
            "solutions": solution_cost.report(services) if services is not None else None}   # cost to an accepted change


@router.get("/loaded")
async def loaded(services: IdleComponents = Depends(get_services)):
    """What each releasable component holds now (I217 M4 b)."""
    from engine.app.release import build_registry

    return {"components": await build_registry(services).loaded()}


@router.post("/release", **typed(Released))
async def release(services: IdleComponents = Depends(get_services)):
    """Frees every idle component now: RAM and video RAM back (the chats load again what they need)."""
    from engine.app.release import build_registry

    return {"released": await build_registry(services).release_idle()}
