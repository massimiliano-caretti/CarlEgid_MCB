"""
Semantic code search (engine/coding/repo_index/semantic.py): chunking from the index symbols, incremental
embedding by content hash, cosine search, RRF fusion, the residency-gated background build, and the search_code /
find_related integration with a fake embedding model (no Ollama).
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
from pathlib import Path

import pytest

from engine.coding import repo_index
from engine.coding.repo_index import semantic

WORDS = re.compile(r"[a-z]+")
SYNONYMS = {"price": "money", "prices": "money", "cost": "money", "costs": "money", "rounded": "round",
            "rounding": "round", "round": "round", "cents": "money", "email": "mail", "mail": "mail", "send": "mail",
            "message": "mail"}


def fake_vector(text: str, dimension: int = 64) -> list[float]:
    """Bag of (normalized) words hashed into a vector: texts sharing concepts are similar."""
    vector = [0.0] * dimension
    for raw in WORDS.findall(re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower()):
        word = SYNONYMS.get(raw, raw)
        bucket = int(hashlib.md5(word.encode()).hexdigest(), 16) % dimension
        vector[bucket] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


class FakeOllama:
    def __init__(self, fail: bool = False):
        self.calls: list[list[str]] = []
        self.fail = fail

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        if self.fail:
            raise RuntimeError("model 'bge-m3' not found")
        self.calls.append(list(texts))
        return [fake_vector(text) for text in texts]


class FakeResidency:
    def __init__(self, fits: bool = True):
        self.fits = fits
        self.turn_active = False

    async def fits_alongside(self, model: str) -> bool:
        return self.fits


PROJECT = {
    "shop/pricing.py": ('"""Prices."""\n\n\ndef round_price(value):\n    """Round a price to cents."""\n'
                        "    return round(value * 100) / 100\n\n\nclass Cart:\n    \"\"\"A shopping cart.\"\"\"\n\n"
                        "    def __init__(self):\n        self.items = []\n\n"
                        "    def total(self):\n        return sum(round_price(i) for i in self.items)\n"),
    "shop/mailer.py": ("import smtplib\n\n\ndef send_receipt(address, body):\n    \"\"\"Send the receipt by email.\"\"\"\n"
                       "    server = smtplib.SMTP('localhost')\n    server.sendmail('shop', address, body)\n"),
    "shop/config.py": "\n".join(f"SETTING_{n} = {n}" for n in range(12)) + "\n",
}


@pytest.fixture(autouse=True)
def index_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_REPO_INDEX_DIR", str(tmp_path / "repo-index-db"))
    roots: list[Path] = []
    yield roots
    for root in roots:
        repo_index.wait_for_build(root, 30)
        repo_index.forget(root)
    semantic._tasks.clear()
    semantic._retry_at.clear()


def project(tmp_path: Path, roots: list[Path]) -> tuple[Path, object]:
    root = tmp_path / "proj"
    for relative, text in PROJECT.items():
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_text(text, encoding="utf-8")
    roots.append(root)
    index = repo_index.get_index(root)
    assert index.refresh()["complete"]
    return root, index


def embedder(fake: FakeOllama):
    async def embed(texts):
        return await fake.embed("bge-m3", texts)
    return embed


def test_chunks_follow_the_symbols():
    text = PROJECT["shop/pricing.py"]
    symbols = [{"name": "round_price", "kind": "function", "line": 4, "end_line": 6, "container": ""},
               {"name": "Cart", "kind": "class", "line": 9, "end_line": 16, "container": ""},
               {"name": "__init__", "kind": "method", "line": 12, "end_line": 13, "container": "Cart"},
               {"name": "total", "kind": "method", "line": 15, "end_line": 16, "container": "Cart"}]
    chunks = semantic.chunk_file("shop/pricing.py", text, symbols)
    spans = {(c.name, c.kind): (c.start, c.end) for c in chunks}
    assert spans[("round_price", "function")] == (4, 6)
    assert spans[("Cart", "class")] == (9, 11)                    # header up to the first member
    assert spans[("Cart.total", "method")] == (15, 16)
    assert all(c.text.startswith("shop/pricing.py\n") for c in chunks)
    # files without symbols: windows of lines
    config = semantic.chunk_file("shop/config.py", PROJECT["shop/config.py"], [])
    assert config and config[0].kind == "code" and config[0].start == 1
    # a long function is split in windows
    long_text = "def big():\n" + "".join(f"    x{n} = {n}\n" for n in range(150))
    windows = semantic.chunk_file("a.py", long_text, [{"name": "big", "kind": "function", "line": 1, "end_line": 151,
                                                        "container": ""}])
    assert len(windows) == 3 and all(w.end - w.start < semantic.MAX_CHUNK_LINES for w in windows)


def test_build_is_incremental_by_content_hash(tmp_path, index_dir):
    root, index = project(tmp_path, index_dir)
    fake = FakeOllama()
    stats = asyncio.run(semantic.build(index, embedder(fake), "bge-m3"))
    assert stats["complete"] and stats["files"] == 3 and semantic.coverage(index, "bge-m3") == 1.0
    embedded = sum(len(call) for call in fake.calls)
    assert embedded == stats["chunks"] > 0
    # nothing changed: nothing embedded again
    fake.calls.clear()
    assert asyncio.run(semantic.build(index, embedder(fake), "bge-m3"))["files"] == 0 and not fake.calls
    # one file changed (re-indexed by the graph index): only that file is embedded again
    (root / "shop/mailer.py").write_text(PROJECT["shop/mailer.py"] + "\n\ndef bounce():\n    return None\n")
    index.update_paths([root / "shop/mailer.py"])
    assert semantic.coverage(index, "bge-m3") < 1.0
    again = asyncio.run(semantic.build(index, embedder(fake), "bge-m3"))
    assert again["files"] == 1 and all(text.startswith("shop/mailer.py") for call in fake.calls for text in call)
    # another embedding model: everything is embedded again
    fake.calls.clear()
    assert asyncio.run(semantic.build(index, embedder(fake), "other-embed"))["files"] == 3


def test_build_stops_when_asked_and_resumes(tmp_path, index_dir):
    _, index = project(tmp_path, index_dir)
    fake = FakeOllama()
    answers = iter([True, False])

    async def should_continue():
        return next(answers, False)

    stats = asyncio.run(semantic.build(index, embedder(fake), "bge-m3", should_continue))
    assert stats["stopped"] and stats["files"] == 1 and 0 < semantic.coverage(index, "bge-m3") < 1.0
    assert asyncio.run(semantic.build(index, embedder(fake), "bge-m3"))["files"] == 2     # the rest only


def test_search_by_meaning_and_rrf(tmp_path, index_dir):
    _, index = project(tmp_path, index_dir)
    asyncio.run(semantic.build(index, embedder(FakeOllama()), "bge-m3"))
    hits = semantic.search(index, fake_vector("where are costs rounded to cents"), "bge-m3", limit=3)
    assert hits[0].path == "shop/pricing.py" and hits[0].name == "round_price"
    mail = semantic.search(index, fake_vector("send a message"), "bge-m3", limit=1)
    assert mail[0].path == "shop/mailer.py"
    assert semantic.search(index, fake_vector("send"), "bge-m3", under="nowhere") == []
    fused = semantic.rrf(["a", "b", "c"], ["c", "a"])
    assert [key for key, _ in fused] == ["a", "c", "b"]


def test_looks_natural():
    assert semantic.looks_natural("where are the prices rounded")
    assert not semantic.looks_natural("def round_price")
    assert not semantic.looks_natural("round_price")
    assert not semantic.looks_natural(r"foo\(.*\)")
    assert not semantic.looks_natural("Cart.total")


# --------------------------------------------------------------------------- #
# Background build and tools
# --------------------------------------------------------------------------- #

def attach(services, fits: bool = True, fail: bool = False) -> FakeOllama:
    fake = FakeOllama(fail=fail)
    services.ollama.embed = fake.embed
    services.residency = FakeResidency(fits)
    services.settings.memory.embedding_model = "bge-m3"
    return fake


def run_background(services, root) -> None:
    async def main():
        assert semantic.schedule(services, root)
        await semantic._tasks[str(Path(root).resolve())]
    asyncio.run(main())


def test_background_build_respects_residency(services, tmp_path, index_dir):
    root, index = project(tmp_path, index_dir)
    fake = attach(services, fits=False)
    run_background(services, root)
    assert semantic.coverage(index, "bge-m3") == 0.0 and not fake.calls       # would evict the main model: postponed
    assert not semantic.schedule(services, root)                              # cooling down
    semantic._retry_at.clear()
    services.residency.fits = True
    run_background(services, root)
    assert semantic.coverage(index, "bge-m3") == 1.0
    services.settings.agent.semantic_code_search = "off"
    assert not semantic.schedule(services, root)


def test_background_build_waits_for_the_turn_to_end(services, tmp_path, index_dir, monkeypatch):
    root, index = project(tmp_path, index_dir)
    attach(services)
    services.residency.turn_active = True
    monkeypatch.setattr(semantic, "IDLE_POLL_S", 0.01)

    async def main():
        semantic.schedule(services, root)
        await asyncio.sleep(0.1)
        assert semantic.coverage(index, "bge-m3") == 0.0                      # nothing while a turn runs
        services.residency.turn_active = False
        await semantic._tasks[str(root.resolve())]
    asyncio.run(main())
    assert semantic.coverage(index, "bge-m3") == 1.0


def test_missing_embedding_model_degrades(services, tmp_path, index_dir, caplog):
    root, index = project(tmp_path, index_dir)
    attach(services, fail=True)
    run_background(services, root)
    assert semantic.coverage(index, "bge-m3") == 0.0
    assert "ollama pull bge-m3" in caplog.text
    assert asyncio.run(semantic.query(services, root, "where are prices rounded")) is None


def tool_context(services, root):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    return ToolContext(conversation_id="chat-semantic", model_name="m", services=services, emit=emit, project_root=root)


def test_search_code_semantic_mode_fuses_meaning_and_words(services, tmp_path, index_dir):
    from engine.tools.files.search import SearchCodeTool

    root, index = project(tmp_path, index_dir)
    attach(services)
    asyncio.run(semantic.build(index, embedder(FakeOllama()), "bge-m3"))
    context = tool_context(services, root)
    result = asyncio.run(SearchCodeTool().run({"pattern": "where are costs rounded to cents", "mode": "semantic"}, context))
    assert result.ok and "by meaning" in result.output
    first = result.output.splitlines()[1]
    assert first.startswith("shop/pricing.py:4-6 round_price") and "meaning + words" in first
    # a question in words with no literal match: semantic search on its own
    implicit = asyncio.run(SearchCodeTool().run({"pattern": "how is a message sent to the customer"}, context))
    assert "shop/mailer.py" in implicit.output and "by meaning" in implicit.output
    # regex searches are unchanged
    plain = asyncio.run(SearchCodeTool().run({"pattern": "def round_price"}, context))
    assert plain.output.startswith("Results in") and "shop/pricing.py:4:def round_price(value):" in plain.output


def test_search_code_degrades_to_words_without_semantic_index(services, tmp_path, index_dir):
    from engine.tools.files.search import SearchCodeTool

    root, index = project(tmp_path, index_dir)
    attach(services, fits=False)                                    # the embedding model would evict: no semantic
    asyncio.run(semantic.build(index, embedder(FakeOllama()), "bge-m3"))
    result = asyncio.run(SearchCodeTool().run({"pattern": "round the price", "mode": "semantic"}, tool_context(services, root)))
    assert result.ok and "not available yet" in result.output and "shop/pricing.py" in result.output


def test_find_related_fuses_semantic_hits_for_questions(services, tmp_path, index_dir):
    from engine.tools.code.related import FindRelatedTool

    root, index = project(tmp_path, index_dir)
    attach(services)
    asyncio.run(semantic.build(index, embedder(FakeOllama()), "bge-m3"))
    result = asyncio.run(FindRelatedTool().run({"target": "how is the receipt delivered to the customer"},
                                               tool_context(services, root)))
    assert result.ok and "Similar code (by meaning)" in result.output and "shop/mailer.py" in result.output
    # a symbol target: the graph alone (no embedding call needed)
    by_symbol = asyncio.run(FindRelatedTool().run({"target": "round_price"}, tool_context(services, root)))
    assert "Similar code" not in by_symbol.output and "shop/pricing.py" in by_symbol.output


def test_build_never_blocks_the_event_loop_on_the_index_lock(tmp_path, index_dir):
    """A sweep holding the index lock (a batch being written) must not freeze the event loop of the build."""
    import threading

    _, index = project(tmp_path, index_dir)
    held, release = threading.Event(), threading.Event()

    def sweep():
        with index.lock:
            held.set()
            release.wait(5)

    async def scenario():
        worker = threading.Thread(target=sweep)
        worker.start()
        held.wait(5)
        ticks = 0

        async def ticker():
            nonlocal ticks
            while not release.is_set():
                ticks += 1
                await asyncio.sleep(0.01)

        tick_task = asyncio.create_task(ticker())
        build_task = asyncio.create_task(semantic.build(index, embedder(FakeOllama()), "bge-m3"))
        await asyncio.sleep(0.3)                       # the build waits for the lock in a worker thread meanwhile
        assert ticks >= 5
        release.set()
        stats = await build_task
        await tick_task
        worker.join()
        return stats

    assert asyncio.run(scenario())["files"] == 3
