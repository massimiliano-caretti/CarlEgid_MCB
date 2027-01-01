"""
The native candidate of the port "tokenize" (engine/core/ports.py; PERF-8): carlegid_native's tokenizer
(native/carlegid_native/src/tokens.rs, docs/NATIVE.md) with Python's own character rules, the same tokens as
index.tokenize_reference. It lives beside the tokenizer, not in engine/core/native_ports.py: it needs the stopwords
and the Python tokenizer, and engine.core imports no other engine package.

Importing this module raises ImportError when the library is not built here or was built before it had a tokenizer:
the port then keeps index.tokenize_fast.
"""

from __future__ import annotations

import re

from engine.agents.virtual_context.index import STOPWORDS, tokenize_fast
from engine.core.native_library import load

_native = load()                          # ImportError: not built, not loadable or another API
if not hasattr(_native, "tokenize"):
    raise ImportError("carlegid_native was built before PERF-8: no tokenizer (python scripts/install/build_native.py)")

WIDE_WORD = re.compile(r"[^\x00-\xff](?<=\w)")         # a character beyond Latin-1 that \w matches


def _rules() -> tuple[bytes, ...]:
    """
    Python's own rules for the 256 Latin-1 characters: which ones re's \\w and \\d match (bit 1 and bit 2), str.lower()
    of each, and the stopwords; () when a lowered character is not one Latin-1 character (no Python so far), and then
    the Python tokenizer always runs.
    """
    word, digit = re.compile(r"\w"), re.compile(r"\d")
    characters = [chr(code) for code in range(256)]
    lowered = [character.lower() for character in characters]
    if any(len(character) != 1 or ord(character) > 255 for character in lowered):
        return ()
    classes = bytes((1 if word.fullmatch(c) else 0) | (2 if digit.fullmatch(c) else 0) for c in characters)
    return classes, "".join(lowered).encode("latin-1"), "\n".join(sorted(STOPWORDS)).encode("latin-1")


RULES = _rules()


def tokenize(text: str) -> list[str]:
    """
    index.tokenize_reference: natively when every letter and digit of the text is a Latin-1 character (code, English
    and Italian prose), by tokenize_fast when one lies beyond (CJK, Greek, Cyrillic...). The other characters beyond
    Latin-1 (curly quotes, dashes, the euro sign, emoji, lone surrogates) only separate words and paths, as "?"
    does: they pass as "?". The library works with the GIL released.
    """
    if not RULES:
        return tokenize_fast(text)
    try:
        data = text.encode("latin-1")
    except UnicodeEncodeError:
        if WIDE_WORD.search(text):
            return tokenize_fast(text)
        data = text.encode("latin-1", "replace")
    joined = _native.tokenize(data, *RULES)
    return joined.decode("latin-1").split("\n") if joined else []
