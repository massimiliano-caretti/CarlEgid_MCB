"""
A request that makes a piece for other people (SG-10), told from its words alone (no model call):

  new          a sendable or publishable kind made ("scrivi una mail", "prepara le slide", "the PR description"), or
               an audience named for something written ("riassumi per il mio capo", "a post on LinkedIn")
  correction   the previous answer carried a "Written for" line and this message names another audience ("è per i
               clienti, non per il team"): for that piece and its revisions; standing with "sempre", "d'ora in poi",
               "ricorda" (then proposed as a rule, written_for/standing.py)
  revision     the previous answer carried the line and this message changes the piece ("accorcialo"): its audience
               stays

Never: a question about a kind ("come si scrive un comunicato?"), code (a pull request description aside), notes for
the person himself with nobody else named. A message with none of the gate's words (cues.gate(): a kind, an
audience, a platform, a change) costs one tokenisation and one set test; the previous answer is read only after one
of them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from engine.agents.intent.written_for import cues
from engine.agents.intent.written_for.line import first_audience
from engine.core.i18n import localized, msg

SCAN_HEAD, SCAN_TAIL = 900, 300       # a long message (a pasted document): its request is at the start or the end
BACK = 4                              # words between a preposition and its audience ("per tutto il nostro team")
SHORT = 12                            # a message this short that names an audience right after a piece corrects it
ARTICLE = 3                           # a kind opening the message, after an article at most ("Una mail al capo")
PREVIOUS = "the piece of your previous answer"
BREAK = re.compile(r"[.,;:!?\n()\[\]\"«»]")


@dataclass(frozen=True)
class WrittenFor:
    """What the turn makes for others and for whom (the audience in the person's words, else the kind's default)."""
    audience: str                     # named, corrected or the previous piece's ("" = not named)
    default: str                      # the kind's default audience, in the person's language
    kind: str                         # the kind for the model's note ("" = only an audience named)
    language: str                     # the person's language (the line's)
    mode: str = "new"                 # new | correction | revision
    standing: bool = False            # a correction meant to last

    @property
    def shown(self) -> str:
        return self.audience or self.default


# --------------------------------------------------------------------------- #
# The audience named in the message
# --------------------------------------------------------------------------- #

def _lists(template: str, language: str) -> tuple[cues.Cues, ...]:
    """The person's language first, then English, then every language (a short message's language is a guess)."""
    return cues.of_language(template, language), cues.of_language(template, "en"), cues.every(template)


def _ending_at(lists: tuple[cues.Cues, ...], words: list[str], end: int) -> tuple[int, str] | None:
    """(start, annotation) of a phrase of the lists that ends right before token `end`."""
    for found in lists:
        for size in range(1, 4):
            start = end - size
            if start < 0:
                break
            phrase = " ".join(words[start:end])
            if phrase in found.words or tuple(words[start:end]) in found.longer.get(words[start], ()):
                return start, found.notes.get(phrase, "")
    return None


def _preposition(words: list[str], start: int, template: str, language: str) -> tuple[int, int, str]:
    """(start, end, article) of the nearest preposition before the audience at `start`; (-1, -1, "") = none. Another
    preposition on the way ends the search ("per me stesso sulla riunione": the meeting is no audience): first in the
    person's language and English, then, when neither has a word on the way (a short message's language is a guess),
    in every language."""
    local = _lists(template, language)[:2]
    for lists, stopping in ((local, _stoppers(language, True)), ((cues.every(template),), _stoppers(language, False))):
        for end in range(start, max(0, start - BACK) - 1, -1):
            hit = _ending_at(lists, words, end)
            if hit is not None:
                return hit[0], end, hit[1]
            if _ending_at(stopping, words, end) is not None:
                return -1, -1, ""
    return -1, -1, ""


def _stoppers(language: str, local: bool) -> tuple[cues.Cues, ...]:
    templates = (cues.PREPOSITIONS, cues.PLATFORM_PREPOSITIONS)
    return tuple(found for t in templates for found in (_lists(t, language)[:2] if local else (cues.every(t),)))


def _swapped(text: str, language: str) -> str:
    """The person's possessives seen from CarlEgid ("il mio capo" -> "il tuo capo")."""
    swap = {**cues.of_language(cues.POSSESSIVES, "en").notes, **cues.of_language(cues.POSSESSIVES, language).notes}
    return cues.TOKEN.sub(lambda m: swap.get(m.group().lower(), m.group()), text)


def named(text: str, language: str) -> list[tuple[str, bool]]:
    """The audiences named after a preposition, in order: (the words as the line says them, rejected by a negation)."""
    norm = str(text or "").replace("’", "'")
    spans = list(cues.TOKEN.finditer(norm))
    words = [m.group().lower() for m in spans]
    nouns = [(start, end, False) for start, end in cues.every(cues.AUDIENCE).spans(words)]
    nouns += [(at, at + 1, True) for at, word in enumerate(words) if word in cues.PLATFORMS]
    joiners = _lists(cues.JOINERS, language)
    negations = _lists(cues.NEGATIONS, language)
    found: list[tuple[str, bool]] = []
    audience = cues.every(cues.AUDIENCE)
    for start, end, platform in sorted(nouns):
        while not platform and end < len(words) and words[end] in audience.words:
            end += 1                                     # "the board meeting": one audience
        template = cues.PLATFORM_PREPOSITIONS if platform else cues.PREPOSITIONS
        p_start, p_end, article = _preposition(words, start, template, language)
        if p_start < 0 or BREAK.search(norm[spans[p_end - 1].end():spans[end - 1].end()]):
            continue
        last = end                                   # "il team di marketing": a joiner and its word or two
        if not platform and end + 1 < len(words) and _ending_at(joiners, words, end + 1) is not None:
            last = end + 2 if len(words[end + 1]) > 3 or end + 2 >= len(words) else end + 3
            if BREAK.search(norm[spans[end - 1].end():spans[min(last, len(words)) - 1].end()]):
                last = end
        words_of = norm[spans[p_end].start():spans[min(last, len(words)) - 1].end()] if p_end < len(words) else ""
        if not words_of:
            continue
        shown = _swapped(words_of, language)
        if article:
            shown = article + shown if article.endswith("'") else f"{article} {shown}"
        rejected = _ending_at(negations, words, p_start) is not None
        if shown not in (seen for seen, _ in found):
            found.append((shown, rejected))
    if not found and cues.UNSPACED.search(norm):        # Chinese, Japanese, Korean: the noun itself
        noun = cues.every(cues.AUDIENCE).unspaced_in(norm.lower())
        if noun:
            found.append((noun, False))
    return found


# --------------------------------------------------------------------------- #
# The turn
# --------------------------------------------------------------------------- #

def _kind(words: list[str], lower: str) -> tuple[str, str, str, bool]:
    """(class, default audience key, the model's name, in the opening words) of the first kind the message names."""
    for kind, template, default, name in cues.KINDS:
        found = cues.every(template)
        spans = found.spans(words)
        if spans or (found.unspaced and found.unspaced_in(lower)):
            return kind, default, name, bool(spans) and (spans[0][0] == 0 or (
                spans[0][0] == 1 and len(words[0]) <= ARTICLE))
    return "", cues.READERS, "", False


def _scanned(text: str) -> str:
    text = str(text or "")
    return text if len(text) <= SCAN_HEAD + SCAN_TAIL else f"{text[:SCAN_HEAD]}\n{text[-SCAN_TAIL:]}"


def detect(text: str, language: str | Callable[[str], str],
           previous: Callable[[], str] | None = None) -> WrittenFor | None:
    """The piece for others this message asks for (module docstring); None = none. `language`: the person's, or the
    function that tells it from the message (called only past the gate); `previous`: the previous answer's text,
    called only when the message may correct or revise a piece."""
    scan = _scanned(text)
    words = cues.tokens(scan)
    lower = scan.replace("’", "'").lower()
    unspaced = bool(cues.UNSPACED.search(scan))
    if not cues.gate().any_in(words, lower if unspaced else ""):
        return None
    language = language(scan) if callable(language) else language
    has = lambda template: cues.every(template).any_in(words, lower if unspaced else "")   # noqa: E731
    audiences = named(scan, language)
    chosen = next((shown for shown, rejected in audiences if not rejected), "")
    kind, default, kind_name, opening = _kind(words, lower)
    make, revise = has(cues.MAKE), has(cues.REVISE)
    if (audiences or revise) and previous is not None:
        before = first_audience(previous() or "")
        if before:
            new_piece = bool(kind and make) and not revise          # "now an email to the clients": a new piece
            same = not chosen or chosen.lower() == before.lower()
            rejecting = any(rejected for _, rejected in audiences)
            if not same and (rejecting or revise or (len(words) <= SHORT and not new_piece)):
                return WrittenFor(chosen, "", PREVIOUS, language, "correction", has(cues.STANDING))
            if same and revise and not new_piece:
                return WrittenFor(before, "", PREVIOUS, language, "revision")
    if has(cues.HOWTO) or (kind != "pr" and has(cues.CODE)) or (not chosen and has(cues.SELF)):
        return None
    default_text = localized(msg(default), language)
    if kind and make:
        return WrittenFor(chosen, default_text, kind_name, language)
    asked = scan.rstrip().endswith(("?", "？"))         # "Il report per il capo è pronto?" asks, makes nothing
    if chosen and (has(cues.WRITE) or (make and (kind or has(cues.DOCS))) or (opening and not asked)):
        return WrittenFor(chosen, default_text, kind_name, language)
    return None


__all__ = ["WrittenFor", "detect", "named"]
