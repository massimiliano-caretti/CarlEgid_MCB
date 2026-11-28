"""
One compiled reading of the pronunciation dictionary (engine/assistant/speech/pronunciation.py): every entry that
applies to a language and an engine folded into ONE regular expression, applied in one pass.

The plain words (no wildcard, no regular expression) - nearly every entry - go into four prefix trees, by whole word
or not and by case or not: the expression tests a character set at each position instead of trying every word, so a
sentence costs about the same with 5 or 500 entries. The tree prefers the longest word; the word found is then looked
up (in lower case unless its case must match), the user's own entry overriding a shared one with the same word.
Wildcard words and the owner's regular expressions follow, one alternative each, in their order.

  order at one position   whole words, words inside words (each: the case-matching ones first), wildcard words
                          (the longer first), regular expressions
"""

from __future__ import annotations

import re
from collections.abc import Callable

from engine.assistant.speech.pronunciation_entries import matches_language

PIPER, KOKORO_EN, PLAIN = "piper", "kokoro_en", "plain"
# the four trees: (group name, whole word, case must match)
TREES = (("_pdwc", True, True), ("_pdw", True, False), ("_pdsc", False, True), ("_pds", False, False))


def said(entry: dict, engine: str) -> str:
    """How the entry reaches this engine: its phonemes where the engine takes them, else the respelling."""
    ipa = entry.get("ipa") or ""
    if ipa and engine == PIPER:
        return f"[[ {ipa} ]]"
    if ipa and engine == KOKORO_EN:
        return f"[{entry['say']}](/{ipa}/)"
    return entry["say"]


def compile_reader(chosen: tuple[list[dict], list[dict]], language: str,
                   engine: str) -> Callable[[str], str] | None:
    """The substitution for these entries (the user's own, then the shared ones), or None when none applies."""
    words: dict[str, dict[str, str]] = {name: {} for name, _, _ in TREES}
    others: list[tuple[tuple, dict]] = []
    for rank, entries in enumerate(reversed(chosen)):      # the shared first: the user's own then override them
        for entry in entries:
            if not entry.get("on", True) or not matches_language(entry, language):
                continue
            if entry.get("regex") or "*" in entry["word"]:
                others.append((_rank(entry, -rank), entry))
                continue
            name = _tree(entry)
            key = entry["word"] if entry.get("match_case") else entry["word"].lower()
            words[name][key] = said(entry, engine)
    if not others and not any(words.values()):
        return None
    parts = [f"(?P<{name}>{_tree_pattern(words[name], whole, case)})" for name, whole, case in TREES if words[name]]
    replies: dict[str, str] = {}
    for number, (_, entry) in enumerate(sorted(others, key=lambda item: item[0])):
        name = f"_pd{number}"
        parts.append(f"(?P<{name}>{_pattern(entry)})")
        replies[name] = said(entry, engine)
    expression = re.compile("|".join(parts))
    lower = {name for name, _, case in TREES if not case}

    def reply(match: re.Match) -> str:
        name = match.lastgroup
        if name in words:
            text = match.group(name)
            return words[name].get(text.lower() if name in lower else text, text)
        return replies[name] if match.end() > match.start() else ""     # a lookaround-only expression adds nothing

    return lambda text: expression.sub(reply, text)


def _tree(entry: dict) -> str:
    whole, case = bool(entry.get("whole_word", True)), bool(entry.get("match_case"))
    return next(name for name, tree_whole, tree_case in TREES if (tree_whole, tree_case) == (whole, case))


def _rank(entry: dict, user_first: int) -> tuple:
    if entry.get("regex"):
        return (1, 0, user_first)
    return (0, -len(entry["word"].replace("*", "")), user_first)


def _tree_pattern(words: dict[str, str], whole: bool, case: bool) -> str:
    root: dict = {}
    for word in words:
        node = root
        for char in word:
            node = node.setdefault(char, {})
        node[""] = {}
    body = _branch(root)
    if whole:
        body = rf"(?<!\w){body}(?!\w)"
    return body if case else f"(?i:{body})"


def _branch(node: dict) -> str:
    """The tree below `node` as an expression: the longer words first (a word that ends here is optional)."""
    branches = [re.escape(char) + _branch(child) for char, child in sorted(node.items()) if char]
    if not branches:
        return ""
    body = branches[0] if len(branches) == 1 else "(?:" + "|".join(branches) + ")"
    return f"(?:{body})?" if "" in node else body


def _pattern(entry: dict) -> str:
    word = entry["word"]
    body = f"(?:{word})" if entry.get("regex") else re.escape(word).replace(r"\*", r"\w*")
    if entry.get("whole_word", True):
        body = rf"(?<!\w){body}(?!\w)"
    return body if entry.get("match_case") else f"(?i:{body})"


__all__ = ["KOKORO_EN", "PIPER", "PLAIN", "compile_reader", "said"]
