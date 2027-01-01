"""
The worker of the /v1 batches (A63-07): one request at a time, below every interactive request, durable.

  ensure_worker(services)   starts the worker when a batch is still to run and none runs in this engine (at a new
                            batch, at a read of one, and from the system job every 30 s, registered at the start when
                            batches or event_webhooks are on: after a restart the batches left unfinished go on by
                            themselves). One worker per data folder: the batches run oldest
                            first, their requests in order, one at a time
  priority                  before each request the worker waits while a person's chat turn runs, while a /v1
                            request waits for one (gpu_admission.waiting) and during a quiet benchmark: an
                            interactive request is never queued behind a batch, a batch request already sent
                            finishes (a model call is never cut for priority)
  one request               its attempt is counted on disk, then it runs as its route runs it (batch_lines.run) and
                            its result is written once (batch_store.put_result): a request with a result never runs
                            again; one cut by a stop runs again at the next start, at most MAX_ATTEMPTS times
  cancel(...)               POST /v1/batches/{id}/cancel: "cancelling", the request running now is cancelled, the
                            batch ends "cancelled" with the finished results kept and the rest failed
                            "batch_cancelled"; idempotent
  the end                   completed (every request has a result, some may have failed), expired (24 h passed:
                            the rest failed "batch_expired"), failed (the worker itself failed), cancelled. The
                            webhook event (event_outbox.py) is written BEFORE the end is: never lost, never twice
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time

from engine.api.compat import batch_lines, event_outbox
from engine.api.compat.batch_store import MAX_ATTEMPTS, TERMINAL, BatchStore, batch_settings, store_for
from engine.core.service_views import CompatStored, ModelAccess

logger = logging.getLogger(__name__)

POLL_S = 0.25
FAILURES = {"cancelled": ("batch_cancelled", "The batch was cancelled before this request ran."),
            "expired": ("batch_expired", "The batch's completion window ended before this request ran."),
            "failed": ("batch_failed", "The batch stopped before this request ran.")}

_workers: dict[str, asyncio.Task] = {}       # data folder -> the worker running there
_lines: dict[str, asyncio.Task] = {}         # batch id -> its request running now


# --------------------------------------------------------------------------- #
# Priority
# --------------------------------------------------------------------------- #

def interactive_busy(services: ModelAccess) -> bool:
    """A person's turn or an interactive /v1 request needs the machine now (no I/O)."""
    from engine.api.compat.gpu_admission import waiting
    from engine.llm.residency import quiet

    residency = getattr(services, "residency", None)
    return quiet.active() or waiting() > 0 or bool(residency is not None and getattr(residency, "turn_active", False))


async def wait_for_interactive(services: ModelAccess) -> None:
    while interactive_busy(services):
        await asyncio.sleep(POLL_S)


# --------------------------------------------------------------------------- #
# Results and counts
# --------------------------------------------------------------------------- #

def result_line(request: dict, status: int, body: dict) -> dict:
    return {"id": "batch_req_" + secrets.token_hex(16), "custom_id": request["custom_id"],
            "response": {"status_code": status, "request_id": "req_" + secrets.token_hex(16), "body": body},
            "error": None}


def failure_line(request: dict, code: str, message: str) -> dict:
    return {"id": "batch_req_" + secrets.token_hex(16), "custom_id": request["custom_id"], "response": None,
            "error": {"code": code, "message": message}}


def succeeded(result: dict) -> bool:
    response = result.get("response") or {}
    return result.get("error") is None and 200 <= int(response.get("status_code") or 0) < 300


def counts(store: BatchStore, record: dict) -> dict:
    results = store.results(record).values()
    done = sum(1 for r in results if succeeded(r))
    return {"total": int((record.get("request_counts") or {}).get("total") or 0), "completed": done,
            "failed": len(results) - done}


def output(store: BatchStore, record: dict) -> list[dict]:
    """The results written so far, in the order of the input (partial while the batch runs)."""
    results = store.results(record)
    return [results[index] for index in sorted(results)]


# --------------------------------------------------------------------------- #
# The end of a batch
# --------------------------------------------------------------------------- #

def finish(services: CompatStored, store: BatchStore, record: dict, status: str, error: str = "") -> dict | None:
    """Ends the batch: the requests left fail with the reason, the event is written, then the status."""
    if status in FAILURES:
        code, message = FAILURES[status]
        results = store.results(record)
        for index, request in enumerate(store.requests(record)):
            if index not in results:
                store.put_result(record, index, failure_line(request, code, message))
    event_outbox.enqueue(services, event_outbox.BATCH_EVENTS[status], record["id"], status, bool(record.get("owner")))
    now = int(time.time())
    fields = {"status": status, f"{status}_at": now, "request_counts": counts(store, record)}
    if status == "completed":
        fields["finalizing_at"] = now
    if error:
        fields["errors"] = {"object": "list", "data": [{"code": "batch_failed", "message": error[:500],
                                                        "param": None, "line": None}]}
    return store.update(record, **fields)


def cancel(services: CompatStored, store: BatchStore, record: dict) -> dict:
    """Idempotent: a batch cancelling or cancelled is returned as it is."""
    if record.get("status") in ("cancelling", "cancelled"):
        return record
    record = store.update(record, status="cancelling", cancelling_at=int(time.time())) or record
    line = _lines.get(record["id"])
    if line is not None and not line.done():
        line.cancel()                       # the worker ends the batch when the request has stopped
        return record
    return finish(services, store, record, "cancelled") or record


# --------------------------------------------------------------------------- #
# The worker
# --------------------------------------------------------------------------- #

def ensure_worker(services: CompatStored) -> None:
    """Starts the worker of this data folder when a batch is still to run and none runs (no-op when switched off)."""
    if not batch_settings(services).enabled:
        return
    store = store_for(services)
    loop = asyncio.get_running_loop()
    running = _workers.get(str(store.root))
    if running is not None and not running.done() and running.get_loop() is loop:
        return
    if not store.unfinished():
        return
    scheduler = getattr(services, "scheduler", None)
    work = _work(services, store)
    # the scheduler's tracked tasks are cancelled when the engine stops: the request running then runs again later
    task = scheduler._spawn(work) if scheduler is not None and hasattr(scheduler, "_spawn") else loop.create_task(work)
    _workers[str(store.root)] = task


async def _work(services: CompatStored, store: BatchStore) -> None:
    while batch_settings(services).enabled:
        waiting = store.unfinished()
        if not waiting:
            return
        await run_batch(services, store, waiting[0])


async def run_batch(services: CompatStored, store: BatchStore, record: dict) -> None:
    try:
        while batch_settings(services).enabled:
            record = store.reload(record)
            if record is None or record.get("status") in TERMINAL:
                return
            if record.get("status") == "cancelling":
                finish(services, store, record, "cancelled")
                return
            if time.time() > float(record.get("expires_at") or 0):
                finish(services, store, record, "expired")
                return
            requests, results = store.requests(record), store.results(record)
            todo = [index for index in range(len(requests)) if index not in results]
            if not todo:
                finish(services, store, record, "completed")
                return
            await _run_one(services, store, record, todo[0], requests[todo[0]])
    except asyncio.CancelledError:
        raise                               # the engine stops: the request is tried again at the next start
    except Exception as exc:
        logger.exception("Batch %s stopped", record.get("id") if record else "?")
        if record is not None:
            finish(services, store, record, "failed", f"{type(exc).__name__}: {exc}")


async def _run_one(services: CompatStored, store: BatchStore, record: dict, index: int, request: dict) -> None:
    attempts = dict(record.get("attempts") or {})
    tried = int(attempts.get(str(index)) or 0)
    if tried >= MAX_ATTEMPTS:
        store.put_result(record, index, failure_line(request, "interrupted", "The engine stopped while this request "
                                                     f"ran, {tried} times: it was not tried again."))
        store.update(record, request_counts=counts(store, record))
        return
    await wait_for_interactive(services)
    record = store.reload(record)
    if record is None or record.get("status") != "in_progress":
        return                              # cancelled (or removed) while waiting: the loop ends it
    attempts[str(index)] = tried + 1
    store.update(record, attempts=attempts)   # counted before it runs: a stop under it uses the attempt up
    line = asyncio.get_running_loop().create_task(batch_lines.run(services, record["endpoint"], request["body"]))
    _lines[record["id"]] = line
    try:
        await asyncio.wait({line})
    except asyncio.CancelledError:
        line.cancel()
        raise
    finally:
        _lines.pop(record["id"], None)
    if line.cancelled():
        return                              # the batch was cancelled under it: the loop ends it
    status, body = line.result()
    store.put_result(record, index, result_line(request, status, body))
    store.update(record, request_counts=counts(store, record))


def wanted(settings) -> bool:
    """The system job is registered at the start only when batches or the API's webhook events are switched on."""
    raw = settings.integrations.get("openai_api", {}) or {}
    return raw.get("batches") is True or bool(raw.get("event_webhooks"))


async def system_tick(services: CompatStored) -> None:
    """Every 30 s (main.py): the batches left by a stop go on, the webhook events due are sent. Off: returns at once."""
    if batch_settings(services).enabled:
        ensure_worker(services)
    if event_outbox.opted_in(services):
        await event_outbox.flush(services)
