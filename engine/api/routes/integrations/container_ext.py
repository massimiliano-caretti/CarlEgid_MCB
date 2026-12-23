"""
The container connector (protocol 1, an optional local add-on of the owner): one generic, owner-only route prefix that
forwards to the optional container's one loopback address (settings extensions.container,
engine/core/container_link.py).

  GET | POST | PATCH | DELETE | HEAD  /api/ext/container/{path}   ->  <extensions.container.url>/<path>?<same query>

  - off (url "" or not loopback): 404, as if the route did not exist; nothing is contacted or imported at start-up
    (httpx and the client policy, engine/core/platform/http_client.py, load at the first forwarded request);
  - `path`: "api/..." with every method, the owner only (require_owner's rule: this computer, or an admin account;
    anyone else 403); the kit's static files "js/", "css/", "assets/", "i18n/pages/host_kit/" with GET / HEAD and no
    account (they hold no data and no names; the gate lets them through, access_policy.gate_problem); anything else 404;
  - request headers: Authorization, Cookie, Host, the hop-by-hop ones, X-Forwarded-* / Forwarded / X-Real-IP,
    Accept-Encoding, Origin, Referer and CarlEgid's own X-CarlEgid-* headers (the local proof) are never passed on;
    "Authorization: Bearer <extensions.container.token>" is added only when the token is set (never logged, never
    sent back);
  - answer: the status and Content-Type, Cache-Control, ETag, Last-Modified; the body STREAMED as it arrives (the
    chat's Server-Sent Events are never read whole); connect timeout 2 s, no read timeout; a HEAD is sent as a GET and
    answered without its body;
  - container down: 502 {"detail": "container unreachable"} at once.

An https:// address is accepted only on loopback and its certificate is not verified (the container's own
self-signed one): the address never leaves this computer.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from engine.api.dependencies import get_access, get_services
from engine.core.container_link import METHODS, PREFIX, READ_METHODS, container_token, container_url, kind
from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.security.auth.access_policy import Access

router = APIRouter(prefix=PREFIX, tags=["extensions"])

CONNECT_TIMEOUT_S = 2.0
DROPPED = frozenset({
    "authorization", "cookie", "host", "accept-encoding", "origin", "referer",
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection", "te", "trailer",
    "trailers", "transfer-encoding", "upgrade", "forwarded", "x-real-ip",
})
DROPPED_PREFIXES = ("x-forwarded-", "x-carlegid-")
PASSED_BACK = ("content-type", "cache-control", "etag", "last-modified")
UNREACHABLE = "container unreachable"
TRANSPORT: Any = None              # tests: an httpx transport (MockTransport) used instead of the network
_TLS: list = []                    # the one unverified TLS context (loopback https only), made at the first use


def outgoing_headers(incoming: Any, token: str) -> dict[str, str]:
    """The headers sent to the container: the caller's, without the dropped ones, plus the host token when set."""
    named_by_connection = {item.strip().lower() for item in (incoming.get("connection") or "").split(",")}
    headers = {name: value for name, value in incoming.items()
               if (low := name.lower()) not in DROPPED and low not in named_by_connection
               and not low.startswith(DROPPED_PREFIXES)}
    headers["Accept-Encoding"] = "identity"         # never httpx's own default: loopback answers stay uncompressed
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _verify(base: str) -> Any:
    """False for http (no certificate store read); an unverified context for loopback https, made once."""
    if not base.startswith("https://"):
        return False
    if not _TLS:
        import ssl

        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        _TLS.append(context)
    return _TLS[0]


def _refused(where: str | None, method: str, access: Access) -> int | None:
    """The status that refuses the request before anything is sent, or None."""
    if where is None or (where == "static" and method not in READ_METHODS):
        return 404
    if where == "api" and not access.owner:
        return 403
    return None


async def forward(path: str, request: Request, services: SettingsView = Depends(get_services),
                  access: Access = Depends(get_access)):
    """Forwards one request to the container (see the module's docstring); 404 while the connector is off."""
    base = container_url(services.settings)
    if not base:
        raise HTTPException(status_code=404)              # off: as if the route did not exist
    method = request.method.upper()
    refused = _refused(kind(path), method, access)
    if refused == 403:
        raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))
    if refused:
        raise HTTPException(status_code=refused)
    import httpx

    from engine.core.platform.http_client import LOCAL, make_client

    query = request.url.query
    target = f"{base}/{path}" + (f"?{query}" if query else "")
    client = make_client(LOCAL, timeout=httpx.Timeout(None, connect=CONNECT_TIMEOUT_S), verify=_verify(base),
                         transport=TRANSPORT, follow_redirects=False, trust_env=False)
    body = request.stream() if method in ("POST", "PATCH", "DELETE") else None
    try:
        outgoing = client.build_request("GET" if method == "HEAD" else method, target,
                                        headers=outgoing_headers(request.headers, container_token(services.settings)),
                                        content=body)
        upstream = await client.send(outgoing, stream=True)
    except httpx.TransportError:
        await client.aclose()
        return JSONResponse({"detail": UNREACHABLE}, status_code=502)
    passed = {name: upstream.headers[name] for name in PASSED_BACK if name in upstream.headers}
    if method == "HEAD":
        await upstream.aclose()
        await client.aclose()
        return Response(status_code=upstream.status_code, headers=passed)

    async def streamed():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(streamed(), status_code=upstream.status_code, headers=passed)


for _method in METHODS:                # one operation per method: each its own id in the OpenAPI document
    router.add_api_route("/{path:path}", forward, methods=[_method], name=f"container_{_method.lower()}")
