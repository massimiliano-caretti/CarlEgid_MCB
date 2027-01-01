"""
Runs, checkpoints and the worktree of a chat (benchmarks, docs/SDK_PLAN.md phase 1): thin calls of the typed engine
routes, run in a worker thread so they can be awaited next to a session.

    await runs(transport, chat)                         GET  /api/runs/{chat}                 the chat's runs
    await run(transport, chat, run_id)                  GET  /api/runs/{chat}/run/{run}       one run's record
    await checkpoints(transport, chat)                  GET  /api/conversations/{chat}/checkpoints
    await restore_checkpoint(transport, chat, ident)    POST /api/conversations/{chat}/checkpoints/{id}/restore
    await worktree(transport, chat)                     GET  /api/conversations/{chat}/worktree
"""

from __future__ import annotations

import asyncio
import urllib.parse
from typing import Any

__all__ = ["checkpoints", "restore_checkpoint", "run", "runs", "worktree"]    # the public API


def _q(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


async def _call(transport: Any, method: str, path: str, body: Any = None) -> Any:
    return await asyncio.to_thread(transport.request, method, path, body)


async def runs(transport: Any, conversation_id: str) -> dict:
    return await _call(transport, "GET", f"/api/runs/{_q(conversation_id)}")


async def run(transport: Any, conversation_id: str, run_id: str) -> dict:
    return await _call(transport, "GET", f"/api/runs/{_q(conversation_id)}/run/{_q(run_id)}")


async def checkpoints(transport: Any, conversation_id: str) -> list:
    return await _call(transport, "GET", f"/api/conversations/{_q(conversation_id)}/checkpoints") or []


async def restore_checkpoint(transport: Any, conversation_id: str, checkpoint_id: str) -> dict:
    return await _call(transport, "POST",
                       f"/api/conversations/{_q(conversation_id)}/checkpoints/{_q(checkpoint_id)}/restore", {})


async def worktree(transport: Any, conversation_id: str) -> dict:
    return await _call(transport, "GET", f"/api/conversations/{_q(conversation_id)}/worktree")
