"""
Streamed answers on Telegram (integrations.telegram.stream_drafts, off by default).

While a turn runs, the answer so far is shown as a message draft (Bot API sendMessageDraft): the phone shows text
within a second instead of waiting for the whole answer. The draft carries a Stop button (can_stop): pressing it
sends the update stopped_message_generation, which stops the turn through the same path as the PC's Stop
(ChatRunner.stop); the answer written so far is then sent with a short "stopped" line.

  - Throttle: at most one draft update every DRAFT_EVERY_S; the first one goes out at once (an empty draft at the start
    shows Telegram's "Thinking…" with the Stop button, then the first text follows within DRAFT_EVERY_S).
  - A draft is a 30-second preview: while the turn is silent (tools running) it is sent again every KEEPALIVE_S.
  - The final answer is sent as today (MarkdownV2, split under 4096 characters); sending a message removes the draft,
    so nothing stays behind as a duplicate.
  - With rich_messages on, the drafts use sendRichMessageDraft (telegram_rich.py; a refused one: plain drafts for the
    rest of the turn) and the final answer is a rich message when it fits one: sending it removes the draft as well.
  - In a topic (integrations.telegram.topics) the draft goes into that topic (message_thread_id of the address).
  - Fail soft: any error of a draft call (an older Bot API server, a 400) turns drafting off for the rest of the turn;
    the turn and its final answer are never touched. A chat that became confidential gets no more drafts.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

DRAFT_EVERY_S = 1.0                               # at most one draft update a second
KEEPALIVE_S = 20.0                                # a draft lasts about 30 s: refreshed while nothing new arrives
DRAFT_LIMIT = 4096                                # characters of a draft (sendMessageDraft text: 0-4096)
CLOSE_WAIT_S = 5.0                                # a draft call in flight may finish before the final answer goes


class DraftStream:
    """
    The live draft of one answer. feed() never waits (the turn is never slowed by Telegram): a background task sends the
    latest text, throttled. clock and sleep are injectable (tests measure the throttle with a fake clock).
    """

    def __init__(self, send: Callable[[str], Awaitable[Any]], gate: Callable[[], bool] = lambda: True,
                 prefix: str = "", every_s: float = DRAFT_EVERY_S, keepalive_s: float = KEEPALIVE_S,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
                 on_close: Callable[[], Any] | None = None):
        self._send, self._gate, self._prefix = send, gate, prefix
        self._every_s, self._keepalive_s = every_s, keepalive_s
        self._clock, self._sleep, self._on_close = clock, sleep, on_close
        self._text = ""
        self._shown: str | None = None                # the text of the last draft sent (None: none yet)
        self._last = float("-inf")
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._sending = False
        self.active = True                            # False: no more drafts in this turn
        self.stopped = False                          # the owner pressed Stop on the draft
        self.failed = False                           # a draft call failed: drafting is off for the rest of the turn
        self.sent_at: list[float] = []                # clock() of every draft sent (measured by the tests)

    def start(self) -> None:
        """The empty draft ("Thinking…" with Stop) right away, then the text as it comes."""
        if self._task is None and self.active:
            self._wake.set()
            self._task = asyncio.get_running_loop().create_task(self._run())

    def feed(self, text: str) -> None:
        """The answer so far (the whole text, not a delta)."""
        if not self.active:
            return
        self._text = text
        self._wake.set()
        self.start()

    def stop(self) -> None:
        """The owner pressed Stop: no further drafts (Telegram stops showing them too)."""
        self.stopped, self.active = True, False
        self._wake.set()

    async def close(self) -> None:
        """The turn ended: the draft loop ends before the final answer is sent (that message removes the draft)."""
        self.active = False
        self._wake.set()
        task = self._task
        if task is not None and not task.done():
            if not self._sending:
                task.cancel()
            done, _ = await asyncio.wait({task}, timeout=CLOSE_WAIT_S)
            if not done:
                task.cancel()
        if self._on_close is not None:
            self._on_close()

    def _visible(self) -> str:
        text = self._prefix + self._text.strip()
        return text if len(text) <= DRAFT_LIMIT else "…" + text[-(DRAFT_LIMIT - 1):]

    async def _run(self) -> None:
        while self.active:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self._keepalive_s)
            except asyncio.TimeoutError:
                pass                                  # silent for a while: the same draft again (keep-alive)
            self._wake.clear()
            wait = self._every_s - (self._clock() - self._last)
            if wait > 0:
                await self._sleep(wait)
            if not self.active:
                return
            await self._push()

    async def _push(self) -> None:
        text = self._visible()
        if text == self._shown and self._clock() - self._last < self._keepalive_s:
            return
        try:
            if not self._gate():
                self.active = False                   # e.g. the chat became confidential: nothing more goes out
                return
            self._sending = True
            await self._send(text)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                      # an old Bot API server, a 400...: today's behaviour from here on
            logger.info("Telegram draft off for this turn: %s", exc)
            self.failed, self.active = True, False
            return
        finally:
            self._sending = False
        self._shown, self._last = text, self._clock()
        self.sent_at.append(self._last)


class TelegramDrafts:
    """The drafts of the bridge's turns and the Stop of the paired chat (telegram.py creates one per bridge)."""

    def __init__(self, bridge: Any, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep):
        self._bridge = bridge
        self._clock, self._sleep = clock, sleep
        self.every_s = DRAFT_EVERY_S
        self._live: dict[int, tuple[str, DraftStream]] = {}       # draft_id -> (conversation, stream)

    @property
    def enabled(self) -> bool:
        return bool(self._bridge.config.get("stream_drafts", False))

    def stream(self, address: Any, conversation_id: str, prefix: str = "") -> DraftStream | None:
        """A started draft for a turn of this chat; None when the switch is off or nothing is connected."""
        api = getattr(self._bridge, "_api", None)
        if not self.enabled or address is None or api is None:
            return None
        draft_id = secrets.randbelow(2 ** 31 - 2) + 1                # non-zero, one per answer
        rich = getattr(self._bridge, "rich", None)
        mode = {"rich": bool(rich is not None and rich.enabled)}     # rich_messages on: sendRichMessageDraft

        async def send(text: str) -> None:
            if mode["rich"] and text:                                # "" stays the plain "Thinking…" placeholder
                try:
                    await api.send_rich_draft(address, draft_id, rich.draft_markdown(text), can_stop=True)
                    return
                except Exception as exc:                             # plain drafts for the rest of this turn
                    logger.info("Telegram rich draft refused, plain draft instead: %s", exc)
                    mode["rich"] = False
            await api.send_draft(address, draft_id, text, can_stop=True)

        stream = DraftStream(send, gate=lambda: not self._bridge._confidential(conversation_id), prefix=prefix,
                             every_s=self.every_s, clock=self._clock, sleep=self._sleep,
                             on_close=lambda: self._live.pop(draft_id, None))
        self._live[draft_id] = (conversation_id, stream)
        stream.start()
        return stream

    def on_stopped(self, update: dict, state: Any) -> bool:
        """
        stopped_message_generation: only for a draft of this bridge, in the paired private chat; the turn stops as with
        the PC's Stop. Anything else is ignored. True when a turn was stopped.
        """
        chat = update.get("chat") or {}
        if not getattr(state, "paired", False) or chat.get("id") != getattr(state, "chat_id", None) \
                or chat.get("type", "private") != "private":
            return False
        try:
            entry = self._live.get(int(update.get("draft_id") or 0))
        except (TypeError, ValueError):
            entry = None
        if entry is None:
            return False
        conversation_id, stream = entry
        stream.stop()
        stop = getattr(getattr(self._bridge, "_runner", None), "stop", None)
        if callable(stop):
            try:
                stop(conversation_id)
            except Exception as exc:
                logger.warning("Telegram Stop: the turn was not stopped: %s", exc)
        return True
