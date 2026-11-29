"""
Security review gap #1 (2026-11-28): a local connection from a process CarlEgid shut in its sandbox never gets the
owner's powers (engine/security/auth/peer_sandbox.py). A real bubblewrap process (its own PID namespace) connecting to
a local server is recognised; this process is not; the check reads nothing more when no sandbox runs; a fake /proc
shows the socket-table lookup for IPv4 and IPv6.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time

import pytest

from engine.security.auth import peer_sandbox


@pytest.mark.skipif(not sys.platform.startswith("linux") or shutil.which("bwrap") is None, reason="Linux + bubblewrap")
def test_a_sandboxed_process_is_recognised_and_this_one_is_not():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    port = server.getsockname()[1]
    seen: list[bool] = []

    def accept():
        for _ in range(2):
            connection, address = server.accept()
            seen.append(peer_sandbox.sandboxed(address, ("127.0.0.1", port), root=str(os.getpid())))
            connection.recv(1)
            connection.close()
    worker = threading.Thread(target=accept)
    worker.start()
    own = socket.create_connection(("127.0.0.1", port))
    time.sleep(0.3)
    own.send(b"x")
    own.close()
    code = f"import socket,time;s=socket.create_connection(('127.0.0.1',{port}));time.sleep(1);s.send(b'x')"
    probe = subprocess.run(["bwrap", "--unshare-pid", "--dev-bind", "/", "/", "--proc", "/proc", sys.executable, "-c",
                            code], capture_output=True, timeout=30)
    worker.join(10)
    server.close()
    if probe.returncode != 0:
        pytest.skip(f"bubblewrap cannot run here: {probe.stderr.decode()[:200]}")
    assert seen == [False, True]


def test_no_sandbox_running_reads_no_socket_table(monkeypatch):
    monkeypatch.setattr(peer_sandbox, "sandboxed_pids", lambda proc, root=None: [])
    monkeypatch.setattr(peer_sandbox, "socket_inode", lambda *a, **k: pytest.fail("the tables were read"))
    assert peer_sandbox.sandboxed(("127.0.0.1", 5000), ("127.0.0.1", 8780)) is False


def test_the_socket_tables_are_read_for_ipv4_and_ipv6(tmp_path):
    (tmp_path / "net").mkdir()
    header = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
    (tmp_path / "net" / "tcp").write_text(
        header + "   0: 0100007F:1388 0100007F:224C 01 00000000:00000000 00:00000000 00000000  1000        0 4242 1\n")
    v6_local = peer_sandbox._v6(bytes(15) + b"\x01", 5001)
    v6_remote = peer_sandbox._v6(bytes(15) + b"\x01", 8780)
    (tmp_path / "net" / "tcp6").write_text(
        header + f"   0: {v6_local} {v6_remote} 01 00000000:00000000 00:00000000 00000000  1000        0 5353 1\n")
    assert peer_sandbox.socket_inode(("127.0.0.1", 5000), ("127.0.0.1", 8780), tmp_path) == 4242
    assert peer_sandbox.socket_inode(("::1", 5001), ("::1", 8780), tmp_path) == 5353
    assert peer_sandbox.socket_inode(("127.0.0.1", 5999), ("127.0.0.1", 8780), tmp_path) is None
    assert peer_sandbox.sandboxed(("192.168.1.5", 5000), ("192.168.1.2", 8780)) is False      # not loopback


def test_the_gate_and_the_owner_check_refuse_a_sandboxed_peer(monkeypatch):
    from types import SimpleNamespace

    from engine.security.auth import access_policy

    access_policy._SANDBOX_CACHE.clear()
    calls = []

    def fake(client, server, root=None):
        calls.append((client, server))
        return client[1] == 40001
    monkeypatch.setattr(peer_sandbox, "sandboxed", fake)

    def connection(port):
        return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1", port=port), scope={
            "server": ("0.0.0.0", 8780), "method": "POST"}, url=SimpleNamespace(path="/api/permissions/p1"))
    own, boxed = connection(40000), connection(40001)
    assert access_policy.is_local_request(own) is True and access_policy.gate_problem(own, lambda: None) is None
    assert access_policy.is_local_request(boxed) is False
    assert access_policy.gate_problem(boxed, lambda: None)[0] in (401, 403)       # no account: refused
    assert calls[1] == (("127.0.0.1", 40001), ("127.0.0.1", 8780))                # 0.0.0.0: the loopback end
    before = len(calls)
    access_policy.is_local_request(boxed)
    assert len(calls) == before                                                     # cached per connection
