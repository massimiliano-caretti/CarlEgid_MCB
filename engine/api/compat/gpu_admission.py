"""
How the /v1 endpoints beyond chat take the machine (UNS-21): the same GPU coordinator, residency policy and per-user
limits as the rest of CarlEgid, never a lane of their own.

  caller_access(request)       the request's Access for the network limits (engine/api/network_limits.py): the
                               per-user key's account, else this computer (owner) or a network client (limited)
  admit_llm(services, model)   before a forwarded language-model request: while a person's chat turn runs and the
                               model would not fit beside the loaded one (residency.fits_alongside), it waits for the
                               turn to end instead of evicting the chat's model (a 503 is still possible here, before
                               any stream starts); the request itself then runs in shared GPU use
                               (services.ollama.gpu.shared(): behind a queued image generation, like every model call)
  before_generation(services)  an image generation unloads the language models: it first waits for the chat turns in
                               progress to end, then run_comfy_workflow queues it on GpuCoordinator.exclusive
  waiting()                    the requests waiting now for the chat turns to end (GET /metrics gauge)
  speech_slot(services, ...)   the heavy-job limit of a network user and, when speech recognition runs on CUDA
                               (speech.stt_device), shared GPU use so a generation never takes the VRAM under it

The wait is bounded by integrations.openai_api.gpu_wait_s (default WAIT_S): past it the client gets 503 with
Retry-After, never a request that evicts the chat. The wait checks an in-memory counter every POLL_S (no I/O).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import AsyncIterator

from fastapi import HTTPException, Request

from engine.api.compat.common import api_caller, integration_settings
from engine.api.network_limits import heavy_slot
from engine.core.i18n import msg
from engine.core.service_views import ModelAccess, ModelMedia, SettingsView
from engine.security.auth.access_policy import Access, is_local_request

WAIT_S = 600.0              # longest wait for the chat turns in progress before a 503
POLL_S = 0.25

_waiting = 0                # requests inside wait_for_chat_turns now (read by GET /metrics: no I/O)


def waiting() -> int:
    return _waiting


def caller_access(request: Request) -> Access:
    """The Access of a /v1 request: the per-user key's account, else the client's place (this computer = owner)."""
    caller = api_caller(request)
    return Access(user=caller.user if caller is not None else None, local=is_local_request(request))


def wait_limit(services: SettingsView) -> float:
    try:
        return max(0.0, float(integration_settings(services).get("gpu_wait_s", WAIT_S)))
    except (TypeError, ValueError):
        return WAIT_S


def _turns_running(services: ModelAccess) -> bool:
    residency = getattr(services, "residency", None)
    return bool(residency is not None and residency.turn_active)


async def wait_for_chat_turns(services: ModelAccess) -> None:
    """Returns once no chat turn runs; 503 (Retry-After) when they last longer than gpu_wait_s."""
    if not _turns_running(services):
        return
    global _waiting
    deadline = time.monotonic() + wait_limit(services)
    _waiting += 1
    try:
        while _turns_running(services):
            if time.monotonic() >= deadline:
                raise HTTPException(status_code=503, headers={"Retry-After": "30"}, detail=msg(
                    "CarlEgid is answering a chat on this GPU: try again in a moment"))
            await asyncio.sleep(POLL_S)
    finally:
        _waiting -= 1


async def _would_evict(services: ModelAccess, model: str) -> bool:
    residency = getattr(services, "residency", None)
    if residency is None or not residency.turn_active or not model:
        return False
    try:
        return not await residency.fits_alongside(model)
    except Exception:                       # no GPU information: Ollama's own queue orders the requests, as before
        return False


async def admit_llm(services: ModelAccess, model: str) -> None:
    if await _would_evict(services, model):
        await wait_for_chat_turns(services)


async def before_generation(services: ModelAccess) -> None:
    await wait_for_chat_turns(services)


def _stt_on_gpu(services: SettingsView) -> bool:
    speech = getattr(getattr(services, "settings", None), "speech", None)
    return str(getattr(speech, "stt_device", "cpu") or "cpu").lower().startswith("cuda")


@contextlib.asynccontextmanager
async def speech_slot(services: ModelMedia, access: Access, recognition: bool) -> AsyncIterator[None]:
    async with heavy_slot(services.settings, access):
        if recognition and _stt_on_gpu(services):
            async with services.ollama.gpu.shared():
                yield
        else:
            yield
