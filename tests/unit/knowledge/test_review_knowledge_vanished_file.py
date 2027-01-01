"""Review r8: a file deleted between the folder walk and the change check must not abort the whole indexing run."""

import asyncio

from engine.knowledge.knowledge_index import KnowledgeIndex
from engine.knowledge.ocr import DocumentOcr


def test_needs_work_of_a_vanished_file_is_true_instead_of_raising(tmp_path):
    vanished = tmp_path / "gone.md"                       # listed by the walk, deleted before the check
    known = {"mtime": 1.0, "index_version": 99, "ocr_status": None}
    assert asyncio.run(KnowledgeIndex._needs_work(None, vanished, known, DocumentOcr("off"))) is True
