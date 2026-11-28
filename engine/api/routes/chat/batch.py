"""
Routes of the nightly batch jobs (engine/assistant/scheduler/batch_jobs.py), owner only: the folders are of this computer.

  GET    /api/batch-jobs                 jobs of the owner with their progress, and the idle window
  POST   /api/batch-jobs/preview         how many files a folder + pattern selects (and the first names)
  POST   /api/batch-jobs                 new job ("process this folder tonight")
  GET    /api/batch-jobs/{id}/files      per-file state
  POST   /api/batch-jobs/{id}/cancel     stop it (finished files stay)
  POST   /api/batch-jobs/{id}/retry      try the failed files again
  DELETE /api/batch-jobs/{id}            remove it from the list (written files stay)
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.dependencies import get_services, require_owner
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.assistant.scheduler.batch_jobs import PRESETS, BatchJobError, BatchJobRunner
from engine.api.contracts import typed
from engine.api.contracts.batch import BatchJob, BatchJobFile, BatchJobList, Deleted
from engine.core.service_views import BatchWork

router = APIRouter(prefix="/api/batch-jobs", tags=["batch jobs"])
PREVIEW_NAMES = 20


class PreviewBody(BaseModel):
    folder: str
    pattern: str = "*"
    recursive: bool = False


class JobBody(PreviewBody):
    title: str = ""
    preset: str = "summarize"
    instruction: str = ""
    language: str = ""
    fields: str = ""
    skill_id: str | None = None
    output_mode: str = "report"
    output_folder: str | None = None
    write_approved: bool = False


def runner_for(services: BatchWork) -> BatchJobRunner:
    runner = getattr(services, "batch_jobs", None)
    if runner is None:
        runner = BatchJobRunner(services)
        services.batch_jobs = runner
    return runner


def _owned_job(runner: BatchJobRunner, job_id: str, user_id: str | None) -> dict:
    job = runner.store.get(job_id)
    if not job or job["user_id"] != user_id:
        raise HTTPException(status_code=404, detail=msg("Batch job not found"))
    return job


@router.get("", **typed(BatchJobList))
async def list_jobs(access: Access = Depends(require_owner), services: BatchWork = Depends(get_services)):
    runner = runner_for(services)
    return {"window": services.settings.batch_jobs.window, "presets": list(PRESETS), "can_run_now": runner.can_run_now(),
            "jobs": runner.store.list(access.user_id)}


@router.post("/preview")
async def preview(body: PreviewBody, access: Access = Depends(require_owner), services: BatchWork = Depends(get_services)):
    try:
        files = runner_for(services).preview(body.folder, body.pattern, body.recursive, access.user_id)
    except BatchJobError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return {"count": len(files), "files": [str(f) for f in files[:PREVIEW_NAMES]]}


@router.post("", **typed(BatchJob))
async def create_job(body: JobBody, access: Access = Depends(require_owner), services: BatchWork = Depends(get_services)):
    try:
        return runner_for(services).create_job(access.user_id, **body.model_dump())
    except BatchJobError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.get("/{job_id}/files", **typed(list[BatchJobFile]))
async def job_files(job_id: str, access: Access = Depends(require_owner), services: BatchWork = Depends(get_services)):
    runner = runner_for(services)
    _owned_job(runner, job_id, access.user_id)
    return runner.store.files(job_id)


@router.post("/{job_id}/cancel", **typed(BatchJob))
async def cancel_job(job_id: str, access: Access = Depends(require_owner), services: BatchWork = Depends(get_services)):
    runner = runner_for(services)
    _owned_job(runner, job_id, access.user_id)
    runner.cancel(job_id)
    return runner.store.get(job_id)


@router.post("/{job_id}/retry", **typed(BatchJob))
async def retry_job(job_id: str, access: Access = Depends(require_owner), services: BatchWork = Depends(get_services)):
    runner = runner_for(services)
    _owned_job(runner, job_id, access.user_id)
    runner.retry(job_id)
    return runner.store.get(job_id)


@router.delete("/{job_id}", **typed(Deleted))
async def delete_job(job_id: str, access: Access = Depends(require_owner), services: BatchWork = Depends(get_services)):
    runner = runner_for(services)
    job = _owned_job(runner, job_id, access.user_id)
    if job["status"] == "running":
        runner.cancel(job_id)
    runner.store.delete(job_id)
    return {"deleted": True}
