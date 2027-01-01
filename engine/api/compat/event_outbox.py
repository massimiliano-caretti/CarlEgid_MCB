"""
Lifecycle events of the /v1 API sent as signed webhooks through a durable outbox (A63-07), opt-in.

What is sent, and when
  batch.completed / batch.failed / batch.expired / batch.cancelled    a /v1 batch ended (batch_worker.py)
  response.completed / .failed / .cancelled / .incomplete             a BACKGROUND /v1 response ended
                                                                      (responses_state.py)
  Only for the owner's own batches and responses (a local client, or a key of the owner's account), only while
  integrations.webhooks.enabled is on, and only to the endpoints named in integrations.openai_api.event_webhooks
  (their ids or names, from Settings > Integrations > Webhooks; empty by default: nothing is ever written).

What an event carries: its id, type and time, and data {"id", "status"}: the opaque id of the batch or response and
its status, nothing else (no prompt, no answer, no account). The receiver fetches the rest with its own key.

Durable and never twice the work
  enqueue() writes one file per event, data/v1_events/<event id>.json, atomically, BEFORE the batch is marked ended:
  a stop between the two ends the batch again at the next start, and the event id is derived from the event's
  type and object id, so the second enqueue finds the file and adds nothing. Each endpoint's delivery is tracked in
  the file (pending / delivered / failed, attempts, next try). flush() sends the due deliveries through the signed
  sender of the automations (engine/integrations/webhooks.send_event: the HMAC signature, the SSRF checks, its own
  short retries), the stored body as it is: the event id is the delivery id of every try, and a retry re-sends the
  stored event, it NEVER runs a model again. An attempt is counted before it is sent (a stop mid-send uses it up):
  at most MAX_DELIVERIES per endpoint, BACKOFF_S apart; a 4xx answer (not 429) or a refused address is final.
  Ended events are removed KEEP_DAYS after they were made. A system job (every 30 s, main.py) sends what is due.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from pathlib import Path

from engine.api.compat.batch_store import read_json, write_json
from engine.core.service_views import Scheduling, SettingsView

logger = logging.getLogger(__name__)

FOLDER = "v1_events"
MAX_DELIVERIES = 5
BACKOFF_S = (30, 120, 600, 3600)
KEEP_DAYS = 7
PENDING, DELIVERED, FAILED = "pending", "delivered", "failed"
BATCH_EVENTS = {"completed": "batch.completed", "failed": "batch.failed", "expired": "batch.expired",
                "cancelled": "batch.cancelled"}
RESPONSE_EVENTS = {"completed": "response.completed", "failed": "response.failed", "cancelled": "response.cancelled",
                   "incomplete": "response.incomplete"}

_flushing: set[str] = set()          # outbox folders being sent now (one flush at a time per folder)
_background: set[asyncio.Task] = set()


def root_of(services: SettingsView) -> Path:
    return (Path(services.settings.paths.data_dir) / FOLDER).resolve()


def event_id(kind: str, object_id: str) -> str:
    """Stable: the same event of the same batch or response always has the same id (object ids are random)."""
    return "evt_" + hashlib.sha256(f"{kind}:{object_id}".encode()).hexdigest()[:32]


def _refs(services: SettingsView) -> list[str]:
    raw = (services.settings.integrations.get("openai_api", {}) or {}).get("event_webhooks") or []
    return [str(ref) for ref in raw] if isinstance(raw, list) else []


def _webhooks_on(services: SettingsView) -> bool:
    from engine.integrations.webhooks import webhook_options

    return bool(webhook_options(services.settings).get("enabled"))


def opted_in(services: SettingsView) -> bool:
    """Cheap (no I/O): something may be sent at all."""
    return bool(_refs(services)) and _webhooks_on(services)


def targets(services: Scheduling) -> list[str]:
    """The ids of the opted-in endpoints that exist (named by id or by name in event_webhooks)."""
    store = getattr(services, "webhooks", None)
    if store is None or not opted_in(services):
        return []
    refs = set(_refs(services))
    return [e["id"] for e in store.list() if e["id"] in refs or e["name"] in refs]


def enqueue(services: Scheduling, kind: str, object_id: str, status: str, owner: bool) -> str | None:
    """Writes the event for the opted-in endpoints (None: not the owner's, or nothing opted in) and sends it soon."""
    if not owner or not kind:
        return None
    endpoints = targets(services)
    if not endpoints:
        return None
    identifier = event_id(kind, object_id)
    path = root_of(services) / f"{identifier}.json"
    if not path.exists():
        now = time.time()
        payload = {"id": identifier, "delivery_id": identifier, "object": "event", "type": kind,
                   "created_at": int(now), "data": {"id": object_id, "status": status}}
        deliveries = {e: {"state": PENDING, "attempts": 0, "next_at": 0.0, "last": ""} for e in endpoints}
        write_json(path, {"id": identifier, "created": now, "payload": payload, "deliveries": deliveries})
    kick(services)
    return identifier


def kick(services: Scheduling) -> None:
    """A flush now, in the background (the system job catches up when there is no running loop)."""
    async def run() -> None:
        try:
            await flush(services)
        except Exception:
            logger.exception("Webhook events not sent")

    try:
        task = asyncio.get_running_loop().create_task(run())
    except RuntimeError:
        return
    _background.add(task)
    task.add_done_callback(_background.discard)


def _final(status: str) -> bool:
    """A delivery outcome that another try would not change."""
    if status.startswith("not sent"):
        return True
    if status.startswith("refused:"):
        return "not reachable" not in status
    if status.startswith("HTTP 4"):
        return status != "HTTP 429"
    return False


async def _deliver(services: Scheduling, path: Path, record: dict, endpoint_id: str, now: float, client) -> bool:
    from engine.integrations.webhooks import send_event

    delivery = record["deliveries"][endpoint_id]
    endpoint = services.webhooks.get(endpoint_id) if services.webhooks is not None else None
    if endpoint is None:
        delivery.update(state=FAILED, last="the endpoint was deleted")
        write_json(path, record)
        return False
    delivery["attempts"] += 1
    delivery["next_at"] = now + BACKOFF_S[min(delivery["attempts"] - 1, len(BACKOFF_S) - 1)]
    write_json(path, record)                                   # counted before the send: a stop mid-send uses it
    payload = record["payload"]
    status = await send_event(services, endpoint, payload["type"], payload, client=client)
    delivery["last"] = status
    if status.startswith("ok"):
        delivery["state"] = DELIVERED
    elif _final(status) or delivery["attempts"] >= MAX_DELIVERIES:
        delivery["state"] = FAILED
    write_json(path, record)
    return delivery["state"] == DELIVERED


async def flush(services: Scheduling, client=None, now: float | None = None) -> int:
    """Sends the due deliveries; returns how many were delivered. Webhooks off: nothing is tried (nothing used up)."""
    root = root_of(services)
    key = str(root)
    if key in _flushing or not root.is_dir() or not _webhooks_on(services):
        return 0
    _flushing.add(key)
    delivered = 0
    try:
        paths = sorted(root.glob("evt_*.json"))
        for path in paths:
            record = read_json(path)
            if not isinstance(record, dict) or not isinstance(record.get("deliveries"), dict):
                continue
            moment = time.time() if now is None else now
            for endpoint_id, delivery in list(record["deliveries"].items()):
                if delivery.get("state") == PENDING and float(delivery.get("next_at") or 0) <= moment:
                    delivered += await _deliver(services, path, record, endpoint_id, moment, client)
            ended = all(d.get("state") != PENDING for d in record["deliveries"].values())
            if ended and moment - float(record.get("created") or moment) > KEEP_DAYS * 86400:
                path.unlink(missing_ok=True)
    finally:
        _flushing.discard(key)
    return delivered

