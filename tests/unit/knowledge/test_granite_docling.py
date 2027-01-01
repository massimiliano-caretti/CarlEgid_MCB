"""
Granite-Docling v2 for hard documents (engine/knowledge/granite_docling.py, its helper engine/sandbox/helpers/
granite_docling.py), off by default, with fakes only (no model, no torch):
  - the helper's JSON-lines protocol through GraniteDoclingWorker (a fake helper script), its device and errors;
  - the device choice (auto: the GPU only with enough free VRAM);
  - the PDF extractor: granite_docling reads every page, auto with the switch only the poor or empty pages, auto
    without it never starts the worker; a failure falls back to today's path;
  - the OCR order: Granite-Docling first when allowed, then Tesseract; a failure mid-run reads with Tesseract;
  - the settings: off by default, the interpreter and the model folder.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.knowledge import granite_docling, ocr
from engine.knowledge.granite_docling import GraniteDoclingError, GraniteDoclingWorker
from engine.knowledge.loaders.documents import pdf

LONG = "This page has a good text layer with plenty of words in it. " * 6          # > POOR_PAGE_CHARS
TABLE = "| Sensor | 10 °C |\n|---|---|\n| MQ-135 | 412.5 |"


@pytest.fixture(autouse=True)
def _fresh_logs():
    granite_docling._LOGGED.clear()
    yield
    granite_docling._LOGGED.clear()


class FakeWorker:
    def __init__(self, fail_on: int | None = None, text: str = TABLE):
        self.seen: list[str] = []
        self.fail_on, self.text = fail_on, text

    def page_markdown(self, image: Path) -> str:
        self.seen.append(Path(image).name)
        if self.fail_on is not None and len(self.seen) >= self.fail_on:
            raise GraniteDoclingError("worker exited")
        return f"{self.text}\n(read from {Path(image).name})"


# --------------------------------------------------------------------------- the helper protocol

def _model(tmp_path: Path) -> Path:
    folder = tmp_path / "granite-docling-v2-500m"
    folder.mkdir()
    (folder / "config.json").write_text("{}")
    return folder


def test_the_worker_protocol_with_a_fake_helper(tmp_path, monkeypatch):
    helper = tmp_path / "fake_granite.py"
    helper.write_text(textwrap.dedent('''
        import json, sys
        device, model, limit = sys.argv[2], sys.argv[3], int(sys.argv[4])
        print("loading weights 100%"); print('@@RESULT {"ready": true, "device": "%s"}' % device, flush=True)
        for line in sys.stdin:
            r = json.loads(line)
            if r["image"].endswith("bad.png"):
                print('@@RESULT {"ok": false, "error": "cannot identify image file"}', flush=True); continue
            print("@@RESULT " + json.dumps({"ok": True, "markdown": "# Title\\n\\n| a | b |\\n|---|---|\\n| 1 | 2 |",
                  "tokens": r["max_new_tokens"], "truncated": False, "fine_route": False}), flush=True)
    '''))
    monkeypatch.setattr(granite_docling, "gpu_free_mb", lambda: 1000)              # too little VRAM: the CPU
    worker = GraniteDoclingWorker(Path(sys.executable), _model(tmp_path), helper, max_new_tokens=512, idle_s=0)
    worker._missing = ""                                                            # skip the import check
    try:
        assert worker.page_markdown(tmp_path / "page1.png").startswith("# Title\n\n| a | b |")
        assert worker.device == "cpu"
        with pytest.raises(GraniteDoclingError, match="cannot identify"):
            worker.page_markdown(tmp_path / "bad.png")
        assert "| 1 | 2 |" in worker.page_markdown(tmp_path / "page2.png")         # alive after an error
    finally:
        worker.stop()


def test_a_helper_that_dies_or_is_missing_raises(tmp_path):
    helper = tmp_path / "dies.py"
    helper.write_text("import sys; sys.exit(3)\n")
    worker = GraniteDoclingWorker(Path(sys.executable), _model(tmp_path), helper, device="cpu", idle_s=0)
    worker._missing = ""
    with pytest.raises(GraniteDoclingError, match="exited"):
        worker.page_markdown(tmp_path / "page.png")
    absent = GraniteDoclingWorker(tmp_path / "no_python", tmp_path, helper)
    assert "carlegid_media" in absent.missing()
    with pytest.raises(GraniteDoclingError):
        absent.page_markdown(tmp_path / "page.png")
    no_model = GraniteDoclingWorker(Path(sys.executable), tmp_path / "nothing", helper)
    assert "model is not on this computer" in no_model.missing()


def test_worker_for_says_once_why_it_cannot_run(tmp_path, caplog):
    settings = SimpleNamespace(knowledge=SimpleNamespace(granite_docling=True, granite_docling_python=str(
        tmp_path / "missing" / "python"), granite_docling_model="", granite_docling_device="auto",
        granite_docling_max_new_tokens=4096), paths=SimpleNamespace(models_dir=tmp_path))
    with caplog.at_level("WARNING"):
        assert granite_docling.worker_for(settings) is None
        assert granite_docling.worker_for(settings) is None
    assert sum("Granite-Docling not used" in r.message for r in caplog.records) == 1


def test_the_device_choice():
    assert granite_docling.pick_device("auto", lambda: 8000) == "cuda"
    assert granite_docling.pick_device("auto", lambda: 1500) == "cpu"                # the chat model keeps its VRAM
    assert granite_docling.pick_device("auto", lambda: None) == "cpu"                # no NVIDIA GPU
    assert granite_docling.pick_device("cpu", lambda: 8000) == "cpu"
    assert granite_docling.pick_device("weird", lambda: 8000) == "cuda"              # unknown value: auto


def test_the_helper_turns_doclang_into_text_without_docling_core():
    spec = importlib.util.spec_from_file_location("granite_docling_helper", granite_docling.HELPER)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)                                    # stdlib only at import: no torch needed
    doclang = ("<doclang><title><loc_10><loc_10><loc_200><loc_30>Sensor Report</title>"
               "<otsl><ched/>Sensor<ched/>Drift<nl/><fcel/>MQ-135<fcel/>1.8<nl/>")   # cut short: no closing tags
    text = helper.plain_text(doclang)
    assert text.splitlines()[0] == "Sensor Report" and "MQ-135 | 1.8" in text and "<" not in text
    if importlib.util.find_spec("docling_core") is None:
        assert helper.to_markdown(doclang) == text


# --------------------------------------------------------------------------- the PDF extractor

def _pdf(path: Path, pages: list[str]) -> Path:
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    font_ref = writer._add_object(font)
    for text in pages:
        page = writer.add_blank_page(612, 792)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject(
            {NameObject("/F1"): font_ref})})
        lines = [f"BT /F1 9 Tf 40 {740 - i * 12} Td ({text[i * 80:(i + 1) * 80]}) Tj ET"
                 for i in range((len(text) + 79) // 80)]
        stream = DecodedStreamObject()
        stream.set_data("\n".join(lines).encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    with open(path, "wb") as handle:
        writer.write(handle)
    return path


@pytest.fixture
def three_pages(tmp_path, monkeypatch):
    """Page 1 a good text layer, page 2 a poor one, page 3 none; pages render to a fake PNG."""
    path = _pdf(tmp_path / "report.pdf", [LONG, "Table 1 below shows the sensor responses", ""])
    monkeypatch.setattr(pdf, "render_page_png", lambda path, page: b"\x89PNG fake " + str(page).encode())
    monkeypatch.setattr(pdf, "_load_pdf_poppler", lambda path: None)
    monkeypatch.setattr(pdf, "_max_pages", lambda: 50)
    return path


def _use(monkeypatch, choice: str, switch: bool, worker) -> None:
    monkeypatch.setattr(pdf, "_choice", lambda: choice)
    monkeypatch.setattr(granite_docling, "enabled", lambda settings=None: switch)
    monkeypatch.setattr(granite_docling, "worker_for", lambda settings=None: worker)


def test_auto_with_the_switch_reads_only_the_poor_and_empty_pages(three_pages, monkeypatch):
    worker = FakeWorker()
    _use(monkeypatch, "auto", True, worker)
    document = pdf.load_pdf_document(three_pages)
    assert worker.seen == ["page2.png", "page3.png"]
    assert document.extractor == "granite_docling" and document.pages_without_text == []
    texts = {section.location: section.text for section in document.sections}
    assert texts["page 1"].startswith("This page has a good text layer")             # pypdf's text kept
    assert texts["page 2"].startswith(TABLE) and texts["page 3"].startswith(TABLE)    # the table stays a table
    assert [s.location for s in document.sections] == ["page 1", "page 2", "page 3"]


def test_granite_docling_reads_every_page(three_pages, monkeypatch):
    worker = FakeWorker()
    _use(monkeypatch, "granite_docling", False, worker)
    document = pdf.load_pdf_document(three_pages)
    assert worker.seen == ["page1.png", "page2.png", "page3.png"] and document.extractor == "granite_docling"


def test_auto_without_the_switch_never_starts_it(three_pages, monkeypatch):
    _use(monkeypatch, "auto", False, None)
    monkeypatch.setattr(granite_docling, "worker_for", lambda settings=None: pytest.fail("started"))
    document = pdf.load_pdf_document(three_pages)
    assert document.extractor == "pypdf" and document.pages_without_text == [3]


def test_a_failing_worker_falls_back_to_todays_path_said_once(three_pages, monkeypatch, caplog):
    _use(monkeypatch, "granite_docling", True, FakeWorker(fail_on=1))
    with caplog.at_level("WARNING"):
        first = pdf.load_pdf_document(three_pages)
        second = pdf.load_pdf_document(three_pages)
    assert first.extractor == second.extractor == "pypdf" and first.pages_without_text == [3]
    assert sum("worker exited" in r.message for r in caplog.records) == 1
    _use(monkeypatch, "granite_docling", True, None)                                  # cannot run here at all
    assert pdf.load_pdf_document(three_pages).extractor == "pypdf"


def test_a_worker_failing_midway_keeps_the_pages_it_read(three_pages, monkeypatch):
    worker = FakeWorker(fail_on=2)
    _use(monkeypatch, "auto", True, worker)
    document = pdf.load_pdf_document(three_pages)
    assert worker.seen == ["page2.png", "page3.png"]
    texts = {section.location: section.text for section in document.sections}
    assert texts["page 2"].startswith(TABLE) and document.pages_without_text == [3]  # page 3 left for the OCR


def test_the_render_runs_in_the_poppler_sandbox(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(pdf.shutil, "which", lambda name: f"/usr/bin/{name}")

    def command(program, path, arguments=None):
        seen.update(program=program, arguments=arguments)
        return None                                                        # no bubblewrap: never unconfined
    monkeypatch.setattr(pdf, "poppler_command", command)
    assert pdf.render_page_png(tmp_path / "x.pdf", 4) is None
    assert seen["program"] == "/usr/bin/pdftoppm" and seen["arguments"][-1] == "/in.pdf"
    assert seen["arguments"][seen["arguments"].index("-f") + 1] == "4"


# --------------------------------------------------------------------------- the OCR engine order

@pytest.fixture
def scan(tmp_path, monkeypatch):
    from PIL import Image

    path = tmp_path / "scan.png"
    Image.new("L", (40, 40), 255).save(path)
    monkeypatch.setattr(ocr, "tesseract_program", lambda: "/usr/bin/tesseract")

    async def tesseract(program, image, languages):
        return "Tesseract read this scanned page, flat text only"
    monkeypatch.setattr(ocr, "tesseract_image", tesseract)

    async def languages(program):
        return ["eng"]
    monkeypatch.setattr(ocr, "tesseract_languages", languages)
    return path


def test_ocr_tries_granite_docling_first_only_when_allowed(scan, monkeypatch):
    worker = FakeWorker()
    monkeypatch.setattr(granite_docling, "worker_for", lambda settings=None: worker)
    texts, status = asyncio.run(ocr.DocumentOcr("auto", granite=True).read(scan))
    assert status == ocr.OCR_DONE and texts[1].startswith(TABLE) and worker.seen == ["scan.png"]
    off = ocr.DocumentOcr("auto", granite=False)
    assert asyncio.run(off.engine()).name == ocr.TESSERACT                           # today's order when off
    assert asyncio.run(ocr.DocumentOcr("granite_docling").engine()).name == ocr.GRANITE
    assert asyncio.run(ocr.DocumentOcr("tesseract", granite=True).engine()).name == ocr.TESSERACT


def test_ocr_falls_back_to_tesseract_when_granite_cannot_run(scan, monkeypatch):
    monkeypatch.setattr(granite_docling, "worker_for", lambda settings=None: None)
    engine = asyncio.run(ocr.DocumentOcr("granite_docling").engine())
    assert engine.name == ocr.TESSERACT
    failing = FakeWorker(fail_on=1)
    monkeypatch.setattr(granite_docling, "worker_for", lambda settings=None: failing)
    run = ocr.DocumentOcr("auto", granite=True)
    texts, status = asyncio.run(run.read(scan))
    assert status == ocr.OCR_DONE and texts[1].startswith("Tesseract read this")    # the same page, read again
    assert asyncio.run(run.engine()).name == ocr.TESSERACT                           # the rest of the run too


# --------------------------------------------------------------------------- the settings

def test_off_by_default_with_its_interpreter_and_model_folder(tmp_path):
    from engine.core.settings.data import KnowledgeSettings

    knowledge = KnowledgeSettings()
    assert knowledge.granite_docling is False and knowledge.granite_docling_device == "auto"
    assert knowledge.pdf_extractor == "auto" and knowledge.ocr == "auto"
    settings = SimpleNamespace(knowledge=knowledge, paths=SimpleNamespace(models_dir=tmp_path))
    assert not granite_docling.enabled(settings)
    assert granite_docling.python_path(settings) == granite_docling.DEFAULT_PYTHON
    assert granite_docling.DEFAULT_PYTHON.parts[-3:] == ("carlegid_media", "bin", "python")
    assert granite_docling.model_path(settings) == tmp_path / "granite-docling-v2-500m"
    knowledge.granite_docling_model = str(tmp_path / "elsewhere")
    knowledge.granite_docling_python = str(tmp_path / "env" / "bin" / "python")
    assert granite_docling.model_path(settings) == tmp_path / "elsewhere"
    assert granite_docling.python_path(settings) == tmp_path / "env" / "bin" / "python"


def test_the_settings_file_lists_the_switch_off():
    import yaml

    root = Path(__file__).resolve().parents[3]
    knowledge = yaml.safe_load((root / "config" / "settings.yaml").read_text(encoding="utf-8"))["knowledge"]
    assert knowledge["granite_docling"] is False and knowledge["granite_docling_python"] == ""
