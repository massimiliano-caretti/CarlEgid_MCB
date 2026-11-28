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
                                     (network.resolve_public_url, webhooks.resolve_target, or the caller's own);
                                     a refusal raises PinnedRefused (a PermissionError, like the public-only hooks)
  pinned_client(check, **options)    an httpx.AsyncClient with that transport

Used by the webhooks and the web push sender (D70), and by the bounded download (bounded_download.py).
"""

from __future__ import annotations

from typing import Awaitable, Callable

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


class PinnedTransport(httpx.AsyncBaseTransport):
    """Checks every request with `check` and connects to the address it returns (see the module docstring)."""

    def __init__(self, check: Check, inner: httpx.AsyncBaseTransport | None = None, **transport_options) -> None:
        self._check = check
        self._inner = inner or httpx.AsyncHTTPTransport(**transport_options)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        problem, address = await self._check(str(request.url))
        if problem:
            raise PinnedRefused(problem)
        if address:
            target, host, extensions = pinned_request(str(request.url), address)
            request.url = httpx.URL(target)
            request.headers["Host"] = host["Host"]
            request.extensions = {**request.extensions, **extensions}
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def pinned_client(check: Check, **options) -> httpx.AsyncClient:
    """An httpx.AsyncClient whose every request (redirects included) is checked and pinned."""
    return httpx.AsyncClient(transport=PinnedTransport(check), **options)
