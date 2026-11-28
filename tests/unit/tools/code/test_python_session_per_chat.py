"""
The persistent Python session belongs to ONE chat (F078): its variables stay for that chat's next call, never reach
another chat, and an idle session is closed (its variables lost), while a busy or recent one stays. A real kernel
(engine/sandbox/helpers/python_kernel.py) under the "off" profile: no isolation needed to test the bookkeeping.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from engine.tools.code.python_session import KernelManager


def _run(manager, chat, code, tmp_path):
    return manager.execute(chat, code, Path(sys.executable), tmp_path, timeout_s=60, sandbox_mode="off")


def test_variables_stay_in_their_chat_and_an_idle_session_is_closed(tmp_path):
    async def scenario():
        manager = KernelManager()
        try:
            first = await _run(manager, "chat-a", "answer = 41 + 1", tmp_path)
            kept = await _run(manager, "chat-a", "answer", tmp_path)
            other = await _run(manager, "chat-b", "answer", tmp_path)
            await manager.close_idle()                                       # both used just now: both stay
            still = await _run(manager, "chat-a", "answer", tmp_path)
            manager._kernels["chat-a"].last_used -= 3600                    # an hour without a call
            await manager.close_idle(idle_s=1800)
            closed = "chat-a" not in manager._kernels and "chat-b" in manager._kernels
            gone = await _run(manager, "chat-a", "answer", tmp_path)        # a new kernel: the variable is lost
            return first, kept, other, still, closed, gone
        finally:
            await manager.shutdown()

    first, kept, other, still, closed, gone = asyncio.run(scenario())
    assert first["ok"] and kept["ok"] and kept["result"] == "42" and still["result"] == "42"
    assert not other["ok"] and "NameError" in (other["error"] or "")
    assert closed
    assert not gone["ok"] and "NameError" in (gone["error"] or "")
