"""
Helper run in the "carlegid_media" environment (torch + transformers): a multilingual NLI cross-encoder
(mDeBERTa-v3-base-xnli-multilingual, MIT) scores (premise, hypothesis) pairs for the per-claim check of document answers
(engine/knowledge/claim_nli.py, knowledge.claim_nli). CPU only: the engine hides the GPUs from it.

    python claim_nli.py --serve <model folder> <threads>

Keeps the model loaded and answers the requests that arrive on stdin, one JSON object per line ({"pairs": [[premise,
hypothesis], ...], "max_tokens"?}), with a line "@@RESULT {json}" each: {"ok": true, "probs": [[entailment, neutral,
contradiction], ...], "seconds"} in the order of the pairs, or {"ok": false, "error"}. The first line is
"@@RESULT {"ready": true, "labels"}" (or {"ready": false, "error"}); it exits when stdin is closed. The label order is
read from the model's config.json (id2label), so a model that numbers them otherwise still answers in this order.
Offline: the model is read from its folder only.
"""

import json
import os
import sys
import time

RESULT_PREFIX = "@@RESULT "
LABELS = ("entailment", "neutral", "contradiction")
DEFAULT_MAX_TOKENS = 320
BATCH = 8                              # pairs per forward pass, sorted by length (little padding)
RESULTS = sys.stdout                   # only answers go here: the libraries' own output goes to stderr


def answer(data: dict) -> None:
    RESULTS.write("\n" + RESULT_PREFIX + json.dumps(data) + "\n")   # on a line of its own, whatever came before
    RESULTS.flush()


def label_order(id2label: dict) -> list[int]:
    """The model's output index of each of LABELS (raises when the model is not a three-way NLI model)."""
    names = {str(name).lower(): int(index) for index, name in id2label.items()}
    return [names[label] for label in LABELS]


def serve(model_dir: str, threads: int) -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    try:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        torch.set_num_threads(max(1, threads))
        tokenizer = AutoTokenizer.from_pretrained(model_dir)
        # float32: the checkpoint says float16, which a CPU computes slowly (and transformers 5 loads it as written)
        model = AutoModelForSequenceClassification.from_pretrained(model_dir, dtype=torch.float32).eval()
        order = label_order(model.config.id2label)
    except Exception as exc:                             # not installed, model missing, not an NLI model
        answer({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return
    answer({"ready": True, "labels": list(LABELS)})
    for line in sys.stdin:
        if not line.strip():
            continue
        started = time.monotonic()
        try:
            request = json.loads(line)
            pairs = [(str(p), str(h)) for p, h in request["pairs"]]
            limit = max(32, int(request.get("max_tokens") or DEFAULT_MAX_TOKENS))
            probs: list = [None] * len(pairs)
            ranked = sorted(range(len(pairs)), key=lambda i: len(pairs[i][0]) + len(pairs[i][1]))
            with torch.inference_mode():
                for begin in range(0, len(ranked), BATCH):
                    chunk = ranked[begin:begin + BATCH]
                    encoded = tokenizer([pairs[i][0] for i in chunk], [pairs[i][1] for i in chunk],
                                        truncation="only_first", max_length=limit, padding=True,
                                        return_tensors="pt")
                    scores = torch.softmax(model(**encoded).logits.float(), dim=-1)[:, order]
                    for row, index in enumerate(chunk):
                        probs[index] = [round(float(x), 4) for x in scores[row]]
            answer({"ok": True, "probs": probs, "seconds": round(time.monotonic() - started, 3)})
        except Exception as exc:                         # one bad request never stops the worker
            answer({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]})


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--serve":
        serve(sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 4)
    else:
        sys.exit("usage: claim_nli.py --serve <model folder> [threads]")
