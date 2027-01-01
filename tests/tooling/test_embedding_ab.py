"""
The embedding A/B harness (scripts/dev/embedding_ab.py, embedding_ab_tasks.py) with a fake embedder: no model, no
network. The prompts follow the role, a Matryoshka variant reuses the vectors of its full-size twin (no second model
call) and renormalises them, NaN / inf / zero vectors are counted, the ranking metrics and the paired statistics are
right on hand-made cases, and the code / owner tasks run CarlEgid's own code on temporary data (the owner's
database copy is opened read-only: its bytes never change).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import sqlite3
import zlib
from pathlib import Path

import pytest

from scripts.dev import embedding_ab as ab
from scripts.dev import embedding_ab_tasks as tasks

DIM = 64


class FakeBackend:
    """Hashed bag of words (deterministic, semantic enough for exact-word queries); records every call."""

    def __init__(self, poison: str = ""):
        self.calls: list[list[str]] = []
        self.poison = poison

    async def __call__(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        out = []
        for text in texts:
            if self.poison and self.poison in text:
                out.append([math.nan] * DIM)
                continue
            vector = [0.0] * DIM
            for word in re.findall(r"[a-zà-ÿ]+", text.lower()):
                if len(word) > 2 and word not in ("task", "query", "title", "none", "text", "search", "result"):
                    vector[zlib.crc32(word[:6].encode()) % DIM] += 1.0
            vector[0] += 0.01
            out.append(vector)
        return out


def run(coro):
    return asyncio.run(coro)


def test_prompts_follow_the_role_and_plain_models_get_the_text_as_is():
    backend = FakeBackend()
    gemma = ab.Embedder("g", backend, prompts="gemma")
    run(gemma.embed("g", ["a document"]))
    gemma.role, gemma.task = "query", "code retrieval"
    run(gemma.embed("g", ["where is x"]))
    assert backend.calls == [["title: none | text: a document"], ["task: code retrieval | query: where is x"]]
    plain_backend = FakeBackend()
    plain = ab.Embedder("p", plain_backend)
    plain.role = "query"
    run(plain.embed("p", ["where is x", "where is x"]))
    assert plain_backend.calls == [["where is x"]]          # sent once, as it is


def test_qwen3_prompts_instruct_the_queries_only():
    backend = FakeBackend()
    qwen = ab.Embedder("q", backend, prompts="qwen3")
    run(qwen.embed("q", ["a document"]))
    qwen.role = "query"
    run(qwen.embed("q", ["where is x"]))
    qwen.task = "code retrieval"
    run(qwen.embed("q", ["where is y", "Instruct: given already\nQuery:z"]))
    search, code = ab.QWEN3_INSTRUCTIONS["search result"], ab.QWEN3_INSTRUCTIONS["code retrieval"]
    assert backend.calls == [["a document"], [f"Instruct: {search}\nQuery:where is x"],
                             [f"Instruct: {code}\nQuery:where is y", "Instruct: given already\nQuery:z"]]


def test_the_ollama_backend_can_keep_the_model_on_the_cpu(monkeypatch):
    import engine.llm.backends.ollama_client as client_module

    seen = {}

    class FakeClient:
        def __init__(self, url):
            self.embedding_device = "gpu"

        async def embed(self, model, texts):
            seen["device"] = self.embedding_device
            return [[1.0] for _ in texts]

    monkeypatch.setattr(client_module, "OllamaClient", FakeClient)
    assert run(ab.backend_from("ollama:bge-m3", "http://x", "cpu")(["t"])) == [[1.0]] and seen["device"] == "cpu"


def test_a_matryoshka_variant_reuses_the_vectors_and_renormalises():
    backend = FakeBackend()
    full = ab.Embedder("g-768", backend, prompts="gemma", dim=None)
    short = ab.Embedder("g-8", backend, prompts="gemma", dim=8, shared=full)
    long_vector = run(full.embed("x", ["alpha beta gamma delta"]))[0]
    short_vector = run(short.embed("x", ["alpha beta gamma delta"]))[0]
    assert len(backend.calls) == 1 and len(long_vector) == DIM and len(short_vector) == 8
    assert math.isclose(math.sqrt(sum(v * v for v in short_vector)), 1.0, rel_tol=1e-9)
    assert short.timing()["texts"] == 1                       # the shared timings: one model call in all


def test_numerical_safety_counts_nan_and_zero_vectors():
    health = ab.Health()
    for vector in ([1.0, 0.0], [math.nan, 1.0], [math.inf, 0.0], [0.0, 0.0]):
        health.check(vector)
    assert health.as_dict() == {"vectors": 4, "nan": 1, "inf": 1, "zero": 1, "dims": [2], "min_norm": 0.0,
                               "max_norm": 1.0, "safe": False}
    embedder = ab.Embedder("bad", FakeBackend(poison="broken"))
    run(embedder.embed("bad", ["fine text", "broken text"]))
    assert embedder.health.nan == 1 and not embedder.health.as_dict()["safe"]


def test_rank_metrics():
    row = ab.rank_metrics(["x", "a", "y", "b"], ["a", "b"], ks=(1, 2, 5))
    assert row["rank"] == 2 and row["rr"] == 0.5 and row["hit@1"] == 0.0 and row["hit@2"] == 1.0
    assert row["recall@2"] == 0.5 and row["recall@5"] == 1.0
    ideal = 1 + 1 / math.log2(3)
    assert row["ndcg@10"] == round((1 / math.log2(3) + 1 / math.log2(5)) / ideal, 4)
    missing = ab.rank_metrics(["x"], ["a"])
    assert missing["rank"] is None and missing["rr"] == 0.0 and missing["ndcg@10"] == 0.0


def test_paired_statistics_and_sign_test():
    result = ab.paired([0.0, 0.5, 1.0, 1.0], [1.0, 0.5, 1.0, 0.0])
    assert (result["b_wins"], result["b_losses"], result["ties"]) == (1, 1, 2) and result["diff"] == 0.0
    assert result["ci95"][0] <= 0.0 <= result["ci95"][1] and result["sign_p"] == 1.0
    assert ab.sign_test(10, 0) == round(2 / 2 ** 10, 4)
    with pytest.raises(ValueError):
        ab.paired([1.0], [])
    a = {"tools": {"rows": [{"id": "t1", "rr": 1.0}, {"id": "t2", "rr": 0.5}]}}
    b = {"tools": {"rows": [{"id": "t2", "rr": 1.0}, {"id": "t1", "rr": 1.0}]}}
    compared = ab.compare(a, b, (("tools", "rr"), ("code", "rr")))
    assert list(compared) == ["tools:rr"] and compared["tools:rr"]["b_wins"] == 1   # matched by id, missing task skipped


PROJECT = {
    "pkg/pricing.py": "def compute_discount(price, rate):\n    \"\"\"Apply a discount rate to a price.\"\"\"\n"
                      "    return price * (1 - rate)\n",
    "pkg/mailer.py": "def send_receipt(address, body):\n    \"\"\"Send the receipt by email.\"\"\"\n"
                     "    return address, body\n",
}


def test_code_task_runs_the_semantic_index_on_a_copy(tmp_path):
    source = tmp_path / "src"
    for relative, text in PROJECT.items():
        (source / relative).parent.mkdir(parents=True, exist_ok=True)
        (source / relative).write_text(text, encoding="utf-8")
    spec = tmp_path / "queries.json"
    spec.write_text(json.dumps({"corpus": ["pkg"], "queries": [
        {"id": "c1", "lang": "en", "query": "discount rate price", "targets": ["pkg/pricing.py"]},
        {"id": "c2", "lang": "en", "query": "receipt email address", "targets": ["pkg/mailer.py"]}]}))
    backend = FakeBackend()
    result = run(tasks.code(ab.Embedder("fake", backend, prompts="gemma"), spec, source))
    assert result["summary"]["hit@1"] == 1.0 and result["summary"]["files"] == 2
    assert all(text.startswith("title: none | text: pkg/") for text in backend.calls[0])     # documents first
    assert backend.calls[-1] == ["task: code retrieval | query: receipt email address"]
    assert sorted(p.relative_to(source).as_posix() for p in source.rglob("*.py")) == sorted(PROJECT)   # untouched


def test_owner_task_reads_the_copy_read_only(tmp_path):
    db = tmp_path / "copy.sqlite3"
    connection = sqlite3.connect(db)
    connection.execute("CREATE TABLE memories (id TEXT, name TEXT, description TEXT, content TEXT)")
    connection.execute("CREATE TABLE skills (id TEXT, name TEXT, description TEXT)")
    connection.executemany("INSERT INTO memories VALUES (?,?,?,?)", [
        ("m1", "user-city", "Dove vive", "Vive a Oxford"), ("m2", "user-music", "Musica", "Ama il rock")])
    connection.execute("INSERT INTO skills VALUES ('s1', 'median', 'calcola la mediana')")
    connection.commit()
    connection.close()
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    queries = tmp_path / "owner.json"
    queries.write_text(json.dumps({"memories": [{"id": "q1", "query": "oxford", "targets": ["m1"]},
                                                {"id": "q2", "query": "rock", "targets": ["m2"]}],
                                   "skills": [{"id": "q3", "query": "mediana", "targets": ["s1"]}]}))
    result = run(tasks.owner(ab.Embedder("fake", FakeBackend()), db, queries))
    assert result["memories"]["summary"]["hit@1"] == 1.0 and result["skills"]["summary"]["queries"] == 1
    assert {row["id"] for row in result["memories"]["rows"]} == {"q1", "q2"}
    assert "query" not in json.dumps(result["memories"]["rows"])                # ids and scores only
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before


def test_main_writes_only_under_the_label_folder(tmp_path, monkeypatch):
    async def fake_run_all(embedder, selected, args):
        await embedder.embed(embedder.label, ["a text"])
        return {"tools": {"summary": {"rr": 1.0}, "rows": [{"id": "t1", "rr": 1.0}]}}

    monkeypatch.setattr(tasks, "run_all", fake_run_all)
    monkeypatch.setattr(ab, "backend_from", lambda spec, url, device="gpu": FakeBackend())
    code = ab.main(["--a", "base=ollama:m", "--b", "cand=server:http://x", "--b-dims", "64,8", "--tasks", "tools",
                    "--out-root", str(tmp_path), "--label", "run1"])
    report = json.loads((tmp_path / "run1" / "results.json").read_text())
    assert code == 0 and list(report["models"]) == ["base", "cand-64", "cand-8"]
    assert report["comparisons"]["cand-8"]["tools:rr"]["ties"] == 1
    assert [p.name for p in tmp_path.rglob("*") if p.is_file()] == ["results.json"]
    assert ab.main(["--a", "base=ollama:m", "--b", "cand=server:http://x", "--tasks", "tools",
                    "--out-root", str(tmp_path / "none")]) == 0 and not (tmp_path / "none").exists()


def test_backend_spec_is_checked():
    with pytest.raises(ValueError):
        ab.backend_from("http://x", "http://127.0.0.1:11434")
    assert callable(ab.backend_from("server:http://127.0.0.1:1", "u"))
