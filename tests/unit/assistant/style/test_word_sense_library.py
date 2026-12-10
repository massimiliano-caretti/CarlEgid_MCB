"""
engine/assistant/style/word_sense.py, stage two: a real word with the wrong meaning decided from library counts. The
offline library is faked (a dictionary of page counts), so no ZIM and no libzim are needed.
"""

from __future__ import annotations

import sys
import types

import pytest

from engine.assistant.style import word_sense

LINE = "Una famosa vignetta di Basilea dove il sole illumina i filari e il vino."
PAGES = {"vignetta": 4000, "vigneto": 6000, "filari": 3000, "vino": 20000, "basilea": 5000, "sole": 50000,
         "illumina": 900, "matura": 2500, "famosa": 59000,
         "vigneto filari": 2500, "vignetta filari": 5, "vigneto vino": 4000, "vignetta vino": 40,
         "vigneto matura": 900, "vignetta matura": 20, "vigneto illumina": 30, "vignetta illumina": 30,
         "vigneto basilea": 40, "vignetta basilea": 40, "vigneto sole": 600, "vignetta sole": 300,
         "vigneto famosa": 300, "vignetta famosa": 300}


@pytest.fixture
def library(monkeypatch):
    """A fake library: word_sense's page counts and confusables, its searcher 'open'."""
    monkeypatch.setattr(word_sense, "_count", lambda query: PAGES.get(query, 0))
    monkeypatch.setattr(word_sense, "confusables", lambda word: ("vigneto",) if word == "vignetta" else ())
    monkeypatch.setattr(word_sense, "_searcher", lambda: object())
    monkeypatch.setitem(word_sense.LIBRARY, "path", "/fake/wikipedia_it.zim")
    word_sense._misused.cache_clear()
    yield
    word_sense._misused.cache_clear()


def test_the_context_fits_the_near_noun_better(library):
    context = ["filari", "vino", "illumina", "basilea", "sole"]
    assert word_sense.better_word("vignetta", context) == "vigneto"
    gains = word_sense.gains("vignetta", "vigneto", ["filari", "vino", "illumina"])
    assert len(gains) == 3 and gains[0] == max(gains) > 0 > gains[2]
    assert word_sense.better_word("vignetta", ["basilea", "illumina"]) == ""        # no context word favours it
    assert word_sense.better_word("vignetta", ["filari"]) == ""                     # fewer than SUPPORT words
    assert word_sense.better_word("finestra", context) == ""                        # no confusable


def test_rare_or_very_different_words_are_never_compared(library, monkeypatch):
    monkeypatch.setattr(word_sense, "_count", lambda query: {"vignetta": 50}.get(query, 0))
    assert word_sense.better_word("vignetta", ["filari", "vino"]) == ""
    monkeypatch.setattr(word_sense, "_count", lambda query: {"vignetta": 4000, "vigneto": 900_000}.get(query, 0))
    assert word_sense.better_word("vignetta", ["filari", "vino"]) == ""


def test_a_line_s_misused_noun_its_sentence_and_its_note(library):
    spots = word_sense.misused(LINE)
    assert [(spot.word, spot.better, LINE[spot.start:spot.end]) for spot in spots] == [
        ("vignetta", "vigneto", "vignetta")]
    assert word_sense.named(spots) == '"vignetta" (perhaps "vigneto")'
    sentences = word_sense.sentences(LINE + " Poi siamo tornati.")
    assert len(sentences) == 1 and sentences[0][0] == 0 and "vigneto" in sentences[0][2]
    assert word_sense.found(LINE) == [("misused_word", sentences[0][0], sentences[0][1])]
    assert word_sense.sentences(LINE, language="en") == []
    assert word_sense.misused("Una \"vignetta\" tra virgolette.") == []          # quoted words are left alone


def test_nothing_without_a_library(monkeypatch):
    monkeypatch.setattr(word_sense, "_searcher", lambda: None)
    monkeypatch.setitem(word_sense.LIBRARY, "path", "")
    assert word_sense.misused(LINE) == [] and word_sense.sentences(LINE) == []


def test_configure_and_the_searcher_without_libzim(monkeypatch):
    saved = dict(word_sense.LIBRARY)
    monkeypatch.setitem(sys.modules, "libzim", None)                 # an import of it fails
    monkeypatch.setitem(sys.modules, "libzim.search", None)
    try:
        word_sense.configure("/no/such/file.zim")
        assert word_sense.LIBRARY["path"] == "/no/such/file.zim" and word_sense.LIBRARY["searcher"] is None
        assert word_sense._searcher() is None and word_sense.LIBRARY["failed"] is True
        word_sense._count.cache_clear()
        assert word_sense.pages("vigneto") == -1
    finally:
        word_sense.configure(saved["path"])
        word_sense.LIBRARY.update(saved)
        word_sense._count.cache_clear()


def test_the_searcher_counts_pages_through_libzim(monkeypatch):
    class Query:
        def set_query(self, text):
            self.text = text
            return self

    class Searcher:
        def __init__(self, archive):
            self.archive = archive

        def search(self, query):
            if query.text == "boom":
                raise RuntimeError("broken index")
            return types.SimpleNamespace(getEstimatedMatches=lambda: len(query.text))

    from engine.domains.humanities.history import kiwix

    fake = types.ModuleType("libzim.search")
    fake.Query, fake.Searcher = Query, Searcher
    monkeypatch.setitem(sys.modules, "libzim", types.ModuleType("libzim"))
    monkeypatch.setitem(sys.modules, "libzim.search", fake)
    monkeypatch.setattr(kiwix, "open_archive", lambda path: types.SimpleNamespace(has_fulltext_index=True))
    saved = dict(word_sense.LIBRARY)
    try:
        word_sense.configure("/fake/library.zim")
        assert word_sense.pages("vigneto") == 7 and word_sense.pages("boom") == -1
        assert word_sense.LIBRARY["failed"] is False
    finally:
        word_sense.configure(saved["path"])
        word_sense.LIBRARY.update(saved)
        word_sense._count.cache_clear()


def test_the_distance_and_the_variants():
    assert word_sense._distance("vigneto", "vignetta", 2) == 2
    assert word_sense._distance("abcd", "abdc", 1) == 1                              # a swap is one edit
    assert word_sense._distance("abc", "abcdef", 1) == 2
    assert word_sense._variant("amico", "amica") and word_sense._variant("maratona", "maratoneta")
    assert not word_sense._variant("vigneto", "vignetta")
