"""Pinned-IP HTTP client (engine/core/platform/pinned_http.py): checked once, connected to the checked address."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from engine.core.platform.pinned_http import PinnedRefused, PinnedTransport, pin_target, pinned_client


def test_pin_target_keeps_the_name_for_host_and_tls():
    url, headers, extensions = pin_target("https://hooks.example.com:8443/x?a=1", "93.184.216.34", {"X": "1"})
    assert url == "https://93.184.216.34:8443/x?a=1"
    assert headers == {"X": "1", "Host": "hooks.example.com:8443"}
    assert extensions == {"sni_hostname": "hooks.example.com"}
    assert pin_target("http://h.example/x", "2001:db8::1", {})[0] == "http://[2001:db8::1]/x"
    assert pin_target("http://h.example/x", None, {"X": "1"}) == ("http://h.example/x", {"X": "1"}, {})


def _transport(table: dict[str, tuple[str | None, str | None]]):
    seen, checked = [], []

    async def check(url: str):
        checked.append(url)
        return table[httpx.URL(url).host]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/moved":
            return httpx.Response(302, headers={"Location": "https://inside.example/y"})
        return httpx.Response(200, text="ok")

    return PinnedTransport(check, inner=httpx.MockTransport(handler)), seen, checked


def test_every_request_is_checked_and_connects_to_the_checked_address():
    transport, seen, checked = _transport({"site.example": (None, "93.184.216.34")})

    async def run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await client.get("https://site.example/page")
    assert asyncio.run(run()).text == "ok"
    request = seen[0]
    assert request.url.host == "93.184.216.34" and request.headers["host"] == "site.example"
    assert request.extensions["sni_hostname"] == "site.example"
    assert checked == ["https://site.example/page"]


def test_a_refused_address_is_never_contacted_redirects_included():
    transport, seen, _ = _transport({"site.example": (None, "93.184.216.34"),
                                     "inside.example": ("internal network address", None)})

    async def run():
        async with httpx.AsyncClient(transport=transport, follow_redirects=True) as client:
            await client.get("https://site.example/moved")
    with pytest.raises(PinnedRefused, match="internal network address"):
        asyncio.run(run())
    assert [r.url.host for r in seen] == ["93.184.216.34"]


def test_no_address_means_the_name_is_used_as_is():
    transport, seen, _ = _transport({"site.example": (None, None)})

    async def run():
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get("http://site.example/")
    asyncio.run(run())
    assert seen[0].url.host == "site.example" and "sni_hostname" not in seen[0].extensions


def test_pinned_client_uses_the_transport():
    async def check(url):
        return None, None

    async def run():
        async with pinned_client(check, timeout=5) as client:
            return client._transport
    assert isinstance(asyncio.run(run()), PinnedTransport)


def test_the_request_of_the_client_keeps_the_name_and_a_relative_redirect_stays_on_it():
    table = {"site.example": (None, "93.184.216.34")}
    seen, checked = [], []

    async def check(url: str):
        checked.append(url)
        return table[httpx.URL(url).host]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/a":
            return httpx.Response(307, headers={"Location": "/b"})
        return httpx.Response(200, text="ok")

    async def run():
        transport = PinnedTransport(check, inner=httpx.MockTransport(handler))
        async with httpx.AsyncClient(transport=transport, follow_redirects=True) as client:
            return await client.post("https://site.example/a", content=b"body")
    response = asyncio.run(run())
    assert str(response.url) == "https://site.example/b" and str(response.request.url) == "https://site.example/b"
    assert checked == ["https://site.example/a", "https://site.example/b"]
    assert [(r.url.host, r.headers["host"], r.extensions["sni_hostname"]) for r in seen] == \
        [("93.184.216.34", "site.example", "site.example")] * 2
    assert seen[0].read() == b"body" and seen[1].read() == b"body"           # the body travels with the copy


def test_a_check_may_raise_its_own_error():
    class Mine(PermissionError):
        pass

    async def check(url):
        raise Mine("no")

    async def run():
        async with httpx.AsyncClient(transport=PinnedTransport(check, inner=httpx.MockTransport(
                lambda request: httpx.Response(200)))) as client:
            await client.get("http://site.example/")
    with pytest.raises(Mine):
        asyncio.run(run())


def test_the_httpx2_transport_pins_the_same_way():
    httpx2 = pytest.importorskip("httpx2")
    from engine.core.platform.pinned_http import httpx2_transport

    seen = []

    async def check(url):
        return (None, "93.184.216.34") if "site.example" in url else ("internal network address", None)

    def handler(request):
        seen.append(request)
        return httpx2.Response(307, headers={"Location": "http://inside.example/"}) if request.url.path == "/moved" \
            else httpx2.Response(200, text="ok")

    async def run(url):
        transport = httpx2_transport(check, inner=httpx2.MockTransport(handler))
        async with httpx2.AsyncClient(transport=transport, follow_redirects=True) as client:
            return await client.get(url)
    assert asyncio.run(run("https://site.example:8443/x")).text == "ok"
    assert (seen[0].url.host, seen[0].url.port, seen[0].headers["host"], seen[0].extensions["sni_hostname"]) == \
        ("93.184.216.34", 8443, "site.example:8443", "site.example")
    with pytest.raises(PinnedRefused):
        asyncio.run(run("https://site.example/moved"))
    assert [r.url.host for r in seen] == ["93.184.216.34", "93.184.216.34"]


@pytest.mark.parametrize("variables, url, proxied", [
    ({}, "https://site.example/", False),
    ({"HTTPS_PROXY": "http://proxy:3128"}, "https://site.example/", True),
    ({"HTTPS_PROXY": "http://proxy:3128"}, "http://site.example/", False),
    ({"HTTP_PROXY": "http://proxy:3128"}, "http://site.example/", True),
    ({"ALL_PROXY": "socks5://proxy:1080"}, "http://site.example/", True),
    ({"HTTPS_PROXY": "http://proxy:3128", "NO_PROXY": "*"}, "https://site.example/", False),
    ({"HTTPS_PROXY": "http://proxy:3128", "NO_PROXY": "other.example, site.example"}, "https://site.example/", False),
    ({"HTTPS_PROXY": "http://proxy:3128", "NO_PROXY": ".example"}, "https://a.site.example/", False),
    ({"HTTPS_PROXY": "http://proxy:3128", "NO_PROXY": "le.example"}, "https://site.example/", True),
    ({"HTTPS_PROXY": "http://proxy:3128", "NO_PROXY": "192.168.1.5:9000"}, "https://192.168.1.5:9000/", False),
])
def test_environment_proxy_follows_the_proxy_variables(monkeypatch, variables, url, proxied):
    from engine.core.platform.pinned_http import environment_proxy

    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "REQUEST_METHOD"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    assert environment_proxy(url) is proxied


def test_one_pool_per_tls_name_so_a_connection_never_serves_another_name(monkeypatch):
    built = []

    class Pool(httpx.AsyncBaseTransport):
        def __init__(self, **options):
            self.seen, self.closed = [], False
            built.append(self)

        async def handle_async_request(self, request):
            self.seen.append(request.headers["host"])
            return httpx.Response(200)

        async def aclose(self):
            self.closed = True

    async def check(url):
        return None, "93.184.216.34"                       # two names, one address (a shared CDN)

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", Pool)

    async def run():
        async with httpx.AsyncClient(transport=PinnedTransport(check)) as client:
            for url in ("https://a.example/", "https://b.example/", "https://a.example/2"):
                await client.get(url)
    asyncio.run(run())
    assert [pool.seen for pool in built] == [["a.example", "a.example"], ["b.example"]]
    assert all(pool.closed for pool in built)
