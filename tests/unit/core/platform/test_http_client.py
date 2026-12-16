"""
The HTTP client policy (AR-20, engine/core/platform/http_client.py): standard timeouts per kind, pinned clients, the
safe retries (429 / 5xx / timeouts with a mocked transport, Retry-After, capped jitter), the long-lived clients built
through it, and the construction sites of httpx.AsyncClient left in engine/: tests/support/http_client_sites.json, a
list that only shrinks (`python tests/unit/core/platform/test_http_client.py --shrink` after moving a site).
"""

from __future__ import annotations

import asyncio
import email.utils
import json
import re
import sys
import time
from pathlib import Path

import httpx
import pytest

from engine.core.platform import http_client
from engine.core.platform.http_client import (
    TIMEOUTS, backoff_s, make_client, retry_after_s, retry_safe,
)
from engine.core.platform.pinned_http import PinnedTransport

ROOT = Path(__file__).resolve().parents[4]
SITES = ROOT / "tests" / "support" / "http_client_sites.json"
POLICY_MODULES = {"engine/core/platform/http_client.py", "engine/core/platform/pinned_http.py"}
CONSTRUCTION = re.compile(r"\bhttpx\.AsyncClient\(")


def construction_sites() -> dict[str, int]:
    found = {}
    for path in sorted((ROOT / "engine").rglob("*.py")):
        name = str(path.relative_to(ROOT))
        count = len(CONSTRUCTION.findall(path.read_text(encoding="utf-8")))
        if count and name not in POLICY_MODULES:
            found[name] = count
    return found


def test_direct_constructions_only_shrink():
    recorded = json.loads(SITES.read_text(encoding="utf-8"))
    current = construction_sites()
    grown = {name: (count, recorded.get(name, 0)) for name, count in current.items() if count > recorded.get(name, 0)}
    assert grown == {}, f"build the client with engine.core.platform.http_client.make_client: {grown}"
    shrunk = {name: (current.get(name, 0), count) for name, count in recorded.items() if current.get(name, 0) < count}
    assert shrunk == {}, f"fewer sites than recorded: python {Path(__file__).relative_to(ROOT)} --shrink ({shrunk})"


@pytest.mark.parametrize("module", [
    "engine/integrations/channels/telegram_api.py", "engine/integrations/channels/discord.py",
    "engine/integrations/channels/matrix.py", "engine/domains/everyday/homeassistant/client.py",
    "engine/integrations/comfyui/comfyui_client.py", "engine/integrations/comfyui/server_manager.py",
    "engine/integrations/science_databases/client.py", "engine/integrations/webhooks.py",
    "engine/integrations/mcp_oauth.py", "engine/domains/engineering/fabrication/machines.py",
])
def test_long_lived_and_integration_clients_use_the_policy(module):
    text = (ROOT / module).read_text(encoding="utf-8")
    assert "make_client(" in text and not CONSTRUCTION.search(text)


# --------------------------------------------------------------------------- #
# make_client
# --------------------------------------------------------------------------- #

def test_kinds_give_their_standard_timeouts_and_an_override_wins():
    async def build():
        clients = {kind: make_client(kind) for kind in TIMEOUTS}
        custom = make_client("stream", timeout=70, headers={"X-A": "1"}, follow_redirects=False)
        try:
            assert {kind: client.timeout for kind, client in clients.items()} == TIMEOUTS
            assert clients["local"].timeout.connect == 5.0 and clients["stream"].timeout.read == 300.0
            assert custom.timeout == httpx.Timeout(70) and custom.headers["X-A"] == "1"
            assert not custom.follow_redirects
        finally:
            for client in (*clients.values(), custom):
                await client.aclose()

    asyncio.run(build())
    with pytest.raises(ValueError, match="unknown HTTP client kind"):
        make_client("fast")


def test_pinned_client_checks_public_addresses_by_default_or_with_the_given_check():
    async def build():
        default = make_client("online", pinned=True)
        refusals = []

        async def check(url: str):
            refusals.append(url)
            return "private address", None

        custom = make_client("online", check=check)
        try:
            assert isinstance(default._transport, PinnedTransport)
            from engine.core.platform.network import resolve_public_url
            assert default._transport._check is resolve_public_url
            with pytest.raises(PermissionError, match="private address"):
                await custom.get("http://10.0.0.1/x")
            assert refusals == ["http://10.0.0.1/x"]
        finally:
            await default.aclose()
            await custom.aclose()

    asyncio.run(build())
    with pytest.raises(ValueError, match="builds its own transport"):
        make_client("online", pinned=True, transport=httpx.MockTransport(lambda request: httpx.Response(200)))


def test_a_pinned_client_runs_over_the_given_network():
    seen = []

    async def check(url: str):
        return None, "93.184.216.34"

    async def run():
        network = httpx.MockTransport(lambda request: seen.append(request) or httpx.Response(200))
        async with make_client("online", check=check, network=network) as client:
            return await client.get("https://site.example/x")
    assert asyncio.run(run()).status_code == 200
    assert seen[0].url.host == "93.184.216.34" and seen[0].headers["host"] == "site.example"
    with pytest.raises(ValueError, match="under a pinned client"):
        make_client("online", network=httpx.MockTransport(lambda request: httpx.Response(200)))


# --------------------------------------------------------------------------- #
# retry_safe with a mocked transport
# --------------------------------------------------------------------------- #

def _run(method: str, answers: list, **options):
    """retry_safe of one request through a MockTransport answering `answers` in turn (a Response or an exception)."""
    waits, seen = [], []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        answer = answers[len(seen) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def sleep(seconds: float) -> None:
        waits.append(round(seconds, 3))

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await retry_safe(lambda: client.request(method, "https://api.example/x"), method=method,
                                    sleep=sleep, jitter=lambda: 0.5, **options)

    try:
        return asyncio.run(go()), waits, seen
    except Exception as exc:                       # the error the caller would get
        return exc, waits, seen


def test_429_waits_its_retry_after_in_seconds_or_as_a_date():
    response, waits, seen = _run("GET", [httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200)])
    assert response.status_code == 200 and waits == [2.0] and len(seen) == 2
    later = email.utils.formatdate(time.time() + 4, usegmt=True)
    assert 2.5 <= retry_after_s(httpx.Response(429, headers={"Retry-After": later})) <= 4.0
    assert retry_after_s(httpx.Response(429, headers={"Retry-After": "soon"})) is None
    assert retry_after_s(httpx.Response(429)) is None


def test_a_retry_after_beyond_the_cap_is_returned_not_waited():
    response, waits, seen = _run("GET", [httpx.Response(429, headers={"Retry-After": "120"}), httpx.Response(200)])
    assert response.status_code == 429 and waits == [] and len(seen) == 1


def test_idempotent_methods_retry_5xx_with_capped_jitter_and_return_the_last_answer():
    response, waits, seen = _run("GET", [httpx.Response(503), httpx.Response(502), httpx.Response(504)],
                                 base_s=1.0, cap_s=1.5)
    assert response.status_code == 504 and len(seen) == 3
    assert waits == [0.5, 0.75]                    # full jitter (0.5 here) of 1 s, then of min(2 s, cap 1.5 s)
    assert backoff_s(10, 0.5, 10.0, lambda: 1.0) == 10.0
    response, _, seen = _run("GET", [httpx.Response(500), httpx.Response(200)])
    assert response.status_code == 500 and len(seen) == 1        # a 500 is an answer, not a transient refusal


def test_other_methods_retry_only_what_never_reached_the_server():
    response, _, seen = _run("POST", [httpx.Response(503), httpx.Response(200)])
    assert response.status_code == 503 and seen == ["POST"]
    response, waits, seen = _run("POST", [httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(201)])
    assert response.status_code == 201 and waits == [0.0] and len(seen) == 2
    error, _, seen = _run("POST", [httpx.ReadTimeout("slow"), httpx.Response(200)])
    assert isinstance(error, httpx.ReadTimeout) and len(seen) == 1   # it may have been done: never twice
    response, _, seen = _run("POST", [httpx.ConnectError("refused"), httpx.Response(200)])
    assert response.status_code == 200 and len(seen) == 2
    response, _, seen = _run("POST", [httpx.Response(503), httpx.Response(200)], idempotent=True)
    assert response.status_code == 200 and len(seen) == 2       # a delivery with its own id


def test_timeouts_of_idempotent_requests_are_retried_then_raised():
    response, _, seen = _run("GET", [httpx.ReadTimeout("slow"), httpx.Response(200)])
    assert response.status_code == 200 and len(seen) == 2
    error, waits, seen = _run("GET", [httpx.ConnectTimeout("x"), httpx.ReadTimeout("y"), httpx.ReadTimeout("z")])
    assert isinstance(error, httpx.ReadTimeout) and str(error) == "z" and len(seen) == 3 and len(waits) == 2
    error, _, seen = _run("GET", [httpx.UnsupportedProtocol("ftp")])
    assert isinstance(error, httpx.UnsupportedProtocol) and len(seen) == 1


def test_discord_api_waits_a_rate_limit_once():
    from engine.integrations.channels.discord import ChannelApiError, DiscordApi

    answers = [httpx.Response(429, headers={"Retry-After": "0"}, json={"retry_after": 0}),
               httpx.Response(200, json={"id": "1"}),
               httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(429, headers={"Retry-After": "0"})]
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        return answers[len(seen) - 1]

    async def go():
        api = DiscordApi("token", transport=httpx.MockTransport(handler))
        try:
            assert await api.call("POST", "/channels/1/messages", json={"content": "hi"}) == {"id": "1"}
            with pytest.raises(ChannelApiError):
                await api.call("POST", "/channels/1/messages", json={"content": "again"})
        finally:
            await api.aclose()

    asyncio.run(go())
    assert seen == ["POST"] * 4
    assert http_client.RETRY_STATUSES == {429, 502, 503, 504}


if __name__ == "__main__":
    if "--shrink" in sys.argv:
        recorded = json.loads(SITES.read_text(encoding="utf-8"))
        now = construction_sites()
        kept = {name: min(count, now[name]) for name, count in recorded.items() if name in now}
        SITES.write_text(json.dumps(kept, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"{SITES}: {sum(kept.values())} sites in {len(kept)} files")
