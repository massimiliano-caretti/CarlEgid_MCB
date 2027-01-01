"""
The text of a request as its readers need it (request checks, malfunction reports, change requests): one place for what
is prose, what is only quoted and where a sentence ends. Regular expressions only, linear in the length of the text.

  prose(text)       without the code blocks, every wrapped line joined to the one it goes on from
  unquoted(text)    prose whose quotations and inline code are the word "quoted" ('the message "delete it"' orders nothing)
  sentences(text)   the sentences of `unquoted`, list markers dropped; a list item is a sentence of its own
"""

from __future__ import annotations

import re
from functools import lru_cache

# A new line that goes on with the sentence of the previous one: it starts in lower case or with an open quotation
WRAPPED = re.compile(r"[ \t]*\n[ \t]*(?=[a-zà-öø-ÿ`(])")
QUOTED = re.compile(r"`[^`\n]{1,300}`|\"[^\"\n]{1,300}\"|“[^”\n]{1,300}”|«[^»\n]{1,300}»")
LIST_MARKER = re.compile(r"^[ \t]*(?:[-*•]|\d{1,3}[.)])[ \t]+")


def prose(text: str) -> str:
    from engine.agents.modes.requirements import prose_of
    return WRAPPED.sub(" ", prose_of(text or ""))


def unquoted(text: str) -> str:
    whole = prose(text)
    masked = QUOTED.sub(" quoted ", whole)
    return masked if masked.replace("quoted", "").strip(" .,;:!?\n") else whole     # all of it quoted: read as it is


@lru_cache(maxsize=16)
def sentences(text: str) -> tuple[str, ...]:
    from engine.agents.modes.requirements import SENTENCE_SPLIT
    found = (LIST_MARKER.sub("", piece).strip() for piece in SENTENCE_SPLIT.split(unquoted(text)))
    return tuple(piece for piece in found if piece)


__all__ = ["prose", "sentences", "unquoted"]
