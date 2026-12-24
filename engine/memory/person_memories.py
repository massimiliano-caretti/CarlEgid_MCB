"""
The framework's profile names are never people of the USER's life, and a person's home never becomes a place
(memory.skip_persons_as_relations, memory.persons_rule; the owner, 2026-11-06). Retired 2026-12-07: both off, CarlEgid
has no persons; kept one release for rollback.

Found live 2026-11-06 (a legacy profile's database): the owner asked the assistant to call another
profile now and chat a little, and the extractor saved that the user has a friend of that name he wants to call,
and "Partner name: <the profile>" (type user); for days they came back as his friend and his partner. The same afternoon
a lunch "vicino casa di <a relative>" became "User had lunch at a small restaurant near <the relative>": a person turned
into a place.

THE CHECK (persons_as_relations, deterministic, before saving)
  An item is dropped when it names a profile of the framework (engine/core/persons.py everyone(): now the Entity, by
  first or full name) next to a relation word of a person's life (friend, partner, girlfriend, sister, amica, fidanzata,
  moglie ... within RELATION_WORDS words), unless the relation is the profile's own: framed as another person's ("amica
  di <N>", "<N>'s friend", "her friend", "la sua amica") or as the assistant's. The user's own words keep it ("la mia
  amica <N>": a human of his life who shares the name).
THE REWRITE (home_place): moved to engine/memory/home_place.py behind memory.home_place (2026-12-07); re-exported.
THE RULE (persons_rule, the prompt): the profile names, and the same two rules.
"""

from __future__ import annotations

import re

from engine.core import persons
from engine.memory.home_place import home_place  # noqa: F401 -- re-exported (memory.home_place since 2026-12-07)

RELATION = (r"friend|partner|girlfriend|boyfriend|fianc[ée]e?|wife|husband|spouse|sister|brother|mother|father|"
            r"daughter|son|relative|cousin|aunt|uncle|amic[oaie]|fidanzat[oaie]|compagn[oaie]|ragazz[oaie]|moglie|"
            r"marito|sorell[ae]|fratell[oi]|madre|padre|mamma|pap[àa]|figli[oaie]|parent[ei]|cugin[oaie]|zi[oaie]")
RELATION_WORDS = 6
HERS = (r"(?:her|his|its|the assistant's|sua|suo|la sua|il suo|dell'assistente|of the assistant)\s+(?:own\s+)?"
        r"(?:{relation})")
WORD = re.compile(r"[\wÀ-ÿ']+")
FRIEND_EXAMPLE = "Friend"            # the rule's example friend (the earlier layout's default second profile's name)
RULE = ("\nThese names belong to the assistant's own profiles in this program, not to people of the user's life: "
        "{names}. Never save one of them as the user's friend, partner or relative; what the user asks of them is "
        "about the assistant (e.g. \"the user asked {main} to talk with her friend {friend}\"). \"casa di X\" / \"X's home\" is "
        "the home of the person X: never write X as a place (\"near X's home\", not \"near X\").")


def synthetic_names() -> list[str]:
    """The first and full name of everyone of the framework (persons.everyone(): the Entity)."""
    found: list[str] = []
    for who in persons.everyone():
        for value in (who.full_name, who.first_name):
            text = " ".join(str(value or "").split())
            if len(text) >= 3 and text not in found:
                found.append(text)
    return found


def persons_rule() -> str:
    names = synthetic_names()
    if not names:
        return ""
    return RULE.format(names=", ".join(names), main=persons.name(), friend=FRIEND_EXAMPLE)


def _his_own(name: str, user_text: str) -> bool:
    """His own words name a human of his life with that name ("la mia amica <N>", "my sister <N>")."""
    return bool(re.search(rf"\b(?:mia|mio|my|la mia|il mio)\s+(?:{RELATION})\s+(?:\w+\s+)?{re.escape(name)}\b",
                          user_text or "", re.IGNORECASE))


def _hers(text: str, names: list[str]) -> bool:
    """The relation is the profile's own ("amica di <N>", "<N>'s friend", "her friend")."""
    others = "|".join(re.escape(name) for name in names)
    return bool(re.search(rf"\b(?:{RELATION})\s+(?:di|of|dell[a'])\s*(?:{others})\b|\b(?:{others})'s\s+(?:{RELATION})\b|"
                          + HERS.format(relation=RELATION), text, re.IGNORECASE))


def persons_as_relations(item: dict, user_text: str) -> str:
    """Why this item makes a profile someone of the user's life ("" when it may be saved)."""
    text = f"{item.get('name') or ''} {item.get('description') or ''} {item.get('content') or ''}".replace("-", " ")
    names = synthetic_names()
    if not names or _hers(text, names):
        return ""
    words = [word.lower() for word in WORD.findall(text)]
    for name in names:
        parts = name.lower().split()
        if _his_own(name, user_text):
            continue
        for index in range(len(words) - len(parts) + 1):
            if words[index:index + len(parts)] != parts:
                continue
            near = words[max(0, index - RELATION_WORDS):index + len(parts) + RELATION_WORDS]
            if any(re.fullmatch(RELATION, word) for word in near):
                return f"{name} is a profile of the framework, not someone of the user's life"
    return ""


__all__ = ["home_place", "persons_as_relations", "persons_rule", "synthetic_names"]
