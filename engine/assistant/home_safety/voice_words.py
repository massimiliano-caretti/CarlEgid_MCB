"""
The words of the voice check (HS5), pure: what she says after a fall, and what the answer means. Spoken text is in
the language of her voice (an Italian voice mispronounces English), so this is multilingual data, like
speech/text_to_speech.py's spoken phrases; a language not listed uses English.

  question(language)                  "Tutto bene? ..." (it), "Are you all right? ..." (en)...
  verdict(text, language, settings)   OK (a cancel word: the check stops), HELP (a help word: the alert at once),
                                      UNCLEAR (words, none of them meaning either) or NONE (nothing said)
HELP is looked for first: "non sto bene" contains "sto bene" and must not cancel; a bare "no" is HELP too.
home_safety.cancel_words / help_words, when given, REPLACE the defaults (the person's own words). The transcription
is read here and dropped: only the verdict is logged.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

OK, HELP, UNCLEAR, NONE = "ok", "help", "unclear", "none"

QUESTIONS = {
    "it": "Tutto bene? Dimmi: sto bene, oppure aiuto.",
    "en": "Are you all right? Say: I'm fine, or help.",
    "fr": "Tout va bien ? Dis : ça va, ou à l'aide.",
    "es": "¿Estás bien? Di: estoy bien, o ayuda.",
    "de": "Alles in Ordnung? Sag: mir geht es gut, oder Hilfe.",
    "pt": "Está tudo bem? Diga: estou bem, ou socorro.",
}

CANCEL = {
    "it": ("sto bene", "tutto bene", "tutto a posto", "va tutto bene", "va bene", "annulla", "nessun problema", "si",
           "ok", "okay"),
    "en": ("i'm fine", "i am fine", "i'm ok", "i am ok", "i'm okay", "all right", "fine", "cancel", "yes", "ok",
           "okay"),
    "fr": ("ca va", "tout va bien", "je vais bien", "annule", "oui", "ok"),
    "es": ("estoy bien", "todo bien", "cancela", "si", "vale", "ok"),
    "de": ("mir geht es gut", "alles gut", "alles in ordnung", "abbrechen", "ja", "ok"),
    "pt": ("estou bem", "tudo bem", "cancela", "sim", "ok"),
}

HELP_WORDS = {
    "it": ("aiuto", "aiutami", "aiutatemi", "non sto bene", "sto male", "mi sono fatto male", "mi sono fatta male",
           "chiama", "ambulanza", "soccorso", "non riesco"),
    "en": ("help", "not fine", "not ok", "not okay", "hurt", "call", "ambulance", "can't get up", "cannot get up"),
    "fr": ("aide", "au secours", "ca ne va pas", "j'ai mal", "appelle", "ambulance"),
    "es": ("ayuda", "socorro", "no estoy bien", "me duele", "llama", "ambulancia"),
    "de": ("hilfe", "nicht gut", "tut weh", "ruf", "krankenwagen"),
    "pt": ("socorro", "ajuda", "nao estou bem", "doi", "chama", "ambulancia"),
}
BARE_NO = {"no", "non", "nein", "nao", "nope"}


def _plain(text: str) -> str:
    """Lower case, no accents, no punctuation but the apostrophe, single spaces."""
    folded = unicodedata.normalize("NFKD", str(text or "").lower().replace("’", "'"))
    folded = "".join(char for char in folded if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^\w' ]+", " ", folded).split())


def _language(language: str | None) -> str:
    code = str(language or "en").lower()[:2]
    return code if code in QUESTIONS else "en"


def question(language: str | None) -> str:
    return QUESTIONS[_language(language)]


def _has(text: str, phrases) -> bool:
    return any(re.search(rf"(?<![\w']){re.escape(_plain(p))}(?![\w'])", text) for p in phrases if _plain(p))


def verdict(text: str | None, language: str | None, settings: Any = None) -> str:
    plain = _plain(text or "")
    if not plain:
        return NONE
    code = _language(language)
    helps = list(getattr(settings, "help_words", None) or HELP_WORDS[code])
    cancels = list(getattr(settings, "cancel_words", None) or CANCEL[code])
    if plain in BARE_NO or _has(plain, helps):
        return HELP
    if _has(plain, cancels):
        return OK
    return UNCLEAR


__all__ = ["CANCEL", "HELP", "HELP_WORDS", "NONE", "OK", "QUESTIONS", "UNCLEAR", "question", "verdict"]
