"""
The suite's network guard (tests/support/network_guard.py, AR-24): no outbound connection, no name lookup, Ollama
never reached; loopback only to the ports the tests open; Unix sockets allowed; a `network` marker to opt in.
"""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests.support import network_guard
from tests.support.network_guard import STATE, NetworkBlockedError, ResolutionBlockedError

# TEST-PORT-1: a core test never skips (scripts/ci/verify.py fails the suite stage when one does)
pytestmark = pytest.mark.core
PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def expected_violations(request):
    """The violations this test provokes on purpose: checked here, then removed so the guard does not fail it."""
    start = len(STATE.violations)
    found: list[str] = []
    yield found
    with STATE.lock:
        found.extend(STATE.violations[start:])
        del STATE.violations[start:]


def test_a_connection_to_ollama_is_refused_naming_the_test(request, expected_violations):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(NetworkBlockedError) as refused:
            sock.connect(("127.0.0.1", 11434))
    assert request.node.nodeid in str(refused.value) and "127.0.0.1:11434" in str(refused.value)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        assert sock.connect_ex(("127.0.0.1", 11434)) != 0                    # refused, recorded too
    assert isinstance(refused.value, ConnectionRefusedError)               # the code under test sees "unreachable"


def test_outbound_connections_and_lookups_are_refused(expected_violations):
    with pytest.raises(ResolutionBlockedError):
        socket.getaddrinfo("example.com", 443)
    with pytest.raises(ResolutionBlockedError):
        socket.gethostbyname("example.com")
    with pytest.raises(OSError):
        socket.create_connection(("example.com", 80), timeout=1)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(NetworkBlockedError):
            sock.connect(("93.184.216.34", 80))
    assert socket.getaddrinfo("localhost", 80)                             # localhost is not a lookup


def test_asyncio_connections_meet_the_guard(expected_violations):
    async def reach(host: str, port: int):
        return await asyncio.open_connection(host, port)

    with pytest.raises(ConnectionRefusedError):
        asyncio.run(reach("127.0.0.1", 11434))
    with pytest.raises(OSError):
        asyncio.run(reach("example.com", 80))
    assert any("127.0.0.1:11434" in text for text in STATE.violations)


def test_loopback_servers_of_the_test_and_unix_sockets_are_allowed(tmp_path):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))                     # the port is recorded by the guard
        server.listen(1)
        with socket.create_connection(server.getsockname(), timeout=2):
            pass

    async def serve_and_reach():
        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        _, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.close()
        server.close()
        await server.wait_closed()

    asyncio.run(serve_and_reach())
    path = str(tmp_path / "s.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(path)
        server.listen(1)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.connect(path)


def test_a_registered_port_of_another_process_is_allowed():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        network_guard.allow_port(server.getsockname()[1])    # what a fixture does for a spawned server's port
        with socket.create_connection(("localhost", server.getsockname()[1]), timeout=2):
            pass


def test_the_tests_ollama_is_stopped(isolated_settings):
    """The tests' settings point Ollama to a loopback port where nothing listens: refused at once, not a violation."""
    url = isolated_settings.ollama.base_url
    assert url == network_guard.stopped_ollama_url() and not url.endswith(":11434")
    port = int(url.rsplit(":", 1)[1])
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(ConnectionRefusedError) as refused:
            sock.connect(("127.0.0.1", port))
    assert not isinstance(refused.value, NetworkBlockedError)
    assert isolated_settings.location.lookup == "off"


@pytest.mark.network
def test_the_network_marker_is_skipped_by_default():
    raise AssertionError("a test marked network runs only with --run-network")


def test_a_swallowed_connection_still_fails_the_test(tmp_path):
    """End to end in a separate pytest run: the code under test hides the error, the guard fails the test anyway."""
    (tmp_path / "test_inner.py").write_text(textwrap.dedent("""
        import socket

        import pytest


        def test_reaches_ollama():
            try:
                socket.create_connection(("127.0.0.1", 11434), timeout=1)
            except OSError:
                pass                                  # the code under test swallows it


        def test_offline():
            assert True


        @pytest.mark.network
        def test_online():
            raise AssertionError("skipped by default")
    """), encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT)}
    env.pop("CARLEGID_TESTS_NETWORK", None)
    run = subprocess.run([sys.executable, "-m", "pytest", "-p", "tests.support.network_guard", "-p", "no:cacheprovider",
                          "-q", "test_inner.py"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    output = run.stdout + run.stderr
    assert run.returncode == 1, output
    assert "test_inner.py::test_reaches_ollama tried to connect to 127.0.0.1:11434" in output
    assert "ERROR test_inner.py::test_reaches_ollama" in output and "test_offline" not in output
    assert "1 skipped, 1 error" in output                     # test_online skipped; the error at the teardown
