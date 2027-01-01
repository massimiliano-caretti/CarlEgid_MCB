"""
Where a wrong value comes from: the code reached from the named one that speaks of what the request speaks of.

A request names what the user sees ("the monthly report is wrong for some dates"), not what computes it. The value a
report prints is made several calls away, on the other side of the function that calls both: monthly_totals <- main ->
load_file -> read_transactions -> parse_date. One call below the named function is not enough, and every file of a
small package named in the request looks the same. So the calls are followed from the named code, first up to its
callers, then down through what they call; of the code found, only what shares its words with the request is a
candidate, with the calls that lead there in its reason (the model sees why, and need not search for it).

Also here: the constants a function reads belong to its place (a table of formats three lines above the loop that
tries them), and a small package in which nothing can be told apart is read whole. No model call; bounded in nodes and
in time.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from engine.coding.analysis.localization.model import CODE_SUFFIXES, Location

if TYPE_CHECKING:
    from engine.coding.analysis.localization.model import Localization, SymbolInfo
    from engine.coding.analysis.localization.ranking import ProjectFacts

W_REACHED = 6.5                      # like a direct callee; it decays with the distance
DECAY = 0.85
MAX_UP, MAX_DOWN = 2, 4              # callers followed up, then calls followed down
MAX_NODES = 150
MAX_S = 0.4
MAX_DEFINITIONS = 4                  # a name defined more often says too little
MIN_RELEVANCE = 0.5
KEPT = 6
CONSTANT_GAP = 12                    # a constant this near above a function joins its range; farther, it is named
SMALL_LINES, SMALL_FILES = 300, 6    # a package that can be read whole
_CODE = frozenset(CODE_SUFFIXES.split("|"))
_CLASSES = ("class", "interface", "struct", "trait", "enum")
_TOP_LEVEL = re.compile(r"^(?:export\s+|pub(?:\([^)]*\))?\s+)?(?:(?:const|let|var|static|final)\s+)*(?:mut\s+)?"
                        r"([A-Za-z_$][\w$]*)\s*(?::[^=\n]+)?=(?![=>])")


@dataclass(frozen=True)
class Reached:
    symbol: SymbolInfo
    score: float
    words: tuple[str, ...]
    path: tuple[str, ...]            # the names from the seed to the symbol

    @property
    def reason(self) -> str:
        return f"about {', '.join(self.words[:3])}, reached by the calls {' - '.join(self.path)}"


def _forms(word: str) -> set[str]:
    """A word and what it may be a form of: dates / dated -> date, entries -> entry, parsing -> pars(e)."""
    word = word.lower()
    forms = {word}
    for ending, replacements in (("ies", ("y",)), ("es", ("", "e")), ("s", ("",)), ("ed", ("", "e")),
                                 ("ing", ("", "e"))):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            forms |= {word[: -len(ending)] + replacement for replacement in replacements}
    return forms


def request_terms(request: str) -> set[str]:
    """The meaningful words of the request, identifiers split, in all their simple forms."""
    from engine.coding.repo_index.resolver import split_identifier
    from engine.coding.repo_index.retrieval import STOPWORDS

    terms: set[str] = set()
    for token in re.findall(r"[^\W\d]\w{2,}", request or ""):
        for word in {token.lower(), *split_identifier(token)}:
            if len(word) >= 3 and word.lower() not in STOPWORDS:
                terms |= _forms(word)
    return terms


def _shared(symbol: SymbolInfo, terms: set[str]) -> tuple[list[str], list[str]]:
    """(words of the symbol's own name, words of its first docstring line) that are words of the request."""
    from engine.coding.repo_index.resolver import split_identifier
    from engine.coding.repo_index.retrieval import STOPWORDS

    name = [word for word in dict.fromkeys(split_identifier(symbol.name.split(".")[-1]))
            if len(word) >= 3 and _forms(word) & terms]
    doc = [word for word in dict.fromkeys(re.findall(r"[a-z]{4,}", (symbol.doc or "").split("\n")[0].lower()))
           if word not in STOPWORDS and word not in name and _forms(word) & terms]
    return name, doc


def _calls(facts: ProjectFacts, symbol: SymbolInfo) -> list[str]:
    """What a symbol calls; of a class, what its methods call."""
    names = facts.callees(symbol)
    if symbol.kind in _CLASSES:
        names += facts.member_calls(symbol)
    return list(dict.fromkeys(names))[:40]


def reached(facts: ProjectFacts, request: str, seeds: list[SymbolInfo]) -> list[Reached]:
    """The code that speaks of the request's words, found by following the calls from the seeds; best first."""
    from engine.coding.analysis.localization.frames import is_test_path

    terms = request_terms(request)
    if not terms or not seeds:
        return []
    deadline = time.monotonic() + MAX_S
    seen: dict[tuple[str, str], tuple[SymbolInfo, tuple[str, ...]]] = {}
    queue: list[tuple[SymbolInfo, tuple[str, ...], int, int]] = []

    def visit(symbol: SymbolInfo, path: tuple[str, ...], up: int, down: int) -> None:
        key = (symbol.path, symbol.name)
        if key not in seen and len(seen) < MAX_NODES and not is_test_path(symbol.path):
            seen[key] = (symbol, path)
            queue.append((symbol, path, up, down))

    for seed in seeds[:10]:
        visit(seed, (seed.name,), 0, 0)
    started_from = set(seen)
    position = 0
    while position < len(queue) and time.monotonic() < deadline:       # breadth first: the shortest path wins
        symbol, path, up, down = queue[position]
        position += 1
        if down < MAX_DOWN:
            for name in _calls(facts, symbol):
                definitions = facts.define(name)
                if 0 < len(definitions) <= MAX_DEFINITIONS:
                    for target in definitions:
                        visit(target, (*path, target.name), up, down + 1)
        if down == 0 and up < MAX_UP:
            for caller_path, caller in facts.callers_of(symbol.name)[:8]:
                target = next((s for s in facts.define(caller) if s.path == caller_path), None) if caller else None
                if target is not None:
                    visit(target, (*path, target.name), up + 1, 0)
    return _scored(seen, started_from, terms)


def _scored(seen: dict, started_from: set, terms: set[str]) -> list[Reached]:
    matches = {key: _shared(symbol, terms) for key, (symbol, _) in seen.items()}
    frequency: dict[str, int] = {}
    for name, _ in matches.values():
        for word in name:
            frequency[word] = frequency.get(word, 0) + 1
    found = []
    for key, (symbol, path) in seen.items():
        if key in started_from:
            continue                                                 # already counted by its name
        name, doc = matches[key]
        relevance = min(1.0, sum(frequency[word] ** -0.5 for word in name) + 0.25 * min(2, len(doc)))
        if relevance >= MIN_RELEVANCE:
            found.append(Reached(symbol, W_REACHED * relevance * DECAY ** (len(path) - 2), tuple(name + doc), path))
    return sorted(found, key=lambda r: (-r.score, r.symbol.path, r.symbol.start))[:KEPT]


# --------------------------------------------------------------------------- #
# Ranges
# --------------------------------------------------------------------------- #

def with_constants(facts: ProjectFacts, location: Location) -> Location:
    """The range with the module's own constants its code reads: joined when near above, else named with their line."""
    try:
        lines = (facts.root / location.path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return location
    body = set(re.findall(r"[A-Za-z_$][\w$]*", "\n".join(lines[location.start - 1:location.end])))
    far = []
    start = location.start
    for number, line in enumerate(lines, 1):
        match = _TOP_LEVEL.match(line)
        if not match or match.group(1) not in body or location.start <= number <= location.end:
            continue
        if 0 < location.start - number <= CONSTANT_GAP:
            start = min(start, number)
        else:
            far.append(f"{match.group(1)}, line {number}")
    if start == location.start and not far:
        return location
    reason = location.reason + (f"; reads {'; '.join(far[:2])}" if far else "")
    return Location(location.path, start, location.end, location.symbol, reason, location.source)


def readers(facts: ProjectFacts, result: Localization) -> list[tuple[SymbolInfo, str]]:
    """The functions that read a constant the request names ("the TTL setting is ignored"): where it is used, not
    where it is defined."""
    from engine.coding.analysis.localization.ranking import CONSTANT, PROTECTED_REASON

    found = []
    for candidate in result.files:
        named = [match.group(1) for reason in candidate.reasons
                 if (match := re.match(rf"reads ({CONSTANT.pattern}), named", reason))]
        if not named or PROTECTED_REASON in candidate.reasons:
            continue
        try:
            lines = (facts.root / candidate.path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        symbols = [s for s in facts.symbols_of(candidate.path) if s.kind not in _CLASSES]
        for number, line in enumerate(lines, 1):
            constant = next((name for name in named if re.search(rf"(?<![\w$]){re.escape(name)}(?![\w$])", line)), "")
            inner = [s for s in symbols if s.start <= number <= s.end] if constant else []
            if inner:
                symbol = min(inner, key=lambda s: s.end - s.start)
                if all(symbol != kept for kept, _ in found):
                    found.append((symbol, f"reads {constant}, named in the request, line {number}"))
    return found[:3]


def whole_files(facts: ProjectFacts, result: Localization) -> list[Location]:
    """Nothing in the request tells one place from another and the candidates are small: each of them, whole."""
    from engine.coding.analysis.localization.ranking import PROTECTED_REASON

    found, total = [], 0
    for candidate in result.files:
        if candidate.path.rpartition(".")[2].lower() not in _CODE or PROTECTED_REASON in candidate.reasons:
            continue
        try:
            text = (facts.root / candidate.path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not facts.symbols_of(candidate.path):
            continue                                                 # only imports and re-exports
        total += (count := len(text.splitlines()))
        found.append(Location(candidate.path, 1, count, "", "small, and the request does not say which: read it whole"))
    return found if 0 < len(found) <= SMALL_FILES and total <= SMALL_LINES else []


__all__ = ["Reached", "reached", "readers", "request_terms", "whole_files", "with_constants"]
