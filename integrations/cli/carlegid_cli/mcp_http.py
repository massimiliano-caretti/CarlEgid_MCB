"""
`carlegid mcp-serve --http [HOST:PORT]`: the same MCP server as the stdio transport (carlegid_cli/mcp_serve.py), over
the Streamable HTTP transport (modelcontextprotocol.io/specification/2025-11-25/basic/transports, "Streamable HTTP";
introduced by 2025-03-26), on one endpoint, /mcp. Standard library only (http.server), like the stdio server.

Off unless the owner turned it on (integrations.mcp_serve.http, GET /api/mcp-serve/tools "http"); it listens on
http_host:http_port (127.0.0.1:8789), a loopback address unless http_allow_network.

Every request passes, in this order (any failure ends it, nothing reaches the server):
  Host       one of the names this server answers to (127.0.0.1, localhost, [::1], the bound host, with the port):
             a page of a rebinding DNS name cannot reach it ("Servers MUST validate the Origin header ... to prevent
             DNS rebinding attacks"; the Host check closes the same door for clients that send no Origin) -> 403
  Origin     absent (programs), or one of http_origins (then the CORS headers are sent) -> otherwise 403
  key        "Authorization: Bearer gk_..." of an API key (Settings > Integrations > API keys) that the engine
             accepts for the owner, scope full or read_only (POST /api/mcp-serve/key, remembered KEY_TTL_S: a revoked
             key stops within that time) -> 401 (with WWW-Authenticate) / 403. A read_only key's session is offered
             and runs only the tools that change nothing (mcp_http_session.ScopedClient: enforced by the engine).
             With integrations.mcp_serve.http_oauth on, also "Bearer gat_..." of an OAuth access token issued for
             THIS server (audience), scope mcp:read (read-only, as above) or mcp:full; the 401 then names the
             protected-resource metadata (RFC 9728) and the OAuth endpoints answer beside /mcp
             (carlegid_cli/mcp_oauth_server.py: metadata, /authorize, /register, /token, /revoke)

  POST /mcp  one JSON-RPC message (or, with 2025-03-26 negotiated, a batch), Content-Type application/json, at most
             MAX_BODY_BYTES:
               initialize                   -> a new session (Mcp-Session-Id in the answer; at most http_sessions,
                                               an idle one closes after IDLE_S), its result as JSON
               only notifications / responses (the answer to an elicitation) -> 202, no body
               tools/call, or a batch       -> text/event-stream: the permission questions (elicitation/create) of
                                               the call, then its response; the stream closes after it
               any other request            -> its response as JSON
             A request of the stateless revision 2026-07-28 (params._meta with the version, or server/discover) needs
             no session: it is served by the key's own stateless server, answered as JSON.
             Without Mcp-Session-Id (other requests) -> 400; an unknown or another key's session -> 404; an
             MCP-Protocol-Version header this server does not speak -> 400.
  DELETE /mcp  ends the session (its running calls are stopped) -> 204
  GET /mcp     405: no standalone stream (every server message rides on the POST that caused it)
  OPTIONS      the CORS preflight of an allowed origin -> 204; any other -> 403

Permissions, path rules, the destructive and deletion guards and the audit apply exactly as over stdio: each call
goes through the engine's own permission path (engine/integrations/mcp_server.py). Each session works in its own
CarlEgid chat, in the folder the server was started in (or --folder).
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import secrets
import socket
import sys
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, TextIO

from carlegid_cli.client import EngineClient, EngineError
from carlegid_cli.mcp_http_session import HttpSession, Outlet, ScopedClient
from carlegid_cli.mcp_modern import claims
from carlegid_cli.mcp_oauth_server import ACCESS_PREFIX, GET_PATHS, MAX_FORM_BYTES, POST_PATHS, Answer, \
    OAuthEndpoints, OAuthRefused
from carlegid_cli.mcp_serve import BATCH_VERSION, SUPPORTED_VERSIONS

ENDPOINT = "/mcp"
MAX_BODY_BYTES = 4 * 1024 * 1024
KEY_TTL_S = 15.0
IDLE_S = 3600.0
KEEPALIVE_S = 15.0
SESSION_HEADER, VERSION_HEADER = "Mcp-Session-Id", "MCP-Protocol-Version"
MODERN_VERSION = "2026-07-28"
LOOPBACK_NAMES = ("127.0.0.1", "localhost", "[::1]")
STREAMED_METHODS = ("tools/call",)


class HttpError(Exception):
    def __init__(self, status: int, message: str, headers: dict | None = None):
        super().__init__(message)
        self.status, self.message, self.headers = status, message, headers or {}


@dataclass(frozen=True)
class KeyInfo:
    key_id: str
    read_only: bool


def is_loopback(host: str) -> bool:
    host = host.strip("[]")
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def engine_key_check(client: Any) -> Callable[[str], KeyInfo]:
    """The engine decides whether a key opens this server (POST /api/mcp-serve/key, owner and scope)."""
    def check(key: str) -> KeyInfo:
        try:
            answer = client.post("/api/mcp-serve/key", {"key": key}) or {}
        except EngineError as exc:
            if exc.status in (401, 403):
                raise HttpError(exc.status, exc.detail or "Invalid API key") from None
            raise HttpError(502, exc.detail or "CarlEgid's engine did not answer") from None
        return KeyInfo(str(answer.get("key_id") or ""), bool(answer.get("read_only", True)))
    return check


class Transport:
    """The state of one HTTP server: its sessions, the keys it checked, its rules (module docstring)."""

    def __init__(self, client_factory: Callable[[], Any], folder: str, check_key: Callable[[str], KeyInfo], *,
                 host: str = "127.0.0.1", port: int = 8789, origins: list[str] | tuple = (), max_sessions: int = 8,
                 err: TextIO | None = None, oauth: OAuthEndpoints | None = None, **session_options: Any):
        self.client_factory, self.folder, self.check_key = client_factory, folder, check_key
        self.oauth = oauth                       # MCPP-C4: None while integrations.mcp_serve.http_oauth is off
        self.origins = {origin.strip().rstrip("/").lower() for origin in origins if origin.strip()}
        self.max_sessions = max(1, int(max_sessions))
        self.err = err or sys.stderr
        self.session_options = session_options
        self.sessions: dict[str, HttpSession] = {}
        self.stateless: dict[str, HttpSession] = {}
        self._keys: dict[str, tuple[float, KeyInfo]] = {}      # digest -> (monotonic deadline, what it opens)
        self._lock = threading.Lock()
        self.set_address(host, port)

    def set_address(self, host: str, port: int) -> None:
        shown = f"[{host.strip('[]')}]" if ":" in host else host
        self.hosts = {f"{name}:{port}" for name in (*LOOPBACK_NAMES, shown.lower())}
        if port == 80:
            self.hosts |= {name for name in (*LOOPBACK_NAMES, shown.lower())}
        public = urlsplit(self.oauth.public_url) if self.oauth is not None and self.oauth.public_url else None
        if public is not None and public.netloc:            # the TLS proxy in front of it forwards its own Host
            self.hosts.add(public.netloc.lower())

    def resources(self) -> set[str]:
        """Every address of this server's /mcp: the audience an OAuth access token must name."""
        if self.oauth is not None and self.oauth.public_url:
            return {self.oauth.public_url + ENDPOINT}
        return {f"http://{host}{ENDPOINT}" for host in self.hosts}

    def challenge(self, host: str, error: str = "") -> str:
        if self.oauth is not None:
            return self.oauth.challenge(host, error)
        return 'Bearer realm="carlegid-mcp"' + (f', error="{error}"' if error else "")

    def log(self, text: str) -> None:
        try:
            self.err.write(f"carlegid mcp-serve --http: {text}\n")
            self.err.flush()
        except (OSError, ValueError):
            pass

    # -- the checks of every request ----------------------------------------------------------

    def allowed_origin(self, headers: Any) -> str:
        """'' without an Origin; the origin when it is allowed; HttpError 403 otherwise."""
        origin = headers.get("Origin")
        if origin is None:
            return ""
        if origin.strip().rstrip("/").lower() not in self.origins:
            raise HttpError(403, "Requests from this origin are not accepted")
        return origin

    def own_host(self, headers: Any) -> str:
        """The request's Host when it is one of this server's names (and its Origin allowed); HttpError 403."""
        host = str(headers.get("Host") or "").strip().lower()
        if host not in self.hosts:
            raise HttpError(403, "Unknown Host: this server answers only to its own addresses")
        self.allowed_origin(headers)
        return host

    def guard(self, headers: Any) -> KeyInfo:
        host = self.own_host(headers)
        given = str(headers.get("Authorization") or "")
        if given[:7].lower() != "bearer " or not given[7:].strip():
            needed = "an API key or an OAuth access token" if self.oauth is not None else "an API key"
            raise HttpError(401, f"Sign-in required: {needed} (Authorization: Bearer ...)",
                            {"WWW-Authenticate": self.challenge(host)})
        return self.key(given[7:].strip(), host)

    def key(self, key: str, host: str = "") -> KeyInfo:
        digest = hashlib.sha256(key.encode("utf-8", "surrogateescape")).hexdigest()
        now = time.monotonic()
        with self._lock:
            known = self._keys.get(digest)
        if known is not None and now < known[0]:
            return known[1]
        try:
            info, lasts = self._checked_token(key)
        except HttpError as exc:
            if exc.status == 401:
                exc.headers.setdefault("WWW-Authenticate", self.challenge(host, "invalid_token"))
            raise
        with self._lock:
            if len(self._keys) > 1024:                     # never a cache that grows with every token tried
                self._keys = {k: v for k, v in self._keys.items() if v[0] > now}
            self._keys[digest] = (now + lasts, info)
        return info

    def _checked_token(self, key: str) -> tuple[KeyInfo, float]:
        """What a bearer value opens and how long that may be remembered (KEY_TTL_S, never past a token's expiry)."""
        if self.oauth is None or not key.startswith(ACCESS_PREFIX):
            return self.check_key(key), KEY_TTL_S
        try:
            found = self.oauth.check(key, self.resources())
        except OAuthRefused as exc:
            raise HttpError(401, str(exc)) from None
        except EngineError as exc:
            raise HttpError(502, exc.detail or "CarlEgid's engine did not answer") from None
        lasts = max(0.0, min(KEY_TTL_S, found.expires - time.time()))
        # a session belongs to one grant AND one scope: a narrowed token never continues a full session
        return KeyInfo(f"oauth:{found.grant_id}:{'read' if found.read_only else 'full'}", found.read_only), lasts

    # -- sessions ----------------------------------------------------------------------------

    def _new_server(self, key: KeyInfo) -> HttpSession:
        factory = (lambda: ScopedClient(self.client_factory())) if key.read_only else self.client_factory
        return HttpSession(factory, self.folder, key.key_id, err=self.err, **self.session_options)

    def open_session(self, key: KeyInfo) -> HttpSession:
        with self._lock:
            now = time.monotonic()
            idle = [sid for sid, found in self.sessions.items() if now - found.last_used > IDLE_S]
            closing = [self.sessions.pop(sid) for sid in idle]
            if len(self.sessions) >= self.max_sessions:
                raise HttpError(503, "Too many MCP sessions are open: close one (DELETE /mcp) and try again")
            session = self._new_server(key)
            session.session_id = secrets.token_urlsafe(24)
            self.sessions[session.session_id] = session
        for old in closing:
            old.close()
        return session

    def session_of(self, session_id: str, key: KeyInfo) -> HttpSession:
        with self._lock:
            found = self.sessions.get(session_id)
        if found is None or found.key_id != key.key_id:          # another key's session is not even named
            raise HttpError(404, "Unknown session: initialize again")
        return found

    def stateless_of(self, key: KeyInfo) -> HttpSession:
        with self._lock:
            found = self.stateless.get(key.key_id)
            if found is None:
                found = self.stateless[key.key_id] = self._new_server(key)
        return found

    def close_session(self, session_id: str, key: KeyInfo) -> None:
        found = self.session_of(session_id, key)
        with self._lock:
            self.sessions.pop(session_id, None)
        found.close()

    def close_all(self) -> None:
        with self._lock:
            every = [*self.sessions.values(), *self.stateless.values()]
            self.sessions.clear()
            self.stateless.clear()
        for found in every:
            found.close()


def parse_body(raw: bytes) -> tuple[list, bool]:
    """(the POST's messages, whether they came as a batch); HttpError 400 for anything that is not JSON."""
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise HttpError(400, json.dumps({"jsonrpc": "2.0", "id": None,
                                         "error": {"code": -32700, "message": "Parse error"}})) from None
    if isinstance(body, list) and not body:
        raise HttpError(400, json.dumps({"jsonrpc": "2.0", "id": None,
                                         "error": {"code": -32600, "message": "Invalid request"}}))
    return (body, True) if isinstance(body, list) else ([body], False)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    transport: Transport                      # set by make_server
    server_version = "carlegid-mcp"

    def log_message(self, format: str, *args: Any) -> None:     # noqa: A002 - the base class's name
        return                                                  # quiet: the transport logs what matters

    # -- answers -----------------------------------------------------------------------------

    def _cors(self) -> dict:
        try:
            origin = self.transport.allowed_origin(self.headers)
        except HttpError:
            return {}
        return {"Access-Control-Allow-Origin": origin, "Vary": "Origin",
                "Access-Control-Expose-Headers": f"{SESSION_HEADER}, {VERSION_HEADER}"} if origin else {}

    def _answer(self, status: int, body: Any = None, headers: dict | None = None) -> None:
        data = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False)
                                         .encode("utf-8"))
        self.send_response(status)
        for name, value in {**self._cors(), **(headers or {})}.items():
            self.send_header(name, value)
        if data:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _error(self, exc: HttpError) -> None:
        """An error answer; the connection closes (the request's body may be unread)."""
        body = exc.message.encode() if exc.message.startswith("{") else {"error": exc.message}
        self.close_connection = True
        self._answer(exc.status, body, {**exc.headers, "Connection": "close"})

    def _stream(self, outlet: Outlet, headers: dict) -> None:
        """text/event-stream of one POST: every message as it comes, closed after the last response."""
        self.send_response(200)
        for name, value in {**self._cors(), **headers, "Content-Type": "text/event-stream",
                            "Cache-Control": "no-cache", "Connection": "close"}.items():
            self.send_header(name, value)
        self.end_headers()
        self.close_connection = True
        try:
            while True:
                for message in outlet.drain():
                    self.wfile.write(f"event: message\ndata: {json.dumps(message, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()
                if outlet.done.is_set() and outlet.messages.empty():
                    return
                if not outlet.wait(KEEPALIVE_S):                 # woken by each message, not only by the end
                    self.wfile.write(b": keepalive\n\n")
        except (BrokenPipeError, ConnectionResetError, OSError):
            # the client went away: the call keeps running (a disconnection is not a cancellation)
            self.transport.log("a client closed its stream before the answer")

    # -- methods -----------------------------------------------------------------------------

    def _oauth_route(self, method: str) -> bool:
        """Serves an OAuth endpoint (mcp_oauth_server.py) when the path is one and OAuth is on; False otherwise."""
        oauth = self.transport.oauth
        path, _, query = self.path.partition("?")
        if oauth is None or path not in (GET_PATHS if method == "GET" else POST_PATHS):
            return False
        try:
            host = self.transport.own_host(self.headers)
            if method == "GET":
                answer = oauth.get(path, query, host, self.transport.resources())
            else:
                kind = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                try:
                    length = int(self.headers.get("Content-Length") or "")
                except ValueError:
                    raise HttpError(411, "Content-Length is required") from None
                if length < 0 or length > MAX_FORM_BYTES:
                    raise HttpError(413, f"An OAuth request may take at most {MAX_FORM_BYTES} bytes")
                answer = oauth.post(path, kind, self.rfile.read(length), self.headers, self.transport.resources())
        except HttpError as exc:
            self._error(exc)
            return True
        self._send(answer)
        return True

    def _send(self, answer: Answer) -> None:
        page = isinstance(answer.body, str)
        data = b"" if answer.body is None else (answer.body.encode("utf-8") if page else
                                                 json.dumps(answer.body, ensure_ascii=False).encode("utf-8"))
        self.send_response(answer.status)
        for name, value in {**self._cors(), **answer.headers}.items():
            self.send_header(name, value)
        if data:
            self.send_header("Content-Type", "text/html; charset=utf-8" if page else "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _checked(self) -> KeyInfo | None:
        if self.path.split("?", 1)[0] != ENDPOINT:
            self._error(HttpError(404, f"Not found: the MCP endpoint is {ENDPOINT}"))
            return None
        try:
            return self.transport.guard(self.headers)
        except HttpError as exc:
            self._error(exc)
            return None

    def do_GET(self) -> None:                                   # noqa: N802 - http.server's names
        if self._oauth_route("GET"):
            return
        if self._checked() is not None:
            self._answer(405, {"error": "No standalone stream: send requests with POST"}, {"Allow": "POST, DELETE"})

    def do_DELETE(self) -> None:                                # noqa: N802
        key = self._checked()
        if key is None:
            return
        try:
            self.transport.close_session(str(self.headers.get(SESSION_HEADER) or ""), key)
        except HttpError as exc:
            self._error(exc)
            return
        self._answer(204)

    def do_OPTIONS(self) -> None:                               # noqa: N802
        try:
            origin = self.transport.allowed_origin(self.headers)
        except HttpError as exc:
            self._error(exc)
            return
        self._answer(204 if origin else 403, None, {
            "Access-Control-Allow-Methods": "GET, POST, DELETE",
            "Access-Control-Allow-Headers": f"Authorization, Content-Type, Accept, {SESSION_HEADER}, {VERSION_HEADER}",
            "Access-Control-Max-Age": "600"} if origin else {})

    def do_POST(self) -> None:                                  # noqa: N802
        if self._oauth_route("POST"):
            return
        key = self._checked()
        if key is None:
            return
        try:
            self._post(key)
        except HttpError as exc:
            self._error(exc)

    def _read(self) -> tuple[list, bool]:
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise HttpError(415, "Send the message as JSON (Content-Type: application/json)")
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            raise HttpError(411, "Content-Length is required") from None
        if length < 0 or length > MAX_BODY_BYTES:
            raise HttpError(413, f"A message may take at most {MAX_BODY_BYTES} bytes")
        return parse_body(self.rfile.read(length))

    def _post(self, key: KeyInfo) -> None:
        messages, batch = self._read()
        version = self.headers.get(VERSION_HEADER)
        if version is not None and version not in (*SUPPORTED_VERSIONS, MODERN_VERSION):
            raise HttpError(400, f"Unsupported {VERSION_HEADER}: {version}")
        requests = [m for m in messages if isinstance(m, dict) and "method" in m and m.get("id") is not None]
        headers: dict[str, str] = {}
        if any(m.get("method") == "initialize" for m in requests):
            if batch:
                raise HttpError(400, "initialize cannot be part of a batch")
            session = self.transport.open_session(key)
            headers[SESSION_HEADER] = session.session_id
        elif self.headers.get(SESSION_HEADER):
            session = self.transport.session_of(str(self.headers.get(SESSION_HEADER)), key)
            if batch and session.protocol_version != BATCH_VERSION:
                raise HttpError(400, json.dumps({"jsonrpc": "2.0", "id": None,
                                                 "error": {"code": -32600, "message": "Invalid request"}}))
        elif requests and all(claims(str(m.get("method")), m.get("params") or {}) for m in requests):
            session = self.transport.stateless_of(key)             # 2026-07-28: no session
        else:
            raise HttpError(400, f"{SESSION_HEADER} is required: send initialize first")
        outlet = session.accept(messages)
        if not requests:
            self._answer(202, None, headers)
            return
        accept = str(self.headers.get("Accept") or "")
        streamed = session is not self.transport.stateless.get(key.key_id) and (
            batch or any(m.get("method") in STREAMED_METHODS for m in requests))
        if streamed and ("text/event-stream" in accept or not accept or "*/*" in accept):
            self._stream(outlet, headers)
            return
        outlet.done.wait()
        answers = [message for message in outlet.drain() if "method" not in message]   # questions cannot be asked
        self._answer(200, answers if batch else (answers[0] if answers else {}), headers)


def make_server(transport: Transport, host: str, port: int) -> ThreadingHTTPServer:
    """The listening server (port 0 = any free port: tests); transport.hosts follows the port it got."""
    handler = type("CarlEgidMcpHandler", (Handler,), {"transport": transport})
    server_class = type("CarlEgidMcpServer", (ThreadingHTTPServer,), {
        "address_family": socket.AF_INET6 if ":" in host else socket.AF_INET, "daemon_threads": True})
    server = server_class((host.strip("[]"), port), handler)
    transport.set_address(host, server.server_address[1])
    return server


def run_http(engine_url: str, token: str | None, folder: str, listen: str = "", err: TextIO | None = None) -> int:
    """Entry point of `carlegid mcp-serve --http`: serves until Ctrl+C (module docstring)."""
    err = err or sys.stderr
    client = EngineClient(engine_url, token=token)
    try:
        options = (client.get("/api/mcp-serve/tools") or {}).get("http") or {}
    except EngineError as exc:
        err.write(f"carlegid mcp-serve --http: {exc.detail}\n")
        return 1
    if options.get("enabled") is not True:
        err.write("carlegid mcp-serve --http: the HTTP transport is off. Turn it on with integrations.mcp_serve.http: "
                  "true in settings.yaml (docs/CLIENTS.md)\n")
        return 2
    host, _, port = (listen or "").rpartition(":") if listen else ("", "", "")
    host = host or str(options.get("host") or "127.0.0.1")
    try:
        port_number = int(port or options.get("port") or 8789)
    except ValueError:
        err.write(f"carlegid mcp-serve --http: not a port: {port}\n")
        return 2
    if not is_loopback(host) and options.get("allow_network") is not True:
        err.write(f"carlegid mcp-serve --http: {host} is not a loopback address; integrations.mcp_serve."
                  "http_allow_network: true allows it\n")
        return 2
    oauth = None
    if options.get("oauth") is True:
        public = str(options.get("public_url") or "")
        if not is_loopback(host) and not public.lower().startswith("https://"):
            err.write("carlegid mcp-serve --http: OAuth on a network address needs integrations.mcp_serve."
                      "http_public_url: https://... (a TLS proxy in front of it): tokens never travel in clear\n")
            return 2
        oauth = OAuthEndpoints(client, public)
    transport = Transport(lambda: EngineClient(engine_url, token=token), folder, engine_key_check(client), host=host,
                          port=port_number, origins=options.get("origins") or [],
                          max_sessions=int(options.get("sessions") or 8), err=err, oauth=oauth)
    try:
        server = make_server(transport, host, port_number)
    except OSError as exc:
        err.write(f"carlegid mcp-serve --http: cannot listen on {host}:{port_number}: {exc}\n")
        return 1
    shown = f"[{host.strip('[]')}]" if ":" in host else host
    transport.log(f"listening on http://{shown}:{server.server_address[1]}{ENDPOINT} (Ctrl+C stops it)"
                  + ("; OAuth sign-in on (the owner approves each client in CarlEgid)" if oauth else ""))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        transport.close_all()
    return 0
