"""
OpenAI-compatible Batch API (A63-07), on only with integrations.openai_api.batches (off by default: every route
answers 404 and nothing is written).

  POST /v1/batches                    {endpoint, completion_window: "24h", metadata?, input} with input the JSONL
                                      text (or the same lines as a JSON list); or multipart/form-data {file, endpoint,
                                      completion_window}. Each line {"custom_id", "method": "POST", "url", "body"}
                                      for /v1/chat/completions or /v1/responses with a local model; a wrong line
                                      refuses the batch with its number (batch_lines.py). input_file_id is refused:
                                      /v1/files keeps fine-tuning files only
  GET  /v1/batches                    the caller's batches, newest first ({limit, after})
  GET  /v1/batches/{id}               the batch object: status, request_counts {total, completed, failed}, times
  GET  /v1/batches/{id}/output        JSONL: one line per request with a result, in the input's order, partial while
                                      the batch runs: {"id", "custom_id", "response": {"status_code", "request_id",
                                      "body"} | null, "error": {"code", "message"} | null}
  POST /v1/batches/{id}/cancel        "cancelling", then "cancelled" with the finished results kept; idempotent

The requests run one at a time below every interactive request (batch_worker.py) and survive a restart
(batch_store.py). Same key rules as every /v1 route (common.check_api_key; an agent-only key is refused: a batch
names local models); a batch is its account's (and a scoped key's own): any other caller gets 404. With
integrations.openai_api.event_webhooks the owner's batches send a signed batch.* event when they end
(event_outbox.py).
"""

from __future__ import annotations

import json
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from engine.api.compat import batch_lines, batch_worker
from engine.api.compat.batch_store import WINDOW_S, BatchStore, batch_settings, new_batch_id, public, store_for
from engine.api.compat.common import check_api_key, check_raw_model_access
from engine.api.compat.gpu_admission import caller_access
from engine.api.compat.responses_state import request_caller
from engine.api.compat.responses_store import Caller
from engine.api.compat.v1_shapes import error, invalid, refusal
from engine.api.dependencies import get_services
from engine.core.service_views import CompatStored

router = APIRouter(prefix="/v1", tags=["OpenAI Batch compatibility"])

MAX_METADATA = 16
MAX_METADATA_CHARS = 512
MAX_LIST = 100


def _not_found(batch_id: str) -> JSONResponse:
    return error(f"No batch found with id '{batch_id}'.", 404, param="batch_id", code="not_found")


def _caller(request: Request, services: CompatStored, form: bool = False) -> Caller | JSONResponse:
    """The /v1 key rules, then the switch (off: 404 as for a route that does not exist)."""
    try:
        check_api_key(request, services, allow_form=form)
        check_raw_model_access(request)
    except HTTPException as exc:
        return refusal(exc)
    if not batch_settings(services).enabled:
        return error("Not found: batches are off on this server.", 404, code="not_found")
    return request_caller(request)


def _owned(request: Request, services: CompatStored, batch_id: str) -> tuple[BatchStore, dict] | JSONResponse:
    caller = _caller(request, services)
    if isinstance(caller, JSONResponse):
        return caller
    store = store_for(services)
    record = store.get(caller, batch_id)
    return (store, record) if record is not None else _not_found(batch_id)


def _metadata(value) -> dict | None:
    if value in (None, {}):
        return None
    if not isinstance(value, dict) or len(value) > MAX_METADATA or not all(
            isinstance(k, str) and isinstance(v, str) and len(k) <= 64 and len(v) <= MAX_METADATA_CHARS
            for k, v in value.items()):
        raise batch_lines.InputError(f"metadata: at most {MAX_METADATA} string pairs", param="metadata")
    return value


async def _requests(request: Request, settings_limit: int) -> tuple[list[dict], str, str, dict | None]:
    """(requests, endpoint, completion window, metadata) of a JSON or a multipart body."""
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type == "multipart/form-data":
        try:
            form = await request.form(max_files=1, max_fields=10)
        except Exception:                            # a malformed multipart body: the client's mistake, not a 500
            raise batch_lines.InputError("send the JSONL as multipart/form-data with file and endpoint",
                                         param="file") from None
        try:
            upload, endpoint = form.get("file"), str(form.get("endpoint") or "")
            window = str(form.get("completion_window") or "24h")
            if upload is None or isinstance(upload, str):
                raise batch_lines.InputError("file is required (the JSONL of the requests)", param="file")
            data = await upload.read(batch_lines.MAX_INPUT_BYTES + 1)
        finally:
            await form.close()
        if len(data) > batch_lines.MAX_INPUT_BYTES:
            raise batch_lines.InputError("the input is too large", param="file")
        return batch_lines.parse(data.decode("utf-8", "replace"), endpoint, settings_limit), endpoint, window, None
    try:
        body = await request.json()
    except ValueError:
        raise batch_lines.InputError("invalid JSON body", param=None) from None
    if not isinstance(body, dict):
        raise batch_lines.InputError("invalid request body", param=None)
    if body.get("input_file_id"):
        raise batch_lines.InputError("input_file_id is not supported here (/v1/files keeps fine-tuning files only): "
                                     "send the JSONL as input, or upload it as multipart file", param="input_file_id")
    endpoint, given = str(body.get("endpoint") or ""), body.get("input")
    if isinstance(given, str):
        if len(given.encode()) > batch_lines.MAX_INPUT_BYTES:
            raise batch_lines.InputError("the input is too large")
        requests = batch_lines.parse(given, endpoint, settings_limit)
    else:
        requests = batch_lines.from_objects(given, endpoint, settings_limit)
    return requests, endpoint, str(body.get("completion_window") or "24h"), _metadata(body.get("metadata"))


@router.post("/batches")
async def create_batch(request: Request, services: CompatStored = Depends(get_services)):
    multipart = request.headers.get("content-type", "").lower().startswith("multipart/form-data")
    caller = _caller(request, services, form=multipart)
    if isinstance(caller, JSONResponse):
        return caller
    settings = batch_settings(services)
    try:
        requests, endpoint, window, metadata = await _requests(request, settings.max_requests)
    except batch_lines.InputError as exc:
        return invalid(str(exc), exc.param, "invalid_batch_input")
    if window not in WINDOW_S:
        return invalid(f"completion_window must be one of {', '.join(WINDOW_S)}", "completion_window")
    store = store_for(services)
    if not store.make_room(caller.account, settings):
        return error(f"Too many batches still running (at most {settings.max_per_account} kept per account)", 429,
                     code="rate_limit_exceeded")
    now = int(time.time())
    record = {"id": new_batch_id(), "object": "batch", "endpoint": endpoint, "errors": None, "input_file_id": None,
              "completion_window": window, "status": "in_progress", "output_file_id": None, "error_file_id": None,
              "created_at": now, "in_progress_at": now, "expires_at": now + WINDOW_S[window], "finalizing_at": None,
              "completed_at": None, "failed_at": None, "expired_at": None, "cancelling_at": None, "cancelled_at": None,
              "request_counts": {"total": len(requests), "completed": 0, "failed": 0}, "metadata": metadata,
              "account": caller.account, "key_id": caller.key_id, "scope": caller.scope,
              "owner": bool(caller_access(request).owner), "attempts": {}}
    store.create(record, requests)
    batch_worker.ensure_worker(services)
    return JSONResponse(public(record))


@router.get("/batches")
async def list_batches(request: Request, limit: int = 20, after: str | None = None,
                       services: CompatStored = Depends(get_services)):
    caller = _caller(request, services)
    if isinstance(caller, JSONResponse):
        return caller
    items = [public(r) for r in store_for(services).listed(caller)]
    if after:
        index = next((i for i, item in enumerate(items) if item["id"] == after), None)
        items = items[index + 1:] if index is not None else []
    limit = max(1, min(int(limit), MAX_LIST))
    page = items[:limit]
    return {"object": "list", "data": page, "first_id": page[0]["id"] if page else None,
            "last_id": page[-1]["id"] if page else None, "has_more": len(items) > limit}


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: str, request: Request, services: CompatStored = Depends(get_services)):
    owned = _owned(request, services, batch_id)
    if isinstance(owned, JSONResponse):
        return owned
    batch_worker.ensure_worker(services)            # a batch left by a stop goes on at once
    return JSONResponse(public(owned[1]))


@router.get("/batches/{batch_id}/output")
async def batch_output(batch_id: str, request: Request, services: CompatStored = Depends(get_services)):
    owned = _owned(request, services, batch_id)
    if isinstance(owned, JSONResponse):
        return owned
    lines = batch_worker.output(*owned)
    text = "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)
    return Response(text, media_type="application/jsonl")


@router.post("/batches/{batch_id}/cancel")
async def cancel_batch(batch_id: str, request: Request, services: CompatStored = Depends(get_services)):
    owned = _owned(request, services, batch_id)
    if isinstance(owned, JSONResponse):
        return owned
    store, record = owned
    if record.get("status") in ("completed", "failed", "expired"):
        return invalid(f"Cannot cancel a batch that is {record['status']}.", "batch_id")
    return JSONResponse(public(batch_worker.cancel(services, store, record)))
