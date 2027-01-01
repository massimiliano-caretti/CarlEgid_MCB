"""
The document-search embedding A/B (scripts/bench/rag_embedding_ab.py) with fake models: no Ollama, no server, no
network. Both models index the same chunks of bench/rag_qa through the real KnowledgeIndex, the metrics are split by
language and paired by question, the cost rounds alternate the order of the models, the raw backends send what
the servers expect (Ollama on the CPU: num_gpu 0) and the report is written only into --out-dir.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "bench"))

import rag_embedding_ab as bench  # noqa: E402

from scripts.dev import embedding_ab as ab  # noqa: E402

DIM = 64


def hashed(texts: list[str], calls: list | None = None) -> list[list[float]]:
    if calls is not None:
        calls.append(list(texts))
    out = []
    for text in texts:
        vector = [0.0] * DIM
        for word in re.findall(r"[a-zà-ÿ]+", text.lower()):
            if len(word) > 2:
                vector[zlib.crc32(word[:6].encode()) % DIM] += 1.0
        vector[0] += 0.01
        out.append(vector)
    return out


def backend(calls: list | None = None):
    async def call(texts):
        return hashed(texts, calls)
    return call


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(scope="module")
def two_models():
    plain_calls, qwen_calls = [], []
    plain = run(bench.quality(ab.Embedder("plain", backend(plain_calls))))
    qwen = run(bench.quality(ab.Embedder("qwen", backend(qwen_calls), prompts="qwen3")))
    return plain, qwen, plain_calls, qwen_calls


def test_both_models_index_the_same_chunks_and_only_queries_get_the_instruction(two_models):
    plain, qwen, plain_calls, qwen_calls = two_models
    assert plain["texts"] == qwen["texts"] and plain["index"]["chunks"] >= len(plain["texts"]) > 10
    assert plain["index"]["dims"] == [DIM] and plain["index"]["bytes_per_vector"] == DIM * 4
    assert plain["index"]["vector_bytes"] == DIM * 4 * plain["index"]["chunks"] and plain["index"]["db_bytes"] > 0
    instructed = [text for batch in qwen_calls for text in batch if text.startswith("Instruct: ")]
    assert instructed and all("\nQuery:" in text for text in instructed)
    assert not any(text.startswith("Instruct: ") for text in qwen["texts"])            # documents as they are
    assert not any(text.startswith("Instruct: ") for batch in plain_calls for text in batch)


def test_metrics_by_language_and_paired_by_question(two_models):
    plain, qwen, _, _ = two_models
    hybrid = plain["summary"]["hybrid"]["by_lang"]
    assert set(hybrid) >= {"all", "en", "it"} and hybrid["all"]["n"] == sum(
        values["n"] for lang, values in hybrid.items() if lang != "all")
    assert set(hybrid["all"]) == {"n", *bench.METRICS}
    assert all(0.0 <= hybrid["all"][name] <= 1.0 for name in bench.METRICS)
    paired = bench.paired_quality(plain, qwen)
    assert set(paired) == {f"{mode}:{name}" for mode in bench.MODES for name in bench.METRICS}
    assert paired["hybrid:mrr"]["n"] == hybrid["all"]["n"]
    same = bench.paired_quality(plain, plain)
    assert all(value["diff"] == 0.0 and value["ties"] == value["n"] for value in same.values())


def test_headline_rows_leave_out_gaps_negatives_and_ocr():
    rows = [{"id": "a", "source_hit": True, "lang": "en"}, {"id": "b", "source_hit": False, "gap": "T1"},
            {"id": "c", "source_hit": True, "requires": "ocr"}, {"id": "d", "scope_ok": True}]
    assert [row["id"] for row in bench.headline_rows(rows)] == ["a"]
    rows = [{"lang": "en", "source_hit": True, "reciprocal_rank": 1.0, "ndcg": 1.0, "answer_recall": True},
            {"lang": "it", "source_hit": False, "reciprocal_rank": 0.0, "ndcg": 0.0, "answer_recall": False}]
    by_lang = bench.by_language(rows)
    assert by_lang["all"] == {"n": 2, "mrr": 0.5, "ndcg@5": 0.5, "source_hit@5": 0.5, "answer_recall@5": 0.5}
    assert by_lang["it"]["mrr"] == 0.0 and "mixed" not in by_lang


def test_timing_alternates_the_order_and_measures_every_call():
    order = []

    def recorder(label):
        async def call(texts):
            order.append((label, len(texts)))
            return hashed(texts)
        return call

    texts = [f"chunk {n}" for n in range(70)]
    queries = {"a": ["q1", "q2"], "b": ["Instruct: x\nQuery:q1", "Instruct: x\nQuery:q2"]}
    result = run(bench.timing({"a": recorder("a"), "b": recorder("b")}, {"a": None, "b": None}, texts, queries, 2, 32))
    assert [count for label, count in order[:3]] == [32, 32, 6]                     # the index's batches
    first_round = [label for label, _ in order[:6]]
    assert first_round == ["a"] * 3 + ["b"] * 3
    after_queries = [label for label, _ in order[6:10]]
    assert after_queries == ["a", "b", "b", "a"]                                    # who goes first alternates
    second_round = [label for label, _ in order[10:16]]
    assert second_round == ["b"] * 3 + ["a"] * 3                                    # B A in the second round
    for label in ("a", "b"):
        summary = result[label]["summary"]
        assert len(result[label]["index_s"]) == 2 and summary["queries"] == 4 and summary["chunks"] == 70
        assert summary["index_cpu_s_per_1000_median"] is None                     # no process to read
        assert len(result[label]["index_load"]) == 2 and len(result[label]["index_load"][0]) == 2


def test_raw_backends_call_the_servers_directly():
    class Response:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            return None

        def json(self):
            return self.data

    class Http:
        def __init__(self):
            self.posts = []

        async def post(self, url, json):
            self.posts.append((url, json))
            if url.endswith("/api/embed"):
                return Response({"embeddings": [[1.0] for _ in json["input"]]})
            return Response({"data": [{"index": 1, "embedding": [2.0]}, {"index": 0, "embedding": [1.0]}]})

    http = Http()
    ollama = bench.raw_backend("ollama:bge-m3", "http://o:11434/", "cpu", http)
    server = bench.raw_backend("server:http://s:8784", "http://o", "cpu", http)
    assert run(ollama(["a"])) == [[1.0]] and run(server(["a", "b"])) == [[1.0], [2.0]]      # in the texts' order
    (url, payload), (server_url, server_payload) = http.posts
    assert url == "http://o:11434/api/embed" and payload["options"] == {"num_gpu": 0} and payload["model"] == "bge-m3"
    assert server_url == "http://s:8784/v1/embeddings" and server_payload == {"input": ["a", "b"]}
    run(bench.raw_backend("ollama:bge-m3", "http://o", "gpu", http)(["a"]))
    assert "options" not in http.posts[-1][1]


def test_process_readers_on_this_process():
    assert bench.find_process("") is None
    assert bench.find_process("no-such-model-file-xyz.gguf") is None
    assert bench.rss_mb(os.getpid()) > 0 and bench.cpu_seconds(os.getpid()) >= 0
    assert bench.rss_mb(None) is None and bench.cpu_seconds(None) is None
    with bench.RssSampler(os.getpid(), every=0.01) as sampler:
        sum(range(10000))
    assert sampler.peak and sampler.peak > 0


def test_main_writes_the_report_only_into_out_dir(tmp_path, monkeypatch, two_models):
    plain, qwen, _, _ = two_models

    async def fake_run(args):
        assert args.ollama_device == "cpu" and args.b_prompts == "qwen3" and args.repeat == 2
        timing = run_in_thread(bench.timing({"a": backend(), "b": backend()}, {"a": None, "b": None},
                                            plain["texts"][:3], {"a": ["q"], "b": ["q"]}, 1, 32))
        strip = lambda result: {key: value for key, value in result.items() if key not in ("texts", "queries")}  # noqa: E731
        return {"date": "d", "load_start": [1.0, 1.0, 1.0], "load_end": [1.0, 1.0, 1.0],
                "models": {"a": strip(plain), "b": strip(qwen)}, "paired": bench.paired_quality(plain, qwen),
                "timing": timing, "rss_mb": {"a": {"idle": 10.0, "peak": 12.0}, "b": {"idle": 5.0, "peak": 6.0}}}

    monkeypatch.setattr(bench, "run", fake_run)
    out = tmp_path / "out"
    assert bench.main(["--a", "a=ollama:bge-m3", "--b", "b=server:http://s", "--b-prompts", "qwen3",
                       "--repeat", "2", "--out-dir", str(out)]) == 0
    assert sorted(p.name for p in tmp_path.rglob("*") if p.is_file()) == ["results.json", "summary.md"]
    report = json.loads((out / "results.json").read_text())
    assert "texts" not in report["models"]["a"] and report["rss_mb"]["b"]["peak"] == 6.0
    summary = (out / "summary.md").read_text()
    assert "| hybrid:mrr |" in summary and "## Quality, dense" in summary and "| b | all |" in summary


def run_in_thread(coro):
    """asyncio.run of a coroutine from inside a running loop (main's asyncio.run): in a worker thread."""
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        return pool.submit(asyncio.run, coro).result()
