"""
Pinned-IP HTTP (DNS rebinding): the name of an address is resolved ONCE, every address it resolves to is checked,
and the connection goes to the checked address, the name kept in the Host header and, for https, in the TLS server
name and certificate check. A name that changes its address between the check and the connection (a rebinding
attack pointing it into the local network afterwards) can then never be reached.

  pin_target(url, address, headers)  (url, headers, extensions) of one request connecting to `address`; the
                                     request unchanged when `address` is None (pinning off). The building block:
                                     network.pinned_request
  PinnedTransport(check)             an httpx transport that does it for EVERY request of a client, redirects
                                     included: `check(url)` -> (reason for a refusal or None, the checked address)
                                     (network.resolve_public_url, webhooks.resolve_target, url_guard.checked_address
                                     or the caller's own); a refusal raises PinnedRefused (a PermissionError, like the
                                     public-only hooks), unless the check raises its own error first
  httpx2_transport(check)            the same transport for httpx2, the copy of httpx the MCP library uses
                                     (engine/integrations/mcp_http.py); httpx2 is imported only when it is called
  pinned_client(check, **options)    an httpx.AsyncClient with that transport
  environment_proxy(url)             True when HTTP(S)_PROXY / ALL_PROXY (minus NO_PROXY) would send `url` through a
                                     proxy. A client with its own transport ignores those variables (httpx and
                                     httpx2 read them only for a client built without one), and through a proxy the
                                     proxy resolves the name, so pinning means nothing there: a caller that must keep
                                     working behind a proxy checks this and keeps its proxied, per-request-checked
                                     client (mcp_http, mcp_oauth)

The transport never changes the request it is given: it sends a copy that connects to the address, so the client
keeps the request with the name (a relative redirect, the cookies and the response's URL stay on the name). Used by
the webhooks and the web push sender (D70), the bounded download (bounded_download.py), the remote MCP connectors
and their OAuth sign-in (mcp_http.py, mcp_oauth.py).
"""

from __future__ import annotations

import functools
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

import httpx

from engine.core.platform.network import pinned_request

Check = Callable[[str], Awaitable[tuple[str | None, str | None]]]


class PinnedRefused(PermissionError):
    """The address of a request was refused by the check; the message says why."""


def pin_target(url: str, address: str | None, headers: dict[str, str]) -> tuple[str, dict[str, str], dict[str, str]]:
    """The url, the headers (with the Host of the name) and the httpx extensions (TLS name) to connect to
    `address`; with no address the url and headers as given and no extensions."""
    if not address:
        return url, headers, {}
    target, host, extensions = pinned_request(url, address)
    return target, {**headers, **host}, extensions


def _pinned_copy(lib: Any, request: Any, address: str) -> Any:
    """A copy of `request` (httpx or httpx2) that connects to `address`: same method, headers, body and extensions,
    the Host header and the TLS server name of the name."""
    target, host, extensions = pinned_request(str(request.url), address)
    headers = lib.Headers(request.headers)
    headers["Host"] = host["Host"]
    return lib.Request(request.method, target, headers=headers, stream=request.stream,
                       extensions={**request.extensions, **extensions})


class _Pinned:
    """The logic shared by the httpx and httpx2 transports (`_lib` names the library). Without `inner`, one
    connection pool per TLS server name: a pool keeps its connections by address, and a TLS connection opened (and
    its certificate checked) for one name must never carry the requests of another name that resolves to the same
    address."""

    _lib: Any = httpx

    def __init__(self, check: Check, inner: Any = None, **transport_options) -> None:
        self._check = check
        self._inner = inner
        self._options = transport_options
        self._pools: dict[str, Any] = {}

    def _transport_for(self, name: str) -> Any:
        if self._inner is not None:
            return self._inner
        pool = self._pools.get(name)
        if pool is None:
            pool = self._pools[name] = self._lib.AsyncHTTPTransport(**self._options)
        return pool

    async def handle_async_request(self, request):
        problem, address = await self._check(str(request.url))
        if problem:
            raise PinnedRefused(problem)
        if address:
            request = _pinned_copy(self._lib, request, address)
        return await self._transport_for(str(request.extensions.get("sni_hostname") or "")).handle_async_request(request)

    async def aclose(self) -> None:
        transports = [self._inner] if self._inner is not None else list(self._pools.values())
        self._pools = {}
        for transport in transports:
            await transport.aclose()


class PinnedTransport(_Pinned, httpx.AsyncBaseTransport):
    """Checks every request with `check` and connects to the address it returns (see the module docstring)."""


@functools.cache
def _httpx2_class() -> type:
    import httpx2

    return type("PinnedTransport2", (_Pinned, httpx2.AsyncBaseTransport), {
        "_lib": httpx2, "__doc__": "PinnedTransport for httpx2 (the MCP library's client)."})


def httpx2_transport(check: Check, inner: Any = None, **transport_options) -> Any:
    """An httpx2 transport that checks every request with `check` and connects to the address it returns."""
    return _httpx2_class()(check, inner, **transport_options)


def pinned_client(check: Check, **options) -> httpx.AsyncClient:
    """An httpx.AsyncClient whose every request (redirects included) is checked and pinned."""
    return httpx.AsyncClient(transport=PinnedTransport(check), **options)


def environment_proxy(url: str) -> bool:
    """True when the environment's proxy variables send `url` through a proxy (as a client built without its own
    transport would: HTTP_PROXY / HTTPS_PROXY / ALL_PROXY for the scheme, NO_PROXY names and their sub-domains
    excepted, NO_PROXY=* none)."""
    from urllib.request import getproxies

    try:
        parts = urlsplit(str(url))
    except ValueError:
        return False
    proxies = getproxies()
    if not (proxies.get(parts.scheme) or proxies.get("all")):
        return False
    host = (parts.hostname or "").lower()
    for entry in str(proxies.get("no") or "").split(","):
        entry = entry.strip().lower()
        if entry == "*":
            return False
        name = entry.split("://", 1)[-1].lstrip("*.").split("/", 1)[0]
        if name.startswith("["):
            name = name[1:].split("]", 1)[0]
        elif name.count(":") == 1:
            name = name.split(":", 1)[0]
        if name and (host == name or host.endswith("." + name)):
            return False
    return True
