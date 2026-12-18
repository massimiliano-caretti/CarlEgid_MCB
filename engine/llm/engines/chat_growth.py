"""
A long chat's context growth, measured per chat and model, so a llama-server start covers the next turns too (RT-7,
engines.predict_context_growth, OFF by default; off = this module is never imported).

With llamacpp.context_for_speed the server's context follows the request: its need x HEADROOM_RATIO, plus the turn's
learned growth while a turn runs (turn_context.py, llamacpp.pin_turn_context). A chat that grows turn after turn
outgrows that context every few turns, and each time the server restarts larger (its slot saved and restored when the
build can, slot_state.py; a full re-read when not). Here every request's need is noted with its chat and turn; the
growth of the chat is the median of the differences between the largest need of consecutive turns (a compaction that
shrank it counts too), and a start inside a turn of that chat covers `turns` more turns of it. Fewer than MIN_DELTAS
measured differences, or a median that does not grow: nothing (the plan as before). The backend tries the plan with
the predicted growth first and, when attention and the KV cache do not fit with it, the plan without it
(server_lifecycle.py): the prediction never refuses a start.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any

MIN_DELTAS = 3                    # measured turn-to-turn differences before a chat's growth is predicted
TURNS_KEPT = 12                   # the newest turns per chat and model
MAX_CHATS = 256                   # (chat, model) pairs tracked (the oldest dropped)
MAX_TURNS = 8                     # engines.predict_growth_turns is kept within 1..MAX_TURNS


def median(values: list[int]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    return float(ordered[middle]) if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def predicted(maxima: list[int], turns: int) -> int:
    """Tokens the next `turns` turns are expected to add, from the largest need of each past turn (0: not known)."""
    deltas = [after - before for before, after in zip(maxima, maxima[1:])]
    if len(deltas) < MIN_DELTAS:
        return 0
    per_turn = median(deltas[-(TURNS_KEPT - 1):])
    return int(per_turn * max(1, min(MAX_TURNS, int(turns)))) if per_turn > 0 else 0


class ChatGrowth:
    """The largest need of each turn, per (chat, model)."""

    def __init__(self, turns: int = 3):
        self.turns = max(1, min(MAX_TURNS, int(turns or 1)))
        self._needs: OrderedDict[tuple[str, str], list[list[Any]]] = OrderedDict()

    def note(self, chat: str | None, turn: Any, model: str, need: int) -> None:
        """A request of `model` needs `need` tokens in a turn of `chat` (nothing without both)."""
        if not chat or turn is None or need <= 0:
            return
        key = (chat, model)
        turns = self._needs.pop(key, [])
        if turns and turns[-1][0] is turn:
            turns[-1][1] = max(turns[-1][1], int(need))
        else:
            turns.append([turn, int(need)])
            del turns[:-TURNS_KEPT]
        self._needs[key] = turns
        while len(self._needs) > MAX_CHATS:
            self._needs.popitem(last=False)

    def maxima(self, chat: str | None, model: str) -> list[int]:
        return [need for _, need in self._needs.get((chat or "", model), ())]

    def growth(self, chat: str | None, model: str) -> int:
        """Tokens a start for this chat should cover beyond its request's need (0: as before)."""
        return predicted(self.maxima(chat, model), self.turns) if chat else 0
