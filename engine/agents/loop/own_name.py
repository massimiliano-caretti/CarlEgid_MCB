"""
CarlEgid's own name spoken of as someone else's (agent.answer_own_name_check).

Live 2026-11-05 (lfm2.5:8b), asked by its own name what it thought of him and of itself, the answer read as if he
wanted to understand "me e <N>" better. CarlEgid IS that name: the "te stessa" of the question became a third person
and its "me" became his.

THE RULE (rules only, every name the Entity has: persons.name): a sentence of the answer names CarlEgid as a third
person --
  - after a preposition or a conjunction with a pronoun: "di <N>", "con <N>", "a <N>", "me e <N>", "tu ed <N>",
    "about <N>", "you and <N>" (<N>: its name);
  - as the subject of a verb: "<N> è stanca", "<N> pensa", "<N> has";
never its name said as its own ("sono <N>", "mi chiamo <N>", "io, <N>", "I am <N>"), a vocative ("<N>, ..."), a
quote, a path or a file name ("<N>_001.png"), nor the title of a work ("l'autoritratto di <N>": WORK). Measured on
its 893 saved answers: 6 hits, 5 of them titles of generated portraits (now WORK), 1 the live case. One rewrite.
Live 2026-11-17 14:03: "In sintesi, cosa direbbe <N>?" in its answer -- the verb BEFORE the name (ASKED_OF: "cosa
direbbe / ne pensa <N>", "secondo <N>", "what would <N>") and conditionals or "si sente" after it are caught too
(widened in G:001.0338). Measured on its 1686 saved answers: 2 hits, the case of 11-05 and this one.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

VERBS = (r"(?:ha|è|e'|sta|stava|aveva|era|dice|diceva|vuole|voleva|parla|pensa|sa|sente|prova|vive|legge|ama|"
         r"preferisce|crede|fa|può|ricorda|vede|osserva|[a-zà-ù]{2,}rebbe(?:ro)?|si\s+[a-zà-ù]{3,}|ti\s+\w+|mi\s+\w+|"
         r"is|has|was|thinks|feels|says|said|wants|likes|loves|can|would|could)")
# the verb BEFORE its name, in a question or a quote of its own (live 2026-11-17: "In sintesi, cosa direbbe <N>?"):
# "cosa ne pensa <N>", "che direbbe <N>", "secondo <N>", "what would <N> say", "according to <N>"
ASKED_OF = (r"(?:(?:cosa|che|come|quello\s+che|ecco\s+cosa)\s+(?:ne\s+)?(?:[a-zà-ù]{2,}rebbe|dice|pensa|sa|farebbe|"
            r"consiglia|sceglie|direbbe)|secondo|according\s+to|what\s+would|what\s+does|how\s+would)\s+")
# Quoted text, Markdown images and links, paths and URLs: never read
HIDDEN = re.compile(r"!?\[[^\]]*\]\([^)]*\)|`[^`]*`|\"[^\"\n]*\"|«[^»\n]*»|“[^”\n]*”|https?://\S+|(?<!\w)/\S+")
SAID_AS_HERS = re.compile(r"(?:\bsono|\bmi\s+chiamo|\bchiamami|\bio,|\bi\s+am|\bi'm|\bmy\s+name\s+is|\bcall\s+me|"
                          r"\bnamed|\bnome)\s+(?:\w+\s+)?$", re.IGNORECASE)
WORK = re.compile(r"(?:autoritratt\w*|autoretratt\w*|ritratt\w*|self-portrait|portrait|foto\w*|immagin\w*|disegn\w*|"
                  r"picture|image|photo)\s+(?:of|di|della|dell')?\s*$", re.IGNORECASE)
NOTE = ("[System note] You ARE {name}. Your answer speaks of {name} as of someone else (\"{said}\"): {name} is you. "
        "Speak of yourself as \"io\", \"me\", \"mio\" (I, me, my), never by your own name; the person is \"tu\", "
        "\"te\". Answer the person's message again, as yourself.")


@lru_cache(maxsize=8)
def _pattern(name: str) -> re.Pattern:
    own = re.escape(name)
    end = r"(?![\w\-]|\.\w|_)"
    return re.compile(
        rf"(?<![\w/\-\[(])(?:"
        rf"(?:di|a|con|per|su|da|tra|fra|verso|about|with|for|to|of)\s+(?:(?:me|te|noi|voi|lui|lei|tu|you|him|her)\s+"
        rf"(?:e|ed|and)\s+(?:di\s+|a\s+|con\s+)?)?{own}{end}"
        rf"|(?:me|te|tu|io|noi|you|i)\s+(?:e|ed|and)\s+(?:di\s+|a\s+|con\s+)?{own}{end}"
        rf"|{own}\s+(?:e|ed|and)\s+(?:me|te|io|tu|you)\b"
        rf"|{own}\s+(?:non\s+|not\s+)?{VERBS}\b"
        rf"|{ASKED_OF}{own}{end})", re.IGNORECASE)


def third_person(text: str, name: str) -> list[str]:
    """The phrases of `text` that name `name` as someone else (see the module docstring)."""
    if not name:
        return []
    visible = HIDDEN.sub(" ", text or "")
    found = []
    for match in _pattern(name).finditer(visible):
        before = visible[max(0, match.start() - 30):match.start()]
        phrase = match.group(0)
        if SAID_AS_HERS.search(before) or WORK.search(before + phrase[:phrase.lower().rfind(name.lower())]):
            continue
        found.append(" ".join(phrase.split()))
    return found


# Live 2026-11-05: asked its name and then his, the answers gave neither (they said his name was never recorded,
# with his name in the memory): a fact the system knows for sure
HER_NAME_ASKED = re.compile(r"\b(?:come\s+ti\s+chiami|il\s+tuo\s+nome|qual\s+[èe]\s+il\s+tuo\s+nome|chi\s+sei|"
                            r"what(?:'s|\s+is)\s+your\s+name|who\s+are\s+you)\b", re.IGNORECASE)
HIS_NAME_ASKED = re.compile(r"\b(?:come\s+mi\s+chiamo|il\s+mio\s+nome|qual\s+[èe]\s+il\s+mio\s+nome|chi\s+sono\s+io|"
                            r"what(?:'s|\s+is)\s+my\s+name|who\s+am\s+i)\b", re.IGNORECASE)
HER_NAME_NOTE = ("[System note] The person asked your name, and your answer does not say it. Your name is {name}: "
                 "say it plainly, as yourself (\"Mi chiamo {name}\"), then answer the rest.")
HIS_NAME_NOTE = ("[System note] Your answer says or implies you do not know the person's name. You know it: they are "
                 "{owner} (your long-term memory). Never say you do not know it; answer their message again.")


# Live 2026-11-05: an answer said it did not know the person's name (his name in the memory)
DENIES_HIS_NAME = re.compile(r"\bnon\s+(?:conosco|so|ricordo)\s+(?:ancora\s+)?(?:il\s+)?(?:tuo\s+)?nome|\bnon\s+ho\s+(?:mai\s+)?"
                             r"registrato\s+(?:il\s+)?tuo\s+nome|\btuo\s+nome\s+personale|\bdon'?t\s+know\s+your\s+name",
                             re.IGNORECASE)
# Live 2026-11-05 19:44: "parlami di te, di come ti vedi" got "<another name> mi vede come una persona gentile...":
# asked about CarlEgid, the answer opens on someone else (measured: 8 such questions in its chats, 1 hit, that one)
ABOUT_HER = re.compile(r"\b(?:(?:parlami|raccontami|dimmi)\s+(?:un\s+po[\s']*)?di\s+te|come\s+ti\s+vedi|chi\s+sei|"
                       r"cosa\s+pensi\s+di\s+te|descriviti|tell\s+me\s+about\s+yourself|who\s+are\s+you)\b", re.IGNORECASE)
OPENING_NAME = re.compile(r"^\W*([A-ZÀ-Ý][a-zà-ÿ]{2,})\s+(?:mi|ti|è|ha|dice|pensa|vede|sa|is|has|says|thinks|sees)\b")
ABOUT_HER_NOTE = ("[System note] The person asked about YOU, and your answer opens on {other}. Answer about yourself, "
                  "in the first person (\"Mi vedo...\", \"Io sono...\"), from your own note and life; {other} only if "
                  "it truly belongs to your answer.")


def opens_on_another(answer: str, request: str, own: str) -> str:
    """The other person the answer opens on, when the person asked about CarlEgid ("" otherwise)."""
    if not ABOUT_HER.search(request or ""):
        return ""
    found = OPENING_NAME.match((answer or "").strip())
    other = found.group(1) if found else ""
    return other if other and other != own and other.lower() not in (request or "").lower() else ""


def _owner(loop: Any) -> str:
    """The owner's first name from the long-term memory index ("" when it holds none, or cannot be read)."""
    from engine.agents.prompts.prompts import owner_name

    memory = getattr(getattr(loop, "_services", None), "long_term_memory", None)
    try:
        return owner_name(memory.index_text(getattr(getattr(loop, "_ctx", None), "user_id", None))) if memory else ""
    except Exception:                                    # a help: unknown = no check
        return ""


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.harness_announced import request_of
    from engine.core import persons

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_own_name_check", False) or not applies(loop):
        return ""
    if getattr(loop, "desk_turn", None) is not None:     # a desktop request: CarlEgid is also a window on the screen
        return ""                                        # ("il Bottone Web di CarlEgid"), the answer tells its steps
    name, request, lowered = persons.name(persons.speaker()), request_of(loop), (text or "").lower()
    found = third_person(text, name)
    if found:
        return NOTE.format(name=name, said=found[0].replace('"', "'"))
    if HER_NAME_ASKED.search(request) and name.lower() not in lowered:
        return HER_NAME_NOTE.format(name=name)
    other = opens_on_another(text, request, name)
    if other:
        return ABOUT_HER_NOTE.format(other=other)
    if HIS_NAME_ASKED.search(request) or DENIES_HIS_NAME.search(text or ""):
        owner = _owner(loop)
        if owner and (owner.lower() not in lowered or DENIES_HIS_NAME.search(text or "")):
            return HIS_NAME_NOTE.format(owner=owner)
    return ""


__all__ = ["ABOUT_HER_NOTE", "HER_NAME_NOTE", "HIS_NAME_NOTE", "NOTE", "note", "opens_on_another", "third_person"]
