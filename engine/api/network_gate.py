"""
Network filter applied to every HTTP and WebSocket request (pure ASGI middleware,
so the streaming of the answers and the interruption from the browser stay intact).

The rules are in engine/security/auth/access_policy.py: nothing from the Internet, from the
local network only with an account, from this computer everything as before (with
server.local_owner_proof: only with its proof, engine/security/auth/local_proof.py). Before them,
the browser protections: the Host must name this computer (DNS rebinding) and requests that
change something must not come from another web page (cross-site requests).
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Callable, Iterable

from starlette.middleware.cors import CORSMiddleware
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.websockets import WebSocketClose

from engine.api.dependencies import session_token
from engine.security.auth.access_policy import (FORWARDED_SCOPE_KEY, browser_problem, forwarded_client, gate_problem,
                                       is_interface_origin, read_sandbox, settle_this_computer, trusted_networks)
from engine.api.errors import error_body


class NetworkGateMiddleware:
    def __init__(self, app, interface_port: int = 8781, lan_access: bool = False,
                 extension_origin: Callable[[str], bool] | None = None, extra_host_names: Iterable[str] = (),
                 trusted_proxies: Iterable[str] = (), local_proof=None):
        self.app = app
        self.interface_port = interface_port
        self.lan_access = lan_access
        self.extension_origin = extension_origin          # origins of the browser extension (on /api/browser/ only)
        self.extra_host_names = tuple(extra_host_names)
        self.trusted_proxies = trusted_networks(trusted_proxies)   # server.trusted_proxy (none by default)
        self.local_proof = local_proof          # server.local_owner_proof (local_proof.LocalProof; None = not asked)

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        connection = HTTPConnection(scope)
        services = getattr(connection.app.state, "services", None)
        peer = scope["client"][0] if scope.get("client") else None
        client, problem = forwarded_client(peer, connection.headers, self.trusted_proxies)
        if problem is None and client != peer:
            # the real client named by a trusted proxy: every rule below (and the routes) see it, not the proxy
            scope = {**scope, "client": (client, 0), FORWARDED_SCOPE_KEY: True}
            connection = HTTPConnection(scope)
        if problem is None:
            problem = browser_problem(connection, interface_port=self.interface_port, lan_access=self.lan_access,
                                      extension_origin=self.extension_origin, extra_names=self.extra_host_names)
        if problem is None:
            await read_sandbox(connection)                         # off the event loop when there is something to read
            settle_this_computer(connection, self.local_proof)     # once: the gate and the routes read the verdict
            problem = gate_problem(connection,
                                   lambda: services.users.user_for_token(session_token(connection)) if services else None)
        if problem is None:
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await WebSocketClose(code=4401 if problem[0] == 401 else 4403)(scope, receive, send)
        else:
            # The one error body of the API (engine/api/errors.py): a msg() reason also carries template and parameters
            body = error_body(problem[0], problem[1])
            await JSONResponse(body, status_code=problem[0])(scope, receive, send)


_server_address: ContextVar[str | None] = ContextVar("carlegid_server_address", default=None)


class InterfaceCorsMiddleware(CORSMiddleware):
    """
    CORS of the web interface: its origin is any address or name of this computer on the interface port, checked
    at every request (with DHCP the addresses change), never "any host on port 8781".
    """

    def __init__(self, app, interface_port: int, lan_access: bool, extra_host_names: Iterable[str] = ()):
        super().__init__(app, allow_origins=(), allow_methods=["*"], allow_headers=["*"])
        self.interface_port = interface_port
        self.lan_access = lan_access
        self.extra_host_names = tuple(extra_host_names)

    async def __call__(self, scope, receive, send):
        server = scope.get("server")
        token = _server_address.set(str(server[0]) if server else None)
        try:
            await super().__call__(scope, receive, send)
        finally:
            _server_address.reset(token)

    def is_allowed_origin(self, origin: str) -> bool:
        return is_interface_origin(origin, interface_port=self.interface_port, lan_access=self.lan_access,
                                   server_address=_server_address.get(), extra_names=self.extra_host_names)
