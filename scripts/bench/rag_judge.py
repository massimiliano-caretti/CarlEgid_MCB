"""
The correctness judge of the private-document questions (plan eval/plans/l7-documents-v2.yaml, PC-1.2): a local
model, different from the answer model, reads the question, the reference answer of bench/rag_qa/judge.json and one
candidate answer, and says whether the candidate is correct. It never sees which system wrote the answer, and the
answers of both systems are judged in one seeded shuffled order.

Calibration: before any system's answer is judged, the judge grades the hand-labelled answers of judge.json
(two per question, a correct and a wrong one); its Cohen's kappa against the labels must reach the plan's threshold,
else it is not used and the plan's string rule (`must`) decides correctness.

    python scripts/bench/rag_judge.py --calibrate --model qwen3.5:9b      # kappa, accuracy, the disagreements
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
JUDGE_FILE = ROOT / "bench" / "rag_qa" / "judge.json"
QUESTIONS = ROOT / "bench" / "rag_qa" / "questions.json"
OLLAMA = "http://127.0.0.1:11434"
SEED = 42
SYSTEM = (
    "You grade answers to questions about a person's private documents. You get the question, a reference answer "
    "written from the documents, and a candidate answer. The candidate is CORRECT when it gives the facts the "
    "reference gives for what the question asks (numbers, names and dates may be written in another format or "
    "language) and says nothing that contradicts the reference. Extra true detail is fine; a missing part of a "
    "question with several parts makes it INCORRECT. When the reference says the documents do not contain the answer, "
    "the candidate is CORRECT only if it says the information is not found, and INCORRECT if it states an answer as "
    "fact. Citations, markers like [1] and style do not matter. Reply with one JSON object: "
    '{"verdict": "correct" or "incorrect", "reason": "one short sentence"}.')


def load(path: Path = JUDGE_FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def questions(path: Path = QUESTIONS) -> dict[str, str]:
    return {item["id"]: item["question"] for item in json.loads(path.read_text(encoding="utf-8"))["questions"]}


def messages(question: str, reference: str, answer: str) -> list[dict]:
    user = f"Question: {question}\n\nReference answer: {reference}\n\nCandidate answer: {answer.strip() or '(empty)'}"
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def verdict_of(text: str) -> bool | None:
    """True / False from the judge's JSON reply; None when it cannot be read."""
    try:
        value = str(json.loads(text).get("verdict", "")).strip().lower()
    except (ValueError, AttributeError):
        value = text.strip().lower()
    if value.startswith("incorrect"):
        return False
    if value.startswith("correct"):
        return True
    return None


def ask(model: str, chat: list[dict], base: str = OLLAMA, timeout: int = 300) -> str:
    body = {"model": model, "messages": chat, "stream": False, "think": False, "format": "json",
            "options": {"temperature": 0, "seed": SEED, "num_ctx": 4096}, "keep_alive": "10m"}
    request = urllib.request.Request(f"{base}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return str((json.loads(response.read().decode()).get("message") or {}).get("content") or "")


def judge(model: str, items: list[dict], base: str = OLLAMA, asker=ask) -> list[dict]:
    """items: [{key, id, answer}] -> the same with verdict (bool | None), reason and seconds; seeded shuffled order."""
    spec, texts = load(), questions()
    order = list(items)
    random.Random(SEED).shuffle(order)
    judged = []
    for item in order:
        started = time.monotonic()
        reply = asker(model, messages(texts[item["id"]], spec["references"][item["id"]], item["answer"]), base)
        try:
            reason = str(json.loads(reply).get("reason", ""))[:300]
        except (ValueError, AttributeError):
            reason = reply[:300]
        judged.append({**item, "verdict": verdict_of(reply), "reason": reason,
                       "seconds": round(time.monotonic() - started, 2)})
    return judged


def kappa(labels: list[bool], verdicts: list[bool]) -> float:
    """Cohen's kappa of two binary raters (1.0 = perfect agreement, 0 = chance)."""
    n = len(labels)
    observed = sum(a == b for a, b in zip(labels, verdicts)) / n
    yes = (sum(labels) / n) * (sum(verdicts) / n)
    no = (1 - sum(labels) / n) * (1 - sum(verdicts) / n)
    return 1.0 if yes + no == 1 else (observed - yes - no) / (1 - yes - no)


def calibrate(model: str, base: str = OLLAMA, asker=ask) -> dict:
    spec = load()
    items = [{"key": f"cal{number}", "id": row["id"], "answer": row["answer"], "label": row["label"]}
             for number, row in enumerate(spec["calibration"])]
    judged = judge(model, items, base, asker)
    readable = [row for row in judged if row["verdict"] is not None]
    labels, verdicts = [row["label"] for row in readable], [row["verdict"] for row in readable]
    return {"model": model, "items": len(items), "unreadable": len(items) - len(readable),
            "kappa": round(kappa(labels, verdicts), 4) if readable else None,
            "accuracy": round(sum(a == b for a, b in zip(labels, verdicts)) / len(readable), 4) if readable else None,
            "disagreements": [{k: row[k] for k in ("id", "label", "verdict", "answer", "reason")}
                              for row in judged if row["verdict"] != row["label"]],
            "seconds": round(sum(row["seconds"] for row in judged), 1)}


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - needs Ollama
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--calibrate", action="store_true")
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--ollama", default=OLLAMA)
    args = parser.parse_args(argv)
    if args.calibrate:
        print(json.dumps(calibrate(args.model, args.ollama), indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
