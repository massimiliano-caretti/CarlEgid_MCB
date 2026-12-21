"""
One summary update at a time per chat (PERF-1b).

After every turn the chat runner updates the chat's progressive summary in the background (fold what left the window,
prepare the summary of the next cut: post_turn._update_summary). Measured offline (2026-12-21): the update after a
turn started while the one before it was still folding the same chat (the first update of a long chat folds hundreds
of messages): both read and wrote the stored (summary, covered_seq) side by side, and the later prediction of the next
cut could be overwritten by the earlier, older one.

Here the updates of one chat run one after the other, in the order they were asked. A newer request supersedes an older
one still WAITING (same chat and model): the newer one reads the history, the window and the stored summary when it
runs, so it folds everything the older one would have folded and prepares the next cut from fresher inputs; the older
one is not run. A request already running is never stopped. Updates of different chats never wait for each other.
"""

from __future__ import annotations

import asyncio
from typing import Awaitable, Callable


class SummaryUpdates:
    def __init__(self):
        # chat -> (lock, its loop, requests waiting or running); dropped when nobody holds or waits for it
        self._chats: dict[str, list] = {}
        # (chat, model) -> ticket of the newest request
        self._latest: dict[tuple[str, str], int] = {}
        self._tickets = 0
        self.superseded = 0            # requests not run: a newer one of the same chat and model came (diagnostics)
        self.waited = 0                # requests that waited for an update of the same chat (diagnostics)

    async def run(self, chat: str, model: str, job: Callable[[], Awaitable]) -> bool:
        """Runs job() when no other update of `chat` runs, unless a newer request of `chat` and `model` came
        meanwhile (then nothing: False)."""
        self._tickets += 1
        ticket = self._tickets
        key = (chat, model)
        self._latest[key] = ticket
        loop = asyncio.get_running_loop()
        entry = self._chats.get(chat)
        if entry is None or entry[1] is not loop:          # a lock belongs to one event loop (tests run several)
            entry = self._chats[chat] = [asyncio.Lock(), loop, 0]
        lock = entry[0]
        entry[2] += 1
        if lock.locked():
            self.waited += 1
        try:
            async with lock:
                if self._latest.get(key) != ticket:
                    self.superseded += 1
                    return False
                await job()
                return True
        finally:
            entry[2] -= 1
            if not entry[2] and self._chats.get(chat) is entry:          # nothing waits: the chat is forgotten
                del self._chats[chat]
                for done in [known for known in self._latest if known[0] == chat]:
                    del self._latest[done]

    def running(self, chat: str) -> bool:
        """True while an update of `chat` runs or waits (diagnostics, tests)."""
        return chat in self._chats
