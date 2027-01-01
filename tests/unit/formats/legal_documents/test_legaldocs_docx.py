"""
I64 Word revisions and comments (engine/formats/legal_documents/docx_revisions.py, engine/tools/legaldocs_tools.WordRevisionsTool):

  - reading: insertions, deletions, moves, formatting changes (what changed), deleted paragraph marks, with author and
    date; comments with replies, anchored text, resolved flag; core properties; hidden text; track changes setting;
  - views: marked text, accept-all (deleted paragraph mark joins paragraphs), reject-all;
  - apply_edits: a copy with tracked changes + a comment (the original untouched), verified on reopening (python-docx
    opens it, rejecting only the new changes gives back the original, accepting gives the new text); edits not found
    are reported; edits inside another author's insertion; a run split in the middle of a word; occurrence=all;
  - redline: word-level comparison of a .docx and a text, written as a .docx whose accept-all / reject-all give the
    two versions;
  - hostile input: entity declarations refused;
  - the tool: describe / compare / apply_edits results with the "not legal advice" notice and the legal sensitivity
    mark; tool selection by keyword only (unrelated prompts byte-identical).
"""

from __future__ import annotations

import asyncio
import json
import zipfile
from pathlib import Path

import pytest

from engine.formats.legal_documents import docx_revisions as dr
from tests.support.samples.legaldocs_fixtures import make_docx, make_plain_docx


@pytest.fixture()
def lease(tmp_path) -> Path:
    return make_docx(tmp_path / "lease.docx")


def test_revisions_comments_and_properties(lease):
    report = dr.DocxReport.read(lease)
    kinds = [(r.kind, r.author, r.text) for r in report.revisions]
    assert ("deletion", "Anna Rossi", "800") in kinds and ("insertion", "Anna Rossi", "900") in kinds
    assert ("moved from", "Bruno Bianchi", "Moved clause.") in kinds and ("moved to", "Bruno Bianchi", "Moved clause.") in kinds
    formatting = next(r for r in report.revisions if r.kind == "formatting changed")
    assert formatting.detail == "bold added" and formatting.text == "Deposit" and formatting.paragraph == 2
    assert any(r.kind.startswith("paragraph mark deleted") and r.paragraph == 3 for r in report.revisions)
    assert all(r.date.startswith("2026-03") for r in report.revisions)
    first, reply = report.comments
    assert first.author == "Carla Verdi" and first.anchor == "Deposit of three months." and first.done
    assert reply.parent == first.comment_id and not reply.done and reply.anchor == first.anchor
    assert report.track_changes_on
    assert report.properties["author"] == "Studio Legale Test" and report.properties["revision number"] == "7"
    assert report.hidden_text == ["Secret note"]


def test_views(lease):
    report = dr.DocxReport.read(lease)
    assert report.accepted[0] == "The tenant pays 900 euro per month."
    assert report.rejected[0] == "The tenant pays 800 euro per month."
    assert "First half second half." in report.accepted          # deleted paragraph mark joins the paragraphs
    assert "First half " in report.rejected and "second half." in report.rejected
    assert "Moved clause." not in report.accepted and "End. Moved clause." in report.accepted
    assert "Moved clause." in report.rejected and "End. " in report.rejected
    marked = report.marked
    assert marked[0] == "The tenant pays [-800-](R1){+900+}(R2) euro per month."
    assert "[-¶-](R4)" in marked[2] and marked[6] == "[hidden: Secret note]Visible."
    text = report.describe("marked")
    assert "R3 formatting changed (bold added) by Bruno Bianchi" in text and "reply C1 Anna Rossi" in text
    assert "[resolved]" in text and "Kinds:" in text


def test_apply_edits_copy_verified(lease, tmp_path):
    before = lease.read_bytes()
    output = tmp_path / "out" / "lease_tracked.docx"
    outcome = dr.apply_edits(lease, [
        {"find": "three months", "replace": "two months", "comment": "Limit is three"},
        {"find": "euro", "insert_after": " (VAT included)"},
        {"find": "Visible.", "delete": True},
        {"find": "900", "replace": "950"},                    # inside Anna's insertion: becomes ins > del
        {"find": "nowhere", "replace": "x"},
    ], output, author="Alex Example")
    assert lease.read_bytes() == before                       # the original is never written
    assert outcome.output == output and outcome.verified, outcome.checks
    assert len(outcome.applied) == 4 and outcome.skipped == ["edit 5: 'nowhere' not found"]
    report = dr.DocxReport.read(output)
    ours = [r for r in report.revisions if r.author == "Alex Example"]
    assert {r.kind for r in ours} == {"insertion", "deletion"} and len(ours) == 6
    assert report.accepted[0] == "The tenant pays 950 euro (VAT included) per month."
    assert report.accepted[1] == "Deposit of two months."
    assert report.rejected[0] == "The tenant pays 800 euro per month."   # Anna's change rejected too
    comment = next(c for c in report.comments if c.author == "Alex Example")
    assert comment.text == "Limit is three" and "two months" in comment.anchor
    import docx

    assert docx.Document(str(output)).paragraphs                          # a valid package


def test_apply_edits_split_run_occurrences_and_new_comments_part(tmp_path):
    source = make_plain_docx(tmp_path / "plain.docx", ["Alpha beta gamma beta.", "beta again"])
    output = tmp_path / "plain_tracked.docx"
    outcome = dr.apply_edits(source, [{"find": "eta", "replace": "ETA", "occurrence": "all", "comment": "case"}],
                             output)
    assert outcome.verified, outcome.checks
    report = dr.DocxReport.read(output)
    assert report.accepted == ["Alpha bETA gamma bETA.", "bETA again"]
    assert report.rejected == ["Alpha beta gamma beta.", "beta again"]
    assert len(report.comments) == 3 and all(c.anchor.endswith("ETA") for c in report.comments)
    with zipfile.ZipFile(output) as archive:
        assert "word/comments.xml" in archive.namelist()
        assert "comments+xml" in archive.read("[Content_Types].xml").decode()
    second = dr.apply_edits(source, [{"find": "beta", "replace": "B", "occurrence": 2}], tmp_path / "second.docx")
    assert dr.DocxReport.read(tmp_path / "second.docx").accepted[0] == "Alpha beta gamma B."
    assert second.verified
    nothing = dr.apply_edits(source, [{"find": "zzz", "delete": True}], tmp_path / "none.docx")
    assert nothing.output is None and not (tmp_path / "none.docx").exists()


def test_redline_docx_vs_text(tmp_path):
    old = make_plain_docx(tmp_path / "v1.docx", ["The parties agree to the terms.", "Payment within 30 days.",
                                                 "Clause to remove entirely now.", "Final clause."])
    new_text = "The parties fully agree to the terms.\nPayment within 60 days.\nFinal clause.\nA new annex."
    a, _ = dr.version_paragraphs(old)
    b, _ = dr.version_paragraphs(text=new_text)
    result = dr.redline(a, b)
    marked = result.marked()
    assert "The parties{+ fully+} agree to the terms." in marked
    assert "Payment within [-30-]{+60+} days." in marked
    assert any(line.startswith("[-Clause to remove") for line in marked)
    assert any(line.startswith("{+A new annex.") for line in marked)
    assert result.removed == 1 and result.added == 1 and result.changed == 2
    output = tmp_path / "redline.docx"
    dr.write_redline_docx(result, output)
    assert dr.verify_redline(output, a, b) == ["accept-all gives the new version: yes",
                                               "reject-all gives the old version: yes"]


def test_hostile_xml_refused(tmp_path):
    path = tmp_path / "evil.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "x">]><d>&a;</d>')
    from engine.formats.common.safety import UnsafeDocument

    with pytest.raises(UnsafeDocument):
        dr.DocxReport.read(path)
    (tmp_path / "notzip.docx").write_text("hello")
    with pytest.raises(ValueError):
        dr.DocxReport.read(tmp_path / "notzip.docx")


# --------------------------------------------------------------------------- #
# The tool
# --------------------------------------------------------------------------- #

def make_context(services, conversation_id="legal"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_tool(services, arguments):
    from engine.tools.formats.legal_documents import WordRevisionsTool

    context = make_context(services)
    return asyncio.run(WordRevisionsTool().run(arguments, context)), context


def test_tool_describe_compare_apply(services, lease, tmp_path, monkeypatch):
    from engine.security.privacy import sensitive

    marks = []
    monkeypatch.setattr(sensitive, "mark_sensitive", lambda context, category, *args, **kwargs: marks.append(
        (category, args[0] if args else kwargs)))
    result, context = run_tool(services, {"action": "describe", "path": str(lease), "view": "accept"})
    assert result.ok and "6 tracked changes" in result.output and "ACCEPTED" in result.output
    assert result.output.rstrip().endswith("Technical check, not legal advice.")
    assert marks == [("legal", "lease.docx")]
    new = tmp_path / "v2.txt"
    new.write_text("The tenant pays 950 euro per month.\nDeposit of three months.\n")
    result, context = run_tool(services, {"action": "compare", "path": str(lease), "other_path": str(new)})
    assert result.ok and "[-900-]{+950+}" in result.output and "accept-all gives the new version: yes" in result.output
    assert "tracked changes: compared with them accepted" in result.output
    assert result.files and result.files[0].parent == context.workspace / "outputs"
    result, context = run_tool(services, {"action": "apply_edits", "path": str(lease),
                                          "edits": json.dumps([{"find": "euro", "replace": "EUR"}])})
    assert result.ok and "Verified on reopening" in result.output and result.files[0].name == "lease_tracked.docx"
    assert "not legal advice" in result.output
    bad, _ = run_tool(services, {"action": "apply_edits", "path": str(lease), "edits": [{"find": "absent", "delete": True}]})
    assert not bad.ok and "not found" in bad.output
    missing, _ = run_tool(services, {"action": "compare", "path": str(lease)})
    assert not missing.ok


class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id="c1"))


@pytest.mark.parametrize("text", ["show the tracked changes in contract.docx", "fammi il redline tra le due versioni",
                                  "le revisioni tracciate del documento", "accetta le modifiche tracciate",
                                  "suivi des modifications du contrat", "nachverfolgte Änderungen anzeigen",
                                  "control de cambios del contrato", "compare the two drafts",
                                  "the comments in memo.docx"])
def test_selected_by_keyword(text):
    from engine.tools.framework.registry import ToolRegistry

    assert "word_revisions" in [t.name for t in selected(ToolRegistry(), text)]


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "summarize this pdf report",
                                  "fix the failing test in parser.py", "write a cover letter in Word"])
def test_unrelated_turns_byte_identical(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert "word_revisions" not in CORE_TOOLS
    with_tool = selected(ToolRegistry(), text)
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "word_revisions"]), text)
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])
