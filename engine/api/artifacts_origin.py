"""
The artifacts origin (server.artifacts_port, docs/ARTIFACTS.md §2): the engine's second socket, which serves the
artifact pages ONLY, so a page is another origin than the interface without an opaque sandbox.

ArtifactsOriginMiddleware (outermost, pure ASGI) acts on the requests that reached that socket, told apart by the
port of the scope's "server" (the socket itself: no header a client could forge):
  - only GET / HEAD of /a/... go on; any other path, method or a WebSocket answers 404;
  - no credential is accepted there: Cookie, Authorization and the X-CarlEgid-* headers are dropped and a ?token= (or
    ?local_proof=) removed, so a page opens by the key in its address only (the owner's signed key or the share token);
  - no cookie is ever set there (Set-Cookie dropped from the answer);
  - the scope is marked (ARTIFACTS_SCOPE_KEY) for the page route.
The network gate, the Host check (DNS rebinding) and the TLS certificate are the engine's own (certificates name
hosts, not ports).

artifacts_base(request, server) is the origin a page is served from for this request: the host name the browser
used, the artifacts port, https when the engine serves TLS.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlencode

ARTIFACTS_SCOPE_KEY = "carlegid.artifacts_origin"
PAGE_PREFIX = "/a/"
DROPPED_HEADERS = (b"cookie", b"authorization", b"proxy-authorization")
DROPPED_PREFIX = b"x-carlegid-"
DROPPED_QUERY = {"token", "access_token", "local_proof"}       # local_proof: SEC-16b, a local session


def artifacts_port(server: Any) -> int:
    try:
        return max(0, int(getattr(server, "artifacts_port", 0) or 0))
    except (TypeError, ValueError):
        return 0


def on_artifacts_origin(scope: dict) -> bool:
    return bool(scope.get(ARTIFACTS_SCOPE_KEY))


def _host_part(hostname: str) -> str:
    return f"[{hostname}]" if ":" in hostname and not hostname.startswith("[") else hostname


def artifacts_base(hostname: str | None, server: Any) -> str | None:
    """scheme://host:port of the artifacts origin for a request at `hostname`; None when the origin is off."""
    port = artifacts_port(server)
    if not port:
        return None
    scheme = "https" if getattr(server, "tls_enabled", False) else "http"
    return f"{scheme}://{_host_part(hostname or '127.0.0.1')}:{port}"


def interface_ancestor(hostname: str | None, server: Any) -> str:
    """The one origin allowed to frame a page of the artifacts origin: the interface at the same host name."""
    scheme = "https" if getattr(server, "tls_enabled", False) else "http"
    return f"{scheme}://{_host_part(hostname or '127.0.0.1')}:{int(getattr(server, 'interface_port', 8781))}"


def _clean_query(raw: bytes) -> bytes:
    pairs = parse_qsl(raw.decode("latin-1"), keep_blank_values=True)
    kept = [(name, value) for name, value in pairs if name.lower() not in DROPPED_QUERY]
    return raw if len(kept) == len(pairs) else urlencode(kept).encode("latin-1")


async def _not_found(send) -> None:
    body = b"Not found"
    await send({"type": "http.response.start", "status": 404,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode()),
                            (b"x-content-type-options", b"nosniff"), (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": body})


class ArtifactsOriginMiddleware:
    def __init__(self, app, artifacts_port: int = 0):
        self.app = app
        self.port = int(artifacts_port or 0)

    async def __call__(self, scope, receive, send):
        server = scope.get("server")
        if not self.port or scope["type"] not in ("http", "websocket") or not server or server[1] != self.port:
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http" or scope.get("method") not in ("GET", "HEAD") \
                or not str(scope.get("path") or "").startswith(PAGE_PREFIX):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 4404})
            else:
                await _not_found(send)
            return
        headers = [(name, value) for name, value in scope.get("headers") or ()
                   if name.lower() not in DROPPED_HEADERS and not name.lower().startswith(DROPPED_PREFIX)]
        scope = {**scope, "headers": headers, "query_string": _clean_query(scope.get("query_string") or b""),
                 ARTIFACTS_SCOPE_KEY: True}

        async def send_without_cookies(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [(name, value) for name, value in message.get("headers") or ()
                                                  if name.lower() != b"set-cookie"]}
            await send(message)

        await self.app(scope, receive, send_without_cookies)
