"""
Laws in Akoma Ntoso and Normattiva (NIR) XML (engine/formats/legislation):

  - reading: FRBR work / expression, versions (lifecycle events, vigenze), modifications, articles / paragraphs /
    points with numbers, headings, text, references and validity, repealed units; safe XML;
  - the readable view (whole act or one article) and the article-level comparison of two versions (changed with a
    word diff, added, removed, repealed, renumbered; date order whatever the order given; across the two formats);
  - wiring: the legislation tool (read-only), inspect_file / summarize_document, upload descriptions (setting),
    knowledge extractor (by content for .xml), keyword-only selection (unrelated prompts byte-identical), a multi-turn
    chat that reads then compares; laws are public: reading one does not mark the chat confidential.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.formats.legislation import (LegislationError, compare_versions, is_legislation_file, parse_legislation,
                                read_legislation, render_comparison, render_view, short_description)
from engine.formats.legislation.compare import word_diff
from engine.formats.legislation.model import article_key, unit_key
from tests.support.samples.legislation_samples import NIR, akn

OLD_TEXT = "I cittadini separano carta e vetro."
NEW_TEXT = "I cittadini separano carta, vetro e plastica."


def write_samples(tmp_path):
    files = {
        "law_2020.xml": akn("2020-03-01", OLD_TEXT),
        "law_2021.akn": akn("2021-06-01", NEW_TEXT, extra_article=True, drop_article3=True),
        "law_renumbered.xml": akn("2022-01-01", OLD_TEXT, drop_article3=True, article4_num="3"),
        "normattiva.xml": NIR,
        "plain.xml": "<?xml version='1.0'?><config><item>1</item></config>",
    }
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return {name: tmp_path / name for name in files}


def make_context(services, conversation_id="legislation"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def test_akoma_ntoso_structure_metadata_and_references():
    doc = parse_legislation(akn("2020-03-01", OLD_TEXT))
    assert doc.fmt == "akn" and doc.fmt_label == "Akoma Ntoso 3.0" and doc.kind == "legge"
    assert doc.title == "Norme sulla raccolta differenziata" and doc.number == "12" and doc.date == "2020-03-01"
    assert doc.work == "/akn/it/act/legge/stato/2020-03-01/12/!main" and doc.country == "it"
    assert doc.expression.endswith("ita@2020-03-01/!main") and doc.version_date == "2020-03-01" and doc.language == "ita"
    assert [v["type"] for v in doc.versions] == ["generation", "amendment"]
    assert doc.modifications == [{"type": "substitution", "source": "#ro2", "destination": "#art_2__para_1"}]
    assert doc.counts() == {"chapter": 1, "article": 4, "paragraph": 5, "point": 2}
    article = doc.find_article("articolo 2")
    assert article.heading == "Obblighi" and article.eid == "art_2"
    [first, second] = article.children
    assert first.text == OLD_TEXT and second.text == "I comuni:"
    assert [p.num for p in second.children] == ["a)", "b)"]
    [ref] = doc.references()
    assert ref.href.endswith("#art_181") and ref.text.startswith("articolo 181")
    assert doc.find_article("1").valid_from == "2020-03-01"                       # period -> lifecycle event


def test_normattiva_nir_vigenze_repeal_and_references():
    doc = parse_legislation(NIR)
    assert doc.fmt == "nir" and doc.fmt_label == "NIR 2.2 (Normattiva)" and doc.kind == "LEGGE"
    assert doc.work == "urn:nir:stato:legge:2020-03-01;12" and doc.date == "2020-03-01" and doc.number == "12"
    assert doc.version_date == "2021-06-01"                                         # the latest vigenza
    assert {"publication", "entry into force"} <= {v["type"] for v in doc.versions}
    article2 = doc.find_article("2")
    assert article2.children[0].valid_from == "2021-06-01" and article2.children[0].text == NEW_TEXT
    assert doc.find_article("3").status == "repealed"
    assert doc.references()[0].href == "urn:nir:stato:decreto.legislativo:2006-04-03;152~art181"
    assert doc.preface.startswith("La Camera") and "Raccolta ufficiale" in doc.conclusions


def test_numbers_are_normalised():
    assert article_key("Art. 2-bis.") == article_key("articolo 2 bis") == article_key("2bis") == "2-bis"
    assert article_key("Art. 10") == "10" and unit_key("1.") == "1" and unit_key("a)") == "a"
    assert unit_key("1-ter.") == "1-ter"


def test_recognition_and_safety(tmp_path):
    paths = write_samples(tmp_path)
    assert is_legislation_file(paths["law_2020.xml"]) and is_legislation_file(paths["law_2021.akn"])
    assert is_legislation_file(paths["normattiva.xml"]) and not is_legislation_file(paths["plain.xml"])
    with pytest.raises(LegislationError):
        parse_legislation("<config/>")
    with pytest.raises(LegislationError):
        parse_legislation("<akomaNtoso><act>")
    bomb = '<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "xx">]><akomaNtoso><act/></akomaNtoso>'
    with pytest.raises(ValueError):                                                 # entity declarations refused
        parse_legislation(bomb)


# --------------------------------------------------------------------------- #
# View and comparison
# --------------------------------------------------------------------------- #

def test_readable_view_whole_act_and_one_article():
    doc = parse_legislation(akn("2020-03-01", OLD_TEXT))
    view = render_view(doc)
    assert "Capo I - Disposizioni generali" in view and "Art. 2 - Obblighi" in view and "a) organizzano" in view
    assert "References: articolo 181" in view and "Structure: 1 chapter, 4 articles" in view
    one = render_view(doc, article="3")
    assert "Art. 3 - Sanzioni" in one and "Art. 2 - Obblighi" not in one
    assert "not found" in render_view(doc, article="99")
    assert "4 articles" in short_description(doc)
    assert render_view(doc, max_chars=300).endswith("article=N) to read the rest]")


def test_article_level_comparison(tmp_path):
    paths = write_samples(tmp_path)
    old, new = read_legislation(paths["law_2020.xml"]), read_legislation(paths["law_2021.akn"])
    comparison = compare_versions(new, old)                                         # newest first: put in order
    assert comparison.swapped and comparison.old.version_date == "2020-03-01"
    assert comparison.counts() == {"changed": 1, "added": 1, "removed": 1} and comparison.unchanged == 2
    text = render_comparison(comparison)
    assert "~ Art. 2 - Obblighi: changed" in text and "{+plastica.+}" in text and "[-vetro.-]" in text
    assert "+ Art. 2-bis - Deroghe: added" in text and "- Art. 3 - Sanzioni: removed" in text
    renumbered = compare_versions(old, read_legislation(paths["law_renumbered.xml"]))
    assert {c.status for c in renumbered.changes} == {"renumbered", "removed"}
    assert "renumbered (was Art. 4" in render_comparison(renumbered)
    same = compare_versions(old, old)
    assert same.changes == [] and "no changes" in render_comparison(same)


def test_comparison_across_formats_sees_the_repeal():
    comparison = compare_versions(parse_legislation(akn("2020-03-01", OLD_TEXT)), parse_legislation(NIR))
    statuses = {c.key: c.status for c in comparison.changes}
    assert statuses == {"2": "changed", "3": "repealed", "4": "removed"}


def test_word_diff_keeps_context_short():
    old = " ".join(f"w{i}" for i in range(40)) + " old end"
    new = " ".join(f"w{i}" for i in range(40)) + " new end"
    diff = word_diff(old, new)
    assert diff.startswith("...") and "[-old-] {+new+}" in diff and "w0 " not in diff


# --------------------------------------------------------------------------- #
# Wiring
# --------------------------------------------------------------------------- #

def test_tool_view_article_and_compare(services, tmp_path):
    from engine.security.privacy.sensitive import sensitive_categories
    from engine.tools.formats.legislation import LegislationTool

    paths = write_samples(tmp_path)
    tool, context = LegislationTool(), make_context(services)
    assert tool.read_only
    result = asyncio.run(tool.run({"path": str(paths["normattiva.xml"])}, context))
    assert result.ok and "Art. 3. - Sanzioni" in result.output and "not legal advice" in result.output
    result = asyncio.run(tool.run({"path": str(paths["law_2020.xml"]), "article": "2"}, context))
    assert result.ok and "Obblighi" in result.output and "Sanzioni" not in result.output
    result = asyncio.run(tool.run({"path": str(paths["law_2021.akn"]), "compare_with": str(paths["law_2020.xml"])},
                                  context))
    assert result.ok and "1 changed, 1 added, 1 removed" in result.output and result.files == []
    assert not asyncio.run(tool.run({"path": str(paths["plain.xml"])}, context)).ok
    assert not asyncio.run(tool.run({"path": str(tmp_path / "missing.xml")}, context)).ok
    assert sensitive_categories(context) == ()                                      # laws are public texts
    assert not list((context.workspace / "outputs").iterdir())                       # nothing written


def test_inspect_file_and_summarize_document(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    paths = write_samples(tmp_path)
    context = make_context(services)
    inspected = asyncio.run(InspectFileTool().run({"path": str(paths["normattiva.xml"])}, context))
    assert inspected.ok and inspected.output.startswith("Legislation file normattiva.xml")
    summary = asyncio.run(SummarizeDocumentTool().run({"path": str(paths["law_2020.xml"])}, context))
    assert summary.ok and "Art. 2 - Obblighi" in summary.output


def test_uploaded_law_gets_a_description(services, tmp_path):
    from engine.api.routes.files.files import describe_legislation_upload, upload_describers

    assert describe_legislation_upload in upload_describers()
    data = write_samples(tmp_path)["normattiva.xml"].read_bytes()
    info = services.files.save_bytes("upload-law", "normattiva.xml", data)
    described = asyncio.run(describe_legislation_upload(services, info))
    assert described["description"].startswith("NIR 2.2 (Normattiva) LEGGE; Norme sulla raccolta")
    other = services.files.save_bytes("upload-law", "plain.xml", b"<config/>")
    assert asyncio.run(describe_legislation_upload(services, other))["description"] is None
    services.settings.legislation.describe_attachments = False
    again = services.files.save_bytes("upload-law", "normattiva2.xml", data)
    assert asyncio.run(describe_legislation_upload(services, again))["description"] is None


def test_knowledge_extractor_one_section_per_article(tmp_path):
    from engine.knowledge.loaders.documents import extractor_for, load_document_full

    paths = write_samples(tmp_path)
    assert extractor_for(paths["law_2020.xml"]).name == "legislation"
    assert extractor_for(paths["law_2021.akn"]).name == "legislation"
    assert extractor_for(paths["plain.xml"]).name == "text"                         # other XML: unchanged
    document = load_document_full(paths["law_2020.xml"])
    assert document.extractor == "legislation" and document.title == "Norme sulla raccolta differenziata"
    assert [s.location for s in document.sections] == ["header", "Art. 1", "Art. 2", "Art. 3", "Art. 4"]
    assert "organizzano la raccolta" in document.sections[2].text


class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "summarize this pdf report", "fix the failing test in parser.py",
                                  "read the law of gravity chapter in my physics notes"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert "legislation" not in CORE_TOOLS
    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "legislation"]), text, "c1")
    assert "legislation" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["leggi questo file Akoma Ntoso", "scarica da Normattiva la legge 12/2020",
                                  "confronta le versioni della legge 12 del 2020", "open law.akn",
                                  "compare the versions of the act", "testo multivigente del decreto",
                                  "urn:nir:stato:legge:2020-03-01;12", "las versiones de la ley de costas"])
def test_legislation_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "legislation" in names and "inspect_file" in names


def test_chat_turns_read_then_compare(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    paths = write_samples(tmp_path)
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)
    services.permissions.set_policy("legislation", "auto")

    async def select(*args, **kwargs):
        return [services.tools.get("legislation"), services.tools.get("inspect_file")]
    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        turns = []
        for text, arguments, answer in (
                ("Read the law in law_2020.xml", {"path": str(paths["law_2020.xml"]), "article": "2"},
                 "Article 2 sets the duties."),
                ("Now compare it with the 2021 version", {"path": str(paths["law_2020.xml"]),
                                                           "compare_with": str(paths["law_2021.akn"])},
                 "Article 2 now includes plastic; article 2-bis was added; article 3 was removed.")):
            fake.scripts = [call("legislation", **arguments), {"message": {"content": answer}, "done": True}]
            turns.append(await drain(runner.stream_turn(ChatTurnRequest(
                conversation_id=conversation["id"], model=MODEL, language="en", message=text))))
            await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, turns

    conversation, turns = asyncio.run(scenario())
    for events in turns:
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    tools = [m["content"] for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "Art. 2 - Obblighi" in tools[0] and "{+plastica.+}" in tools[1]
    assert any("Art. 2 - Obblighi" in str(m.get("content")) for m in fake.calls[-2])   # turn 2 still sees turn 1
