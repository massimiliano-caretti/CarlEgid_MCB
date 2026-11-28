"""
engine/coding/remote/transport.py, the asyncssh transport, the transport choice and the pool (L5.3c). asyncssh's
connect / get_server_host_key are replaced by fakes (no network): the connection options (only existing known_hosts
files, user, key, never agent forwarding), host-key and connection failures, a kept connection, output caps, a
missing exit status, timeouts, key scans; make_transport's auto / system / asyncssh choice; the pool's sharing,
open count and idle closing that never closes a busy transport.
"""

from __future__ import annotations

import asyncio
import base64
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.remote import transport as T
from engine.coding.remote.address import RemoteAddress

asyncssh = pytest.importorskip("asyncssh")
KEY = base64.b64encode(b"a server key").decode()
ADDRESS = RemoteAddress("build", "/srv", "max", 2022)


class NotVerifiable(asyncssh.HostKeyNotVerifiable):
    def __init__(self):
        Exception.__init__(self, "host key not verifiable")


class Timeout(asyncssh.TimeoutError):
    def __init__(self):
        Exception.__init__(self, "timed out")


class Refused(asyncssh.Error):
    def __init__(self):
        Exception.__init__(self, "connection lost")


class Connection:
    def __init__(self, outcome):
        self.outcome = outcome
        self.commands = []
        self.closed = False

    async def run(self, command, input=None, encoding="utf-8", timeout=None, check=True):
        self.commands.append((command, input, encoding, check))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome

    def close(self):
        self.closed = True


@pytest.fixture
def connect(monkeypatch):
    """asyncssh.connect recording its arguments; `state["outcome"]` is what run() answers (or raises)."""
    state = {"calls": [], "error": None, "outcome": SimpleNamespace(exit_status=0, stdout=b"ok\n", stderr=b"")}

    async def fake_connect(host, port, **options):
        state["calls"].append((host, port, options))
        if state["error"] is not None:
            raise state["error"]
        state["connection"] = Connection(state["outcome"])
        return state["connection"]

    monkeypatch.setattr(asyncssh, "connect", fake_connect)
    return state


def _remote(tmp_path, key_file=None, address=ADDRESS):
    known = tmp_path / "known_hosts"
    known.write_text("")
    return T.AsyncsshTransport(address, SimpleNamespace(connect_timeout_s=9), [known, tmp_path / "missing"], key_file)


# --------------------------------------------------------------------------- #
# asyncssh
# --------------------------------------------------------------------------- #

def test_one_kept_connection_with_safe_options(tmp_path, connect, monkeypatch):
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/agent.sock")
    remote = _remote(tmp_path, key_file=tmp_path / "key")
    assert not remote.opened
    first = asyncio.run(remote.run("echo ok", stdin=b"in"))
    asyncio.run(remote.run("true"))
    assert first.ok and first.stdout == b"ok\n" and not first.truncated and remote.opened and remote.busy == 0
    (host, port, options), = connect["calls"]
    assert (host, port) == ("build", 2022)
    assert options["known_hosts"] == [str(tmp_path / "known_hosts")] and options["agent_forwarding"] is False
    assert options["username"] == "max" and options["client_keys"] == [str(tmp_path / "key")]
    assert options["connect_timeout"] == 9 and options["agent_path"] == "/run/agent.sock"
    assert connect["connection"].commands[0] == ("sh -c 'echo ok'", b"in", None, False)


def test_no_known_hosts_file_still_checks_keys(tmp_path, connect, monkeypatch):
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    remote = T.AsyncsshTransport(RemoteAddress("build", "/srv"), SimpleNamespace(), [tmp_path / "none"], None)
    asyncio.run(remote.run("true"))
    host, port, options = connect["calls"][0]
    assert port == () and "username" not in options and "client_keys" not in options
    assert options["agent_path"] is None and options["known_hosts"] is not None and options["known_hosts"] != []


@pytest.mark.parametrize("error, kind", [(NotVerifiable(), "host_key"), (Refused(), "connect"),
                                         (OSError("unreachable"), "connect")])
def test_connection_failures(tmp_path, connect, error, kind):
    connect["error"] = error
    with pytest.raises(T.RemoteTransportError) as raised:
        asyncio.run(_remote(tmp_path).run("true"))
    assert raised.value.kind == kind


def test_output_cap_and_missing_exit_status(tmp_path, connect):
    connect["outcome"] = SimpleNamespace(exit_status=None, stdout=b"x" * 30, stderr=None)
    result = asyncio.run(_remote(tmp_path).run("yes", cap=10))
    assert result.exit_status == T.SSH_FAILURE and result.stdout == b"x" * 10 and result.stderr == b""
    assert result.truncated


def test_a_timeout_keeps_the_connection_a_broken_one_is_dropped(tmp_path, connect):
    remote = _remote(tmp_path)
    connect["outcome"] = Timeout()
    with pytest.raises(T.RemoteTransportError) as raised:
        asyncio.run(remote.run("sleep 99", timeout=2))
    assert raised.value.kind == "timeout" and remote.opened and remote.busy == 0
    remote.connection.outcome = Refused()
    with pytest.raises(T.RemoteTransportError) as raised:
        asyncio.run(remote.run("true"))
    assert raised.value.kind == "connect" and not remote.opened


def test_resolve_scan_and_close(tmp_path, connect, monkeypatch):
    remote = _remote(tmp_path, address=RemoteAddress("build", "/srv"))
    assert asyncio.run(remote.resolve()) == ("build", 22)

    async def host_key(host, port):
        if host == "down":
            raise OSError("no route")
        if host == "silent":
            return None
        return SimpleNamespace(export_public_key=lambda form: f"ssh-ed25519 {KEY} comment\n".encode("ascii"))

    monkeypatch.setattr(asyncssh, "get_server_host_key", host_key)
    assert [(k.key_type, k.blob) for k in asyncio.run(remote.scan_keys("build", 22))] == [("ssh-ed25519", KEY)]
    assert asyncio.run(remote.scan_keys("silent", 22)) == []
    with pytest.raises(T.RemoteTransportError):
        asyncio.run(remote.scan_keys("down", 22))
    asyncio.run(remote.run("true"))
    connection = remote.connection
    asyncio.run(remote.close())
    asyncio.run(remote.close())
    assert connection.closed and not remote.opened


# --------------------------------------------------------------------------- #
# The choice of transport
# --------------------------------------------------------------------------- #

def _which(monkeypatch, found):
    monkeypatch.setattr(T.shutil, "which", lambda name: "/usr/bin/ssh" if found else None)


def test_auto_prefers_the_ssh_client_with_the_secret_key(tmp_path, monkeypatch):
    _which(monkeypatch, True)
    key = tmp_path / "remote_ssh_build"
    key.write_text("k")
    key.chmod(0o600)
    made = T.make_transport(ADDRESS, SimpleNamespace(transport="auto"), [], tmp_path)
    assert isinstance(made, T.SystemSshTransport) and made.program == "/usr/bin/ssh" and made.key_file == key


def test_asyncssh_when_asked_or_when_no_ssh_client(tmp_path, monkeypatch):
    _which(monkeypatch, True)
    assert isinstance(T.make_transport(ADDRESS, SimpleNamespace(transport="asyncssh"), [], tmp_path),
                      T.AsyncsshTransport)
    _which(monkeypatch, False)
    made = T.make_transport(ADDRESS, SimpleNamespace(), [], tmp_path)
    assert isinstance(made, T.AsyncsshTransport) and made.key_file is None


def test_no_client_at_all(tmp_path, monkeypatch):
    _which(monkeypatch, False)
    with pytest.raises(T.RemoteTransportError) as raised:
        T.make_transport(ADDRESS, SimpleNamespace(transport="system"), [], tmp_path)
    assert raised.value.kind == "missing"
    monkeypatch.setitem(sys.modules, "asyncssh", None)
    with pytest.raises(T.RemoteTransportError, match="install OpenSSH"):
        T.make_transport(ADDRESS, SimpleNamespace(transport="auto"), [], tmp_path)


# --------------------------------------------------------------------------- #
# The pool
# --------------------------------------------------------------------------- #

class Fake:
    def __init__(self, address):
        self.address = address
        self.opened = False
        self.busy = 0
        self.last_used = 0.0
        self.closed = 0

    async def close(self):
        self.closed += 1


def test_pool_shares_one_transport_per_target_and_port(tmp_path):
    pool = T.TransportPool()
    pool.factory = lambda address, *rest: Fake(address)
    first = pool.get(ADDRESS, None, [], Path(tmp_path))
    assert pool.get(ADDRESS.with_root("/other"), None, [], Path(tmp_path)) is first
    other = pool.get(RemoteAddress("build", "/srv", "max", 22), None, [], Path(tmp_path))
    assert other is not first and pool.count() == 0
    first.opened = True
    assert pool.count() == 1


def test_close_idle_never_closes_a_busy_or_recent_transport(tmp_path, monkeypatch):
    pool = T.TransportPool()
    pool.factory = lambda address, *rest: Fake(address)
    busy = pool.get(ADDRESS, None, [], tmp_path)
    idle = pool.get(RemoteAddress("idle", "/srv"), None, [], tmp_path)
    recent = pool.get(RemoteAddress("recent", "/srv"), None, [], tmp_path)
    monkeypatch.setattr(T.time, "monotonic", lambda: 1000.0)
    busy.busy, recent.last_used = 1, 990.0
    asyncio.run(pool.close_idle(idle_s=60))
    assert (busy.closed, idle.closed, recent.closed) == (0, 1, 0)
    assert pool.get(RemoteAddress("idle", "/srv"), None, [], tmp_path) is not idle      # a new one after closing
    assert T.pool() is T.pool()
