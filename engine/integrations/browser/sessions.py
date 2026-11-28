"""
Browser sessions of the chats: one browser (isolated temporary profile) per chat.

A session is created by the first `browser open` of a chat and reused by the next actions; it closes when idle
for browser_agent.idle_timeout_s (close_idle, a scheduler job), when the chat is deleted and at engine shutdown.
The last snapshot is kept: the permission step of the next call classifies its element without touching the page,
and every action is recorded in a short per-session log (also given to the model when asked for the status).
A chat may also have a preview session (preview_key: the browser action 'preview' of a local development server,
engine/tools/web/browser_preview.py), headless and separate from its main one; it closes with the chat.
The browser pane (UNS-26, pane_feed.py) follows every recorded step of a chat's main session, loaded on the first one;
`held` is set while the user has taken the page over in the pane (the tool then only looks at it).
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from dataclasses import dataclass, field

from engine.integrations.browser.backend import BrowserPage, LaunchOptions, Launcher, PageSnapshot, launch_playwright

logger = logging.getLogger(__name__)

DEFAULT_IDLE_TIMEOUT_S = 600
MAX_LOG = 100
PREVIEW_SUFFIX = "#preview"
FEED_MODULE = "engine.integrations.browser.pane_feed"


def preview_key(conversation_id: str) -> str:
    """The session key of a chat's preview browser (local development servers only)."""
    return f"{conversation_id}{PREVIEW_SUFFIX}"


@dataclass
class BrowserSession:
    conversation_id: str
    page: BrowserPage
    visible: bool = False
    last_used: float = field(default_factory=time.time)
    snapshot: PageSnapshot | None = None
    log: list[str] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    kind: str = "agent"                 # agent: CarlEgid's own browser; user_browser: the user's, through the extension
    held: bool = False                  # the user holds the page in the browser pane

    def record(self, line: str, by: str = "agent") -> None:
        self.log.append(f"{time.strftime('%H:%M:%S')} {line}")
        del self.log[:-MAX_LOG]
        self.last_used = time.time()
        if not self.conversation_id.endswith(PREVIEW_SUFFIX):
            from engine.integrations.browser import pane_feed      # the pane's feed: on the first step only
            pane_feed.step(self, line, by)


class BrowserSessionManager:
    def __init__(self, launcher: Launcher | None = None, idle_timeout_s: float = DEFAULT_IDLE_TIMEOUT_S,
                 kind: str = "agent"):
        self._launcher = launcher or launch_playwright
        self.kind = kind
        self.idle_timeout_s = idle_timeout_s
        self._sessions: dict[str, BrowserSession] = {}
        self._creating: dict[str, asyncio.Lock] = {}

    def peek(self, conversation_id: str) -> BrowserSession | None:
        """The open session of the chat, without touching it (None = no browser open)."""
        return self._sessions.get(conversation_id)

    def active(self) -> list[str]:
        return list(self._sessions)

    async def open(self, conversation_id: str, options: LaunchOptions) -> BrowserSession:
        """The chat's session, started when missing (or restarted when the visible/headless mode changes)."""
        lock = self._creating.setdefault(conversation_id, asyncio.Lock())
        async with lock:
            session = self._sessions.get(conversation_id)
            if session is not None and session.visible == (not options.headless):
                session.last_used = time.time()
                return session
            if session is not None:
                await self.close_conversation(conversation_id)
            page = await self._launcher(options)
            session = BrowserSession(conversation_id, page, visible=not options.headless, kind=self.kind)
            self._sessions[conversation_id] = session
            logger.info("Browser session started for chat %s (%s)", conversation_id,
                        "visible" if session.visible else "headless")
            return session

    async def close_conversation(self, conversation_id: str) -> bool:
        if not conversation_id.endswith(PREVIEW_SUFFIX):
            await self.close_conversation(preview_key(conversation_id))     # the chat's preview browser goes too
        session = self._sessions.pop(conversation_id, None)
        if session is None:
            return False
        feed = sys.modules.get(FEED_MODULE)                        # loaded only when a step or the pane used it
        if feed is not None:
            feed.closed(session)
        try:
            await session.page.close()
        except Exception as exc:
            logger.warning("Browser session of chat %s not closed cleanly: %s", conversation_id, exc)
        logger.info("Browser session closed for chat %s", conversation_id)
        return True

    async def close_idle(self, timeout_s: float | None = None) -> None:
        limit = self.idle_timeout_s if timeout_s is None else timeout_s
        now = time.time()
        for conversation_id, session in list(self._sessions.items()):
            if now - session.last_used > limit and not session.lock.locked():
                await self.close_conversation(conversation_id)

    async def shutdown(self) -> None:
        for conversation_id in list(self._sessions):
            await self.close_conversation(conversation_id)
