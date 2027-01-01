"""
Reactions as feedback on Telegram (integrations.telegram.reactions_feedback, off by default).

A 👍 or 👎 the owner puts on an answer of a Telegram turn is the same thumbs up / down as on the PC
(conversations.set_feedback, plus the gate's own learning, gate_moves.on_feedback), with no message back. Taking the
reaction away takes the rating back; any other emoji changes nothing.

  - The update: message_reaction (Bot API 7.0), received only when the bridge asks for it in getUpdates'
    allowed_updates (telegram.py update_kinds, only with this switch on). The page says the bot must be an
    administrator of the chat: in a private chat the bot is not a member to promote, so whether the update arrives
    there is part of this switch's live check. Reactions set by bots never arrive.
  - Only the paired user id in the paired private chat; anything else is ignored, as messages are.
  - Which answer: the ids of the messages an answer was sent in (telegram_api.recording) are kept with the answer's
    message id in the bridge state (answers, at most MAX_REMEMBERED, the oldest dropped first); a reaction on any other
    message changes nothing. The rated message must still be an assistant message of a chat of the paired account.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

UP, DOWN = "👍", "👎"
MAX_REMEMBERED = 300


def _emojis(reactions: Any) -> set[str]:
    return {str(item.get("emoji") or "") for item in reactions or [] if isinstance(item, dict) and item.get("type") == "emoji"}


def rating_of(old: Any, new: Any) -> tuple[bool, str | None]:
    """(the rating changed, the rating: "up" | "down" | None = taken back) of a reaction change."""
    before, after = _emojis(old), _emojis(new)
    if UP in after and UP not in before:
        return True, "up"
    if DOWN in after and DOWN not in before:
        return True, "down"
    if (before & {UP, DOWN}) and not (after & {UP, DOWN}):
        return True, None
    return False, None


class TelegramReactions:
    def __init__(self, bridge: Any):
        self._bridge = bridge

    def remember(self, telegram_ids: list[int], message_id: str) -> None:
        """The Telegram messages an answer was sent in, so a reaction on any of them rates that answer."""
        if not telegram_ids or not message_id:
            return
        state = self._bridge.load_state()
        answers = {key: value for key, value in dict(state.answers or {}).items() if key not in map(str, telegram_ids)}
        answers.update({str(telegram_id): message_id for telegram_id in telegram_ids})
        state.answers = dict(list(answers.items())[-MAX_REMEMBERED:])
        self._bridge.save_state(state)

    def on_reaction(self, update: dict, state: Any) -> str | None:
        """A reaction change: the rating written ("up" | "down" | "none"), None when nothing changed."""
        chat = update.get("chat") or {}
        user = (update.get("user") or {}).get("id")
        if not getattr(state, "paired", False) or user is None or user != state.telegram_user_id \
                or chat.get("id") != state.chat_id or chat.get("type") != "private":
            return None                               # anybody else, a group, an anonymous reaction: ignored
        changed, rating = rating_of(update.get("old_reaction"), update.get("new_reaction"))
        message_id = (state.answers or {}).get(str(update.get("message_id")))
        if not changed or not message_id:
            return None
        services = self._bridge._services
        message = services.conversations.get_message(message_id)
        conversation = services.conversations.get_conversation(message["conversation_id"]) if message else None
        if not message or message.get("role") != "assistant" or not conversation \
                or not services.conversations.belongs_to(conversation, state.owner_user_id):
            return None
        rows = services.database.query("SELECT feedback_comment FROM messages WHERE id = ?", (message_id,))
        services.conversations.set_feedback(message_id, rating, rows[0]["feedback_comment"] if rows else None)  # kept
        try:
            from engine.domains.framework.gate_moves import on_feedback

            on_feedback(services, state.owner_user_id, message, rating)      # never raises, as on the PC
        except Exception as exc:
            logger.debug("Telegram reaction: gate feedback not noted: %s", exc)
        return rating or "none"
