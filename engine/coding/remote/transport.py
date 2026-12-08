"""
The SSH connection of a remote workspace: one persistent connection per host, every operation one remote `sh -c`.

  system    the OpenSSH client (`ssh`, detected, never installed) with ControlMaster: the first command opens the
            master connection, the next ones reuse it (ControlPersist closes it after remote_workspace
            .control_persist_s idle seconds; release() closes it at once). ~/.ssh/config applies (HostName, User,
            Port, ProxyJump, IdentityFile), but these options always win over it: BatchMode=yes (never a password
            prompt), StrictHostKeyChecking=yes (an unknown or changed key is refused by ssh itself), the known_hosts
            files of host_keys.py, no agent / X11 / port forwarding, no LocalCommand;
  asyncssh  the asyncssh library when it is installed (an optional dependency) and no ssh client is: one kept
            connection object, the same known_hosts files (an unknown key is refused), never agent forwarding.

Keys: the owner's ssh-agent (SSH_AUTH_SOCK of the session CarlEgid runs in) or the secret store: a private key
dedicated to CarlEgid in data/secrets/remote_ssh_<host> (mode 600), used as IdentityFile; CarlEgid never reads a
key, a passphrase or a password into a file of its own.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
import shutil
import stat
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from engine.coding.remote.address import RemoteAddress
from engine.coding.remote.host_keys import HostKey, parse_scan
from engine.core.platform import spawn

logger = logging.getLogger(__name__)

SSH_FAILURE = 255                                 # the ssh client's own exit status (connection, host key, login)
GLOBAL_KNOWN_HOSTS = Path("/etc/ssh/ssh_known_hosts")


class RemoteTransportError(RuntimeError):
    """The connection failed (kind: host_key | connect | timeout | missing); the message is for the model / user."""

    def __init__(self, message: str, kind: str = "connect"):
        super().__init__(message)
        self.kind = kind


@dataclass
class RemoteResult:
    exit_status: int
    stdout: bytes
    stderr: bytes
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_status == 0

    def text(self) -> str:
        return self.stdout.decode("utf-8", errors="replace")


# --------------------------------------------------------------------------- #
# Shared helpers
# --------------------------------------------------------------------------- #

def known_hosts_files(settings: Any, own: Path) -> list[Path]:
    """The files a host key is checked against: the owner's, CarlEgid's accepted keys, the system's."""
    configured = str(getattr(settings, "known_hosts", "") or "~/.ssh/known_hosts")
    return [Path(configured).expanduser(), own, GLOBAL_KNOWN_HOSTS]


def secret_key_file(secrets_dir: Path, host: str) -> Path | None:
    """data/secrets/remote_ssh_<host>, a key file of the secret store, when it exists and only its owner reads it."""
    path = Path(secrets_dir) / f"remote_ssh_{host}"
    try:
        info = path.stat()
    except OSError:
        return None
    return path if stat.S_ISREG(info.st_mode) and not info.st_mode & 0o077 else None


def control_folder() -> Path | None:
    """A private folder for the ControlMaster sockets (short path: a socket name has a length limit); None = unsafe."""
    folder = Path(tempfile.gettempdir()) / f"carlegid-ssh-{os.getuid() if hasattr(os, 'getuid') else 'user'}"
    try:
        folder.mkdir(mode=0o700, exist_ok=True)
        info = folder.lstat()
    except OSError:
        return None
    owned = not hasattr(os, "getuid") or info.st_uid == os.getuid()
    return folder if stat.S_ISDIR(info.st_mode) and owned and not info.st_mode & 0o077 else None


async def bounded_read(stream: Any, cap: int) -> tuple[bytes, bool]:
    """Up to `cap` bytes of a stream, the rest drained and dropped; and whether something was dropped."""
    data, cut = bytearray(), False
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            return bytes(data), cut
        room = cap - len(data)
        if room > 0:
            data += chunk[:room]
        cut = cut or len(chunk) > max(room, 0)


def _login_failure(stderr: str) -> RemoteTransportError | None:
    """The ssh client's own failure in its stderr (exit status 255), None when the remote command failed."""
    lowered = stderr.lower()
    if "remote host identification has changed" in lowered or ("host key for" in lowered and "has changed" in lowered):
        return RemoteTransportError("SSH refused: the host key of the server CHANGED (possible attack, or the server "
                                    "was reinstalled). Nothing was run; the owner checks the server's key and fixes "
                                    "known_hosts by hand.", "host_key")
    if "host key verification failed" in lowered or "no matching host key" in lowered:
        return RemoteTransportError("SSH refused: the server's host key is not known. The owner accepts it (its "
                                    "fingerprint) when binding the chat to the host.", "host_key")
    markers = ("permission denied", "could not resolve", "connection refused", "connection timed out",
               "no route to host", "connection closed", "kex_exchange", "operation timed out", "broken pipe")
    if any(marker in lowered for marker in markers):
        return RemoteTransportError(f"SSH connection failed: {stderr.strip()[-400:]}", "connect")
    return None


# --------------------------------------------------------------------------- #
# The OpenSSH client with a ControlMaster connection
# --------------------------------------------------------------------------- #

class SystemSshTransport:
    kind = "system"

    def __init__(self, address: RemoteAddress, settings: Any, known_hosts: list[Path], key_file: Path | None,
                 program: str = "ssh"):
        self.address = address
        self.settings = settings
        self.known_hosts = known_hosts
        self.key_file = key_file
        self.program = program
        self.control = control_folder()
        self.last_used = time.monotonic()
        self.opened = False
        self.busy = 0                             # commands running now: never closed while > 0

    def options(self) -> list[str]:
        files = " ".join(f'"{path}"' for path in self.known_hosts[:2])
        timeout = int(getattr(self.settings, "connect_timeout_s", 15) or 15)
        words = ["-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={files}",
                 "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "ClearAllForwardings=yes",
                 "-o", "PermitLocalCommand=no", "-o", f"ConnectTimeout={timeout}", "-o", "ServerAliveInterval=30"]
        if self.control is not None:
            persist = int(getattr(self.settings, "control_persist_s", 600) or 600)
            words += ["-o", "ControlMaster=auto", "-o", f"ControlPath={self.control}/%C",
                      "-o", f"ControlPersist={persist}"]
        else:
            words += ["-o", "ControlMaster=no", "-o", "ControlPath=none"]
        if self.key_file is not None:
            words += ["-o", f'IdentityFile="{self.key_file}"', "-o", "IdentitiesOnly=yes"]
        if self.address.port:
            words += ["-p", str(self.address.port)]
        return words

    def command(self, script: str) -> list[str]:
        return [self.program, *self.options(), "--", self.address.target, "sh -c " + shlex.quote(script)]

    async def _exec(self, argv: list[str], stdin: bytes | None, timeout: float, cap: int) -> RemoteResult:
        try:
            process = await spawn.start(                # every remote command: ssh started off the loop (PERF1)
                *argv, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        except OSError as exc:
            raise RemoteTransportError(f"the ssh client cannot start: {exc}", "missing") from None

        async def feed() -> None:
            if stdin is not None and process.stdin is not None:
                process.stdin.write(stdin)
                await process.stdin.drain()
                process.stdin.close()

        try:
            _, (out, out_cut), (err, err_cut) = await asyncio.wait_for(asyncio.gather(
                feed(), bounded_read(process.stdout, cap), bounded_read(process.stderr, cap)), timeout)
            status = await process.wait()
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise RemoteTransportError(f"the remote command did not finish within {timeout:.0f} s (stopped)",
                                       "timeout") from None
        return RemoteResult(status, out, err, out_cut or err_cut)

    async def run(self, script: str, stdin: bytes | None = None, timeout: float = 60, cap: int = 200_000) -> RemoteResult:
        self.last_used = time.monotonic()
        self.busy += 1
        try:
            result = await self._exec(self.command(script), stdin, timeout, cap)
        finally:
            self.busy -= 1
            self.last_used = time.monotonic()
        if result.exit_status == SSH_FAILURE:
            failure = _login_failure(result.stderr.decode("utf-8", errors="replace"))
            if failure is not None:
                raise failure
        self.opened = True
        return result

    async def resolve(self) -> tuple[str, int]:
        """The real host name and port of the address (`ssh -G` applies ~/.ssh/config: HostName, Port)."""
        result = await self._exec([self.program, "-G", *self.options(), "--", self.address.target], None, 15, 100_000)
        values = dict(line.split(" ", 1) for line in result.text().splitlines() if " " in line)
        port = values.get("port", "")
        return values.get("hostname", self.address.host), int(port) if port.isdigit() else (self.address.port or 22)

    async def scan_keys(self, host: str, port: int) -> list[HostKey]:
        program = shutil.which("ssh-keyscan")
        if not program:
            raise RemoteTransportError("ssh-keyscan is not installed: the host key cannot be shown", "missing")
        timeout = int(getattr(self.settings, "connect_timeout_s", 15) or 15)
        result = await self._exec([program, "-T", str(timeout), "-p", str(port), "--", host], None, timeout + 5,
                                  100_000)
        return parse_scan(result.text())

    async def close(self) -> None:
        if self.control is not None and self.opened:
            try:
                await self._exec([self.program, *self.options(), "-O", "exit", "--", self.address.target], None, 10,
                                 10_000)
            except RemoteTransportError:
                pass
        self.opened = False


# --------------------------------------------------------------------------- #
# asyncssh (optional)
# --------------------------------------------------------------------------- #

class AsyncsshTransport:
    kind = "asyncssh"

    def __init__(self, address: RemoteAddress, settings: Any, known_hosts: list[Path], key_file: Path | None):
        self.address = address
        self.settings = settings
        self.known_hosts = known_hosts
        self.key_file = key_file
        self.connection: Any = None
        self.last_used = time.monotonic()
        self.busy = 0

    @property
    def opened(self) -> bool:
        return self.connection is not None

    async def _connection(self) -> Any:
        import asyncssh

        if self.connection is None:
            files = [str(path) for path in self.known_hosts if path.is_file()]
            options: dict[str, Any] = {
                "known_hosts": files or asyncssh.import_known_hosts(""), "agent_forwarding": False,
                "connect_timeout": int(getattr(self.settings, "connect_timeout_s", 15) or 15),
                "agent_path": os.environ.get("SSH_AUTH_SOCK") or None}
            if self.address.user:
                options["username"] = self.address.user
            if self.key_file is not None:
                options["client_keys"] = [str(self.key_file)]
            try:
                self.connection = await asyncssh.connect(self.address.host, self.address.port or (), **options)
            except asyncssh.HostKeyNotVerifiable:
                raise RemoteTransportError("SSH refused: the server's host key is not known or changed", "host_key") from None
            except (asyncssh.Error, OSError) as exc:
                raise RemoteTransportError(f"SSH connection failed: {exc}", "connect") from None
        return self.connection

    async def run(self, script: str, stdin: bytes | None = None, timeout: float = 60, cap: int = 200_000) -> RemoteResult:
        import asyncssh

        self.last_used = time.monotonic()
        connection = await self._connection()
        self.busy += 1
        try:
            done = await connection.run("sh -c " + shlex.quote(script), input=stdin, encoding=None, timeout=timeout,
                                        check=False)
        except asyncssh.TimeoutError:
            raise RemoteTransportError(f"the remote command did not finish within {timeout:.0f} s (stopped)",
                                       "timeout") from None
        except (asyncssh.Error, OSError) as exc:
            self.connection = None
            raise RemoteTransportError(f"SSH connection failed: {exc}", "connect") from None
        finally:
            self.busy -= 1
        out, err = bytes(done.stdout or b""), bytes(done.stderr or b"")
        return RemoteResult(done.exit_status if done.exit_status is not None else SSH_FAILURE, out[:cap], err[:cap],
                            len(out) > cap or len(err) > cap)

    async def resolve(self) -> tuple[str, int]:
        return self.address.host, self.address.port or 22

    async def scan_keys(self, host: str, port: int) -> list[HostKey]:
        import asyncssh

        try:
            key = await asyncssh.get_server_host_key(host, port)
        except (asyncssh.Error, OSError) as exc:
            raise RemoteTransportError(f"SSH connection failed: {exc}", "connect") from None
        return parse_scan(f"{host} {key.export_public_key('openssh').decode('ascii')}") if key else []

    async def close(self) -> None:
        if self.connection is not None:
            self.connection.close()
            self.connection = None


# --------------------------------------------------------------------------- #
# The kept connections
# --------------------------------------------------------------------------- #

def make_transport(address: RemoteAddress, settings: Any, known_hosts: list[Path], secrets_dir: Path) -> Any:
    """The transport remote_workspace.transport asks for (auto: the ssh client, else asyncssh); never installed."""
    wanted = str(getattr(settings, "transport", "auto") or "auto")
    key_file = secret_key_file(secrets_dir, address.host)
    program = shutil.which("ssh")
    if wanted in ("auto", "system") and program:
        return SystemSshTransport(address, settings, known_hosts, key_file, program)
    if wanted in ("auto", "asyncssh"):
        try:
            import asyncssh  # noqa: F401
        except ImportError:
            pass
        else:
            return AsyncsshTransport(address, settings, known_hosts, key_file)
    raise RemoteTransportError("no SSH client: install OpenSSH (the `ssh` command) or the asyncssh package",
                               "missing")


class TransportPool:
    """One transport per user@host:port, shared by the chats bound to it (closed when idle: engine/app/release.py)."""

    def __init__(self) -> None:
        self._open: dict[tuple[str, int], Any] = {}
        self.factory: Callable[..., Any] = make_transport          # tests put a fake transport here

    def get(self, address: RemoteAddress, settings: Any, known_hosts: list[Path], secrets_dir: Path) -> Any:
        key = (address.target, address.port)
        if key not in self._open:
            self._open[key] = self.factory(address, settings, known_hosts, secrets_dir)
        return self._open[key]

    def count(self) -> int:
        return sum(1 for transport in self._open.values() if getattr(transport, "opened", False))

    async def close_idle(self, idle_s: float = 0) -> None:
        now = time.monotonic()
        for key, transport in list(self._open.items()):
            if not getattr(transport, "busy", 0) and now - getattr(transport, "last_used", now) >= idle_s:
                await transport.close()
                self._open.pop(key, None)


_POOL = TransportPool()


def pool() -> TransportPool:
    return _POOL
