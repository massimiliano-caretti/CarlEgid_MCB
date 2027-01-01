"""
engine/domains/humanities/history/kiwix.py: the offline Wikipedia reader against a fake archive and a fake libzim (no
ZIM file, nothing downloaded).
"""

from __future__ import annotations

import sys
import types

import pytest

from engine.domains.humanities.history import kiwix


class Item:
    def __init__(self, content: str, mimetype: str = "text/html"):
        self.content, self.mimetype = content.encode("utf-8"), mimetype


class Entry:
    def __init__(self, path, title, html="", target=None, mimetype="text/html"):
        self.path, self.title, self._html, self._target, self._mime = path, title, html, target, mimetype
        self.is_redirect = target is not None

    def get_redirect_entry(self):
        return self._target

    def get_item(self):
        return Item(self._html, self._mime)


class Archive:
    has_fulltext_index = True
    has_title_index = True

    def __init__(self, entries):
        self.entries = {entry.path: entry for entry in entries}
        self.random = list(entries)

    def has_entry_by_path(self, path):
        if path == "boom":
            raise RuntimeError("bad path")
        return path in self.entries

    def get_entry_by_path(self, path):
        return self.entries[path]

    def has_entry_by_title(self, title):
        return any(entry.title == title for entry in self.entries.values())

    def get_entry_by_title(self, title):
        return next(entry for entry in self.entries.values() if entry.title == title)

    def get_random_entry(self):
        return self.random.pop(0)


ROME = Entry("A/Roma", "Roma", "<p>Roma &egrave; la capitale.</p><script>x()</script><a href=\"Tevere\">T</a>"
             "<a href=\"Tevere#storia\">T</a><a href=\"https://x.org\">x</a><a href=\"Lazio\">L</a>"
             "<a href=\"../../up\">u</a><a href=\"Roma\">self</a>")
TIBER = Entry("A/Tevere", "Tevere", "<h1>Tevere</h1><p>Fiume<br>di Roma</p>")
REDIRECT = Entry("A/Rome", "Rome", target=ROME)
LOOP = Entry("A/Loop", "Loop")
LOOP._target, LOOP.is_redirect = LOOP, True
IMAGE = Entry("I/logo.png", "logo", "png", mimetype="image/png")


@pytest.fixture
def archive():
    return Archive([ROME, TIBER, REDIRECT, LOOP, IMAGE])


@pytest.fixture
def libzim(monkeypatch):
    """A fake libzim: full-text results and title suggestions as fixed lists."""
    state = {"full": ["A/Roma", "A/Missing"], "suggest": ["A/Tevere"]}

    class Results:
        def __init__(self, paths):
            self.paths = paths

        def getResults(self, start, count):
            return self.paths[start:start + count]

    search = types.ModuleType("libzim.search")
    search.Query = type("Query", (), {"set_query": lambda self, text: self})
    search.Searcher = lambda archive: types.SimpleNamespace(search=lambda query: Results(state["full"]))
    suggestion = types.ModuleType("libzim.suggestion")
    suggestion.SuggestionSearcher = lambda archive: types.SimpleNamespace(
        suggest=lambda text: Results(state["suggest"]))
    reader = types.ModuleType("libzim.reader")
    reader.Archive = lambda path: ("opened", path) if not path.endswith("bad.zim") else (_ for _ in ()).throw(
        RuntimeError("not a ZIM"))
    for name, module in (("libzim", types.ModuleType("libzim")), ("libzim.search", search),
                         ("libzim.suggestion", suggestion), ("libzim.reader", reader)):
        monkeypatch.setitem(sys.modules, name, module)
    return state


def test_open_archive_says_what_is_missing(tmp_path, libzim, monkeypatch):
    with pytest.raises(kiwix.KiwixError, match="no ZIM file configured"):
        kiwix.open_archive("  ")
    with pytest.raises(kiwix.KiwixError, match="does not exist"):
        kiwix.open_archive(str(tmp_path / "none.zim"))
    good, bad = tmp_path / "wiki.zim", tmp_path / "bad.zim"
    good.write_bytes(b"zim")
    bad.write_bytes(b"zim")
    assert kiwix.open_archive(str(good)) == ("opened", str(good))
    with pytest.raises(kiwix.KiwixError, match="cannot be opened"):
        kiwix.open_archive(str(bad))
    monkeypatch.setitem(sys.modules, "libzim.reader", None)
    with pytest.raises(kiwix.KiwixError, match="libzim library is not installed"):
        kiwix.open_archive(str(good))


def test_search_full_text_then_titles(archive, libzim):
    assert kiwix.search(archive, "roma") == [("A/Roma", "Roma")]               # a missing path is skipped
    libzim["full"] = []
    assert kiwix.search(archive, "tevere") == [("A/Tevere", "Tevere")]
    archive.has_fulltext_index = False
    assert kiwix.search(archive, "tevere", limit=1) == [("A/Tevere", "Tevere")]


def test_entries_by_path_or_title_with_redirects(archive):
    assert kiwix.find_entry(archive, "A/Roma") is ROME
    assert kiwix.find_entry(archive, "Tevere") is TIBER                         # "A/Tevere"
    assert kiwix.find_entry(archive, "A/Rome") is ROME                          # a redirect followed
    assert kiwix.find_entry(archive, "A/Loop") is None                          # a redirect loop
    assert kiwix.find_entry(archive, "boom") is None and kiwix.find_entry(archive, "Nowhere") is None


def test_an_article_s_text_and_its_html(archive):
    assert kiwix.article(archive, "Roma") == ("Roma", "Roma è la capitale.\nT T x L u self")
    assert kiwix.article(archive, "A/Tevere")[1] == "Tevere\nFiume\ndi Roma"
    assert kiwix.entry_html(IMAGE) == "" and kiwix.entry_html(ROME, max_bytes=8) == "<p>Roma "
    with pytest.raises(kiwix.KiwixError, match="no article"):
        kiwix.article(archive, "Nowhere")


def test_a_random_article_is_an_html_page(archive):
    archive.random = [IMAGE, LOOP, REDIRECT]
    assert kiwix.random_article(archive) is ROME
    archive.random = [IMAGE]
    assert kiwix.random_article(archive, tries=3) is None                       # the list runs out: errors skipped


def test_the_links_of_an_article_inside_the_same_zim(archive):
    html = kiwix.entry_html(ROME)
    assert kiwix.links(archive, ROME, html) == ["A/Tevere"]
    assert kiwix.links(archive, ROME, html + "<a href=\"Lazio\">L</a>", limit=1) == ["A/Tevere"]
