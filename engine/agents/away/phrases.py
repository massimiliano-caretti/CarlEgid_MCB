"""
"I'm away, go on": does a user message put the chat in away mode (SG-9)? Data-driven: the word lists of
away_words.py, one compiled expression per kind (every language joined), built at the first call.

    says_away(text)   True for a STRONG phrase, or a LEAVING phrase together with a GO_ON one

Code blocks, inline code, quoted lines ("> ...") and links are taken out first, so a pasted log or a quoted message
never switches the mode; a long message is read only at its start and end (where such a line is written).
"""

from __future__ import annotations

import functools
import re

from engine.agents.away import away_words

EDGE_CHARS = 800                     # a long message: its first and last characters are read
_CODE = re.compile(r"```.*?(?:```|$)|`[^`\n]*`", re.DOTALL)
_QUOTE = re.compile(r"^\s*>.*$", re.MULTILINE)
_LINK = re.compile(r"https?://\S+")


@functools.cache
def _patterns(kind: str) -> tuple[re.Pattern, ...]:
    """
    The kind's expressions: those that start at a word boundary share ONE leading \\b (about 9 times faster than a
    \\b in every alternative: the engine skips the positions inside words), the others (Chinese, Japanese, Russian)
    are a second expression. The text is lower-cased already.
    """
    patterns = [p for language in getattr(away_words, kind).values() for p in language]
    bounded = [p[2:] for p in patterns if p.startswith(r"\b")]
    free = [p for p in patterns if not p.startswith(r"\b")]
    compiled = [re.compile(r"\b(?:" + "|".join(f"(?:{p})" for p in bounded) + ")")] if bounded else []
    if free:
        compiled.append(re.compile("|".join(f"(?:{p})" for p in free)))
    return tuple(compiled)


def _found(kind: str, text: str) -> bool:
    return any(pattern.search(text) for pattern in _patterns(kind))


def readable(text: str) -> str:
    """The part of the message the detector reads: lower-cased, without code, quotes and links."""
    text = text or ""
    if len(text) > 8 * EDGE_CHARS:                # a pasted log: only its edges are cleaned (bounded cost)
        text = f"{text[:2 * EDGE_CHARS]}\n{text[-2 * EDGE_CHARS:]}"
    text = _LINK.sub(" ", _QUOTE.sub(" ", _CODE.sub(" ", text)))
    if len(text) > 2 * EDGE_CHARS:
        text = f"{text[:EDGE_CHARS]}\n{text[-EDGE_CHARS:]}"
    return " ".join(text.lower().replace("’", "'").split())


def says_away(text: str) -> bool:
    if not text or not text.strip():
        return False
    plain = readable(text)
    return _found("STRONG", plain) or (_found("LEAVING", plain) and _found("GO_ON", plain))
