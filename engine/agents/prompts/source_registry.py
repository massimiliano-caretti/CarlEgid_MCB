"""
Web sources consulted during a turn, numbered in a stable way.

The web tools register every page found or read and show the model its
number ([3] Title - URL). The model cites the sources with that number in the text
("...according to ISTAT [3]"); at the end of the turn the cited sources (or, if it cites
none, the pages actually read) are attached to the answer and the interface shows them
as clickable pills linked to the numbers in the text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

MAX_SOURCES_SHOWN = 8
CITATION = re.compile(r"\[(\d{1,3})\]")


@dataclass
class Source:
    number: int
    url: str
    title: str
    read: bool = False            # the page was actually read (it did not just appear in a search)


@dataclass
class TurnSources:
    sources: dict[str, Source] = field(default_factory=dict)

    def register(self, url: str, title: str = "", read: bool = False) -> int:
        """Number of the source (the same URL always has the same number within the turn)."""
        key = url.strip().rstrip("/")
        source = self.sources.get(key)
        if source is None:
            source = self.sources[key] = Source(len(self.sources) + 1, url.strip(), " ".join((title or "").split())[:160])
        if title and not source.title:
            source.title = " ".join(title.split())[:160]
        source.read = source.read or read
        return source.number

    def for_answer(self, answer: str) -> list[dict]:
        """Sources to show under the answer: those cited with [n]; otherwise the pages that were read."""
        cited = {int(n) for n in CITATION.findall(answer or "")}
        chosen = [s for s in self.sources.values() if s.number in cited] or [s for s in self.sources.values() if s.read]
        return [{"n": s.number, "url": s.url, "title": s.title or urlsplit(s.url).netloc, "domain": urlsplit(s.url).netloc}
                for s in sorted(chosen, key=lambda s: s.number)[:MAX_SOURCES_SHOWN]]


class SourceRegistry:
    """Sources of the current turn, per chat (shared with the specialist agents of the same chat)."""

    def __init__(self):
        self._turns: dict[str, TurnSources] = {}

    def begin_turn(self, conversation_id: str) -> TurnSources:
        self._turns[conversation_id] = TurnSources()
        return self._turns[conversation_id]

    def for_conversation(self, conversation_id: str) -> TurnSources:
        return self._turns.setdefault(conversation_id, TurnSources())

    def end_turn(self, conversation_id: str) -> None:
        self._turns.pop(conversation_id, None)
