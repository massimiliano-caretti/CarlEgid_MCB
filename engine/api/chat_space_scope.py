"""
The chat space of an HTTP request (storage.chat_spaces; engine/storage/chat_spaces.py).

One app-wide dependency, async so the context variable it sets reaches the endpoint and its sync dependencies (they
run in worker threads with a copy of the request's context): a request naming a chat, or an object kept in a chat's
file, runs in the space that holds it. The lookups run in a worker thread (the database lock never blocks the event
loop). Without the router nothing is looked up: the request is exactly as before.

    {conversation_id}                  the registry (no row: the default space)
    {message_id}                       the space whose file holds the message
    /api/files/{file_id}               ... the file
    /api/canvas/{document_id}          ... the canvas document
    /api/shared/{token}                ... the shared link
    /api/memory.../{memory_id}         ... the long-term memory (each interlocutor has its own)

A body or query naming a chat is entered where it is read (engine/api/dependencies.py owned_conversation, the chat
runner's validate / stream_turn).
"""

from __future__ import annotations

import asyncio

from starlette.requests import HTTPConnection

from engine.core.ids import is_valid_id
from engine.storage import space_routing

# path parameter -> (path prefix it applies under, person table, column); "" = any path
LOCATED = {
    "message_id": ("", "messages", "id"),
    "file_id": ("/api/files/", "files", "id"),
    "document_id": ("/api/canvas/", "canvas_documents", "id"),
    "token": ("/api/shared/", "shared_links", "token"),
    "memory_id": ("/api/memory", "memories", "id"),
}


def space_of_request(database, path: str, params: dict) -> str | None:
    """The space a request's path names (None = the default space)."""
    conversation_id = params.get("conversation_id")
    if conversation_id and is_valid_id(conversation_id):
        return space_routing.space_of_chat(database, conversation_id)
    for name, (prefix, table, column) in LOCATED.items():
        value = params.get(name)
        if value and path.startswith(prefix) and len(str(value)) <= 128:
            return space_routing.locate(database, table, column, str(value))
    return None


async def enter_request_space(request: HTTPConnection) -> None:
    """HTTPConnection, not Request: an app-wide dependency runs for the WebSocket routes too, and a Request parameter
    there failed every WebSocket handshake with a 500 (the wake word's /api/speech/wake; T19's first use)."""
    services = getattr(request.app.state, "services", None)
    database = getattr(services, "database", None)
    params = request.path_params
    if not space_routing.routed(database) or not params:
        return
    space = await asyncio.to_thread(space_of_request, database, request.url.path, dict(params))
    space_routing.enter(database, space)


__all__ = ["LOCATED", "enter_request_space", "space_of_request"]
