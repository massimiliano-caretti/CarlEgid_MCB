"""
check_links: one bounded GET per link (fetch_webpage's HTTP conventions, public-only for network users), with the
final URL, status, content type, verdict and the geo_blocked / login_or_paywall / video_player_present flags.
Every request goes to an httpx.MockTransport: no real website is contacted.
"""

from __future__ import annotations

import asyncio
import functools

import httpx
import pytest

from engine.tools.web import link_check as L
from engine.tools.framework.base import ToolContext

PLAYER_PAGE = ("<html><head><title>Rai 1</title><script src='/js/hls.min.js'></script></head><body>"
               "<video id='p' src='https://cdn.example/live/rai1.m3u8'></video><p>Diretta Rai 1</p></body></html>")
GEO_PAGE = "<html><body><h1>Contenuto non disponibile all'estero</h1></body></html>"
GEO_IN_SCRIPT = ("<html><body><script>var m='This video is not available in your country';</script>"
                 "<p>Welcome</p></body></html>")
LOGIN_PAGE = "<html><body><p>Accedi per continuare a guardare</p></body></html>"


def handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    html = {"content-type": "text/html; charset=utf-8"}
    if url == "https://tv.example/rai1":
        return httpx.Response(200, headers=html, text=PLAYER_PAGE)
    if url == "https://geo.example/rai1":
        return httpx.Response(302, headers={"location": "https://geo.example/geoblock?from=rai1"})
    if url.startswith("https://geo.example/geoblock"):
        return httpx.Response(200, headers=html, text=GEO_PAGE)
    if url == "https://legal.example/451":
        return httpx.Response(451, headers=html, text="<p>Unavailable for legal reasons</p>")
    if url == "https://forbidden.example/":
        return httpx.Response(403, headers=html, text="<p>Forbidden</p>")
    if url == "https://gone.example/page":
        return httpx.Response(404, headers=html, text="<p>Not found</p>")
    if url == "https://paid.example/match":
        return httpx.Response(302, headers={"location": "https://paid.example/login?next=/match"})
    if url.startswith("https://paid.example/login"):
        return httpx.Response(200, headers=html, text=LOGIN_PAGE)
    if url == "https://cdn.example/live/rai1.m3u8":
        return httpx.Response(200, headers={"content-type": "application/vnd.apple.mpegurl"}, text="#EXTM3U\n")
    if url == "https://news.example/":
        return httpx.Response(200, headers=html, text=GEO_IN_SCRIPT)
    if url == "https://down.example/":
        raise httpx.ConnectError("connection refused", request=request)
    if url == "https://huge.example/file.iso":
        return httpx.Response(200, headers={"content-type": "application/octet-stream"}, content=b"x" * 10)
    return httpx.Response(200, headers=html, text="<p>ok</p>")


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    """The *.example hosts resolve to a public address: the owner's URL guard (engine/security/guards/url_guard.py) checks
    every request, redirects included, before the mock transport answers; no DNS query leaves the test."""
    from engine.security.guards import url_guard

    async def resolver(host, port):
        return ["93.184.216.34"]
    monkeypatch.setattr(url_guard, "_system_resolver", resolver)


@pytest.fixture
def mocked_http(monkeypatch):
    """Every httpx.AsyncClient built by the tool gets the mock transport (the tool's own headers / hooks kept)."""
    seen: list[httpx.Request] = []

    def recording(request):
        seen.append(request)
        return handler(request)
    real = httpx.AsyncClient
    monkeypatch.setattr(L.httpx, "AsyncClient",
                        functools.partial(real, transport=httpx.MockTransport(recording)))
    return seen


def context(services, restricted=False):
    async def emit(event):
        pass
    return ToolContext(conversation_id="chat-links", model_name="m", services=services, emit=emit,
                       restricted=restricted)


def check(services, urls, restricted=False):
    return asyncio.run(L.CheckLinksTool().run({"urls": urls}, context(services, restricted)))


def block_of(output: str, url: str) -> str:
    """The lines of one link in the output."""
    lines = output.splitlines()
    start = next(i for i, line in enumerate(lines) if line.endswith(" " + url))
    end = next((i for i in range(start + 1, len(lines)) if lines[i][:1].isdigit() or not lines[i].startswith("   ")),
               len(lines))
    return "\n".join(lines[start:end])


def test_verdicts_and_flags(services, mocked_http):
    urls = ["https://tv.example/rai1", "https://geo.example/rai1", "https://legal.example/451",
            "https://forbidden.example/", "https://gone.example/page", "https://paid.example/match",
            "https://cdn.example/live/rai1.m3u8", "https://news.example/"]
    result = check(services, urls)
    assert result.ok
    out = result.output
    assert "verdict: reachable | HTTP 200 | text/html | flags: video_player_present" in block_of(out, urls[0])
    geo = block_of(out, urls[1])
    assert "verdict: geo_blocked" in geo and "geo_blocked" in geo.split("flags:")[1]
    assert "final URL (1 redirect): https://geo.example/geoblock?from=rai1" in geo
    assert "verdict: geo_blocked | HTTP 451" in block_of(out, urls[2])
    forbidden = block_of(out, urls[3])
    assert "verdict: blocked | HTTP 403" in forbidden and "possibly geo-blocked" in forbidden
    assert "verdict: dead | HTTP 404" in block_of(out, urls[4])
    paid = block_of(out, urls[5])
    assert "verdict: login_or_paywall" in paid and "https://paid.example/login?next=/match" in paid
    manifest = block_of(out, urls[6])
    assert "video_player_present" in manifest and "stream manifest" in manifest
    news = block_of(out, urls[7])                       # geo wording only inside a script: not a geo-block
    assert "verdict: reachable" in news and "flags: none" in news
    assert L.HONEST_NOTE in out and L.GEO_NOTE in out   # reachable != plays; never ways around a geo-block
    # fetch_webpage's conventions: its user agent on every request
    assert all(r.headers.get("user-agent") == L.HTTP_HEADERS["User-Agent"] for r in mocked_http)


def test_dead_links_bad_input_and_limit(services, mocked_http):
    result = check(services, ["https://down.example/", "ftp://x.example/a", "www.ok.example/page",
                              "https://huge.example/file.iso"])
    out = result.output
    assert "verdict: dead" in block_of(out, "https://down.example/") and "ConnectError" in out
    assert "verdict: not_checked" in block_of(out, "ftp://x.example/a") and "invalid URL" in out
    assert "verdict: reachable" in block_of(out, "https://www.ok.example/page")
    assert "application/octet-stream" in block_of(out, "https://huge.example/file.iso")
    assert L.GEO_NOTE not in out
    many = check(services, [f"https://site{i}.example/" for i in range(11)])
    assert "(3 more links not checked: at most 8 per call)" in many.output
    assert len([r for r in mocked_http if r.url.host.startswith("site")]) == L.MAX_LINKS
    assert not check(services, []).ok


def test_network_users_reach_public_sites_only(services, mocked_http):
    """A user connected from the network: the public-only guard of fetch_webpage refuses internal addresses."""
    result = check(services, ["http://127.0.0.1:8770/api/settings", "http://192.168.1.1/"], restricted=True)
    out = result.output
    assert out.count("verdict: not_checked") == 2 and "internal network address" in out
    assert not mocked_http                              # nothing was sent
    owner = check(services, ["http://127.0.0.1:9/x"])   # the owner's turn: same rules as fetch_webpage (allowed)
    assert "verdict: reachable" in owner.output


def test_body_read_is_bounded(services, monkeypatch):
    big = "<html><body>" + "a" * (3 * L.MAX_BODY_BYTES) + "<video></video></body></html>"
    real = httpx.AsyncClient
    monkeypatch.setattr(L.httpx, "AsyncClient", functools.partial(real, transport=httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"content-type": "text/html"}, text=big))))
    out = check(services, ["https://big.example/"]).output
    assert "verdict: reachable" in out and "flags: none" in out   # the <video> beyond the cap was never read


def test_registration_policy_selector_and_guard(services):
    from engine.agents.tool_choice.tool_selector import KEYWORD_TOOLS, ToolSelector
    from engine.core.settings import get_settings
    from engine.security.guards.injection_guard import SENSITIVE_WHEN_SUSPICIOUS, UNTRUSTED_TOOLS
    from engine.tools.framework.registry import default_tools

    tool = next(t for t in default_tools() if t.name == "check_links")
    assert tool.read_only and tool.group == "web"
    policies = get_settings().agent.permissions
    assert policies["check_links"] == policies["fetch_webpage"] == "auto"
    assert "check_links" in UNTRUSTED_TOOLS and "check_links" in SENSITIVE_WHEN_SUSPICIOUS
    essential = ToolSelector._essential_tools
    assert "check_links" in essential("trovami un link per rai 1 in diretta che funzioni, assicurati", False)
    assert "check_links" in essential("give me a stream link and make sure it works", False)
    assert "check_links" not in essential("give me a link to the rai 1 stream", False)
    assert "check_links" not in essential("make sure the tests pass", False)
    # Every request whose Intent Contract asks to open the links (wants_verified_links) is offered the tool the note names
    from engine.agents.intent.detectors import wants_verified_links
    for text in ("verifica che il sito sia raggiungibile", "dammi una diretta live e accertati che funzioni",
                 "find working downloads for this driver", "trouve des liens qui marchent, vérifie"):
        assert wants_verified_links(text) and "check_links" in essential(text, False), text
    assert any("check_links" in names for _, names in KEYWORD_TOOLS)
