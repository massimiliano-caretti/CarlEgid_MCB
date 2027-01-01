"""
The Model Hub page (UNS-9, interface/js/components/model_hub_page.js) and the model file scan (UNS-23), owner only.
CarlEgid is offline at run time: only the routes marked NETWORK ask huggingface.co anything, and only because the
owner pressed a button for it (no polling, no prefetch; a token only with UNS-D1's switch on and only for the
download of a gated file, hub_token.py). A press while
the red WEB button blocks his Internet is refused with the reason, and every request runs as his work
(net_block.acting_for), so a press of the button cuts it.

  GET  /api/model-hub/overview                       this computer, the folders downloads go to, the WEB state
  POST /api/model-hub/search  {query, kind, sort, gguf_only, author, cursor, limit}       NETWORK
  POST /api/model-hub/repo    {repo, kind, revision}  facts, files, quantisations, estimates   NETWORK (2-3 requests)
  POST /api/model-hub/estimate {repo, kind}          the estimates again from what was read (no network)
  POST /api/model-hub/header  {repo, file}           a GGUF header's first megabytes (Range)   NETWORK
  POST /api/model-hub/readme  {repo, kind}           the model card text                    NETWORK
  POST /api/model-hub/downloads/prepare {repo, kind, file}   the consent of one file (from what the page read)
  POST /api/model-hub/downloads/start   {token, confirm, allow_pickle}   428 without confirm; queued
  GET  /api/model-hub/downloads                      the jobs
  GET  /api/model-hub/downloads/stream               Server-Sent Events: the jobs at every change (throttled)
  POST /api/model-hub/downloads/{job_id}/stop        stop (the .part stays and resumes)
  GET  /api/model-hub/finetuned                      the "Fine-tuned" tab: adapters and exports of the runs
  GET  /api/model-hub/local                          the models folder's entries, then the Hugging Face cache's
  POST /api/model-hub/scan    {path}                 UNS-23: the file scan of a local folder or file (read-only)
  GET  /api/model-hub/remote-code                    the trust_remote_code approvals (revoked ones included)
  POST /api/model-hub/remote-code/approve {repo, revision, path, confirm}   an exact repo + commit (428 w/o confirm)
  POST /api/model-hub/remote-code/revoke  {repo, revision}
  GET  /api/model-hub/token                          the owner's Hugging Face token: {enabled, stored}, never the token
  PUT  /api/model-hub/token   {token}                stores it (409 while integrations.huggingface.token_enabled is off)
  DELETE /api/model-hub/token                        removes it

The Hub modules are imported at the first call, never at the engine's start.
"""

from __future__ import annotations

import asyncio
import importlib
import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.model_hub import (HubPublishJob, HubPublishPlan, HubApproval, HubApprovals, HubConsent, HubFinetuned, HubJob, HubJobs,
                                            HubLocal, HubOverview, HubRepo, HubScan, HubSearch, HubStopped, HubText,
                                            HubTokenState, HubTrashed, HubTrashPreview)
from engine.api.dependencies import get_services, require_owner, recent_sign_in
from engine.core.service_views import ModelAccess, SettingsView, ToolTurn
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/model-hub", tags=["model hub"], dependencies=[Depends(require_owner)])
THROTTLE_S = 1.0
KEEPALIVE_S = 20.0
HUB = "engine.domains.science.mlresearch.model_hub"


class _Later:
    """A module imported at its first attribute read."""

    def __init__(self, name: str):
        self._name, self._module = name, None

    def __getattr__(self, attribute: str):
        if self._module is None:
            self._module = importlib.import_module(self._name)
        return getattr(self._module, attribute)


hf_api, repo_view, fit = _Later(f"{HUB}.hf_api"), _Later(f"{HUB}.repo_view"), _Later(f"{HUB}.fit")
downloads_module, finetuned, local_models = (_Later(f"{HUB}.downloads"), _Later(f"{HUB}.finetuned"),
                                             _Later(f"{HUB}.local_models"))
file_scan, remote_code = _Later("engine.security.model_scan.file_scan"), _Later("engine.security.model_scan.remote_code")
hub_token = _Later(f"{HUB}.hub_token")
publish = _Later(f"{HUB}.publish")


class SearchBody(BaseModel):
    query: str = ""
    kind: str = "model"
    sort: str = "trending"
    gguf_only: bool = False
    author: str = ""
    cursor: str = ""
    limit: int = 24


class RepoBody(BaseModel):
    repo: str
    kind: str = "model"
    revision: str = ""


class FileBody(BaseModel):
    repo: str
    kind: str = "model"
    file: str


class StartBody(BaseModel):
    token: str = ""
    confirm: bool = False
    allow_pickle: bool = False


class PathBody(BaseModel):
    path: str


class HubTokenBody(BaseModel):
    token: str = Field(max_length=300)


class ApprovalBody(BaseModel):
    repo: str
    revision: str
    path: str = ""
    confirm: bool = False


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _hub_root(services: SettingsView) -> Path:
    return Path(services.settings.paths.data_dir) / "model_hub"


def _queue(request: Request, services: SettingsView):
    queue = getattr(request.app.state, "model_hub_downloads", None)
    if queue is None:
        queue = downloads_module.Downloads(_hub_root(services) / "downloads.jsonl")
        settings = services.settings
        queue.hub_auth = lambda gated: hub_token.gated_headers(settings, gated)   # {} while UNS-D1 is off
        request.app.state.model_hub_downloads = queue
    return queue


def _blocked(access: Access) -> bool:
    from engine.core.platform import net_block

    return net_block.blocked_for(access.user_id)


async def _online(access: Access, call):
    """A press that asks huggingface.co: refused while the WEB button blocks the Internet, run as the owner's work."""
    from engine.core.platform import net_block

    if _blocked(access):
        raise HTTPException(status_code=409, detail="the Internet is blocked by the red WEB button: press it to search "
                                                    "or download")
    try:
        with net_block.acting_for(access.user_id):
            return await call()
    except hf_api.HubError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    except HTTPException:
        raise
    except Exception as exc:                                   # httpx and socket errors: the Hub not reached
        raise HTTPException(status_code=502, detail=f"huggingface.co not reached: {type(exc).__name__}") from None


def _datasets_dir(services: SettingsView) -> Path:
    from engine.domains.science.mlresearch.training import run_record

    return run_record.training_root(services.settings) / "hub_datasets"


# --------------------------------------------------------------------------- #
# Searching and reading the Hub
# --------------------------------------------------------------------------- #

@router.get("/overview", **typed(HubOverview))
async def overview(access: Access = Depends(require_owner), services: ModelAccess = Depends(get_services)):
    room = await fit.room_of(services)
    return {"machine": {"gpu_mb": room.machine.gpu_total_mb, "gpu": room.machine.gpu_available,
                        "ram_mb": room.machine.ram_total_mb, "vram_reserve_mb": round(room.vram_reserve_mb)},
            "models_dir": str(local_models.models_root(services.settings)),
            "datasets_dir": str(_datasets_dir(services)), "network_blocked": _blocked(access),
            "token": hub_token.enabled(services.settings) and hub_token.stored(services.settings),   # UNS-D1, off: False
            "gpu_sizes_gb": list(fit.GPU_SIZES_GB)}


@router.post("/search", **typed(HubSearch))
async def search(body: SearchBody, access: Access = Depends(require_owner)):
    return await _online(access, lambda: hf_api.search(body.query, body.kind, body.sort, body.limit, body.gguf_only,
                                                       body.author, body.cursor))


@router.post("/repo", **typed(HubRepo))
async def repo(body: RepoBody, access: Access = Depends(require_owner), services: ModelAccess = Depends(get_services)):
    room = await fit.room_of(services)
    return await _online(access, lambda: repo_view.view(body.repo, body.kind, room, body.revision))


@router.post("/estimate", **typed(HubRepo))
async def estimate(body: RepoBody, services: ModelAccess = Depends(get_services)):
    try:
        entry = repo_view.known(hf_api.repo_id(body.repo), body.kind)
    except hf_api.HubError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    if entry is None:
        raise HTTPException(status_code=404, detail="open the repository first (its answer is no longer kept)")
    return repo_view.compose(entry, await fit.room_of(services))


@router.post("/header", **typed(HubRepo))
async def header(body: FileBody, access: Access = Depends(require_owner),
                 services: ModelAccess = Depends(get_services)):
    room = await fit.room_of(services)
    return await _online(access, lambda: repo_view.read_header(body.repo, body.file, room))


@router.post("/readme", **typed(HubText))
async def readme(body: RepoBody, access: Access = Depends(require_owner)):
    return {"text": await _online(access, lambda: repo_view.readme(body.repo, body.kind))}


# --------------------------------------------------------------------------- #
# Downloads: one file, one consent
# --------------------------------------------------------------------------- #

@router.post("/downloads/prepare", **typed(HubConsent))
async def prepare(body: FileBody, request: Request, services: SettingsView = Depends(get_services)):
    try:
        repo_id = hf_api.repo_id(body.repo)
        info = repo_view.entry_info(repo_id, body.kind)
        if info is None:
            raise HTTPException(status_code=404, detail="open the repository first: the consent is made from what "
                                                        "the page read")
        root = _datasets_dir(services) if info.get("kind") == "dataset" else \
            local_models.models_root(services.settings)
        consent = await asyncio.to_thread(_queue(request, services).prepare, info, body.file, root)
        if hub_token.enabled(services.settings):          # UNS-D1 on: whether the owner's token goes with this file
            consent["hub_token"] = bool(consent.get("gated")) and hub_token.stored(services.settings)
        return consent
    except hf_api.HubError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None


@router.post("/downloads/start", **typed(HubJob))
async def start(body: StartBody, request: Request, access: Access = Depends(require_owner),
                services: SettingsView = Depends(get_services)):
    if not body.confirm:
        raise HTTPException(status_code=428, detail="confirm first: each file needs its own OK")
    if _blocked(access):
        raise HTTPException(status_code=409, detail="the Internet is blocked by the red WEB button")
    try:
        job = _queue(request, services).start(body.token, access.user_id, body.allow_pickle)
    except PermissionError as exc:
        raise HTTPException(status_code=428, detail=str(exc)) from None
    except OSError as exc:
        raise HTTPException(status_code=507, detail=str(exc)) from None
    return job.public()


@router.get("/downloads", **typed(HubJobs))
async def jobs(request: Request, services: SettingsView = Depends(get_services)):
    return _queue(request, services).snapshot()


async def updates(queue, throttle_s: float = THROTTLE_S, keepalive_s: float = KEEPALIVE_S):
    """The jobs once, then at every change, at most one event every throttle_s (the generator ends with the client)."""
    while True:
        changed = queue.changed()
        yield f"data: {json.dumps(queue.snapshot(), ensure_ascii=False)}\n\n"
        while True:
            try:
                await asyncio.wait_for(changed.wait(), timeout=keepalive_s)
                break
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
        await asyncio.sleep(throttle_s)


@router.get("/downloads/stream")
async def stream(request: Request, services: SettingsView = Depends(get_services)):
    return StreamingResponse(updates(_queue(request, services)), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/downloads/{job_id}/stop", **typed(HubStopped))
async def stop(job_id: str, request: Request, services: SettingsView = Depends(get_services)):
    if not _queue(request, services).stop(job_id):
        raise HTTPException(status_code=404, detail=f"no download {job_id} in progress")
    return {"stopped": True}


# --------------------------------------------------------------------------- #
# This computer: fine-tuned models, the models folder, the scan, the approvals
# --------------------------------------------------------------------------- #

@router.get("/finetuned", **typed(HubFinetuned))
async def fine_tuned(services: ToolTurn = Depends(get_services)):
    return {"runs": await asyncio.to_thread(finetuned.listing, services)}


@router.get("/local", **typed(HubLocal))
async def local(services: SettingsView = Depends(get_services)):
    return await asyncio.to_thread(local_models.listing, services.settings)


class TrashBody(BaseModel):
    bytes: int = Field(ge=0)            # the size the confirmation showed: the folder must not have changed since


@router.get("/local/{name}/trash", **typed(HubTrashPreview))
async def trash_preview(name: str, services: SettingsView = Depends(get_services)):
    """OWN-3: what moving a model CarlEgid downloaded to the Trash takes (404 for any other model)."""
    from engine.domains.science.mlresearch.model_hub import local_trash
    try:
        return await asyncio.to_thread(local_trash.preview, services.settings, name)
    except local_trash.NotTrashable as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/local/{name}/trash", **typed(HubTrashed))
async def trash_model(name: str, body: TrashBody, services: SettingsView = Depends(get_services)):
    """Moves it to the Trash after the owner's confirmation (409 when it changed or cannot be kept)."""
    from engine.domains.science.mlresearch.model_hub import local_trash
    try:
        local_trash.preview(services.settings, name)
    except local_trash.NotTrashable as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    try:
        return await asyncio.to_thread(local_trash.to_trash, services, name, body.bytes)
    except local_trash.NotTrashable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _scan(path: str, root: Path) -> dict:
    target = Path(path).expanduser()
    if not target.is_absolute() or not target.exists():
        raise HTTPException(status_code=404, detail=f"{path}: no such file or folder on this computer")
    result = file_scan.scan_folder(target)
    folder = target if target.is_dir() else target.parent
    source = remote_code.source_of(folder)
    result["remote_code"] = {**source, "needed": result["custom_code"]["needed"],
                             "approved": bool(source and remote_code.allowed(root, source.get("repo", ""),
                                                                              source.get("revision", "")))}
    return result


@router.post("/scan", **typed(HubScan))
async def scan(body: PathBody, services: SettingsView = Depends(get_services)):
    return await asyncio.to_thread(_scan, body.path, _hub_root(services))


@router.get("/remote-code", **typed(HubApprovals))
async def approvals(services: SettingsView = Depends(get_services)):
    return {"approvals": await asyncio.to_thread(remote_code.listing, _hub_root(services))}


@router.post("/remote-code/approve", **typed(HubApproval))
async def approve(body: ApprovalBody, access: Access = Depends(require_owner),
                  services: SettingsView = Depends(get_services)):
    try:
        repo_id, revision = remote_code.check(body.repo, body.revision)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not body.confirm:
        raise HTTPException(status_code=428, detail=f"confirm first: {repo_id} at {revision[:12]} would be allowed to "
                                                    "run its own code when loaded")
    files = []
    if body.path:
        scanned = await asyncio.to_thread(_scan, body.path, _hub_root(services))
        files = [row for row in scanned["files"] if row["format"] == "code"]
    return await asyncio.to_thread(remote_code.approve, _hub_root(services), repo_id, revision, files,
                                   access.user_id or "owner")


@router.post("/remote-code/revoke", **typed(HubApproval))
async def revoke(body: ApprovalBody, services: SettingsView = Depends(get_services)):
    try:
        repo_id, revision = remote_code.check(body.repo, body.revision)
        if not await asyncio.to_thread(remote_code.revoke, _hub_root(services), repo_id, revision):
            raise HTTPException(status_code=404, detail="no active approval of that repository and commit")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"repo": repo_id, "revision": revision, "revoked": True}


# --------------------------------------------------------------------------- #
# The owner's Hugging Face token (UNS-D1: built, off by default)
# --------------------------------------------------------------------------- #

class PublishBody(BaseModel):
    source: str
    repo_id: str
    kind: str = "model"
    private: bool = True
    accept_warnings: bool = False
    base_model: str = ""
    method: str = ""
    adapter: bool = False
    anyway: bool = False                  # PC-5.3: past the evaluation gate's lock, after the page's confirmation


_PUBLISHERS: list = []


def _publisher():
    """The uploads of this run, made at the first publish (nothing imported at the engine's start)."""
    if not _PUBLISHERS:
        _PUBLISHERS.append(publish.Publisher())
    return _PUBLISHERS[0]


async def _publish_plan(body: PublishBody, services: SettingsView) -> dict:
    meta = {"base_model": body.base_model, "method": body.method, "adapter": body.adapter}
    try:
        return await asyncio.to_thread(publish.plan, services.settings, body.source, body.repo_id, body.kind,
                                       body.private, meta)
    except publish.PublishProblem as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


def _gate_lock(services: SettingsView, source: str) -> None:
    from engine.domains.science.mlresearch.training import gate_rule, run_record

    run_dir = gate_rule.run_of_path(run_record.runs_root(services.settings), source)
    lock = gate_rule.export_lock(run_dir) if run_dir is not None else {"allowed": True}
    if not lock["allowed"]:
        raise HTTPException(status_code=423, detail=gate_rule.lock_text(lock))


@router.post("/publish/plan", **typed(HubPublishPlan))
async def publish_plan(body: PublishBody, services: SettingsView = Depends(get_services)):
    """FEAT-4: what would leave this computer; nothing is sent."""
    return await _publish_plan(body, services)


@router.post("/publish", **typed(HubPublishJob))
async def publish_start(body: PublishBody, services: SettingsView = Depends(get_services)):
    """FEAT-4: the confirmed upload, in the background (private unless the owner chose public). PC-5.3: a model of a
    training run needs its evaluation gate's "better" verdict (423 with the reason otherwise, unless `anyway`)."""
    if body.kind != "dataset" and not body.anyway:
        await asyncio.to_thread(_gate_lock, services, body.source)
    prepared = await _publish_plan(body, services)
    try:
        return await _publisher().start(services.settings, prepared, body.accept_warnings)
    except hub_token.TokenOff as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except publish.PublishProblem as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/publish/{job_id}", **typed(HubPublishJob))
async def publish_state(job_id: str):
    job = _publisher().get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such upload")
    return job


@router.get("/token", **typed(HubTokenState))
async def token_state(services: SettingsView = Depends(get_services)):
    return hub_token.state(services.settings)


@router.put("/token", dependencies=[Depends(recent_sign_in)], **typed(HubTokenState))
async def token_save(body: HubTokenBody, services: SettingsView = Depends(get_services)):
    try:
        hub_token.save(services.settings, body.token)
    except hub_token.TokenOff as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return hub_token.state(services.settings)


@router.delete("/token", dependencies=[Depends(recent_sign_in)], **typed(HubTokenState))
async def token_delete(services: SettingsView = Depends(get_services)):
    hub_token.delete(services.settings)
    return hub_token.state(services.settings)

