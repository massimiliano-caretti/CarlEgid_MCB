"""
Quick buttons under a Telegram message: the follow-up suggestions of an answer (the suggestion chips of the PC chat,
integrations.telegram.command_menu) and the next step of an ended agent task (attentive_notices). Both off by default.

  - Each button's callback_data is "q:<token>": a one-time random value (128 bits) kept in memory with what the tap
    does: ASK writes its text as the owner's next message, TASK starts it as the owner's next agent task (only while
    the channel's tasks are on). Telegram never sees that text in the callback data.
  - A token is bound to the message that carries it, and the whole message's tokens end when one of its buttons is
    tapped, after QUICK_TTL_S, or at a restart of the engine (an old button then says it is no longer available).
  - A tap is accepted only from the paired user id in the paired private chat, as the approval buttons
    (telegram_buttons.py); anything else gets no answer at all. Every accepted tap is answered (answerCallbackQuery).
  - The tapped message keeps one disabled button with the choice (Bot API 10.3 "disabled"); a server that refuses it
    gets the buttons removed. A tap goes through the queue and the rate limit of the owner's messages.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass, field
from typing import Any

from engine.core.i18n import msg

logger = logging.getLogger(__name__)

PREFIX = "q"
ASK, TASK = "ask", "task"
QUICK_TTL_S = 24 * 3600.0                         # a suggestion is tappable for a day
MAX_OFFERS = 50                                   # messages with live buttons kept (the oldest dropped first)
MAX_LABEL_CHARS = 64


@dataclass
class Offer:
    chat_id: int
    message_id: int
    expires: float
    choices: dict[str, tuple[str, str, str]] = field(default_factory=dict)   # token -> (label, action, text)


class TelegramQuick:
    def __init__(self, bridge: Any):
        self._bridge = bridge
        self._offers: list[Offer] = []

    def _now(self) -> float:
        return self._bridge._clock()

    def _purge(self) -> None:
        now = self._now()
        self._offers = [offer for offer in self._offers if offer.expires > now][-MAX_OFFERS:]

    def live(self) -> int:
        """Buttons still tappable (tests, the status)."""
        self._purge()
        return sum(len(offer.choices) for offer in self._offers)

    async def offer(self, address: Any, message_id: int | None, choices: list[tuple[str, str, str]]) -> bool:
        """Buttons (label, ASK | TASK, text) under a message already sent; False when there are none or Telegram refused."""
        api = getattr(self._bridge, "_api", None)
        choices = [(label.strip(), action, text.strip()) for label, action, text in choices if label.strip() and text.strip()]
        if api is None or not choices or not isinstance(message_id, int):
            return False
        self._purge()
        offer = Offer(int(address), message_id, self._now() + QUICK_TTL_S)
        rows = []
        for label, action, text in choices:
            token = secrets.token_urlsafe(16)
            offer.choices[token] = (label, action, text)
            shown = label if len(label) <= MAX_LABEL_CHARS else label[:MAX_LABEL_CHARS - 1] + "…"
            rows.append([{"text": shown, "callback_data": f"{PREFIX}:{token}"}])
        try:
            await api.edit_markup(address, message_id, {"inline_keyboard": rows})
        except Exception as exc:                      # the answer stays as it is, without buttons
            logger.info("Telegram quick buttons not shown: %s", exc)
            return False
        self._offers.append(offer)
        return True

    async def on_callback(self, query: dict, state: Any) -> None:
        message = query.get("message") or {}
        chat = message.get("chat") or {}
        sender = (query.get("from") or {}).get("id")
        if not getattr(state, "paired", False) or sender is None or sender != state.telegram_user_id \
                or chat.get("id") != state.chat_id or chat.get("type") != "private":
            return                                    # anybody else, a group, an inline message: no answer at all
        token = str(query.get("data") or "").partition(":")[2]
        self._purge()
        offer = next((o for o in self._offers if token in o.choices and o.message_id == message.get("message_id")), None)
        query_id = str(query.get("id") or "")
        if offer is None:
            await self._answer(query_id, msg("That suggestion is no longer available."))
            return
        self._offers.remove(offer)                    # every button of that message is spent
        label, action, text = offer.choices[token]
        await self._answer(query_id, "")
        await self._close(message, label)
        bridge = self._bridge
        written = {key: message[key] for key in ("message_thread_id", "is_topic_message") if key in message}
        inbound = bridge.inbound({"message_id": message.get("message_id"), "from": query.get("from") or {},
                                  "chat": chat, "text": text, **written})
        if action == TASK:
            if bridge.tasks().enabled:
                await bridge.submit_task(inbound, text)
            return
        await bridge.accept(inbound, state)

    async def _close(self, message: dict, label: str) -> None:
        api = self._bridge._api
        chat_id, message_id = (message.get("chat") or {}).get("id"), message.get("message_id")
        try:
            await api.edit_markup(chat_id, message_id, {"inline_keyboard": [[{"text": "✓ " + label[:MAX_LABEL_CHARS],
                                                                              "disabled": {}}]]})
        except Exception:                             # an older server: the buttons simply go
            try:
                await api.edit_markup(chat_id, message_id, None)
            except Exception as exc:
                logger.info("Telegram quick buttons not closed: %s", exc)

    async def _answer(self, query_id: str, text: str) -> None:
        api = getattr(self._bridge, "_api", None)
        if api is None or not query_id:
            return
        try:
            await api.answer_callback(query_id, self._bridge.say(text) if text else "")
        except Exception as exc:
            logger.info("Telegram callback not answered: %s", exc)
