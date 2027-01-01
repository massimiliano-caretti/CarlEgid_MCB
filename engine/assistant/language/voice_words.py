"""
The language of a message by its common words (EN, IT, ES, FR, DE, PT), and the small "how are you" greeting pattern.
Pure: no model, no I/O, nothing of the text kept.
"""

from __future__ import annotations

import re

LANGUAGES = ("en", "it", "es", "fr", "de", "pt")


def _words(*items: str) -> re.Pattern:
    return re.compile(r"(?<!\w)(?:" + "|".join(items) + r")(?!\w)", re.IGNORECASE)


WORD = re.compile(r"\w+(?:'\w+)?")
COMMON = {"en": {"the", "and", "is", "you", "what", "how", "it", "to", "of", "can", "do", "my"},
          "it": {"il", "che", "è", "di", "non", "per", "una", "sono", "come", "mi", "ho", "ciao", "cosa"},
          "es": {"el", "que", "es", "de", "no", "por", "una", "cómo", "qué", "y", "hola", "estoy"},
          "fr": {"le", "que", "est", "de", "pas", "pour", "une", "je", "et", "les", "bonjour", "suis"},
          "de": {"der", "die", "und", "ist", "nicht", "ich", "das", "wie", "ein", "zu", "hallo", "bin"},
          "pt": {"o", "que", "é", "de", "não", "para", "uma", "eu", "como", "você", "olá", "estou"}}
GREETING = _words("how are you", "how's it going", "come stai", "come va", "cómo estás", "comment ça va",
                  "wie geht's", "wie geht es dir", "como vai", "tudo bem")


def language_of(text: str) -> str:
    """The language of a message by its common words ("" when none is found)."""
    tokens = [token.lower() for token in WORD.findall(str(text or ""))]
    scores = {language: sum(token in words for token in tokens) for language, words in COMMON.items()}
    best = max(LANGUAGES, key=lambda language: scores[language])
    return best if scores[best] else ""


__all__ = ["GREETING", "LANGUAGES", "language_of"]
