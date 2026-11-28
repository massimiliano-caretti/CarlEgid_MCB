"""
The SSH / SFTP connector (engine/integrations/connectors/sftp.py) against a real asyncssh server on 127.0.0.1 with
keys generated for the test (no other host, no network beyond the loopback): SFTP reads inside a chroot, host key
checking on (an unknown host refused with its fingerprint), commands only from the owner's allow-list with their
arguments quoted, the writes only with writes: true and always confirmed, the secret never in an answer.
"""

from __future__ import annotations

import asyncio
import os

import pytest

asyncssh = pytest.importorskip("asyncssh")

from engine.integrations.connectors import catalog                       # noqa: E402
from engine.integrations.connectors.config import Credential, ServiceConfig  # noqa: E402
from engine.integrations.connectors.spec import ConnectorError           # noqa: E402
from engine.integrations.connectors.sftp import SshRunner, command_line  # noqa: E402
from engine.integrations.connectors.tool import ConnectorTool            # noqa: E402

PASSWORD = "correct-horse-battery"
SPEC = catalog.get("ssh")


class Server(asyncssh.SSHServer):
    def begin_auth(self, username):
        return True

    def password_auth_supported(self):
        return True

    def validate_password(self, username, password):
        return username == "max" and password == PASSWORD


class SshFixture:
    def __init__(self, root, known_hosts):
        self.root = root
        self.known_hosts = known_hosts
        self.server_key = asyncssh.generate_private_key("ssh-ed25519")
        self.client_key = asyncssh.generate_private_key("ssh-ed25519")
        self.commands: list[str] = []
        self.port = 0

    async def start(self):
        root = str(self.root).encode()

        class Chrooted(asyncssh.SFTPServer):
            def __init__(self, chan):
                super().__init__(chan, chroot=root)

        async def process(proc):
            self.commands.append(proc.command)
            proc.stdout.write(f"ran: {proc.command}\n")
            proc.stderr.write("a warning\n")
            proc.exit(3)

        authorized = asyncssh.import_authorized_keys(self.client_key.export_public_key().decode())
        self.server = await asyncssh.create_server(Server, "127.0.0.1", 0, server_host_keys=[self.server_key],
                                                   authorized_client_keys=authorized, sftp_factory=Chrooted,
                                                   process_factory=process)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    def trust(self):
        line = f"[127.0.0.1]:{self.port} {self.server_key.export_public_key().decode().strip()}\n"
        self.known_hosts.write_text(line)

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()


def runner(fixture, tmp_path, **options) -> SshRunner:
    service = ServiceConfig(name="ssh", enabled=True, url=f"ssh://127.0.0.1:{fixture.port}", account="max",
                            timeout_s=10, writes=options.pop("writes", False),
                            options={"known_hosts": str(fixture.known_hosts), **options})
    return SshRunner(SPEC, service, Credential(service, tmp_path / "secrets"))


def with_server(tmp_path, body, trusted=True):
    root = tmp_path / "remote"
    root.mkdir()
    (root / "docs").mkdir()
    (root / "docs" / "notes.txt").write_text("hello from the server\n")
    (root / "blob.bin").write_bytes(bytes(range(256)) * 4)

    async def main():
        fixture = await SshFixture(root, tmp_path / "known_hosts").start()
        if trusted:
            fixture.trust()
        try:
            return await body(fixture)
        finally:
            await fixture.stop()
    return asyncio.run(main())


async def op(ssh: SshRunner, name: str, **arguments):
    return await ssh.call(SPEC.operation(name), arguments)


def test_sftp_reads_with_a_password(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_CONNECTOR_SSH", PASSWORD)

    async def body(fixture):
        ssh = runner(fixture, tmp_path)
        listing = await op(ssh, "list", path=".")
        names = {entry["name"]: entry["type"] for entry in listing["entries"]}
        assert names == {"docs": "dir", "blob.bin": "file"} and listing["truncated"] is False
        info = await op(ssh, "stat", path="docs/notes.txt")
        assert info["type"] == "file" and info["size"] == len("hello from the server\n")
        text = await op(ssh, "read", path="docs/notes.txt")
        assert text["text"] == "hello from the server\n" and text["truncated"] is False
        binary = await op(ssh, "read", path="blob.bin", max_bytes=16)
        assert "base64" in binary and binary["bytes"] == 1024 and binary["truncated"] is True
        with pytest.raises(ConnectorError, match="is a folder"):
            await op(ssh, "read", path="docs")
        with pytest.raises(ConnectorError, match=r"'\.\.' is not allowed"):
            await op(ssh, "read", path="docs/../../etc/passwd")
    with_server(tmp_path, body)


def test_a_private_key_in_the_secret_signs_in(tmp_path, monkeypatch):
    async def body(fixture):
        monkeypatch.setenv("CARLEGID_CONNECTOR_SSH", fixture.client_key.export_private_key().decode())
        listing = await op(runner(fixture, tmp_path), "list")
        assert {entry["name"] for entry in listing["entries"]} == {"docs", "blob.bin"}
    with_server(tmp_path, body)


def test_an_unknown_host_is_refused_with_its_fingerprint(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_CONNECTOR_SSH", PASSWORD)

    async def body(fixture):
        with pytest.raises(ConnectorError) as error:
            await op(runner(fixture, tmp_path), "list")
        message = str(error.value)
        assert error.value.kind == "refused" and fixture.server_key.get_fingerprint("sha256") in message
        assert f"[127.0.0.1]:{fixture.port} ssh-ed25519 " in message and "does not exist yet" in message
        fixture.known_hosts.write_text(f"[127.0.0.1]:{fixture.port} "
                                       f"{fixture.client_key.export_public_key().decode()}")   # another key
        with pytest.raises(ConnectorError, match="its key changed"):
            await op(runner(fixture, tmp_path), "stat", path="docs")
    with_server(tmp_path, body, trusted=False)


def test_a_wrong_password_never_shows_the_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_CONNECTOR_SSH", "wrong-password-123")

    async def body(fixture):
        with pytest.raises(ConnectorError) as error:
            await op(runner(fixture, tmp_path), "list")
        assert "wrong-password-123" not in str(error.value) and "PermissionDenied" in str(error.value)
    with_server(tmp_path, body)


def test_commands_come_only_from_the_allow_list_with_quoted_arguments(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_CONNECTOR_SSH", PASSWORD)
    assert command_line("df", ["-h", "a b; rm -rf /", "$(id)"], ["df"]) == "df -h 'a b; rm -rf /' '$(id)'"
    for refused, allowed in (("rm", ["df"]), ("df -h", ["df"]), ("df", []), ("DF", ["df"])):
        with pytest.raises(ConnectorError, match="not an allowed command"):
            command_line(refused, [], allowed)

    async def body(fixture):
        empty = runner(fixture, tmp_path)
        with pytest.raises(ConnectorError, match=r"allowed: none \(options.commands is empty\)"):
            await op(empty, "run", command="uptime")
        ssh = runner(fixture, tmp_path, commands=["uptime", "echo", "bad name;"])
        result = await op(ssh, "run", command="echo", args=["hi; reboot", "`id`"])
        assert fixture.commands == ["echo 'hi; reboot' '`id`'"]
        assert result["stdout"] == "ran: echo 'hi; reboot' '`id`'\n" and result["stderr"] == "a warning\n"
        assert result["exit_status"] == 3 and result["truncated"] is False
        with pytest.raises(ConnectorError, match=r"allowed: uptime, echo$"):     # "bad name;" is ignored
            await op(ssh, "run", command="bad name;")
    with_server(tmp_path, body)


def test_writes_need_writes_true_and_always_ask(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_CONNECTOR_SSH", PASSWORD)
    service = ServiceConfig(name="ssh", enabled=True, url="ssh://127.0.0.1:2222", account="max")
    reader = ConnectorTool(SPEC, service, Credential(service, tmp_path))
    assert reader.read_only and set(reader.operations) == {"list", "stat", "read", "run"}
    writer_config = ServiceConfig(name="ssh", enabled=True, url="ssh://127.0.0.1:2222", account="max", writes=True)
    writer = ConnectorTool(SPEC, writer_config, Credential(writer_config, tmp_path))
    assert {"upload", "mkdir", "remove"} <= set(writer.operations)
    assert writer.always_confirm({"operation": "upload"}, None) and not writer.always_confirm(
        {"operation": "read"}, None)
    assert writer.remote_destination({"operation": "read"}, None) == "the SSH / SFTP connector"

    async def body(fixture):
        ssh = runner(fixture, tmp_path, writes=True)
        assert (await op(ssh, "mkdir", path="new"))["ok"]
        assert (await op(ssh, "upload", path="new/a.txt", content="first"))["bytes"] == 5
        with pytest.raises(ConnectorError, match="exists"):
            await op(ssh, "upload", path="new/a.txt", content="second")
        await op(ssh, "upload", path="new/a.txt", base64="c2Vjb25k", overwrite=True)
        assert (fixture.root / "new" / "a.txt").read_text() == "second"
        assert (await op(ssh, "remove", path="new/a.txt"))["removed"] == "file"
        assert (await op(ssh, "remove", path="new"))["removed"] == "dir"
        assert not (fixture.root / "new").exists()
    with_server(tmp_path, body)


def test_a_silent_server_ends_at_the_timeout(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_CONNECTOR_SSH", PASSWORD)

    async def main():
        async def silent(reader, writer):
            await asyncio.sleep(30)

        server = await asyncio.start_server(silent, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        service = ServiceConfig(name="ssh", enabled=True, url=f"127.0.0.1:{port}", account="max", timeout_s=1)
        try:
            with pytest.raises(ConnectorError, match="no answer within 1 s"):
                await SshRunner(SPEC, service, Credential(service, tmp_path)).call(SPEC.operation("list"), {})
        finally:
            server.close()
    asyncio.run(main())


def test_no_secret_and_reserved_addresses_are_refused_before_connecting(tmp_path, monkeypatch):
    monkeypatch.delenv("CARLEGID_CONNECTOR_SSH", raising=False)
    service = ServiceConfig(name="ssh", enabled=True, url="ssh://127.0.0.1:2222", account="max")
    with pytest.raises(ConnectorError, match="no credential"):
        asyncio.run(SshRunner(SPEC, service, Credential(service, tmp_path)).call(SPEC.operation("list"), {}))
    monkeypatch.setenv("CARLEGID_CONNECTOR_SSH", PASSWORD)
    for url, reason in (("ssh://169.254.169.254", "link-local"), ("ssh://root:pw@host.lan", "user:password@"),
                        ("http://host.lan", "must start with")):
        service = ServiceConfig(name="ssh", enabled=True, url=url, account="max")
        with pytest.raises(ConnectorError, match=reason):
            asyncio.run(SshRunner(SPEC, service, Credential(service, tmp_path)).call(SPEC.operation("list"), {}))
    assert os.environ.get("CARLEGID_CONNECTOR_SSH") == PASSWORD


@pytest.fixture
def ssh_agent(monkeypatch):
    """A real ssh-agent of this test only (its own short socket path), stopped by its PID afterwards."""
    import shutil
    import subprocess
    import tempfile
    import time

    if not (shutil.which("ssh-agent") and shutil.which("ssh-add")):
        pytest.skip("ssh-agent / ssh-add not installed")
    folder = tempfile.mkdtemp(prefix="gsa")
    socket = os.path.join(folder, "agent.sock")
    agent = subprocess.Popen(["ssh-agent", "-D", "-a", socket], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        if os.path.exists(socket):
            break
        time.sleep(0.02)
    monkeypatch.setenv("SSH_AUTH_SOCK", socket)

    def add(key) -> None:
        path = os.path.join(folder, "id_test")
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as handle:
            handle.write(key.export_private_key())
        subprocess.run(["ssh-add", "-q", path], check=True, env={**os.environ, "SSH_AUTH_SOCK": socket},
                       stdin=subprocess.DEVNULL, capture_output=True)
        os.remove(path)

    yield add
    agent.terminate()
    agent.wait(timeout=5)
    shutil.rmtree(folder, ignore_errors=True)


def test_a_key_held_by_ssh_agent_signs_in_without_any_secret(tmp_path, monkeypatch, ssh_agent):
    monkeypatch.delenv("CARLEGID_CONNECTOR_SSH", raising=False)

    async def body(fixture):
        ssh_agent(fixture.client_key)
        fingerprint = fixture.client_key.get_fingerprint("sha256")
        listing = await op(runner(fixture, tmp_path, agent=True, agent_key=fingerprint), "list")
        assert {entry["name"] for entry in listing["entries"]} == {"docs", "blob.bin"}
        with pytest.raises(ConnectorError, match="holds no key SHA256:other"):
            await op(runner(fixture, tmp_path, agent=True, agent_key="SHA256:other"), "list")
        with pytest.raises(ConnectorError, match="no credential"):            # the agent only when asked
            await op(runner(fixture, tmp_path), "list")
    with_server(tmp_path, body)


def test_an_encrypted_key_points_to_ssh_agent_and_a_missing_agent_is_refused(tmp_path, monkeypatch):
    async def body(fixture):
        locked = fixture.client_key.export_private_key("pkcs8-pem", passphrase="unlock me").decode()
        monkeypatch.setenv("CARLEGID_CONNECTOR_SSH", locked)
        with pytest.raises(ConnectorError, match="goes through ssh-agent"):
            await op(runner(fixture, tmp_path), "list")
        monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
        with pytest.raises(ConnectorError, match="no ssh-agent is reachable"):
            await op(runner(fixture, tmp_path, agent=True), "list")
    with_server(tmp_path, body)
