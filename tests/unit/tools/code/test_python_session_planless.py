"""A Python session started without a sandbox plan has the network off (a known limitation until 2026-11-14: on)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

from engine.tools.code import python_session


def test_a_kernel_started_without_a_plan_never_gets_the_network(tmp_path, monkeypatch):
    seen = {}

    def prefix(mode, workspace, *args, network=None, **kwargs):
        seen["network"] = network
        return []

    async def spawn(*argv, **kwargs):
        return SimpleNamespace(returncode=None)

    monkeypatch.setattr(python_session, "sandbox_prefix", prefix)
    monkeypatch.setattr(python_session.spawn, "start", spawn)          # the kernel starts off the loop (PERF1)
    kernel = asyncio.run(python_session.KernelManager()._start("chat", Path(sys.executable), tmp_path, "workspace"))
    assert seen["network"] is False and kernel.plan is None
