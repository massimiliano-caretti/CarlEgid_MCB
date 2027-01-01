"""
PERF-8: the faster archive tokenizer and BM25 build give exactly what they gave before. The implementation of
G:001.0773 is kept here as the reference (tokenize_fast and Bm25Index.add as they were), and the shipped one is
compared with it and with tokenize_reference on thousands of generated texts (paths, identifiers, numbers, stopwords,
Italian and English prose, accents, CJK, emoji, combining marks, final sigma, Kelvin sign, Unicode digits, lone
surrogates) and on excerpts of the engine's own code: the same tokens in the same order, the same index state and
the same scores to the last bit.
"""

from __future__ import annotations

import random
import re
from collections import Counter
from pathlib import Path

import pytest

from engine.agents.virtual_context import index as module
from engine.agents.virtual_context.index import Bm25Index, tokenize_fast, tokenize_reference
from engine.core import ports

ROOT = Path(__file__).resolve().parents[4]

# --------------------------------------------------------------------------- #
# G:001.0773's implementation, verbatim (the reference of this test)
# --------------------------------------------------------------------------- #

OLD_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)*")
OLD_PATHLIKE = re.compile(r"[\w.-]+(?:/[\w.-]+)+|[\w-]+\.[A-Za-z]{1,5}\b")
OLD_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
OLD_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "it", "for", "on", "with", "as", "at", "by", "be", "this",
    "that", "from", "are", "was", "if", "not", "no", "self", "none", "true", "false", "return", "def", "class",
    "import", "line", "lines", "il", "la", "di", "che", "e", "un", "una", "per", "con", "del", "della",
}
OLD_RUN = re.compile(r"[\w./-]+")


def old_expand(word: str) -> tuple[str, ...]:
    lowered = word.lower()
    if lowered in OLD_STOPWORDS or len(lowered) < 2:
        return ()
    found = [lowered]
    if "_" in word or not word.islower():
        parts = [p.lower() for piece in word.split("_") for p in OLD_CAMEL.findall(piece)]
        if len(parts) > 1:
            found += [p for p in parts if len(p) > 1 and p not in OLD_STOPWORDS]
    return tuple(found)


def old_tokenize_fast(text: str) -> list[str]:
    tokens: list[str] = []
    for run in OLD_RUN.findall(text):
        if "/" in run or "." in run.rstrip("."):
            tokens.extend(match.lower() for match in OLD_PATHLIKE.findall(run))
    for word in OLD_WORD.findall(text):
        tokens.extend(old_expand(word))
    return tokens


class OldBm25Index(Bm25Index):
    def add(self, chunk_id: int, text: str) -> None:
        counts = Counter(old_tokenize_fast(text))
        position = len(self.ids)
        self.ids.append(chunk_id)
        self.freqs.append(counts)
        self.lengths.append(sum(counts.values()))
        self.total_length += self.lengths[-1]
        self.df.update(counts.keys())
        for term in counts:
            self.postings.setdefault(term, []).append(position)
        self.last_id = max(self.last_id, chunk_id)


# --------------------------------------------------------------------------- #
# Generated texts
# --------------------------------------------------------------------------- #

FRAGMENTS = (
    "engine/agents/virtual_context/index.py", "~/notes/2026-12-21.md", "./a", "../b/c", "/", "//", "a//b", "a/", "/a",
    "a.b.py", "file.tar.gz", "ab.cdefgh.py", "x.PY", "a.toolong", "a.py2", "a.pyè", "a.py_x", "v1.2.3", "1.2.3.",
    "3.14", "1..2", "..", "...", ".hidden", "word.", "end..", "-", "--x", "a-b.c-d/e", "_", "__init__", "_x_", "x__y",
    "parseConfig", "HTTPServerError", "XMLHttpRequest", "getHTTP2Response", "ABC", "aBC", "Abc", "timeout_ms",
    "snake_case_name", "MAX_VALUE_2", "a1b2", "0x1F", "007", "il", "la", "di", "e", "The", "SELF", "None", "return",
    "perché", "città", "l'archivio", "dell'utente", "È", "naïve", "café", "straße", "İstanbul", "ΣΑΣ", "ΌΣΟΣ.Σ",
    "\u212aelvin", "K.py", "\u212a/x", "东京/数据.py", "日本語のテキスト", "数据库连接", "한국어", "😀", "🚀🔥",
    "👩\u200d💻", "e\u0301", "a\u0301b.py", "\u0345", "a\u200bb", "\u00a0", "ﬁle.txt", "ǅemal", "Ωmega", "x²", "²/3",
    "½", "٣٤٥", "١.٢", "x٣", "₂", "Ⅻ", "Ａｂｃ.ｐｙ", "𝔘𝔫𝔦/𝔠𝔬𝔡𝔢", "\ud800", "a\udfffb", "\x00", "\t", "\n", "\r\n",
    "https://example.org/a/b?c=1#d", "C:\\Users\\x\\file.py", "a.b/c.d", "a/b.c/d", "x.y.z/w", "1.2/3.4", "a_b.c_d",
)
ALPHABET = "aZ_b/9.c -èΣ٣😀\u0301\u212a\n"
# Texts of Latin-1 characters only (the native tokenizer's share): every one of the 256 characters can appear
LATIN = "".join(chr(code) for code in range(256))
LATIN_FRAGMENTS = tuple(fragment for fragment in FRAGMENTS if max(map(ord, fragment), default=0) < 256) + (
    "ªº", "µs", "x²³¹", "¼½¾", "ÀÉÎÕÜÿ", "×÷", "\xad", "\x85", "Straße.py", "PERCHÉ", "AÀaà_ÆØ", "1½.py", "é/è.ç",
    "ª.py", "a.ÿ", "a.bª", "ÞORN", "ðe", "Ñandú", "à-la.md", "x\xa0y/z", "\x00a.py", "Ab\xadC",
)


def generated_texts(count: int, seed: int, latin_only: bool = False) -> list[str]:
    rng = random.Random(seed)
    alphabet = "aZ_b/9.c -èªµ²½ß×ÿ\xad\x00\n" if latin_only else ALPHABET
    fragments = LATIN_FRAGMENTS if latin_only else FRAGMENTS
    texts = ["", " ", ".", "/", "il la di", "a", LATIN] + ([] if latin_only else ["Σ", "\ud800"])
    while len(texts) < count:
        if rng.random() < 0.4:
            texts.append("".join(rng.choice(alphabet) for _ in range(rng.randint(0, 80))))
            continue
        if latin_only and rng.random() < 0.1:
            texts.append("".join(rng.choice(LATIN) for _ in range(rng.randint(0, 60))))
            continue
        pieces = []
        for _ in range(rng.randint(1, 30)):
            piece = rng.choice(fragments)
            if rng.random() < 0.3:
                piece += rng.choice(fragments)                    # glued: new runs, new boundaries
            pieces.append(piece)
            pieces.append(rng.choice((" ", " ", "\n", ", ", "(", ")", ": ", "'", '"', "=", "", "\t")))
        texts.append("".join(pieces))
    return texts


def code_excerpts(count: int) -> list[str]:
    files = sorted((ROOT / "engine").rglob("*.py"))
    stride = max(1, len(files) // count)
    excerpts = []
    for path in files[::stride][:count]:
        text = path.read_text(encoding="utf-8", errors="replace")
        middle = len(text) // 3
        excerpts.append(f"tool {path.relative_to(ROOT).as_posix()}\n{text[middle:middle + 1500]}")
    return excerpts


@pytest.fixture(scope="module")
def texts() -> list[str]:
    return generated_texts(5000, 8) + generated_texts(3000, 9, latin_only=True) + code_excerpts(400)


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #

def test_the_same_tokens_in_the_same_order(texts):
    module._expansions.clear()
    for text in texts:
        expected = old_tokenize_fast(text)
        assert tokenize_fast(text) == expected, text
        assert tokenize_reference(text) == expected, text
    for text in texts:                                     # again with every expansion remembered
        assert tokenize_fast(text) == old_tokenize_fast(text), text


def test_every_installed_implementation_of_the_port_gives_the_same_tokens(texts):
    for label, function in ports.implementations("tokenize"):
        for text in texts[::3]:
            assert function(text) == old_tokenize_fast(text), (label, text)


def test_the_path_runs_are_the_runs_holding_a_slash_or_an_inner_dot(texts):
    for text in texts:
        assert module.PATH_RUN.findall(text) == [run for run in OLD_RUN.findall(text)
                                                 if "/" in run or "." in run.rstrip(".")], text
        assert module.PATHLIKE_FAST.findall(text) == OLD_PATHLIKE.findall(text), text


def test_a_full_memo_keeps_the_tokens_and_stops_growing(monkeypatch, texts):
    module._expansions.clear()
    monkeypatch.setattr(module, "MEMO_WORDS", 50)
    for text in texts[:300]:
        assert tokenize_fast(text) == old_tokenize_fast(text), text
    assert len(module._expansions) == 50
    module._expansions.clear()


def test_the_index_state_and_the_scores_are_the_same_to_the_last_bit(texts):
    rng = random.Random(5)
    new, old = Bm25Index(), OldBm25Index()
    order = list(range(len(texts)))
    rng.shuffle(order)
    for chunk_id, position in enumerate(order, 1):
        new.add(chunk_id * 3, texts[position])
        old.add(chunk_id * 3, texts[position])
    assert new.ids == old.ids and new.freqs == old.freqs and new.lengths == old.lengths
    assert new.df == old.df and new.postings == old.postings
    assert list(new.df) == list(old.df) and list(new.postings) == list(old.postings)
    assert (new.total_length, new.last_id) == (old.total_length, old.last_id)
    vocabulary = sorted(new.df)
    for _ in range(300):
        query = rng.sample(vocabulary, rng.randint(1, 6)) + rng.sample(vocabulary, rng.randint(0, 2))
        found, expected = new.search(query, top_k=50), old.search(query, top_k=50)
        assert [chunk for chunk, _ in found] == [chunk for chunk, _ in expected]
        assert [score.hex() for _, score in found] == [score.hex() for _, score in expected]
