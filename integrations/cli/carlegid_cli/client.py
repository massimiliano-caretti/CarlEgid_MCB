"""
HTTP client of the engine (standard library only).

Authentication: accounts are mandatory and every chat belongs to its account, so sign in once with
`carlegid login` (the session token is kept 0600 in ~/.config/carlegid/cli.json, never printed) or give it with
CARLEGID_TOKEN: it is sent as "Authorization: Bearer ...", as the web interface does. A request from this computer
without a token is still the owner for the engine's permissions, but sees no account's chats; with the engine's
server.local_owner_proof on it also carries the local owner key (local_proof.py), to the loopback only.

Address and TLS: CARLEGID_ENGINE_URL / --engine / "engine_url" of cli.json win; otherwise the address of the
settings (config/settings.yaml with its settings.local.yaml) is tried, then the other scheme on the same port
(the engine serves HTTPS on the network). HTTPS is verified against CarlEgid's local certificate authority
(local_tls.py): the engine folder's own, or pinned on first use from the loopback.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import queue
import signal
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterator

from carlegid_cli import local_proof, local_tls
from carlegid_cli.sse import events_from_lines, json_event

PROJECT_DIR = Path(__file__).resolve().parents[3]
# CARLEGID_CLI_CONFIG: another file (like CARLEGID_HISTORY for the history; the tests never touch the user's own)
CLI_CONFIG = Path(os.environ.get("CARLEGID_CLI_CONFIG") or Path.home() / ".config" / "carlegid" / "cli.json")
DEFAULT_ENGINE_URL = "http://127.0.0.1:8780"


class EngineError(Exception):
    """Error answered by the engine (status code + detail) or engine not reachable (status 0)."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

def load_cli_config() -> dict[str, Any]:
    try:
        return json.loads(CLI_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_cli_config(config: dict[str, Any]) -> None:
    try:
        CLI_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        # Private from the start (it can hold a session token): never readable by others, not even for a moment
        descriptor = os.open(CLI_CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(config, indent=2))
        CLI_CONFIG.chmod(0o600)                      # a file created by an older version keeps its mode on open
    except OSError:
        pass


def engine_url_from_settings(settings_file: Path | None = None) -> str:
    """Engine address from config/settings.yaml (server.engine_host/engine_port, https when on the LAN)."""
    path = settings_file or Path(os.environ.get("CARLEGID_CONFIG") or PROJECT_DIR / "config" / "settings.yaml")
    try:
        import yaml                      # available in the CarlEgid environment; optional for the CLI
        server = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("server") or {}
    except Exception:                    # noqa: BLE001 - missing file, no PyYAML, invalid YAML: use the default
        return DEFAULT_ENGINE_URL
    try:                                 # the owner's overlay beside it (settings.local.yaml) wins, key by key
        local = (yaml.safe_load(path.with_name("settings.local.yaml").read_text(encoding="utf-8")) or {}).get("server")
        server = {**server, **(local or {})}
    except Exception:                    # noqa: BLE001 - no overlay: the shipped settings alone
        pass
    host = str(server.get("engine_host") or "127.0.0.1")
    if host in {"0.0.0.0", "::", ""}:
        host = "127.0.0.1"
    try:
        port = int(server.get("engine_port") or 8780)
    except (TypeError, ValueError):
        raise EngineError(0, f"server.engine_port in {path} is not a port number: {server.get('engine_port')!r}") from None
    scheme = "https" if server.get("lan_access") and server.get("https", True) else "http"
    return f"{scheme}://{host}:{port}"


_DETECTED: dict[str, str] = {}


def engine_dir() -> Path | None:
    """The engine folder on this computer (CARLEGID_HOME, engine_dir of cli.json, or the CLI's own repository)."""
    configured = os.environ.get("CARLEGID_HOME") or str(load_cli_config().get("engine_dir") or "")
    folder = Path(configured).expanduser() if configured else PROJECT_DIR
    return folder if (folder / "engine").is_dir() else None


def default_engine_url() -> str:
    explicit = os.environ.get("CARLEGID_ENGINE_URL") or load_cli_config().get("engine_url")
    if explicit:
        return explicit
    configured = engine_url_from_settings()
    if configured not in _DETECTED:      # the scheme the engine really serves (https on the network), once
        _DETECTED[configured] = local_tls.detect(local_tls.alternatives(configured), CLI_CONFIG.parent,
                                                 engine_dir()) or configured
    return _DETECTED[configured]


def default_token() -> str | None:
    return os.environ.get("CARLEGID_TOKEN") or load_cli_config().get("token") or None


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #

class EngineClient:
    def __init__(self, base_url: str, token: str | None = None, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        parsed = urllib.parse.urlparse(self.base_url)
        self._loopback = _is_loopback(parsed.hostname or "")
        # verified against CarlEgid's local authority (local_tls.py); an engine of before: unverified, loopback only
        self._ssl: ssl.SSLContext | None = local_tls.context(self.base_url, CLI_CONFIG.parent, engine_dir())
        # SEC-16b: this computer's proof, to an engine on the loopback only (local_proof.py)
        self._local_key = local_proof.LocalKey(local_proof.key_file(engine_dir()) if self._loopback else None)

    # -- low level ----------------------------------------------------------

    def _open(self, method: str, path: str, body: Any = None, timeout: float | None = None,
              raw: tuple[bytes, str] | None = None):
        """raw: (bytes, content type) sent as they are (a multipart upload) instead of a JSON body."""
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json, text/event-stream", "User-Agent": "carlegid-cli"}
        if raw is not None:
            data, headers["Content-Type"] = raw
        elif data is not None:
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
                if not (self._loopback and local_tls.is_certificate_error(exc)
                        and local_tls.repin(self.base_url, CLI_CONFIG.parent)):
                    raise
                self._ssl = local_tls.context(self.base_url, CLI_CONFIG.parent, None)
                return urllib.request.urlopen(request, timeout=timeout, context=self._ssl)
        except urllib.error.HTTPError as exc:
            detail = exc.reason or ""
            try:
                payload = json.loads(exc.read().decode("utf-8", "replace"))
                detail = payload.get("detail", detail) if isinstance(payload, dict) else detail
            except ValueError:
                pass
            if isinstance(detail, list):              # FastAPI validation errors
                detail = "; ".join(str(item.get("msg", item)) for item in detail if isinstance(item, dict)) or str(detail)
            raise EngineError(exc.code, str(detail)) from None
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise EngineError(0, f"CarlEgid engine not reachable at {self.base_url} ({reason}). "
                                 "Start it with: carlegid start") from None

    _DEFAULT: Any = object()

    def request(self, method: str, path: str, body: Any = None, timeout: Any = _DEFAULT) -> Any:
        """timeout: seconds (None = wait as long as it takes: a review); default the client's."""
        with self._open(method, path, body, timeout=self.timeout if timeout is self._DEFAULT else timeout) as response:
            raw = response.read()
        return json.loads(raw) if raw else None

    def local_key(self) -> str | None:
        """This computer's local owner key for a loopback engine (None otherwise): the API key of a coding agent the
        CLI starts on /v1 when the engine has none (agents.py)."""
        return self._local_key.current()

    def get(self, path: str) -> Any:
        return self.request("GET", path)

    def post(self, path: str, body: Any = None) -> Any:
        return self.request("POST", path, body if body is not None else {})

    def patch(self, path: str, body: Any) -> Any:
        return self.request("PATCH", path, body)

    # -- engine API ---------------------------------------------------------

    def create_conversation(self, model: str | None = None, project_id: str | None = None) -> dict:
        return self.post("/api/conversations", {"model": model, "project_id": project_id})

    def get_conversation(self, conversation_id: str) -> dict:
        return self.get(f"/api/conversations/{urllib.parse.quote(conversation_id)}")

    def list_conversations(self, project_id: str | None = None) -> list[dict]:
        query = f"?project_id={urllib.parse.quote(project_id)}" if project_id else ""
        return self.get(f"/api/conversations{query}") or []

    def set_code_folder(self, conversation_id: str, folder: str) -> dict:
        return self.patch(f"/api/conversations/{urllib.parse.quote(conversation_id)}", {"code_folder": folder})

    def list_projects(self) -> list[dict]:
        return self.get("/api/projects") or []

    def list_models(self) -> list[dict]:
        return self.get("/api/models") or []

    def upload_file(self, conversation_id: str, file: Path) -> dict:
        """POST /api/files/upload (multipart): the file becomes an attachment of the chat; returns its info (id...)."""
        import mimetypes                              # only for an upload: not at the CLI's start
        import uuid

        boundary = f"carlegid-{uuid.uuid4().hex}"
        mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        name = file.name.replace('"', "_").replace("\r", "_").replace("\n", "_")
        parts = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="conversation_id"\r\n\r\n{conversation_id}\r\n'.encode(),
            (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
             f"Content-Type: {mime}\r\n\r\n").encode("utf-8") + file.read_bytes() + b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ]
        with self._open("POST", "/api/files/upload", timeout=max(self.timeout, 120.0),
                        raw=(b"".join(parts), f"multipart/form-data; boundary={boundary}")) as response:
            return json.loads(response.read() or b"{}")

    def structured_output(self, conversation_id: str, schema: dict) -> dict:
        """The latest answer of the chat as JSON following the schema (one model call on the engine)."""
        return self.request("POST", f"/api/chat/{urllib.parse.quote(conversation_id)}/structured-output",
                            {"output_schema": schema}, timeout=None)

    def review(self, body: dict) -> dict:
        """POST /api/editor/review-diff: the review panel (several reviewers, verified findings). No time limit here."""
        return self.request("POST", "/api/editor/review-diff", body, timeout=None)

    def stop(self, conversation_id: str) -> bool:
        return bool((self.post(f"/api/chat/{urllib.parse.quote(conversation_id)}/stop") or {}).get("stopped"))

    def resolve_permission(self, request_id: str, decision: str) -> None:
        self.post(f"/api/permissions/{urllib.parse.quote(request_id)}", {"decision": decision})

    def chat_body_fields(self) -> set[str]:
        """Fields accepted by POST /api/chat (from the OpenAPI schema), to detect optional features."""
        try:
            schema = self.get("/openapi.json") or {}
            return set(schema["components"]["schemas"]["ChatBody"]["properties"])
        except (EngineError, KeyError, TypeError):
            return set()

    def busy(self, conversation_id: str) -> bool:
        """GET /api/chat/{id}/busy: a turn of the chat is still running on the engine."""
        return bool((self.get(f"/api/chat/{urllib.parse.quote(conversation_id)}/busy") or {}).get("busy"))

    def stream_chat(self, body: dict, path: str = "/api/chat") -> Iterator[dict]:
        """POST /api/chat (or another streaming route: /api/recipes/run) and yields the SSE events until the end."""
        yield from self._events(self._open("POST", path, body, timeout=None))

    def resume_stream(self, conversation_id: str) -> Iterator[dict]:
        """GET /api/chat/{id}/stream: the running turn again, as the web page reconnects ("resume", the turn so far in
        compact form, then the live events); only "done" when the turn has ended already."""
        yield from self._events(self._open("GET", f"/api/chat/{urllib.parse.quote(conversation_id)}/stream",
                                           timeout=None))

    @staticmethod
    def _events(response: Any) -> Iterator[dict]:
        with response:
            for item in events_from_lines(response):          # the shared parser (sse.py)
                event = json_event(item)
                if event is not None:
                    yield event


class BackgroundStream:
    """
    Reads the event stream in a thread and hands the events over through a queue: the main
    thread stays free to handle Ctrl+C (stop endpoint) and the permission prompts.
    """

    _END = object()

    def __init__(self, events: Iterator[dict]):
        self._queue: queue.Queue = queue.Queue()
        self._events = events
        self.failure: EngineError | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            for event in self._events:
                self._queue.put(event)
        except EngineError as exc:
            self.failure = exc
        except Exception as exc:                        # noqa: BLE001 - connection dropped while streaming
            self.failure = EngineError(0, f"connection to the engine lost ({exc})")
        finally:
            self._queue.put(self._END)

    def next(self, timeout: float = 0.2) -> dict | None:
        """The next event, None when nothing arrived within `timeout`; raises StopIteration at the end."""
        try:
            item = self._queue.get(timeout=timeout)
        except queue.Empty:
            return None
        if item is self._END:
            raise StopIteration
        return item


class SigintLatch:
    """
    Ctrl+C while a turn waits for the stream. Python's default handler raises KeyboardInterrupt at
    whatever bytecode the main thread is running: inside queue.get's Condition internals that can
    leave the lock released twice ("RuntimeError: release unlocked lock") or held (a hang), and at
    the waiting loop's own jump it escapes the handler, so the stop request is never sent (the
    intermittent test_ctrl_c_stops_the_turn failure). While installed the latch only counts the
    signals; the loop reads them with take() at a safe point. Inside raising() (printing an event,
    a permission prompt) Ctrl+C raises KeyboardInterrupt as before. Outside the main thread
    signal handlers cannot be installed: the latch then stays inactive (default behaviour).
    """

    def __init__(self) -> None:
        self._pending = 0
        self._raise = False
        self._previous: Any = None
        self.active = False

    def __enter__(self) -> "SigintLatch":
        if threading.current_thread() is threading.main_thread():
            self._previous = signal.signal(signal.SIGINT, self._handle)
            self.active = True
        return self

    def __exit__(self, *exc: object) -> None:
        if self.active:
            signal.signal(signal.SIGINT, self._previous)
            self.active = False

    def _handle(self, _signum: int, _frame: object) -> None:
        if self._raise:
            raise KeyboardInterrupt
        self._pending += 1

    def take(self) -> int:
        """The Ctrl+C presses counted since the last call."""
        pending, self._pending = self._pending, 0
        return pending

    @contextlib.contextmanager
    def raising(self) -> Iterator[None]:
        """Ctrl+C raises KeyboardInterrupt inside this block (prompts must be interruptible)."""
        self._raise = True
        try:
            yield
        finally:
            self._raise = False
