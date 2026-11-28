"""
The SSH / SFTP connector (CN-3) through asyncssh (https://asyncssh.readthedocs.io/), imported only when called.

    settings  integrations.connectors.services.ssh:
                url: ssh://server.lan:22        (or server.lan / server.lan:2222)
                account: max                    (the SSH user)
                options:
                  known_hosts: ~/.ssh/known_hosts   (the default; the host key is ALWAYS checked)
                  commands: [uptime, df, systemctl] (the commands the model may run; default none)
                  agent: true                       (sign in with a key held by the owner's ssh-agent)
                  agent_key: SHA256:...             (with agent: only this key of the agent, by fingerprint)
    secret    CARLEGID_CONNECTOR_SSH or data/secrets/connector_ssh: the password, or an unencrypted private key
              (OpenSSH / PEM text) dedicated to CarlEgid; none with `agent: true`

A key protected by a passphrase is used through ssh-agent only (owner's choice 2026-10-29): the owner unlocks it
with `ssh-add` in their session, CarlEgid (started from that session, so SSH_AUTH_SOCK names the agent) asks the agent
to sign the login and never sees the key nor its passphrase. The agent is not forwarded to the server.

Rules:
  - host key checking is ON: the server's key must be in the known_hosts file. An unknown (or changed) host is
    refused, and the answer shows the key's SHA256 fingerprint and the known_hosts line, so the owner can compare
    it with the server's own (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`) and add it. A missing file counts
    as empty: every host is refused. Neither ~/.ssh/config nor the default keys of ~/.ssh are used, and the agent
    only with `agent: true`: the address, the account and the secret (or the agent's key) in CarlEgid's settings;
  - reads: list a folder, stat a path, read a file (at most 2 MB: text, or base64 when binary) over SFTP;
  - commands: only a name of options.commands (exact match), its arguments each quoted for the remote shell
    (shlex.quote: no interpolation, no ; | && $()), stdout / stderr read up to COMMAND_OUTPUT bytes each;
  - writes (upload, mkdir, remove) only with `writes: true`, each confirmed in a dialog (tool.py); an upload never
    replaces a file unless asked (`overwrite`), remove deletes one file or one EMPTY folder;
  - one connection per call, closed after it, within the connector's timeout_s (the connection and the call).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import re
import shlex
import stat as stat_module
from pathlib import Path
from typing import Any

from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.drivers import load
from engine.integrations.connectors.remote import (
    MAX_FILE_BYTES, check_address, content_of, endpoint, remote_path, scrub, upload_bytes,
)
from engine.integrations.connectors.spec import ConnectorError, ConnectorSpec, Operation

DEFAULT_KNOWN_HOSTS = "~/.ssh/known_hosts"
COMMAND_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.+-]*$")
COMMAND_OUTPUT = 200_000
MAX_ENTRIES = 1000


def allowed_commands(config: ServiceConfig) -> list[str]:
    """The owner's allow-list (options.commands): plain command names only, anything else ignored."""
    value = config.options.get("commands") or []
    if isinstance(value, str):
        value = value.split(",")
    return [item.strip() for item in value if isinstance(item, str) and COMMAND_NAME.match(item.strip())]


def known_hosts_path(config: ServiceConfig) -> Path:
    return Path(str(config.options.get("known_hosts") or DEFAULT_KNOWN_HOSTS)).expanduser()


def uses_agent(config: ServiceConfig) -> bool:
    return config.options.get("agent") in (True, "true", "yes", "on", 1)


def fingerprint(public_blob: bytes) -> str:
    """OpenSSH's SHA256 fingerprint of a public key in wire format (what `ssh-add -l` prints)."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(public_blob).digest()).decode().rstrip("=")


def agent_socket() -> str:
    """The owner's ssh-agent (SSH_AUTH_SOCK of the session CarlEgid was started from), "" when there is none."""
    path = os.environ.get("SSH_AUTH_SOCK", "").strip()
    return path if path and Path(path).exists() else ""


def command_line(command: str, arguments: Any, allowed: list[str]) -> str:
    """The remote command line: an allowed name and its quoted arguments; ConnectorError otherwise."""
    if command not in allowed:
        listed = ", ".join(allowed) if allowed else "none (options.commands is empty)"
        raise ConnectorError(f"SSH: {command[:60]!r} is not an allowed command; allowed: {listed}",
                             kind="invalid_input")
    if arguments in (None, ""):
        arguments = []
    if not isinstance(arguments, list) or len(arguments) > 100:
        raise ConnectorError("SSH: args must be a list (at most 100)", kind="invalid_input")
    words = [str(item) for item in arguments]
    if any("\x00" in word or len(word) > 4000 for word in words):
        raise ConnectorError("SSH: an argument holds a NUL character or is too long", kind="invalid_input")
    return " ".join(shlex.quote(word) for word in [command, *words])


def kind_of(mode: int | None) -> str:
    if mode is None:
        return "unknown"
    if stat_module.S_ISDIR(mode):
        return "dir"
    if stat_module.S_ISLNK(mode):
        return "link"
    return "file" if stat_module.S_ISREG(mode) else "other"


def attributes(attrs: Any) -> dict[str, Any]:
    mode = getattr(attrs, "permissions", None)
    return {"type": kind_of(mode), "size": getattr(attrs, "size", None), "mtime": getattr(attrs, "mtime", None),
            "permissions": oct(stat_module.S_IMODE(mode)) if mode is not None else None,
            "uid": getattr(attrs, "uid", None), "gid": getattr(attrs, "gid", None)}


async def bounded(stream: Any, cap: int) -> tuple[bytes, bool]:
    """Up to `cap` bytes of a process stream, and whether there was more."""
    data = b""
    while len(data) <= cap:
        chunk = await stream.read(65536)
        if not chunk:
            return data, False
        data += chunk if isinstance(chunk, bytes) else str(chunk).encode("utf-8")
    return data[:cap], True


class SshRunner:
    def __init__(self, spec: ConnectorSpec, config: ServiceConfig, credential: Credential):
        self.spec = spec
        self.config = config
        self.credential = credential

    async def call(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        asyncssh = load("asyncssh")
        secret = self.credential.raw()
        try:
            return await asyncio.wait_for(self._call(asyncssh, operation.name, arguments, secret),
                                          self.config.timeout_s)
        except asyncio.TimeoutError:
            raise ConnectorError(f"SSH: no answer within {self.config.timeout_s:.0f} s") from None
        except ConnectorError:
            raise
        except (asyncssh.Error, OSError) as exc:          # SFTPError, PermissionDenied, a refused connection...
            text = getattr(exc, "reason", "") or str(exc)
            raise ConnectorError(f"SSH {operation.name}: {type(exc).__name__}: {scrub(text, secret)[:300]}") from None

    # ------------------------------------------------------------------ connection

    def _host_entry(self, host: str, port: int) -> str:
        return host if port == 22 else f"[{host}]:{port}"

    async def _connect(self, asyncssh: Any, secret: str) -> Any:
        _, host, port = endpoint(self.config.url, "SSH", ("ssh", "sftp"), 22)
        if not self.config.account:
            raise ConnectorError("SSH: no account (the SSH user) configured", kind="invalid_input")
        agent = uses_agent(self.config)
        if not secret and not agent:
            raise ConnectorError(f"SSH: no credential: set {self.config.env_var} or data/secrets/connector_ssh "
                                 "(the password or a private key), or options.agent: true (ssh-agent)",
                                 kind="refused")
        await check_address(host, port, "SSH")
        path = known_hosts_path(self.config)
        known = str(path) if path.is_file() else asyncssh.import_known_hosts("")
        options: dict[str, Any] = {"username": self.config.account, "known_hosts": known, "config": None,
                                   "agent_path": None, "connect_timeout": self.config.timeout_s,
                                   "login_timeout": self.config.timeout_s}
        if agent:
            return await self._through_agent(asyncssh, host, port, path, options, secret)
        if secret.lstrip().startswith("-----BEGIN"):
            try:
                key = asyncssh.import_private_key(secret.strip() + "\n")
            except (asyncssh.KeyImportError, ValueError):
                raise ConnectorError("SSH: the private key in the secret cannot be read (a key with a passphrase "
                                     "goes through ssh-agent: `ssh-add` it and set options.agent: true)",
                                     kind="refused") from None
            options.update(client_keys=[key], password=None)
        else:
            options.update(client_keys=[], password=secret)
        return await self._open(asyncssh, host, port, path, options)

    async def _open(self, asyncssh: Any, host: str, port: int, path: Path, options: dict[str, Any]) -> Any:
        try:
            return await asyncssh.connect(host, port, **options)
        except asyncssh.HostKeyNotVerifiable:
            raise await self._unknown_host(asyncssh, host, port, path) from None

    async def _through_agent(self, asyncssh: Any, host: str, port: int, path: Path, options: dict[str, Any],
                             secret: str) -> Any:
        """The login signed by the owner's ssh-agent: its keys (or only options.agent_key), never forwarded."""
        socket = agent_socket()
        if not socket:
            raise ConnectorError("SSH: options.agent is on but no ssh-agent is reachable (SSH_AUTH_SOCK): start "
                                 "CarlEgid from a session where `ssh-add -l` lists the key", kind="refused")
        wanted = str(self.config.options.get("agent_key") or "").strip()
        async with asyncssh.connect_agent(socket) as agent:
            keys = await agent.get_keys()
            if wanted:
                keys = [key for key in keys if fingerprint(key.public_data) == wanted]
            if not keys:
                raise ConnectorError("SSH: the ssh-agent holds " + (f"no key {wanted}" if wanted else "no key")
                                     + " (`ssh-add` it, `ssh-add -l` lists them)", kind="refused")
            options.update(client_keys=keys, password=secret or None)
            return await self._open(asyncssh, host, port, path, options)

    async def _unknown_host(self, asyncssh: Any, host: str, port: int, path: Path) -> ConnectorError:
        """The refusal of a host not in known_hosts, with its key's fingerprint for the owner."""
        try:
            key = await asyncssh.get_server_host_key(host, port, config=None)
        except (asyncssh.Error, OSError):
            key = None
        where = f"{path}" + ("" if path.is_file() else " (the file does not exist yet)")
        if key is None:
            return ConnectorError(f"SSH: the host key of {host}:{port} is not in {where}; its key could not be read",
                                  kind="refused")
        line = f"{self._host_entry(host, port)} {key.export_public_key('openssh').decode('ascii').strip()}"
        return ConnectorError(
            f"SSH: refused: the host key of {host}:{port} is not in {where} (unknown host, or its key changed). "
            f"Fingerprint {key.get_fingerprint('sha256')}. If it matches the server's own key, the owner adds this "
            f"line to that file: {line}", kind="refused")

    # ------------------------------------------------------------------ operations

    async def _call(self, asyncssh: Any, name: str, arguments: dict[str, Any], secret: str) -> Any:
        if name == "run":            # checked before connecting: a refused command opens nothing
            line = command_line(str(arguments.get("command") or "").strip(), arguments.get("args"),
                                allowed_commands(self.config))
        connection = await self._connect(asyncssh, secret)
        async with connection:
            if name == "run":
                return await self._run(connection, line)
            async with connection.start_sftp_client() as sftp:
                return await self._sftp(asyncssh, sftp, name, arguments)

    async def _run(self, connection: Any, line: str) -> dict[str, Any]:
        process = await connection.create_process(line, encoding=None)
        try:
            (out, out_cut), (err, err_cut) = await asyncio.gather(bounded(process.stdout, COMMAND_OUTPUT),
                                                                  bounded(process.stderr, COMMAND_OUTPUT))
            if out_cut or err_cut:
                process.close()
            await process.wait_closed()
        finally:
            process.close()
        return {"command": line, "exit_status": process.exit_status,
                "stdout": out.decode("utf-8", errors="replace"), "stderr": err.decode("utf-8", errors="replace"),
                "truncated": out_cut or err_cut}

    async def _sftp(self, asyncssh: Any, sftp: Any, name: str, arguments: dict[str, Any]) -> Any:
        path = remote_path(arguments.get("path"), default="." if name == "list" else "")
        if name == "list":
            limit = min(max(int(arguments.get("limit") or 200), 1), MAX_ENTRIES)
            names = [item for item in await sftp.readdir(path) if item.filename not in (".", "..")]
            names.sort(key=lambda item: str(item.filename))
            entries = [{"name": str(item.filename), **attributes(item.attrs)} for item in names[:limit]]
            return {"path": path, "entries": entries, "truncated": len(names) > limit}
        if name == "stat":
            return {"path": path, **attributes(await sftp.stat(path))}
        if name == "read":
            info = await sftp.stat(path)
            if kind_of(info.permissions) == "dir":
                raise ConnectorError(f"SSH: {path} is a folder (list it instead)", kind="invalid_input")
            cap = min(max(int(arguments.get("max_bytes") or MAX_FILE_BYTES), 1), MAX_FILE_BYTES)
            async with sftp.open(path, "rb") as handle:
                raw = await handle.read(cap)
            return {"path": path, **content_of(raw, cap, size=max(info.size or 0, len(raw)))}
        if name == "upload":
            data = upload_bytes(arguments, "SSH")
            if not arguments.get("overwrite") and await sftp.exists(path):
                raise ConnectorError(f"SSH: {path} exists (overwrite: true replaces it)", kind="invalid_input")
            async with sftp.open(path, "wb") as handle:
                await handle.write(data)
            return {"ok": True, "path": path, "bytes": len(data)}
        if name == "mkdir":
            await sftp.mkdir(path)
            return {"ok": True, "path": path}
        if name == "remove":
            info = await sftp.lstat(path)
            if kind_of(info.permissions) == "dir":
                await sftp.rmdir(path)                    # an empty folder only: the server refuses the others
            else:
                await sftp.remove(path)
            return {"ok": True, "path": path, "removed": kind_of(info.permissions)}
        raise ConnectorError(f"SSH: unknown operation {name}", kind="invalid_input")
