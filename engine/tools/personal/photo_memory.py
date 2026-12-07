"""
"Remember where I put this" with the camera (engine/memory/photo_memories.py).

  - remember_where  saves the camera frame of the current message as a memory with a photo (one vision call)
  - recall_where    finds such memories again and shows their photos (cards)

Registered only with memory.photo_memories on (register_photo_memory_tools, called when the chat runner starts):
off, the registry, the tool selection and the prompts stay exactly as before.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.memory import photo_memories
from engine.memory.long_term_memory import slugify
from engine.memory.long_term_memory.history import ACTOR_PHOTO_TOOL
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import MemoryKnowledge, PresenceMedia, ToolCatalogue

GROUP = "memory"
ITEM_CHARS = 80
NOTE_CHARS = 300
MAX_RECALLED = 3


def _clean(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def photo_card(memory: dict, record: dict) -> dict:
    """The chat card that shows the photo of a memory (rendered by the interface, kind "memory_photo")."""
    return {"id": new_id(), "kind": "memory_photo", "name": record.get("item") or memory.get("name", ""),
            "memory_id": memory["id"], "url": photo_memories.photo_url(memory["id"]),
            "taken_at": record.get("taken_at", ""), "place": record.get("place", "")}


class RememberWhereTool(Tool):
    name = "remember_where"
    group = GROUP
    description = (
        "Saves WHERE the user put an object, with the photo from their camera: use it when the camera is on and the "
        "user says 'remember I put X here' / 'ricorda che ho messo X qui'. The camera frame of their message, its "
        "description, the time and the place are saved as a memory with a photo. Not for facts without a photo "
        "(remember)."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "item": {"type": "string", "description": "The object, as the user calls it (e.g. 'the car keys')"},
            "note": {"type": "string", "description": "Optional: what the user said about the place"},
        },
        "required": ["item"],
    }
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if not getattr(context, "learn", True):
            return ToolResult(msg("Not saved: memory is off in this chat (temporary chat or test run)."))
        item = _clean(arguments.get("item"), ITEM_CHARS)
        if not item:
            return ToolResult.failure("say which object to remember (item)")
        services: PresenceMedia = context.services
        frame = photo_memories.latest_camera_frame(services, context.conversation_id)
        if frame is None:
            return ToolResult.failure(
                "no camera frame came with this message: ask the user to turn the camera on (look_through_camera), "
                "show the place and say it again")
        jpeg = await asyncio.to_thread(Path(frame["path"]).read_bytes)
        try:                                   # the one vision call of the save
            description = await services.vision.describe_path(
                Path(frame["path"]), photo_memories.DESCRIPTION_PROMPT.format(item=item))
        except Exception:
            description = ""
        place = await photo_memories.approximate_place(services, context.restricted)
        taken_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
        note = _clean(arguments.get("note"), NOTE_CHARS)
        content = f"{item}: put there on {taken_at}" + (f", near {place}" if place else "") + ". "
        content += (f"The user said: {note}. " if note else "") + (f"The photo shows: {description}" if description
                                                                     else "A photo of the place is saved.")
        memory = await services.long_term_memory.save(
            content=content, description=f"Where {item} was put (photo of {taken_at[:10]})", memory_type="reference",
            name=f"where-{slugify(item)}", source_conversation_id=context.conversation_id, user_id=context.user_id,
            why="the user asked to remember where they put it", semantic_dedup=False, actor=ACTOR_PHOTO_TOOL)
        record = photo_memories.photo_store(services).save(memory["id"], context.user_id, jpeg, {
            "item": item, "taken_at": taken_at, "place": place, "description": description})
        return ToolResult(f"Saved with the photo: {memory['name']} ({taken_at}" + (f", {place}" if place else "") + ")."
                          + (f" The photo shows: {description}" if description else ""),
                          cards=[photo_card(memory, record)])


class RecallWhereTool(Tool):
    name = "recall_where"
    read_only = True
    group = GROUP
    description = (
        "Finds where the user put an object, from the memories saved with a photo (remember_where), and shows the "
        "photo: use it for 'where did I put X?' / 'dove ho messo X?'."
    )
    input_schema = {
        "type": "object",
        "properties": {"item": {"type": "string", "description": "The object to find (e.g. 'keys')"}},
        "required": ["item"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        item = _clean(arguments.get("item"), ITEM_CHARS)
        services: MemoryKnowledge = context.services
        store = photo_memories.photo_store(services)
        with_photo = store.memory_ids(context.user_id)
        if not with_photo:
            return ToolResult("No memory with a photo yet.")
        found = [m for m in await services.long_term_memory.search(item, top_k=10, min_similarity=0.3,
                                                                   user_id=context.user_id)
                 if m["id"] in with_photo]
        if not found:                          # no embeddings / weak match: the words of the object in the records
            words = [w for w in re.findall(r"\w+", item.lower()) if len(w) > 2]
            for memory_id in with_photo:
                record = store.get(memory_id, context.user_id) or {}
                memory = services.long_term_memory.get(memory_id)
                if memory and memory["user_id"] == context.user_id and any(
                        w in f"{record.get('item', '')} {memory['content']}".lower() for w in words):
                    found.append(memory)
        found = found[:MAX_RECALLED]
        if not found:
            return ToolResult(f"No memory with a photo matches '{item}'.")
        cards, lines = [], []
        for memory in found:
            record = store.get(memory["id"], context.user_id) or {}
            cards.append(photo_card(memory, record))
            lines.append(f"[{memory['name']}] {memory['content']}")
        return ToolResult("The photos are shown to the user.\n" + "\n".join(lines), cards=cards)


def register_photo_memory_tools(services: ToolCatalogue) -> bool:
    """Adds the two tools to the registry when memory.photo_memories is on (once). True when registered."""
    if not photo_memories.enabled(services):
        return False
    for tool in (RememberWhereTool(), RecallWhereTool()):
        if services.tools.get(tool.name) is None:
            services.tools.register(tool)
    return True
