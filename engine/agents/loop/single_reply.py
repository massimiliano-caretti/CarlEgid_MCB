"""
One message of the person, one final reply (agent.single_reply).

Live 2026-11-24, the owner's chat with his main person: the result check of a complex turn found an invented detail
after her reply was delivered and saved, and the fix round ran the loop again (a working-memory call, then a new
reply). The new reply went out as a SECOND one under the same message, and the repeat checks read the first as one of
her earlier answers: they cut five of its sentences as a repeat, and what was left was debris (an emoji alone, then
fragments). G:001.0458 kept work talk out of the fix round, but any run of the loop after a delivered reply (a fix
round, the unfinished-todos reminder) split the turn the same way.

THE RULE: when a turn that is not coding is about to deliver a final reply and an earlier final reply of the same
turn (a reply with words and no tool call, after the person's last message) is already saved, the earlier one is
withdrawn from the interfaces and kept as a hidden version of the answer (never deleted: the version selector shows
it), BEFORE the checks of the new one run, so they never take it for an earlier answer. Text written next to a tool
call stays where it is: the interfaces draw it in the same reply, before the tool's card. Never when:
  - the new reply has no words (the earlier one stays the reply);
  - the loop asked the model to finish a reply that stopped mid-sentence (the truncation nudge): the new text may be
    only its end, so both stay;
  - a coding, plan or delegated turn: their review rounds report on the earlier reply.
A message the person wrote meanwhile is the new last message: the replies before it answer it and are never touched.
Rules only, no model call; never raises.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.storage.conversation_store.turn_snapshot import chat_messages

logger = logging.getLogger(__name__)


def applies(loop: Any) -> bool:
    """The switch is on and the loop is a main, streamed turn that is not coding."""
    from engine.agents.chat.continuity import read_by_the_person

    settings = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(settings, "single_reply", False) or not read_by_the_person(loop):
        return False
    return not getattr(getattr(loop, "_config", None), "coding", False)


def earlier_replies(messages: list[dict]) -> tuple[dict | None, list[str]]:
    """(the person's last message, the ids of the final replies saved after it): replies with words, no tool call."""
    last = next((index for index in range(len(messages) - 1, -1, -1) if messages[index].get("role") == "user"), None)
    if last is None:
        return None, []
    replies = [message["id"] for message in messages[last + 1:]
               if message.get("role") == "assistant" and str(message.get("content") or "").strip()
               and not message.get("tool_calls")]
    return messages[last], replies


async def replace_earlier(loop: Any, turn: Any) -> list[str]:
    """Before a final reply is checked: the turn's earlier final replies hidden and withdrawn (their ids)."""
    try:
        if not (getattr(turn, "content", "") or "").strip() or getattr(loop, "_nudge_used", False) or not applies(loop):
            return []
        store = loop._services.conversations
        conversation_id = getattr(loop._ctx, "conversation_id", None)
        if not conversation_id:
            return []
        request, ids = earlier_replies(chat_messages(store, conversation_id))
        if request is None or not ids:
            return []
        store.hide_earlier_replies(conversation_id, request, ids)
        from engine.agents.loop.answer_rewrite import withdraw

        for message_id in ids:
            await withdraw(loop, message_id)
        logger.info("One reply per message: %d earlier reply of this turn kept as a hidden version", len(ids))
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("single_reply", f"{len(ids)} earlier reply of the turn replaced by the new one", problem=True)
        return ids
    except Exception as exc:                             # a help: the reply is delivered as before
        logger.warning("One-reply check skipped: %s", exc)
        return []


__all__ = ["applies", "earlier_replies", "replace_earlier"]
