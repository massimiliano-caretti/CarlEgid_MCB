"""
Cuts on whole sentences, and the final pass of a line that lost some (the owner's chat of 22 November 2026, 21:08:
a sentence of an answer holding "... 96 °C... quasi!)" was split at its ellipsis and at its "!" inside the brackets, the
voice repair removed the first piece only, and " quasi!). Ho bisogno di ..." went out as a paragraph of its own).

  whole(text, spans)  the sentence spans of a text joined while a bracket opened in one is still open (never across
                      a line break): a sentence ends where its brackets close, so a removal takes all of it
  mended(text)        the final pass of a text some sentences were cut from: a paragraph that starts mid-sentence (a
                      lower-case fragment closing a bracket it never opened, "quasi!)." ) loses that fragment, and a
                      bracket left unbalanced in a paragraph is taken out; and whole thoughts only (the owner's chat of
                      24 November 2026, 10:42 and 10:54): an opening paragraph with no word (an emoji left alone) and
                      a closing fragment that stops mid-thought (on a colon, a comma, a bold label or a word that
                      needs one after it) are taken out
  leaning(text, cut, spans)  the cut sentences plus each sentence right after one that leans on it: one with no word
                      (the emoji of a cut sentence), one that goes on in lower case, one that opens by pointing back
                      ("Era un sogno strano...", "Era come se...", "Poi", "Ma", "It was", "That"): left alone after its
                      cut it says nothing whole

Pure text, no model.
"""

from __future__ import annotations

import re

OPEN, CLOSE = "([{", ")]}"
FACE = set(":;=8^")
LIST_MARK = re.compile(r"^\s*(?:\d{1,3}|[a-zA-Z])[)\]]$")
# a paragraph's head that is the tail of a cut sentence: a few words with no capital, up to a closing bracket
TAIL = re.compile(r"^(?P<lead>\s*)[^\n()\[\]{}A-ZÀ-Ý]{0,60}?[)\]}][.!?…]*\s*")


# a sentence that opens by pointing back at the one before it (Italian and English; a time of day is not one)
LEANS = re.compile(
    r"^[\W_]*(?:era|erano|è\s+stat[oa]|fu|ciò|così|lì|là|poi|e\s+poi|dopo|allora|infatti|quindi|insomma|però|ma|"
    r"eppure|tuttavia|invece|anzi|inoltre|anche|per\s+questo|(?:quest|quell)[oaie](?!\s+(?:mattina|pomeriggio|sera|"
    r"notte|settimana|mese|anno|giorno|volta))|it\s+was|that|this|these|those|then|but|so|also|still|yet|however|"
    r"instead|there)(?![\w'’])", re.IGNORECASE)
WORDY = re.compile(r"[^\W_]")
LOWER_START = re.compile(r"^[\s\"'«“(]*[a-zà-ÿ]")
# a text that stops mid-thought: on a colon, comma, semicolon or dash, or on a word that needs another after it
OPEN_END = re.compile(r"(?:[:;,–—-]|\b(?:e|ed|o|ma|che|di|a|da|per|con|il|la|lo|le|gli|un|una|and|or|but|the|of|to|"
                      r"with|an))[\s*_]*$", re.IGNORECASE)
END_MARK = re.compile(r"[.!?…。！？](?=[^.!?…。！？]*$)")


def _leans(sentence: str) -> bool:
    body = sentence.strip()
    return bool(body) and (not WORDY.search(body) or bool(LOWER_START.match(body)) or bool(LEANS.match(body)))


def leaning(text: str, cut: list[tuple[int, int]], spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """`cut` plus the sentences of `spans` (all the text's, in order) that lean on a cut one right before them."""
    cut = [span for span in cut if span[1] > span[0]]
    added, before_gone = [], False
    for start, end in spans:
        gone = any(first < end and last > start for first, last in cut)
        if not gone and before_gone and _leans(text[start:end]):
            added.append((start, end))
            gone = True
        before_gone = gone
    return sorted(set(cut) | set(added))


def _depth(piece: str) -> int:
    return sum(piece.count(char) for char in OPEN) - sum(piece.count(char) for char in CLOSE)


def whole(text: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """`spans` (sentence starts and ends, in order) joined while a bracket opened in one is still open."""
    out: list[tuple[int, int]] = []
    depth = 0
    for start, end in spans:
        if out and depth > 0 and "\n" not in text[out[-1][1]:start]:
            out[-1] = (out[-1][0], end)
        else:
            out.append((start, end))
            depth = 0
        depth = max(0, depth + _depth(text[start:end]))
    return out


def _balanced(paragraph: str) -> str:
    """The paragraph without the brackets that close nothing or are never closed."""
    stack, drop = [], set()
    for index, char in enumerate(paragraph):
        before = paragraph[index - 1] if index else ""
        if before in FACE or char in CLOSE and LIST_MARK.match(paragraph[:index + 1]):
            continue                                     # ":)", ";(", "1)", "a)": a face or a list's mark
        if char in OPEN:
            stack.append(index)
        elif char in CLOSE:
            if stack:
                stack.pop()
            else:
                drop.add(index)
    drop |= set(stack)
    return "".join(char for index, char in enumerate(paragraph) if index not in drop) if drop else paragraph


def mended(text: str) -> str:
    """The text with no paragraph starting mid-sentence and no unbalanced bracket (see the docstring); a text with
    code in it is left as it is (a call's brackets span its lines)."""
    if "```" in (text or "") or "`" in (text or ""):
        return (text or "").strip()
    paragraphs = re.split(r"(\n+)", text or "")
    out = []
    for paragraph in paragraphs:
        if paragraph.strip() and not paragraph.startswith("\n"):
            tail = TAIL.match(paragraph)
            if tail and _depth(paragraph[:tail.end()]) < 0 and not LIST_MARK.match(paragraph[:tail.end()].rstrip(" .!?…")):
                paragraph = paragraph[tail.end():]
            paragraph = _balanced(paragraph)
        out.append(paragraph)
    return _whole_thoughts(re.sub(r"\n{3,}", "\n\n", "".join(out)).strip())


def _whole_thoughts(text: str) -> str:
    """No opening paragraph without a word, no closing fragment that stops mid-thought."""
    paragraphs = re.split(r"\n\s*\n", text)
    while len(paragraphs) > 1 and not WORDY.search(paragraphs[0]):
        paragraphs.pop(0)
    last = paragraphs[-1].rstrip()
    if OPEN_END.search(last):
        end = END_MARK.search(last)
        kept = last[:end.end()].rstrip() if end else ""
        if kept or len(paragraphs) > 1:
            paragraphs[-1] = kept
    return "\n\n".join(part for part in paragraphs if part.strip()).strip()


__all__ = ["LEANS", "leaning", "mended", "whole"]
