"""
The wiki's storage (engine/assistant/llm_wiki/store.py, pages.py, catalogue.py, search.py): sources never edited (the
same text is the same source, a changed one a new version), pages with their provenance and revisions, history kept,
answers filed back, the catalogue and the log, the search index after rewrites, and a reload from disk.
"""

from __future__ import annotations

import pytest

from engine.assistant.llm_wiki import pages
from engine.assistant.llm_wiki.store import Limits, Wiki, WikiError


@pytest.fixture
def wiki(tmp_path):
    return Wiki(tmp_path / "w", Limits(history_keep=3))


def test_a_new_wiki_has_its_folders_and_its_schema(wiki):
    wiki.load()
    assert (wiki.root / "SCHEMA.md").read_text().startswith("# Conventions")
    assert {path.name for path in wiki.root.iterdir()} >= {"SCHEMA.md", "pages", "sources", "history"}
    (wiki.root / "SCHEMA.md").write_text("mine")
    Wiki(wiki.root).load()
    assert (wiki.root / "SCHEMA.md").read_text() == "mine"          # the owner's edit is never rewritten


def test_sources_are_immutable_and_versioned(wiki):
    first = wiki.add_source("Darwin notes", "Darwin was born in 1809.", by="u")
    assert first == {"id": "darwin-notes", "status": "added", "version": 1}
    assert wiki.add_source("Darwin notes", "Darwin was born in 1809.")["status"] == "unchanged"
    second = wiki.add_source("Darwin notes", "Darwin was born on 12 February 1809.")
    assert second == {"id": "darwin-notes~2", "status": "new_version", "version": 2, "replaces": "darwin-notes"}
    assert wiki.source_text("darwin-notes").body == "Darwin was born in 1809."        # the first one untouched
    assert wiki.latest("darwin-notes") == "darwin-notes~2"
    with pytest.raises(WikiError):
        wiki.add_source("Empty", "  ")


def test_a_page_needs_its_provenance(wiki):
    with pytest.raises(WikiError, match="rests on"):
        wiki.write_page("Darwin", "text")
    with pytest.raises(WikiError, match="unknown source"):
        wiki.write_page("Darwin", "text", sources=["nope"])
    with pytest.raises(WikiError, match="unknown pages"):
        wiki.write_page("Darwin", "text", pages=["Nope"])


def test_page_record_revisions_history_and_concurrent_writers(wiki):
    wiki.add_source("Notes", "Charles Darwin, born 1809.")
    done = wiki.write_page("Charles Darwin", "A naturalist, see [[Evolution]].", "entity", ["notes"],
                           model="qwen3.5:9b", by="MainProfile/u1")
    assert done == {"slug": "charles-darwin", "revision": 1, "status": "added", "links": ["evolution"],
                    "missing_links": ["evolution"]}
    record = pages.parse("charles-darwin", (wiki.pages_dir / "charles-darwin.md").read_text())
    assert record.meta["sources"] == [{"id": "notes", "sha256": pages.digest("Charles Darwin, born 1809.")}]
    assert record.meta["written"]["model"] == "qwen3.5:9b" and record.meta["written"]["by"] == "MainProfile/u1"
    with pytest.raises(WikiError, match="revision 1, not 0"):
        wiki.write_page("Charles Darwin", "x", "entity", ["notes"], expected_revision=0)
    for number in range(2, 7):
        wiki.write_page("Charles Darwin", f"Revision {number}.", "entity", ["notes"], model="m2",
                        expected_revision=number - 1)
    assert wiki.pages["charles-darwin"].meta["revision"] == 6
    assert wiki.pages["charles-darwin"].meta["created"]["model"] == "qwen3.5:9b"       # the first writer kept
    assert wiki.history("charles-darwin") == [3, 4, 5]                                  # history_keep 3
    assert wiki.revision_of("charles-darwin", 4).body == "Revision 4."


def test_answers_are_filed_as_pages_and_the_catalogue_and_log_follow(wiki):
    wiki.add_source("Notes", "Rome is the capital of Italy.")
    wiki.write_page("Rome", "Capital of [[Italy]].", "entity", ["notes"], summary="The capital")
    done = wiki.file_answer("What is the capital of Italy?", "Rome.", pages=["Rome"], model="m")
    record = wiki.pages[done["slug"]]
    assert record.meta["kind"] == "answer" and record.meta["pages"] == [{"slug": "rome", "revision": 1}]
    index = (wiki.root / "index.md").read_text()
    assert "- [[Rome]]: The capital" in index and "## answer" in index
    events = wiki.special("log").splitlines()
    assert [line.split(" | ")[1] for line in events] == ["source", "page", "page"]


def test_search_finds_titles_and_the_new_text_after_rewrites(wiki):
    wiki.add_source("Notes", "n")
    wiki.write_page("Photosynthesis", "Plants turn light into sugar.", "concept", ["notes"])
    wiki.write_page("Volcano", "Molten rock reaches the surface.", "concept", ["notes"])
    assert wiki.search("photosynthesis")[0]["slug"] == "photosynthesis"
    for number in range(5):                                    # many tombstones: the index is rebuilt on the way
        wiki.write_page("Volcano", f"Magma eruption number {number}.", "concept", ["notes"])
    assert [row["slug"] for row in wiki.search("molten")] == []
    assert wiki.search("magma eruption")[0]["slug"] == "volcano"
    assert wiki.search("magma", kind="entity") == []
    assert len(wiki.index) == 2


def test_a_reload_from_disk_sees_the_same_wiki(wiki):
    wiki.add_source("Notes", "n")
    wiki.write_page("Alpha", "About [[Beta]].", "concept", ["notes"])
    again = Wiki(wiki.root)
    again.load()
    assert set(again.pages) == {"alpha"} and set(again.sources) == {"notes"}
    assert again.search("beta")[0]["slug"] == "alpha"


def test_limits_and_slugs(tmp_path):
    small = Wiki(tmp_path / "s", Limits(max_page_chars=10, max_source_chars=10))
    with pytest.raises(WikiError):
        small.add_source("x", "y" * 11)
    small.add_source("x", "y")
    with pytest.raises(WikiError, match="split it"):
        small.write_page("p", "z" * 11, sources=["x"])
    assert pages.slug_of("Città di Roma!") == "citta-di-roma"
    assert pages.links_of("[[Città di Roma|Roma]] and [[Evolution#Theory]] [[evolution]]") == ["citta-di-roma",
                                                                                                 "evolution"]
