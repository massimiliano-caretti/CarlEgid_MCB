"""Review r6: language server client lifecycle (cancelled start, diagnostic waiters)."""

from __future__ import annotations

import asyncio
import sys
import time

from engine.coding.lsp.client import LspClient
from engine.coding.lsp.servers import ServerSpec


def _client(tmp_path, argv=None) -> LspClient:
    spec = ServerSpec("fake", "python", ["fake"])
    return LspClient(spec, argv or [sys.executable, "-c", "import time; time.sleep(60)"], tmp_path,
                     start_timeout_s=30, idle_shutdown_s=0)


def test_cancelled_start_does_not_leave_the_server_running(tmp_path):
    async def scenario():
        client = _client(tmp_path)
        task = asyncio.ensure_future(client.start())
        for _ in range(100):                                  # the server process exists, initialize is pending
            await asyncio.sleep(0.02)
            if client.process is not None:
                break
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        process = client.process
        deadline = time.monotonic() + 5
        while process.returncode is None and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        alive = process.returncode is None
        if alive:
            process.kill()
            await process.wait()
        return alive

    assert asyncio.run(scenario()) is False


def test_timed_out_diagnostic_waits_do_not_pile_up(tmp_path):
    async def scenario():
        client = _client(tmp_path)
        uri = "file:///x.py"
        for _ in range(3):
            assert await client._fresh_published(uri, 0.01) is None
        return client._diag_waiters

    assert asyncio.run(scenario()) == {}
