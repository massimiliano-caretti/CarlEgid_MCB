"""
The examples of an embedding run (standard library only: scripts/training/embedding_worker.py imports it in the
training Python) and the retrieval measure taken before and after the training.

A row of train.jsonl / validation.jsonl is read as one of (the first that fits):

  a triplet / pair      {"anchor" | "query" | "question" | "sentence1" | "text1",
                         "positive" | "pos" | "document" | "passage" | "answer" | "sentence2" | "text2",
                         "negative" | "neg" | "hard_negative" (optional)}; pos / neg may be lists (the first is used,
                         the other positives become rows of their own)
  an imported chat      {"messages": [...]} of the dataset import (UNS-3): the last user turn is the query, the
                        assistant's answer after it the positive (a question / answer pair)

The held-out split: validation.jsonl when it has rows, else a share of train.jsonl chosen by a hash of the query and
the seed (the same query never on both sides; the same split on every run). The measure is computed from each query's
ranked documents (the worker ranks them with the model): recall@1/5/10, MRR@10 and nDCG@10 over the held-out queries,
the corpus being every positive and negative of the held-out rows.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from pathlib import Path

ANCHOR_KEYS = ("anchor", "query", "question", "sentence1", "text1")
POSITIVE_KEYS = ("positive", "pos", "document", "passage", "answer", "sentence2", "text2")
NEGATIVE_KEYS = ("negative", "neg", "hard_negative")
TRAIN, VALIDATION = "train.jsonl", "validation.jsonl"
EVAL_SHARE = 0.1
MIN_HELD_OUT = 20                    # fewer held-out queries: the measure is reported as too small to trust
MAX_EVAL_QUERIES = 2000              # the before / after measure reads at most this many queries
KS = (1, 5, 10)


# --------------------------------------------------------------------------- #
# Rows
# --------------------------------------------------------------------------- #

def _texts(value) -> list[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, list):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


def _first(record: dict, keys: tuple[str, ...]) -> list[str]:
    for key in keys:
        if key in record:
            return _texts(record[key])
    return []


def _chat_pair(messages) -> tuple[str, str]:
    """The last user turn and the assistant answer that follows it ("" when the chat has none)."""
    if not isinstance(messages, list):
        return "", ""
    for index in range(len(messages) - 2, -1, -1):
        user, answer = messages[index], messages[index + 1]
        if isinstance(user, dict) and isinstance(answer, dict) and user.get("role") == "user" \
                and answer.get("role") == "assistant":
            return str(user.get("content") or "").strip(), str(answer.get("content") or "").strip()
    return "", ""


def rows_of(record: object) -> tuple[list[dict], str]:
    """(the rows a record gives, "") or ([], the reason it gives none)."""
    if not isinstance(record, dict):
        return [], "not a JSON object"
    anchors = _first(record, ANCHOR_KEYS)
    if anchors:
        positives, negatives = _first(record, POSITIVE_KEYS), _first(record, NEGATIVE_KEYS)
        if not positives:
            return [], "a query without a positive"
        rows = [{"anchor": anchors[0], "positive": positive} for positive in positives]
        if negatives:
            rows[0]["negative"] = negatives[0]
        return rows, ""
    query, answer = _chat_pair(record.get("messages"))
    if query and answer:
        return [{"anchor": query, "positive": answer}], ""
    return [], "no query / positive columns and no user / assistant turns"


def read_rows(path: Path, limit: int | None = None) -> tuple[list[dict], Counter]:
    """The rows of one JSONL file and the reasons of the records that gave none."""
    rows, dropped = [], Counter()
    path = Path(path)
    if not path.is_file():
        return rows, dropped
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                dropped["not valid JSON"] += 1
                continue
            found, reason = rows_of(record)
            if reason:
                dropped[reason] += 1
            rows += found
            if limit and len(rows) >= limit:
                break
    return rows, dropped


def _held(anchor: str, seed: int, share: float) -> bool:
    digest = hashlib.sha256(f"{seed}\0{anchor}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") / 2 ** 32 < share


def split(data_dir: Path, seed: int = 42, share: float = EVAL_SHARE) -> tuple[list[dict], list[dict], str, Counter]:
    """(train rows, held-out rows, where the held-out rows come from, the dropped records' reasons)."""
    train, dropped = read_rows(Path(data_dir) / TRAIN)
    held, more = read_rows(Path(data_dir) / VALIDATION)
    dropped.update(more)
    if held:
        return train, held, VALIDATION, dropped
    kept, held = [], []
    for row in train:
        (held if _held(row["anchor"], seed, share) else kept).append(row)
    return kept, held, f"{share:.0%} of {TRAIN} (by query, seed {seed})", dropped


def facts(data_dir: Path, seed: int = 42, share: float = EVAL_SHARE) -> dict:
    """What the plan needs of the data: the counts, the triplets, the text lengths, the drops."""
    train, held, source, dropped = split(data_dir, seed, share)
    lengths = sorted(max(len(row["anchor"]), len(row["positive"]), len(row.get("negative") or ""))
                     for row in train + held)
    return {"train": len(train), "held_out": len(held), "held_out_source": source,
            "triplets": sum(1 for row in train if row.get("negative")),
            "p95_chars": lengths[min(len(lengths) - 1, int(0.95 * len(lengths)))] if lengths else 0,
            "max_chars": lengths[-1] if lengths else 0, "dropped": dict(dropped)}


# --------------------------------------------------------------------------- #
# The retrieval measure
# --------------------------------------------------------------------------- #

def eval_set(held: list[dict], limit: int = MAX_EVAL_QUERIES) -> tuple[list[str], list[str], list[set[int]]]:
    """(queries, corpus, the relevant corpus indices of each query) of the held-out rows."""
    corpus, index, queries, relevant, by_query = [], {}, [], [], {}

    def document(text: str) -> int:
        if text not in index:
            index[text] = len(corpus)
            corpus.append(text)
        return index[text]

    for row in held:
        if row["anchor"] not in by_query:
            if len(queries) >= limit:
                continue
            by_query[row["anchor"]] = len(queries)
            queries.append(row["anchor"])
            relevant.append(set())
        relevant[by_query[row["anchor"]]].add(document(row["positive"]))
        if row.get("negative"):
            document(row["negative"])
    return queries, corpus, relevant


def scores(ranked: list[list[int]], relevant: list[set[int]], ks: tuple[int, ...] = KS) -> dict:
    """recall@k, MRR@10 and nDCG@10 from each query's ranked corpus indices (best first)."""
    count = len(ranked)
    if not count:
        return {"queries": 0}
    result = {"queries": count}
    for k in ks:
        result[f"recall@{k}"] = round(sum(len(set(r[:k]) & rel) / len(rel) for r, rel in zip(ranked, relevant)
                                          if rel) / count, 4)
    mrr = ndcg = 0.0
    for r, rel in zip(ranked, relevant):
        mrr += next((1.0 / (position + 1) for position, doc in enumerate(r[:10]) if doc in rel), 0.0)
        gain = sum(1.0 / math.log2(position + 2) for position, doc in enumerate(r[:10]) if doc in rel)
        ideal = sum(1.0 / math.log2(position + 2) for position in range(min(len(rel), 10)))
        ndcg += gain / ideal if ideal else 0.0
    result.update({"mrr@10": round(mrr / count, 4), "ndcg@10": round(ndcg / count, 4)})
    return result


def compared(before: dict, after: dict) -> dict:
    """The change of every measure (after - before) and whether the training helped on nDCG@10."""
    deltas = {key: round(float(after[key]) - float(before[key]), 4) for key in before
              if key != "queries" and isinstance(before.get(key), (int, float)) and key in after}
    small = int(before.get("queries") or 0) < MIN_HELD_OUT
    return {"before": before, "after": after, "delta": deltas, "better": deltas.get("ndcg@10", 0.0) > 0,
            "too_few_queries": small}
