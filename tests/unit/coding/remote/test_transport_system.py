"""
engine/coding/remote/transport.py, shared helpers and the OpenSSH transport (L5.3c). No network and no real ssh: the
"ssh" program is a local script that runs the remote `sh -c` here, answers `-G` with a resolved configuration and
`-O exit` like a ControlMaster. Covered: known_hosts files, the secret key file's mode check, the private control
folder, bounded reads, the ssh client's own failures (host key changed / unknown, login, network) against a failing
remote command, the hardened options, stdin, output caps, timeouts, a client that cannot start, resolve, key scans.
"""

from __future__ import annotations

import asyncio
import base64
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.remote import transport as T
from engine.coding.remote.address import RemoteAddress

pytestmark = pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX shell scripts as fake programs")

FAKE_SSH = """#!/bin/sh
for last; do :; done
case " $* " in
  *" -G "*) printf 'user max\\nhostname build.internal\\nport 2222\\n'; exit 0 ;;
  *" -O exit "*) echo exit >> "$0.closed"; exit 0 ;;
esac
exec sh -c "$last"
"""
KEY = base64.b64encode(b"a server key").decode()


def _program(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text)
    path.chmod(0o755)
    return path


@pytest.fixture
def ssh(tmp_path):
    """A SystemSshTransport whose ssh client is the local fake (no control folder unless a test sets one)."""
    program = _program(tmp_path, "ssh", FAKE_SSH)
    remote = T.SystemSshTransport(RemoteAddress("build", "/srv", "max", 0), SimpleNamespace(), [tmp_path / "kh"],
                                  None, str(program))
    remote.control = None
    return remote


# --------------------------------------------------------------------------- #
# Shared helpers
# --------------------------------------------------------------------------- #

def test_result_status_and_text():
    assert T.RemoteResult(0, "caffè\n".encode(), b"").ok and T.RemoteResult(0, b"\xff", b"").text() == "�"
    assert not T.RemoteResult(1, b"", b"").ok


def test_known_hosts_files_owner_first(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    own = tmp_path / "carlegid_known_hosts"
    assert T.known_hosts_files(SimpleNamespace(), own) == [tmp_path / ".ssh" / "known_hosts", own,
                                                           T.GLOBAL_KNOWN_HOSTS]
    assert T.known_hosts_files(SimpleNamespace(known_hosts="/k/hosts"), own)[0] == Path("/k/hosts")


def test_secret_key_only_when_private_regular_file(tmp_path):
    assert T.secret_key_file(tmp_path, "build") is None
    key = tmp_path / "remote_ssh_build"
    key.write_text("key")
    key.chmod(0o600)
    assert T.secret_key_file(tmp_path, "build") == key
    key.chmod(0o640)
    assert T.secret_key_file(tmp_path, "build") is None
    (tmp_path / "remote_ssh_dir").mkdir(mode=0o700)
    assert T.secret_key_file(tmp_path, "dir") is None


def test_control_folder_private_or_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(T.tempfile, "gettempdir", lambda: str(tmp_path))
    folder = T.control_folder()
    assert folder == tmp_path / f"carlegid-ssh-{os.getuid()}" and stat.S_IMODE(folder.stat().st_mode) == 0o700
    folder.chmod(0o755)
    assert T.control_folder() is None                            # readable by others: unsafe
    folder.rmdir()
    folder.write_text("not a folder")
    assert T.control_folder() is None


def test_bounded_read_keeps_the_cap_and_drains_the_rest():
    class Stream:
        def __init__(self, chunks):
            self.chunks = list(chunks)

        async def read(self, size):
            return self.chunks.pop(0) if self.chunks else b""

    assert asyncio.run(T.bounded_read(Stream([b"abc", b"def"]), 10)) == (b"abcdef", False)
    assert asyncio.run(T.bounded_read(Stream([b"abcd", b"efgh", b"ij"]), 6)) == (b"abcdef", True)
    assert asyncio.run(T.bounded_read(Stream([b"abc"]), 3)) == (b"abc", False)


@pytest.mark.parametrize("stderr, kind, words", [
    ("@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@", "host_key", "CHANGED"),
    ("Host key for build has changed and you have requested strict checking.", "host_key", "CHANGED"),
    ("Host key verification failed.", "host_key", "not known"),
    ("Unable to negotiate: no matching host key type found", "host_key", "not known"),
    ("max@build: Permission denied (publickey).", "connect", "Permission denied"),
    ("ssh: Could not resolve hostname build: Name or service not known", "connect", "Could not resolve"),
    ("kex_exchange_identification: read: Connection reset", "connect", "kex_exchange"),
])
def test_the_ssh_clients_own_failures(stderr, kind, words):
    failure = T._login_failure(stderr)
    assert failure is not None and failure.kind == kind and words in str(failure)


def test_a_remote_command_failing_with_255_is_not_a_login_failure():
    assert T._login_failure("make: *** [all] Error 255") is None


# --------------------------------------------------------------------------- #
# The OpenSSH transport
# --------------------------------------------------------------------------- #

def test_options_are_hardened_with_control_master_key_and_port(tmp_path):
    address = RemoteAddress("build", "/srv", "", 2200)
    remote = T.SystemSshTransport(address, SimpleNamespace(connect_timeout_s=7, control_persist_s=60),
                                  [tmp_path / "a", tmp_path / "b", tmp_path / "c"], tmp_path / "key")
    remote.control = tmp_path / "ctl"
    words = remote.options()
    pairs = {words[i + 1] for i, word in enumerate(words) if word == "-o"}
    assert {"BatchMode=yes", "StrictHostKeyChecking=yes", "ForwardAgent=no", "PermitLocalCommand=no",
            "ConnectTimeout=7", "ControlMaster=auto", f"ControlPath={tmp_path / 'ctl'}/%C", "ControlPersist=60",
            f'IdentityFile="{tmp_path / "key"}"', "IdentitiesOnly=yes"} <= pairs
    assert f'UserKnownHostsFile="{tmp_path / "a"}" "{tmp_path / "b"}"' in pairs          # two files at most
    assert words[-2:] == ["-p", "2200"]
    remote.control = None
    assert {"ControlMaster=no", "ControlPath=none"} <= set(remote.options())
    command = remote.command("echo 'it''s'")
    assert command[0] == "ssh" and command[-3:] == ["--", "build", "sh -c 'echo '\"'\"'it'\"'\"''\"'\"'s'\"'\"''"]


def test_run_executes_the_script_with_stdin(ssh):
    result = asyncio.run(ssh.run("read line; echo \"got $line\"; echo warn >&2; exit 3", stdin=b"hello\n"))
    assert (result.exit_status, result.stdout, result.stderr, result.truncated) == (3, b"got hello\n", b"warn\n",
                                                                                    False)
    assert ssh.opened and ssh.busy == 0


def test_run_caps_the_output(ssh):
    result = asyncio.run(ssh.run("printf '%0200d' 0", cap=50))
    assert len(result.stdout) == 50 and result.truncated


def test_a_login_failure_raises_and_a_remote_255_does_not(ssh):
    with pytest.raises(T.RemoteTransportError) as raised:
        asyncio.run(ssh.run("echo 'max@build: Permission denied (publickey).' >&2; exit 255"))
    assert raised.value.kind == "connect" and not ssh.opened and ssh.busy == 0
    result = asyncio.run(ssh.run("echo 'remote tool failed' >&2; exit 255"))
    assert result.exit_status == 255 and ssh.opened


def test_a_command_past_its_timeout_is_stopped(ssh):
    with pytest.raises(T.RemoteTransportError) as raised:
        asyncio.run(ssh.run("sleep 5", timeout=0.3))
    assert raised.value.kind == "timeout" and "within 0 s" in str(raised.value) and ssh.busy == 0


def test_a_client_that_cannot_start(tmp_path, ssh):
    ssh.program = str(tmp_path / "missing-ssh")
    with pytest.raises(T.RemoteTransportError) as raised:
        asyncio.run(ssh.run("true"))
    assert raised.value.kind == "missing" and ssh.busy == 0


def test_resolve_applies_the_ssh_configuration(ssh, tmp_path):
    assert asyncio.run(ssh.resolve()) == ("build.internal", 2222)
    ssh.program = str(_program(tmp_path, "ssh-plain", "#!/bin/sh\nprintf 'user max\\n'\n"))
    assert asyncio.run(ssh.resolve()) == ("build", 22)
    ssh.address = RemoteAddress("build", "/srv", "max", 2022)
    assert asyncio.run(ssh.resolve()) == ("build", 2022)


def test_scan_keys_with_and_without_ssh_keyscan(ssh, tmp_path, monkeypatch):
    monkeypatch.setattr(T.shutil, "which", lambda name: None)
    with pytest.raises(T.RemoteTransportError) as raised:
        asyncio.run(ssh.scan_keys("build", 22))
    assert raised.value.kind == "missing"
    scanner = _program(tmp_path, "ssh-keyscan", f"#!/bin/sh\necho '# build:22 SSH-2.0'\necho \"$6 ssh-ed25519 {KEY}\"\n")
    monkeypatch.setattr(T.shutil, "which", lambda name: str(scanner))
    keys = asyncio.run(ssh.scan_keys("build", 22))
    assert [(k.key_type, k.blob) for k in keys] == [("ssh-ed25519", KEY)]


def test_close_ends_the_master_connection_once(ssh, tmp_path):
    ssh.control = tmp_path
    asyncio.run(ssh.close())
    assert not (tmp_path / "ssh.closed").exists()                    # never opened: nothing to close
    asyncio.run(ssh.run("true"))
    asyncio.run(ssh.close())
    assert (tmp_path / "ssh.closed").read_text() == "exit\n" and not ssh.opened
    ssh.opened, ssh.program = True, str(tmp_path / "gone")
    asyncio.run(ssh.close())                                         # a client that cannot start: still closed
    assert not ssh.opened
