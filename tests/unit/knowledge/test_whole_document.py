"""
FEAT-6: read_document, one indexed document read whole (engine/knowledge/whole_document.py,
engine/tools/personal/knowledge_document.py): the chunks joined in order with the chunker's overlap removed (the
original text back), a long document in parts continued with `start`, several matching names listed, and the same
scope as search_documents: a collection's excluded file is read by its owner, never by a member.
"""

from __future__ import annotations

import asyncio
import time

from engine.knowledge import whole_document
from engine.knowledge.text_chunker import chunk_sections
from engine.knowledge.loaders.documents import Section
from tests.unit.agents.chat.test_access_collection_exclusions import shared  # noqa: F401
from tests.unit.knowledge.test_document_rag import FakeClient, write

LONG = "\n\n".join(f"Paragraph {n}. " + " ".join(f"word{n}_{k}" for k in range(40)) for n in range(300))


def _context(services, user_id, conversation):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    return ToolContext(conversation_id=conversation["id"] if conversation else None, model_name="m", services=services,
                       emit=emit, user_id=user_id, restricted=user_id is not None)


def _read(services, user_id, conversation, **arguments):
    tool = services.tools.get("read_document")
    return asyncio.run(tool.run(arguments, _context(services, user_id, conversation)))


def test_the_chunks_give_the_original_text_back_quickly():
    chunks = [chunk.text for chunk in chunk_sections([Section(LONG, "")])]
    assert len(chunks) > 100
    started = time.perf_counter()
    text = whole_document.joined(chunks)
    elapsed = time.perf_counter() - started
    assert " ".join(text.split()) == " ".join(LONG.split()) and elapsed < 0.1, elapsed
    assert whole_document.joined(["alpha", "beta"]) == "alpha\nbeta"         # no overlap: never glued together
    part, rest = whole_document.page(LONG, 0, 5000)
    assert len(part) <= 5000 and part.endswith("\n\n") and LONG[rest:].startswith("Paragraph")
    assert whole_document.page(LONG, rest, 10 ** 9) == (LONG[rest:], None)


def test_read_document_in_parts_and_by_name(services, tmp_path):
    knowledge = services.knowledge
    knowledge._client = FakeClient()
    folder = tmp_path / "docs"
    write(folder, "report.md", LONG)
    write(folder, "report-notes.md", "Short notes about the report, with the open points.")
    write(folder / "old", "report.md", "An older report.")
    source = knowledge.add_source(str(folder), None)
    asyncio.run(knowledge.index_source(source["id"]))
    services.settings.knowledge.whole_document_chars = 20_000

    listed = _read(services, None, None, name="report")
    assert "3 documents match" in listed.output and "report-notes.md" in listed.output
    notes = _read(services, None, None, name="report-notes.md")
    assert "Short notes about the report, with the open points." in notes.output and "(51 characters, whole)" in notes.output
    assert "2 documents match" in _read(services, None, None, name="report.md").output     # two folders, same name
    first = _read(services, None, None, name="docs/report.md")
    assert first.ok and "Paragraph 0." in first.output and first.structured["next"]
    second = _read(services, None, None, name="docs/report.md", start=first.structured["next"])
    assert "Paragraph 0." not in second.output and second.structured["start"] == first.structured["next"]
    assert not _read(services, None, None, name="missing.pdf").ok


def test_a_member_never_reads_an_excluded_file(services, shared):  # noqa: F811
    chats, personal, _ = shared
    assert "IBAN" in _read(services, *chats["anna"], name="personal.md").output
    member = _read(services, *chats["marco"], name="personal.md")
    assert not member.ok and "IBAN" not in (member.output or "")
    assert _read(services, *chats["marco"], name="clean.md").ok
