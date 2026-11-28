"""
Shared text units of the writing tools: words, letters, sentences, paragraphs and a light language guess.

  words(text)       the words: runs of letters with inner apostrophes / hyphens ("don't", "well-known"); digits are
                    not words. italian_words(): the Italian elisions split ("l'amico" = "l" + "amico", the GULPEASE
                    convention: each elided article / preposition is a word)
  sentences(text)   the sentences: a run of . ! ? … ends one when it is followed by a space, a closing quote /
                    bracket or the end of the text (so "3.5" and "e.g.x" do not split); the end of a paragraph (blank
                    line) ends one too, and a Markdown heading line ("# Title") is a sentence of its own; lines
                    wrapped inside a paragraph do not split; empty pieces are not counted
  paragraphs(text)  blocks separated by blank lines
  guess_language    "it" / "en" from the share of very common words of each language ("" when unsure)

Every function is pure and bounded by the size of its input; nothing is guessed by a model.
"""

from __future__ import annotations

import re

WORD = re.compile(r"[^\W\d_]+(?:['’\-][^\W\d_]+)*", re.UNICODE)
LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
SENTENCE_END = re.compile(r"[.!?…]+(?=[\s\"'”’»)\]]|$)")
PARAGRAPH_BREAK = re.compile(r"\n\s*\n")

STOPWORDS_IT = frozenset("""il lo la i gli le un uno una di a da in con su per tra fra e ed o ma che non si mi ti ci vi
ne è era sono del della dello dei degli delle al allo alla ai agli alle dal dalla nel nella nei nelle sul sulla come più
anche se quando questo questa quello quella suo sua loro mio mia ha hanno aveva c'è perché poi già lui lei noi voi""".split())
STOPWORDS_EN = frozenset("""the a an of to in and or but that this these those is was were are be been being it its he she
they we you i his her their our your my with for on at by from as not no so if then than when which who what there have
has had do does did will would can could should into out up about over after before just""".split())


def words(text: str) -> list[str]:
    return WORD.findall(text or "")


ITALIAN_WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*", re.UNICODE)


def italian_words(text: str) -> list[str]:
    return ITALIAN_WORD.findall(text or "")


def letters(word: str) -> int:
    """Letters of a word (apostrophes and hyphens excluded)."""
    return len(LETTER.findall(word))


def paragraphs(text: str) -> list[str]:
    return [block.strip() for block in PARAGRAPH_BREAK.split(text or "") if block.strip()]


def sentences(text: str) -> list[str]:
    """Sentences of the text (see the module docstring for the rule)."""
    found: list[str] = []
    for paragraph in paragraphs(text):
        lines = paragraph.split("\n")
        headings = [line.strip() for line in lines if line.lstrip().startswith("#") and WORD.search(line)]
        found += headings
        block = "\n".join(line for line in lines if not line.lstrip().startswith("#"))
        start = 0
        for match in SENTENCE_END.finditer(block):
            piece = block[start:match.end()].strip()
            if WORD.search(piece):
                found.append(piece)
            start = match.end()
        rest = block[start:]
        if WORD.search(rest):                        # the paragraph ends the last sentence
            found.append(rest.strip())
    return found


def guess_language(text: str) -> str:
    """'it', 'en' or '' (fewer than 20 words, or no clear majority of common words)."""
    tokens = [token.lower() for token in words(text[:200_000])]
    if len(tokens) < 20:
        return ""
    italian = sum(token in STOPWORDS_IT for token in tokens)
    english = sum(token in STOPWORDS_EN for token in tokens)
    if italian > 1.5 * english and italian >= 0.05 * len(tokens):
        return "it"
    if english > 1.5 * italian and english >= 0.05 * len(tokens):
        return "en"
    return ""
