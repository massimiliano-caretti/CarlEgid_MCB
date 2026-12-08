"""
Granite-Docling reading a PDF for a chat turn (read_document and the other tools load a PDF in a thread,
engine/knowledge/loaders/documents/pdf.py): when the turn is stopped the reading ends at the next page. A thread
cannot be cancelled, and without this the pages left (up to knowledge.ocr_max_pages, minutes each on the CPU) were
still read for nobody, the worker busy for the next document. The indexing opens the same scope around the thread
that loads a file, so a cancelled indexing job ends the reading too; an indexing that goes on reads every page.

A worker that could not start (its model does not load, the helper hangs) is not started again for every document:
the PDF extractor asks it for each PDF with a poor page, and each failed start costs seconds (up to START_TIMEOUT_S
when the helper hangs) of the indexing or of a chat turn. It is tried again after START_RETRY_S.
"""

from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.platform import processes
from engine.knowledge import granite_docling
from engine.knowledge.granite_docling import GraniteDoclingError, GraniteDoclingWorker
from engine.knowledge.loaders.documents import pdf
from tests.unit.knowledge.test_granite_docling import (FakeWorker, _fresh_logs, _model, _use,  # noqa: F401 (fixtures)
                                                       three_pages)

BROKEN_HELPER = """
with open({starts!r}, "a") as starts:
    starts.write("x")
print('@@RESULT {{"ready": false, "error": "RuntimeError: weights not readable"}}', flush=True)
"""


def test_a_stopped_turn_ends_the_reading_at_the_next_page(three_pages, monkeypatch):  # noqa: F811
    scope = processes.ProcessScope()

    class StoppedWhileReading(FakeWorker):
        def page_markdown(self, image):
            text = super().page_markdown(image)
            scope.kill_all()                               # Stop was pressed while this page was read
            return text

    worker = StoppedWhileReading()
    _use(monkeypatch, "granite_docling", False, worker)
    with scope, pytest.raises(processes.ProcessCancelled):
        pdf.load_pdf_document(three_pages)
    assert worker.seen == ["page1.png"]                    # the two pages left are not read


def test_without_a_stop_and_in_the_indexing_every_page_is_read(three_pages, monkeypatch):  # noqa: F811
    worker = FakeWorker()
    _use(monkeypatch, "granite_docling", False, worker)
    with processes.ProcessScope():                         # a turn that goes on
        assert pdf.load_pdf_document(three_pages).extractor == "granite_docling"
    assert processes.current_scope() is None               # the indexing: no scope at all
    assert pdf.load_pdf_document(three_pages).extractor == "granite_docling"
    assert worker.seen == ["page1.png", "page2.png", "page3.png"] * 2


def test_a_stopped_indexing_reaches_the_thread_that_reads_the_file(tmp_path, monkeypatch):
    """The indexing loads each file in a thread (index_build._load): when its job is cancelled (stopped by the owner,
    the engine stopping) that thread must see it, or a scanned PDF goes on being read page after page."""
    from engine.knowledge import index_build
    from engine.knowledge.loaders.documents import LoadedDocument

    reading, go_on, seen = threading.Event(), threading.Event(), {}

    def slow_loader(path):
        reading.set()
        go_on.wait(10)                                     # a page is being read while the job is cancelled
        try:
            processes.check_cancelled()                    # what the PDF extractor asks before its next page
            seen["stopped"] = False
        except processes.ProcessCancelled:
            seen["stopped"] = True
        return LoadedDocument([])

    monkeypatch.setattr(index_build, "load_document_full", slow_loader)
    index = SimpleNamespace(options=SimpleNamespace(ocr_max_pages=50))

    async def scenario():
        job = asyncio.create_task(index_build.IndexingMixin._load(index, tmp_path / "scan.pdf", None))
        await asyncio.to_thread(reading.wait, 10)
        job.cancel()
        await asyncio.wait({job})
        go_on.set()                                        # asyncio.run waits for the thread before it returns

    asyncio.run(scenario())
    assert seen == {"stopped": True}


def test_a_worker_that_cannot_start_is_not_started_again_for_every_document(tmp_path, monkeypatch):
    starts = tmp_path / "starts.txt"
    helper = tmp_path / "broken.py"
    helper.write_text(BROKEN_HELPER.format(starts=str(starts)), encoding="utf-8")
    worker = GraniteDoclingWorker(Path(sys.executable), _model(tmp_path), helper, device="cpu", idle_s=0)
    worker._missing = ""                                   # skip the import check
    for _ in range(3):                                     # three documents, one after the other
        with pytest.raises(GraniteDoclingError, match="weights not readable"):
            worker.page_markdown(tmp_path / "page.png")
    assert starts.read_text() == "x"                       # one start, not one per document
    monkeypatch.setattr(granite_docling, "START_RETRY_S", 0.0, raising=False)
    with pytest.raises(GraniteDoclingError, match="weights not readable"):
        worker.page_markdown(tmp_path / "page.png")
    assert starts.read_text() == "xx"                      # tried again once the retry time has passed
