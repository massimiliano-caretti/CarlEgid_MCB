"""
On-demand compaction of a chat ("/compact" in the web UI and in VS Code).

Long chats are already folded automatically: at the start of a turn the messages that no longer fit the context
window leave it into the progressive summary (engine/memory/short_term_memory.py), with a short status in the chat.
"/compact" does the same NOW, at the user's request, and with the chat's main model instead of the small summary
model: the conversation up to its last request is summarised, and the window of the next turns starts at that
request (the summary goes in the system prompt as usual). Nothing is edited or deleted: every message stays in the
chat history and in the archive, and the summary can be read at once (it is returned and shown).

When the model writes no summary (small models sometimes answer with nothing) nothing is saved and the chat keeps
today's behaviour (the oldest messages leave the window in blocks when it fills up), with a message saying so.
"""

from __future__ import annotations

import asyncio
import logging
from engine.core.i18n import msg
from engine.core.service_views import ChatContext, ModelAccess

logger = logging.getLogger(__name__)

AUTO_MODEL = "auto"


async def main_model(services: ModelAccess, conversation: dict, history: list[dict]) -> str:
    """
    The chat's main model: the one chosen for the chat, else (Auto) the one that wrote its last answer, else the
    default model. A name that is not installed any more falls back the same way.
    """
    candidates = [conversation.get("model")]
    candidates += [m.get("model") for m in reversed(history) if m["role"] == "assistant" and m.get("model")][:1]
    for name in candidates:
        if not name or name == AUTO_MODEL:
            continue
        try:
            if await services.models.get(name) is not None:
                return name
        except Exception as exc:                     # registry unavailable: the next candidate
            logger.debug("Model %s not checked: %s", name, exc)
    return services.settings.ollama.default_model


async def compact_chat(services: ChatContext, conversation: dict, owner: bool = False) -> dict:
    """
    Compacts the chat now. The result for the interface: compacted (bool), summary (the current summary, also when
    nothing changed), folded (messages folded now), model, message (a localizable notice to show). owner: the
    chat's approved pre_compact hooks run first, its post_compact ones after a compaction (engine/coding/workspace/
    hook_events.py; informational).
    """
    conversation_id = conversation["id"]
    from engine.coding.workspace.hook_events import outside_turn
    await outside_turn(services, conversation, owner, "pre_compact", {"trigger": "manual", "custom_instructions": ""})
    short_term = services.short_term_memory
    history = services.conversations.list_messages(conversation_id)
    model = await main_model(services, conversation, history)
    try:
        summary, folded = await short_term.compact(conversation_id, history, model)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                         # empty summary, model unavailable, prompt too long...
        logger.warning("On-demand compaction of %s failed (%s), nothing saved: %s", conversation_id, model, exc)
        return {"compacted": False, "fallback": True, "model": model, "folded": 0,
                "summary": short_term.get_summary(conversation_id)[0],
                "message": msg("The summary could not be written with {model}: nothing was compacted. The oldest "
                               "messages will leave the context as usual when it fills up.", model=model)}
    if not summary:
        return {"compacted": False, "fallback": False, "model": model, "folded": 0,
                "summary": short_term.get_summary(conversation_id)[0],
                "message": msg("Nothing to compact yet: the conversation is already at its last request.")}
    logger.info("Chat %s compacted on demand with %s: %d messages folded, summary of %d characters",
                conversation_id, model, folded, len(summary))
    from engine.coding.workspace.hook_mcp import extra_events_on
    if extra_events_on(services):                    # post_compact hooks (agent.hook_extra_events; off: nothing read)
        await outside_turn(services, conversation, owner, "post_compact", {"trigger": "manual", "folded": folded})
    return {"compacted": True, "fallback": False, "model": model, "folded": folded, "summary": summary,
            "message": msg("Conversation compacted: {count} older messages folded into the summary. They stay in "
                           "the chat history.", count=folded)}
