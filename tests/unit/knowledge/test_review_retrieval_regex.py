"""Review r8: the exact-term pattern of the document search must stay linear on long snake_case tokens."""

import re
import time

from engine.knowledge.retrieval import EXACT_TOKEN, exact_terms

# The pattern before the fix (reference semantics)
ORIGINAL = re.compile(r"^(?=.*\d)[\w./:#-]{2,}$|^\w+(?:[-_./:]\w+)+$|^[A-Z]{2,}\d*$|^[a-z]+[A-Z]\w*$"
                      r"|^[A-Z][a-z0-9]+[A-Z]\w*$")


def test_long_snake_case_token_does_not_backtrack_exponentially():
    token = "a_" * 40 + "#"                      # a token the pattern rejects at its last character
    started = time.monotonic()
    assert EXACT_TOKEN.match(token) is None
    assert exact_terms(f"what is my_{'x_' * 40}value=3 in the config?") is not None
    assert time.monotonic() - started < 1.0


def test_same_matches_as_before_on_ordinary_tokens():
    samples = ["INV-2024-0042", "ACME", "parseConfig", "ParseConfig", "a_b", "__init__", "a_", "_a", "a-b_", "a-_b",
               "a--b", "foo.bar", "x:y", "path/to/file.py", "hello", "ab", "a_b-c", "_", "a__b", "a._b", "snake_case_name",
               "v1.2", "AB12", "a-", "-a", "über_straße", "a_b_c_d", "a.b.", "a.", "A_B", "x_1"]
    for token in samples:
        assert bool(EXACT_TOKEN.match(token)) == bool(ORIGINAL.match(token)), token
