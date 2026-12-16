"""
The engine's HTTP client policy (AR-20): one place that builds httpx clients and decides when a request is retried.

    make_client(kind, pinned=False, *, check=None, timeout=None, network=None, **options)
        an httpx.AsyncClient with the standard timeouts of its kind (TIMEOUTS): "local" (this computer or the home
        network: ComfyUI, Home Assistant, machines, Ollama), "online" (a service on the Internet), "stream" (long
        polling and streamed answers: a read may wait minutes). `timeout` overrides them when the owner configured
        one (a channel's timeout_s, science_db.timeout_s). pinned=True: every request checked and connected to the
        checked address (pinned_http.PinnedTransport, DNS-rebinding safe), by default public addresses only
        (network.resolve_public_url), or `check`; `network` is the transport under the pinned one (tests: an
        httpx.MockTransport playing the network). Other options go to httpx unchanged (headers, transport,
        base_url, verify, follow_redirects...). The owner of a long-lived client closes it (aclose) when it stops;
        the engine's shutdown stops every owner (AR-18).
    retry_safe(send, method=..., ...)
        sends `send()` again only when that is safe: an idempotent method (or idempotent=True: a delivery carrying
        its own id) on 429 / 502 / 503 / 504, a timeout or a connection error; any other method only on 429 (refused
        before anything was done) and on a connection that never opened. The wait is the answer's Retry-After
        (seconds or an HTTP date) when it has one (more than cap_s: not retried, the answer returned), otherwise an
        exponential back-off with full jitter, at most cap_s. Returns the last answer, raises the last error.

New code builds its clients here; the remaining direct constructions are listed in
tests/support/http_client_sites.json, a list that only shrinks (tests/unit/core/platform/test_http_client.py).
Per-call clients of local tools may stay where they are until their module is touched.
"""

from __future__ import annotations

import asyncio
import email.utils
import random
import time
from typing import Any, Awaitable, Callable

import httpx

from engine.core.platform.pinned_http import Check, PinnedTransport

LOCAL, ONLINE, STREAM = "local", "online", "stream"
TIMEOUTS = {
    LOCAL: httpx.Timeout(30.0, connect=5.0),
    ONLINE: httpx.Timeout(30.0, connect=10.0),
    STREAM: httpx.Timeout(30.0, connect=10.0, read=300.0),
}
IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE", "TRACE"})
RETRY_STATUSES = frozenset({429, 502, 503, 504})
NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout)      # the request never reached the server


def make_client(kind: str, pinned: bool = False, *, check: Check | None = None,
                timeout: float | httpx.Timeout | None = None, network: httpx.AsyncBaseTransport | None = None,
                **options: Any) -> httpx.AsyncClient:
    """An httpx.AsyncClient with the policy of its kind (see the module docstring)."""
    if kind not in TIMEOUTS:
        raise ValueError(f"unknown HTTP client kind {kind!r}: one of {sorted(TIMEOUTS)}")
    options["timeout"] = TIMEOUTS[kind] if timeout is None else timeout
    if pinned or check is not None:
        if "transport" in options:
            raise ValueError("a pinned client builds its own transport")
        if check is None:
            from engine.core.platform.network import resolve_public_url
            check = resolve_public_url
        options["transport"] = PinnedTransport(check, inner=network)
    elif network is not None:
        raise ValueError("network is the transport under a pinned client: pass check= or pinned=True")
    return httpx.AsyncClient(**options)


def retry_after_s(response: httpx.Response, now: float | None = None) -> float | None:
    """The wait the answer asks for (Retry-After: seconds or an HTTP date), None when it asks none or it is unreadable."""
    value = (response.headers.get("retry-after") or "").strip()
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        moment = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if moment is None or moment.tzinfo is None:
        return None
    return max(0.0, moment.timestamp() - (time.time() if now is None else now))


def backoff_s(attempt: int, base_s: float, cap_s: float, jitter: Callable[[], float] = random.random) -> float:
    """Full-jitter exponential back-off: a random wait up to base_s * 2^attempt, never more than cap_s."""
    return min(cap_s, base_s * (2 ** attempt)) * jitter()


async def retry_safe(send: Callable[[], Awaitable[httpx.Response]], *, method: str = "GET", attempts: int = 3,
                     base_s: float = 0.5, cap_s: float = 10.0, idempotent: bool | None = None,
                     sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
                     jitter: Callable[[], float] = random.random) -> httpx.Response:
    """`send()` with the retries that are safe for `method` (see the module docstring)."""
    repeatable = method.upper() in IDEMPOTENT_METHODS if idempotent is None else idempotent
    for attempt in range(max(1, attempts)):
        last = attempt == max(1, attempts) - 1
        try:
            response = await send()
        except httpx.TransportError as exc:
            safe = isinstance(exc, NEVER_SENT) or (
                repeatable and isinstance(exc, (httpx.TimeoutException, httpx.NetworkError)))
            if last or not safe:
                raise
            await sleep(backoff_s(attempt, base_s, cap_s, jitter))
            continue
        if last or response.status_code not in RETRY_STATUSES or not (repeatable or response.status_code == 429):
            return response
        asked = retry_after_s(response)
        if asked is not None and asked > cap_s:
            return response                       # waiting less than asked is pointless: the caller decides
        await response.aclose()
        await sleep(asked if asked is not None else backoff_s(attempt, base_s, cap_s, jitter))
    raise AssertionError("unreachable")
