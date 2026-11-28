"""
Signed outbound webhooks: at the end of an automation CarlEgid can POST a small JSON event to n8n, Home Assistant
or a private server.

Rules:
  - off by default (integrations.webhooks.enabled: false): nothing is ever sent until the owner turns it on;
  - only the owner configures the endpoints (Settings > Integrations > Webhooks) and only the owner's automations
    can opt in, one endpoint at a time (the automation dialog lists them; none is selected by default);
  - every request is signed: X-CarlEgid-Signature: v1=<hex HMAC-SHA256(secret, "<timestamp>.<body>")> with
    X-CarlEgid-Timestamp (unix seconds). The receiver recomputes it and refuses a timestamp older than
    REPLAY_WINDOW_S (replay protection; verify_signature() is the reference implementation);
  - the signing secret is generated here, shown once, kept as a protected file (data/secrets/webhook_<id>, mode 600)
    and never travels in the payload; the payload has the automation id/title, status and chat id; the report
    excerpt only for endpoints that opt in to it, with the secrets masked (secret_scan.redact_secrets), and never
    for a chat holding confidential health / legal / financial data (engine/security/privacy/sensitive.py: "report_withheld");
  - SSRF guard, as the rest of the code: only http(s); public addresses are allowed; private (LAN) addresses and this
    computer only when the endpoint was created with "allow local network" (n8n / Home Assistant usually live
    there), and never CarlEgid's own services (engine, interface, Ollama, ComfyUI ports of this computer);
    link-local (cloud metadata), multicast and reserved addresses never. Checked again before every attempt, and
    redirects are not followed. DNS rebinding (server.rebinding_guard, on by default): the request connects to the
    very address that was checked (the URL's name stays in the Host header and in the TLS name check), so a name
    that changes its address between the check and the connection cannot redirect the POST to a blocked address;
  - bounded retries: max_attempts (default 3) on network errors, 429 and 5xx, with a short back-off; a 4xx is final.
Every send is logged (endpoint name, event, outcome) and the last outcome is shown in the list.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import socket
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from engine.core.platform.os_support import protect_secret_file
from engine.core.ids import is_valid_id, new_id, utc_now_iso
from engine.core.platform.network import pinned_request  # noqa: F401 - re-exported (tests, callers)
from engine.core.platform.pinned_http import pin_target
from engine.storage.database import Database
from engine.core.service_views import ChatAgenda, ConversationStorage, Scheduling

logger = logging.getLogger(__name__)

SIGNATURE_HEADER = "X-CarlEgid-Signature"
TIMESTAMP_HEADER = "X-CarlEgid-Timestamp"
EVENT_HEADER = "X-CarlEgid-Event"
DELIVERY_HEADER = "X-CarlEgid-Delivery"
SIGNATURE_VERSION = "v1"
REPLAY_WINDOW_S = 300
EVENT_COMPLETED = "automation.completed"
EVENT_FAILED = "automation.failed"
EVENT_TEST = "webhook.test"
BACKOFF_S = (1.0, 4.0)
MAX_URL_CHARS = 2000
MAX_NAME_CHARS = 80
MAX_ENDPOINTS = 20
MAX_ERROR_CHARS = 300
SECRET_FILE = "webhook_{id}"
USER_AGENT = "CarlEgid-webhook/1"

_background: set[asyncio.Task] = set()       # sends started without the scheduler, until they finish


# ---------------------------------------------------------------------------
# Signature
# ---------------------------------------------------------------------------

def sign(secret: str, timestamp: int, body: bytes) -> str:
    """The signature header value of a body sent at `timestamp`."""
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"{SIGNATURE_VERSION}={digest}"


def verify_signature(secret: str, timestamp: str | int, signature: str, body: bytes, now: float | None = None,
                     tolerance_s: int = REPLAY_WINDOW_S) -> bool:
    """What a receiver does: the timestamp is recent (no replay) and the signature matches (constant time)."""
    try:
        moment = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs((time.time() if now is None else now) - moment) > tolerance_s:
        return False
    return hmac.compare_digest(sign(secret, moment, body).encode(), str(signature or "").encode())


# ---------------------------------------------------------------------------
# SSRF guard
# ---------------------------------------------------------------------------

def protected_ports(settings: Any) -> set[int]:
    """Ports of CarlEgid's own services on this computer: never a webhook target."""
    ports = {int(settings.server.engine_port), int(settings.server.interface_port),
             int(getattr(settings.server, "artifacts_port", 0) or 0)} - {0}
    for url in (getattr(settings.ollama, "base_url", ""), getattr(getattr(settings, "comfyui", None), "base_url", "")):
        try:
            parts = urlsplit(url or "")
            if parts.port:
                ports.add(parts.port)
        except ValueError:
            continue
    return ports


def _address(value: str):
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return None
    return address.ipv4_mapped if address.version == 6 and address.ipv4_mapped else address


def classify_address(address) -> str:
    """"public" | "local" (private LAN, VPN shared space, this computer) | "forbidden" (link-local, multicast...)."""
    if address.is_link_local or address.is_multicast or address.is_unspecified or address.is_reserved:
        return "forbidden"
    if address.is_loopback or address.is_private or address in ipaddress.ip_network("100.64.0.0/10"):
        return "local"
    return "public" if address.is_global else "forbidden"


async def check_target(url: str, allow_lan: bool, own_ports: set[int]) -> str | None:
    """None when the webhook may be sent to `url`, otherwise the reason (English, technical: shown in the list)."""
    return (await resolve_target(url, allow_lan, own_ports))[0]


async def resolve_target(url: str, allow_lan: bool, own_ports: set[int]) -> tuple[str | None, str | None]:
    """(reason for a refusal or None, the first checked address to connect to): EVERY address of the name is checked."""
    try:
        parts = urlsplit(url or "")
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return "invalid address", None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "only http(s) addresses are allowed", None
    if parts.username or parts.password:
        return "credentials in the address are not allowed", None
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
    except OSError:
        return f"address not reachable: {parts.hostname}", None
    from engine.core.platform.network import is_this_computer

    checked = None
    for info in infos:
        address = _address(str(info[4][0]))
        if address is None:
            return "invalid address", None
        kind = classify_address(address)
        if kind == "forbidden":
            return "address not allowed (link-local, multicast or reserved)", None
        if kind == "local":
            if not allow_lan:
                return "local network address: allow it explicitly for this endpoint", None
            if (address.is_loopback or is_this_computer(str(address))) and port in own_ports:
                return "CarlEgid's own services are never a webhook target", None
        checked = checked or str(address)
    if checked is None:
        return f"address not reachable: {parts.hostname}", None
    return None, checked


# ---------------------------------------------------------------------------
# Endpoints (owner only)
# ---------------------------------------------------------------------------

def _record(row) -> dict[str, Any]:
    return {"id": row["id"], "name": row["name"], "url": row["url"], "allow_lan": bool(row["allow_lan"]),
            "include_report": bool(row["include_report"]), "last_status": row["last_status"],
            "last_sent_at": row["last_sent_at"], "created_at": row["created_at"]}


def validate_url(url: str) -> str:
    url = (url or "").strip()
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise ValueError("invalid address") from exc
    if len(url) > MAX_URL_CHARS or parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("only http(s) addresses are allowed")
    if parts.username or parts.password:
        raise ValueError("credentials in the address are not allowed")
    return url


class WebhookStore:
    def __init__(self, database: Database, secrets_dir: Path):
        self._db = database
        self._dir = Path(secrets_dir)

    def _secret_path(self, endpoint_id: str) -> Path:
        if not is_valid_id(endpoint_id):
            raise ValueError("invalid endpoint id")
        return self._dir / SECRET_FILE.format(id=endpoint_id)

    def _write_secret(self, endpoint_id: str) -> str:
        """A new signing secret in a file readable only by this user (as the channel tokens)."""
        import os

        secret = "whsec_" + secrets.token_urlsafe(32)
        self._dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self._dir, 0o700)
        path = self._secret_path(endpoint_id)
        temporary = path.with_name(f".{path.name}.tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(secret)
        protect_secret_file(temporary)
        os.replace(temporary, path)
        return secret

    def secret(self, endpoint_id: str) -> str:
        try:
            return self._secret_path(endpoint_id).read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            return ""

    def create(self, name: str, url: str, allow_lan: bool = False, include_report: bool = False) -> tuple[dict, str]:
        """New endpoint; returns (record, signing secret). The secret is returned only here and by rotate()."""
        url = validate_url(url)
        if len(self.list()) >= MAX_ENDPOINTS:
            raise ValueError("too many endpoints")
        endpoint_id = new_id()
        clean_name = re.sub(r"\s+", " ", name or "").strip()[:MAX_NAME_CHARS] or urlsplit(url).hostname or "webhook"
        secret = self._write_secret(endpoint_id)
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO webhook_endpoints (id, name, url, allow_lan, include_report, created_at) "
                         "VALUES (?, ?, ?, ?, ?, ?)",
                         (endpoint_id, clean_name, url, int(bool(allow_lan)), int(bool(include_report)), utc_now_iso()))
        return self.get(endpoint_id), secret

    def rotate(self, endpoint_id: str) -> str | None:
        return self._write_secret(endpoint_id) if self.get(endpoint_id) else None

    def get(self, endpoint_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM webhook_endpoints WHERE id = ?", (endpoint_id,))
        return _record(rows[0]) if rows else None

    def list(self) -> list[dict[str, Any]]:
        return [_record(row) for row in self._db.query("SELECT * FROM webhook_endpoints ORDER BY created_at")]

    def delete(self, endpoint_id: str) -> bool:
        with self._db.transaction() as conn:
            deleted = conn.execute("DELETE FROM webhook_endpoints WHERE id = ?", (endpoint_id,)).rowcount > 0
        if deleted:
            try:
                self._secret_path(endpoint_id).unlink(missing_ok=True)
            except (OSError, ValueError):
                pass
        return deleted

    def record_status(self, endpoint_id: str, status: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE webhook_endpoints SET last_status = ?, last_sent_at = ? WHERE id = ?",
                         (status[:200], utc_now_iso(), endpoint_id))


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------

def webhook_options(settings: Any) -> dict[str, Any]:
    from engine.core.settings import integration_options

    return integration_options(settings, "webhooks")


def automation_payload(event: str, task: dict, status: str, conversation_id: str | None, report: str = "",
                       error: str = "", include_report: bool = False, max_report_chars: int = 2000) -> dict[str, Any]:
    """What an automation event carries: no secrets, no settings; the report (masked) only when the endpoint opts in."""
    payload: dict[str, Any] = {
        "event": event, "delivery_id": new_id(), "sent_at": utc_now_iso(),
        "automation": {"id": task.get("id"), "title": task.get("title")},
        "status": status, "conversation_id": conversation_id,
    }
    if include_report:
        from engine.coding.verification.security.secret_scan import redact_secrets

        if report:
            payload["report"] = redact_secrets(str(report)[:max(0, int(max_report_chars))])[0]
        if error:
            payload["error"] = redact_secrets(str(error)[:MAX_ERROR_CHARS])[0]
    return payload


async def send_event(services: Scheduling, endpoint: dict, event: str, payload: dict, client=None) -> str:
    """Signs and POSTs one event with bounded retries; returns (and records) the outcome."""
    import httpx

    from engine.core.platform.http_client import make_client

    store = services.webhooks
    options = webhook_options(services.settings)
    attempts = max(1, min(int(options.get("max_attempts") or 1), 10))
    timeout = float(options.get("timeout_s") or 10)
    secret = store.secret(endpoint["id"])
    if not secret:
        status = "not sent: the signing secret is missing (rotate it)"
        store.record_status(endpoint["id"], status)
        return status
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    own_ports = protected_ports(services.settings)
    pin = bool(getattr(services.settings.server, "rebinding_guard", True))
    status = "not sent"
    owned_client = client is None
    client = client or make_client("online", timeout=timeout, follow_redirects=False)
    try:
        for attempt in range(attempts):
            problem, address = await resolve_target(endpoint["url"], endpoint["allow_lan"], own_ports)   # DNS may change
            if problem:
                status = f"refused: {problem}"
                break
            timestamp = int(time.time())
            headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT, EVENT_HEADER: event,
                       DELIVERY_HEADER: str(payload.get("delivery_id") or ""), TIMESTAMP_HEADER: str(timestamp),
                       SIGNATURE_HEADER: sign(secret, timestamp, body)}
            # connect to the address just checked: a name re-resolved by the client could point elsewhere now
            target, headers, extensions = pin_target(endpoint["url"], address if pin else None, headers)
            retry = True
            try:
                response = await client.post(target, content=body, headers=headers, extensions=extensions)
                status = f"HTTP {response.status_code}"
                if 200 <= response.status_code < 300:
                    status = f"ok ({response.status_code})"
                    break
                retry = response.status_code == 429 or response.status_code >= 500
            except httpx.HTTPError as exc:
                status = f"error: {type(exc).__name__}"
            if not retry or attempt == attempts - 1:
                break
            await asyncio.sleep(BACKOFF_S[min(attempt, len(BACKOFF_S) - 1)])
    finally:
        if owned_client:
            await client.aclose()
    logger.info("Webhook %s (%s) -> %s: %s", endpoint["name"], event, endpoint["url"], status)
    store.record_status(endpoint["id"], status)
    return status


def _owner_task(services: ConversationStorage, task: dict) -> bool:
    from engine.security.auth.access_policy import user_is_owner

    user_id = task.get("user_id")
    return user_id is None or user_is_owner(services.users.get(user_id))


async def notify_automation(services: ChatAgenda, task: dict, status: str, conversation_id: str | None,
                            report: str = "", error: str = "", client=None) -> list[str]:
    """Sends the end-of-run event of an automation to the endpoints it opted in to (nothing when webhooks are off)."""
    store = getattr(services, "webhooks", None)
    endpoint_ids = [str(i) for i in task.get("webhooks") or []]
    if store is None or not endpoint_ids or not webhook_options(services.settings).get("enabled"):
        return []
    if not _owner_task(services, task):              # only the owner's automations (also if the role changed later)
        return []
    event = EVENT_COMPLETED if status == "completed" else EVENT_FAILED
    max_chars = int(webhook_options(services.settings).get("max_report_chars") or 0)
    # A chat holding confidential data (engine/security/privacy/sensitive.py): no dialog is possible here, so the report and
    # error excerpts are never attached; the event itself (automation, status) still goes
    from engine.security.privacy.sensitive import WITHHELD, chat_categories

    confidential = bool(chat_categories(services, conversation_id))
    outcomes = []
    for endpoint_id in dict.fromkeys(endpoint_ids):
        endpoint = store.get(endpoint_id)
        if endpoint is None:                         # deleted meanwhile
            continue
        payload = automation_payload(event, task, status, conversation_id, report, error,
                                     endpoint["include_report"] and not confidential, max_chars)
        if confidential and endpoint["include_report"]:
            payload["report_withheld"] = WITHHELD
        outcomes.append(await send_event(services, endpoint, event, payload, client=client))
    return outcomes


def schedule_automation_webhooks(services: ChatAgenda, task: dict, status: str, conversation_id: str | None,
                                 report: str = "", error: str = "") -> None:
    """Fire-and-forget at the end of a run: the retries never delay the notification or the next task."""
    if not task.get("webhooks") or not webhook_options(services.settings).get("enabled"):
        return

    async def run() -> None:
        try:
            await notify_automation(services, task, status, conversation_id, report, error)
        except Exception:
            logger.exception("Webhook of the automation %s not sent", task.get("title"))

    scheduler = getattr(services, "scheduler", None)
    try:
        if scheduler is not None and hasattr(scheduler, "_spawn"):
            scheduler._spawn(run())                  # tracked: cancelled when the engine stops
        else:
            # its own name: rebinding `task` gave run() the asyncio.Task instead of the automation (review 2026-10-29)
            job = asyncio.get_running_loop().create_task(run())
            _background.add(job)                     # the loop keeps only weak references: never lost to the GC
            job.add_done_callback(_background.discard)
    except RuntimeError:                             # no running loop (synchronous caller in a test)
        logger.debug("Webhook not scheduled: no event loop")
