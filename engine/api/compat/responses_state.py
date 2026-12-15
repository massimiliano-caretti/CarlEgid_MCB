"""
Stateful and background responses of /v1/responses (A63-04), on only with integrations.openai_api.stored_responses.

  store: true            the response is kept (engine/api/compat/responses_store.py) under an opaque random id
  previous_response_id   the stored conversation of that response (its input and output items) goes before the new
                         input; a response of another account, or of another key when the caller's key is scoped,
                         is "not found" (404), never "forbidden"
  background: true       (needs store: true; not with stream) the answer is 202-like: the response comes back at once
                         "queued" and runs as a task; GET /v1/responses/{id} reads its status, POST .../cancel stops
                         it (idempotent: a cancelled response stays cancelled). After a restart a response left
                         queued or in_progress has no live task and is reported "failed" with the error code
                         "interrupted". The turn journal's rows need a chat (a foreign key): a "carlegid" agent
                         response keeps its chat's id, the runner journals that turn itself, and the interrupted
                         answer then says the chat holds the interrupted turn (Continue resumes it in CarlEgid);
                         a local model's response has no chat and no journal row. At its end an owner's background
                         response writes a response.<status> webhook event when integrations.openai_api
                         .event_webhooks names endpoints (A63-07, event_outbox.py: its id and status only)
  Idempotency-Key       a second request with the same header, account and key gets the first response back as it
                         is now (completed, or still in progress), never a second run

With the setting off nothing here runs: the route is the stateless one, byte for byte.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable

from fastapi import Request
from fastapi.responses import StreamingResponse

from engine.api.compat.common import api_caller
from engine.api.compat.gpu_admission import caller_access
from engine.api.compat.responses_store import (RUNNING, Caller, ResponseStore, StoreSettings, new_response_id,
                                               store_for)
from engine.core.service_views import Scheduling, SettingsView

if TYPE_CHECKING:
    from engine.agents.runs.turn_journal import TurnJournal

logger = logging.getLogger(__name__)

IDEMPOTENCY_HEADER = "idempotency-key"
MAX_IDEMPOTENCY_KEY = 200
INTERRUPTED = {"code": "interrupted", "message": "The engine stopped while this response was running; send it again."}

# Responses running in this process: id -> its background task (None for a foreground run). Not in here and still
# "queued" / "in_progress" on disk = left by an engine that stopped.
LIVE: dict[str, asyncio.Task | None] = {}


class StatefulError(Exception):
    def __init__(self, status: int, message: str, param: str | None = None, code: str | None = None):
        super().__init__(message)
        self.status, self.message, self.param, self.code = status, message, param, code


def request_caller(request: Request) -> Caller:
    from engine.api.compat.video_jobs import owner_key

    key = api_caller(request)
    return Caller(account=owner_key(caller_access(request)), key_id=key.key_id if key else None,
                  scope=key.scope if key else "full")


def visible(store: ResponseStore, caller: Caller, response_id: str, journal: "TurnJournal | None" = None) -> dict | None:
    """The caller's stored response, with a run left by a stopped engine reported as interrupted."""
    record = store.get(caller, response_id)
    if record is not None and record.get("status") in RUNNING and response_id not in LIVE:
        error = dict(INTERRUPTED)
        chat = record.get("conversation_id")
        if chat and journal is not None and journal.interrupted(chat):
            error["message"] += " Its chat in CarlEgid holds the interrupted turn: Continue there resumes it."
        response = {**record.get("response", {}), "status": "failed", "error": error}
        record = store.update(caller, response_id, status="failed", response=response) or record
    return record


@dataclass
class StatefulRun:
    """One stored response being made: where it is written and what it records."""
    store: ResponseStore
    caller: Caller
    user_id: str | None
    response_id: str
    background: bool
    previous_response_id: str | None
    idempotency_key: str | None
    conversation_in: list[dict] = field(default_factory=list)
    conversation_id: str | None = None          # the chat of a "carlegid" agent response (journaled by the runner)
    on_end: Callable[[str], None] | None = None  # a background run's end (its status): the webhook event (A63-07)

    def extra(self) -> dict:
        """Fields of the response object that differ from the stateless one."""
        return {"store": True, "previous_response_id": self.previous_response_id, "background": self.background}

    def _save(self, response: dict, status: str) -> None:
        self.store.put({"id": self.response_id, "account": self.caller.account, "key_id": self.caller.key_id,
                        "scope": self.caller.scope, "created": response.get("created_at") or time.time(),
                        "status": status, "background": self.background, "idempotency_key": self.idempotency_key,
                        "previous_response_id": self.previous_response_id, "conversation_id": self.conversation_id,
                        "response": response,
                        "conversation": self.conversation_in + list(response.get("output") or [])})

    def _finish(self, response: dict) -> None:
        status = response.get("status") or "incomplete"
        if status in RUNNING:                     # a stream the client left before its end
            status = response["status"] = "incomplete"
        self._save(response, status)

    async def deliver(self, builder: Any, fragments: AsyncIterator[dict], stream: bool):
        LIVE[self.response_id] = None
        if self.background:
            queued = {**builder.final(), "status": "queued"}
            self._save(queued, "queued")
            LIVE[self.response_id] = asyncio.get_running_loop().create_task(self._background(builder, fragments))
            return queued
        self._save(builder.final(), "in_progress")
        if stream:
            return StreamingResponse(self._streamed(builder, fragments), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache"})
        try:
            async for _ in builder.stream(fragments):
                pass
        finally:
            LIVE.pop(self.response_id, None)
            self._finish(builder.final())
        return builder.final()

    async def _streamed(self, builder: Any, fragments: AsyncIterator[dict]) -> AsyncIterator[str]:
        try:
            async for event in builder.stream(fragments):
                yield event
        finally:
            LIVE.pop(self.response_id, None)
            self._finish(builder.final())

    async def _background(self, builder: Any, fragments: AsyncIterator[dict]) -> None:
        try:
            self._save(builder.final(), "in_progress")
            async for _ in builder.stream(fragments):
                pass
            self._finish(builder.final())
        except asyncio.CancelledError:
            builder.output = [item for item in builder.output if item]
            self._save({**builder.final(), "status": "cancelled"}, "cancelled")
            raise
        except Exception as exc:                  # the builder reports the model's errors itself: this is the store's
            logger.warning("Background response %s failed: %s", self.response_id, exc)
            error = {"code": "server_error", "message": f"{type(exc).__name__}: {exc}"}
            self._save({**builder.final(), "status": "failed", "error": error}, "failed")
        finally:
            LIVE.pop(self.response_id, None)
            self._ended()

    def _ended(self) -> None:
        record = self.store.get(self.caller, self.response_id) if self.on_end is not None else None
        if record is not None:
            try:
                self.on_end(str(record.get("status") or ""))
            except Exception:                     # the event is a notice: the response is stored either way
                logger.exception("Event of the background response %s not written", self.response_id)


def _idempotency_key(request: Request) -> str | None:
    if request.scope.get("type") == "websocket":    # a handshake header would name every stream of the connection
        return None
    value = request.headers.get(IDEMPOTENCY_HEADER, "").strip()
    if len(value) > MAX_IDEMPOTENCY_KEY:
        raise StatefulError(400, f"Idempotency-Key: at most {MAX_IDEMPOTENCY_KEY} characters", code="invalid_value")
    return value or None


def prepare(request: Request, services: Scheduling, journal: "TurnJournal | None", body: dict,
            settings: StoreSettings, new_items: list[dict]) -> tuple[dict, StatefulRun | None, dict | None]:
    """
    (body to run, the stored run or None when nothing is to be stored, the stored response of a duplicate request).
    previous_response_id is honoured also with store false (the new response is then not kept).
    """
    store, caller = store_for(services), request_caller(request)
    if body.get("conversation"):
        raise StatefulError(400, "conversation is not supported: use previous_response_id", param="conversation",
                            code="unsupported_parameter")
    wants_store, background = body.get("store") is True, body.get("background") is True
    if background and not wants_store:
        raise StatefulError(400, "background: true needs store: true", param="background")
    if background and body.get("stream"):
        raise StatefulError(400, "background with stream is not supported here: poll GET /v1/responses/{id}",
                            param="stream", code="unsupported_parameter")
    idempotency_key = _idempotency_key(request) if wants_store else None
    if idempotency_key:
        duplicate = store.find_idempotent(caller, idempotency_key)
        if duplicate is not None:
            found = visible(store, caller, duplicate["id"], journal) or duplicate
            return body, None, found.get("response")
    previous_id = body.get("previous_response_id") or None
    if previous_id is not None:
        previous = visible(store, caller, str(previous_id), journal)
        if previous is None:
            raise StatefulError(404, f"Previous response with id '{previous_id}' not found.",
                                param="previous_response_id", code="previous_response_not_found")
        if previous.get("status") != "completed":
            raise StatefulError(400, f"Previous response is {previous.get('status')}: only a completed one continues.",
                                param="previous_response_id")
        body = {**body, "input": list(previous.get("conversation") or []) + new_items}
    if not wants_store:
        return body, None, None
    if not store.make_room(caller.account, settings):
        raise StatefulError(429, f"Too many stored responses still running (at most {settings.max_per_account})",
                            code="rate_limit_exceeded")
    key = api_caller(request)
    run = StatefulRun(store=store, caller=caller, user_id=key.user_id if key else None,
                      response_id=new_response_id(), background=background, previous_response_id=previous_id,
                      idempotency_key=idempotency_key)
    if background:
        run.on_end = end_event(services, run.response_id, bool(caller_access(request).owner))
    return body, run, None


def end_event(services: Scheduling, response_id: str, owner: bool) -> Callable[[str], None] | None:
    """The webhook event of a background response's end (event_outbox.py): None when nothing is opted in."""
    from engine.api.compat import event_outbox

    if not owner or not event_outbox.opted_in(services):
        return None
    return lambda status: event_outbox.enqueue(services, event_outbox.RESPONSE_EVENTS.get(status, ""), response_id,
                                               status, owner)


def retrieve(request: Request, services: SettingsView, journal: "TurnJournal | None", response_id: str) -> dict:
    record = visible(store_for(services), request_caller(request), response_id, journal)
    if record is None:
        raise StatefulError(404, f"Response with id '{response_id}' not found.", code="not_found")
    return record.get("response") or {}


def cancel(request: Request, services: SettingsView, journal: "TurnJournal | None", response_id: str) -> dict:
    """Idempotent: a running background response is stopped and becomes cancelled; a cancelled one stays as it is."""
    store, caller = store_for(services), request_caller(request)
    record = visible(store, caller, response_id, journal)
    if record is None:
        raise StatefulError(404, f"Response with id '{response_id}' not found.", code="not_found")
    if not record.get("background"):
        raise StatefulError(400, "Only a background response can be cancelled.")
    if record.get("status") == "cancelled":
        return record.get("response") or {}
    if record.get("status") not in RUNNING:
        raise StatefulError(400, f"Cannot cancel a response that is {record.get('status')}.")
    task = LIVE.get(response_id)
    response = {**(record.get("response") or {}), "status": "cancelled"}
    store.update(caller, response_id, status="cancelled", response=response)
    if task is not None and not task.done():
        task.cancel()
    return response
