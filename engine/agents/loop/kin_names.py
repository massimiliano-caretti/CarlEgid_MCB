"""
The person's people named with the wrong relation (agent.answer_kin_check).

Live 2026-11-03 (chat 00000000, lfm2.5:8b): he had written "viene mia sorella <A>" in the morning and "siamo qui con la
mia compagna <B>" at night; the answer was "insieme a te e tua sorella <B>", and after his "mia sorella si chiama <A>,
<B> è la mia ragazza" again "con tua sorella <A>" in a sentence that put her on the trip. A small model with a long
chat swaps the names of the people around him.

learned(texts): from the person's own messages of the chat, oldest first, each relation's latest name ("mia sorella
<A>", "<B> è la mia ragazza", "mia sorella si chiama <A>"): a later message corrects an earlier one. Synonyms share a
relation (compagna, ragazza, fidanzata, partner). wrong(answer, people): the answer's "tua sorella <B>" whose name is
not the one he gave for that relation, with what he said instead. At most one rewrite naming them (answer_gates.py).
"""

from __future__ import annotations

import re
from typing import Any

from engine.storage.conversation_store.turn_snapshot import chat_messages

GROUPS = {
    "sister": ("sorella", "sister"), "brother": ("fratello", "brother"),
    "mother": ("madre", "mamma", "mother", "mom", "mum"), "father": ("padre", "papà", "babbo", "father", "dad"),
    "partner": ("compagna", "compagno", "ragazza", "ragazzo", "fidanzata", "fidanzato", "partner", "girlfriend",
                "boyfriend"),
    "spouse": ("moglie", "marito", "wife", "husband"), "daughter": ("figlia", "daughter"), "son": ("figlio", "son"),
    "cousin": ("cugina", "cugino", "cousin"), "aunt": ("zia", "aunt"), "uncle": ("zio", "uncle"),
    "grandmother": ("nonna", "grandmother", "grandma"), "grandfather": ("nonno", "grandfather", "grandpa"),
}
GROUP_OF = {word: group for group, words in GROUPS.items() for word in words}
WORDS = "|".join(sorted(GROUP_OF, key=len, reverse=True))
NAME = r"[A-Z][A-Za-zà-ÿ'’]{1,20}"
NOT_NAME = frozenset({"Sì", "Si", "No", "Ok", "Ciao", "Che", "Come", "Quando", "Dove", "Perché", "Oggi", "Domani",
                      "Stasera", "Ieri", "Lui", "Lei", "The", "And", "But", "Is", "E", "Ma", "Poi", "Anche"})
HIS = (re.compile(rf"\b(?:la\s+|il\s+)?(?:mia|mio|my)\s+(?P<rel>{WORDS})\s+(?:si\s+chiama\s+|is\s+(?:called\s+)?|,\s*)?"
                  rf"(?P<name>{NAME})", re.IGNORECASE),
       re.compile(rf"(?P<name>{NAME})\s*,?\s+(?:(?:è|e'|é|is)\s+)?(?:la\s+|il\s+)?(?:mia|mio|my)\s+(?P<rel>{WORDS})\b",
                  re.IGNORECASE))
HERS = re.compile(rf"\b(?:la\s+|il\s+|alla\s+|con\s+)?(?:tua|tuo|your)\s+(?P<rel>{WORDS})\s+(?P<name>{NAME})",
                  re.IGNORECASE)
RECENT = 300
MAX_NAMED = 3
NOTE = ("[System note] Your answer gives a person of theirs the wrong name: {pairs}. Use the names the person gave you, "
        "and say only what they told you of these people. Write the answer again.")


def _name(text: str) -> str:
    return text[:1].upper() + text[1:].lower()


def learned(texts: list[str]) -> dict[str, str]:
    """{relation group: name} from the person's messages, oldest first (the latest wins)."""
    people: dict[str, str] = {}
    for text in texts:
        found = []
        for pattern in HIS:
            for match in pattern.finditer(str(text or "")):
                name = _name(match.group("name"))
                if match.group("name")[:1].isupper() and name not in NOT_NAME:
                    found.append((match.start(), GROUP_OF[match.group("rel").lower()], name))
        for _, group, name in sorted(found):
            people[group] = name
    return people


def wrong(answer: str, people: dict[str, str]) -> list[str]:
    """'tua sorella <B>' (their sister is <A>; <B> is their partner) for each pair the person's words contradict."""
    names = {name: group for group, name in people.items()}
    out: dict[str, None] = {}
    for match in HERS.finditer(str(answer or "")):
        group, name = GROUP_OF[match.group("rel").lower()], _name(match.group("name"))
        if name in NOT_NAME or group not in people or people[group] == name:
            continue
        said = f"their {group} is {people[group]}"
        if name in names:
            said += f"; {name} is their {names[name]}"
        out[f'"{" ".join(match.group(0).split())}" ({said})'] = None
    return list(out)


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.memory.correction_learner import clean_user_text

    services = getattr(loop, "_services", None)
    agent = getattr(getattr(services, "settings", None), "agent", None)
    if not getattr(agent, "answer_kin_check", False) or not applies(loop) or not HERS.search(text or ""):
        return ""
    try:
        conversation = getattr(getattr(loop, "_ctx", None), "conversation_id", None)
        messages = chat_messages(services, conversation)[-RECENT:] if conversation else []
    except Exception:                                   # a help: never a reason to fail the turn
        return ""
    request = clean_user_text(str(getattr(loop, "echo_request", "") or ""))
    texts = [clean_user_text(str(m.get("content") or "")) for m in messages if m.get("role") == "user"] + [request]
    pairs = wrong(text, learned(texts))
    return NOTE.format(pairs="; ".join(pairs[:MAX_NAMED])) if pairs else ""


__all__ = ["NOTE", "learned", "note", "wrong"]
