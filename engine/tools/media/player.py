"""
Tools of the media player panel of the interface (a persistent player next to the chat).

  play_media     plays a video, a song, a podcast episode or a local file in the player (or adds it to the queue):
                 from a link, a search (videos, podcasts via iTunes, Internet Archive) or a local path
  media_control  pause, resume, restart, seek, volume, mute, next/previous, close, queue, status

Both only SHOW content: the browser plays the official embeds (YouTube via youtube-nocookie, Vimeo, Dailymotion,
SoundCloud) or the direct audio/video file; the engine downloads nothing (engine/tools/media/media_sources.py).
play_media's result is a "media" preview (saved in the chat, so the chip can start it again); media_control sends a
"media" stream event the interface executes. The player state reported by the interface is in
ToolContext.media_state (engine/assistant/media_player.py).
"""

from __future__ import annotations

import asyncio
import re

import httpx

from engine.assistant.media_player import ACTIONS, describe_state, media_event, clock
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.core.service_views import ConversationStorage
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.media import media_sources
from engine.tools.media.media_sources import MediaError

SOURCES = ("video", "podcast", "archive")
SEEK_VALUE = re.compile(r"[+-]?\d+(\.\d+)?|\d{1,2}(:\d{1,2}){1,2}")
VOLUME_VALUE = re.compile(r"[+-]?\d{1,3}")


def playing_state(items: list[dict], queued: bool, previous: dict | None) -> dict:
    """What the player will show after play_media (the next media_control of the same turn reads it)."""
    if queued and previous:
        length = previous.get("queue_length") or 1
        return {**previous, "queue_length": length + len(items)}
    first = items[0]
    return {"title": first["title"] or "untitled", "provider": first["provider"], "source_url": first["source_url"],
            "position": 0.0, "duration": first.get("duration"), "playing": True, "volume": None, "muted": False,
            "queue": [entry["title"] for entry in items[:5]], "queue_index": 0, "queue_length": len(items)}


class PlayMediaTool(Tool):
    name = "play_media"
    group = "presentation"
    read_only = True
    path_scope = "file_read"
    paths_from_process_cwd = True
    description = (
        "PLAYS media for the user in the player next to the chat (keeps playing while you chat): a url (YouTube / "
        "Vimeo / SoundCloud page, archive.org item, podcast feed, media file), a local path, or a query with source "
        "(podcast: latest episode)."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to play"},
            "source": {"type": "string", "default": "video", "description": "video, podcast or archive (else video)"},
            "url": {"type": "string", "description": "Link"},
            "path": {"type": "string", "description": "Local file or folder"},
            "queue": {"type": "boolean", "default": False, "description": "After the current item"},
            "title": {"type": "string", "description": "Shown title"},
        },
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        query = str(arguments.get("query") or "").strip()
        url = str(arguments.get("url") or "").strip()
        path = str(arguments.get("path") or "").strip()
        title = str(arguments.get("title") or "").strip()
        source = str(arguments.get("source") or "").strip().lower()
        source = source if source in SOURCES else "video"
        queued = bool(arguments.get("queue"))
        try:
            if path:
                if context.restricted:
                    return ToolResult.failure("local files can be played only by the owner of this computer")
                await context.status(msg("Opening {path} in the player", path=path))
                services: ConversationStorage = context.services
                pick = await asyncio.to_thread(media_sources.local_items, path, lambda file: services.files.register(
                    context.conversation_id, file, origin="media"))
            elif url:
                await context.status(msg("Opening {url} in the player", url=url))
                pick = await media_sources.resolve_url(url, context.restricted, title)
            elif query:
                await context.status(msg("Looking for something to play: {query}", query=query))
                if source == "podcast":
                    pick = await media_sources.search_podcasts(query, context.restricted)
                elif source == "archive":
                    pick = await media_sources.search_archive(query, context.restricted)
                else:
                    pick = await media_sources.search_videos(query, context.language)
            else:
                return ToolResult.failure("give a query, a url or a path")
        except MediaError as exc:
            return ToolResult.failure(str(exc))
        except (httpx.HTTPError, PermissionError) as exc:
            return ToolResult.failure(f"source not reachable: {type(exc).__name__}: {exc}")
        items = pick.items
        if title and len(items) == 1:
            items[0]["title"] = title
        first = items[0]
        label = first["title"] or first["source_url"]
        preview = {"id": new_id(), "kind": "preview", "preview_kind": "media", "items": items, "queue": queued,
                   "name": label, "title": label}
        context.media_state = playing_state(items, queued, context.media_state)
        duration = f", {clock(first['duration'])}" if first.get("duration") else ""
        verb = "Added to the queue of the player" if queued else "Playing in the player next to the chat"
        lines = [f"{verb}: '{label}' ({first['provider']}{duration}) {first['source_url']}".rstrip()]
        if len(items) > 1:
            lines.append(f"{len(items) - 1} more item(s) of {pick.origin or 'the same source'} are in the queue.")
        if pick.others:
            lines.append("Other results (play one with play_media url=...):")
            lines += [f"- {line}" for line in pick.others[:6]]
        lines.append("If the browser blocks autoplay the user sees a 'click to play' button.")
        return ToolResult("\n".join(lines), preview=preview)


class MediaControlTool(Tool):
    name = "media_control"
    group = "presentation"
    read_only = True
    description = (
        "Controls the media player next to the chat (play_media): restart = from the beginning, status = what plays. "
        "Not the computer's volume (system_volume)."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS), "description": "Command"},
            "value": {"type": "string", "description": "seek: '+30', '-10' s or '1:23'; volume: 0-100 or '+15'"},
        },
        "required": ["action"],
    }
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = arguments.get("action")
        value = str(arguments.get("value") if arguments.get("value") is not None else "").strip()
        state = context.media_state
        if action not in ACTIONS:
            return ToolResult.failure(f"unknown action; use one of: {', '.join(ACTIONS)}")
        if action == "status":
            return ToolResult(describe_state(state))
        if state is None:
            if action in ("volume", "mute", "unmute"):
                return ToolResult.failure("no media player is open: for the computer's volume use system_volume")
            return ToolResult.failure("no media player is open: start something with play_media first")
        if action == "show_queue":
            titles = state.get("queue") or []
            listing = "\n".join(f"{index + 1}. {title}" for index, title in enumerate(titles)) or "(only the current item)"
            await context.emit(media_event("show_queue"))
            return ToolResult(f"{describe_state(state)}\nQueue (first items):\n{listing}")
        if action == "seek" and not SEEK_VALUE.fullmatch(value):
            return ToolResult.failure("seek needs value: '+30' / '-10' (seconds) or a timestamp like '1:23'")
        if action == "volume" and not VOLUME_VALUE.fullmatch(value):
            return ToolResult.failure("volume needs value: 0-100, or '+15' / '-15'")
        await context.emit(media_event(action, value or None))
        before = describe_state(state)
        if action == "close":
            context.media_state = None
        elif action in ("pause", "play", "resume", "restart"):
            context.media_state = {**state, "playing": action != "pause", **({"position": 0.0} if action == "restart" else {})}
        return ToolResult(f"Sent to the player: {action}{f' {value}' if value else ''}. Before the command: {before}")
