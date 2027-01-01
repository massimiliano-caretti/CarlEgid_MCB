"""
CarlEgidClient: a small client of CarlEgid's HTTP API (the same routes the web interface and the `carlegid` CLI use).

Standard library only (urllib). Authentication: accounts are mandatory and every chat belongs to its account: pass
the session token as `token` (or set CARLEGID_TOKEN), or call login(username, password, code=None) once; it is sent
as "Authorization: Bearer ..." (with the engine's server.local_owner_proof on, a client on this computer also sends
the local owner key: local_proof.py). The address: `base_url`, else CARLEGID_URL, else the engine of this computer found
over HTTPS then HTTP (detect_url). HTTPS is verified against CarlEgid's local certificate authority (local_tls.py:
the engine folder's own with `engine_dir`, an explicit `ca_file`, or pinned on first use from the loopback into
~/.config/carlegid/authority.pem, 0600); an engine of before (self-signed, no authority) only on loopback.

Chat turns are Server-Sent Events: chat() yields every event as a dict ({"type": "token", "text": ...}, "tool_call",
"tool_result", "permission_request", "message_end", "done"...); ask() collects the answer. Permission requests are
answered by the `on_permission` callback (event -> "allow_once" | "allow_always" | "deny" | "confirm_destructive");
without a callback, or when it returns anything else, the request is DENIED: nothing runs without an explicit choice.
"""

from __future__ import annotations

import ipaddress
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from pathlib import Path

from carlegid_client import local_proof, local_tls
from carlegid_client.sse import events_from_lines, json_event

DEFAULT_URL = "http://127.0.0.1:8780"                     # kept for importers: the engine found is detect_url()
LOCAL_URLS = ("https://127.0.0.1:8780", "http://127.0.0.1:8780")
CONFIG_DIR = Path(os.environ.get("CARLEGID_CLIENT_CONFIG_DIR") or Path.home() / ".config" / "carlegid")


def detect_url(config_dir: Path | None = None, engine_dir: Path | None = None) -> str:
    """The engine of this computer: the first of LOCAL_URLS that answers (DEFAULT_URL when none does)."""
    return local_tls.detect(list(LOCAL_URLS), config_dir or CONFIG_DIR, engine_dir) or DEFAULT_URL
DECISIONS = ("allow_once", "allow_always", "deny", "confirm_destructive")
PermissionHandler = Callable[[dict], "str | None"]


class CarlEgidError(Exception):
    """An HTTP error of the engine (status 0 = not reachable); `detail` is the engine's message."""

    def __init__(self, status: int, detail: str):
        super().__init__(f"{status}: {detail}" if status else detail)
        self.status, self.detail = status, detail


@dataclass
class Answer:
    text: str
    conversation_id: str | None
    events: list[dict] = field(default_factory=list)
    denied: list[str] = field(default_factory=list)       # tools whose permission was refused
    error: str = ""                                       # an "error" event of the turn


def _loopback(host: str) -> bool:
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class CarlEgidClient:
    def __init__(self, base_url: str | None = None, token: str | None = None, timeout: float = 30.0, *,
                 ca_file: str | Path | None = None, engine_dir: str | Path | None = None,
                 config_dir: str | Path | None = None):
        self.config_dir = Path(config_dir) if config_dir else CONFIG_DIR
        self.engine_dir = Path(engine_dir) if engine_dir else None
        self.base_url = (base_url or os.environ.get("CARLEGID_URL")
                         or detect_url(self.config_dir, self.engine_dir)).rstrip("/")
        self.token = token if token is not None else os.environ.get("CARLEGID_TOKEN") or None
        self.timeout = timeout
        parsed = urllib.parse.urlparse(self.base_url)
        if parsed.scheme not in ("http", "https"):
            raise ValueError("base_url must start with http:// or https://")
        self._loopback = _loopback(parsed.hostname or "")
        self._ca_file = ca_file
        self._ssl: ssl.SSLContext | None = local_tls.context(self.base_url, self.config_dir, self.engine_dir, ca_file)
        # SEC-16b: this computer's proof (server.local_owner_proof), to an engine on the loopback only (local_proof.py)
        self._local_key = local_proof.LocalKey(local_proof.key_file(self.engine_dir) if self._loopback else None)

    # -- low level ----------------------------------------------------------

    def _open(self, method: str, path: str, body: Any = None, timeout: float | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json, text/event-stream", "User-Agent": "carlegid-python-client"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        key = self._local_key.current()
        if key:
            headers[local_proof.HEADER] = key
        request = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            try:
                return urllib.request.urlopen(request, timeout=timeout, context=self._ssl)
            except urllib.error.URLError as exc:
                # the local authority was made anew: pinned again once over the loopback, then the same request
                if self._ca_file or not (self._loopback and local_tls.is_certificate_error(exc)
                                         and local_tls.repin(self.base_url, self.config_dir)):
                    raise
                self._ssl = local_tls.context(self.base_url, self.config_dir, None)
                return urllib.request.urlopen(request, timeout=timeout, context=self._ssl)
        except urllib.error.HTTPError as exc:
            detail: Any = exc.reason or ""
            try:
                payload = json.loads(exc.read().decode("utf-8", "replace"))
                detail = payload.get("detail", detail) if isinstance(payload, dict) else detail
            except ValueError:
                pass
            raise CarlEgidError(exc.code, str(detail)) from None
        except (urllib.error.URLError, OSError) as exc:
            raise CarlEgidError(0, f"CarlEgid not reachable at {self.base_url} ({getattr(exc, 'reason', exc)})") from None

    def request(self, method: str, path: str, body: Any = None) -> Any:
        with self._open(method, path, body, timeout=self.timeout) as response:
            raw = response.read()
        return json.loads(raw) if raw else None

    def download(self, path: str) -> bytes:
        """GET a file route (a trace file, an export) and return its bytes as they are."""
        with self._open("GET", path, None, timeout=self.timeout) as response:
            return response.read()

    def stream(self, path: str, body: dict) -> Iterator[dict]:
        """POST to a streaming route and yield its Server-Sent Events as dicts."""
        yield from self._events(self._open("POST", path, body, timeout=None))

    def follow(self, path: str) -> Iterator[dict]:
        """GET a streaming route (GET /api/chat/{id}/stream: a running turn again, as the web page reconnects)."""
        yield from self._events(self._open("GET", path, None, timeout=None))

    @staticmethod
    def _events(response: Any) -> Iterator[dict]:
        with response:
            for item in events_from_lines(response):          # the shared parser (sse.py)
                event = json_event(item)
                if event is not None:
                    yield event

    # -- engine API ---------------------------------------------------------

    def health(self) -> dict:
        return self.request("GET", "/api/health")

    def login(self, username: str, password: str, code: str | None = None) -> dict:
        """Sign in: the session token is kept on this client (and returned in "token"); {"totp_required": True}
        when the account needs its authenticator code (call again with `code`). The token is never logged."""
        body = {"username": username, "password": password, **({"code": code} if code else {})}
        answer = self.request("POST", "/api/auth/login", body) or {}
        if answer.get("token"):
            self.token = answer["token"]
        return answer

    def logout(self) -> None:
        if self.token:
            self.request("POST", "/api/auth/logout", {})
        self.token = None

    def models(self) -> list[dict]:
        return self.request("GET", "/api/models") or []

    def conversations(self, project_id: str | None = None) -> list[dict]:
        query = f"?project_id={urllib.parse.quote(project_id)}" if project_id else ""
        return self.request("GET", f"/api/conversations{query}") or []

    def create_conversation(self, title: str | None = None, model: str | None = None,
                            project_id: str | None = None) -> dict:
        return self.request("POST", "/api/conversations", {"title": title, "model": model, "project_id": project_id})

    def conversation(self, conversation_id: str) -> dict:
        return self.request("GET", f"/api/conversations/{urllib.parse.quote(conversation_id)}")

    def resolve_permission(self, request_id: str, decision: str) -> None:
        if decision not in DECISIONS:
            raise ValueError(f"decision must be one of {', '.join(DECISIONS)}")
        self.request("POST", f"/api/permissions/{urllib.parse.quote(request_id)}", {"decision": decision})

    def stop(self, conversation_id: str) -> bool:
        reply = self.request("POST", f"/api/chat/{urllib.parse.quote(conversation_id)}/stop", {}) or {}
        return bool(reply.get("stopped"))

    def tasks(self) -> list[dict]:
        return self.request("GET", "/api/tasks") or []

    def loop(self, conversation_id: str, text: str) -> dict:
        """The "/loop" command of a chat: "[interval] prompt [until condition]", "stop" or "" (status)."""
        return self.request("POST", "/api/loops/command", {"conversation_id": conversation_id, "text": text})

    # -- chat ---------------------------------------------------------------

    def chat(self, message: str, conversation_id: str | None = None, *, model: str | None = None,
             effort: str = "normal", computer_access: bool = False, plan_mode: bool = False,
             on_permission: PermissionHandler | None = None, **fields: Any) -> Iterator[dict]:
        """
        One turn: yields every event. Permission requests are answered here with `on_permission` (default: deny).
        Extra keyword fields are passed to POST /api/chat as they are (e.g. agent="reviewer").
        """
        body = {"message": message, "conversation_id": conversation_id, "model": model, "effort": effort,
                "computer_access": computer_access, "plan_mode": plan_mode, **fields}
        for event in self.stream("/api/chat", body):
            if event.get("type") == "permission_request":
                request_id = str(event.get("request_id") or "")
                decision = None
                if on_permission is not None:
                    try:
                        decision = on_permission(event)
                    except BaseException:
                        # The callback failed: the request is refused at once (the engine would otherwise wait for
                        # its own timeout with the turn blocked), then the error goes on to the caller
                        self.resolve_permission(request_id, "deny")
                        raise
                event["decision"] = decision if decision in DECISIONS else "deny"
                self.resolve_permission(request_id, event["decision"])
            yield event

    def ask(self, message: str, conversation_id: str | None = None, **options: Any) -> Answer:
        """One turn, collected: the answer text, the chat id, every event, the refused tools, an error if any."""
        answer = Answer("", conversation_id)
        for event in self.chat(message, conversation_id, **options):
            answer.events.append(event)
            kind = event.get("type")
            if kind == "conversation" and isinstance(event.get("conversation"), dict):
                answer.conversation_id = event["conversation"].get("id") or answer.conversation_id
            elif kind == "message_start":
                answer.text = ""                         # a new message of the turn replaces the previous text
            elif kind == "token":
                answer.text += str(event.get("text") or "")
            elif kind == "message_end" and not answer.text:
                answer.text = str((event.get("message") or {}).get("content") or "")
            elif kind == "permission_request" and event.get("decision") == "deny":
                answer.denied.append(str(event.get("tool") or ""))
            elif kind == "error":
                answer.error = str(event.get("text") or "error")
        return answer
