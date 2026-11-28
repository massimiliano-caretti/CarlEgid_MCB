"""
The Model Arena page (UNS-6, interface/js/components/model_arena_page.js; docs/MODEL_ARENA.md), owner only: one prompt
to two local models side by side, measured and voted. Not the coding Arena (/api/arena, engine/coding/strategies).
The arena's modules (engine/llm/model_arena) are imported at the first call, never at the engine's start.

  GET   /api/model-arena/catalog               the local chat models, the defaults and limits, the wins, a run going
  POST  /api/model-arena/run       {prompt, model_a, model_b, system, temperature, max_tokens, think, blind}
                                               Server-Sent Events (engine/llm/model_arena/duel.py); refused before
                                               anything loads while a chat turn runs (409, the chat-active check of
                                               /api/chat-active/all), while a training run holds the GPU (409), while
                                               another arena run is going (409), for an unknown model (400), with
                                               Ollama off (503)
  POST  /api/model-arena/runs/{run_id}/vote  {choice: a | b | tie}   the names and numbers of both, the new wins
  GET   /api/model-arena/wins                  the win table per model pair and per model
  GET   /api/model-arena/ratings?blind_only=   the leaderboard: Bradley-Terry ratings (Elo scale, 95% interval), or the
                                               votes still needed; blind_only true / false, or left out: the blind
                                               votes when there are enough of them, otherwise all (ratings.py)
"""

from __future__ import annotations

import asyncio
import importlib

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from engine.agents.chat.runner import ChatRunner
from engine.api.contracts import typed
from engine.api.contracts.model_arena import ArenaCatalog, ArenaRatings, ArenaVote, ArenaWins
from engine.api.dependencies import get_chat_runner, get_services, require_owner
from engine.core.service_views import ModelAccess, SettingsView
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/model-arena", tags=["model-arena"], dependencies=[Depends(require_owner)])


class ArenaRunBody(BaseModel):
    prompt: str = ""
    model_a: str = ""
    model_b: str = ""
    system: str = ""
    temperature: float | None = None              # None: the arena's default (engine/llm/model_arena/request.py)
    max_tokens: int | None = None
    think: bool = False
    blind: bool = False


class ArenaVoteBody(BaseModel):
    choice: str


def _arena(name: str):
    """engine.llm.model_arena.<name>, imported at the first call."""
    return importlib.import_module(f"engine.llm.model_arena.{name}")


def _store(services: SettingsView):
    votes = _arena("votes")
    return votes.ArenaVotes(votes.votes_path(services.settings))


def _refused(refusal) -> HTTPException:
    return HTTPException(status_code=refusal.status, detail=refusal.text)


@router.get("/catalog", **typed(ArenaCatalog))
async def catalog(services: ModelAccess = Depends(get_services)):
    duel, asks, session = _arena("duel"), _arena("request"), _arena("session")
    models = [{"name": m.name, "size_mb": int((m.size_bytes or 0) / (1024 * 1024)), "parameter_size": m.parameter_size,
               "quantization": m.quantization, "family": m.family, "thinking": m.has_thinking}
              for m in duel.arena_models(await services.models.list_models())]
    wins = await asyncio.to_thread(_store(services).wins)
    return {"models": sorted(models, key=lambda m: m["name"]), "defaults": asks.defaults(), "wins": wins,
            "running": session.running()}


@router.post("/run")
async def run(body: ArenaRunBody, access: Access = Depends(require_owner), services: ModelAccess = Depends(get_services),
              runner: ChatRunner = Depends(get_chat_runner)):
    duel, asks, session = _arena("duel"), _arena("request"), _arena("session")
    from engine.llm.residency.gpu_memory import query_gpu_memory

    def chat_running() -> bool:                    # every user's chat with a turn in progress (/api/chat-active/all)
        return bool(runner.active_conversations())

    try:
        session.refuse_when_running()
        asked = asks.from_fields(body.model_dump()).drawn()
        infos = await duel.check(services, asked, chat_running())
        events = session.start(services, asked, infos, chat_running, user_id=access.user_id, store=_store(services),
                               gpu_probe=query_gpu_memory)
    except asks.Refused as refusal:
        raise _refused(refusal) from None
    return StreamingResponse(events, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/runs/{run_id}/vote", **typed(ArenaVote))
async def vote(run_id: str, body: ArenaVoteBody, services: SettingsView = Depends(get_services)):
    from engine.core.i18n import msg

    store = _store(services)
    if body.choice not in _arena("votes").CHOICES:
        raise HTTPException(status_code=400, detail=msg("Vote a, b or tie"))
    recorded = await asyncio.to_thread(store.vote, run_id, body.choice)
    if recorded is None:
        raise HTTPException(status_code=404, detail=msg("No finished Model Arena run {run_id}", run_id=run_id))
    return {**recorded, "wins": await asyncio.to_thread(store.wins)}


@router.get("/wins", **typed(ArenaWins))
async def wins(services: SettingsView = Depends(get_services)):
    return await asyncio.to_thread(_store(services).wins)


@router.get("/ratings", **typed(ArenaRatings))
async def ratings(blind_only: bool | None = Query(None), services: SettingsView = Depends(get_services)):
    return await asyncio.to_thread(_arena("ratings").cached, _store(services), blind_only)
