"""
Someone's home never becomes a place in a memory (memory.home_place).

Found live 2026-11-06: a lunch "vicino casa di <a relative>" was saved as "User had lunch at a small restaurant near
<the relative>": a person turned into a place. Until 2026-12-07 this was part of the legacy persons check
(person_memories.py); it is generic, so it lives here behind its own switch.

THE REWRITE (home_place, deterministic, before saving)
  When the user's message says "casa di X" / "X's home" (X a capitalised name), an item's "near X" / "vicino a X" /
  "at X" becomes "near X's home" / "vicino a casa di X": X stays a person.
THE RULE (RULE, the extraction prompt): the same, said to the extractor.
"""

from __future__ import annotations

import re

HOME = re.compile(r"\b(?:casa|home|house)\s+(?:di|of)\s+([A-ZÀ-Ý][a-zà-ÿ]{2,})|\b([A-ZÀ-Ý][a-zà-ÿ]{2,})'s\s+(?:home|house)")
RULE = ("\n\"casa di X\" / \"X's home\" is the home of the person X: never write X as a place (\"near X's home\", not "
        "\"near X\").")


def home_place(item: dict, user_text: str) -> list[tuple[str, str]]:
    """'near X' -> 'near X's home' when the message spoke of X's home; the changes made ([] when none)."""
    owners = {first or second for first, second in HOME.findall(user_text or "")}
    changed: list[tuple[str, str]] = []
    for owner in sorted(owner for owner in owners if owner):
        name = re.escape(owner)
        rules = ((rf"\b(near|at|by|close to)\s+{name}\b(?!'s|\s+(?:home|house))", rf"\1 {owner}'s home"),
                 (rf"\b(vicino a|presso|accanto a)\s+{name}\b", rf"\1 casa di {owner}"))
        for field in ("content", "description"):
            value = str(item.get(field) or "")
            for pattern, replacement in rules:
                value, count = re.subn(pattern, replacement, value, flags=re.IGNORECASE)
                if count:
                    changed.append((owner, field))
            item[field] = value
    return changed


__all__ = ["HOME", "RULE", "home_place"]
