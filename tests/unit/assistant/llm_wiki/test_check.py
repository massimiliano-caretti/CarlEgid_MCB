"""
The wiki's health check (engine/assistant/llm_wiki/check.py, claims.py): deterministic findings for contradictions
(Facts sections and dated / counted prose), gaps, orphans, stale and altered provenance, pages resting on no source,
drift by rewrites, old pages; the same wiki gives the same report.
"""

from __future__ import annotations

from engine.assistant.llm_wiki import check, claims
from engine.assistant.llm_wiki.pages import Record
from engine.assistant.llm_wiki.store import Wiki


def test_values_agree_or_disagree():
    assert not claims.disagree("1809", "1809-02-12")
    assert claims.disagree("1809", "1810")
    assert not claims.disagree("2.8 million", "2,800,000")
    assert claims.disagree("2.8 million", "3.1 million")
    assert not claims.disagree("Shrewsbury, England", "shrewsbury england")
    assert claims.disagree("Shrewsbury", "London")


def test_claims_from_facts_and_from_prose():
    record = Record("charles-darwin", {"kind": "entity"},
                    "Darwin was born in 1809 in Shrewsbury.\n[[Rome]] has a population of 2.8 million.\n\n"
                    "## Facts\n- died: 1882\n- [[Beagle]] launched: 1820\n")
    found = {(c.subject, c.attribute, c.value) for c in claims.claims_of(record)}
    assert found == {("charles-darwin", "died", "1882"), ("beagle", "launched", "1820"),
                     ("charles-darwin", "born", "1809"), ("rome", "population", "2.8 million")}
    two_subjects = Record("p", {"kind": "summary"}, "[[A]] and [[B]] were born in 1900.")
    assert claims.prose(two_subjects) == []                      # whose birth? not guessed


def _wiki(tmp_path) -> Wiki:
    wiki = Wiki(tmp_path / "w")
    wiki.add_source("Bio one", "Darwin was born in 1809.")
    wiki.add_source("Bio two", "Darwin was born in 1810.")
    wiki.write_page("Charles Darwin", "## Facts\n- born: 1809\n\nSee [[Evolution]] and [[Beagle]].", "entity",
                    ["bio-one"])
    wiki.write_page("Evolution", "[[Charles Darwin]] was born in 1810, says the second biography.", "concept",
                    ["bio-two"])
    wiki.write_page("Overview", "[[Evolution]], [[Charles Darwin]], [[Wallace]].", "overview", pages=["Evolution"])
    return wiki


def test_the_check_finds_each_kind_of_problem(tmp_path):
    wiki = _wiki(tmp_path)
    report = check.run(wiki)
    assert report["contradictions"] == [{
        "subject": "charles-darwin", "attribute": "born", "pages": ["charles-darwin", "evolution"],
        "values": ["1809", "1810"], "lines": ["- born: 1809", "[[Charles Darwin]] was born in 1810, says the "
                                                           "second biography."]}]
    assert [gap["missing"] for gap in report["gaps"]] == ["beagle", "wallace"]
    assert report["orphans"] == []                               # every page is linked, the overview needs none
    assert report["unsourced"] == [{"page": "overview"}]
    assert report["stale"] == [] and report["altered"] == [] and report["drift"] == []
    assert check.run(wiki) == report                             # deterministic


def test_stale_altered_drift_and_old(tmp_path):
    wiki = _wiki(tmp_path)
    wiki.add_source("Bio one", "Darwin was born on 12 February 1809.")             # bio-one~2
    wiki.write_page("Evolution", "Rewritten.", "concept", ["bio-two"])              # the overview cited r1
    path = wiki.sources_dir / "bio-two.md"
    path.write_text(path.read_text().replace("1810", "1811"))                       # edited by hand
    report = check.run(wiki, rewrite_limit=1)
    stale = {row["page"]: row for row in report["stale"]}
    assert stale["charles-darwin"]["newer_sources"] == [{"cited": "bio-one", "latest": "bio-one~2"}]
    assert stale["overview"]["revised_pages"] == [{"page": "evolution", "cited_revision": 1, "now": 2}]
    assert report["altered"] == [{"page": "evolution", "source": "bio-two"}]
    assert report["drift"] == [{"page": "evolution", "revision": 2, "rewrites": 2}]
    assert check.run(wiki, stale_days=1)["old"] == []
    wiki.pages["evolution"].meta["written"]["at"] = "2020-01-01T00:00:00+00:00"
    assert check.run(wiki, sections=("old",))["old"] == [{"page": "evolution", "written": "2020-01-01T00:00:00+00:00"}]


def test_orphans(tmp_path):
    wiki = Wiki(tmp_path / "o")
    wiki.add_source("s", "t")
    wiki.write_page("Lonely", "No one links here.", "concept", ["s"])
    wiki.write_page("Asked", "An answer.", "answer", ["s"])
    assert check.run(wiki, sections=("orphans",))["orphans"] == [{"page": "lonely"}]
