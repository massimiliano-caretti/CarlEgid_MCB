"""
What the owner says to CarlEgid from his companion window (the owner, 2026-11-21: "manca il pulsante del microfono"):
the page transcribes it and hands it here, the VS Code window that opened the companion takes it as a message of its
CarlEgid chat, and the answer comes back to the window through companion_feed.py, read aloud. Owner only
(engine/api/routes/devices/companion_feed.py).

One editor takes each request: the one that started listening last (the window whose face was clicked last), so two
VS Code windows never both answer it. Nothing is kept while no editor listens: ask() says so and the page tells him.

  ASKS          subscribe() an editor, unsubscribe(queue), ask(text) -> delivered (True: an editor got it)
  MAX_TEXT      one spoken request
"""

from __future__ import annotations

import asyncio

MAX_TEXT = 4000
MAX_EDITORS = 8


class CompanionAsks:
    def __init__(self) -> None:
        self._editors: list[asyncio.Queue] = []                 # in the order they started listening

    @property
    def editors(self) -> int:
        return len(self._editors)

    def subscribe(self) -> asyncio.Queue:
        """An editor starts listening; the oldest is dropped beyond MAX_EDITORS (it reconnects when it still lives)."""
        queue: asyncio.Queue = asyncio.Queue(maxsize=16)
        self._editors.append(queue)
        del self._editors[:-MAX_EDITORS]
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        if queue in self._editors:
            self._editors.remove(queue)

    def ask(self, text: str) -> bool:
        """The request to the editor that listened last; False when none listens (or the text is empty)."""
        text = str(text or "").strip()[:MAX_TEXT]
        if not text or not self._editors:
            return False
        queue = self._editors[-1]
        if queue.full():
            return False
        queue.put_nowait(text)
        return True


ASKS = CompanionAsks()
