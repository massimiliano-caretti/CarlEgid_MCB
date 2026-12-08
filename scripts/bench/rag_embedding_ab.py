#!/usr/bin/env python3
"""
Document-search A/B of two embedding models (written for bge-m3 vs Qwen3-Embedding-0.6B, 2026-12-08).

Quality (deterministic: one pass per model): the private-document benchmark bench/rag_qa through CarlEgid's real
KnowledgeIndex (scripts/bench/run_rag_bench.py: same fixtures, same chunks, same questions), searched hybrid (the
engine's search: dense + full text, RRF) and dense only, no reranker. Per model: MRR, nDCG@5, source_hit@5 and
answer_recall@5 over the headline questions, overall and by language (en / it / mixed), scope_ok of the collection
negatives, and the paired comparison B - A by question (bootstrap 95% interval, wins / losses, sign test:
scripts/dev/embedding_ab.py). Queries and documents get each model's own prompts (`--b-prompts qwen3`: the
Qwen3-Embedding query instruction, documents unchanged; embedding_ab.Embedder).

Cost (interleaved, under the same load): the chunk texts the index embedded (`--repeat` times over, the bench has
few chunks) are embedded again in `--rounds` rounds per model, in the index's batches (engine/knowledge EMBED_BATCH), in A B / B A order by round -> wall seconds and
server CPU seconds per 1000 chunks; then every question as one query, alternating which model goes first ->
latency p50 / p95. The model servers are called directly (no client cache). Load averages before / after each
phase, the peak and idle RSS of each model's server process (/proc, sampled every 0.2 s), the vector size and the
index size (bytes of the stored vectors and of the database file).

    python scripts/bench/rag_embedding_ab.py --a bge-m3=ollama:bge-m3 --ollama-device cpu \\
        --b qwen3-embedding-0.6b=server:http://127.0.0.1:8784 --b-prompts qwen3 \\
        --b-process Qwen3-Embedding-0.6B-Q8_0.gguf --rounds 3 --out-dir eval/results/embedding_ab/<date>_<label>

Nothing is written outside the temporary folders and --out-dir (results.json, summary.md).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "scripts" / "bench"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import run_rag_bench as rag  # noqa: E402

from scripts.dev import embedding_ab as ab  # noqa: E402

METRICS = {"mrr": "reciprocal_rank", "ndcg@5": "ndcg", "source_hit@5": "source_hit", "answer_recall@5": "answer_recall"}
LANGS = ("all", "en", "it", "mixed")
MODES = ("hybrid", "dense")


# --------------------------------------------------------------------------- #
# Quality
# --------------------------------------------------------------------------- #

def headline_rows(rows: list[dict]) -> list[dict]:
    """The scored questions that count in run_rag_bench's headline numbers."""
    return [row for row in rows if "source_hit" in row and not row.get("gap") and not row.get("requires")]


def by_language(rows: list[dict]) -> dict:
    """{lang: {metric: mean, "n": questions}} over the headline questions ("all" = every language)."""
    out = {}
    for lang in LANGS:
        chosen = [row for row in headline_rows(rows) if lang == "all" or row.get("lang") == lang]
        if chosen:
            out[lang] = {"n": len(chosen), **{name: ab.mean([float(row[key]) for row in chosen])
                                              for name, key in METRICS.items()}}
    return out


async def quality(embedder: ab.Embedder) -> dict:
    """One model through the real index: scored rows per mode, the embedded chunk texts and the index size."""
    spec = rag.load_questions()
    with tempfile.TemporaryDirectory(prefix="carlegid-rag-embed-ab-") as tmp:
        workdir = Path(tmp)
        documents, generated = rag.prepare_documents(workdir)
        embedder.role = "document"
        index, database, collections, ingestion = await rag.build_index(workdir, documents, embedder, embedder.label,
                                                                         spec, generated)
        texts = list(embedder.cache)                   # what the index embedded, in order (documents: no prompts)
        stored = database.query("SELECT COUNT(*) AS n, SUM(LENGTH(embedding)) AS bytes FROM knowledge_chunks "
                                "WHERE embedding IS NOT NULL")[0]
        embedder.role, embedder.task = "query", "search result"
        rows: dict[str, list[dict]] = {}
        for mode in MODES:
            if mode == "dense":
                index._fts_ranked = lambda *args, **kwargs: []     # as run_rag_bench --compare-dense
            rows[mode] = []
            for item in spec["questions"]:
                hits, seconds = await rag.retrieve(index, item, collections, rag.TOP_K)
                rows[mode].append(rag.score_retrieval(item, hits, documents, spec["collections"], rag.TOP_K, seconds))
        database.close()
        db_bytes = sum(path.stat().st_size for path in workdir.glob("bench.sqlite*"))
    dims = sorted(embedder.health.dims)
    return {"rows": rows, "texts": texts, "queries": [item["question"] for item in spec["questions"]],
            "index": {"chunks": int(stored["n"] or 0), "dims": dims, "vector_bytes": int(stored["bytes"] or 0),
                      "bytes_per_vector": int(stored["bytes"] or 0) // max(1, int(stored["n"] or 0)),
                      "db_bytes": db_bytes, "files_indexed": ingestion["indexed"]},
            "summary": {mode: {"by_lang": by_language(rows[mode]),
                               "scope_ok": rag.summarize(rows[mode])["scope_ok"]} for mode in MODES},
            "health": embedder.health.as_dict()}


def paired_quality(result_a: dict, result_b: dict) -> dict:
    """B - A per mode and metric, paired by question id (headline questions)."""
    out = {}
    for mode in MODES:
        rows_a = {row["id"]: row for row in headline_rows(result_a["rows"][mode])}
        rows_b = {row["id"]: row for row in headline_rows(result_b["rows"][mode])}
        ids = [key for key in rows_a if key in rows_b]
        for name, key in METRICS.items():
            out[f"{mode}:{name}"] = ab.paired([float(rows_a[i][key]) for i in ids], [float(rows_b[i][key]) for i in ids])
    return out


# --------------------------------------------------------------------------- #
# Cost: raw model calls, server processes
# --------------------------------------------------------------------------- #

def raw_backend(spec: str, ollama_url: str, device: str, http) -> ab.Backend:
    """The model server called directly (no client cache): Ollama /api/embed or an OpenAI-compatible server."""
    kind, _, value = spec.partition(":")
    if kind == "server":
        async def call(texts: list[str]) -> list[list[float]]:
            response = await http.post(f"{value.rstrip('/')}/v1/embeddings", json={"input": texts})
            response.raise_for_status()
            return [row["embedding"] for row in sorted(response.json()["data"], key=lambda row: row["index"])]
        return call
    payload: dict[str, Any] = {"model": value, "keep_alive": "10m"}            # OllamaClient's default keep_alive
    if device == "cpu":
        payload["options"] = {"num_gpu": 0}

    async def call(texts: list[str]) -> list[list[float]]:
        response = await http.post(f"{ollama_url.rstrip('/')}/api/embed", json={**payload, "input": texts})
        response.raise_for_status()
        return response.json()["embeddings"]
    return call


def find_process(fragment: str) -> int | None:
    """The llama-server (Ollama's runner or our own) whose command line contains `fragment`, or None."""
    if not fragment:
        return None
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        program = Path(argv[0].decode("utf-8", "replace")).name if argv and argv[0] else ""
        if program == "llama-server" and any(fragment in part.decode("utf-8", "replace") for part in argv[1:]):
            return int(entry.name)
    return None


def ollama_model_file(ollama_url: str, model: str) -> str | None:
    """The blob Ollama loads for `model` (its Modelfile FROM line)."""
    import httpx
    try:
        modelfile = httpx.post(f"{ollama_url.rstrip('/')}/api/show", json={"model": model}, timeout=10).json()["modelfile"]
    except Exception:
        return None
    return next((line.split(" ", 1)[1].strip() for line in modelfile.splitlines() if line.startswith("FROM /")), None)


def rss_mb(pid: int | None) -> float | None:
    if not pid:
        return None
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        return None
    return None


def cpu_seconds(pid: int | None) -> float | None:
    """User + system CPU seconds of a process so far (/proc/<pid>/stat)."""
    if not pid:
        return None
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    except (OSError, IndexError, ValueError):
        return None


class RssSampler:
    """Peak RSS of one process while it runs (a daemon thread sampling /proc every `every` seconds)."""

    def __init__(self, pid: int | None, every: float = 0.2):
        self.pid, self.every, self.peak = pid, every, rss_mb(pid)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.wait(self.every):
            value = rss_mb(self.pid)
            if value is not None:
                self.peak = max(self.peak or 0.0, value)

    def __enter__(self) -> "RssSampler":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=2)


def load() -> list[float]:
    return [round(value, 2) for value in os.getloadavg()]


async def timing(calls: dict[str, ab.Backend], pids: dict[str, int | None], texts: list[str],
                 queries: dict[str, list[str]], rounds: int, batch: int) -> dict:
    """Interleaved cost measurements: indexing rounds in A B / B A order, then single queries alternating."""
    labels = list(calls)
    out = {label: {"index_s": [], "index_cpu_s": [], "index_load": [], "query_s": [], "query_load": []}
           for label in labels}
    for number in range(rounds):
        order = labels if number % 2 == 0 else labels[::-1]
        for label in order:
            before, cpu_before, started = load(), cpu_seconds(pids[label]), time.perf_counter()
            for start in range(0, len(texts), batch):
                await calls[label](texts[start:start + batch])
            out[label]["index_s"].append(round(time.perf_counter() - started, 3))
            cpu_after = cpu_seconds(pids[label])
            out[label]["index_cpu_s"].append(round(cpu_after - cpu_before, 2) if None not in (cpu_before, cpu_after)
                                             else None)
            out[label]["index_load"].append([before, load()])
        before = load()
        for position in range(len(queries[labels[0]])):
            for label in (order if position % 2 == 0 else order[::-1]):
                started = time.perf_counter()
                await calls[label]([queries[label][position]])
                out[label]["query_s"].append(time.perf_counter() - started)
        for label in labels:
            out[label]["query_load"].append([before, load()])
    for label in labels:
        values = out[label]
        per_1000 = [seconds * 1000 / max(1, len(texts)) for seconds in values["index_s"]]
        cpu = [seconds * 1000 / max(1, len(texts)) for seconds in values["index_cpu_s"] if seconds is not None]
        singles = sorted(values["query_s"])
        values["summary"] = {
            "chunks": len(texts), "rounds": rounds, "batch": batch,
            "index_s_per_1000_median": round(statistics.median(per_1000), 1),
            "index_s_per_1000_min": round(min(per_1000), 1),
            "index_cpu_s_per_1000_median": round(statistics.median(cpu), 1) if cpu else None,
            "query_ms_p50": ab.percentile_ms(singles, 0.5), "query_ms_p95": ab.percentile_ms(singles, 0.95),
            "queries": len(singles)}
        values["query_s"] = [round(seconds, 4) for seconds in values["query_s"]]
    return out


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #

def summary_markdown(report: dict) -> str:
    labels = list(report["models"])
    lines = [f"# Document-search embedding A/B ({report['date']})", "",
             f"A = {labels[0]}, B = {labels[1]}. Load averages (1/5/15 min) at the start: {report['load_start']}, "
             f"at the end: {report['load_end']}.", ""]
    for mode in MODES:
        lines += [f"## Quality, {mode} (headline questions)", "",
                  "| model | lang | n | MRR | nDCG@5 | source_hit@5 | answer_recall@5 |", "|---|---|---|---|---|---|---|"]
        for label in labels:
            for lang, values in report["models"][label]["summary"][mode]["by_lang"].items():
                lines.append(f"| {label} | {lang} | {values['n']} | " + " | ".join(
                    f"{values[name]:.3f}" for name in METRICS) + " |")
        lines.append("")
    lines += ["## Paired B - A (all headline questions)", "", "| mode:metric | diff | 95% CI | B wins / losses / ties |",
              "|---|---|---|---|"]
    for key, value in report["paired"].items():
        lines.append(f"| {key} | {value['diff']:+.3f} | [{value['ci95'][0]:+.3f}, {value['ci95'][1]:+.3f}] | "
                     f"{value['b_wins']} / {value['b_losses']} / {value['ties']} |")
    lines += ["", "## Cost (interleaved, same load)", "",
              "| model | s / 1000 chunks (median, min) | server CPU s / 1000 chunks | query ms p50 / p95 | RSS idle / peak MB "
              "| vector bytes | index bytes (vectors / db) |", "|---|---|---|---|---|---|---|"]
    for label in labels:
        cost, model = report["timing"][label]["summary"], report["models"][label]
        index, rss = model["index"], report["rss_mb"][label]
        lines.append(f"| {label} | {cost['index_s_per_1000_median']} / {cost['index_s_per_1000_min']} | "
                     f"{cost['index_cpu_s_per_1000_median']} | {cost['query_ms_p50']} / {cost['query_ms_p95']} | "
                     f"{rss['idle']} / {rss['peak']} | {index['bytes_per_vector']} | "
                     f"{index['vector_bytes']} / {index['db_bytes']} |")
    return "\n".join(lines) + "\n"


async def run(args) -> dict:
    import httpx

    from engine.knowledge.index_model import EMBED_BATCH

    (label_a, spec_a), (label_b, spec_b) = args.a, args.b
    embedders = {label_a: ab.Embedder(label_a, ab.backend_from(spec_a, args.ollama_url, args.ollama_device), args.a_prompts),
                 label_b: ab.Embedder(label_b, ab.backend_from(spec_b, args.ollama_url, args.ollama_device), args.b_prompts)}
    report: dict[str, Any] = {"date": time.strftime("%Y-%m-%d %H:%M"), "load_start": load(), "models": {},
                              "args": {"a": spec_a, "b": spec_b, "a_prompts": args.a_prompts,
                                       "b_prompts": args.b_prompts, "ollama_device": args.ollama_device}}
    results = {}
    for label, embedder in embedders.items():
        print(f"== quality {label}", flush=True)
        results[label] = await quality(embedder)
        report["models"][label] = {key: value for key, value in results[label].items() if key not in ("texts", "queries")}
        print(json.dumps(results[label]["summary"]["hybrid"]["by_lang"].get("all")), flush=True)
    texts_a, texts_b = results[label_a]["texts"], results[label_b]["texts"]
    report["same_chunks"] = texts_a == texts_b
    report["paired"] = paired_quality(results[label_a], results[label_b])
    queries = {}
    for label, embedder in embedders.items():
        embedder.role, embedder.task = "query", "search result"
        queries[label] = [embedder.prompted(text) for text in results[label]["queries"]]

    def fragment(spec: str, given: str | None) -> str:
        if given or not spec.startswith("ollama:"):
            return given or ""
        return ollama_model_file(args.ollama_url, spec.partition(":")[2]) or ""

    async with httpx.AsyncClient(timeout=600) as http:
        calls = {label_a: raw_backend(spec_a, args.ollama_url, args.ollama_device, http),
                 label_b: raw_backend(spec_b, args.ollama_url, args.ollama_device, http)}
        for label in calls:                              # warm-up: both models loaded before any timing
            await calls[label](texts_a[:2])
        # the processes looked up only now: Ollama may have unloaded and restarted its runner since the quality pass
        pids = {label_a: find_process(fragment(spec_a, args.a_process)),
                label_b: find_process(fragment(spec_b, args.b_process))}
        report["pids"] = pids
        idle = {label: rss_mb(pid) for label, pid in pids.items()}
        print(f"== timing: {len(texts_a)} chunks x {args.repeat} x {args.rounds} rounds, {len(queries[label_a])} queries",
              flush=True)
        samplers = {label: RssSampler(pid) for label, pid in pids.items()}
        for sampler in samplers.values():
            sampler.__enter__()
        try:
            report["timing"] = await timing(calls, pids, texts_a * args.repeat, queries, args.rounds, EMBED_BATCH)
        finally:
            for sampler in samplers.values():
                sampler.__exit__()
    report["rss_mb"] = {label: {"idle": idle[label], "peak": samplers[label].peak} for label in pids}
    report["load_end"] = load()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--a", type=ab.parse_model, required=True, help="baseline: LABEL=ollama:<model>|server:<url>")
    parser.add_argument("--b", type=ab.parse_model, required=True, help="candidate: LABEL=ollama:<model>|server:<url>")
    parser.add_argument("--a-prompts", choices=["gemma", "qwen3"], default=None)
    parser.add_argument("--b-prompts", choices=["gemma", "qwen3"], default=None)
    parser.add_argument("--a-process", help="a fragment of A's server command line (default: Ollama's model blob)")
    parser.add_argument("--b-process", help="a fragment of B's server command line (e.g. the GGUF file name)")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--ollama-device", choices=["gpu", "cpu"], default="cpu")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--repeat", type=int, default=10, help="the bench's chunks embedded this many times per round "
                        "(about 33 chunks: one pass is too short to time)")
    parser.add_argument("--out-dir", type=Path, help="write results.json and summary.md here")
    args = parser.parse_args(argv)
    report = asyncio.run(run(args))
    markdown = summary_markdown(report)
    if args.out_dir:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        (args.out_dir / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n",
                                                   encoding="utf-8")
        (args.out_dir / "summary.md").write_text(markdown, encoding="utf-8")
    print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
