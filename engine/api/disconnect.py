"""
A non-streaming request whose client hangs up (I218 P1-1b): the work it started stops at once.

Starlette never cancels a plain (non-streaming) handler when its client disconnects, so an API client that gave up
left the model generating to the end (OpenAI / Anthropic / Responses compatible endpoints, the agent mode, the
structured output of a chat). `unless_disconnected` races the work against the ASGI server's "http.disconnect"
message: event driven, no polling (the request body must already be read, as every caller here does).
"""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable

from starlette.requests import Request


class ClientGone(Exception):
    """The client disconnected before the work ended; the work was cancelled."""


async def _disconnected(request: Request) -> None:
    while True:
        message = await request.receive()
        if message.get("type") == "http.disconnect":
            return


async def unless_disconnected(request: Request, work: Awaitable[Any]) -> Any:
    """The result of `work`; ClientGone (with the work cancelled and awaited) when the client hangs up first."""
    task = asyncio.ensure_future(work)
    watcher = asyncio.ensure_future(_disconnected(request))
    try:
        await asyncio.wait({task, watcher}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        if not task.done() and not watcher.done():          # the handler itself was cancelled: stop both
            task.cancel()
        watcher.cancel()
    if task.done():
        return task.result()
    task.cancel()
    try:
        await task
    except BaseException:                                    # its cancellation (or a late error) is not the reply
        pass
    raise ClientGone()


CLIENT_GONE_STATUS = 499           # "client closed request": nobody reads it, the access log says what happened


async def answer_unless_disconnected(request: Request, work: Awaitable[Any]) -> Any:
    """The route's reply: the work's result, or an empty 499 when the client hung up first (the work stopped)."""
    from starlette.responses import Response

    try:
        return await unless_disconnected(request, work)
    except ClientGone:
        return Response(status_code=CLIENT_GONE_STATUS)
