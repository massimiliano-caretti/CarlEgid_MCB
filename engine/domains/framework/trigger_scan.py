"""Fast trigger scanning with exactly the matches of the combined trigger pattern's finditer / search.

Why: an agent's triggers form one alternation of hundreds of branches, each led by a `(?<!\\w)` lookbehind or a `\\b`.
That disables the regex engine's first-character shortcuts, so every branch is tried at every character: ~0.4 s per
agent on a 20,000-word message (~19 s for the 44 agents of a turn).

How (same matches, same order, same text): every branch gets its "leads", strings one of which (ignoring case) every
match of the branch starts with: a word trigger's first word; for a "re:" trigger, the literal start its parse tree
gives (zero-width `\\b` / lookarounds skipped, optional groups and alternatives expanded). Case is folded the way the
regex engine folds it (`_sre.unicode_tolower` plus `re._casefix`), so "matches ignoring case" implies "same folded
text". Word triggers (`(?<!\\w)`) and "re:" triggers led by a Unicode `\\b` can only start where the text is not
strictly inside a word: one index per text (shared by every agent) maps the folded prefixes at those places to their
positions, and an agent's leads are looked up there. Other leads are found by a trie regex over the folded text; a
"re:" trigger without leads (it can start anywhere) adds the "re:" branches' own search. Only at the positions found
is the combined pattern itself matched, advancing like finditer, so the matches are the combined pattern's own. Where
it would match the empty string (finditer's empty-match rules differ) the scan gives up and the caller uses the
combined pattern (rare, still exact).
"""

from __future__ import annotations

import re
from typing import Iterator

import _sre

try:                                                      # Python 3.11+
    from re import _parser
    from re._casefix import _EXTRA_CASES
except ImportError:                                       # pragma: no cover  (older Pythons: no fast scan)
    _parser = None
    _EXTRA_CASES = None

MAX_LEAD = 6                                              # a lead longer than this is cut (still a prefix)
MAX_LEADS = 256                                           # more expansions than this: the lead stops growing
MAX_RANGE = 64                                            # a character range wider than this ends the lead
MAX_SHORT = 3                                             # more 1-character leads than this: no lead
KEY = 4                                                   # prefix length the per-text index is keyed by


class EmptyMatch(Exception):
    """The combined pattern matched the empty string: the caller falls back to the combined pattern."""


# --------------------------------------------------------------------------- #
# Case folding as the regex engine does it
# --------------------------------------------------------------------------- #

_fold: dict[int, int] = {}


def _folded(code: int) -> int:
    found = _fold.get(code)
    if found is None:
        lower = _sre.unicode_tolower(code)
        found = min((lower, *_EXTRA_CASES.get(lower, ()))) if _EXTRA_CASES else lower
        _fold[code] = found
    return found


def fold(text: str) -> str:
    """The text with every character replaced by its case class's representative (same length)."""
    for char in set(text):
        _folded(ord(char))
    return text.translate(_fold)


_PLACES = re.compile(r"(?<!\w)|(?!\w)")                 # every position not strictly inside a word


class _Index:
    """One text's folded form and, per lead length, where each folded prefix starts at a word boundary (a position
    not strictly inside a word: where `(?<!\\w)` or `\\b` can hold); built once per text, shared by every agent."""

    def __init__(self, text: str):
        self.text = text
        self.folded = fold(text)
        self.places = [match.start() for match in _PLACES.finditer(text)]
        self._tables: dict[int, dict[str, list[int]]] = {}

    def table(self, size: int) -> dict[str, list[int]]:
        """{folded prefix of `size` characters: the boundary positions it starts at}."""
        table = self._tables.get(size)
        if table is None:
            table = {}
            for place in self.places:
                table.setdefault(self.folded[place:place + size], []).append(place)
            self._tables[size] = table
        return table


_last: _Index | None = None


def _index(text: str) -> _Index:
    """The index of the last text (one turn checks the same text against every agent)."""
    global _last
    index = _last
    if index is None or (index.text is not text and index.text != text):
        index = _last = _Index(text)
    return index


# --------------------------------------------------------------------------- #
# Leads of a "re:" trigger, from its parse tree
# --------------------------------------------------------------------------- #

def _options(op, av) -> tuple[set[str], bool] | None:
    """The strings the item matches (complete = it always matches exactly one of them) or None (unknown)."""
    name = getattr(op, "name", "")
    if name == "LITERAL":
        return {chr(av)}, True
    if name == "IN":
        chars: set[str] = set()
        for item_op, item_av in av:
            if getattr(item_op, "name", "") == "LITERAL":
                chars.add(chr(item_av))
            elif getattr(item_op, "name", "") == "RANGE" and item_av[1] - item_av[0] < MAX_RANGE:
                chars.update(chr(code) for code in range(item_av[0], item_av[1] + 1))
            else:
                return None
        return chars, True
    if name in ("SUBPATTERN", "ATOMIC_GROUP"):
        return _sequence(av[-1] if name == "SUBPATTERN" else av)
    if name == "BRANCH":
        found, complete = set(), True
        for branch in av[1]:
            strings, branch_complete = _sequence(branch)
            found |= strings
            complete = complete and branch_complete
        return found, complete
    if name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
        low, high, item = av
        strings, complete = _sequence(item)
        if low == 0 and high == 1:
            return strings | {""}, complete
        if low >= 1:
            return strings, complete and low == high == 1
    return None


def _sequence(items) -> tuple[set[str], bool]:
    """The prefixes every match of the sequence starts with, and whether they are its whole matches."""
    prefixes = {""}
    for op, av in items:
        if getattr(op, "name", "") in ("AT", "ASSERT", "ASSERT_NOT"):         # zero-width: \b, ^, lookarounds
            continue
        options = _options(op, av)
        if options is None or len(prefixes) * len(options[0]) > MAX_LEADS:
            return prefixes, False
        prefixes = {a + b for a in prefixes for b in options[0]}
        if not options[1] or min(len(p) for p in prefixes) >= MAX_LEAD:
            return prefixes, False
    return prefixes, True


def _at_boundary(items) -> bool:
    """True when every match starts where a (Unicode) `\\b` holds: a `\\b` before anything is consumed."""
    for op, av in items:
        name = getattr(op, "name", "")
        if name == "AT":
            if getattr(av, "name", "") == "AT_BOUNDARY":
                return True
            continue
        if name in ("ASSERT", "ASSERT_NOT"):
            continue
        if name == "SUBPATTERN":
            return not av[1] & (re.ASCII | re.LOCALE) and _at_boundary(av[-1])
        if name == "BRANCH":
            return all(_at_boundary(branch) for branch in av[1])
        return False
    return False


def regex_leads(source: str) -> tuple[set[str], bool] | None:
    """The leads of a "re:" branch and whether it starts at a word boundary, or None when it may start with anything."""
    if _parser is None:
        return None
    try:
        parsed = _parser.parse(source, re.IGNORECASE)
        strings, _ = _sequence(parsed)
        anchored = _at_boundary(parsed)
    except Exception:                                     # an unexpected parse shape: no fast path for it
        return None
    if not strings or "" in strings or sum(len(s) == 1 for s in strings) > MAX_SHORT:
        return None                                       # (many 1-character leads find more starts than they skip)
    return {s[:MAX_LEAD] for s in strings}, anchored


# --------------------------------------------------------------------------- #
# The scan
# --------------------------------------------------------------------------- #

def _trie(leads: set[str]) -> str:
    """A regex matching where any lead starts (a shorter lead makes its longer ones redundant)."""
    root: dict = {}
    for lead in sorted(leads, key=len):
        node = root
        for char in lead:
            if node.get("") is True:
                break
            node = node.setdefault(char, {})
        else:
            node.clear()
            node[""] = True

    def emit(node: dict) -> str:
        if node.get("") is True:
            return ""
        parts = [re.escape(char) + emit(child) for char, child in sorted(node.items())]
        return parts[0] if len(parts) == 1 else "(?:" + "|".join(parts) + ")"

    return emit(root)


class TriggerScan:
    """The fast scan of one combined trigger pattern."""

    def __init__(self, combined: re.Pattern, anchored: set[str], loose: set[str], anywhere: re.Pattern | None):
        self.combined = combined
        self.anchored: dict[int, dict[str, list[str]]] = {}  # leads at a word boundary: {key size: {key: leads}}
        for lead in sorted({fold(lead) for lead in anchored}):
            size = min(len(lead), KEY)
            self.anchored.setdefault(size, {}).setdefault(lead[:size], []).append(lead)
        self.loose = re.compile(_trie({fold(lead) for lead in loose})) if loose else None
        self.anywhere = anywhere                          # the "re:" branches when one of them has no lead

    def _starts(self, text: str) -> list[int]:
        index = _index(text)
        starts: set[int] = set()
        for size, keyed in self.anchored.items():
            table = index.table(size)
            common = keyed.keys() & table.keys() if len(keyed) < len(table) else table.keys() & keyed.keys()
            for key in common:
                places = table[key]
                for lead in keyed[key]:
                    starts.update(places if len(lead) == size else
                                  [p for p in places if index.folded.startswith(lead, p)])
        for pattern, subject in ((self.loose, index.folded), (self.anywhere, text)):
            if pattern is None:
                continue
            at = 0
            while at <= len(subject):
                match = pattern.search(subject, at)
                if match is None:
                    break
                starts.add(match.start())
                at = match.start() + 1
        return sorted(starts)

    def matches(self, text: str) -> Iterator[re.Match]:
        """The combined pattern's finditer matches (all non-empty); raises EmptyMatch where an empty one would come."""
        end = 0
        for start in self._starts(text):
            if start < end:
                continue
            match = self.combined.match(text, start)
            if match is None:
                continue
            if match.end() == start:
                raise EmptyMatch
            yield match
            end = match.end()


def build(combined: re.Pattern, parts: list[tuple[str, str, str]]) -> TriggerScan | None:
    """The scan of `combined` = "|".join(source) of parts (kind "w" / "r", source, a word trigger's first word);
    None when the fast path does not apply (the caller uses the combined pattern)."""
    if _parser is None or _EXTRA_CASES is None:
        return None
    anchored: set[str] = set()
    loose: set[str] = set()
    regexes, open_regex = [], False
    for kind, source, first_word in parts:
        if kind == "w":                                   # (?<!\w) first: it starts at a word boundary
            anchored.add(first_word)
            continue
        regexes.append(source)
        found = regex_leads(source)
        if found is None:
            open_regex = True
        else:
            (anchored if found[1] else loose).update(found[0])
    anywhere = re.compile("|".join(regexes), re.IGNORECASE) if open_regex else None
    return TriggerScan(combined, anchored, loose, anywhere)
