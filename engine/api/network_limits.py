"""
Limits for the users connected from the network (accounts without the admin role): the routes they can reach that
make this computer work hard (speech synthesis and recognition, 3D / MIDI / table / diagram conversions, painted
image edits) are bounded, so one account cannot keep the GPU / CPU busy for everybody. The owner has no limits.

  server.network_tts_max_chars        longest text of one speech synthesis request (413 beyond)
  server.network_audio_max_mb         largest audio of one transcription request (413 beyond)
  server.network_heavy_jobs_per_user  such requests running at once per network user (429 beyond); 0 = no limit

The chat turns have their own bound (server.max_turns_per_user, engine/agents/chat/runner.py).
"""

from __future__ import annotations

import contextlib
from typing import Any, AsyncIterator

from fastapi import HTTPException

from engine.security.auth.access_policy import Access
from engine.core.i18n import msg

DEFAULT_TTS_MAX_CHARS = 20_000
DEFAULT_AUDIO_MAX_MB = 50
DEFAULT_HEAVY_JOBS_PER_USER = 1


def _server(settings: Any) -> Any:
    return getattr(settings, "server", None)


def tts_max_chars(settings: Any, access: Access) -> int | None:
    """Longest text a synthesis request of this user may carry (None = no limit: the owner)."""
    if access.owner:
        return None
    return max(1, int(getattr(_server(settings), "network_tts_max_chars", DEFAULT_TTS_MAX_CHARS)))


def check_tts_text(settings: Any, access: Access, text: str) -> None:
    limit = tts_max_chars(settings, access)
    if limit is not None and len(text or "") > limit:
        raise HTTPException(status_code=413, detail=msg(
            "The text to read is too long: at most {limit} characters for an account connected from the network",
            limit=limit))


def audio_max_bytes(settings: Any, access: Access, owner_limit: int) -> int:
    """Largest audio a transcription request of this user may send (the route's own limit for the owner)."""
    if access.owner:
        return owner_limit
    megabytes = float(getattr(_server(settings), "network_audio_max_mb", DEFAULT_AUDIO_MAX_MB))
    return max(1, min(owner_limit, int(megabytes * 1024 * 1024)))


class HeavyJobs:
    """How many heavy requests each network user has running (one event loop: a plain counter is enough)."""

    def __init__(self) -> None:
        self._running: dict[str, int] = {}

    def running(self, user_id: str) -> int:
        return self._running.get(user_id, 0)

    @contextlib.asynccontextmanager
    async def slot(self, settings: Any, access: Access) -> AsyncIterator[None]:
        limit = int(getattr(_server(settings), "network_heavy_jobs_per_user", DEFAULT_HEAVY_JOBS_PER_USER) or 0)
        if access.owner or limit <= 0:
            yield
            return
        key = str(access.user_id or "")
        if self._running.get(key, 0) >= limit:
            raise HTTPException(status_code=429, headers={"Retry-After": "5"}, detail=msg(
                "Another request of yours of this kind is still running: try again when it has finished"))
        self._running[key] = self._running.get(key, 0) + 1
        try:
            yield
        finally:
            left = self._running.get(key, 1) - 1
            if left > 0:
                self._running[key] = left
            else:
                self._running.pop(key, None)


HEAVY_JOBS = HeavyJobs()


def heavy_slot(settings: Any, access: Access):
    """`async with heavy_slot(settings, access):` around the heavy work of a route reachable by network users."""
    return HEAVY_JOBS.slot(settings, access)
