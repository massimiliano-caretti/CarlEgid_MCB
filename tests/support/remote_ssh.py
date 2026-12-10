"""
A FAKE ssh transport for the remote workspace tests (no network, no ssh): every script the workspace sends runs in a
local `sh`, so the real guard scripts (containment, links, markers) are exercised on a temporary "remote" folder.
"""

from __future__ import annotations

import asyncio
import base64

from engine.coding.remote.host_keys import HostKey
from engine.coding.remote.transport import RemoteResult, RemoteTransportError

SERVER_KEY = HostKey("ssh-ed25519", base64.b64encode(b"the server's own key").decode())
OTHER_KEY = HostKey("ssh-ed25519", base64.b64encode(b"somebody else's key").decode())


class LocalShellTransport:
    """The transport interface of engine/coding/remote/transport.py over a local sh."""

    kind = "fake"

    def __init__(self, address, keys=None, host_key_failure: str = ""):
        self.address = address
        self.keys = [SERVER_KEY] if keys is None else keys
        self.host_key_failure = host_key_failure
        self.scripts: list[str] = []
        self.opened = False
        self.busy = 0
        self.last_used = 0.0
        self.closed = 0

    async def run(self, script, stdin=None, timeout=60, cap=200_000):
        if self.host_key_failure:
            raise RemoteTransportError(self.host_key_failure, "host_key")
        self.scripts.append(script)
        self.opened = True
        process = await asyncio.create_subprocess_exec("sh", "-c", script, stdin=asyncio.subprocess.PIPE,
                                                       stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(process.communicate(stdin), timeout)
        return RemoteResult(process.returncode, out[:cap], err[:cap], len(out) > cap)

    async def resolve(self):
        return self.address.host, self.address.port or 22

    async def scan_keys(self, host, port):
        return list(self.keys)

    async def close(self):
        self.closed += 1
        self.opened = False


def install(monkeypatch, settings, tmp_path, hosts=("max@build", "max@other"), keys=None, tools=None):
    """Remote workspaces on with the fake transport; returns the dict of the transports made (by host). The remote
    host's sandbox programs are `tools` (an isolation.HostTools; default: none found), never this computer's."""
    from engine.coding.remote import binding, isolation, transport

    made: dict[str, LocalShellTransport] = {}

    def factory(address, *_):
        made[address.host] = made.get(address.host) or LocalShellTransport(address, keys)
        return made[address.host]

    pool = transport.TransportPool()
    pool.factory = factory
    monkeypatch.setattr(transport, "_POOL", pool)
    monkeypatch.setattr(binding, "_WORKSPACES", {})
    monkeypatch.setattr(isolation, "_CACHE", isolation._Cache())
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "remote_cache"))     # the background processes' folder
    found = tools if tools is not None else isolation.HostTools(checked_at=1.0)

    async def host_tools(transport, address, agent, refresh=False):
        isolation._CACHE.tools[(*isolation._key(address), isolation.image_of(agent))] = found     # as a real probe
        return found

    monkeypatch.setattr(isolation, "host_tools", host_tools)
    settings.remote_workspace.hosts = list(hosts)
    known = tmp_path / "user_known_hosts"
    known.write_text("", encoding="utf-8")
    settings.remote_workspace.known_hosts = str(known)
    monkeypatch.setattr(transport, "GLOBAL_KNOWN_HOSTS", tmp_path / "no_global_known_hosts")
    return made


def trust(settings, host: str = "build", key: HostKey = SERVER_KEY) -> None:
    """The owner's ~/.ssh/known_hosts already lists the host."""
    with open(settings.remote_workspace.known_hosts, "a", encoding="utf-8") as handle:
        handle.write(f"{host} {key.key_type} {key.blob}\n")
