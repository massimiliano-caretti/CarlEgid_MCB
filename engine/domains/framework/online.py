"""
Online access of the domain agents: every use of the network is DECLARED to the user, and a service that needs the
user's consent (e.g. a cloud account such as Blink) is used only after the user's explicit OK.

ensure_online(context, service, purpose) is called by an agent's tool right before it contacts the service:
  - a service without `consent`: a status line "Online: <service> — <purpose>" and the call goes on;
  - a service with `consent`: an active grant of this user lets it go on (status line again); otherwise the user is
    asked ONCE through the normal permission dialog (tool name "online:<key>", always shown: full access and "approve
    all" never answer it), with the choices
        allow_once    this call only
        allow_always  this chat (the session), until the chat ends or the grant is revoked
        allow_hour    a time window of agent.online_consent_window_hours (default 1 hour)
        allow_scope   always (permanent), revocable in Settings > Folder permissions
        deny          refused: the tool tells the model, which tells the user
    and the grant is remembered with its scope;
  - in a turn where nobody can answer (automations, remote channels, network users) nothing is asked: without an
    active grant the call is refused with a message saying how to give the OK.
The permanent and time-window grants are stored per user in data/online_consents.json (they survive a restart; an
expired window is dropped when read); the chat grants live in memory. Revoking (Settings, or revoke()) removes every
grant of that service for the user, the chat grants included.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.domains.framework.spec import OnlineService
from engine.core.i18n import msg
from engine.core.service_views import PermissionsSandbox

logger = logging.getLogger(__name__)

SCOPE_ONCE, SCOPE_CHAT, SCOPE_WINDOW, SCOPE_ALWAYS = "once", "chat", "window", "always"
DECISION_SCOPES = {"allow_once": SCOPE_ONCE, "allow_always": SCOPE_CHAT, "allow_hour": SCOPE_WINDOW,
                   "allow_scope": SCOPE_ALWAYS}
OWNER = "owner"                                   # key of the single-user / owner grants (user_id None)
DEFAULT_WINDOW_HOURS = 1.0


@dataclass
class Grant:
    service: str
    scope: str
    label: str = ""
    granted_at: float = 0.0
    expires_at: float | None = None
    conversation_id: str = ""

    def active(self, now: float | None = None) -> bool:
        return self.expires_at is None or (now or time.time()) < self.expires_at

    def to_dict(self) -> dict[str, Any]:
        return {"service": self.service, "scope": self.scope, "label": self.label, "granted_at": self.granted_at,
                "expires_at": self.expires_at, "conversation_id": self.conversation_id}


class OnlineConsentStore:
    """Grants of the online services, per user (permanent / time window on disk, chat grants in memory)."""

    def __init__(self, path: Path | None):
        self._path = path
        self._lock = threading.Lock()
        self._chat: dict[tuple[str, str, str], Grant] = {}      # (user, conversation, service) -> grant

    @staticmethod
    def _user(user_id: str | None) -> str:
        return str(user_id) if user_id else OWNER

    def _load(self) -> dict[str, dict[str, dict]]:
        if self._path is None or not self._path.exists():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError) as exc:
            logger.warning("Online consents not readable (asked again): %s", exc)
            return {}

    def _save(self, data: dict) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._path.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
            temporary.replace(self._path)
        except OSError as exc:
            logger.warning("Online consent not saved: %s", exc)

    @staticmethod
    def _entries(data: dict, user: str) -> dict:
        """The user's stored entries, made a dict again when the file holds something else there (hand-edited)."""
        entries = data.get(user)
        if not isinstance(entries, dict):
            if entries is not None:
                logger.warning("Online consents of a user not readable: reset (asked again)")
            entries = data[user] = {}
        return entries

    def _stored(self, user: str) -> dict[str, Grant]:
        """The user's stored grants, expired ones left out."""
        now = time.time()
        grants = {}
        stored = self._load().get(user)
        for service, item in (stored if isinstance(stored, dict) else {}).items():
            if not isinstance(item, dict):
                continue
            try:                                         # a hand-edited / damaged entry is ignored (asked again)
                expires = item.get("expires_at")
                grant = Grant(service, str(item.get("scope") or ""), str(item.get("label") or ""),
                              float(item.get("granted_at") or 0), None if expires is None else float(expires))
            except (TypeError, ValueError):
                logger.warning("Online consent of %s not readable (asked again)", service)
                continue
            if grant.scope in (SCOPE_ALWAYS, SCOPE_WINDOW) and grant.active(now):
                grants[service] = grant
        return grants

    def granted(self, user_id: str | None, conversation_id: str, service: str) -> Grant | None:
        """The active grant covering this service for this user in this chat (None = ask)."""
        user = self._user(user_id)
        with self._lock:
            chat = self._chat.get((user, conversation_id, service))
            if chat is not None:
                return chat
            return self._stored(user).get(service)

    def grant(self, user_id: str | None, conversation_id: str, service: OnlineService, scope: str,
              window_hours: float = DEFAULT_WINDOW_HOURS) -> Grant | None:
        """Remembers a grant (SCOPE_ONCE is not remembered: None)."""
        user, now = self._user(user_id), time.time()
        if scope == SCOPE_CHAT:
            grant = Grant(service.key, SCOPE_CHAT, service.label, now, None, conversation_id)
            with self._lock:
                self._chat[(user, conversation_id, service.key)] = grant
            return grant
        if scope not in (SCOPE_WINDOW, SCOPE_ALWAYS):
            return None
        expires = now + max(float(window_hours or DEFAULT_WINDOW_HOURS), 0.01) * 3600 if scope == SCOPE_WINDOW else None
        grant = Grant(service.key, scope, service.label, now, expires)
        with self._lock:
            data = self._load()
            self._entries(data, user)[service.key] = {"scope": scope, "label": service.label, "granted_at": now,
                                                      "expires_at": expires}
            self._save(data)
        return grant

    def revoke(self, user_id: str | None, service: str) -> bool:
        """Removes every grant of the service for the user (stored and chat grants). False when there was none."""
        user = self._user(user_id)
        with self._lock:
            chat_keys = [key for key in self._chat if key[0] == user and key[2] == service]
            for key in chat_keys:
                self._chat.pop(key, None)
            data = self._load()
            entries = data.get(user)
            stored = isinstance(entries, dict) and service in entries
            if stored:
                entries.pop(service, None)
                self._save(data)
        return stored or bool(chat_keys)

    def revoke_user(self, user_id: str) -> int:
        """
        Removes every grant of an account (stored and chat grants): its account was deleted
        (engine/security/auth/account_cleanup.py). Never the owner's ones (no user id). Returns how many were removed.
        """
        if not user_id:
            return 0
        user = self._user(user_id)
        with self._lock:
            chat_keys = [key for key in self._chat if key[0] == user]
            for key in chat_keys:
                self._chat.pop(key, None)
            data = self._load()
            entries = data.pop(user, None)
            if entries is not None:
                self._save(data)
        return len(chat_keys) + (len(entries) if isinstance(entries, dict) else 0)

    def list(self, user_id: str | None) -> list[dict[str, Any]]:
        """Active grants of the user (Settings): permanent and time-window ones, then the chat grants."""
        user = self._user(user_id)
        with self._lock:
            stored = [grant.to_dict() for grant in self._stored(user).values()]
            chats = [grant.to_dict() for key, grant in self._chat.items() if key[0] == user]
        return sorted(stored, key=lambda g: g["service"]) + chats


def store_of(services: PermissionsSandbox) -> OnlineConsentStore:
    """The services' consent store (created on first use, under the data folder)."""
    store = getattr(services, "online_consents", None)
    if store is None:
        data_dir = getattr(getattr(getattr(services, "settings", None), "paths", None), "data_dir", None)
        store = OnlineConsentStore(Path(data_dir) / "online_consents.json" if data_dir else None)
        try:
            services.online_consents = store
        except AttributeError:
            pass
    return store


def window_hours(settings: Any) -> float:
    try:
        return float(getattr(getattr(settings, "agent", None), "online_consent_window_hours", DEFAULT_WINDOW_HOURS)
                     or DEFAULT_WINDOW_HOURS)
    except (TypeError, ValueError):
        return DEFAULT_WINDOW_HOURS


def tool_name(service: OnlineService) -> str:
    """The name the permission dialog shows (never a real tool: no policy can make it automatic)."""
    return f"online:{service.key}"


async def ensure_online(context: Any, service: OnlineService, purpose: str = "") -> str:
    """
    Declares the online use and, for a consent service, makes sure the user said OK. Returns "" when the call may go
    on, else the refusal text for the model (it tells the user; it never retries silently).
    """
    services: PermissionsSandbox = context.services
    what = purpose or service.purpose
    declared = msg("Online: {service} — {purpose}", service=service.label, purpose=what)
    if not service.consent:
        await context.status(declared)
        return ""
    store = store_of(services)
    if store.granted(context.user_id, context.conversation_id, service.key) is not None:
        await context.status(declared)
        return ""
    if not getattr(context, "interactive", False):
        return (f"{service.label} is an online service and the user has not allowed it yet. Nothing was sent. Tell "
                "the user that CarlEgid needs their OK first: they can give it from a chat (CarlEgid asks when the "
                "agent needs it); it can be permanent, for one chat or for a time window, and revoked in Settings.")
    hours = window_hours(services.settings)
    summary = msg("{service} is an online service: {purpose}. CarlEgid contacts it only with your OK.",
                  service=service.label, purpose=what)
    if service.note:
        summary += "\n" + service.note
    report: dict = {}
    allowed = await services.permissions.request(
        context.conversation_id, tool_name(service), {"service": service.key, "purpose": what}, summary, context.emit,
        always_ask=True, report=report,
        extra={"online": {"service": service.key, "label": service.label, "window_hours": hours}})
    if not allowed:
        return (f"The user did not allow {service.label} (online). Nothing was sent; do not try again in this turn "
                "unless the user asks.")
    scope = DECISION_SCOPES.get(str(report.get("decision") or ""), SCOPE_ONCE)
    store.grant(context.user_id, context.conversation_id, service, scope, hours)
    await context.status(declared)
    return ""
