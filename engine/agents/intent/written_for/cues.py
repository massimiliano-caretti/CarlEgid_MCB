"""
The words of "Written for" (written_for/detect.py): cue lists in English, each catalog carrying its language's own
list (engine/core/i18n.py cue_phrases; "|" between the phrases), and the visible strings of the line.

A list is matched on the message's word tokens (`\\w+'?`, so "all'ufficio" is "all'" + "ufficio" and a phrase is a
run of tokens); a phrase written in a script without spaces (Chinese, Japanese, Korean) is matched as a substring.
Two lists carry an annotation after the phrase: PREPOSITIONS "al=il" (the article an Italian "al" stands for) and
POSSESSIVES "my>your" (the person's "my boss" is "your boss" in CarlEgid's line).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from engine.core.i18n import cue_list, cue_phrases, mark

# --------------------------------------------------------------------------- #
# The cue lists (model-input data: never shown)
# --------------------------------------------------------------------------- #

# Verbs that make a piece ("scrivi", "prepara"): with a kind, the request makes one
MAKE = mark("write|draft|prepare|compose|create|make a|make an|make me|make the|put together|turn into|rewrite|redo|"
            "summarize|summarise|polish|outline")
# Writing verbs: with an audience named, the request writes something for them ("riassumi per il capo")
WRITE = mark("write|draft|compose|rewrite|summarize|summarise|outline|save|jot down|put in writing|reply|answer")
# Pieces with no kind of their own ("un documento", "due righe"): for someone only when an audience is named
DOCS = mark("document|doc|text|message|note|a few lines|summary|file|page")
# The kinds of piece that are sent or published, by class (the class picks the default audience)
KIND_MAIL = mark("email|e-mail|mail|letter|cover letter|formal letter")
KIND_POST = mark("post|tweet|announcement|press release|newsletter|notice|circular|invitation|caption|blog post")
KIND_DECK = mark("presentation|slides|slide deck|deck|speech|pitch|keynote")
KIND_REPORT = mark("report|memo|briefing|minutes|handout|flyer|brochure|status update|progress update|"
                   "executive summary")
KIND_PR = mark("pull request description|pr description|description of the pr|description of the pull request|"
               "release notes|merge request description")
# Who a piece is for (a person, a group, a meeting): named after a preposition ("per il team", "al mio capo")
AUDIENCE = mark("team|boss|manager|client|clients|customer|customers|colleague|colleagues|coworkers|investors|board|"
                "director|directors|students|pupils|parents|readers|followers|audience|members|partners|suppliers|"
                "staff|employees|management|committee|reviewers|professor|teacher|teachers|landlord|neighbours|"
                "neighbors|community|users|subscribers|stakeholders|hr|press|journalists|recruiter|company|"
                "department|office|school|jury|patients|donors|sponsors|volunteers|class|family|friends|supervisor|"
                "ceo|mayor|council|mother|father|mom|dad|wife|husband|son|daughter|brother|sister|friend|doctor|"
                "lawyer|accountant|bank|meeting|conference|webinar|assembly|all-hands|kickoff")
# The prepositions before an audience; "al=il": the article the preposition stands for
PREPOSITIONS = mark("for|to|at|addressed to|aimed at|meant for|intended for|during")
# Joining words of a longer name ("il team di marketing", "the board of directors")
JOINERS = mark("of|from")
# The person's possessives seen from CarlEgid ("my boss" -> "your boss")
POSSESSIVES = mark("my>your|our>your|mine>yours|ours>yours")
# A preposition after one of these is the audience the person rejects ("non per il team")
NEGATIONS = mark("not|no|never|rather than|instead of|isn't|wasn't")
# A change of the piece just written ("accorcialo", "più formale")
REVISE = mark("rewrite|redo|rephrase|adapt|shorten|shorter|longer|more formal|less formal|simpler|more concise|change|"
              "fix|it's for|it is for|meant for|make it|tweak|edit|revise|adjust")
# A correction meant to last ("sempre", "d'ora in poi", "ricorda")
STANDING = mark("always|from now on|from here on|going forward|in future|in the future|remember|every time|"
                "by default|as a rule|next time")
# Notes for the person himself: never a piece for others when nobody else is named
SELF = mark("for myself|note to self|my notes|to remind me|for my own use|personal notes|my diary|my journal|"
            "just for me|only for me")
# A question about the kind, not a request for one ("come si scrive un comunicato?")
HOWTO = mark("how do i|how to|how should i|how can i|what is|what's|what are|tips for|example of|examples of")
# Code, never a piece for others (a pull request description is the one exception)
CODE = mark("code|function|script|program|method|module|unit test|tests|bug|regex|query|sql|api|endpoint|python|"
            "javascript|typescript|java|rust|golang|repository|repo|compile|dockerfile|json|yaml")

# Platforms are names in every language: an audience after "on" / "su" / "auf" (a post on LinkedIn)
PLATFORMS = ("linkedin", "facebook", "instagram", "twitter", "threads", "mastodon", "bluesky", "tiktok", "youtube",
             "reddit", "slack", "discord", "telegram", "whatsapp", "substack")
PLATFORM_PREPOSITIONS = mark("on|in|for|via")

# --------------------------------------------------------------------------- #
# The visible strings (the line, the default audiences, the rule proposed)
# --------------------------------------------------------------------------- #

LINE = mark("Written for: {audience}.")
# The line's opening in every language (a cue list: tests/unit/agents/intent/test_written_for.py keeps it LINE's own)
LINE_PREFIXES = mark("Written for:|Written for :")
RECIPIENT = mark("the recipient")
READERS = mark("the people who will read it")
PRESENTATION = mark("the audience of the presentation")
REVIEWERS = mark("the reviewers")
RULE = mark("When you write something for other people (emails, posts, reports, slides), write it for {audience}, "
            "unless I name someone else.")

# The kind classes: (class, its cue list, its default audience, its name for the model's note)
KINDS = (("pr", KIND_PR, REVIEWERS, "a pull request description"),
         ("mail", KIND_MAIL, RECIPIENT, "an email or a letter"),
         ("post", KIND_POST, READERS, "a post or an announcement"),
         ("deck", KIND_DECK, PRESENTATION, "slides or a presentation"),
         ("report", KIND_REPORT, READERS, "a report or a memo"))

# --------------------------------------------------------------------------- #
# Matching
# --------------------------------------------------------------------------- #

TOKEN = re.compile(r"\w+'?")
UNSPACED = re.compile(r"[぀-ヿ㐀-鿿가-힯]")


def tokens(text: str) -> list[str]:
    """The message's word tokens, lower case ("’" read as "'")."""
    return TOKEN.findall(str(text or "").replace("’", "'").lower())


@dataclass(frozen=True)
class Cues:
    """A cue list made ready for token matching: one-token phrases, longer ones by their first token, unspaced ones."""
    words: frozenset
    longer: dict
    unspaced: tuple
    notes: dict                       # phrase -> its annotation ("al" -> "il", "my" -> "your")

    def spans(self, words: list[str]) -> list[tuple[int, int]]:
        """(start, end) of every phrase found in the tokens, in order."""
        found = []
        for at, word in enumerate(words):
            if word in self.words:
                found.append((at, at + 1))
            for phrase in self.longer.get(word, ()):
                if tuple(words[at:at + len(phrase)]) == phrase:
                    found.append((at, at + len(phrase)))
        return found

    def any_in(self, words: list[str], lower: str = "") -> bool:
        """True when a phrase of the list is in the tokens (or, unspaced, in the lower-case text)."""
        if not self.words.isdisjoint(words):
            return True
        if any(tuple(words[at:at + len(p)]) == p for at, word in enumerate(words) for p in self.longer.get(word, ())):
            return True
        return bool(self.unspaced) and bool(lower) and any(phrase in lower for phrase in self.unspaced)

    def unspaced_in(self, lower: str) -> str:
        return next((phrase for phrase in self.unspaced if phrase in lower), "")


def _built(phrases: tuple[str, ...]) -> Cues:
    words, longer, unspaced, notes = set(), {}, [], {}
    for entry in phrases:
        phrase, _, note = entry.replace("=", ">").partition(">")
        phrase = phrase.strip()
        if not phrase:
            continue
        if UNSPACED.search(phrase):
            unspaced.append(phrase)
            continue
        split = tuple(tokens(phrase))
        if not split:
            continue
        if note.strip():
            notes[" ".join(split)] = note.strip()
        if len(split) == 1:
            words.add(split[0])
        else:
            longer.setdefault(split[0], []).append(split)
    return Cues(frozenset(words), {k: tuple(v) for k, v in longer.items()}, tuple(unspaced), notes)


@lru_cache(maxsize=64)
def every(template: str) -> Cues:
    """The list in every language CarlEgid speaks (English first)."""
    return _built(cue_phrases(template))


@lru_cache(maxsize=256)
def of_language(template: str, code: str) -> Cues:
    """The list of one language (English: the template itself); a language without it: English's."""
    text = template if code in ("", "en") else (cue_list(code, template) or template)
    return _built(tuple(part.strip().lower() for part in text.replace("’", "'").split("|")))


@lru_cache(maxsize=1)
def gate() -> Cues:
    """Every word that can start a "Written for" turn (a kind, an audience, a platform, a change of a piece): a
    message with none of them is never read further."""
    merged = [every(template) for template in (KIND_MAIL, KIND_POST, KIND_DECK, KIND_REPORT, KIND_PR, AUDIENCE,
                                                 REVISE)]
    longer: dict = {}
    for cues in merged:
        for first, phrases in cues.longer.items():
            longer.setdefault(first, []).extend(phrases)
    return Cues(frozenset().union(*(c.words for c in merged), PLATFORMS), {k: tuple(v) for k, v in longer.items()},
                tuple(p for c in merged for p in c.unspaced), {})


def warm() -> int:
    """Every list made ready (the start-up's turn-path warm-up: about 10 ms, else on the first turn's event loop);
    returns how many."""
    templates = (MAKE, WRITE, DOCS, AUDIENCE, PREPOSITIONS, JOINERS, POSSESSIVES, NEGATIONS, REVISE, STANDING, SELF,
                 HOWTO, CODE, PLATFORM_PREPOSITIONS, *(template for _, template, _, _ in KINDS))
    gate()
    return sum(bool(every(t)) + bool(of_language(t, "en")) for t in templates)


__all__ = ["AUDIENCE", "CODE", "Cues", "DOCS", "WRITE", "HOWTO", "JOINERS", "KINDS", "LINE", "LINE_PREFIXES", "MAKE", "NEGATIONS", "PLATFORMS",
           "PLATFORM_PREPOSITIONS", "POSSESSIVES", "PREPOSITIONS", "READERS", "REVISE", "RULE", "SELF", "STANDING",
           "UNSPACED", "every", "gate", "of_language", "tokens", "warm"]
