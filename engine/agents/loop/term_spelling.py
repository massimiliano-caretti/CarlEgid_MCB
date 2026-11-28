"""
A term of the person's that is a likely slip of a known term, found before the turn searches the web: the "did you
mean" of a search engine, taken from the web's own wording (agent.chat_search_limit on, like search_guard.py).

Live 2026-11-17 (chat 00000000, qwen3.5:9b): "quale architettura per il drag discoveri / drag discovery" meant DRUG
discovery. The person glossed it "scoperta di relazioni causali nel testo", the brief of the researcher carried that gloss and
every query searched causal discovery: the turn never saw the term it was about. Searched as written, "drag discovery"
gives "Drug discovery - Wikipedia" and "Nature Reviews Drug Discovery" among drag-show pages and a misprint.

  terms     runs of 2-3 words of an Italian request that are not Italian (a foreign technical term), at least one an
            English word; in any request, a run holding a word no dictionary knows ("drug discoveri"). Single words
            are left out (a typo of a plain word is the model's affair)
  probe     each term (MAX_TERMS a turn, once: the state is the turn's, delegated runs included) is searched as
            written, in English, within PROBE_S; a failure says nothing
  variant   the results' n-grams whose words each are the term's word or a close spelling of it (same first letter,
            one edit, two from LONG letters), not all the same; the best variant is the correction when a Wikipedia
            article is named by it and none by the term as written, or, with no article either way, when it is in
            at least MIN_RESULTS results and in more of them than the term as written (the majority a search engine
            corrects by); an article named by the term as written: no correction

A correction replaces the term in the query when the query holds it as written (the search engine's "showing results
for"), and the result carries one line saying so; a query without the term (the model's own reading of it) gets the
line too, so the model takes the corrected term or asks the person, never a meaning of its own. No correction found:
nothing changes. Research: Cucerzan & Brill 2004 (query spelling correction from what the web itself writes most);
Fay & Cutler 1977 (a slip keeps the word's beginning). Limit: an English request whose slip is a real English word
("drag discovery" typed in English) is not probed: no term stands out of its language there.
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger(__name__)

MAX_TERMS = 2
PROBE_RESULTS = 8
PROBE_S = 8.0
MIN_RESULTS = 2
LONG = 8                         # letters from which a word may be two edits from its correction
FUNCTION_WORDS = frozenset("""the and for with from into about what which that this best some any are was were has have
    how why who when where can could would should your our their its not but all""".split())
WORD = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")
LINE = ('\n\n[CarlEgid: the person wrote "{written}"; on the web that is "{better}" ({evidence}). {fixed}Take it as '
        '"{better}" and say so to the person, or ask which one they mean; never give "{written}" a meaning of your own.]')
FIXED = 'This search ran with "{better}". '


@dataclass(frozen=True)
class Correction:
    written: str
    better: str
    evidence: str


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text).lower())
                   if not unicodedata.combining(c))


def _italian(word: str) -> bool | None:
    """An Italian word (its dictionary only, not the English list italian_words.known also takes); None: no dictionary."""
    from engine.assistant.style.italian_words import _load

    dictionary, extra, _ = _load()
    return None if dictionary is None else (word in extra or dictionary.known(word))


def _english(word: str) -> bool:
    from engine.assistant.style.italian_words import _load

    return word in _load()[2]


def _foreign_runs(words: list[str]) -> list[str]:
    """An Italian request: runs of 2-3 lower-case words that are not Italian, one of them English at least."""
    found, run = [], []
    for word in [*words, ""]:
        low = _fold(word)
        if word and len(low) >= 3 and word[:1].islower() and _italian(low) is False:   # a name is no slip
            run.append(low)
            continue
        if 2 <= len(run) <= 3 and any(_english(item) for item in run):
            found.append(" ".join(run))
        run = []
    return found


def _unknown_pairs(words: list[str]) -> list[str]:
    """Any request: a lower-case word no dictionary knows, with the content word after it and the one before it."""
    def content(other: str) -> bool:
        return len(other) >= 3 and other[:1].islower() and _fold(other) not in FUNCTION_WORDS

    found = []
    for index, word in enumerate(words):
        low = _fold(word)
        if len(low) < 4 or not word[:1].islower() or _english(low) or _italian(low) is not False:
            continue
        pairs = [(word, other) for other in words[index + 1:index + 2] if content(other)]
        pairs += [(other, word) for other in words[max(0, index - 1):index] if content(other)]
        found += [" ".join(_fold(item) for item in pair) for pair in pairs]
    return found


def terms(request: str, language: str = "") -> list[str]:
    """The person's multi-word terms worth a "did you mean" (module docstring), at most MAX_TERMS."""
    italian = str(language or "it").lower().startswith("it")
    found: list[str] = []
    for clause in re.split(r"[.,;:!?()\"«»“”\n]+", str(request or "")):
        words = WORD.findall(clause)
        found += _foreign_runs(words) if italian else _unknown_pairs(words)
    return list(dict.fromkeys(found))[:MAX_TERMS]


def _edits(a: str, b: str) -> int:
    from engine.assistant.style.word_sense import _distance

    return _distance(a, b, 2)


def _close(word: str, other: str) -> bool:
    if word == other:
        return True
    return word[:1] == other[:1] and _edits(word, other) <= (2 if max(len(word), len(other)) >= LONG else 1)


def _form(word: str, other: str) -> bool:
    """The same word in another number ("network" / "networks"): no slip to correct."""
    short, long = sorted((word, other), key=len)
    return long in (short + "s", short + "es")


def _grams(text: str, size: int) -> set[str]:
    words = [_fold(word) for word in WORD.findall(text.replace("_", " "))]
    return {" ".join(words[index:index + size]) for index in range(len(words) - size + 1)}


def _article(result: dict) -> str:
    """The article a Wikipedia result names ("" when it is no Wikipedia article)."""
    url = str(result.get("url") or "")
    found = re.search(r"wikipedia\.org/wiki/([^?#]+)", url)
    if not found:
        return ""
    from urllib.parse import unquote

    return " ".join(_fold(word) for word in WORD.findall(unquote(found.group(1)).replace("_", " ")))


def correction(term: str, results: list[dict]) -> Correction | None:
    """The known term the results write for the person's `term` (None when they write it as the person did)."""
    words = term.split()
    seen: dict[str, set[int]] = {}
    for index, result in enumerate(results):
        text = f"{result.get('title', '')} {result.get('snippet', '')} {result.get('url', '')}"
        for gram in _grams(text, len(words)):
            pairs = list(zip(words, gram.split()))
            number_only = gram != term and all(word == other or _form(word, other) for word, other in pairs)
            if all(_close(word, other) for word, other in pairs) and not number_only:
                seen.setdefault(gram, set()).add(index)
    articles = {_article(result) for result in results} - {""}
    written = len(seen.get(term, ()))
    variants = sorted(((len(found), gram) for gram, found in seen.items() if gram != term), reverse=True)
    if term in articles:
        return None
    for count, gram in variants:                        # an encyclopedia's article first: a known term
        if gram in articles:
            return Correction(term, gram, f'Wikipedia has "{gram}", and {count} of {len(results)} results write it')
    count, gram = variants[0] if variants else (0, "")
    if not articles & set(seen) and count >= MIN_RESULTS and count > written:
        return Correction(term, gram, f"{count} of {len(results)} results write it, {written} as written")
    return None


def _probe(term: str) -> list[dict]:
    from engine.tools.web.web import search_with_fallback

    return search_with_fallback(term, "text", PROBE_RESULTS, "en")


async def _found(loop: Any, probe: Callable[[str], list[dict]] | None) -> dict[str, Correction]:
    """The corrections of the turn's request (each term probed once)."""
    from engine.agents.loop import search_guard

    language = str(getattr(getattr(loop, "_ctx", None), "language", "") or "")
    found: dict[str, Correction] = {}
    for term in terms(search_guard._request(loop), language):
        try:
            results = await asyncio.wait_for(asyncio.to_thread(probe or _probe, term), PROBE_S)
        except Exception as exc:                        # noqa: BLE001 -- no network, no ddgs: nothing is corrected
            logger.info("Term check of %r: no probe (%s)", term, exc)
            continue
        better = correction(term, list(results or []))
        if better is not None:
            found[term] = better
            loop._trace.event("search_term_corrected", f"{term} -> {better.better}: {better.evidence}", problem=False)
    return found


def _written(found: Correction) -> re.Pattern:
    return re.compile(r"(?<!\w)" + r"\W+".join(map(re.escape, found.written.split())) + r"(?!\w)", re.IGNORECASE)


async def check(loop: Any, call: dict, probe: Callable[[str], list[dict]] | None = None) -> None:
    """Before a web_search of a chat turn runs (search_guard.intercept let it through): the person's slipped terms
    corrected in the query, and the line for its result kept in the turn's SearchState (search_guard.after_call)."""
    from engine.agents.loop import search_guard

    if call.get("name") != search_guard.TOOL or not search_guard.limit(loop) or not isinstance(call.get("arguments"), dict):
        return
    state = search_guard.state_of(loop)
    if state.spellings is None:                         # once a turn; parallel searches wait for the same probes
        state.spellings = asyncio.ensure_future(_found(loop, probe))
    try:
        spellings = await asyncio.shield(state.spellings)
    except Exception as exc:                            # noqa: BLE001 -- the check never stops a search
        logger.info("Term check failed: %s", exc)
        return
    arguments = call["arguments"]
    query = str(arguments.get("query") or "")
    if not spellings or (state.spellings_told and not any(_written(found).search(query) for found in spellings.values())):
        return                                          # told once a turn, and again only to a query with the slip
    state.spellings_told = True
    lines = []
    for found in spellings.values():
        fixed = _written(found).sub(found.better, query)
        lines.append(LINE.format(written=found.written, better=found.better, evidence=found.evidence,
                                 fixed=FIXED.format(better=found.better) if fixed != query else ""))
        query = fixed
    if query != arguments.get("query"):
        call["arguments"] = {**arguments, "query": query}       # a new dictionary: the history keeps the model's own
        loop._trace.event("search_query_fixed", f"{query}: the person's term as the web writes it", problem=False)
    state.corrected[call["id"]] = state.corrected.get(call["id"], "") + "".join(lines)


__all__ = ["Correction", "check", "correction", "terms"]
