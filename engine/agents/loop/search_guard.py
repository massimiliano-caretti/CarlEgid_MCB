"""
The web searches of a chat turn, kept by the harness and not by the model's obedience (agent.chat_search_limit, 0 =
off). Found live 2026-10-31: asked the trains Oxford to Gatwick Airport, 15 near-identical searches, 13 without
"Gatwick", the goal drifting to Victoria; 2026-10-28: a town name misspelt by one letter.

Before a web_search runs (intercept, first thing in ToolExecutionMixin._run_tool_safely, so before any network):
  route     the places of a route the person named (route_endpoints) must be in the query: a close spelling is replaced,
            a missing one is added, and the result carries one line saying so
  repeat    a query with the same words as an earlier one of the turn (normalised tokens, Jaccard >= SAME_QUERY) gets
            the cached result and a note, no network
  limit     past the limit the call is refused; at the first refusal web_search also leaves the offered tools (it
            costs one prompt-cache miss, and only to a model that ignored the note)

What the turn has read (results, pages, failures) lives in SearchState: live_pages.py reads it. A run delegated from a
chat turn (chat_budget.py) is under the same guard and shares the turn's SearchState: its count, cache and pages (live
2026-10-31: the delegated travel agent ran 21 calls for the wrong station, unguarded). Its route comes from the person's
own request, which its brief carries verbatim (delegation/brief.py); the coder is never limited.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from engine.agents.loop import chat_budget
from engine.tools.framework.base import ToolResult

TOOL = "web_search"
READERS = ("fetch_webpage", "view_webpage")
SAME_QUERY = 0.7
CLOSE_SPELLING = 0.75
REPEATED = ("\n\n[CarlEgid: this search repeats an earlier one of this turn, so this is the same result and no new "
            "search ran. Open a page with fetch_webpage, or answer with what you have and say what is missing.]")
RUNNING = "[CarlEgid: the same search is running in this step: its result is the one to use.]"
REFUSED = ("[CarlEgid: no more web searches in this turn ({limit} used). Use the results and pages above: open a page "
           "with fetch_webpage, or answer now and say plainly what you did not find.]")
CORRECTED = '\n\n[CarlEgid: the query was corrected to "{query}": the request names {places}.]'
# Multilingual data: route phrases and words that do not name a place
_WORD = r"[^\W\d_][\w'’.\-]*"
_PLACE = rf"{_WORD}(?:\s+{_WORD}){{0,3}}"
_FROM = r"(?:from|da|dal|dalla|de|desde|von|depuis)\s+|dall['’]"
_TO = r"(?:to|a|ad|al|alla|per|à|au|nach|hasta|para)\s+|all['’]"
FROM_TO = re.compile(rf"(?<!\w)(?:{_FROM})(?P<a>{_PLACE}?)\s+(?:{_TO})(?P<b>{_PLACE})", re.IGNORECASE)
TO_FROM = re.compile(rf"(?<!\w)(?:{_TO})(?P<b>{_PLACE}?)\s+(?:{_FROM})(?P<a>{_PLACE})", re.IGNORECASE)
BETWEEN = re.compile(rf"(?<!\w)(?:between|tra|fra|entre|zwischen)\s+(?P<a>{_PLACE}?)\s+(?:and|e|ed|et|y|und)\s+(?P<b>{_PLACE})",
                     re.IGNORECASE)
_CAPS = r"[A-Z][\w'’.\-]*(?:\s+[A-Z][\w'’.\-]*){0,3}"
BARE = re.compile(rf"(?P<a>{_CAPS})\s+(?:to|-|→|->)\s+(?P<b>{_CAPS})")       # "trains Oxford to Gatwick Airport"
NOT_PLACE = frozenset("""today tomorrow tonight yesterday now morning evening afternoon oggi domani stasera ieri stamattina
    mattina pomeriggio sera adesso ora at on by in with around before after within alle ore verso con per il lo la le i the
    and e ed for di del della train trains treno treni bus pullman autobus flight flights volo voli ferry traghetto fare
    fares prezzi prezzo price prices times orari ticket tickets biglietti monday tuesday wednesday thursday friday saturday
    sunday lunedi martedi mercoledi giovedi venerdi sabato domenica casa home qui here lavoro work da dal dalla dalle dai
    from since""".split())
GENERIC_PLACE = frozenset("""airport aeroporto station stazione central centrale port porto terminal city citta""".split())
STOPWORDS = frozenset("""the a an to from in on at for of and or with by is are what which how when today now oggi il lo la
    i gli le un una da di del della dei per con su tra fra e o che quali quale come quando""".split())


@dataclass
class Query:
    tokens: frozenset[str]
    kind: str
    output: str | None = None                          # None: still running


@dataclass
class SearchState:
    """The searches and readings of one turn."""
    attempts: int = 0
    queries: list[Query] = field(default_factory=list)
    running: dict[str, Query] = field(default_factory=dict)      # call id -> query
    corrected: dict[str, str] = field(default_factory=dict)      # call id -> line for the result
    unread: list[str] = field(default_factory=list)              # results live_pages.py has not looked at yet
    searches_read: int = 0                                       # text searches live_pages.py looked at
    results: list[dict] = field(default_factory=list)
    pages: dict[str, tuple[bool, str]] = field(default_factory=dict)      # url -> (ok, output)
    reading_rounds: int = 0
    browser_used: bool = False
    denied: bool = False
    spellings: Any = None                                        # task: the person's terms corrected (term_spelling.py)
    spellings_told: bool = False


def state_of(loop: Any) -> SearchState:
    state = getattr(loop, "_search_state", None)
    if state is None:
        turn = chat_budget.turn_of(loop)
        state = loop._search_state = getattr(turn, "search_state", None) or SearchState()
        if turn is not None:
            turn.search_state = state
    return state


def limit(loop: Any) -> int:
    """The searches a chat turn may run (0 = not a chat turn nor a run of one, or the guard is off)."""
    if not chat_budget.chat_run(loop):
        return 0
    value = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    value = getattr(value, "chat_search_limit", 0)
    return value if isinstance(value, int) and value > 0 else 0


def _request(loop: Any) -> str:
    """The person's request: a delegated run has only the turn's."""
    from engine.agents.loop.harness_announced import request_of
    from engine.agents.loop.harness_search import STAMP

    return request_of(loop) or STAMP.sub("", str(getattr(chat_budget.turn_of(loop), "request_text", "") or ""))


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def _place(text: str) -> str:
    """The words of a matched place up to the first word that names no place."""
    words: list[str] = []
    for word in text.split():
        if _fold(word) in NOT_PLACE:
            break
        words.append(word)
    return " ".join(words).strip(" .,;:!?")


def route_endpoints(request: str) -> list[str]:
    """The places of a route the request names ([] = no route: asked of a timetable request only)."""
    from engine.agents.loop.live_data_check import TIMETABLE

    if not TIMETABLE.search(request or ""):
        return []
    for pattern in (FROM_TO, BETWEEN, TO_FROM, BARE):
        for match in pattern.finditer(request):
            places = [place for place in (_place(match["a"]), _place(match["b"])) if place]
            if places:
                return places
    return []


def corrected_query(query: str, places: list[str]) -> tuple[str, list[str]]:
    """The query with every place of the route: (query, the places that were missing)."""
    fixed, missing = query, []
    for place in places:
        known = [word for word in re.findall(r"\w+", _fold(place)) if word not in GENERIC_PLACE] or [_fold(place)]
        tokens = re.findall(r"\w+", fixed)
        folded = [_fold(token) for token in tokens]
        for word in known:
            if word in folded:
                continue
            close = [token for token, low in zip(tokens, folded) if len(low) >= 5 and low[0] == word[0]
                     and difflib.SequenceMatcher(None, low, word).ratio() >= CLOSE_SPELLING]
            missing.append(place)
            fixed = re.sub(rf"\b{re.escape(close[0])}\b", word.title(), fixed) if close else f"{fixed} {place}"
            break
    return fixed.strip(), missing


def query_tokens(query: str) -> frozenset[str]:
    """Normalised words: no case, accents or stop words, a plural or a final vowel cut."""
    words = (word for word in re.findall(r"\w+", _fold(query)) if word not in STOPWORDS)
    return frozenset(word[:-1] if len(word) > 4 and word[-1] in "aeiosy" else word for word in words)


def similarity(first: frozenset[str], second: frozenset[str]) -> float:
    return len(first & second) / len(first | second) if first | second else 1.0


def _stop_offering(loop: Any) -> None:
    tools, hidden = getattr(loop, "_tools", None), getattr(loop, "_hidden_tools", None)
    if isinstance(tools, dict) and TOOL in tools and isinstance(hidden, dict):
        hidden[TOOL] = tools.pop(TOOL)
        loop._trace.event("search_limit", "web_search no longer offered in this turn", problem=False)


def intercept(loop: Any, call: dict) -> ToolResult | None:
    """Before a web_search of a chat turn runs: the result that replaces it, None when it runs (module docstring)."""
    allowed = limit(loop)
    if call.get("name") != TOOL or not allowed or not isinstance(call.get("arguments"), dict):
        return None
    state = state_of(loop)
    state.attempts += 1
    if state.attempts > allowed:
        _stop_offering(loop)
        return ToolResult(REFUSED.format(limit=allowed))
    arguments = call["arguments"]
    query, missing = corrected_query(str(arguments.get("query") or ""), route_endpoints(_request(loop)))
    if missing:
        call["arguments"] = {**arguments, "query": query}       # a new dictionary: the history keeps the model's own
        names = ", ".join(f'"{place}"' for place in missing)
        state.corrected[call["id"]] = CORRECTED.format(query=query.replace('"', "'"), places=names)
        loop._trace.event("search_query_fixed", f"{query}: the request names {names}", problem=False)
    tokens, kind = query_tokens(query), str(arguments.get("kind") or "text")
    for earlier in state.queries:
        if earlier.kind == kind and similarity(tokens, earlier.tokens) >= SAME_QUERY:
            loop._trace.event("search_repeated", f"not sent again: {query}", problem=False)
            state.corrected.pop(call["id"], None)
            return ToolResult(RUNNING if earlier.output is None else earlier.output + REPEATED)
    state.running[call["id"]] = entry = Query(tokens, kind)
    state.queries.append(entry)
    return None


def after_call(loop: Any, call: dict, result: Any, denied: bool = False) -> None:
    """A search or a page that came back: kept for the next read, the cache and the list of what the turn has."""
    if not (limit(loop) and call.get("name") in (TOOL, *READERS)):
        return
    state = state_of(loop)
    if call["name"] != TOOL:
        state.denied = state.denied or denied          # the person said no to reading: CarlEgid does not ask again
        state.pages[str((call.get("arguments") or {}).get("url") or "")] = (bool(result.ok), str(result.output or ""))
        return
    entry = state.running.pop(call["id"], None)
    if entry is None:
        return                                         # refused or served from the cache: nothing new
    if result.ok:
        entry.output = str(result.output or "")
        if entry.kind in ("text", "news"):
            state.unread.append(entry.output)
    else:
        state.queries.remove(entry)                    # a failed search may be tried again
    line = state.corrected.pop(call["id"], "")
    if line:
        result.output = f"{result.output}{line}"


__all__ = ["SearchState", "after_call", "corrected_query", "intercept", "limit", "query_tokens", "route_endpoints",
           "similarity", "state_of"]
