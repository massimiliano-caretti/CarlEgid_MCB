"""I219-15: a legacy MCP server's era remembered, so it no longer waits the ~10 s probe at every connection."""

from __future__ import annotations

import asyncio

import pytest

from engine.integrations import mcp_client_era as era


class Legacy:
    """A handshake-only server: the probe would time out; initialize answers."""

    def __init__(self):
        self.calls = []
        self.protocol_version = "2025-06-18"

    async def initialize(self):
        self.calls.append("initialize")


@pytest.fixture()
def eras(tmp_path, monkeypatch):
    monkeypatch.setattr(era, "_eras_file", lambda: tmp_path / "mcp" / "eras.json")
    return tmp_path


def test_a_remembered_legacy_server_skips_the_probe(eras, monkeypatch):
    probed = []

    async def negotiate_auto(session):
        probed.append(1)
        await session.initialize()

    import mcp.client._probe as probe_module
    monkeypatch.setattr(probe_module, "negotiate_auto", negotiate_auto)
    first = Legacy()
    asyncio.run(era.handshake(first, True, "old|npx old-server"))
    assert probed == [1] and era.remembered("old|npx old-server") == era.LEGACY
    second = Legacy()
    asyncio.run(era.handshake(second, True, "old|npx old-server"))
    assert probed == [1] and second.calls == ["initialize"]                  # no probe the second time


def test_a_failed_connection_forgets_the_era(eras):
    era.remember("s|u", era.LEGACY)

    class Broken(Legacy):
        async def initialize(self):
            raise ConnectionError("down")

    with pytest.raises(ConnectionError):
        asyncio.run(era.handshake(Broken(), True, "s|u"))
    assert era.remembered("s|u") == ""
