"""
A/B of two embedding models on CarlEgid's own retrieval paths (the EmbeddingGemma 2 evaluation of 2026-10-18).

Both models see the SAME texts through the same CarlEgid code (engine/coding/repo_index/semantic.py, the knowledge
index of scripts/bench/run_rag_bench.py, the memory / skill text of engine/memory, the tool selector, the Agent Gate's
similarity scores); only the vectors differ. The tasks (scripts/dev/embedding_ab_tasks.py):
  code       semantic code search over a copy of engine/ folders, fixed queries with known target files
             (bench/embeddings/code_queries.json): hit@1/5/10, MRR, nDCG@10 by file
  owner      Italian queries over a COPY of the owner's memories and skills (read with sqlite mode=ro, never written;
             queries and labels in a JSON file under data/, only ids and scores in the results): recall@k, nDCG@10
  documents  the private-document benchmark bench/rag_qa (hybrid and dense only), by language
  routing    the Agent Gate's similarity offers on the routing corpus (scripts/dev/similarity_calibration.py rules)
             and the top-1 agent of every positive request
  tools      the tool selector's semantic stage on bench/embeddings/tool_queries.json: target in the extras
Every model call goes through `Embedder` (CarlEgid's client interface, `await embed(model, texts)`): it applies
the task prompts of a prompted model (EmbeddingGemma 2 model card: queries "task: <task> | query: <text>",
documents "title: none | text: <text>"), truncates to a Matryoshka dimension (renormalised), counts NaN / inf /
zero vectors and times the calls. A model with several dimensions is embedded ONCE: the shorter variants reuse
its vectors (same cache), so 768 vs 256 differ only by the truncation.

Backends: `ollama:<model>` (CarlEgid's OllamaClient, /api/embed) or `server:<url>` (an OpenAI-compatible
/v1/embeddings server such as llama.cpp's llama-server --embeddings, for models Ollama cannot load).

    python scripts/dev/embedding_ab.py --label gemma2-vs-bge \
        --a bge-m3=ollama:bge-m3 --b embeddinggemma-2=server:http://127.0.0.1:18431 --b-prompts gemma \
        --b-dims 768,256 --owner-db /tmp/copy.sqlite3 --owner-queries data/bench/embeddings/owner_queries.json

Results: data/bench/embeddings/<label>/results.json (per query: ids, ranks and scores; summaries; paired
comparisons with bootstrap 95% intervals and wins / losses), written only when --label is given.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_ROOT = ROOT / "data" / "bench" / "embeddings"
BATCH = 16
BOOTSTRAP = 2000
GEMMA_QUERY = "task: {task} | query: {text}"
GEMMA_DOCUMENT = "title: none | text: {text}"
# Qwen3-Embedding (model card, huggingface.co/Qwen/Qwen3-Embedding-0.6B): an English one-sentence instruction on the
# QUERY side only ("Instruct: {task}\nQuery:{query}"); documents are embedded as they are
QWEN3_QUERY = "Instruct: {instruction}\nQuery:{text}"
QWEN3_INSTRUCTIONS = {"search result": "Given a web search query, retrieve relevant passages that answer the query",
                      "code retrieval": "Given a question about a code base, retrieve the code that answers it"}

Backend = Callable[[list[str]], Awaitable[list[list[float]]]]


# --------------------------------------------------------------------------- #
# Embedders
# --------------------------------------------------------------------------- #

@dataclass
class Health:
    """Numerical safety of every distinct vector a model returned."""
    vectors: int = 0
    nan: int = 0
    inf: int = 0
    zero: int = 0
    dims: set = field(default_factory=set)
    min_norm: float = math.inf
    max_norm: float = 0.0

    def check(self, vector: list[float]) -> None:
        self.vectors += 1
        self.dims.add(len(vector))
        if any(math.isnan(x) for x in vector):
            self.nan += 1
            return
        if any(math.isinf(x) for x in vector):
            self.inf += 1
            return
        norm = math.sqrt(sum(x * x for x in vector))
        self.zero += norm == 0.0
        self.min_norm, self.max_norm = min(self.min_norm, norm), max(self.max_norm, norm)

    def as_dict(self) -> dict:
        return {"vectors": self.vectors, "nan": self.nan, "inf": self.inf, "zero": self.zero,
                "dims": sorted(self.dims), "min_norm": None if self.min_norm == math.inf else round(self.min_norm, 6),
                "max_norm": round(self.max_norm, 6), "safe": self.vectors > 0 and not (self.nan or self.inf or self.zero)}


class Embedder:
    """
    One model as CarlEgid's code sees it (`await embed(model, texts)`). `role` (document | query) and `task` are set
    by the task before each phase; `prompts` = "gemma" applies the EmbeddingGemma 2 prefixes, "qwen3" the
    Qwen3-Embedding query instruction (documents unchanged), None sends the text as it is. `dim` truncates (Matryoshka) and renormalises. `shared` reuses the cache, health and timings of
    another Embedder of the same model (the 256-d variant of a 768-d one).
    """

    def __init__(self, label: str, backend: Backend, prompts: str | None = None, dim: int | None = None,
                 shared: "Embedder | None" = None):
        self.label, self.backend, self.prompts, self.dim = label, backend, prompts, dim
        self.role, self.task = "document", "search result"
        self.cache: dict[str, list[float]] = shared.cache if shared else {}
        self.health: Health = shared.health if shared else Health()
        self.calls: list[tuple[int, float]] = shared.calls if shared else []      # (texts, seconds) of model calls

    def prompted(self, text: str) -> str:
        if self.prompts == "qwen3":
            if self.role != "query" or text.startswith("Instruct: "):          # documents: as they are
                return text
            return QWEN3_QUERY.format(instruction=QWEN3_INSTRUCTIONS[self.task], text=text)
        if self.prompts != "gemma" or text.startswith(("task: ", "title: ")):   # already prompted by CarlEgid's code
            return text
        if self.role == "query":
            return GEMMA_QUERY.format(task=self.task, text=text)
        return GEMMA_DOCUMENT.format(text=text)

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        prompted = [self.prompted(text) for text in texts]
        missing = [text for text in dict.fromkeys(prompted) if text not in self.cache]
        for start in range(0, len(missing), BATCH):
            batch = missing[start:start + BATCH]
            started = time.perf_counter()
            vectors = await self.backend(batch)
            self.calls.append((len(batch), time.perf_counter() - started))
            if len(vectors) != len(batch):
                raise RuntimeError(f"{self.label}: {len(vectors)} vectors for {len(batch)} texts")
            for text, vector in zip(batch, vectors):
                self.health.check(vector)
                self.cache[text] = [float(x) for x in vector]
        return [truncated(self.cache[text], self.dim) for text in prompted]

    async def chat(self, *args, **kwargs):                  # the knowledge index may ask a model: never here
        return {"content": "{}"}

    async def list_models(self):
        return []

    def timing(self) -> dict:
        singles = sorted(seconds for count, seconds in self.calls if count == 1)
        texts = sum(count for count, _ in self.calls)
        return {"calls": len(self.calls), "texts": texts,
                "texts_per_s": round(texts / max(sum(s for _, s in self.calls), 1e-9), 1),
                "query_ms": {"n": len(singles), "p50": percentile_ms(singles, 0.5), "p95": percentile_ms(singles, 0.95)}}


def truncated(vector: list[float], dim: int | None) -> list[float]:
    if not dim or dim >= len(vector):
        return vector
    head = vector[:dim]
    norm = math.sqrt(sum(x * x for x in head))
    return [x / norm for x in head] if norm > 0 else head


def percentile_ms(sorted_seconds: list[float], q: float) -> float | None:
    if not sorted_seconds:
        return None
    return round(sorted_seconds[min(len(sorted_seconds) - 1, int(q * len(sorted_seconds)))] * 1000, 1)


def ollama_backend(model: str, url: str, device: str = "gpu") -> Backend:
    """CarlEgid's own client (engine/llm/backends/ollama_client.py): the call the engine makes ("cpu": num_gpu 0)."""
    from engine.llm.backends.ollama_client import OllamaClient
    client = OllamaClient(url)
    client.embedding_device = device

    async def call(texts: list[str]) -> list[list[float]]:
        return await client.embed(model, texts)            # Embedder sends each text once: its cache never answers
    return call


def server_backend(url: str, timeout_s: float = 300) -> Backend:
    """An OpenAI-compatible /v1/embeddings server (llama-server --embeddings)."""
    import httpx

    async def call(texts: list[str]) -> list[list[float]]:
        async with httpx.AsyncClient(timeout=timeout_s) as http:
            response = await http.post(f"{url.rstrip('/')}/v1/embeddings", json={"input": texts})
            response.raise_for_status()
            rows = sorted(response.json()["data"], key=lambda row: row["index"])
        return [row["embedding"] for row in rows]
    return call


def backend_from(spec: str, ollama_url: str, device: str = "gpu") -> Backend:
    kind, _, value = spec.partition(":")
    if kind == "ollama":
        return ollama_backend(value, ollama_url, device)
    if kind == "server":
        return server_backend(value)
    raise ValueError(f"backend {spec!r}: use ollama:<model> or server:<url>")


# --------------------------------------------------------------------------- #
# Ranking metrics and paired statistics
# --------------------------------------------------------------------------- #

def rank_metrics(ranked: list[str], targets: list[str], ks: tuple[int, ...] = (1, 5, 10)) -> dict:
    """First-target rank, hit@k, recall@k, reciprocal rank and binary nDCG@10 of a ranked list of keys."""
    wanted = set(targets)
    ranks = [position for position, key in enumerate(ranked, 1) if key in wanted]
    row: dict[str, Any] = {"rank": ranks[0] if ranks else None, "rr": 1.0 / ranks[0] if ranks else 0.0}
    for k in ks:
        row[f"hit@{k}"] = float(bool(ranks) and ranks[0] <= k)
        row[f"recall@{k}"] = round(len([r for r in ranks if r <= k]) / len(wanted), 4) if wanted else 0.0
    dcg = sum(1.0 / math.log2(r + 1) for r in ranks if r <= 10)
    ideal = sum(1.0 / math.log2(r + 1) for r in range(1, min(len(wanted), 10) + 1))
    row["ndcg@10"] = round(dcg / ideal, 4) if ideal else 0.0
    return row


def mean(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 4) if values else None


def summarize_rows(rows: list[dict], metrics: tuple[str, ...]) -> dict:
    return {metric: mean([row[metric] for row in rows if metric in row]) for metric in metrics}


def paired(a: list[float], b: list[float], seed: int = 7) -> dict:
    """B minus A on the same queries: mean difference, bootstrap 95% interval, wins / losses / ties, sign test."""
    if len(a) != len(b):
        raise ValueError("paired comparison needs the same queries on both sides")
    diffs = [y - x for x, y in zip(a, b)]
    n = len(diffs)
    if not n:
        return {"n": 0}
    rng = random.Random(seed)
    boots = sorted(sum(rng.choice(diffs) for _ in range(n)) / n for _ in range(BOOTSTRAP))
    wins, losses = sum(d > 1e-12 for d in diffs), sum(d < -1e-12 for d in diffs)
    return {"n": n, "a": round(sum(a) / n, 4), "b": round(sum(b) / n, 4), "diff": round(sum(diffs) / n, 4),
            "ci95": [round(boots[int(0.025 * BOOTSTRAP)], 4), round(boots[int(0.975 * BOOTSTRAP) - 1], 4)],
            "b_wins": wins, "b_losses": losses, "ties": n - wins - losses, "sign_p": sign_test(wins, losses)}


def sign_test(wins: int, losses: int) -> float:
    """Two-sided exact sign test p-value (ties dropped)."""
    n = wins + losses
    if not n:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(0, min(wins, losses) + 1)) / 2 ** n
    return round(min(1.0, 2 * tail), 4)


def compare(result_a: dict, result_b: dict, metrics: tuple[tuple[str, str], ...]) -> dict:
    """Paired comparison per (task, metric) on the same queries (rows matched by id)."""
    out = {}
    for task, metric in metrics:
        rows_a = {row["id"]: row for row in result_a.get(task, {}).get("rows", [])}
        rows_b = {row["id"]: row for row in result_b.get(task, {}).get("rows", [])}
        ids = [key for key in rows_a if key in rows_b and metric in rows_a[key] and metric in rows_b[key]]
        if ids:
            out[f"{task}:{metric}"] = {**paired([float(rows_a[i][metric]) for i in ids],
                                                     [float(rows_b[i][metric]) for i in ids])}
    return out


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #

PRIMARY = (("code", "rr"), ("code", "ndcg@10"), ("memories", "ndcg@10"), ("memories", "recall@5"),
           ("skills", "ndcg@10"), ("documents", "ndcg"), ("documents", "hybrid_ndcg"), ("routing", "top1"),
           ("tools", "rr"), ("tools", "offered_end_to_end"))


def parse_model(value: str) -> tuple[str, str]:
    label, _, spec = value.partition("=")
    if not spec:
        raise argparse.ArgumentTypeError("use LABEL=ollama:<model> or LABEL=server:<url>")
    return label, spec


def embedders(args) -> list[Embedder]:
    """A, then B at each of its dimensions (the shorter ones share the first one's vectors)."""
    label_a, spec_a = args.a
    label_b, spec_b = args.b
    device = getattr(args, "ollama_device", "gpu")
    out = [Embedder(label_a, backend_from(spec_a, args.ollama_url, device), args.a_prompts)]
    dims = [int(d) for d in (args.b_dims or "").split(",") if d.strip()] or [None]
    first = None
    for dim in dims:
        label = f"{label_b}-{dim}" if dim else label_b
        current = Embedder(label, backend_from(spec_b, args.ollama_url, device), args.b_prompts, dim, shared=first)
        first = first or current
        out.append(current)
    return out


async def run(args) -> dict:
    from scripts.dev import embedding_ab_tasks as tasks
    selected = [t.strip() for t in args.tasks.split(",") if t.strip()]
    report: dict[str, Any] = {"date": time.strftime("%Y-%m-%d %H:%M"), "tasks": selected, "models": {}}
    for embedder in embedders(args):
        print(f"== {embedder.label}", flush=True)
        report["models"][embedder.label] = await tasks.run_all(embedder, selected, args)
    labels = list(report["models"])
    report["comparisons"] = {label: compare(report["models"][labels[0]], report["models"][label], PRIMARY)
                             for label in labels[1:]}
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--label", help="write data/bench/embeddings/<label>/results.json")
    parser.add_argument("--a", type=parse_model, required=True, help="baseline: LABEL=ollama:<model>|server:<url>")
    parser.add_argument("--b", type=parse_model, required=True, help="candidate: LABEL=ollama:<model>|server:<url>")
    parser.add_argument("--a-prompts", choices=["gemma", "qwen3"], default=None)
    parser.add_argument("--b-prompts", choices=["gemma", "qwen3"], default=None)
    parser.add_argument("--b-dims", default="", help="Matryoshka dimensions of B, e.g. 768,256")
    parser.add_argument("--tasks", default="code,owner,documents,routing,tools")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--ollama-device", choices=["gpu", "cpu"], default="gpu",
                        help="cpu = Ollama embeds with num_gpu 0 (never takes the VRAM of a loaded chat model)")
    parser.add_argument("--owner-db", type=Path, help="a COPY of the owner's database (opened read-only)")
    parser.add_argument("--owner-queries", type=Path, help="labelled owner queries (JSON, kept under data/)")
    parser.add_argument("--out-root", type=Path, default=OUT_ROOT)
    parser.add_argument("--code-source", type=Path, help="tree the code corpus is copied from (default: this checkout; "
                        "pass an exported commit, e.g. `git archive`, so both models see the same files)")
    args = parser.parse_args(argv)
    report = asyncio.run(run(args))
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.label:
        target = args.out_root / args.label
        target.mkdir(parents=True, exist_ok=True)
        (target / "results.json").write_text(text + "\n", encoding="utf-8")
        print("written:", target / "results.json")
    print(json.dumps({label: {task: value.get("summary") for task, value in result.items() if isinstance(value, dict)}
                      for label, result in report["models"].items()}, indent=1))
    print(json.dumps(report["comparisons"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
