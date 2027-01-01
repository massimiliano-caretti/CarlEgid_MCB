"""
I65 PDF redaction and metadata check (engine/formats/legal_documents/pdf_content.py, pdf_redaction.py, the pdf_redaction_check tool):

  - check: text under a black box, an unapplied Redact annotation, a hidden layer, white text, text off the page,
    Info + XMP metadata (history), embedded file, JavaScript; no false alarm for white text on a dark header bar;
    incremental updates with the words an earlier revision still holds; a Type0 font (ToUnicode, CID widths) inside a
    form XObject under a box; an encrypted PDF is refused readably;
  - clean: a NEW file (the original byte-identical), the covered / marked / given / searched text removed from the
    content streams (the remaining glyphs keep their position), black boxes drawn, hidden text removed, metadata,
    attachments and JavaScript stripped, verified by re-extracting; an image mostly inside an area removed, one only
    partly inside reported; bad boxes reported;
  - the tool: check / clean with the "not legal advice" notice and the legal sensitivity mark, outputs folder, never
    overwriting; the upload note (legaldocs.describe_attachments, off by default = description unchanged);
  - tool selection by keyword only (several languages), unrelated prompts byte-identical; settings defaults.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, NumberObject

from engine.formats.legal_documents import pdf_redaction as pr
from engine.formats.legal_documents.pdf_content import scan_document
from tests.support.samples.legaldocs_fixtures import PDF_CONTENT, add_incremental_update, make_pdf


def text_of(path: Path) -> str:
    return " ".join(page.extract_text() or "" for page in PdfReader(path).pages)


def test_check_finds_every_risk(tmp_path):
    report = pr.check_pdf(make_pdf(tmp_path / "brief.pdf"))
    assert [(f.kind, f.text) for f in report.covered] == [("text under a dark filled box", "Mario Rossi")]
    assert report.redact_annotations[0].text == "IT60X0542811101000000123456en"
    hidden = {f.kind: f.text for f in report.hidden}
    assert hidden == {"hidden layer": "Layer secret", "white text": "White secret",
                      "text outside the page": "Offpage secret"}
    assert report.hidden_layers == ["layer 'Private notes' is OFF by default"]
    assert report.metadata["Author"] == "Avv. Bianchi"
    assert report.xmp["creator tool"] == "Microsoft Word for Studio" and report.xmp["producer"] == "Acrobat Distiller"
    assert report.xmp_history == ["saved 2026-02-01T10:00:00Z Acrobat"]
    assert report.attachments == ["notes.txt"]
    assert len(report.javascript) == 1 and "app.alert" in report.javascript[0]
    text = report.describe()
    assert "bad redaction" in text and "UNAPPLIED REDACT" in text and "Embedded files (1)" in text


def test_no_false_alarm_for_white_text_on_a_dark_bar(tmp_path):
    content = (b"0 0 0.3 rg 0 740 612 52 re f 1 g BT /F1 14 Tf 72 760 Td (Header title) Tj ET\n"
               b"0 g BT /F1 12 Tf 72 700 Td (Plain body text.) Tj ET\n0 g 72 690 200 0.5 re f\n")
    report = pr.check_pdf(make_pdf(tmp_path / "plain.pdf", content, risky=False))
    assert not report.covered and not report.redact_annotations and not report.attachments
    assert not [f for f in report.hidden if f.kind != "hidden layer"]
    assert report.revisions == 1


def test_incremental_update_history(tmp_path):
    path = make_pdf(tmp_path / "inc.pdf", PDF_CONTENT + b"BT /F1 12 Tf 72 300 Td (Draft clause withdrawn) Tj ET\n",
                    risky=False)
    add_incremental_update(path, PDF_CONTENT)
    report = pr.check_pdf(path)
    assert report.revisions == 2
    assert "Draft, clause, withdrawn" in report.revision_notes[0]
    assert "Draft clause" not in text_of(path)


def test_clean_copy_true_redaction_verified(tmp_path):
    source = make_pdf(tmp_path / "brief.pdf")
    before = source.read_bytes()
    output = tmp_path / "out" / "brief_cleaned.pdf"
    outcome = pr.clean_pdf(source, output, terms=["born 1970"])
    assert source.read_bytes() == before
    assert outcome.verified, outcome.checks
    text = text_of(output)
    for gone in ("Mario Rossi", "born 1970", "IT60X0542811101000000123456", "Layer secret", "Offpage secret"):
        assert gone not in text
        assert gone.encode() not in output.read_bytes()
    assert "Public paragraph text." in text and "White secret" in text   # white text only on request
    assert "Client:" in text and "IBAN" in text
    # the remaining glyphs keep their place: the comma after the name is where it was
    def comma_x(path):
        reader = PdfReader(path)
        scans, _ = scan_document(reader, reader.pages)
        run = next(r for r in scans[0].runs if r.text.startswith("Client"))
        return next(g.box[0] for g in run.glyphs if g.text == ",")
    assert abs(comma_x(source) - comma_x(output)) < 0.01
    reader = PdfReader(output)
    assert reader.metadata is None and "/Metadata" not in reader.trailer["/Root"]
    assert not [a for a in reader.pages[0].get("/Annots", []) if a.get_object()["/Subtype"] == "/Redact"]
    cleaned = pr.check_pdf(output)
    assert not cleaned.covered and not cleaned.redact_annotations and not cleaned.attachments
    assert not cleaned.javascript and cleaned.revisions == 1
    with pytest.raises(pr.PdfCheckError):
        pr.clean_pdf(source, source)


def test_kerned_tj_keeps_spaces_and_positions(tmp_path):
    # the way TeX writes words: kerning numbers between strings, no space glyphs
    content = b"BT /F1 12 Tf 72 700 Td [(Alpha)-333(Be)20(ta)-333(Gam)15(ma)-333(Delta)] TJ ET\n"
    source = make_pdf(tmp_path / "kern.pdf", content, risky=False)
    outcome = pr.clean_pdf(source, tmp_path / "kern_clean.pdf", terms=["Beta"])
    assert outcome.verified, outcome.checks
    assert text_of(tmp_path / "kern_clean.pdf").split() == ["Alpha", "Gamma", "Delta"]

    def x_of(path, char):
        reader = PdfReader(path)
        scans, _ = scan_document(reader, reader.pages)
        return [g.box[0] for g in scans[0].runs[0].glyphs if g.text == char]
    for char in ("G", "m", "D"):
        assert x_of(source, char) == pytest.approx(x_of(tmp_path / "kern_clean.pdf", char), abs=0.01)


def test_clean_with_boxes_and_white_text(tmp_path):
    source = make_pdf(tmp_path / "brief.pdf", risky=False)
    output = tmp_path / "boxes.pdf"
    outcome = pr.clean_pdf(source, output, boxes=[{"page": 1, "rect": [60, 645, 108, 662]}, {"page": 9, "rect": [0, 0, 1, 1]},
                                                   {"page": "x"}], remove_white_text=True, cover_detected=False)
    assert outcome.verified, outcome.checks
    text = text_of(output)
    assert "Public" not in text and "paragraph text." in text and "White secret" not in text
    assert "Mario Rossi" in text                      # detected boxes left alone on request
    assert len(outcome.warnings) == 2


def _type0_font(writer):
    to_unicode = DecodedStreamObject()
    to_unicode.set_data(b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap 1 begincodespacerange <0000> <FFFF> "
                        b"endcodespacerange 2 beginbfrange <0041> <005A> <0041> <0061> <007A> <0061> endbfrange "
                        b"1 beginbfchar <0020> <0020> endbfchar endcmap end end")
    descendant = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/CIDFontType2"),
        NameObject("/BaseFont"): NameObject("/Test"), NameObject("/DW"): NumberObject(600),
        NameObject("/W"): ArrayObject([NumberObject(32), ArrayObject([NumberObject(250)])])})
    return writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type0"),
        NameObject("/BaseFont"): NameObject("/Test"), NameObject("/Encoding"): NameObject("/Identity-H"),
        NameObject("/DescendantFonts"): ArrayObject([writer._add_object(descendant)]),
        NameObject("/ToUnicode"): writer._add_object(to_unicode)}))


def test_type0_font_in_a_form_xobject(tmp_path):
    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    form = DecodedStreamObject()
    # "Secret Name" in 2-byte codes, inside a form placed at (100, 600)
    codes = "".join(f"{ord(c):04X}" for c in "Secret Name")
    form.set_data(f"BT /T0 10 Tf 0 0 Td <{codes}> Tj ET".encode())
    form.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
                 NameObject("/BBox"): ArrayObject([FloatObject(v) for v in (0, -5, 300, 20)]),
                 NameObject("/Matrix"): ArrayObject([FloatObject(v) for v in (1, 0, 0, 1, 100, 600)]),
                 NameObject("/Resources"): DictionaryObject({NameObject("/Font"): DictionaryObject(
                     {NameObject("/T0"): _type0_font(writer)})})})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/XObject"): DictionaryObject(
        {NameObject("/Fm1"): writer._add_object(form)})})
    content = DecodedStreamObject()
    content.set_data(b"q /Fm1 Do Q 0 g 95 595 42 15 re f\n")
    page[NameObject("/Contents")] = writer._add_object(content)
    path = tmp_path / "cid.pdf"
    with path.open("wb") as handle:
        writer.write(handle)
    report = pr.check_pdf(path)
    assert [f.text for f in report.covered] == ["Secret"]          # 6 glyphs x 0.6 em x 10 pt = 36 pt: x 100-136 in the box 95-137
    output = tmp_path / "cid_clean.pdf"
    outcome = pr.clean_pdf(path, output)
    assert outcome.verified and outcome.removed_glyphs == 6
    assert "Secret" not in text_of(output) and "Name" in text_of(output)


def _image(writer):
    image = DecodedStreamObject()
    image.set_data(b"\x00\x00\x00")
    image.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
                  NameObject("/Width"): NumberObject(1), NameObject("/Height"): NumberObject(1),
                  NameObject("/ColorSpace"): NameObject("/DeviceRGB"), NameObject("/BitsPerComponent"): NumberObject(8)})
    return writer._add_object(image)


def test_images_inside_and_partly_inside_areas(tmp_path):
    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/XObject"): DictionaryObject(
        {NameObject("/Im1"): _image(writer), NameObject("/Im2"): _image(writer)})})
    content = DecodedStreamObject()
    content.set_data(b"q 50 0 0 20 100 100 cm /Im1 Do Q q 400 0 0 300 100 300 cm /Im2 Do Q\n")
    page[NameObject("/Contents")] = writer._add_object(content)
    path = tmp_path / "images.pdf"
    with path.open("wb") as handle:
        writer.write(handle)
    outcome = pr.clean_pdf(path, tmp_path / "images_clean.pdf",
                           boxes=[{"page": 1, "rect": [90, 90, 160, 130]}, {"page": 1, "rect": [100, 300, 150, 350]}])
    assert outcome.images_removed == 1 and any("partly inside" in w for w in outcome.warnings)
    data = PdfReader(tmp_path / "images_clean.pdf").pages[0].get_contents().get_data()
    assert b"/Im1 Do" not in data and b"/Im2 Do" in data


def test_encrypted_pdf_refused(tmp_path):
    writer = PdfWriter(clone_from=make_pdf(tmp_path / "a.pdf", risky=False))
    writer.encrypt("secret-password")
    path = tmp_path / "locked.pdf"
    with path.open("wb") as handle:
        writer.write(handle)
    with pytest.raises(pr.PdfCheckError, match="password"):
        pr.check_pdf(path)


# --------------------------------------------------------------------------- #
# The tool, uploads, selection, settings
# --------------------------------------------------------------------------- #

def run_tool(services, arguments):
    from engine.tools.framework.base import ToolContext
    from engine.tools.formats.legal_documents import PdfRedactionCheckTool

    async def emit(event):
        return None

    context = ToolContext(conversation_id="legal-pdf", model_name="m", services=services, emit=emit)
    return asyncio.run(PdfRedactionCheckTool().run(arguments, context)), context


def test_tool_check_and_clean(services, tmp_path, monkeypatch):
    from engine.security.privacy import sensitive

    marks = []
    monkeypatch.setattr(sensitive, "mark_sensitive", lambda context, category, *args, **kwargs: marks.append(
        (category, args[0] if args else kwargs)))
    source = make_pdf(tmp_path / "brief.pdf")
    result, context = run_tool(services, {"action": "check", "path": str(source)})
    assert result.ok and "Mario Rossi" in result.output and "action=clean" in result.output
    assert result.output.rstrip().endswith("Technical check, not legal advice.")
    assert marks == [("legal", "brief.pdf")]
    result, context = run_tool(services, {"action": "clean", "path": str(source), "terms": "born 1970"})
    assert result.ok and "Verified by re-extracting" in result.output and "unchanged" in result.output
    assert result.files[0] == context.workspace / "outputs" / "brief_cleaned.pdf"
    again, _ = run_tool(services, {"action": "clean", "path": str(source)})
    assert again.files[0].name == "brief_cleaned_2.pdf"
    bad, _ = run_tool(services, {"action": "check", "path": str(tmp_path / "missing.pdf")})
    assert not bad.ok
    (tmp_path / "x.txt").write_text("hello")
    assert not run_tool(services, {"action": "check", "path": str(tmp_path / "x.txt")})[0].ok


def test_clean_flags_given_as_strings(services, tmp_path, monkeypatch):
    from engine.formats.legal_documents import pdf_redaction

    seen = []

    def fake_clean(path, output, boxes, terms, *flags):
        seen.append(flags[:7])
        raise pdf_redaction.PdfCheckError("stop")

    monkeypatch.setattr(pdf_redaction.clean, "clean_pdf", fake_clean)
    source = make_pdf(tmp_path / "brief.pdf")
    run_tool(services, {"action": "clean", "path": str(source), "strip_metadata": "false",
                        "remove_white_text": "true", "remove_hidden": ""})
    assert seen == [(True, True, True, True, False, True, True)]


def test_upload_note_off_by_default(services, tmp_path):
    from engine.api.routes.files.files import describe_legal_upload
    from tests.support.samples.legaldocs_fixtures import make_docx

    pdf = make_pdf(tmp_path / "brief.pdf").read_bytes()
    info = services.files.save_bytes("upload-legal", "brief.pdf", pdf)
    assert services.settings.legaldocs.describe_attachments is False
    assert asyncio.run(describe_legal_upload(services, info))["description"] is None
    services.settings.legaldocs.describe_attachments = True
    described = asyncio.run(describe_legal_upload(services, info))["description"]
    assert "text still extractable under black boxes" in described and "1 unapplied Redact" in described
    assert described.endswith("Technical check, not legal advice.")
    docx_info = services.files.save_bytes("upload-legal", "lease.docx", make_docx(tmp_path / "lease.docx").read_bytes())
    assert "6 tracked changes by Anna Rossi, Bruno Bianchi" in asyncio.run(
        describe_legal_upload(services, docx_info))["description"]
    clean = services.files.save_bytes("upload-legal", "plain.pdf", make_pdf(
        tmp_path / "plain.pdf", b"BT /F1 12 Tf 72 700 Td (Plain) Tj ET", risky=False).read_bytes())
    note = asyncio.run(describe_legal_upload(services, clean))["description"]
    assert note is None or "Redact" not in note


def test_settings_defaults():
    from engine.core.settings import LegalDocsSettings, get_settings

    assert LegalDocsSettings().describe_attachments is False
    assert get_settings().legaldocs.max_pdf_pages == 500
    assert get_settings().agent.permissions["pdf_redaction_check"] == "auto"


class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id="c1"))


@pytest.mark.parametrize("text", ["check the redaction of this PDF", "is this redacted pdf safe to send?",
                                  "oscurare i dati personali nel pdf", "il testo oscurato si legge ancora?",
                                  "rimuovi i metadati del pdf", "caviardage du document", "geschwärzte Stellen prüfen",
                                  "pulisci il pdf prima di inviarlo"])
def test_selected_by_keyword(text):
    from engine.tools.framework.registry import ToolRegistry

    assert "pdf_redaction_check" in [t.name for t in selected(ToolRegistry(), text)]


@pytest.mark.parametrize("text", ["summarize this pdf report", "redactar un correo para el cliente",
                                  "il cielo si è oscurato", "what's the weather tomorrow?"])
def test_unrelated_turns_byte_identical(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert "pdf_redaction_check" not in CORE_TOOLS
    with_tool = selected(ToolRegistry(), text)
    without = selected(ToolRegistry([t for t in default_tools() if t.name not in ("pdf_redaction_check",
                                                                                  "word_revisions")]), text)
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])
