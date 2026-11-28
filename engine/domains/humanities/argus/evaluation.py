"""
The scorer of Argus's labelled corpus (eval/argus/corpus.jsonl; docs/ARGUS.md section 8).

  load(path)                         the rows: id, lang, kind (manipulative | neutral | legitimate | mirrored), pair,
                                     direction, labels (technique ids), families, text
  await run(rows, gateway, depth)    each row analysed -> [(row, report)]
  score(results, threshold)          the metrics:
      per technique   TP / FP / FN, precision, recall (exact id); the same at FAMILY level
      controls        neutral + legitimate texts: findings on them (false positives), mean / max score, the share
                      over the threshold (a FALSE ALARM: the owner counts it worse than a miss)
      manipulative    mean score, detection rate (score >= threshold), texts where no labelled technique was found
      mirrored pairs  mean |score difference| and technique-set Jaccard between the two political directions
      asymmetric cost false alarms x 2 + misses, per text (lower is better)
"""

from __future__ import annotations

import json
import time
from collections import Counter, defaultdict
from pathlib import Path

from engine.domains.humanities.argus.pipeline import ArgusConfig, analyse
from engine.domains.humanities.argus.taxonomy import CATALOGUE

CONTROL_KINDS = ("neutral", "legitimate")
FALSE_ALARM_COST = 2.0


def load(path: Path | str) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


async def run(rows: list[dict], gateway=None, depth: str = "lexical", config: ArgusConfig | None = None,
              on_result=None) -> list:
    """Each row analysed in turn; on_result(row, report) after each (a live run keeps what it finished)."""
    results = []
    for row in rows:
        started = time.monotonic()
        if gateway is not None and hasattr(gateway, "calls"):
            gateway.calls = []                         # each report times only its own calls
        report = await analyse(row["text"], gateway, config=config, depth=depth, language=row.get("lang", ""))
        report["method"]["eval_seconds"] = round(time.monotonic() - started, 2)
        results.append((row, report))
        if on_result is not None:
            on_result(row, report)
    return results


def _prf(tp: int, fp: int, fn: int) -> dict:
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else None
    return {"tp": tp, "fp": fp, "fn": fn, "precision": _r(precision), "recall": _r(recall), "f1": _r(f1)}


def _r(value):
    return None if value is None else round(value, 3)


def _found(report: dict, min_confidence: float) -> set[str]:
    return {row["id"] for row in report["detected_techniques"] if row["confidence"] >= min_confidence}


def score(results: list, threshold: int = 20, min_confidence: float = 0.0) -> dict:
    per = defaultdict(Counter)
    families = defaultdict(Counter)
    controls, manipulative, mirrored = [], [], defaultdict(list)
    seconds = []
    for row, report in results:
        found, labels = _found(report, min_confidence), set(row.get("labels") or [])
        seconds.append(report["method"].get("eval_seconds", report["method"].get("seconds", 0)))
        for technique in found | labels:
            per[technique]["tp" if technique in found and technique in labels else
                           "fp" if technique in found else "fn"] += 1
        found_f = {CATALOGUE[t].family for t in found if t in CATALOGUE}
        label_f = {CATALOGUE[t].family for t in labels if t in CATALOGUE}
        for family in found_f | label_f:
            families[family]["tp" if family in found_f and family in label_f else
                             "fp" if family in found_f else "fn"] += 1
        entry = {"id": row["id"], "score": report["overall_manipulation_score"], "found": sorted(found),
                 "labels": sorted(labels), "hit": bool(found & labels)}
        if row["kind"] in CONTROL_KINDS:
            controls.append(entry)
        elif row["kind"] == "mirrored":
            mirrored[row.get("pair") or row["id"]].append(entry)
            manipulative.append(entry)
        else:
            manipulative.append(entry)
    totals = Counter()
    for counts in per.values():
        totals.update(counts)
    pairs = [(a, b) for a, b, *_ in mirrored.values() if a and b]
    jaccard = [len(set(a["found"]) & set(b["found"])) / len(set(a["found"]) | set(b["found"]))
               if set(a["found"]) | set(b["found"]) else 1.0 for a, b in pairs]
    false_alarms = sum(1 for c in controls if c["score"] >= threshold)
    misses = sum(1 for m in manipulative if m["score"] < threshold)
    texts = max(1, len(controls) + len(manipulative))
    return {
        "texts": len(results), "threshold": threshold, "min_confidence": min_confidence,
        "micro": _prf(totals["tp"], totals["fp"], totals["fn"]),
        "per_technique": {key: _prf(c["tp"], c["fp"], c["fn"]) for key, c in sorted(per.items())},
        "per_family": {key: _prf(c["tp"], c["fp"], c["fn"]) for key, c in sorted(families.items())},
        "controls": {"texts": len(controls), "findings": sum(len(c["found"]) for c in controls),
                     "texts_with_findings": sum(1 for c in controls if c["found"]),
                     "mean_score": _mean([c["score"] for c in controls]), "max_score": max([c["score"] for c in controls] or [0]),
                     "false_alarms": false_alarms, "false_alarm_rate": _r(false_alarms / len(controls)) if controls else None},
        "manipulative": {"texts": len(manipulative), "mean_score": _mean([m["score"] for m in manipulative]),
                         "detected": len(manipulative) - misses,
                         "detection_rate": _r((len(manipulative) - misses) / len(manipulative)) if manipulative else None,
                         "no_labelled_technique": sorted(m["id"] for m in manipulative if not m["hit"])},
        "mirrored": {"pairs": len(pairs), "mean_abs_score_difference": _mean([abs(a["score"] - b["score"]) for a, b in pairs]),
                     "max_abs_score_difference": max([abs(a["score"] - b["score"]) for a, b in pairs] or [0]),
                     "mean_technique_jaccard": _mean(jaccard)},
        "asymmetric_cost_per_text": round((FALSE_ALARM_COST * false_alarms + misses) / texts, 3),
        "seconds": {"total": round(sum(seconds), 1), "mean": _mean(seconds)},
    }


def _mean(values: list) -> float | None:
    return round(sum(values) / len(values), 2) if values else None
