"""
Approval buttons on Telegram (integrations.telegram.approval_buttons, off by default).

A permission request of an agent task relayed to Telegram (approval_relay.py) gets inline buttons under its text:

  low risk     [Approve] [Deny] / [Open on the PC]            one tap approves
  medium risk  [Approve] [Deny] / [Open on the PC]            the first tap shows the command or the change and
               -> [Confirm] [Deny] / [Open on the PC]         only "Confirm" approves
  high risk    [Deny] / [Open on the PC]                      no Approve: it can be approved only on the PC

Colours use the button style of the Bot API (success / danger / primary); a server that does not know it shows plain
buttons. Each button's callback_data is "<action>:<token>": the token is the request's one-time random value
(PendingApproval.token, 128 bits, renewed at the second step), bound to the message that carries it, and it ends with
the request (decision, approval_timeout_s, an answer on the PC). A tap is accepted only from the paired user id in the
paired private chat; anything else gets no answer at all, as messages do. Every accepted tap is answered
(answerCallbackQuery). When the request ends, its message keeps the text and shows one disabled button with the
outcome (Bot API 10.3 "disabled"); a server that refuses it gets the outcome in the text and no buttons.
The typed "approve CODE" / "deny CODE" keeps working beside the buttons.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.i18n import msg
from engine.integrations.channels.approval_relay import new_token
from engine.integrations.channels.telegram_format import MESSAGE_LIMIT

logger = logging.getLogger(__name__)

APPROVE, DENY, CONFIRM, ON_PC = "a", "d", "c", "p"
STYLE_APPROVE, STYLE_DENY, STYLE_CONFIRM = "success", "danger", "primary"


def outcome_label(outcome: str, say: Any) -> str:
    """The text of the disabled button of an ended request, in the paired account's language."""
    if outcome == "approved":
        return "✔ " + say(msg("Approved"))
    if outcome == "denied":
        return "✖ " + say(msg("Denied"))
    if outcome == "expired":
        return "⌛ " + say(msg("Expired"))
    return "💻 " + say(msg("Answered in CarlEgid"))


class TelegramApprovalButtons:
    def __init__(self, bridge: Any):
        self._bridge = bridge

    @property
    def enabled(self) -> bool:
        return bool(self._bridge.config.get("approval_buttons", False))

    # ------------------------------------------------------------------ #
    # The keyboard
    # ------------------------------------------------------------------ #

    def _button(self, label: str, action: str, token: str, style: str | None = None) -> dict:
        button = {"text": self._bridge.say(label), "callback_data": f"{action}:{token}"}
        if style:
            button["style"] = style
        return button

    def keyboard(self, pending: Any, token: str | None = None, confirming: bool | None = None) -> dict:
        token = token or pending.token
        confirming = pending.confirming if confirming is None else confirming
        deny = self._button(msg("Deny"), DENY, token, STYLE_DENY)
        if pending.pc_only:
            first = [deny]
        elif confirming:
            first = [self._button(msg("Confirm"), CONFIRM, token, STYLE_CONFIRM), deny]
        else:
            first = [self._button(msg("Approve"), APPROVE, token, STYLE_APPROVE), deny]
        return {"inline_keyboard": [first, [self._button(msg("Open on the PC"), ON_PC, token)]]}

    async def send(self, address: Any, pending: Any, text: str) -> bool:
        """The request with its buttons; False when Telegram refused it (the relay then sends the text alone)."""
        api = getattr(self._bridge, "_api", None)
        if api is None:
            return False
        body = self._bridge.say(text)[:MESSAGE_LIMIT]
        try:
            sent = await api.send_message(address, body, reply_markup=self.keyboard(pending))
        except Exception as exc:
            logger.info("Telegram approval buttons not sent, plain text instead: %s", exc)
            return False
        pending.handle = {"chat_id": address, "message_id": (sent or {}).get("message_id"), "text": body}
        return True

    async def closed(self, pending: Any, outcome: str) -> None:
        """The request ended: the buttons give way to one disabled button with the outcome."""
        api, handle = getattr(self._bridge, "_api", None), pending.handle or {}
        if api is None or not handle.get("message_id"):
            return
        label = outcome_label(outcome, self._bridge.say)
        markup = {"inline_keyboard": [[{"text": label, "disabled": {}}]]}
        try:
            await api.edit_message(handle["chat_id"], handle["message_id"], handle["text"], reply_markup=markup)
        except Exception as exc:                      # an older server: the outcome in the text, no buttons
            logger.info("Telegram disabled button refused (%s): outcome in the text", exc)
            await api.edit_message(handle["chat_id"], handle["message_id"],
                                   (handle["text"] + "\n\n" + label)[:MESSAGE_LIMIT])

    # ------------------------------------------------------------------ #
    # A tap
    # ------------------------------------------------------------------ #

    async def on_callback(self, query: dict, state: Any) -> None:
        from engine.integrations.channels.approval_risk import LOW

        message = query.get("message") or {}
        chat = message.get("chat") or {}
        sender = (query.get("from") or {}).get("id")
        if not getattr(state, "paired", False) or sender is None or sender != state.telegram_user_id \
                or chat.get("id") != state.chat_id or chat.get("type") != "private":
            return                                    # anybody else, a group, an inline message: no answer at all
        query_id = str(query.get("id") or "")
        action, _, token = str(query.get("data") or "").partition(":")
        relay = self._bridge.approval_relay()
        pending = relay.by_token(self._bridge, token) if token else None
        if pending is None or (pending.handle or {}).get("message_id") != message.get("message_id"):
            await self._answer(query_id, msg("That request is no longer waiting."))   # used, expired or unknown
            return
        if action == ON_PC:
            await self._answer(query_id, msg("Open CarlEgid on the PC: the request is waiting there."))
        elif action == DENY:
            await self._decide(query_id, relay, pending, False)
        elif action == APPROVE and pending.pc_only:
            await self._answer(query_id, msg("This action can be approved only in CarlEgid."))
        elif action == APPROVE and pending.risk == LOW:
            await self._decide(query_id, relay, pending, True)
        elif action == APPROVE:
            await self._second_step(query_id, pending)
        elif action == CONFIRM and pending.confirming and not pending.pc_only:
            await self._decide(query_id, relay, pending, True)
        else:
            await self._answer(query_id, "")

    async def _decide(self, query_id: str, relay: Any, pending: Any, allow: bool) -> None:
        done = await relay.decide(pending, allow)
        outcome = outcome_label("approved" if allow else "denied", self._bridge.say)
        await self._answer(query_id, outcome if done else msg("That request is no longer waiting."))

    async def _second_step(self, query_id: str, pending: Any) -> None:
        """Medium risk: what the action does, and a Confirm with a fresh token (the first tap's token is spent)."""
        handle, token = pending.handle, new_token()
        text = (handle["text"] + "\n\n" + self._bridge.say(msg("Check what it will do, then confirm:")) + "\n"
                + pending.detail)[:MESSAGE_LIMIT]
        try:
            await self._bridge._api.edit_message(handle["chat_id"], handle["message_id"], text,
                                                 reply_markup=self.keyboard(pending, token, confirming=True))
        except Exception as exc:                      # the old buttons stay valid: nothing was approved
            logger.info("Telegram approval: second step not shown: %s", exc)
            await self._answer(query_id, msg("Open CarlEgid on the PC: the request is waiting there."))
            return
        pending.token, pending.confirming = token, True
        handle["text"] = text
        await self._answer(query_id, "")

    async def _answer(self, query_id: str, text: str) -> None:
        api = getattr(self._bridge, "_api", None)
        if api is None or not query_id:
            return
        try:
            await api.answer_callback(query_id, self._bridge.say(text) if text else "")
        except Exception as exc:
            logger.info("Telegram callback not answered: %s", exc)
