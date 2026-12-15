"""
The command menu and the suggestion buttons on Telegram (integrations.telegram.command_menu, off by default).

The menu (setMyCommands)
  The bridge's real commands (/help, /new, /chats, /continue, /mirror, and /applice or /voice when their switches are
  on) are listed in Telegram's menu: recognition rather than recall. They are set for the paired private chat only
  (BotCommandScopeChat), so nobody else sees them: once without language_code (English) and once per interface
  language whose descriptions differ (language_code, two-letter ISO 639-1; Telegram picks the owner's app language,
  else the English list). The catalogs are read once per run of the bridge in a worker thread, not kept.
  "Only if changed": a fingerprint of the chat and of every list is kept in the bridge state (menu); the same one
  means no call at all. Turning the switch off removes the lists it had set (deleteMyCommands); a failure is logged
  once and tried again RETRY_AFTER_S later.

The suggestion buttons
  After an answer of a Telegram turn, the follow-up suggestions of the PC chat (engine/agents/chat/followups.py, the
  same rules: never after long agent jobs, never when they would evict the model in use) become quick buttons under
  the answer's last message (telegram_quick.py: one-time tokens, the paired user in the paired private chat only).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any

from engine.core.i18n import Localizable, catalog_codes, msg, translated_now

logger = logging.getLogger(__name__)

RETRY_AFTER_S = 600.0
MAX_SUGGESTIONS = 3


def commands(bridge: Any) -> list[tuple[str, Localizable]]:
    """The commands the bridge answers now, with their descriptions (1-256 characters)."""
    found = [("help", msg("Show the help")), ("new", msg("Start a new chat")), ("chats", msg("List your recent chats")),
             ("continue", msg("Continue a recent chat: /continue N")),
             ("mirror", msg("Answers given on the PC also here: /mirror on or /mirror off"))]
    if bridge.widgets.enabled:
        found.append(("applice", msg("Send here the last AppliCE of this chat")))
    if bridge.config.get("voice_replies", False):
        found.append(("voice", msg("Voice replies: /voice, /voice on, /voice off")))
    if bridge.config.get("continue_on_phone", False):
        found.append(("pc", msg("Give the chat continued here back to the PC only")))
    return found


def command_lists(items: list[tuple[str, Localizable]]) -> dict[str, list[dict]]:
    """{"": the English list, code: the list of each language whose descriptions differ from it}."""
    english = [str(text) for _, text in items]
    lists = {"": [{"command": name, "description": text[:256]} for (name, _), text in zip(items, english)]}
    for code in catalog_codes():
        texts = translated_now([text for _, text in items], code)
        if texts != english:
            lists[code] = [{"command": name, "description": text[:256]} for (name, _), text in zip(items, texts)]
    return lists


def scope(chat_id: int) -> dict:
    return {"type": "chat", "chat_id": int(chat_id)}


class TelegramMenu:
    def __init__(self, bridge: Any):
        self._bridge = bridge
        self._cache: tuple[Any, dict] | None = None     # (chat, commands) -> lists, once per run
        self._blocked_until = float("-inf")
        self._warned = False

    async def _lists(self, chat_id: int) -> dict[str, list[dict]]:
        items = commands(self._bridge)
        key = (chat_id, tuple(name for name, _ in items))
        if self._cache is None or self._cache[0] != key:
            self._cache = (key, await asyncio.to_thread(command_lists, items))
        return self._cache[1]

    def _failed(self, exc: Exception) -> None:
        self._blocked_until = self._bridge._clock() + RETRY_AFTER_S
        if not self._warned:
            self._warned = True
            logger.warning("Telegram command menu not set (%s): commands still work when typed", exc)

    async def sync(self, state: Any) -> None:
        """The menu of the paired chat set when it differs from the one set before (nothing called otherwise)."""
        api = getattr(self._bridge, "_api", None)
        if api is None or not state.paired or state.chat_id is None or self._bridge._clock() < self._blocked_until:
            return
        lists = await self._lists(state.chat_id)
        signature = hashlib.sha256(json.dumps([state.chat_id, lists], sort_keys=True).encode()).hexdigest()[:24]
        menu = dict(state.menu or {})
        if menu.get("sig") == signature:
            return
        try:
            if menu.get("chat") is not None and menu.get("chat") != state.chat_id:
                await self._delete(menu)                  # a menu left in a chat paired before
            for language, listed in lists.items():
                await api.set_commands(listed, scope(state.chat_id), language)
            if menu.get("chat") == state.chat_id:
                for language in set(menu.get("languages") or []) - set(lists):
                    await api.delete_commands(scope(state.chat_id), language)
        except Exception as exc:
            self._failed(exc)
            return
        fresh = self._bridge.load_state()
        fresh.menu = {"sig": signature, "chat": state.chat_id, "languages": sorted(code for code in lists if code)}
        self._bridge.save_state(fresh)
        logger.info("Telegram command menu set: %d commands in %d languages", len(lists[""]), len(lists))

    async def remove(self, state: Any) -> None:
        """The switch is off: the lists it set are taken away, so the bot is as before."""
        menu = dict(state.menu or {})
        if getattr(self._bridge, "_api", None) is None or not menu or self._bridge._clock() < self._blocked_until:
            return
        try:
            await self._delete(menu)
        except Exception as exc:
            self._failed(exc)
            return
        fresh = self._bridge.load_state()
        fresh.menu = {}
        self._bridge.save_state(fresh)

    async def _delete(self, menu: dict) -> None:
        if menu.get("chat") is None:
            return
        for language in ["", *(menu.get("languages") or [])]:
            await self._bridge._api.delete_commands(scope(menu["chat"]), language)

    async def suggest(self, address: Any, conversation_id: str, message_id: int | None) -> bool:
        """The chat's follow-up suggestions as buttons under the answer's last message; False when there are none."""
        from engine.agents.chat.followups import suggest_followups
        from engine.integrations.channels.telegram_quick import ASK

        if not isinstance(message_id, int):
            return False
        try:
            options = await suggest_followups(self._bridge._services, conversation_id)
        except Exception as exc:                      # optional: the answer is already there
            logger.info("Telegram suggestion buttons not made: %s", exc)
            return False
        choices = [(option, ASK, option) for option in options[:MAX_SUGGESTIONS] if str(option).strip()]
        return await self._bridge.quick.offer(address, message_id, choices) if choices else False
