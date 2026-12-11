"""
R26.5: the person a teller works for, however he is named (the owner, 2026-11-13: a first name, its short
form, "la persona per cui lavori", "il tuo proprietario", "chi ti ha creata", and every name used for him). Pure
rules, no I/O, no model; its switch went with the retired personality settings.

    learn(text, aliases) -> [form]    the forms of HIS name a teller uses in one message: his account names
                                      (owner_name.owner_aliases) when said, a name set beside a role phrase ("la
                                      persona per cui lavoro, Massi", "chi mi segue è Max"), a usual short form of his
                                      first name said alone ("Max", never "Max Weber" or "Maxus")
    recall(forms) -> regex            what, in a later message, names him again: the role phrases, every form known,
                                      the usual short forms of his first name

Every name kept is a name the teller used (their own records, never a guess from outside): a short form counts
only beside a role phrase or as a known hypocorism of his first name followed by no other surname (a second "Max"
with a surname of his own is someone else). Agnostic: any owner, any teller.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable

# the person someone works for / owns them / created them, in every grammatical person (it, en, es, fr, de)
ROLES = (r"la persona per cui lavor(?:o|i|a|iamo|ano)|(?:il\s+)?(?:mio|tuo|suo|nostro|vostro)\s+(?:proprietario|creatore)|"
         r"il proprietario di \w+|chi (?:mi|ti|l'|la|ci|vi|le) ha (?:creat[oaie]|fatt[oaie])|"
         r"the person (?:i|you|she|he|we|they) works? for|(?:my|your|her|his|our) (?:owner|creator)|"
         r"(?:the one )?who (?:created|made) (?:me|you|her|us)|"
         r"la persona para (?:la que|quien) trabaj(?:o|as|a)|(?:mi|tu|su) (?:due[ñn]o|propietario|creador)|"
         r"quien (?:me|te|la) cre[oó]|la personne pour qui (?:je travaille|tu travailles|elle travaille)|"
         r"(?:mon|ton|son) (?:propri[ée]taire|cr[ée]ateur)|die Person,? f[üu]r die (?:ich|du|sie) arbeite(?:st|t)?|"
         r"(?:mein|dein|ihr) (?:Besitzer|Sch[öo]pfer)")
_NAME = r"[A-Z][a-zà-ÿ]{1,}(?:\s+[A-Z][A-Za-zà-ÿ]{1,})?"
# a name set beside a role phrase: "ROLE, NAME" / "NAME, ROLE" / "chi mi segue è NAME" / "lavoro per NAME"
_BESIDE = re.compile(rf"(?i:{ROLES})\s*[,:(–-]\s*(?P<a>{_NAME})|"
                     rf"(?P<b>{_NAME})\s*[,(–-]\s*(?i:{ROLES})\s*(?:[,.;:)!?]|$)|"     # an apposition, never a vocative"
                     rf"(?i:chi mi segue|il mio lavoro è per|lavoro per|i work for|trabajo para|je travaille pour|"
                     rf"ich arbeite f[üu]r)\s+(?:è\s+|is\s+)?(?P<c>{_NAME})")
# the usual short forms of a first name (a lower bound, extendable): a hypocorism is not a prefix ("Max" of
# "Massimiliano"), so it is listed; a plain prefix of four letters or more ("Massi") is taken by rule
HYPOCORISMS = {"massimiliano": ("Max", "Massi", "Maxi"), "massimo": ("Max", "Massi"), "maximilian": ("Max",),
               "maxime": ("Max",), "giuseppe": ("Peppe", "Beppe", "Pino"), "francesco": ("Franco", "Checco", "Cesco"),
               "alessandro": ("Alex", "Sandro", "Ale"), "roberto": ("Roby", "Bob"), "robert": ("Bob", "Rob", "Bobby"),
               "william": ("Bill", "Will"), "elizabeth": ("Liz", "Beth"), "margherita": ("Rita", "Marghe"),
               "giovanni": ("Gianni", "Nanni"), "antonio": ("Toni", "Tonino"), "luigi": ("Gigi",),
               "salvatore": ("Totò", "Turi"), "vincenzo": ("Enzo",), "domenico": ("Mimmo",),
               "elisabetta": ("Betta", "Elisa"), "federica": ("Fede",), "federico": ("Fede",)}
NOT_NAMES = {"Lui", "Lei", "Io", "Tu", "Oggi", "Ieri", "Ciao", "Che", "Chi", "Non", "She", "He", "The", "Today"}


def _plain(word: str) -> str:
    return unicodedata.normalize("NFKD", word).encode("ascii", "ignore").decode().lower()


def _clean(names: Iterable[str]) -> list[str]:
    return [" ".join(str(name).split()) for name in names or () if str(name or "").strip()]


def short_forms(aliases: Iterable[str]) -> list[str]:
    """The listed hypocorisms of his first name."""
    names = _clean(aliases)
    return list(HYPOCORISMS.get(_plain(names[0].split()[0]), ())) if names else []


def learn(text: str, aliases: Iterable[str]) -> list[str]:
    """The forms of his name this message uses (see the module docstring); [] without a known name."""
    names, text = _clean(aliases), str(text or "")
    if not names or not text.strip():
        return []
    first, surname = names[0].split()[0], (names[0].split()[1:] or [""])[0]
    found = [name for name in names if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)]
    for match in _BESIDE.finditer(text):
        name = match.group("a") or match.group("b") or match.group("c")
        if name and name.split()[0] not in NOT_NAMES:
            found.append(name)
    shorts = set(short_forms(names)) | {word for word in re.findall(r"(?<!\w)[A-Z][a-zà-ÿ]{3,}(?!\w)", text)
                                        if len(word) < len(first) and _plain(first).startswith(_plain(word))}
    for short in shorts:
        for match in re.finditer(rf"(?<!\w){re.escape(short)}(?!\w)(?:\s+(?P<next>[A-Z][A-Za-zà-ÿ]+))?", text):
            if not match.group("next") or match.group("next") == surname:
                found.append(short)                        # "Max" alone, or "Max Example"; never "Max Weber"
    return list(dict.fromkeys(found))


def recall(forms: Iterable[str]) -> str:
    """The regex that names him again (case-insensitive use): the role phrases, every form known and the usual short
    forms of his first name; a one-word form followed by a surname not his is someone else ("Max Weber")."""
    known = _clean(forms)
    surname = next((name.split()[1] for name in known if len(name.split()) > 1), "")
    names = sorted(set(known) | set(short_forms(known)), key=len, reverse=True)
    other = rf"(?!\s+(?!{re.escape(surname)}(?!\w))[A-Z])" if surname else r"(?!\s+[A-Z])"
    words = "|".join(rf"(?-i:(?<!\w){re.escape(name)}(?!\w){other if ' ' not in name else ''})" for name in names)
    return rf"{ROLES}|{words}" if words else ROLES


__all__ = ["HYPOCORISMS", "ROLES", "learn", "recall", "short_forms"]
