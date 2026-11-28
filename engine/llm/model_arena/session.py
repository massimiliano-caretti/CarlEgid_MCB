"""
One Model Arena run at a time, kept apart from the HTTP connection that asked for it.

The run works in its own task and puts its events in a queue the route streams. When the page closes the connection
(or the owner presses Stop) the stream only sets the stop flag: the run ends the answer in progress, closes Ollama's
stream and puts the loaded models back as they were before it lets the next run start. A cancelled HTTP stream can
therefore never leave the chat's model unloaded.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable

from engine.core.i18n import localization_fields, msg
from engine.llm.model_arena import duel
from engine.llm.model_arena.request import ArenaRequest, Refused

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

_RUNNING: dict[str, asyncio.Task] = {}          # the run in progress (one at a time, on the engine's loop)


def sse(event: dict) -> str:
    """One arena event as a Server-Sent Event (the arena's own stream: not the chat's event registry)."""
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def running() -> bool:
    return bool(_RUNNING)


def refuse_when_running() -> None:
    if _RUNNING:
        raise Refused(409, msg("A Model Arena run is already in progress"))


def start(services: "ModelAccess", request: ArenaRequest, infos: tuple[Any, Any], chat_running: Callable[[], bool],
          **options: Any) -> AsyncIterator[str]:
    """Starts the run now; the Server-Sent Events of it, until its `done` event."""
    refuse_when_running()
    events: asyncio.Queue = asyncio.Queue()
    stop = asyncio.Event()

    async def work() -> None:
        try:
            await duel.run(services, request, infos, events.put_nowait, stop, chat_running, **options)
        except Exception as exc:                   # the run failed outside an answer (Ollama gone, a bug)
            logger.warning("Model Arena run failed: %s", exc, exc_info=True)
            text = str(exc) or type(exc).__name__
            events.put_nowait({"type": "error", "text": text, **localization_fields(text)})
        finally:
            _RUNNING.pop("run", None)
            events.put_nowait(None)

    _RUNNING["run"] = asyncio.get_running_loop().create_task(work())

    async def stream() -> AsyncIterator[str]:
        try:
            while (event := await events.get()) is not None:
                yield sse(event)
        finally:
            stop.set()                             # a closed page stops the run (the models are restored)

    return stream()


async def wait_finished() -> bool:
    """Waits for the run in progress to end, its models restored (tests); False when none was running."""
    task = _RUNNING.get("run")
    if task is None:
        return False
    await asyncio.shield(task)
    return True
