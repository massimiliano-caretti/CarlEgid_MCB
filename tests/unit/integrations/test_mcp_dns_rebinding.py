"""
DNS rebinding on the remote MCP connectors (engine/integrations/mcp_http.py) and their OAuth sign-in
(engine/integrations/mcp_oauth.py): the address the SSRF guard checked is the address the request connects to.

The attack: a name answers a public (or allowed) address when the guard resolves it, and another one (the cloud
metadata service, a host of the home network) when the HTTP client resolves it again to connect. Here the guard's
resolver answers the allowed address and "the network" (a mock transport, or the system resolver for the real-socket
test) answers the forbidden one: a client that resolved the name again would connect there; the pinned one never does.
"""

from __future__ import annotations

import asyncio
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

httpx2 = pytest.importorskip("httpx2")
pytest.importorskip("mcp")

from engine.core.platform import pinned_http  # noqa: E402
from engine.integrations import mcp_http  # noqa: E402
from engine.security.guards import url_guard  # noqa: E402
from engine.security.guards.url_guard import UrlRefused  # noqa: E402

PUBLIC, METADATA = "93.184.216.34", "169.254.169.254"
CHECKED = {"mcp.example.com": PUBLIC, "metadata.example.com": METADATA, "nas.lan": "192.168.1.5"}
PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
                   "http_proxy", "https_proxy", "all_proxy", "no_proxy")


@pytest.fixture(autouse=True)
def no_proxy_and_own_ports(monkeypatch):
    for name in PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(url_guard, "protected_ports", lambda: {8780, 8781, 8782})


class RebindingNetwork:
    """The network under the client: connects to an address as given; a NAME is resolved again, now to the
    metadata service (the second DNS answer of a rebinding attack)."""

    def __init__(self, redirects: dict[str, str] | None = None):
        self.connected: list[tuple[str, str, str | None]] = []
        self.redirects = redirects or {}

    def handler(self, request):
        host = request.url.host
        address = host if url_guard._parse(host) is not None else METADATA
        self.connected.append((address, request.headers.get("host"), request.extensions.get("sni_hostname")))
        location = self.redirects.get(request.url.path)
        if location:
            return httpx2.Response(307, headers={"Location": location})
        return httpx2.Response(200, json={"ok": True})


@pytest.fixture()
def network(monkeypatch):
    """The guard resolves with CHECKED; the client's own transport is the rebinding network."""
    async def checked(host, port):
        if host not in CHECKED:
            raise OSError("unknown host")
        return [CHECKED[host]]

    net = RebindingNetwork()
    monkeypatch.setattr(url_guard, "_system_resolver", checked)
    monkeypatch.setattr(httpx2, "AsyncHTTPTransport", lambda **options: httpx2.MockTransport(net.handler))
    return net


def _get(url, **options):
    async def run():
        async with mcp_http.client_factory(url)() as client:
            return await client.get(url, **options)
    return asyncio.run(run())


def test_the_connection_goes_to_the_checked_address_never_to_a_later_dns_answer(network):
    assert _get("https://mcp.example.com/mcp").status_code == 200
    assert network.connected == [(PUBLIC, "mcp.example.com", "mcp.example.com")]     # Host and TLS name kept


def test_an_unpinned_client_would_have_reached_the_metadata_service(network):
    """The control: the same network under a client with the guard as an event hook only (the old way)."""
    async def run():
        hooks = url_guard.guard_hooks(lambda url: url_guard.url_problem(url, allow_private=True))
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(network.handler), event_hooks=hooks) as client:
            await client.get("https://mcp.example.com/mcp")
    asyncio.run(run())
    assert network.connected[0][0] == METADATA


def test_a_redirect_is_checked_again_and_a_refused_target_is_never_contacted(network):
    network.redirects["/mcp"] = "https://metadata.example.com/latest/meta-data/"
    with pytest.raises(UrlRefused, match="link-local"):
        _get("https://mcp.example.com/mcp", follow_redirects=True)
    assert [address for address, _, _ in network.connected] == [PUBLIC]


def test_a_relative_redirect_stays_on_the_name_and_is_pinned_again(network):
    network.redirects["/mcp"] = "/mcp/"
    response = _get("https://mcp.example.com/mcp", follow_redirects=True)
    assert response.status_code == 200 and str(response.url) == "https://mcp.example.com/mcp/"
    assert network.connected == [(PUBLIC, "mcp.example.com", "mcp.example.com")] * 2


def test_owner_typed_private_addresses_still_work_and_are_pinned(network):
    assert _get("http://nas.lan:9000/mcp").status_code == 200
    assert network.connected == [("192.168.1.5", "nas.lan:9000", None)]
    assert _get("http://192.168.1.5:9000/mcp").status_code == 200                 # an address: used as written
    assert network.connected[-1] == ("192.168.1.5", "192.168.1.5:9000", None)


def test_carlegid_itself_and_link_local_addresses_stay_refused(network):
    for url in ("http://127.0.0.1:8780/api/chat", "http://169.254.169.254/latest/meta-data/",
                "http://metadata.example.com/"):
        with pytest.raises(UrlRefused):
            _get(url)
    assert network.connected == []


def test_the_client_keeps_the_library_timeouts_headers_and_auth(network):
    from mcp.shared._httpx_utils import MCP_DEFAULT_SSE_READ_TIMEOUT, MCP_DEFAULT_TIMEOUT

    auth = httpx2.BasicAuth("u", "p")
    client = mcp_http.client_factory("https://mcp.example.com/mcp")(headers={"X-Key": "1"}, auth=auth)
    assert client.timeout == httpx2.Timeout(MCP_DEFAULT_TIMEOUT, read=MCP_DEFAULT_SSE_READ_TIMEOUT)
    assert client.headers["x-key"] == "1" and client.auth is auth and client.follow_redirects is False
    assert isinstance(client._transport, pinned_http._httpx2_class())
    custom = mcp_http.client_factory("https://mcp.example.com/mcp")(timeout=httpx2.Timeout(5.0))
    assert custom.timeout == httpx2.Timeout(5.0)


def test_behind_an_environment_proxy_the_library_client_is_kept_with_the_guard(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    client = mcp_http.client_factory("https://mcp.example.com/mcp")()
    assert not isinstance(client._transport, pinned_http._httpx2_class())
    assert client.event_hooks["request"]                                       # still checked, every request
    monkeypatch.setenv("NO_PROXY", "example.com")
    assert isinstance(mcp_http.client_factory("https://mcp.example.com/mcp")()._transport,
                      pinned_http._httpx2_class())


# --------------------------------------------------------------------------- #
# Real sockets: the client really connects to the checked address
# --------------------------------------------------------------------------- #

def _server(address: str, port: int, seen: list):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("Host"))
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer((address, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_real_sockets_connect_to_the_checked_address_not_to_the_rebound_one(monkeypatch):
    """Two servers on one port: 127.0.0.1 (the address the guard checked) and 127.0.0.2 (the address the system
    resolver answers when the client resolves the name again: the stand-in for a refused address)."""
    good_seen, rebound_seen = [], []
    good = _server("127.0.0.1", 0, good_seen)
    port = good.server_address[1]
    try:
        rebound = _server("127.0.0.2", port, rebound_seen)
    except OSError:
        good.shutdown()
        pytest.skip("127.0.0.2 is not available here")
    original = socket.getaddrinfo

    def rebinding(host, *args, **kwargs):
        if host in ("rebind.test", b"rebind.test"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.2", port))]
        return original(host, *args, **kwargs)

    async def checked(host, port_):
        return ["127.0.0.1"]

    monkeypatch.setattr(url_guard, "_system_resolver", checked)
    monkeypatch.setattr(socket, "getaddrinfo", rebinding)
    url = f"http://rebind.test:{port}/mcp"

    async def pinned():
        async with mcp_http.client_factory(url)() as client:
            return (await client.get(url)).json()

    async def unpinned():
        async with httpx2.AsyncClient(trust_env=False) as client:
            return (await client.get(url)).json()

    try:
        assert asyncio.run(pinned()) == {"ok": True}
        assert good_seen == [f"rebind.test:{port}"] and rebound_seen == []
        asyncio.run(unpinned())                                     # the control: resolving again reaches the other
        assert rebound_seen == [f"rebind.test:{port}"]
    finally:
        good.shutdown()
        rebound.shutdown()


# --------------------------------------------------------------------------- #
# OAuth sign-in: discovery, metadata, registration and token requests
# --------------------------------------------------------------------------- #

def test_oauth_requests_connect_to_the_checked_addresses_only(tmp_path):
    """The OAuth guard's resolver answers public addresses; the network resolves names again to the metadata
    service. The whole sign-in connects only to the checked addresses, with Host and TLS name of the names."""
    import httpx

    from tests.unit.integrations import test_mcp_oauth as oauth

    servers = oauth.FakeServers()
    manager = oauth.manager_for(servers, tmp_path)
    inner = servers.network.handler

    def rebinding(request: httpx.Request) -> httpx.Response:
        if url_guard._parse(request.url.host) is None:               # a name reached the network: resolved again
            servers.network.connected.append((METADATA, request.headers.get("host"), None))
            return httpx.Response(599)
        return inner(request)

    manager._network = httpx.MockTransport(rebinding)

    async def scenario():
        _, query = await oauth.sign_in(manager, servers)
        await manager.complete(query["state"][0], "good-code", "owner")
        return await manager.access_token("owner", "remote", oauth.MCP)

    assert asyncio.run(scenario()) == "access-1"
    connected = servers.network.connected
    assert connected and {address for address, _, _ in connected} == {oauth.DNS["mcp.example.com"],
                                                                     oauth.DNS["auth.example.com"]}
    assert all(sni == host for _, host, sni in connected)                    # https: TLS name = Host = the name


def test_oauth_refusal_from_the_transport_is_url_refused(tmp_path):
    """A name that turns into the metadata service between the discovery's own check and the request: the
    transport's check refuses it (UrlRefused, shown as "Address refused"), nothing is contacted."""
    from engine.integrations.mcp_oauth import OAuthError
    from tests.unit.integrations import test_mcp_oauth as oauth

    answers = {"auth.example.com": iter([oauth.DNS["auth.example.com"]] * 2)}

    async def flipping(host, port):
        if host in answers:
            return [next(answers[host], METADATA)]
        return await oauth.fake_resolver(host, port)

    servers = oauth.FakeServers()
    manager = oauth.manager_for(servers, tmp_path, resolver=flipping)
    with pytest.raises(OAuthError, match="refused"):
        asyncio.run(oauth.sign_in(manager, servers))
    assert all(address != METADATA for address, _, _ in servers.network.connected)
    assert not any(host.startswith("auth.example.com") for _, host, _ in servers.network.connected)
