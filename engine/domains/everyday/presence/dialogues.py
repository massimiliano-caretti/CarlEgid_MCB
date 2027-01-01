"""
A test set of everyday dialogues and its scores: the understanding of everyday speech is MEASURED, not judged by feel.

Each item of a set (dialogues.json here, or a JSON file of the user's own lines with the same shape) is a message
with the cues a careful listener finds ("kinds"), optionally the corrected request and whether a question should come
first ("ask"). evaluate() runs pragmatics.analyse on every item and counts, per kind, true positives, false positives
and false negatives (precision / recall / F1), the exact corrected requests and the right "ask" decisions. Comparing
two runs (before / after a change of the rules, or with the model's help later) shows whether it improved.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from engine.domains.everyday.presence.pragmatics import KINDS, analyse

BUILT_IN = Path(__file__).with_name("dialogues.json")


def load(path: Path | None = None) -> list[dict]:
    data = json.loads(Path(path or BUILT_IN).read_text(encoding="utf-8"))
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list) or not all(isinstance(i, dict) and "text" in i for i in items):
        raise ValueError('a dialogue set is {"items": [{"text": ..., "kinds": [...], "ask": false}, ...]}')
    return items


def _ratio(a: int, b: int) -> float | None:
    return round(a / b, 3) if b else None


def evaluate(items: list[dict]) -> dict[str, Any]:
    counts = {kind: {"tp": 0, "fp": 0, "fn": 0} for kind in KINDS}
    corrected_ok = corrected_total = ask_ok = 0
    misses = []
    for item in items:
        analysis = analyse(str(item.get("text") or ""))
        found, wanted = set(analysis.kinds()), set(item.get("kinds") or [])
        for kind in KINDS:
            if kind in found and kind in wanted:
                counts[kind]["tp"] += 1
            elif kind in found:
                counts[kind]["fp"] += 1
            elif kind in wanted:
                counts[kind]["fn"] += 1
        if item.get("corrected"):
            corrected_total += 1
            corrected_ok += int(analysis.corrected_text.strip().lower() == str(item["corrected"]).strip().lower())
        ask_ok += int(analysis.ask == bool(item.get("ask", False)))
        if found != wanted or analysis.ask != bool(item.get("ask", False)):
            misses.append({"text": item["text"], "expected": sorted(wanted), "found": sorted(found),
                           "ask_expected": bool(item.get("ask", False)), "ask_found": analysis.ask})
    per_kind = {}
    for kind, c in counts.items():
        if not (c["tp"] or c["fp"] or c["fn"]):
            continue
        precision, recall = _ratio(c["tp"], c["tp"] + c["fp"]), _ratio(c["tp"], c["tp"] + c["fn"])
        f1 = round(2 * precision * recall / (precision + recall), 3) if precision and recall else 0.0
        per_kind[kind] = {**c, "precision": precision, "recall": recall, "f1": f1}
    total_tp = sum(c["tp"] for c in counts.values())
    total_fp = sum(c["fp"] for c in counts.values())
    total_fn = sum(c["fn"] for c in counts.values())
    return {"items": len(items), "per_kind": per_kind,
            "micro_precision": _ratio(total_tp, total_tp + total_fp), "micro_recall": _ratio(total_tp, total_tp + total_fn),
            "corrections_exact": f"{corrected_ok}/{corrected_total}", "ask_accuracy": _ratio(ask_ok, len(items)),
            "misses": misses}
