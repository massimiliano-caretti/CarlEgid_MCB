"""
The single hint slot of a turn (TODO_LIST 1.0b: "one hint slot shared with RSN-2"): at most ONE short, optional hint
reaches the model, as the last line of the Intent note (engine/agents/intent/contract.py, contract.hint). The first
offer of a turn takes the slot; a later one is refused (never two hints, never a hint forced: the line says it is
optional). Sources: a method of the library (RSN-2), then a subtask experience (RSN-8): the precedence rule
(experience/retrieve.py PRECEDENCE, recorded as the exposure's slot_rule) is the order of the offers, the method
first; the ranker's choice (RSN-M4) later takes the same slot.
"""

from __future__ import annotations

from typing import Any

METHOD, EXPERIENCE = "method", "experience"
SOURCES = (METHOD, EXPERIENCE)
HINT_CHARS = 260                                # the note's line limit (contract.LINE_CHARS)
PREFIX = "Optional method hint (use it only if it fits): "


def offer(contract: Any, text: str, source: str) -> bool:
    """Puts the hint in the slot when it is free; False when taken, empty, or no contract."""
    text = " ".join(str(text or "").split())
    if contract is None or not text or source not in SOURCES or getattr(contract, "hint", ""):
        return False
    line = PREFIX + text
    contract.hint = line if len(line) <= HINT_CHARS else line[:HINT_CHARS - 3].rstrip() + "..."
    return True
