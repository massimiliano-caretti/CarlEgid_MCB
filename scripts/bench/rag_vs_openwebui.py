"""
PC-1.2 (docs/documenti_di_piano/PLAN_PREFERRED_CHOICE.md), plan eval/plans/l7-documents-v2.yaml: the private-document questions of
bench/rag_qa, CarlEgid against Open WebUI on the same answer and embedding models, with the plan's sequential
stopping rule.

  1. the judge (scripts/bench/rag_judge.py) is calibrated on bench/rag_qa/judge.json; below the plan's kappa it is
     not used and the string rule (`must`, run_rag_bench.answer_is_correct) decides correctness
  2. both systems index the same fixtures: CarlEgid's real KnowledgeIndex (run_rag_bench.build_index), Open WebUI's
     knowledge bases, one per collection (scripts/bench/openwebui_answers.py)
  3. the questions are asked in the plan's order, in blocks that end at the plan's looks; after each block the
     answers of both systems are judged (blind, one shuffled order) and the three comparisons are analysed on every
     question so far: correctness (McNemar), citation precision and citation recall (paired bootstrap)
  4. the run stops when every comparison's interval excludes 0, or at the last look; the result is recorded in the
     ledger (eval/results/l7-documents-v2/<run>.json, data/results/... with every answer)

    OPENWEBUI_API_KEY=... python scripts/bench/rag_vs_openwebui.py --run RUN --owui http://127.0.0.1:8798 \\
        --lock GPU_LOCK

The GPU lock is held for the whole run; before each block it waits while a chat is in progress on CarlEgid (a GET).
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import os
import ssl
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import httpx
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import openwebui_answers as owui  # noqa: E402
import rag_judge  # noqa: E402
import run_rag_bench as rag  # noqa: E402
from engine.maintenance.evaluation import ledger, plans, stats  # noqa: E402

PLAN_ID = "l7-documents-v2"
ARMS = ("carlegid", "openwebui")
COMPARISONS = ("correct", "citation_precision", "citation_recall")
LIVE = ("https://127.0.0.1:8780", "http://127.0.0.1:8780")


# --------------------------------------------------------------------------- #
# Shared GPU and models
# --------------------------------------------------------------------------- #

def chats_active() -> int:
    """Chats in progress on the live CarlEgid (a GET; 0 when it does not answer)."""
    context = ssl._create_unverified_context()
    for base in LIVE:
        try:
            with urllib.request.urlopen(base + "/api/chat-active/all", timeout=10, context=context) as response:
                return len(json.loads(response.read().decode()).get("conversation_ids") or [])
        except Exception:
            continue
    return 0


def wait_for_quiet(log, limit_s: int = 3600) -> None:
    waited = 0
    while chats_active() and waited < limit_s:
        if waited % 300 == 0:
            log("a chat is in progress on CarlEgid: waiting")
        time.sleep(15)
        waited += 15


def ollama_digests(base: str = rag_judge.OLLAMA) -> dict[str, str]:
    with urllib.request.urlopen(f"{base}/api/tags", timeout=20) as response:
        models = json.loads(response.read().decode()).get("models") or []
    return {item["name"]: str(item.get("digest") or "")[:12] for item in models}


# --------------------------------------------------------------------------- #
# Rows and analysis
# --------------------------------------------------------------------------- #

def scored_row(item: dict, arm: str, answer: str, cited: list[str], seconds: float, documents: Path) -> dict:
    row = {"id": item["id"], "arm": arm, "kind": item["kind"], "answer": answer, "cited": cited,
           "answer_s": round(seconds, 2), "correct_must": rag.answer_is_correct(item, answer),
           "negative": bool(item.get("negative"))}
    if not item.get("negative"):
        scores = rag.citation_scores(cited, rag.expected_sources(item))
        row.update(citation_precision=scores["citation_precision"], citation_recall=scores["citation_coverage"])
    return row


def correctness(row: dict, judge_used: bool) -> bool:
    if judge_used and row.get("verdict") is not None:
        return bool(row["verdict"])
    return bool(row["correct_must"])


def compare(rows: dict[str, dict[str, dict]], done: list[str], confidence: float, judge_used: bool) -> dict:
    """The three comparisons (carlegid - openwebui) on the questions done; rows[arm][id]."""
    found = {}
    a = [correctness(rows["carlegid"][qid], judge_used) for qid in done]
    b = [correctness(rows["openwebui"][qid], judge_used) for qid in done]
    test = stats.mcnemar(a, b, confidence=confidence)
    found["correct"] = {"n": len(done), "carlegid": round(test["rate_a"], 4), "openwebui": round(test["rate_b"], 4),
                        "difference": round(test["difference"], 4),
                        "ci_difference": [round(x, 4) for x in test["ci_difference"]],
                        "only_carlegid": test["only_a"], "only_openwebui": test["only_b"],
                        "p_value": round(test["p_value"], 5), "by": "judge" if judge_used else "must"}
    for metric in ("citation_precision", "citation_recall"):
        pairs = [(rows["carlegid"][qid].get(metric), rows["openwebui"][qid].get(metric)) for qid in done]
        pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
        if len(pairs) < 2:
            found[metric] = {"n": len(pairs), "error": "too few pairs"}
            continue
        test = stats.paired_bootstrap([x for x, _ in pairs], [y for _, y in pairs], statistic="mean",
                                      confidence=confidence)
        found[metric] = {"n": len(pairs), "carlegid": round(float(np.mean([x for x, _ in pairs])), 4),
                         "openwebui": round(float(np.mean([y for _, y in pairs])), 4),
                         "difference": round(test["estimate"], 4), "ci_difference": [round(x, 4) for x in test["ci"]]}
    for item in found.values():
        item["confidence"] = round(confidence, 4)
        item["stopped"] = bool(item.get("ci_difference")) and plans.excludes_zero(item["ci_difference"])
    return found


def descriptive(rows: dict[str, dict[str, dict]], done: list[str]) -> dict:
    """
    Per arm: string-rule accuracy, mean seconds, grounding pass (CarlEgid's own document check: not faithfulness, which
    is not measured), answers citing nothing (secondary numbers).
    """
    found = {}
    for arm in ARMS:
        chosen = [rows[arm][qid] for qid in done]
        answerable = [row for row in chosen if not row["negative"]]
        grounded = [row["grounding_pass"] for row in answerable if row.get("grounding_pass") is not None]
        found[arm] = {"accuracy_must": round(sum(row["correct_must"] for row in chosen) / len(chosen), 4),
                      "answer_s_mean": round(float(np.mean([row["answer_s"] for row in chosen])), 2),
                      "faithfulness": None, "grounding_pass": round(float(np.mean(grounded)), 4) if grounded else None,
                      "answers_citing_nothing": sum(1 for row in answerable if not row["cited"])}
    return found


def thresholds_met(plan: dict, comparison: dict) -> dict:
    limits = plan["thresholds"]
    correct = comparison["correct"]
    met = {"min_correct_gain_ci_low": correct["ci_difference"][0] >= limits["min_correct_gain_ci_low"]}
    for metric in ("citation_precision", "citation_recall"):
        item = comparison[metric]
        met[f"min_{metric}_gain"] = "difference" in item and item["difference"] >= limits[f"min_{metric}_gain"]
    return met


# --------------------------------------------------------------------------- #
# The two systems
# --------------------------------------------------------------------------- #

def owui_bases(client: owui.OpenWebUI, documents: Path, spec: dict, log) -> tuple[dict[str, str], dict]:
    """One Open WebUI knowledge base per collection of the question set; {collection: id}, ingestion report."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bases, report = {}, {"indexed": 0, "failed": [], "seconds": 0.0}
    started = time.monotonic()
    for name, folders in spec["collections"].items():
        bases[name] = client.collection(f"pc12-{name}-{stamp}")
        for folder in folders:
            for path in sorted(item for item in (documents / folder).rglob("*") if item.is_file()):
                try:
                    client.add(bases[name], client.upload(path))
                    report["indexed"] += 1
                except Exception as exc:                     # a file Open WebUI cannot read counts as failed
                    report["failed"].append(f"{folder}/{path.name}: {str(exc)[:120]}")
                    log(f"Open WebUI could not index {folder}/{path.name}")
    report["seconds"] = round(time.monotonic() - started, 1)
    return bases, report


async def carlegid_block(client, plan: dict, index, items: list[dict], collections: dict, documents: Path,
                         files: list[str]) -> list[dict]:
    answers, hits = await rag.live_answers(client, plan["frozen"]["answer_model"], index, {"questions": items},
                                           collections, rag.TOP_K)
    rows = []
    for item in items:
        entry = answers[item["id"]]
        hit_paths = rag.relative_paths(hits[item["id"]], documents) if hits.get(item["id"]) else None
        cited = rag.cited_sources(entry["answer"], hit_paths, None, files)
        rows.append(scored_row(item, "carlegid", entry["answer"], cited, entry["answer_s"], documents))
    return rows


def openwebui_block(client: owui.OpenWebUI, plan: dict, bases: dict, items: list[dict], documents: Path,
                    files: list[str]) -> list[dict]:
    rows = []
    for item in items:
        chosen = [bases[item["collection"]]] if item.get("collection") in bases else list(bases.values())
        started = time.monotonic()
        answer, sources = client.ask_full(plan["frozen"]["answer_model"], item["question"], chosen,
                                          plan["frozen"]["openwebui_params"])
        seconds = time.monotonic() - started
        cited = rag.cited_sources(answer, None, owui.cited_files(answer, sources, files), files)
        row = scored_row(item, "openwebui", answer, cited, seconds, documents)
        row["sources"] = sorted({str(meta.get("name") or meta.get("source")) for source in sources
                                 for meta in source.get("metadata") or []})
        rows.append(row)
    return rows


async def add_grounding_pass(rows: list[dict], items: dict, documents: Path) -> None:
    """Share of each answer's sentences the document check passes on the EXPECTED documents (same rule, both arms)."""
    for row in rows:
        if not row["negative"]:
            texts = rag.source_texts(documents, rag.expected_sources(items[row["id"]]))
            row["grounding_pass"] = await rag.grounding_pass(row["answer"], texts) if texts else None


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

async def run(args, plan: dict, log) -> int:                 # pragma: no cover - needs Ollama and Open WebUI
    from engine.core.settings import get_settings
    from engine.llm.backends.ollama_client import OllamaClient

    frozen = plan["frozen"]
    digests = ollama_digests()
    for name in ("answer_model", "embedding_model", "judge_model"):
        model = frozen[name] if ":" in frozen[name] else f"{frozen[name]}:latest"
        if digests.get(model) != frozen["digests"][name]:
            log(f"REFUSED: {model} has digest {digests.get(model)}, the plan froze {frozen['digests'][name]}")
            return 2
    spec = rag.load_questions()
    by_id = {item["id"]: item for item in spec["questions"]}
    order = [qid for qid in plan["stopping"]["question_order"] if qid in by_id]
    if sorted(order) != sorted(by_id) or len(order) != plan["sample"]["n"]:
        log("REFUSED: the plan's question order is not the question set")
        return 2
    calibration = rag_judge.calibrate(frozen["judge_model"])
    judge_used = (calibration["kappa"] or 0) >= plan["thresholds"]["min_judge_kappa"]
    log(f"judge calibration: kappa {calibration['kappa']}, accuracy {calibration['accuracy']}, used {judge_used}")
    settings = get_settings()
    client = OllamaClient(settings.ollama.base_url, settings.ollama.request_timeout_s, settings.ollama.keep_alive)
    rows: dict[str, dict[str, dict]] = {arm: {} for arm in ARMS}
    looks, done, analysis = plan["stopping"]["looks"], [], {}
    with tempfile.TemporaryDirectory(prefix="carlegid-pc12-") as tmp, httpx.Client(timeout=120) as http:
        documents, generated = rag.prepare_documents(Path(tmp))
        files = rag.fixture_files(documents)
        started = time.monotonic()
        index, database, collections, ingestion = await rag.build_index(Path(tmp), documents, client,
                                                                         frozen["embedding_model"], spec, generated)
        ingestion["seconds_total"] = round(time.monotonic() - started, 1)
        log(f"CarlEgid indexed: {json.dumps({k: ingestion.get(k) for k in ('indexed', 'seconds_total')})}")
        site = owui.OpenWebUI(http, args.owui, os.environ["OPENWEBUI_API_KEY"])
        bases, owui_ingestion = owui_bases(site, documents, spec, log)
        log(f"Open WebUI indexed: {json.dumps(owui_ingestion)}")
        start = 0
        for look in looks:
            wait_for_quiet(log)
            block = [by_id[qid] for qid in order[start:look]]
            new = await carlegid_block(client, plan, index, block, collections, documents, files)
            new += openwebui_block(site, plan, bases, block, documents, files)
            await add_grounding_pass(new, by_id, documents)
            verdicts = rag_judge.judge(frozen["judge_model"], [{"key": f"{row['arm']}:{row['id']}", "id": row["id"],
                                                                 "answer": row["answer"]} for row in new])
            by_key = {item["key"]: item for item in verdicts}
            for row in new:
                verdict = by_key[f"{row['arm']}:{row['id']}"]
                row.update(verdict=verdict["verdict"], judge_reason=verdict["reason"])
                rows[row["arm"]][row["id"]] = row
            done, start = order[:look], look
            analysis = compare(rows, done, plans.look_confidence(plan), judge_used)
            log(f"look at {look}: " + json.dumps({k: [v.get("difference"), v.get("ci_difference"), v["stopped"]]
                                                  for k, v in analysis.items()}))
            if all(item["stopped"] for item in analysis.values()):
                break
        database.close()
    stopped_by = "rule" if all(item["stopped"] for item in analysis.values()) else "maximum"
    summary = {"comparisons": analysis, "descriptive": descriptive(rows, done),
               "thresholds_met": thresholds_met(plan, analysis), "judge": {k: calibration[k] for k in
                                                                         ("model", "items", "kappa", "accuracy",
                                                                          "unreadable")} | {"used": judge_used},
               "ingestion": {"carlegid": {k: ingestion.get(k) for k in ("indexed", "seconds_total", "by_status")},
                             "openwebui": owui_ingestion},
               "per_question": {qid: {arm: {"correct": correctness(rows[arm][qid], judge_used),
                                            "correct_must": rows[arm][qid]["correct_must"],
                                            "cited": rows[arm][qid]["cited"]} for arm in ARMS} for qid in done},
               "_run": {"runs_planned": plan["sample"]["n"], "runs_done": len(done), "stopped_by": stopped_by,
                        "complete": True}}
    results = {**summary, "rows": rows, "calibration": calibration}
    models = {frozen[name]: frozen["digests"][name] for name in ("answer_model", "embedding_model", "judge_model")}
    models["open-webui"] = frozen["openwebui_image"]
    origin = ledger.record(PLAN_ID, args.run, results, summary, models)
    log(f"recorded {PLAN_ID}/{args.run} at commit {origin['commit']}: {json.dumps(summary['thresholds_met'])}")
    return 0


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - needs Ollama and Open WebUI
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--run", required=True, help="the run id (a plain name)")
    parser.add_argument("--owui", default="http://127.0.0.1:8798", help="Open WebUI's address")
    parser.add_argument("--lock", default="", help="the shared GPU lock file (flock), held for the whole run")
    parser.add_argument("--log", type=Path, default=None)
    args = parser.parse_args(argv)
    if not os.environ.get("OPENWEBUI_API_KEY"):
        print("set OPENWEBUI_API_KEY", file=sys.stderr)
        return 2
    plan = plans.load(PLAN_ID)

    def log(text: str) -> None:
        line = f"{time.strftime('%F %T')} {text}"
        print(line, flush=True)
        if args.log:
            with args.log.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")

    with open(args.lock or os.devnull, "a") as lock:
        if args.lock:
            log("waiting for the GPU lock")
            fcntl.flock(lock, fcntl.LOCK_EX)
            log("GPU lock taken")
        return asyncio.run(run(args, plan, log))


if __name__ == "__main__":
    sys.exit(main())
