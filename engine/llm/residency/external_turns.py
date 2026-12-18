"""
Another program uses the same Ollama: CarlEgid waits for its turn instead of fighting over the GPU.

Found live (2026-10-24, a laptop with 8 GB of VRAM): another application used qwen3-coder:30b on
the same Ollama while a chat turn ran on qwen3.5:4b. The two do not fit together, so every request of one evicted the
other: each step of the chat reloaded its model (first token > 60 s, one answer took more than 12 minutes) and the
other application paid the same. Ollama queues requests but evicts on every model switch (OLLAMA_MAX_QUEUE governs
waiting requests, not swaps); llama-swap and similar proxies swap models for one client and do not order two
applications. Interleaving two applications request by request is the worst case; serving each in bursts is the cure.

Before a model call (engine/agents/loop/model_call.py), when CarlEgid's model is not loaded and loading it would evict
a model (residency.fits_alongside), the loaded models used by SOMEONE ELSE right now are looked for:
  - a model counts as another program's when CarlEgid's own last request to it (OllamaClient.warm, WarmTracker) is
    older than the model's last use;
  - its last use: when its /api/ps expires_at was seen to move forward (Ollama sets it at every request to "last use +
    keep_alive"); for a model seen for the first time, expires_at further away than KEEP_ALIVE_GUESS_S - ACTIVE_S
    (Ollama's default keep_alive is 5 minutes);
  - "right now": its last use is less than ACTIVE_S old.
While such a model exists CarlEgid waits (one status line names the model; the turn's Stop cancels the wait), asking
/api/ps every POLL_S (cached ~2 s by the client: no extra load), until the other program has been quiet for ACTIVE_S
or its model is unloaded, at most residency.external_wait_s (default 300; 0 = never wait: the old behaviour). Then it
loads its model as before. A model CarlEgid itself used (a side call, an earlier turn) is never waited for.
When /api/ps shows nobody, the processes connected to Ollama are looked at (ollama_clients.foreign_requests): Ollama
moves expires_at when a request ENDS, so a long or queued request of another program looks idle (live 2026-10-24,
17:37: a judge script kept qwen3.5:4b busy and lfm2.5:8b never loaded in 15 minutes); the status line names it.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from datetime import datetime
from typing import Any, Awaitable, Callable

from engine.core.i18n import msg
from engine.core.service_views import ModelAccess
from engine.llm.residency.ollama_clients import foreign_requests

logger = logging.getLogger(__name__)

ACTIVE_S = 15.0                 # another program's model used this recently is "in use now"
POLL_S = 2.0
KEEP_ALIVE_GUESS_S = 300.0      # Ollama's default keep_alive
DEFAULT_WAIT_S = 300.0
MAX_REQUEST_S = 900.0           # the Ollama client's request timeout: a use that ended later is not that request
_seen: dict[str, tuple[str, float]] = {}          # model -> (expires_at as reported, wall time it was seen to change)


def _wall(expires_at: str) -> float | None:
    try:
        return datetime.fromisoformat(str(expires_at).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def last_use(name: str, expires_at: str, now: float) -> float | None:
    """When the model was last used, as far as /api/ps tells (None = unknown)."""
    previous = _seen.get(name)
    if previous is None:
        until = _wall(expires_at)
        # Only a default keep_alive can be read back: expires_at further than it (a longer keep_alive) gave a last use
        # in the future, "in use now" for minutes; that is unknown, and a guess is never later than now (review 2026-10-29)
        guess = min(until - KEEP_ALIVE_GUESS_S, now) if until is not None and until - now <= KEEP_ALIVE_GUESS_S + 2.0 \
            else None
        _seen[name] = (expires_at, guess if guess is not None else float("-inf"))    # kept for the next polls
        return guess
    if previous[0] != expires_at:
        _seen[name] = (expires_at, now)               # it moved forward: a request just used it
        return now
    return previous[1] if previous[1] != float("-inf") else None


def keep_alive_seconds(value: Any) -> float | None:
    """CarlEgid's own keep_alive ("30m", "10m", "300", "1h"; None when unreadable or forever)."""
    text = str(value or "").strip().lower()
    unit = {"s": 1, "m": 60, "h": 3600}.get(text[-1:], None)
    try:
        seconds = float(text[:-1]) * unit if unit else float(text)
    except ValueError:
        return None
    return seconds if seconds > 0 else None


def sent_keep_alive(model: str, configured_s: float | None) -> float | None:
    """The keep_alive CarlEgid last sent for the model: engines.adaptive_keep_alive's when it moved it
    (engine/llm/engines/keep_alive.py, never imported with the switch off), else the configured one."""
    policy = sys.modules.get("engine.llm.engines.keep_alive")
    sent = policy.sent_s(model) if policy is not None else None
    return sent if sent is not None else configured_s


def _ours(expires_at: str, own: Any, keep_alive_s: float | None) -> bool:
    """
    The model's last use ended after CarlEgid's own last request to it began, as its expires_at tells with CarlEgid's
    keep_alive (live 2026-10-25: a memory job of CarlEgid on qwen3.5:4b at 00:08:57, seen as moved at 00:10:56 and
    taken for another program's: the chat turn waited for itself). The keep_alive is the one sent for that model.
    """
    keep_alive_s = sent_keep_alive(getattr(own, "model", ""), keep_alive_s) if own is not None else keep_alive_s
    until = _wall(expires_at)
    if own is None or until is None or keep_alive_s is None:
        return False
    ended = until - keep_alive_s
    return own.at - 2.0 <= ended <= own.at + MAX_REQUEST_S       # it ended within one request of CarlEgid's start


def others_in_use(loaded: list[Any], own_model: str, warm: Any, now: float | None = None,
                  keep_alive_s: float | None = None) -> list[str]:
    """The loaded models another program is using right now (module docstring)."""
    now = time.time() if now is None else now
    busy = []
    for model in loaded:
        name = getattr(model, "name", "")
        if not name or name == own_model or getattr(model, "is_embedding", False):
            continue
        used = last_use(name, str(getattr(model, "expires_at", "") or ""), now)
        if used is None or now - used > ACTIVE_S:
            continue
        own = warm.owner(name) if warm is not None else None
        if own is not None and (own.at >= used - 2.0 or _ours(str(getattr(model, "expires_at", "") or ""), own,
                                                               keep_alive_s)):
            continue                                   # CarlEgid's own request moved it
        busy.append(name)
    return busy


def wait_limit(settings: Any) -> float:
    try:
        return max(0.0, float(getattr(getattr(settings, "residency", None), "external_wait_s", DEFAULT_WAIT_S)))
    except (TypeError, ValueError):
        return DEFAULT_WAIT_S


async def wait_for_turn(services: ModelAccess, model_name: str, status: Callable[[str], Awaitable[Any]],
                        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> float:
    """Waits while another program is using a model CarlEgid's would evict; the seconds waited (0 = no wait)."""
    limit = wait_limit(getattr(services, "settings", None))
    residency = getattr(services, "residency", None)
    if not limit or residency is None or not getattr(residency, "enabled", True):
        return 0.0
    try:
        if await residency.fits_alongside(model_name):
            return 0.0                                 # loaded already, or nothing would be evicted
    except Exception:
        return 0.0
    warm = getattr(getattr(services, "ollama", None), "warm", None)
    keep_alive_s = keep_alive_seconds(getattr(getattr(services, "ollama", None), "_keep_alive", None))
    started = time.monotonic()
    announced = ""
    while time.monotonic() - started < limit:
        try:
            busy = others_in_use(await residency.loaded(), model_name, warm, keep_alive_s=keep_alive_s)
        except Exception:
            break
        program = ""
        if not busy:
            clients = await asyncio.to_thread(foreign_requests, getattr(getattr(services, "ollama", None),
                                                                         "_base_url", ""))
            if clients:
                program = ", ".join(c.name for c in clients[:2])
                busy = [m.name for m in await residency.loaded()
                        if m.name != model_name and not getattr(m, "is_embedding", False)] or ["Ollama"]
        if not busy:
            break
        if announced != busy[0]:
            announced = busy[0]
            logger.info("Another program (%s) is using %s on the same Ollama: %s waits for its turn",
                        program or "seen in /api/ps", busy[0], model_name)
            await status(msg("{program} is using {model} on the same Ollama: CarlEgid waits for its turn (Stop "
                             "cancels)", program=program, model=busy[0]) if program else
                         msg("Another program is using {model} on the GPU: CarlEgid waits for its turn (Stop cancels)",
                             model=busy[0]))
        await sleep(POLL_S)
    waited = time.monotonic() - started
    if announced:
        logger.info("Waited %.0f s for another program's %s before loading %s", waited, announced, model_name)
    return waited


def forget() -> None:
    """Tests: nothing seen."""
    _seen.clear()


__all__ = ["ACTIVE_S", "DEFAULT_WAIT_S", "forget", "keep_alive_seconds", "last_use", "others_in_use", "wait_for_turn"]
