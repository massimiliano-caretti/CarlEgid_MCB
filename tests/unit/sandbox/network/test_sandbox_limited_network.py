"""
"Limited" sandbox network (engine/sandbox/network/proxy.py, engine/sandbox/network/relay.py, plan_for in engine/sandbox/core.py):
host allowlist, GET / HEAD only, through CarlEgid's filtering proxy. Security checks: a host outside the allowlist,
a POST (plain and inside an HTTPS tunnel), a body, another port and an allowed name that points to this computer are
all refused; inside bubblewrap the proxy is the only way out (a direct connection fails). Off by default: plans are
unchanged.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from tests.unit.coding.workspace.test_agent_web_hooks import make_context

from engine.sandbox.network import proxy as net_proxy
from engine.sandbox.network.proxy import CertificateAuthority, FilteringProxy, allowlist, host_allowed, public_address


@pytest.fixture()
def sock():
    """
    The proxy's socket file in a short folder: a Unix socket path is limited to about 104-108 bytes, and the test's
    tmp_path (under a long TMPDIR, or a high pytest-NNN counter) can exceed it. Like the engine, the per-user runtime
    folder when there is one, else the system temporary folder, else /tmp.
    """
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    candidates = [runtime, "/tmp", tempfile.gettempdir()]
    parent = next((Path(c) for c in candidates if c and Path(c).is_dir() and os.access(c, os.W_OK)), None)
    folder = Path(tempfile.mkdtemp(prefix="g-sock-", dir=parent))
    yield folder / "p.sock"
    shutil.rmtree(folder, ignore_errors=True)


# --------------------------------------------------------------------------- #
# Allowlist
# --------------------------------------------------------------------------- #

def test_presets_and_host_matching():
    hosts = allowlist(["pypi", "readthedocs", "nonsense"], ["Example.org.", "https://docs.example.com/path", "*.cdn.test"])
    assert {"pypi.org", "files.pythonhosted.org", "*.readthedocs.io", "example.org", "docs.example.com"} <= set(hosts)
    assert host_allowed("files.pythonhosted.org", hosts) and host_allowed("EXAMPLE.org", hosts)
    assert host_allowed("a.b.cdn.test", hosts) and not host_allowed("cdn.test", hosts)
    assert not host_allowed("pypi.org.evil.com", hosts) and not host_allowed("evilpypi.org", hosts)
    assert set(allowlist(["registries"], [])) >= {"registry.npmjs.org", "crates.io", "proxy.golang.org"}
    assert allowlist([], []) == ()


def test_only_public_addresses():
    for address in ("127.0.0.1", "10.0.0.5", "192.168.1.2", "172.16.0.1", "169.254.1.1", "::1", "fe80::1",
                    "::ffff:127.0.0.1", "0.0.0.0", "100.64.0.1", "not an ip"):
        assert not public_address(address), address
    assert public_address("151.101.0.223") and public_address("2a04:4e42::223")


# --------------------------------------------------------------------------- #
# The proxy (direct, on a Unix socket of the test)
# --------------------------------------------------------------------------- #

async def _raw(socket_path, data: bytes) -> bytes:
    reader, writer = await asyncio.open_unix_connection(str(socket_path))
    writer.write(data)
    await writer.drain()
    answer = await asyncio.wait_for(reader.read(), timeout=10)
    writer.close()
    return answer


def _status(answer: bytes) -> int:
    return int(answer.split(b" ", 2)[1])


class _Upstream:
    """A local HTTP(S) server standing in for a real host; records what it received."""

    def __init__(self):
        self.requests: list[bytes] = []

    async def handle(self, reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        self.requests.append(head)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello")
        await writer.drain()
        writer.close()


def _proxy_case(tmp_path, upstream_tls: bool = False):
    """(proxy, upstream, authority, servers to start) with allowed.test resolving to 127.0.0.1 (treated as public)."""
    authority = CertificateAuthority(tmp_path)
    upstream = _Upstream()

    async def resolver(host, port, type=None):
        return [(None, None, None, "", ("127.0.0.1", port))]

    return authority, upstream, resolver


def test_proxy_refuses_disallowed_hosts_methods_bodies_and_ports(tmp_path, monkeypatch, sock):
    authority, upstream, resolver = _proxy_case(tmp_path)

    async def scenario():
        server = await asyncio.start_server(upstream.handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(net_proxy, "public_address", lambda address: True)
        proxy = FilteringProxy(("allowed.test",), sock, authority, resolver=resolver, port_map={80: port})
        await proxy.start()
        results = {
            "other host": await _raw(sock, b"GET http://evil.example/ HTTP/1.1\r\nHost: evil.example\r\n\r\n"),
            "post": await _raw(sock, b"POST http://allowed.test/x HTTP/1.1\r\nHost: allowed.test\r\nContent-Length: 2\r\n\r\nhi"),
            "put": await _raw(sock, b"PUT http://allowed.test/x HTTP/1.1\r\nHost: allowed.test\r\n\r\n"),
            "body": await _raw(sock, b"GET http://allowed.test/ HTTP/1.1\r\nHost: allowed.test\r\nContent-Length: 4\r\n\r\nabcd"),
            "chunked": await _raw(sock, b"GET http://allowed.test/ HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n"),
            "port": await _raw(sock, b"GET http://allowed.test:8080/ HTTP/1.1\r\n\r\n"),
            "connect other": await _raw(sock, b"CONNECT evil.example:443 HTTP/1.1\r\n\r\n"),
            "connect port": await _raw(sock, b"CONNECT allowed.test:22 HTTP/1.1\r\n\r\n"),
            "origin form": await _raw(sock, b"GET / HTTP/1.1\r\nHost: allowed.test\r\n\r\n"),
            "garbage": await _raw(sock, b"hello\r\n\r\n"),
            "allowed": await _raw(sock, b"GET http://allowed.test/ok?q=1 HTTP/1.1\r\nHost: x\r\nProxy-Authorization: s\r\n\r\n"),
            "head": await _raw(sock, b"HEAD http://allowed.test/ok HTTP/1.1\r\n\r\n"),
            "smuggled": await _raw(sock, b"GET http://allowed.test/ HTTP/1.1\r\nX: a\n\nPOST /x HTTP/1.1\nY: b\r\n\r\n"),
            "bad port": await _raw(sock, b"GET http://allowed.test:99999/ HTTP/1.1\r\n\r\n"),
        }
        proxy.server.close()
        server.close()
        return results

    results = asyncio.run(scenario())
    expected = {"other host": 403, "post": 405, "put": 405, "body": 400, "chunked": 400, "port": 403, "connect other": 403,
                "connect port": 403, "origin form": 400, "garbage": 400, "allowed": 200, "head": 200,
                "smuggled": 400, "bad port": 400}
    assert {name: _status(answer) for name, answer in results.items()} == expected
    assert b"CarlEgid limited network" in results["post"]
    # Only the two allowed requests reached the host, rewritten: Host fixed, proxy credentials dropped, one request
    assert len(upstream.requests) == 2
    first = upstream.requests[0].decode()
    assert first.startswith("GET /ok?q=1 HTTP/1.1\r\nHost: allowed.test\r\n") and "Proxy-Authorization" not in first
    assert "Connection: close" in first


def test_allowed_name_pointing_to_this_computer_is_refused(tmp_path, sock):
    async def scenario():
        proxy = FilteringProxy(("localhost", "127.0.0.1"), sock, None)
        await proxy.start()
        answers = [await _raw(sock, b"GET http://localhost/ HTTP/1.1\r\n\r\n"),
                   await _raw(sock, b"GET http://127.0.0.1/ HTTP/1.1\r\n\r\n"),
                   await _raw(sock, b"CONNECT localhost:443 HTTP/1.1\r\n\r\n")]
        proxy.server.close()
        return answers

    answers = asyncio.run(scenario())
    assert [_status(a) for a in answers] == [403, 403, 403]
    assert b"local or private" in answers[0]
    assert b"cryptography" in answers[2] or b"local or private" in answers[2]


def test_https_tunnel_is_inspected_get_passes_post_refused(tmp_path, monkeypatch, sock):
    authority, upstream, resolver = _proxy_case(tmp_path)
    # The upstream "real host": its own certificate (another CA), trusted by the proxy's upstream context
    upstream_ca = CertificateAuthority(tmp_path)
    (tmp_path / "upstream_ca.pem").write_bytes(upstream_ca.pem())
    upstream_ssl = ssl.create_default_context(cafile=str(tmp_path / "upstream_ca.pem"))
    (tmp_path / "proxy_ca.pem").write_bytes(authority.pem())
    client_ssl = ssl.create_default_context(cafile=str(tmp_path / "proxy_ca.pem"))

    async def tunnel(sock, request: bytes) -> bytes:
        reader, writer = await asyncio.open_unix_connection(str(sock))
        writer.write(b"CONNECT allowed.test:443 HTTP/1.1\r\nHost: allowed.test:443\r\n\r\n")
        await writer.drain()
        assert (await reader.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 200")
        await writer.start_tls(client_ssl, server_hostname="allowed.test")
        writer.write(request)
        await writer.drain()
        answer = await asyncio.wait_for(reader.read(), timeout=10)
        writer.close()
        return answer

    async def scenario():
        server = await asyncio.start_server(upstream.handle, "127.0.0.1", 0, ssl=upstream_ca.server_context("allowed.test"))
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(net_proxy, "public_address", lambda address: True)
        proxy = FilteringProxy(("allowed.test",), sock, authority, resolver=resolver,
                               upstream_ssl=upstream_ssl, port_map={443: port})
        await proxy.start()
        results = [await tunnel(sock, b"GET /simple/ HTTP/1.1\r\nHost: allowed.test\r\n\r\n"),
                   await tunnel(sock, b"POST /upload HTTP/1.1\r\nHost: allowed.test\r\nContent-Length: 1\r\n\r\nx")]
        proxy.server.close()
        server.close()
        return results

    get, post = asyncio.run(scenario())
    assert _status(get) == 200 and get.endswith(b"hello")
    assert _status(post) == 405
    assert len(upstream.requests) == 1 and upstream.requests[0].startswith(b"GET /simple/ HTTP/1.1")


def test_without_cryptography_https_is_refused(tmp_path, sock):
    async def scenario():
        proxy = FilteringProxy(("allowed.test",), sock, None)
        await proxy.start()
        answer = await _raw(sock, b"CONNECT allowed.test:443 HTTP/1.1\r\n\r\n")
        proxy.server.close()
        return answer

    answer = asyncio.run(scenario())
    assert _status(answer) == 403 and b"cryptography" in answer


# --------------------------------------------------------------------------- #
# Plans: off by default, which runs get the limited network
# --------------------------------------------------------------------------- #

def _plan(services, tmp_path, **kwargs):
    from engine.sandbox.core import plan_for

    context, _ = make_context(services, project_root=tmp_path)
    return plan_for(context, **kwargs)


def test_off_by_default_plans_unchanged(services, tmp_path):
    agent = services.settings.agent
    assert agent.sandbox_network_limited == "off"
    agent.sandbox = "task"
    for purpose in ("tests", "script", "install"):
        plan = _plan(services, tmp_path, purpose=purpose)
        assert plan.limited_hosts == () and not any("network/relay.py" in part for part in plan.prefix)
        assert plan.describe()["network"] in ("on", "off") and "limited_hosts" not in plan.describe()


def test_modes_choose_the_runs(services, tmp_path, monkeypatch):
    from engine.sandbox import core as sandbox

    started = []

    def fake_endpoint(hosts):
        started.append(hosts)
        folder = tmp_path / "net"
        folder.mkdir(exist_ok=True)
        return net_proxy.Endpoint(folder, folder / "proxy.sock", None, hosts)

    monkeypatch.setattr(net_proxy, "endpoint_for", fake_endpoint)
    agent = services.settings.agent
    agent.sandbox = "task"
    agent.sandbox_limited_presets = ["pypi"]
    agent.sandbox_limited_hosts = ["docs.example.org"]
    agent.sandbox_network_limited = "offline"
    tests_plan = _plan(services, tmp_path, purpose="tests")
    assert tests_plan.limited_hosts == ("docs.example.org", "files.pythonhosted.org", "pypi.org")
    assert any(part.endswith("network/relay.py") for part in tests_plan.prefix)
    if tests_plan.isolated:
        assert tests_plan.limited_enforced and not tests_plan.network and tests_plan.describe()["network"] == "limited"
        prefix = tests_plan.prefix
        assert "--unshare-net" in prefix
        bound = prefix.index(str(tmp_path / "net"))
        assert prefix[bound - 1] == "--ro-bind"
    # Runs that have the full network by default keep it in "offline" mode; "all" limits them too
    assert _plan(services, tmp_path, purpose="install").limited_hosts == ()
    agent.sandbox_network_limited = "all"
    assert _plan(services, tmp_path, purpose="install").limited_hosts != ()
    # An explicitly approved network request (network=True) or an explicit "no network" is never changed
    assert _plan(services, tmp_path, purpose="shell", network=True).limited_hosts == ()
    explicit_off = _plan(services, tmp_path, purpose="shell", network=False)
    assert explicit_off.limited_hosts == () and not any("network/relay.py" in p for p in explicit_off.prefix)
    # Other profiles and an empty allowlist: unchanged
    agent.sandbox = "workspace"
    assert _plan(services, tmp_path, purpose="tests").limited_hosts == ()
    agent.sandbox = "task"
    agent.sandbox_limited_presets, agent.sandbox_limited_hosts = [], []
    assert _plan(services, tmp_path, purpose="tests").limited_hosts == ()
    assert sandbox.LIMITED_OFF == "off"


def test_covers_and_session_keys():
    from engine.sandbox.core import SandboxPlan

    offline = SandboxPlan("task", "session", False, False, True, None)
    limited = SandboxPlan("task", "session", False, False, True, None, limited_hosts=("pypi.org",), limited_enforced=True)
    online = SandboxPlan("task", "session", True, False, True, None)
    assert not offline.covers(limited) and limited.covers(offline) and online.covers(limited)
    assert offline.key() != limited.key()


# --------------------------------------------------------------------------- #
# End to end inside bubblewrap: the proxy is the only way out
# --------------------------------------------------------------------------- #

PROBE = r"""
import os, socket, urllib.request, urllib.error
print("network", os.environ.get("CARLEGID_NETWORK"))
try:
    socket.create_connection(("1.1.1.1", 80), timeout=3)
    print("direct OPEN")
except OSError:
    print("direct blocked")
def status(request):
    try:
        return urllib.request.urlopen(request, timeout=20).status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception as exc:
        return type(exc).__name__
print("disallowed", status("http://evil.example/"))
print("post", status(urllib.request.Request("http://pypi.org/upload", data=b"x", method="POST")))
"""


def test_inside_bubblewrap_only_the_proxy_is_reachable(services, tmp_path):
    from engine.sandbox.core import bwrap_works

    if not bwrap_works():
        pytest.skip("bubblewrap cannot create namespaces here")
    agent = services.settings.agent
    agent.sandbox = "task"
    agent.sandbox_network_limited = "offline"
    agent.sandbox_limited_presets = ["pypi"]
    agent.sandbox_limited_hosts = []
    try:
        plan = _plan(services, tmp_path, purpose="script")
        assert plan.limited_enforced
        result = subprocess.run(plan.wrap([sys.executable, "-I", "-c", PROBE]), capture_output=True, text=True,
                                timeout=120, env=plan.environment(), cwd=tmp_path)
    finally:
        net_proxy._hub.close()
    lines = result.stdout.splitlines()
    assert result.returncode == 0, result.stderr
    assert "network limited" in lines and "direct blocked" in lines
    assert "disallowed 403" in lines and "post 405" in lines
    assert os.environ.get("CARLEGID_NETWORK") is None
