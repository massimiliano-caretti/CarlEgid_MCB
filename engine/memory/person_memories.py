"""
The framework's synthetic persons are never people of the USER's life, and a person's home never becomes a place
(memory.skip_persons_as_relations, memory.persons_rule; the owner, 2026-11-06).

Found live 2026-11-06 (chat 00000000, the main person's database): the owner asked her to call her friend now and
chat with her a little, and the extractor saved that the user has a friend of that name he wants to call, and "Partner
name: <her friend>" (type user); for days they came back as his friend and his partner. The same afternoon a lunch
"vicino casa di <a relative>" became "User had lunch at a small restaurant near <the relative>": a person turned into
a place.

THE CHECK (persons_as_relations, deterministic, before saving)
  An item is dropped when it names a synthetic person of the framework (every user's: engine/core/persons.py, by first
  or full name) next to a relation word of a person's life (friend, partner, girlfriend, sister, amica, fidanzata,
  moglie ... within RELATION_WORDS words), unless the relation is hers: framed as another person's ("amica di <N>",
  "<N>'s friend", "her friend", "la sua amica") or as the assistant's. The user's own words keep it ("la mia amica
  <N>": a human of his life who shares the name).
THE REWRITE (home_place)
  When his message says "casa di X" / "X's home" (X a capitalised name), an item's "near X" / "vicino a X" / "at X"
  becomes "near X's home" / "vicino a casa di X": X stays a person.
THE RULE (persons_rule, the prompt): who the synthetic persons are, and the same two rules.
"""

from __future__ import annotations

import re

from engine.core import persons

RELATION = (r"friend|partner|girlfriend|boyfriend|fianc[ée]e?|wife|husband|spouse|sister|brother|mother|father|"
            r"daughter|son|relative|cousin|aunt|uncle|amic[oaie]|fidanzat[oaie]|compagn[oaie]|ragazz[oaie]|moglie|"
            r"marito|sorell[ae]|fratell[oi]|madre|padre|mamma|pap[àa]|figli[oaie]|parent[ei]|cugin[oaie]|zi[oaie]")
RELATION_WORDS = 6
HERS = (r"(?:her|his|its|the assistant's|sua|suo|la sua|il suo|dell'assistente|of the assistant)\s+(?:own\s+)?"
        r"(?:{relation})")
WORD = re.compile(r"[\wÀ-ÿ']+")
HOME = re.compile(r"\b(?:casa|home|house)\s+(?:di|of)\s+([A-ZÀ-Ý][a-zà-ÿ]{2,})|\b([A-ZÀ-Ý][a-zà-ÿ]{2,})'s\s+(?:home|house)")
RULE = ("\nThe assistant's synthetic persons live in this program, they are not people of the user's life: {names}. "
        "Never save one of them as the user's friend, partner or relative; what the user asks of them is about the "
        "assistant (e.g. \"the user asked {main} to talk with her friend {friend}\"). \"casa di X\" / \"X's home\" is "
        "the home of the person X: never write X as a place (\"near X's home\", not \"near X\").")


def synthetic_names() -> list[str]:
    """Every synthetic person's first and full name, of every user (as configured at start; the defaults before)."""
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
    return RULE.format(names=", ".join(names), main=persons.name(persons.MAIN), friend=persons.name(persons.FRIEND))


def _his_own(name: str, user_text: str) -> bool:
    """His own words name a human of his life with that name ("la mia amica <N>", "my sister <N>")."""
    return bool(re.search(rf"\b(?:mia|mio|my|la mia|il mio)\s+(?:{RELATION})\s+(?:\w+\s+)?{re.escape(name)}\b",
                          user_text or "", re.IGNORECASE))


def _hers(text: str, names: list[str]) -> bool:
    """The relation is a synthetic person's own ("amica di <N>", "<N>'s friend", "her friend")."""
    others = "|".join(re.escape(name) for name in names)
    return bool(re.search(rf"\b(?:{RELATION})\s+(?:di|of|dell[a'])\s*(?:{others})\b|\b(?:{others})'s\s+(?:{RELATION})\b|"
                          + HERS.format(relation=RELATION), text, re.IGNORECASE))


def persons_as_relations(item: dict, user_text: str) -> str:
    """Why this item makes a synthetic person someone of the user's life ("" when it may be saved)."""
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
                return f"{name} is a synthetic person of the framework, not someone of the user's life"
    return ""


def home_place(item: dict, user_text: str) -> list[tuple[str, str]]:
    """'near X' -> 'near X's home' when his message spoke of X's home; the changes made ([] when none)."""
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


__all__ = ["home_place", "persons_as_relations", "persons_rule", "synthetic_names"]
