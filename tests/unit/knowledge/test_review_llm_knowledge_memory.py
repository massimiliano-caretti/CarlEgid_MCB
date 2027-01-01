"""
Review r10 (engine/llm, engine/knowledge, engine/memory): defects found reading the slice line by line.

  - a source folder that is not reachable (unmounted drive) no longer drops every indexed file of the source;
  - a file whose modification time changed but whose content did not keeps its vectors (no re-embedding);
  - one PDF page that cannot be rendered no longer stops the OCR of the following pages;
  - a member of a shared collection can no longer read the files left out of it through the document inspector;
  - the long-term memory asks the embedding model again after a failure (it was off until a restart);
  - an Ollama call estimates its prompt once (the estimate was made up to three times per call).
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from tests.unit.knowledge.test_document_rag import make_index, write
from tests.unit.knowledge.test_mcp_share_check import _shared_index

from engine.knowledge import ocr as ocr_module
from engine.knowledge.inspector import inspect_file, query_test

TEXT = ("The boiler of the house in Via Roma is serviced every October by the plumber, who also checks the "
        "radiators and the pressure of the heating circuit before the winter.")


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Knowledge index
# --------------------------------------------------------------------------- #

def test_unreachable_source_folder_keeps_its_index(tmp_path):
    index, _client, database = make_index(tmp_path)
    folder = tmp_path / "drive"
    write(folder, "boiler.txt", TEXT)
    source = index.add_source(str(folder), None)
    first = run(index.index_source(source["id"]))
    assert first["files"] == 1 and first["chunks"] >= 1
    hidden = tmp_path / "drive_unmounted"
    folder.rename(hidden)                                # the drive is unmounted
    result = run(index.index_source(source["id"]))
    assert result["missing"] is True and result["removed"] == 0
    assert database.query("SELECT COUNT(*) AS n FROM knowledge_files")[0]["n"] == 1
    assert index.list_sources(None)[0]["notice"]["key"] == "Folder not found: {folder}"
    hidden.rename(folder)                                # back: indexed as before, nothing re-embedded
    again = run(index.index_source(source["id"]))
    assert again.get("missing") is None and again["files"] == 1


def test_touched_file_reuses_its_own_vectors(tmp_path):
    index, client, _database = make_index(tmp_path)
    folder = tmp_path / "docs"
    path = write(folder, "boiler.txt", TEXT)
    source = index.add_source(str(folder), None)
    run(index.index_source(source["id"]))
    calls = len(client.embed_calls)
    stat = path.stat()
    os.utime(path, (stat.st_atime, stat.st_mtime + 100))   # touched: same content, new modification time
    result = run(index.index_source(source["id"]))
    assert result["updated"] == 1 and result["chunks"] >= 1
    assert len(client.embed_calls) == calls                # the vectors of the previous version were reused
    hits = run(index.search("boiler radiators", None, rerank=False))
    assert hits and hits[0].path == str(path)


def test_changed_file_is_embedded_again(tmp_path):
    index, client, _database = make_index(tmp_path)
    folder = tmp_path / "docs"
    path = write(folder, "boiler.txt", TEXT)
    source = index.add_source(str(folder), None)
    run(index.index_source(source["id"]))
    calls = len(client.embed_calls)
    path.write_text(TEXT.replace("October", "November"), encoding="utf-8")
    stat = path.stat()
    os.utime(path, (stat.st_atime, stat.st_mtime + 100))
    run(index.index_source(source["id"]))
    assert len(client.embed_calls) == calls + 1


def test_excluded_folders_are_skipped_by_the_walk(tmp_path):
    folder = tmp_path / "docs"
    write(folder, "keep.txt", TEXT)
    write(folder / "private", "skip.txt", TEXT)
    index, _client, _database = make_index(tmp_path)
    index._excluded = [(folder / "private").resolve()]
    names = sorted(p.name for p in index._candidate_files(folder).files)
    assert names == ["keep.txt"]


def test_one_unrenderable_pdf_page_does_not_stop_the_ocr(tmp_path, monkeypatch):
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    image = tmp_path / "page.png"
    image.write_bytes(b"png")

    async def render(_pdf, page, _folder):
        return None if page == 1 else image

    async def tesseract(_program, _image, _languages):
        return "Text of a scanned page that is long enough to be kept."

    async def languages(_program):
        return []

    monkeypatch.setattr(ocr_module, "render_pdf_page", render)
    monkeypatch.setattr(ocr_module, "tesseract_image", tesseract)
    monkeypatch.setattr(ocr_module, "tesseract_languages", languages)
    monkeypatch.setattr(ocr_module, "tesseract_program", lambda: "/usr/bin/tesseract")
    monkeypatch.setattr(ocr_module, "which", lambda name: f"/usr/bin/{name}")
    texts, status = run(ocr_module.DocumentOcr("tesseract").read(pdf, [1, 2, 3]))
    assert sorted(texts) == [2, 3] and status == ocr_module.OCR_DONE


def test_missing_renderer_still_reports_ocr_missing(tmp_path, monkeypatch):
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    async def render(_pdf, _page, _folder):
        return None

    monkeypatch.setattr(ocr_module, "render_pdf_page", render)
    monkeypatch.setattr(ocr_module, "tesseract_program", lambda: "/usr/bin/tesseract")
    monkeypatch.setattr(ocr_module, "which", lambda name: None)
    assert run(ocr_module.DocumentOcr("tesseract").read(pdf, [1, 2])) == ({}, ocr_module.OCR_MISSING)


# --------------------------------------------------------------------------- #
# Document inspector: files left out of a shared collection
# --------------------------------------------------------------------------- #

def test_member_cannot_inspect_a_file_left_out_of_the_collection(tmp_path):
    index, collection, paths = _shared_index(tmp_path)
    personal, clean = str(paths["personal"]), str(paths["clean"])
    source_id = index.collection_source_ids(collection["id"], "anna").pop()
    index.set_collection_exclusions(collection["id"], [personal], "anna")
    index.add_collection_member(collection["id"], "marco", "anna")
    assert inspect_file(index, source_id, personal, "anna") is not None          # the owner sees everything
    assert inspect_file(index, source_id, personal, "marco") is None             # left out for the member
    assert inspect_file(index, source_id, clean, "marco") is not None


@pytest.mark.parametrize("scope", ["source", "collection"])
def test_member_query_test_never_shows_the_left_out_files(tmp_path, scope):
    index, collection, paths = _shared_index(tmp_path)
    personal = str(paths["personal"])
    source_id = index.collection_source_ids(collection["id"], "anna").pop()
    index.set_collection_exclusions(collection["id"], [personal], "anna")
    index.add_collection_member(collection["id"], "marco", "anna")
    arguments = {"source_id": source_id} if scope == "source" else {"collection_id": collection["id"]}
    owner = run(query_test(index, "Mario Rossi contacts IBAN", "anna", rerank=False, **arguments))
    member = run(query_test(index, "Mario Rossi contacts IBAN", "marco", rerank=False, **arguments))
    assert any(hit["path"] == personal for hit in owner["hits"])
    shown = [hit["path"] for hit in member["hits"]]
    shown += [entry["path"] for ranking in member["rankings"].values() for entry in ranking]
    assert personal not in shown


# --------------------------------------------------------------------------- #
# Long-term memory: embeddings retried after a failure
# --------------------------------------------------------------------------- #

class FlakyEmbeddings:
    def __init__(self):
        self.fail = True
        self.calls = 0

    async def embed(self, model, texts):
        self.calls += 1
        if self.fail:
            raise ConnectionError("Ollama is starting")
        return [[1.0, 0.0, 0.0] for _ in texts]


def test_long_term_memory_retries_the_embeddings_after_a_failure(tmp_path, monkeypatch):
    from engine.memory import long_term_memory as ltm
    from engine.storage.database import Database

    database = Database(tmp_path / "db.sqlite")
    try:
        client = FlakyEmbeddings()
        memory = ltm.LongTermMemory(database, client, "embed")
        clock = [1000.0]
        monkeypatch.setattr(ltm.time, "monotonic", lambda: clock[0])
        assert run(memory._embed("first")) is None and client.calls == 1
        assert run(memory._embed("second")) is None and client.calls == 1      # within the pause: text search
        client.fail = False
        clock[0] += ltm.EMBEDDING_RETRY_S + 1
        assert run(memory._embed("third")) == [1.0, 0.0, 0.0] and client.calls == 2
        assert memory._embeddings_available is True
    finally:
        database.close()


def test_embeddings_switched_off_by_hand_stay_off(tmp_path):
    from engine.memory.long_term_memory import LongTermMemory
    from engine.storage.database import Database

    database = Database(tmp_path / "db.sqlite")
    try:
        client = FlakyEmbeddings()
        client.fail = False
        memory = LongTermMemory(database, client, "embed")
        memory._embeddings_available = False
        assert run(memory._embed("text")) is None and client.calls == 0
    finally:
        database.close()


# --------------------------------------------------------------------------- #
# Ollama client: one prompt estimate per call
# --------------------------------------------------------------------------- #

def test_chat_estimates_the_prompt_once(monkeypatch):
    import httpx

    from engine.llm.context import call_context
    from engine.llm.residency import warm_state
    from engine.llm.backends.ollama_client import OllamaClient

    counted = []
    original = call_context.estimated_prompt_tokens

    def counting(messages, tools=None):
        counted.append(1)
        return original(messages, tools)

    monkeypatch.setattr(call_context, "estimated_prompt_tokens", counting)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "ok"}, "done": True,
                                         "prompt_eval_count": 900, "eval_count": 3})

    async def scenario():
        client = OllamaClient("http://ollama.test")
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client._http_loop = asyncio.get_running_loop()
        warm_state.bind_conversation("chat-1")
        with warm_state.main_call():
            reply = await client.chat("model", [{"role": "user", "content": "hello " * 900}], options={"num_ctx": 8192})
        await client.aclose()
        return reply

    assert run(scenario())["content"] == "ok"
    assert len(counted) == 1


def test_dump_prompt_covers_the_non_streaming_chat(tmp_path, monkeypatch):
    import httpx

    from engine.llm.backends import ollama_client
    from engine.llm.backends.ollama_client import OllamaClient

    monkeypatch.setattr(ollama_client, "DUMP_DIR", str(tmp_path))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "ok"}, "done": True})

    async def scenario():
        client = OllamaClient("http://ollama.test")
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client._http_loop = asyncio.get_running_loop()
        await client.chat("model", [{"role": "user", "content": "hi"}])
        await client.aclose()

    run(scenario())
    assert len(list(Path(tmp_path).glob("*.json"))) == 1


# --------------------------------------------------------------------------- #
# ComfyUI: a slow / dropped /history answer does not fail a running generation
# --------------------------------------------------------------------------- #

def test_comfyui_wait_survives_a_transient_history_error(monkeypatch):
    import httpx

    from engine.integrations.comfyui import comfyui_client

    answers = iter(["timeout", "garbage", "done"])

    def handler(request: httpx.Request) -> httpx.Response:
        answer = next(answers)
        if answer == "timeout":
            raise httpx.ReadTimeout("busy", request=request)
        if answer == "garbage":
            return httpx.Response(200, content=b"<html>")
        return httpx.Response(200, json={"p1": {"status": {"completed": True}, "outputs": {
            "9": {"images": [{"filename": "a.png"}]}}}})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(comfyui_client.httpx, "AsyncClient",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(comfyui_client, "POLL_INTERVAL_S", 0.01)
    client = comfyui_client.ComfyUIClient("http://comfy.invalid")
    assert run(client.wait_for_outputs("p1", timeout_s=10)) == [{"filename": "a.png"}]


# --------------------------------------------------------------------------- #
# Browser agent: a failed DNS lookup is not remembered, an answer expires
# --------------------------------------------------------------------------- #

def test_url_policy_retries_a_failed_lookup_and_expires_answers(monkeypatch):
    from engine.integrations.browser import safety

    calls = []
    addresses = {"value": None}

    async def resolver(host, port):
        calls.append(host)
        if addresses["value"] is None:
            raise OSError("temporary DNS failure")
        return [addresses["value"]]

    clock = [100.0]
    monkeypatch.setattr(safety.time, "monotonic", lambda: clock[0])
    policy = safety.UrlPolicy(resolver=resolver)
    assert "not reachable" in run(policy.check("https://example.org/"))
    addresses["value"] = "93.184.216.34"
    assert run(policy.check("https://example.org/")) is None and len(calls) == 2      # asked again
    assert run(policy.check("https://example.org/a")) is None and len(calls) == 2     # cached
    addresses["value"] = "10.0.0.5"
    clock[0] += safety.ADDRESS_CACHE_S + 1
    assert "private" in run(policy.check("https://example.org/b"))                    # expired: resolved again


# --------------------------------------------------------------------------- #
# Small JSON stores and the user's instructions are written atomically
# --------------------------------------------------------------------------- #

def test_user_instructions_and_planner_files_are_replaced_atomically(tmp_path, monkeypatch):
    from engine.core import atomic_write as atomic_module
    from engine.llm.context.context_calibration import CalibrationStore
    from engine.llm.residency.memory_planner import MemoryPlanner
    from engine.memory.user_instructions import UserInstructions

    written = []
    original = atomic_module.atomic_write

    def spy(path, data, encoding="utf-8"):
        written.append(Path(path).name)
        return original(path, data, encoding)

    monkeypatch.setattr(atomic_module, "atomic_write", spy)
    instructions = UserInstructions(tmp_path / "INSTRUCTIONS.md")
    assert "Always answer briefly" in instructions.write("# Rules\n- Always answer briefly.\n")
    CalibrationStore(tmp_path / "context_calibration.json").record("m|q|f16", ctx=8192, size_mb=3000, vram_mb=3000)
    planner = MemoryPlanner(object(), 8192, overrides_file=tmp_path / "context_overrides.json")
    assert planner.set_context_override("m", 16384)
    assert written == ["INSTRUCTIONS.md", "context_calibration.json", "context_overrides.json"]
    assert MemoryPlanner(object(), 8192, overrides_file=tmp_path / "context_overrides.json").context_override("m") == 16384
