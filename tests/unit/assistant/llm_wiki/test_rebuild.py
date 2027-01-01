"""
The rebuild of a page from its immutable sources (engine/assistant/llm_wiki/rebuild.py, wiki_add kind "rebuild"):
a fake model, deterministic. The model reads the cited sources found by their hashes and never the page's earlier
text; the result is a new revision with its provenance and a "rebuilt" record; the drift count starts again; a
hand-edited source is never read (another version holding the cited hash is); a page on no intact source is refused;
a rewrite that raced the rebuild wins (the rebuild is refused, nothing lost).
"""

from __future__ import annotations

import asyncio

import pytest

from engine.assistant.llm_wiki import check, rebuild
from engine.assistant.llm_wiki.pages import parse
from engine.assistant.llm_wiki.store import Wiki, WikiError


class FakeModel:
    """Answers with a fixed body and keeps every prompt it was given."""

    def __init__(self, answer: str = "<think>hm</think>\n```markdown\n# Evolution\nRebuilt from [[Charles Darwin]] "
                                      "sources.\n\n## Facts\n- born: 1810\n```"):
        self.answer = answer
        self.prompts: list[list[dict]] = []

    async def __call__(self, prompt: list[dict]) -> str:
        self.prompts.append(prompt)
        return self.answer


def _wiki(tmp_path) -> Wiki:
    wiki = Wiki(tmp_path / "w")
    wiki.add_source("Bio one", "Darwin was born in 1809.")
    wiki.add_source("Bio two", "Darwin was born in 1810, says the second biography.")
    wiki.write_page("Charles Darwin", "## Facts\n- born: 1809", "entity", ["bio-one"])
    wiki.write_page("Evolution", "First text about [[Charles Darwin]].", "concept", ["bio-two"])
    for number in range(3):                                      # a page rewritten and drifting
        wiki.write_page("Evolution", f"WRONG CLAIM {number} about [[Charles Darwin]].", "concept", ["bio-two"])
    return wiki


def test_rebuild_reads_only_the_cited_sources_and_keeps_provenance(tmp_path):
    wiki = _wiki(tmp_path)
    assert [row["page"] for row in check.run(wiki, rewrite_limit=3)["drift"]] == ["evolution"]
    model = FakeModel()
    done = asyncio.run(rebuild.rebuild(wiki, "Evolution", model, "fake-model", "test"))
    assert done["status"] == "rebuilt" and done["revision"] == 5 and done["sources"] == ["bio-two"]
    prompt = model.prompts[0]
    assert prompt[0]["role"] == "system" and "ONLY" in prompt[0]["content"]
    user = prompt[1]["content"]
    assert "says the second biography" in user and "Page title: Evolution" in user and "[[Charles Darwin]]" in user
    assert "WRONG CLAIM" not in user and "First text" not in user and "1809" not in user   # no earlier text, no other source
    page = wiki.pages["evolution"]
    assert page.body == "Rebuilt from [[Charles Darwin]] sources.\n\n## Facts\n- born: 1810"   # no think, fence, title
    assert page.meta["sources"] == [{"id": "bio-two", "sha256": wiki.sources["bio-two"].meta["sha256"]}]
    assert page.meta["written"]["model"] == "fake-model" and page.meta["written"]["by"] == "test"
    assert page.meta["rebuilt"]["previous_revision"] == 4 and page.meta["rebuilt"]["revision"] == 5
    assert wiki.history("evolution") == [1, 2, 3, 4]                                      # nothing lost
    assert check.run(wiki, rewrite_limit=3)["drift"] == []                                  # the count starts again
    wiki.write_page("Evolution", "A later edit.", "concept", ["bio-two"])
    assert wiki.pages["evolution"].meta["rebuilt"]["revision"] == 5                         # kept by later writes
    assert rebuild.generation(wiki.pages["evolution"].meta) == 2
    reloaded = Wiki(wiki.root)
    reloaded.load()
    assert reloaded.pages["evolution"].meta["rebuilt"]["revision"] == 5                     # on disk too


def test_an_edited_source_is_never_read_another_version_with_the_hash_is(tmp_path):
    wiki = _wiki(tmp_path)
    cited = wiki.sources["bio-two"].meta["sha256"]
    path = wiki.sources_dir / "bio-two.md"
    path.write_text(path.read_text().replace("1810", "1811"))                               # edited by hand
    assert check.run(wiki, sections=("altered",))["altered"] == [{"page": "evolution", "source": "bio-two"}]
    with pytest.raises(WikiError, match="none of its sources is intact"):
        rebuild.plan(wiki, "Evolution")
    # The same text kept again by someone who still had it: a version holding the cited hash
    copy = path.read_text().replace("1811", "1810").replace("version: 1", "version: 2")
    (wiki.sources_dir / "bio-two~2.md").write_text(copy)
    wiki.sources["bio-two~2"] = parse("bio-two~2", copy)
    found = rebuild.plan(wiki, "Evolution")
    assert found.use == ["bio-two~2"] and found.left_out == []
    assert wiki.sources["bio-two~2"].meta["sha256"] == cited


def test_latest_uses_the_newest_version_and_reports_what_was_left_out(tmp_path):
    wiki = _wiki(tmp_path)
    wiki.add_source("Bio one", "Darwin was born on 12 February 1809.")                     # bio-one~2
    assert rebuild.plan(wiki, "Charles Darwin").use == ["bio-one"]
    assert rebuild.plan(wiki, "Charles Darwin", latest=True).use == ["bio-one~2"]
    wiki.write_page("Overview", "[[Evolution]].", "overview", pages=["Evolution"])
    with pytest.raises(WikiError, match="rests on no source"):
        rebuild.plan(wiki, "Overview")
    with pytest.raises(WikiError, match="no page"):
        rebuild.plan(wiki, "Nothing")


def test_a_rewrite_during_the_rebuild_wins_and_an_empty_answer_writes_nothing(tmp_path):
    wiki = _wiki(tmp_path)

    async def racing(prompt):
        wiki.write_page("Evolution", "Someone else wrote meanwhile.", "concept", ["bio-two"])
        return "Rebuilt."

    with pytest.raises(WikiError, match="revision 5, not 4"):
        asyncio.run(rebuild.rebuild(wiki, "Evolution", racing, "fake", "test"))
    assert wiki.pages["evolution"].body == "Someone else wrote meanwhile."
    with pytest.raises(WikiError, match="empty page"):
        asyncio.run(rebuild.rebuild(wiki, "Evolution", FakeModel("<think>only thoughts</think>"), "fake", "test"))
    assert wiki.pages["evolution"].meta["revision"] == 5


def test_the_prompt_is_capped(tmp_path):
    wiki = Wiki(tmp_path / "big")
    wiki.add_source("Huge", "word " * 20_000)
    wiki.add_source("Second", "other " * 10)
    wiki.write_page("Big page", "x", "summary", ["huge", "second"])
    prompt = rebuild.messages(wiki, rebuild.plan(wiki, "Big page"))
    assert len(prompt[1]["content"]) < rebuild.MAX_PROMPT_SOURCE_CHARS + 500
    assert "[... cut" in prompt[1]["content"]
