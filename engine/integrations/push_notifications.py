"""
Web Push notifications: reminders, finished answers and permission requests reach
the user even when the CarlEgid page is closed (or on the phone).

The browser subscribes through its own push service (Google, Mozilla, Apple) and
gives us an endpoint; we send it an encrypted message signed with our VAPID key
(created on first use in data/push/). Messages contain only a title and a short
text (for a chat holding confidential health / legal / financial data only "the answer is
ready": engine/security/privacy/sensitive.py). Sending needs Internet access; a subscription the push
service reports as gone is removed.

Backends, detected (nothing is installed): pywebpush + py_vapid when present, otherwise
the minimal sender of webpush_lite.py (only the `cryptography` package); without either
push is unavailable and the interface falls back to in-page notifications (shown while a
CarlEgid page is open, also in the background).

Endpoints of users connected from the network are checked at subscription time (public site only) AND again
before every send: a name that resolved to a public address when the device subscribed can be pointed later at an
address of the local network (DNS rebinding), and the engine would then POST into the LAN on that user's behalf.
With server.rebinding_guard (on by default) the send also connects to the very address that was checked (the name
kept in the Host header and the TLS check), so a name that changes its address between the check and the connection
cannot redirect the POST either; such a send always goes through webpush_lite.py (pywebpush resolves the name itself,
and `cryptography`, all webpush_lite needs, is a dependency of pywebpush too).
Subscriptions stored before the `restricted` column existed are recognised by the account role.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from engine.core.platform.os_support import protect_secret_file
from engine.core.ids import utc_now_iso
from engine.core.platform.network import resolve_public_url
from engine.core.background_tasks import background
from engine.storage.database import Database

logger = logging.getLogger(__name__)

VAPID_CONTACT = "mailto:carlegid@localhost"
GONE_STATUS_CODES = {404, 410}
MAX_BODY_CHARS = 300

def detect_backend() -> str | None:
    """'pywebpush', 'builtin' (cryptography only) or None (push unavailable)."""
    try:
        import py_vapid  # noqa: F401
        import pywebpush  # noqa: F401
        return "pywebpush"
    except ImportError:
        pass
    try:
        import cryptography.hazmat.primitives.ciphers.aead  # noqa: F401
        return "builtin"
    except ImportError:
        return None


class PushService:
    def __init__(self, database: Database, keys_dir: Path, backend: str | None | bool = True, settings: Any = None):
        self._db = database
        self._settings = settings                     # read at send time: server.rebinding_guard
        self._private_key_file = keys_dir / "vapid_private.pem"
        self._public_key: str | None = None
        # True = detect on first use: importing pywebpush costs ~0.26 s, not worth paying at every engine start
        self._backend: str | None = None if backend is True else (backend or None)
        self._detected = backend is not True

    @property
    def backend(self) -> str | None:
        if not self._detected:
            self._backend, self._detected = detect_backend(), True
        return self._backend

    @backend.setter
    def backend(self, value: str | None) -> None:
        self._backend, self._detected = value or None, True

    @property
    def available(self) -> bool:
        return self.backend is not None

    # ------------------------------------------------------------------ #
    # Keys
    # ------------------------------------------------------------------ #

    def public_key(self) -> str:
        """Application server key the browser needs to subscribe (base64url), creating the key pair on first use."""
        if self._public_key is None and self.backend == "builtin":
            from engine.integrations import webpush_lite
            self._public_key = webpush_lite.public_key_b64(webpush_lite.load_or_create_key(self._private_key_file))
        if self._public_key is None:
            from cryptography.hazmat.primitives import serialization
            from py_vapid import Vapid

            if self._private_key_file.exists():
                vapid = Vapid.from_file(str(self._private_key_file))
            else:
                self._private_key_file.parent.mkdir(parents=True, exist_ok=True)
                vapid = Vapid()
                vapid.generate_keys()
                vapid.save_key(str(self._private_key_file))
                protect_secret_file(self._private_key_file)
            raw = vapid.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
            self._public_key = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
        return self._public_key

    # ------------------------------------------------------------------ #
    # Subscriptions
    # ------------------------------------------------------------------ #

    def subscribe(self, user_id: str | None, subscription: dict[str, Any], *, restricted: bool = False) -> None:
        """Stores a device; `restricted` marks a subscription made by a network user (endpoint re-checked at send)."""
        keys = subscription.get("keys") or {}
        endpoint = str(subscription.get("endpoint") or "")
        if not endpoint.startswith("https://") or not keys.get("p256dh") or not keys.get("auth"):
            raise ValueError("invalid push subscription")
        with self._db.transaction() as conn:
            conn.execute("INSERT OR REPLACE INTO push_subscriptions (endpoint, user_id, p256dh, auth, created_at, restricted) "
                         "VALUES (?, ?, ?, ?, ?, ?)",
                         (endpoint, user_id, keys["p256dh"], keys["auth"], utc_now_iso(), 1 if restricted else 0))

    def unsubscribe(self, endpoint: str, *, user_id: str | None = None, any_user: bool = True) -> None:
        """Removes a device; with any_user=False only when it belongs to `user_id` (requests from the API)."""
        with self._db.transaction() as conn:
            if any_user:
                conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
            else:
                conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ? AND user_id IS ?", (endpoint, user_id))

    def count(self, user_id: str | None) -> int:
        return self._db.query("SELECT COUNT(*) FROM push_subscriptions WHERE user_id IS ?", (user_id,))[0][0]

    # ------------------------------------------------------------------ #
    # Sending
    # ------------------------------------------------------------------ #

    def _rebinding_guard(self) -> bool:
        return bool(getattr(getattr(self._settings, "server", None), "rebinding_guard", True))

    def _send_one(self, row, payload: str, address: str | None = None) -> int | None:
        """Sends to one subscription; returns the HTTP status reported on failure (None when delivered). With
        `address` (checked) the connection is pinned to it: always the built-in sender, which can do that."""
        if self.backend == "builtin" or address:
            return self._send_builtin(row, payload, address)
        from pywebpush import WebPushException, webpush

        from engine.integrations.webpush_lite import TTL_S

        try:
            webpush(subscription_info={"endpoint": row["endpoint"], "keys": {"p256dh": row["p256dh"], "auth": row["auth"]}},
                    data=payload, vapid_private_key=str(self._private_key_file), vapid_claims={"sub": VAPID_CONTACT},
                    timeout=15, ttl=TTL_S)                # its default, 0, drops the notice for a phone that is offline
            return None
        except WebPushException as exc:
            return exc.response.status_code if exc.response is not None else 0
        except Exception as exc:                      # network down, DNS failure...
            logger.info("Push notification not sent: %s", exc)
            return 0

    def _send_builtin(self, row, payload: str, address: str | None = None) -> int | None:
        from engine.integrations import webpush_lite

        try:
            key = webpush_lite.load_or_create_key(self._private_key_file)
            pinned = {"address": address} if address else {}      # unpinned: the plain call, as before
            status = webpush_lite.send(row["endpoint"], row["p256dh"], row["auth"], payload, key, VAPID_CONTACT,
                                       **pinned)
        except Exception as exc:                      # network down, DNS failure, broken subscription keys...
            logger.info("Push notification not sent: %s", exc)
            return 0
        return None if 200 <= status < 300 else status

    def _network_user(self, user_id: str | None) -> bool:
        """True for an account with the 'user' role (connected from the network); the guest/owner is None."""
        if user_id is None:
            return False
        rows = self._db.query("SELECT role FROM users WHERE id = ?", (user_id,))
        return bool(rows) and rows[0][0] != "admin"

    async def send(self, user_id: str | None, title: str, body: str, conversation_id: str | None = None) -> int:
        """Sends the notification to every device of the user; returns how many were delivered."""
        if not self.available:
            return 0
        rows = self._db.query("SELECT * FROM push_subscriptions WHERE user_id IS ?", (user_id,))
        if not rows:
            return 0
        self.public_key()            # makes sure the key pair exists
        from engine.security.privacy.sensitive import chat_categories, push_notice

        if conversation_id and chat_categories(SimpleNamespace(database=self._db), conversation_id):
            body = push_notice()     # a confidential chat (health, legal, financial): no excerpt on a lock screen
        payload = json.dumps({"title": title[:120], "body": body[:MAX_BODY_CHARS], "conversation_id": conversation_id}, ensure_ascii=False)
        network_user = self._network_user(user_id)
        delivered = 0
        pin = self._rebinding_guard()
        for row in rows:
            address = None
            if network_user or row["restricted"]:
                problem, address = await resolve_public_url(row["endpoint"])
                if problem:                           # the name now points into the local network: never POST there
                    logger.warning("Push notification not sent to %s: %s", row["endpoint"][:80], problem)
                    continue
                address = address if pin else None    # connect to what was checked, not to a fresh resolution
            status = await asyncio.to_thread(self._send_one, row, payload, address)
            if status is None:
                delivered += 1
            elif status in GONE_STATUS_CODES:
                self.unsubscribe(row["endpoint"])
        return delivered

    def schedule_send(self, user_id: str | None, title: str, body: str, conversation_id: str | None = None) -> None:
        """Fire-and-forget version for code that only records a notification (does nothing outside an event loop)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        # kept by the engine's tracker until it ends (no send lost to the GC; cancelled at shutdown, AR-18)
        background.track(loop.create_task(self.send(user_id, title, body, conversation_id)))
