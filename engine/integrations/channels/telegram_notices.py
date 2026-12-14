"""
Notices that respect attention on Telegram (integrations.telegram.attentive_notices, off by default): an agent task
started from Telegram says what it needs to, when it is worth an interruption.

  - The task's start is acknowledged without a sound (disable_notification), with the pointer to its topic.
  - Nothing in the middle of the task: no progress message. What needs the owner still arrives at once, with sound:
    the approval requests (approval_relay.py, untouched).
  - ONE message when the task ends: the result (the report, as rich_messages / MarkdownV2 send it), the time taken,
    the code changes (task_report.change_summary), the link to its topic when topics are on, and a button for the next
    step ("Continue": the owner's next task in the same task chat, while the channel's tasks are on; telegram_quick.py
    one-time tokens). The answer's files follow it as today.
  - Quiet hours (integrations.telegram.quiet_hours, "HH:MM-HH:MM" in the computer's local time, "" = none, the
    default): a task that ends inside them keeps its notice (and its files) in the bridge state (held_notices, at most
    MAX_HELD); when they are over, ONE digest message with all of them is sent to the paired chat, then their files.
    Approvals are never held. The end is noticed at the next poll of Telegram (within poll_timeout_s).
"""

from __future__ import annotations

import logging
import re
import time
from contextlib import AbstractContextManager
from typing import Any

from engine.core.i18n import msg
from engine.integrations.channels.telegram_api import quietly, recording, thread_of

logger = logging.getLogger(__name__)

MAX_HELD = 20
MAX_HELD_CHARS = 3500
QUIET_HOURS = re.compile(r"^\s*([01]?\d|2[0-3]):([0-5]\d)\s*-\s*([01]?\d|2[0-3]):([0-5]\d)\s*$")
SEPARATOR = "\n\n―――\n\n"


def quiet_window(value: Any) -> tuple[int, int] | None:
    """quiet_hours "22:00-07:00" as (start, end) minutes of the day; None when empty, invalid or of no length."""
    found = QUIET_HOURS.match(str(value or ""))
    if not found:
        return None
    start, end = int(found[1]) * 60 + int(found[2]), int(found[3]) * 60 + int(found[4])
    return (start, end) if start != end else None


def in_window(window: tuple[int, int] | None, at: float) -> bool:
    if window is None:
        return False
    local = time.localtime(at)
    minute, (start, end) = local.tm_hour * 60 + local.tm_min, window
    return start <= minute < end if start < end else minute >= start or minute < end


class SilentProgress:
    """The progress of a task with attentive notices: nothing is posted while it runs."""

    def current(self, text: str) -> None:
        return None

    async def step(self, line: str) -> None:
        return None

    async def finish(self, ok: bool) -> None:
        return None


class TelegramNotices:
    def __init__(self, bridge: Any):
        self._bridge = bridge
        self._warned = False

    def window(self) -> tuple[int, int] | None:
        raw = self._bridge.config.get("quiet_hours") or ""
        window = quiet_window(raw)
        if raw and window is None and not self._warned:
            self._warned = True
            logger.warning("Telegram quiet_hours %r is not HH:MM-HH:MM: no quiet hours", raw)
        return window

    def quiet_now(self) -> bool:
        return in_window(self.window(), self._bridge._clock())

    def quiet(self) -> AbstractContextManager:
        """Messages sent inside it arrive without a sound."""
        return quietly()

    def progress(self) -> SilentProgress:
        return SilentProgress()

    def compose(self, address: Any, report: str, changes: str, ok: bool, seconds: float) -> str:
        """The one end-of-task message: the time taken, the report, the code changes and the topic's link."""
        bridge = self._bridge
        seconds = int(seconds)
        head = msg("✅ Done in {seconds} s", seconds=seconds) if ok else msg("❌ Stopped after {seconds} s", seconds=seconds)
        thread = thread_of(address)
        link = bridge.topics.link(bridge.load_state(), thread) if bridge.topics.enabled and thread is not None else ""
        parts = [bridge.say(head), report.strip(), changes.strip(),
                 bridge.say(msg("Its topic: {link}", link=link)) if link else ""]
        return "\n\n".join(part for part in parts if part)

    async def finished(self, address: Any, text: str, attachments: list[dict]) -> None:
        """The end-of-task message now, or held for the digest during quiet hours."""
        if self.quiet_now():
            self._hold(text, attachments)
            return
        bridge = self._bridge
        with recording() as sent:
            await bridge.send_report(address, text)
        if sent and bridge.tasks().enabled:
            from engine.integrations.channels.telegram_quick import TASK

            step = bridge.say(msg("Continue"))
            await bridge.quick.offer(address, sent[-1], [("▶ " + step, TASK, step)])
        await bridge.send_cards(address, attachments)

    def _hold(self, text: str, attachments: list[dict]) -> None:
        state = self._bridge.load_state()
        kept = text if len(text) <= MAX_HELD_CHARS else text[:MAX_HELD_CHARS - 1].rstrip() + "…"
        held = list(state.held_notices or []) + [{"text": kept, "attachments": list(attachments or [])}]
        state.held_notices = held[-MAX_HELD:]
        self._bridge.save_state(state)
        logger.info("Telegram notice held for the end of the quiet hours (%d waiting)", len(state.held_notices))

    async def flush(self, state: Any) -> bool:
        """After the quiet hours: one digest of the held notices to the paired chat, then their files."""
        held = list(state.held_notices or [])
        if not held or self.quiet_now() or state.chat_id is None or getattr(self._bridge, "_api", None) is None:
            return False
        fresh = self._bridge.load_state()
        fresh.held_notices = []
        self._bridge.save_state(fresh)               # cleared first: a failing send never repeats the digest
        head = self._bridge.say(msg("🌙 While the quiet hours were on, {count} notices waited:", count=len(held)))
        await self._bridge.send_report(state.chat_id, head + "\n\n" + SEPARATOR.join(item.get("text") or "" for item in held))
        for item in held:
            await self._bridge.send_cards(state.chat_id, list(item.get("attachments") or []))
        return True
