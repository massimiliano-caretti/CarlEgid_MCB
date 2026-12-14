"""
One Telegram topic per CarlEgid chat (integrations.telegram.topics, off by default).

Bot API 9.3 gave private chats with a bot their topics (message_thread_id in the send methods), 9.4 let the bot
create them (createForumTopic), 10.5 lets it turn topic mode and the topic sidebar on (setMySettings) and returns them
in getMe (BotFullInfo, read in both shapes by telegram_api.bot_info).

  - Only the paired account in the paired private chat, as everywhere in the bridge; a group never gets topics.
  - The first time a topic is needed, getMe tells whether topic mode is on; when it is not, setMySettings turns it on
    with the sidebar (has_topics_enabled, has_topic_sidebar). Settings already on are left alone.
  - A message written in a topic continues that topic's chat; a topic the owner created himself becomes a new chat
    named after it (its forum_topic_created service message gives the name; service messages are never chat turns).
    A message outside any topic continues the current chat as today, and is answered there.
  - /new opens the new chat in its own topic; /continue N continues a chat in its topic (created when it has none)
    and answers with the topic's link (https://t.me/<bot>/<thread>, Bot API 10.4). /chats is unchanged.
  - The live replica of a PC turn and the mirror of PC answers go to the chat's topic; agent tasks go to their task
    chat's topic, so their progress never mixes with the conversation.
  - A confidential chat never gets a topic (its title would reach Telegram).
  - The chat -> topic table lives in the bridge state (the meta row telegram_bridge, field topics, at most MAX_TOPICS).
  - Fail soft: a topic that cannot be created (topic mode refused, an older server, the network) means today's
    behaviour for that message, the first failure logged once as a warning, a new attempt after RETRY_AFTER_S. A topic
    the owner deleted is noticed when Telegram refuses it (telegram_api.TelegramApi.call): that message goes out
    without a topic and the chat gets a new topic the next time it needs one.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

from engine.core.i18n import msg
from engine.integrations.channels.telegram_api import TopicAddress, bot_info, thread_of

logger = logging.getLogger(__name__)

RETRY_AFTER_S = 600.0                             # after a failure, topics are tried again 10 minutes later
MAX_TOPICS = 200                                  # chat -> topic entries kept (the oldest dropped first)
TOPIC_SERVICE_KEYS = ("forum_topic_created", "forum_topic_edited", "forum_topic_closed", "forum_topic_reopened",
                      "general_forum_topic_hidden", "general_forum_topic_unhidden")


class TelegramTopics:
    """The topics of the paired private chat (telegram.py creates one per bridge)."""

    def __init__(self, bridge: Any, clock: Callable[[], float] = time.monotonic):
        self._bridge = bridge
        self._clock = clock
        self._ready: bool | None = None               # topic mode checked once per run of the bridge
        self._blocked_until = float("-inf")
        self._warned = False
        self._names: dict[int, str] = {}              # topics the owner created, until their first message
        self._gone: set[int] = set()                  # topics Telegram said were deleted (this run)

    @property
    def enabled(self) -> bool:
        return bool(self._bridge.config.get("topics", False))

    def reset(self) -> None:
        """A new run of the bridge (start): topic mode is checked again."""
        self._ready, self._blocked_until, self._warned = None, float("-inf"), False

    def _failed(self, what: str, exc: Exception) -> None:
        self._blocked_until = self._clock() + RETRY_AFTER_S
        if not self._warned:
            self._warned = True
            logger.warning("Telegram topics: %s (%s); messages go to the chat itself, as without topics", what, exc)
        else:
            logger.debug("Telegram topics: %s (%s)", what, exc)

    async def ready(self) -> bool:
        """Topic mode is on for the bot (getMe); setMySettings turns it on, with the sidebar, when it is off."""
        if self._ready is not None:
            return self._ready
        if self._clock() < self._blocked_until:
            return False
        api = self._bridge._api
        try:
            info = bot_info(await api.get_me())
            if not info.topics_enabled:
                await api.set_my_settings(has_topics_enabled=True, has_topic_sidebar=True)
            elif not info.topic_sidebar:
                try:
                    await api.set_my_settings(has_topic_sidebar=True)
                except Exception as exc:              # topics work without the sidebar
                    logger.info("Telegram topics: the sidebar was not turned on: %s", exc)
        except Exception as exc:
            self._failed("topic mode is not available", exc)
            return False
        self._ready = True
        return True

    # ------------------------------------------------------------------ #
    # The table chat -> topic
    # ------------------------------------------------------------------ #

    @staticmethod
    def _thread(entry: Any) -> int:
        try:
            return int((entry or {}).get("thread") or 0)
        except (TypeError, ValueError, AttributeError):
            return 0

    def _remember(self, state: Any, conversation_id: str, thread: int, name: str) -> None:
        """The entry in the caller's state and in the stored one (the caller may save its own copy later)."""
        fresh = self._bridge.load_state()
        for target in (state, fresh):
            topics = {cid: entry for cid, entry in dict(getattr(target, "topics", None) or {}).items()
                      if cid != conversation_id and self._thread(entry) != thread}
            topics[conversation_id] = {"thread": thread, "name": name}
            while len(topics) > MAX_TOPICS:
                topics.pop(next(iter(topics)))
            target.topics = topics
        self._bridge.save_state(fresh)

    def forget(self, chat_id: int, thread: int) -> None:
        """Telegram refused the topic (the owner deleted it): its chat gets a new one the next time it needs one."""
        self._gone.add(int(thread))
        state = self._bridge.load_state()
        topics = dict(state.topics or {})
        kept = {cid: entry for cid, entry in topics.items() if self._thread(entry) != int(thread)}
        if len(kept) != len(topics):
            state.topics = kept
            self._bridge.save_state(state)
        logger.info("Telegram topic %s no longer exists: that message went to the chat itself", thread)

    def link(self, state: Any, thread: int | None) -> str:
        """The link that opens the topic in the private chat (Bot API 10.4); "" without the bot's username."""
        username = getattr(state, "bot_username", "")
        return f"https://t.me/{username}/{thread}" if username and thread else ""

    def _title(self, conversation_id: str) -> str:
        conversation = self._bridge._services.conversations.get_conversation(conversation_id) or {}
        return (str(conversation.get("title") or "").strip() or self._bridge.conversation_title())[:128]

    # ------------------------------------------------------------------ #
    # Where a chat's messages go
    # ------------------------------------------------------------------ #

    async def place(self, state: Any, conversation_id: str | None, fallback: Any) -> Any:
        """The chat's topic (created when it has none); `fallback` (today's address) when topics cannot be used."""
        chat_id, api = getattr(state, "chat_id", None), getattr(self._bridge, "_api", None)
        if not self.enabled or not conversation_id or chat_id is None or api is None \
                or self._bridge._confidential(conversation_id):
            return fallback
        entry = (state.topics or {}).get(conversation_id)
        thread = self._thread(entry)
        if thread and thread not in self._gone:
            await self._rename(state, conversation_id, entry)
            return TopicAddress(chat_id, thread)
        if self._clock() < self._blocked_until or not await self.ready():
            return fallback
        name = self._title(conversation_id)
        try:
            thread = int((await api.create_topic(chat_id, name) or {})["message_thread_id"])
        except Exception as exc:
            self._failed("a topic was not created", exc)
            return fallback
        self._remember(state, conversation_id, thread, name)
        return TopicAddress(chat_id, thread)

    async def _rename(self, state: Any, conversation_id: str, entry: dict) -> None:
        """The topic follows the chat's title (e.g. the title given after its first answer)."""
        title = self._title(conversation_id)
        if not title or title == entry.get("name"):
            return
        try:
            await self._bridge._api.edit_topic(state.chat_id, self._thread(entry), title)
        except Exception as exc:                      # the old name stays: nothing else changes
            logger.debug("Telegram topic not renamed: %s", exc)
        self._remember(state, conversation_id, self._thread(entry), title)

    async def sync_name(self, thread: int) -> None:
        """After a turn in a topic: its name follows the chat's title."""
        state = self._bridge.load_state()
        for conversation_id, entry in dict(state.topics or {}).items():
            if self._thread(entry) == thread and not self._bridge._confidential(conversation_id):
                await self._rename(state, conversation_id, entry)
                return

    def conversation_for(self, state: Any, thread: int) -> str:
        """The chat a message written in this topic continues (a new chat for a topic the owner created)."""
        conversations = self._bridge._services.conversations
        for conversation_id, entry in (state.topics or {}).items():
            if self._thread(entry) == thread:
                existing = conversations.get_conversation(conversation_id)
                if existing and conversations.belongs_to(existing, state.owner_user_id):
                    return self._continue(state, conversation_id)
                break                                 # its chat was deleted on the PC: a new one in the same topic
        name = self._names.pop(thread, "") or self._bridge.conversation_title()
        created = conversations.create_conversation(title=name, user_id=state.owner_user_id)
        self._remember(state, created["id"], thread, name)
        return self._continue(state, created["id"])

    def _continue(self, state: Any, conversation_id: str) -> str:
        if state.conversation_id != conversation_id:
            state.conversation_id = conversation_id
            self._bridge.save_state(state)
        return conversation_id

    def service(self, message: dict, state: Any) -> bool:
        """
        A topic service message (created, renamed, closed...): never a chat turn. The owner's new topic gives the name
        of its chat; renaming a topic renames its chat. True when the message was one.
        """
        if not any(key in message for key in TOPIC_SERVICE_KEYS):
            return False
        chat, sender = message.get("chat") or {}, (message.get("from") or {}).get("id")
        thread = message.get("message_thread_id")
        if not getattr(state, "paired", False) or chat.get("id") != state.chat_id or sender != state.telegram_user_id \
                or not isinstance(thread, int):
            return True
        created, edited = message.get("forum_topic_created") or {}, message.get("forum_topic_edited") or {}
        name = str(edited.get("name") or ("" if created.get("is_name_implicit") else created.get("name")) or "")[:128]
        if not name:
            return True
        for conversation_id, entry in (state.topics or {}).items():
            if self._thread(entry) == thread:
                try:
                    self._bridge._services.conversations.update_conversation(conversation_id, title=name)
                except Exception as exc:
                    logger.debug("Telegram topic name not given to its chat: %s", exc)
                self._remember(state, conversation_id, thread, name)
                return True
        self._names[thread] = name
        return True

    # ------------------------------------------------------------------ #
    # /new and /continue N
    # ------------------------------------------------------------------ #

    async def command(self, command: str, text: str, state: Any, address: Any) -> bool:
        """/new and /continue N with topics; False = the usual handling (e.g. a wrong number)."""
        bridge = self._bridge
        if command == "/new":
            state.conversation_id = None
            conversation_id = bridge._conversation(state)        # created now, so its topic opens at once
            await bridge.send(await self.place(state, conversation_id, address), msg("New chat started."))
            return True
        parts = text.split()
        chats = bridge._recent_chats(state)
        if len(parts) < 2 or not parts[1].isdigit() or not 1 <= int(parts[1]) <= len(chats):
            return False
        chosen = chats[int(parts[1]) - 1]
        state.conversation_id = chosen["id"]
        bridge.save_state(state)
        place = await self.place(state, chosen["id"], address)
        line = msg("Now continuing: {title}", title=chosen["title"])
        thread = thread_of(place)
        if thread is None or thread == thread_of(address):
            await bridge.send(address, line)
            return True
        await bridge.send(place, line)
        link = self.link(state, thread)
        await bridge.send(address, bridge.say(line) + ("\n" + bridge.say(msg("Its topic: {link}", link=link)) if link else ""))
        return True

    async def task_place(self, state: Any, conversation_id: str, asked: Any) -> Any:
        """An agent task's messages: its task chat's topic, with a pointer left where it was asked."""
        place = await self.place(state, conversation_id, asked)
        thread = thread_of(place)
        if thread is not None and thread != thread_of(asked):
            link = self.link(state, thread)
            await self._bridge.send(asked, msg("The task runs in its own topic: {link}", link=link) if link
                                    else msg("The task runs in its own topic."))
        return place
