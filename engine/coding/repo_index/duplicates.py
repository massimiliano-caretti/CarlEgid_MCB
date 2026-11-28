"""
"Search before writing": when an edit adds a NEW function or class, look for existing symbols with a similar name,
signature or docstring and, if a likely duplicate exists, return a short note for the model
("similar existing helpers: utils.slugify (utils.py:12) — reuse instead of re-implementing?").

The note is advisory (the edit is already applied) and given once per new symbol per conversation.
"""

from __future__ import annotations

import difflib
import re
import threading
from collections import OrderedDict

from engine.coding.repo_index import extractors
from engine.coding.repo_index.index import RepoIndex, normalized_name
from engine.coding.repo_index.resolver import module_name, split_identifier

THRESHOLD = 0.62
MAX_MATCHES = 3
MAX_CANDIDATES = 400
MAX_NEW_SYMBOLS = 8
SEEN_LIMIT = 5000
GENERIC_WORDS = {
    "get", "set", "make", "do", "to", "from", "compute", "calc", "calculate", "build", "create", "new", "handle",
    "process", "run", "util", "utils", "helper", "helpers", "the", "a", "an", "of", "for", "and", "by", "with", "is",
    "has", "str", "string", "value", "values", "data", "obj", "item", "items", "func", "fn", "impl", "my", "on", "in",
    "init", "main", "default", "generate", "gen", "apply", "perform", "execute", "check", "load", "save", "read", "write",
    "parse", "format", "convert", "update", "add", "remove", "delete", "find", "list", "all", "one", "text", "result",
}
COMMON_NAMES = {
    "__init__", "__repr__", "__str__", "__eq__", "__hash__", "__call__", "__enter__", "__exit__", "main", "run", "setup",
    "teardown", "get", "set", "update", "close", "open", "start", "stop", "render", "handle", "execute", "process",
    "to_dict", "from_dict", "validate", "save", "load", "reset", "clear", "describe", "build", "apply", "constructor",
    "toString", "equals", "hashCode", "new", "default", "drop", "fmt", "clone", "next", "init", "index", "show", "create",
    "destroy", "store", "edit", "test", "call", "invoke", "dispatch", "format", "parse", "read", "write", "name", "value",
}
DOC_STOPWORDS = {"the", "a", "an", "of", "to", "and", "or", "in", "is", "for", "with", "on", "by", "it", "this", "that",
                 "as", "be", "from", "returns", "return", "given", "if", "at"}

_seen: "OrderedDict[tuple, bool]" = OrderedDict()
_seen_lock = threading.Lock()


def _stem(word: str) -> str:
    for suffix in ("ification", "ifying", "ified", "ization", "izing", "ized", "ify", "ize", "ise", "ing", "ed", "er",
                   "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def name_tokens(name: str) -> set[str]:
    return {_stem(w) for w in split_identifier(name) if w not in GENERIC_WORDS and len(w) >= 2}


def _doc_tokens(doc: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[a-z]{3,}", (doc or "").lower()) if w not in DOC_STOPWORDS}


def _param_count(signature: str) -> int:
    inside = signature.split("(", 1)[1].rsplit(")", 1)[0] if "(" in signature else ""
    params = [p for p in inside.split(",") if p.strip() and p.strip() not in ("self", "cls", "&self", "&mut self", "this")]
    return len(params)


def similarity(new: extractors.SymbolFact, name: str, signature: str, doc: str) -> float:
    """0..1 likelihood that an existing symbol does what the new one does (name, then docstring and arity)."""
    a, b = normalized_name(new.name), normalized_name(name)
    if not a or not b:
        return 0.0
    if a == b:
        score = 1.0
    else:
        tokens_a, tokens_b = name_tokens(new.name), name_tokens(name)
        jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b) if tokens_a and tokens_b else 0.0
        ratio = difflib.SequenceMatcher(None, a, b).ratio()
        score = max(jaccard, ratio * 0.9 if ratio >= 0.8 else 0.0)
        if tokens_a and tokens_b and (tokens_a <= tokens_b or tokens_b <= tokens_a) and tokens_a & tokens_b:
            score = max(score, 0.7)
    doc_a, doc_b = _doc_tokens(new.doc), _doc_tokens(doc)
    if doc_a and doc_b:
        overlap = len(doc_a & doc_b) / len(doc_a | doc_b)
        if overlap >= 0.3:
            score += 0.15
        elif score < THRESHOLD and overlap >= 0.6:
            score = max(score, 0.65)
    if signature and new.signature and _param_count(signature) == _param_count(new.signature):
        score += 0.05
    return min(score, 1.0)


def added_symbols(relative: str, before: str | None, after: str | None) -> list[extractors.SymbolFact]:
    """Functions / classes present after the edit but not before (by qualified name)."""
    if not after:
        return []
    new_facts = extractors.extract(relative, after)
    old_names = {s.qualname for s in extractors.extract(relative, before).symbols} if before else set()
    added = [s for s in new_facts.symbols if s.kind in ("function", "method", "class") and s.qualname not in old_names]
    return added[:MAX_NEW_SYMBOLS]


def _candidates(index: RepoIndex, symbol: extractors.SymbolFact) -> list:
    tokens = sorted(name_tokens(symbol.name), key=len, reverse=True)
    norm = normalized_name(symbol.name)
    columns = ("SELECT s.id, s.name, s.kind, s.line, s.container, s.signature, s.doc, s.file_id, f.path FROM symbols s "
               "JOIN files f ON f.id = s.file_id WHERE f.is_test = 0 AND s.kind IN ('function', 'method', 'class') ")
    rows = {r["id"]: r for r in index.query(columns + "AND s.name_norm = ? LIMIT 50", (norm,))}
    for token in tokens[:4]:
        if len(token) < 3:
            continue
        for row in index.query(columns + f"AND s.name_norm LIKE ? LIMIT {MAX_CANDIDATES // 4}", (f"%{token}%",)):
            rows.setdefault(row["id"], row)
    if symbol.doc:
        words = sorted(_doc_tokens(symbol.doc), key=len, reverse=True)[:2]
        for word in words:
            if len(word) >= 5:
                for row in index.query(columns + "AND s.doc LIKE ? LIMIT 40", (f"%{word}%",)):
                    rows.setdefault(row["id"], row)
    return list(rows.values())


def similar_symbols(index: RepoIndex, relative: str, symbol: extractors.SymbolFact,
                    added_names: set[str]) -> list[tuple[float, object]]:
    if symbol.name in COMMON_NAMES or symbol.name.startswith("test") or len(normalized_name(symbol.name)) < 4:
        return []
    if symbol.name.startswith("__") and symbol.name.endswith("__"):
        return []
    matches: list[tuple[float, object]] = []
    for row in _candidates(index, symbol):
        same_file = row["path"] == relative
        if same_file and (row["name"] in added_names or row["name"] == symbol.name):
            continue                                   # the new symbol itself (already re-indexed) or its siblings
        if row["name"] in COMMON_NAMES:
            continue
        if (symbol.kind == "class") != (row["kind"] == "class"):
            continue
        if symbol.kind != "class" and row["kind"] == "method" and symbol.kind == "method" \
                and row["name"] == symbol.name:
            continue                                   # an override / interface implementation, not a duplicate
        score = similarity(symbol, row["name"], row["signature"] or "", row["doc"] or "")
        if row["kind"] == "method" and symbol.kind == "function":
            score -= 0.05
        if score >= THRESHOLD:
            matches.append((score, row))
    matches.sort(key=lambda item: (-item[0], item[1]["path"], item[1]["line"]))
    return matches[:MAX_MATCHES]


def _label(row) -> str:
    container = row["container"] or ""
    module = module_name(row["path"])
    qualified = f"{container}.{row['name']}" if container else row["name"]
    return f"{module}.{qualified}" if module and "/" not in module else qualified


def _first_time(key: tuple) -> bool:
    with _seen_lock:
        if key in _seen:
            return False
        _seen[key] = True
        while len(_seen) > SEEN_LIMIT:
            _seen.popitem(last=False)
        return True


def duplicate_note(index: RepoIndex, relative: str, before: str | None, after: str | None,
                   conversation_id: str = "") -> str:
    """The note for the new symbols of an edit that look like existing helpers ("" when none)."""
    added = added_symbols(relative, before, after)
    if not added:
        return ""
    added_names = {s.name for s in added}
    lines: list[str] = []
    for symbol in added:
        key = (conversation_id, str(index.root), relative, symbol.qualname)
        matches = similar_symbols(index, relative, symbol, added_names)
        if not matches or not _first_time(key):
            continue
        found = ", ".join(f"{_label(row)} ({row['path']}:{row['line']})" for _, row in matches)
        lines.append(f"new {symbol.kind} `{symbol.name}`: similar existing {'classes' if symbol.kind == 'class' else 'helpers'}: "
                     f"{found} — reuse instead of re-implementing?")
    if not lines:
        return ""
    return ("[Search before writing] " + lines[0] if len(lines) == 1 else
            "[Search before writing]\n" + "\n".join(f"- {line}" for line in lines))


def reset_seen() -> None:
    with _seen_lock:
        _seen.clear()
