"""
A trip spoken of as still ahead when the person is home again (live 2026-11-02, Telegram: "ho continuato a pensare al
tuo viaggio", "domani parliamo del piano per il ritorno", two days after he came back). When the turn's note says he is
home (where_now: "home from <day>") and neither his message nor the two before it speak of travelling, a sentence of
the answer about his trip, his departure or his return is not said as ahead: one rewrite, then the sentence goes.
"""

from __future__ import annotations

import re
from typing import Any

from engine.agents.loop.owner_state_check import PARTS, without_claims

HOME = re.compile(r"\(home from (\d{4}-\d{2}-\d{2})\)")
NOTE = ('[Trip over] "{sentence}" speaks of the person\'s trip as still ahead, but he is home since {day}: the trip '
        "is over. Write the answer again without it, or ask him.")
# Multilingual data: his trip, departure or return
TRIP = re.compile(r"(?<!\w)(?:(?:tuo|il|del|al)\s+(?:prossimo\s+)?viaggio|(?:la\s+|tua\s+)partenza|(?:il\s+|tuo\s+|per\s+il\s+)"
                  r"ritorno|partire|your\s+(?:trip|journey|departure|return)|the\s+trip)(?!\w)", re.IGNORECASE)
HE_TRAVELS = re.compile(r"(?<!\w)(?:viagg\w*|(?:ri)?part\w*|ritorn\w*|torn\w*|trip|travel\w*|flight|volo|treno|aereo\w*|"
                        r"stazione|valigi\w*)(?!\w)", re.IGNORECASE)


def claims(loop: Any, text: str) -> tuple[list[str], str]:
    """The sentences that speak of his trip as ahead and the day he came home ([], "" = none)."""
    from engine.agents.loop.harness_announced import request_of

    config = getattr(loop, "_config", None)
    if getattr(config, "coding", True) or not text:
        return [], ""
    home = HOME.search(str(getattr(loop, "_turn_note", "") or ""))
    if home is None:
        return [], ""
    turn = getattr(getattr(loop, "_ctx", None), "delegation", None)
    if HE_TRAVELS.search("\n".join([request_of(loop), *(getattr(turn, "earlier", None) or [])])):
        return [], ""
    parts = (part.strip() for part in PARTS.split(text)[::2])
    return [part for part in parts if TRIP.search(part)], home.group(1)


def note(sentences: list[str], day: str) -> str:
    return NOTE.format(sentence=sentences[0].replace('"', "'")[:160], day=day)


__all__ = ["claims", "note", "without_claims"]
