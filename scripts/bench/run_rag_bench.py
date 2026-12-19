#!/usr/bin/env python3
"""
Private-document QA benchmark (bench/rag_qa/): fixture documents with known answers.

Offline by default: the static fixtures are copied to a temporary folder, the generated ones (PDF, scanned PDF,
Word, PowerPoint, Excel, email: bench/rag_qa/fixtures.py) are written next to them, everything is indexed in a
temporary database with a deterministic bag-of-words embedder (no Ollama, no GPU), then every question is searched
through the real KnowledgeIndex (hybrid retrieval + RRF, collections, heuristic decomposition) and scored:
  source_hit@k       an expected source file is among the top-k excerpts
  answer_recall@k    every expected answer string is in the top-k excerpts (the answer is retrievable)
  mrr, ndcg@k        rank quality of the expected sources
  scope_ok           collection questions: nothing comes from outside the selected collection
  ambiguity_covered  ambiguous questions: every candidate document reaches the top-k
  ingestion          files indexed / expected, by status (indexed, needs_ocr, unsupported...), indexing time
  retrieval_s        time of each search
Questions carry a language (en, it, mixed) and a kind (semantic, exact_id, table, multi_part, comparative,
temporal, ambiguous, negative...): the summary is grouped by both. A question with "gap" names the To-do item
that will make it answerable (reported apart, not in the headline numbers); "requires": "ocr" marks questions on
scanned documents (answerable only with an OCR engine).
`--compare-dense` adds the dense-only baseline (no full-text ranking), to show what the fusion adds.

Answers produced by any system (CarlEgid, Open WebUI, AnythingLLM...) over the same documents can be scored with
the same rules, offline: `--score-answers answers.jsonl` (one {"id": "q01", "answer": "...", "cited": ["work/x.txt"]}
per line; `cited` is optional, file names mentioned in the answer count too). Scores: accuracy (every `must`
string present; negatives: an explicit "not found"), citation precision / coverage against the expected sources,
grounding_pass (sentences backed by the expected documents per CarlEgid's own check, grounding.py: so faithfulness=None).

Recipe for a comparison at equal conditions (same chat model, same embedding model, same hardware):
  1. python scripts/bench/run_rag_bench.py --export-fixtures /tmp/rag_docs --export-questions /tmp/rag_questions.jsonl
  2. index /tmp/rag_docs in the other system with the same embedding model, ask the questions with the same chat
     model (temperature 0), save one {"id", "answer"} line per question
  3. python scripts/bench/run_rag_bench.py --score-answers their_answers.jsonl --out theirs.json
  4. python scripts/bench/run_rag_bench.py --embedding-model <same> --answer-model <same> --out carlegid.json

Live options (NOT run by the tests; they need Ollama and use the GPU): `--embedding-model bge-m3` indexes with a
real embedding model; `--answer-model qwen3:8b` also writes answers from the top excerpts and scores them, with
the time to the first token and to the whole answer.

    python scripts/bench/run_rag_bench.py                      # offline retrieval benchmark, JSON report on stdout
    python scripts/bench/run_rag_bench.py --compare-dense
    python scripts/bench/run_rag_bench.py --score-answers anythingllm_answers.jsonl
    python scripts/bench/run_rag_bench.py --label new --baseline before --gate    # release gate (M1)

Release gate (To-do list 3, M1): every run with --label is appended to data/bench/rag/results.jsonl with its
headline metrics, the time and peak RAM / VRAM, the models (Ollama digest) and the hardware fingerprint
(scripts/bench/bench_identity.py). --baseline LABEL compares with the latest run of that label (scripts/bench/bench_gate.py
rules: any loss of retrieval / answer quality, slower or heavier beyond the relative limits); --gate makes the exit
code 1 on a regression. Results measured on other hardware are never compared (exit code 2).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import math
import re
import shutil
import sys
import tempfile
import time
import zlib
from collections import Counter
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))
SCRIPTS_DIR = PROJECT_DIR / "scripts" / "bench"         # the bench siblings
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.append(str(SCRIPTS_DIR))
RESULTS_FILE = PROJECT_DIR / "data" / "bench" / "rag" / "results.jsonl"

BENCH_DIR = PROJECT_DIR / "bench" / "rag_qa"
TOP_K = 5
HASH_DIM = 256
NOT_FOUND = re.compile(
    r"\b(not (found|mentioned|in (the|your) documents)|no (information|mention|record)|do(es)? not (say|mention|contain)|"
    r"couldn't find|could not find|cannot find|can't find|non (ho trovato|trovo|è indicat|risulta)|nessuna informazione)\b",
    re.IGNORECASE)
CITATION_NUMBER = re.compile(r"\[(\d{1,2})\]")
THOUSANDS_SEPARATOR = re.compile(r"(?<=\d)[,.'](?=\d{3}\b)")


def _load_module(path: Path):
    """Imports a module by path (bench/ is not a package); registered in sys.modules as dataclasses need it."""
    spec = importlib.util.spec_from_file_location(f"rag_bench_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


fixtures = _load_module(BENCH_DIR / "fixtures.py")


class HashEmbedder:
    """Deterministic offline embedder: hashed bag of word stems (letters only). Not a semantic model."""

    async def embed(self, model, texts):
        vectors = []
        for text in texts:
            vector = [0.0] * HASH_DIM
            for word in re.findall(r"[a-zà-ÿ]+", text.lower()):
                if len(word) > 2:
                    vector[zlib.crc32(word[:6].encode()) % HASH_DIM] += 1.0
            vector[0] += 0.05
            vectors.append(vector)
        return vectors

    async def chat(self, *args, **kwargs):
        return {"content": "{}"}

    async def list_models(self):
        return []


def normalized(text: str) -> str:
    """Lower case, one space, thousands separators dropped ("3,450.00" -> "3450.00", "1.850" -> "1850")."""
    return " ".join(THOUSANDS_SEPARATOR.sub("", (text or "").lower()).split())


def contains(text: str, expected: str) -> bool:
    return normalized(expected) in normalized(text)


def load_questions(path: Path = BENCH_DIR / "questions.json") -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def expected_sources(item: dict) -> list[str]:
    """The files that hold the answer, including every reading of an ambiguous question."""
    sources = list(item.get("sources") or [])
    for alternative in item.get("alternatives") or []:
        sources += [s for s in alternative.get("sources") or [] if s not in sources]
    return sources


def headline(item: dict) -> bool:
    """Questions that count in the headline numbers: answerable with what is implemented and installed."""
    return not item.get("gap") and not item.get("requires")


# --------------------------------------------------------------------------- #
# Fixtures: the static documents plus the generated ones, in a folder of their own
# --------------------------------------------------------------------------- #

def prepare_documents(target: Path, source: Path = BENCH_DIR / "documents") -> tuple[Path, list]:
    """Copy of the static fixtures plus the generated ones under target/documents; (folder, generated manifest)."""
    documents = target / "documents"
    shutil.copytree(source, documents)
    return documents, fixtures.generate(documents)


def fixture_files(documents: Path) -> list[str]:
    """Every fixture file, relative to the documents folder, with "/"."""
    return sorted(path.relative_to(documents).as_posix() for path in documents.rglob("*") if path.is_file())


def export_fixtures(target: Path) -> list[str]:
    """Writes every fixture (static and generated) into target, for another system to index."""
    shutil.copytree(BENCH_DIR / "documents", target, dirs_exist_ok=True)
    fixtures.generate(target)
    return fixture_files(target)


def export_questions(path: Path, spec: dict) -> int:
    """One JSON line per question (id, question, collection, lang, kind): what the other system must answer."""
    lines = [json.dumps({key: item.get(key) for key in ("id", "question", "collection", "lang", "kind")}, ensure_ascii=False)
             for item in spec["questions"]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


# --------------------------------------------------------------------------- #
# Index and ingestion
# --------------------------------------------------------------------------- #

def ingestion_report(database, documents: Path, generated: list, seconds: float) -> dict:
    """What the indexer did with every fixture file, against what the manifest expects."""
    from engine.knowledge.loaders.documents import SUPPORTED_EXTENSIONS
    from engine.knowledge.ocr import OCR_MISSING, OCR_PENDING

    rows = {Path(row["path"]).resolve(): row for row in database.query(
        "SELECT f.path, f.ocr_status, (SELECT COUNT(*) FROM knowledge_chunks c WHERE c.file_id = f.id) AS chunks "
        "FROM knowledge_files f")}
    expected = {fixture.path: fixture.expected for fixture in generated}
    details = {}
    for relative in fixture_files(documents):
        path = (documents / relative).resolve()
        row = rows.get(path)
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            status = fixtures.STATUS_UNSUPPORTED
        elif row is None:
            status = "skipped"
        elif row["ocr_status"] in (OCR_MISSING, OCR_PENDING):
            status = fixtures.STATUS_NEEDS_OCR
        elif not row["chunks"]:
            status = "empty"
        else:
            status = fixtures.STATUS_INDEXED
        details[relative] = {"status": status, "expected": expected.get(relative, fixtures.STATUS_INDEXED),
                             "chunks": int(row["chunks"]) if row else 0}
    by_status = Counter(detail["status"] for detail in details.values())
    indexed, total = by_status.get(fixtures.STATUS_INDEXED, 0), len(details)
    return {"files": total, "indexed": indexed, "success_rate": round(indexed / max(1, total), 3),
            "by_status": dict(sorted(by_status.items())),
            "as_expected": all(detail["status"] == detail["expected"] for detail in details.values()),
            "seconds": round(seconds, 2), "files_per_second": round(total / max(seconds, 1e-6), 1), "details": details}


async def build_index(workdir: Path, documents: Path, client, embedding_model: str, spec: dict, generated: list):
    from engine.core.settings import KnowledgeSettings
    from engine.knowledge.knowledge_index import KnowledgeIndex
    from engine.storage.database import Database

    database = Database(workdir / "bench.sqlite")
    options = KnowledgeSettings(reranker="off", ocr="off", query_decomposition="auto")
    index = KnowledgeIndex(database, client, embedding_model, [], options=options)
    started = time.monotonic()
    folders = {}
    for folder in sorted(p for p in documents.iterdir() if p.is_dir()):
        source = index.add_source(str(folder), None)
        await index.index_source(source["id"])
        folders[folder.name] = source["id"]
    ingestion = ingestion_report(database, documents, generated, time.monotonic() - started)
    collections = {}
    for name, members in spec.get("collections", {}).items():
        collection = index.create_collection(name, None)
        index.set_collection_sources(collection["id"], [folders[m] for m in members if m in folders], None)
        collections[name] = collection["id"]
    return index, database, collections, ingestion


# --------------------------------------------------------------------------- #
# Retrieval scores
# --------------------------------------------------------------------------- #

async def retrieve(index, item: dict, collections: dict, top_k: int) -> tuple[list, float]:
    """(hits, seconds) of one question through the real search (decomposed when it looks complex)."""
    from engine.knowledge.retrieval import heuristic_subquestions, is_complex_question

    question = item["question"]
    subqueries = heuristic_subquestions(question) if is_complex_question(question) else []
    started = time.monotonic()
    hits = await index.search(question, None, top_k=top_k, collection_id=collections.get(item.get("collection") or ""),
                              subqueries=subqueries, rerank=False)
    return hits, time.monotonic() - started


def relative_paths(hits, documents: Path) -> list[str]:
    return [Path(hit.path).resolve().relative_to(documents.resolve()).as_posix() for hit in hits]


def ndcg(paths: list[str], sources: list[str], top_k: int) -> float:
    """Normalised discounted cumulative gain: expected sources count once, at their first excerpt."""
    seen: set[str] = set()
    dcg = 0.0
    for rank, path in enumerate(paths, 1):
        if path in sources and path not in seen:
            dcg += 1.0 / math.log2(rank + 1)
        seen.add(path)
    ideal = sum(1.0 / math.log2(rank + 1) for rank in range(1, min(len(set(sources)), top_k) + 1))
    return round(dcg / ideal, 3) if ideal else 0.0


def score_retrieval(item: dict, hits, documents: Path, collections_spec: dict, top_k: int, seconds: float = 0.0) -> dict:
    paths = relative_paths(hits, documents)
    text = "\n".join(f"{hit.header}\n{hit.text}" for hit in hits)
    row = {"id": item["id"], "kind": item["kind"], "lang": item.get("lang", "en"), "top": paths,
           "retrieval_s": round(seconds, 3)}
    for key in ("gap", "requires"):
        if item.get(key):
            row[key] = item[key]
    if item.get("negative"):
        allowed = set(collections_spec.get(item.get("collection") or "", []))
        row["scope_ok"] = all(path.split("/")[0] in allowed for path in paths) if allowed else None
        return row
    sources = expected_sources(item)
    ranks = [rank for rank, path in enumerate(paths, 1) if path in sources]
    row["source_hit"] = bool(ranks)
    row["reciprocal_rank"] = 1.0 / ranks[0] if ranks else 0.0
    row["ndcg"] = ndcg(paths, sources, top_k)
    alternatives = item.get("alternatives") or []
    if alternatives:
        row["ambiguity_covered"] = all(any(path in alternative["sources"] for path in paths) for alternative in alternatives)
        row["answer_recall"] = any(all(contains(text, expected) for expected in alternative["must"]) for alternative in alternatives)
    else:
        row["answer_recall"] = all(contains(text, expected) for expected in item.get("must") or [])
    return row


def _mean(values: list) -> float | None:
    values = [value for value in values if value is not None]
    return round(sum(values) / len(values), 3) if values else None


def _grouped(rows: list[dict], key: str, metric: str) -> dict:
    groups: dict[str, list] = {}
    for row in rows:
        groups.setdefault(row[key], []).append(row[metric])
    return {name: _mean(values) for name, values in sorted(groups.items())}


def summarize(rows: list[dict]) -> dict:
    scored = [row for row in rows if "source_hit" in row]
    counted = [row for row in scored if not row.get("gap") and not row.get("requires")]
    scopes = [row["scope_ok"] for row in rows if row.get("scope_ok") is not None]
    return {
        "questions": len(rows),
        "scored": len(counted),
        "source_hit_at_k": _mean([row["source_hit"] for row in counted]),
        "answer_recall_at_k": _mean([row["answer_recall"] for row in counted]),
        "mrr": _mean([row["reciprocal_rank"] for row in counted]),
        "ndcg_at_k": _mean([row["ndcg"] for row in counted]),
        "scope_ok": _mean(scopes),
        "ambiguity_covered": _mean([row["ambiguity_covered"] for row in counted if "ambiguity_covered" in row]),
        "by_kind": _grouped(counted, "kind", "answer_recall"),
        "by_lang": _grouped(counted, "lang", "answer_recall"),
        "retrieval_s": {"mean": _mean([row["retrieval_s"] for row in rows]), "max": max((row["retrieval_s"] for row in rows), default=0.0)},
        "gaps": {row["id"]: {"gap": row["gap"], "answer_recall": row["answer_recall"]} for row in scored if row.get("gap")},
        "requires": {row["id"]: {"requires": row["requires"], "answer_recall": row["answer_recall"]} for row in scored if row.get("requires")},
    }


# --------------------------------------------------------------------------- #
# Answer scores (any system)
# --------------------------------------------------------------------------- #

def cited_sources(answer: str, hit_paths: list[str] | None, cited: list[str] | None, files: list[str]) -> list[str]:
    """Sources the answer cites: [n] over the excerpts it saw, explicit `cited` entries, file names in the text."""
    found = set(cited or [])
    for number in CITATION_NUMBER.findall(answer):
        position = int(number) - 1
        if hit_paths and 0 <= position < len(hit_paths):
            found.add(hit_paths[position])
    lowered = answer.lower()
    for relative in files:
        if relative.lower() in lowered or Path(relative).name.lower() in lowered:
            found.add(relative)
    return sorted(found)


def citation_scores(cited: list[str], sources: list[str]) -> dict:
    """Precision (cited sources that are expected) and coverage (expected sources that are cited)."""
    if not cited:
        return {"citation_precision": None, "citation_coverage": 0.0 if sources else None}
    right = [path for path in cited if path in sources]
    return {"citation_precision": round(len(right) / len(cited), 3),
            "citation_coverage": round(len(set(right)) / len(set(sources)), 3) if sources else None}


def source_texts(documents: Path, sources: list[str]) -> list[str]:
    """The text of the expected documents (what an answer should be faithful to when its excerpts are unknown)."""
    from engine.knowledge.loaders.documents import load_document

    texts = []
    for relative in sources:
        path = documents / relative
        if path.exists():
            texts += [section.text for section in load_document(path)]
    return texts


async def grounding_pass(answer: str, excerpt_texts: list[str]) -> float | None:
    """Share of the answer's sentences CarlEgid's document check passes (None: nothing to check); not faithfulness."""
    from engine.knowledge.grounding import Excerpt, check_grounding

    excerpts = [Excerpt(number, f"document {number}", text) for number, text in enumerate(excerpt_texts, 1)]
    report = await check_grounding(answer, excerpts)
    return None if not report.checked else round(1 - len(report.unsupported) / report.checked, 3)


def answer_is_correct(item: dict, answer: str) -> bool:
    if item.get("negative"):
        return bool(NOT_FOUND.search(answer))
    alternatives = item.get("alternatives") or []
    if alternatives:
        return any(all(contains(answer, expected) for expected in alternative["must"]) for alternative in alternatives)
    return all(contains(answer, expected) for expected in item.get("must") or [])


async def score_answers(spec: dict, answers: dict[str, Any], documents: Path | None = None,
                        hits_by_id: dict[str, list] | None = None, files: list[str] | None = None) -> dict:
    """
    Scores the answers of any system: {id: "answer"} or {id: {"answer", "cited", "first_token_s", "answer_s"}}.
    With `documents` the grounding pass and the file-name citations are checked against the fixture files; with
    `hits_by_id` (CarlEgid live) against the excerpts each answer actually saw.
    """
    rows = []
    for item in spec["questions"]:
        entry = answers.get(item["id"])
        row = {"id": item["id"], "kind": item["kind"], "lang": item.get("lang", "en")}
        for key in ("gap", "requires"):
            if item.get(key):
                row[key] = item[key]
        if entry is None:
            rows.append({**row, "correct": False, "missing": True})
            continue
        entry = {"answer": entry} if isinstance(entry, str) else dict(entry)
        answer = str(entry.get("answer") or "")
        row["correct"] = answer_is_correct(item, answer)
        for key in ("first_token_s", "answer_s"):
            if entry.get(key) is not None:
                row[key] = entry[key]
        if not item.get("negative"):
            sources = expected_sources(item)
            hits = (hits_by_id or {}).get(item["id"])
            hit_paths = relative_paths(hits, documents) if hits and documents else None
            row.update(citation_scores(cited_sources(answer, hit_paths, entry.get("cited"), files or []), sources))
            if hits:
                excerpts = [f"{hit.header}\n{hit.text}" for hit in hits]
            else:
                excerpts = source_texts(documents, sources) if documents else []
            row["grounding_pass"] = await grounding_pass(answer, excerpts) if excerpts else None
        rows.append(row)
    counted = [row for row in rows if not row.get("gap") and not row.get("requires")]
    return {
        "accuracy": _mean([row["correct"] for row in counted]),
        "by_kind": _grouped(counted, "kind", "correct"),
        "by_lang": _grouped(counted, "lang", "correct"),
        "citation_precision": _mean([row.get("citation_precision") for row in counted]),
        "citation_coverage": _mean([row.get("citation_coverage") for row in counted]),
        "faithfulness": None, "grounding_pass": _mean([row.get("grounding_pass") for row in counted]),
        "first_token_s": _mean([row.get("first_token_s") for row in rows]),
        "answer_s": _mean([row.get("answer_s") for row in rows]),
        "gaps": {row["id"]: {"gap": row["gap"], "correct": row["correct"]} for row in rows if row.get("gap")},
        "requires": {row["id"]: {"requires": row["requires"], "correct": row["correct"]} for row in rows if row.get("requires")},
        "rows": rows,
    }


ANSWER_PROMPT = ("Answer the question using ONLY these excerpts of the user's documents. Cite them with [n]. If the "
                 "excerpts do not contain the answer, say that it is not found in the documents.\n\n{excerpts}\n\n"
                 "Question: {question}")


async def live_answers(client, model: str, index, spec: dict, collections: dict, top_k: int) -> tuple[dict, dict]:
    """Answers of a real model over the top excerpts, with their timings; (answers by id, hits by id)."""
    from engine.knowledge.knowledge_index import format_hit

    answers, hits_by_id = {}, {}
    for item in spec["questions"]:
        hits, _ = await retrieve(index, item, collections, top_k)
        hits_by_id[item["id"]] = hits
        excerpts = "\n\n".join(format_hit(number, hit) for number, hit in enumerate(hits, 1))
        messages = [{"role": "user", "content": ANSWER_PROMPT.format(excerpts=excerpts, question=item["question"])}]
        started = time.monotonic()
        first_token = None
        pieces = []
        if hasattr(client, "chat_stream"):
            async for chunk in client.chat_stream(model, messages, think=False, options={"temperature": 0}):
                piece = (chunk.get("message") or {}).get("content") or ""
                if piece and first_token is None:
                    first_token = time.monotonic() - started
                pieces.append(piece)
        else:
            reply = await client.chat(model, messages, think=False, options={"temperature": 0})
            pieces.append(reply.get("content") or "")
        answers[item["id"]] = {"answer": "".join(pieces), "answer_s": round(time.monotonic() - started, 2),
                               "first_token_s": round(first_token, 2) if first_token is not None else None}
    return answers, hits_by_id


# --------------------------------------------------------------------------- #
# The benchmark
# --------------------------------------------------------------------------- #

async def run_bench(top_k: int = TOP_K, compare_dense: bool = False, embedding_model: str | None = None,
                    answer_model: str | None = None) -> dict:
    spec = load_questions()
    if embedding_model or answer_model:
        from engine.core.settings import get_settings
        from engine.llm.backends.ollama_client import OllamaClient
        settings = get_settings()
        client = OllamaClient(settings.ollama.base_url, settings.ollama.request_timeout_s, settings.ollama.keep_alive)
    else:
        client = HashEmbedder()
    model = embedding_model or "hash-embedder"
    embedder = client if embedding_model else HashEmbedder()
    with tempfile.TemporaryDirectory(prefix="carlegid-rag-bench-") as tmp:
        workdir = Path(tmp)
        documents, generated = prepare_documents(workdir)
        index, database, collections, ingestion = await build_index(workdir, documents, embedder, model, spec, generated)

        async def scored_rows() -> list[dict]:
            rows = []
            for item in spec["questions"]:
                hits, seconds = await retrieve(index, item, collections, top_k)
                rows.append(score_retrieval(item, hits, documents, spec["collections"], top_k, seconds))
            return rows

        rows = await scored_rows()
        report = {"embedder": model, "top_k": top_k, "ingestion": ingestion, "hybrid": summarize(rows), "rows": rows}
        if compare_dense:
            index._fts_ranked = lambda *args, **kwargs: []           # dense only: no full-text / exact-term rankings
            report["dense_only"] = summarize(await scored_rows())
            del index._fts_ranked
        if answer_model:
            answers, hits_by_id = await live_answers(client, answer_model, index, spec, collections, top_k)
            report["answers"] = await score_answers(spec, answers, documents, hits_by_id, fixture_files(documents))
        database.close()
    return report


def read_answers(path: Path) -> dict[str, dict]:
    """JSONL of {id, answer, cited?} lines from another system."""
    answers = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            entry = json.loads(line)
            answers[str(entry["id"])] = {"answer": str(entry.get("answer") or ""), "cited": entry.get("cited")}
    return answers


async def score_answer_file(path: Path) -> dict:
    """Scores the answers of another system against the fixtures (and the grounding pass on the expected documents)."""
    with tempfile.TemporaryDirectory(prefix="carlegid-rag-score-") as tmp:
        documents, _ = prepare_documents(Path(tmp))
        return await score_answers(load_questions(), read_answers(path), documents, None, fixture_files(documents))


# --------------------------------------------------------------------------- #
# Release gate (M1): recorded runs, comparison with a baseline
# --------------------------------------------------------------------------- #

# Gate metrics: {name: quality | time | resource} (scripts/bench/bench_gate.py)
GATE_KINDS = {
    "source_hit_at_k": "quality", "answer_recall_at_k": "quality", "mrr": "quality", "ndcg_at_k": "quality",
    "scope_ok": "quality", "ambiguity_covered": "quality", "ingestion_success_rate": "quality",
    "answer_accuracy": "quality", "citation_precision": "quality", "grounding_pass": "quality",
    "total_s": "time", "ingestion_s": "time", "retrieval_mean_s": "time", "answer_s": "time", "first_token_s": "time",
    "peak_ram_mb": "resource", "peak_vram_mb": "resource",
}


def gate_metrics(report: dict, seconds: float | None = None, peaks: tuple | None = None) -> dict:
    """The headline numbers of a report, flat (None when the run did not measure them)."""
    hybrid, ingestion, answers = report.get("hybrid") or {}, report.get("ingestion") or {}, report.get("answers") or {}
    metrics = {key: hybrid.get(key) for key in ("source_hit_at_k", "answer_recall_at_k", "mrr", "ndcg_at_k", "scope_ok",
                                                  "ambiguity_covered")}
    metrics.update(ingestion_success_rate=ingestion.get("success_rate"), ingestion_s=ingestion.get("seconds"),
                   retrieval_mean_s=(hybrid.get("retrieval_s") or {}).get("mean"),
                   answer_accuracy=answers.get("accuracy"), citation_precision=answers.get("citation_precision"),
                   grounding_pass=answers.get("grounding_pass"), answer_s=answers.get("answer_s"),
                   first_token_s=answers.get("first_token_s"),
                   total_s=round(seconds, 2) if seconds is not None else None)
    metrics["peak_ram_mb"], metrics["peak_vram_mb"] = peaks or (None, None)
    return {key: value for key, value in metrics.items() if value is not None}


def run_record(report: dict, label: str, seconds: float, peaks: tuple, embedding_model: str | None,
               answer_model: str | None) -> dict:
    """One line of data/bench/rag/results.jsonl: what was measured, with what, on which machine."""
    from bench_identity import hardware_fingerprint, model_digests
    from run_coding_bench import harness_version

    from engine.core.settings import get_settings

    live = [name for name in (embedding_model, answer_model) if name]
    digests = model_digests(get_settings().ollama.base_url, live) if live else {}
    return {"run": time.strftime("%Y%m%d_%H%M%S"), "label": label, "top_k": report.get("top_k"),
            "embedder": report.get("embedder"), "answer_model": answer_model, "models": digests,
            "hardware": hardware_fingerprint(), "harness": harness_version().get("hash"),
            "metrics": gate_metrics(report, seconds, peaks)}


def load_records(path: Path = RESULTS_FILE) -> list[dict]:
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    records = []
    for line in lines:
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records


def compare_with_baseline(records: list[dict], baseline_label: str, current: dict, limits=None) -> tuple[int, str]:
    """(exit code, report): 0 no regression, 1 regression, 2 not comparable (no baseline, other hardware or setup)."""
    from bench_gate import compare_metrics, format_rows, gate_code
    from bench_identity import fingerprint_problem

    previous = [r for r in records if r.get("label") == baseline_label and r.get("run") != current.get("run")]
    if not previous:
        return 2, f"No RAG run with label '{baseline_label}' in {RESULTS_FILE}"
    baseline = previous[-1]
    problem = fingerprint_problem(baseline.get("hardware"), current.get("hardware"))
    if problem:
        return 2, f"Comparison refused: {problem}"
    for key in ("embedder", "answer_model", "top_k"):
        if baseline.get(key) != current.get(key):
            return 2, f"Comparison refused: {key} differs ({baseline.get(key)} vs {current.get(key)})"
    changed = [name for name, digest in (current.get("models") or {}).items()
               if digest and (baseline.get("models") or {}).get(name) not in (None, digest)]
    rows = compare_metrics(baseline.get("metrics") or {}, current.get("metrics") or {}, GATE_KINDS, limits)
    text = format_rows(rows, f"RAG bench: {current.get('label') or '-'} ({current['run']}) vs {baseline_label} ({baseline['run']})")
    if changed:
        text += f"\nNOTE: model changed since the baseline (other digest): {', '.join(changed)}"
    return gate_code(rows), text


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--top-k", type=int, default=TOP_K)
    parser.add_argument("--compare-dense", action="store_true", help="also run the dense-only baseline")
    parser.add_argument("--score-answers", type=Path, help="JSONL of {id, answer, cited?} from any system: score them only")
    parser.add_argument("--export-fixtures", type=Path, help="write every fixture document into this folder and exit")
    parser.add_argument("--export-questions", type=Path, help="write the questions as JSONL into this file and exit")
    parser.add_argument("--embedding-model", help="LIVE: index with this Ollama embedding model")
    parser.add_argument("--answer-model", help="LIVE: write answers with this Ollama model and score them")
    parser.add_argument("--out", type=Path, help="write the JSON report here")
    parser.add_argument("--label", help="record this run in data/bench/rag/results.jsonl under this label")
    parser.add_argument("--baseline", metavar="LABEL", help="compare with the latest recorded run of this label")
    parser.add_argument("--gate", action="store_true", help="with --baseline: exit code 1 on a regression")
    parser.add_argument("--results", type=Path, default=RESULTS_FILE, help="file of the recorded runs")
    args = parser.parse_args()
    if args.export_fixtures or args.export_questions:
        if args.export_fixtures:
            print(f"{len(export_fixtures(args.export_fixtures))} fixture files in {args.export_fixtures}")
        if args.export_questions:
            print(f"{export_questions(args.export_questions, load_questions())} questions in {args.export_questions}")
        return 0
    if args.score_answers:
        report = asyncio.run(score_answer_file(args.score_answers))
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    from run_coding_bench import ResourceSampler

    sampler = ResourceSampler().start()
    started = time.monotonic()
    try:
        report = asyncio.run(run_bench(top_k=args.top_k, compare_dense=args.compare_dense,
                                       embedding_model=args.embedding_model, answer_model=args.answer_model))
    finally:
        seconds, peaks = time.monotonic() - started, sampler.stop()
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    if not (args.label or args.baseline):
        print(text)
        return 0
    record = run_record(report, args.label or "", seconds, peaks, args.embedding_model, args.answer_model)
    if args.label:
        args.results.parent.mkdir(parents=True, exist_ok=True)
        with args.results.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(json.dumps(record["metrics"], indent=2))
    if not args.baseline:
        return 0
    code, comparison = compare_with_baseline(load_records(args.results), args.baseline, record)
    print("\n" + comparison, file=sys.stderr if code == 2 else sys.stdout)
    return code if (args.gate or code == 2) else 0


if __name__ == "__main__":
    raise SystemExit(main())
