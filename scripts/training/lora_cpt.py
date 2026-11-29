"""
FEAT-12: continued pre-training on raw text (manuals, articles, a project's documentation) on the LoRA path: the
model reads the text itself, no chat template, the loss on every token. Plan "objective": "cpt" (hyperparams.py).

Data, in the data folder (train / validation as for the other objectives):
    train.jsonl / validation.jsonl     one {"text": "..."} per line (other keys ignored)
    *.txt / *.md beside them           when there is no train.jsonl: every such file is one document, a tenth of the
                                       documents (at least one, when there are two or more) kept for validation

Pure (no torch, the engine reads them):
    documents(data_dir, split)   the documents' texts of a split
    check_data(data_dir)         {"documents", "characters", "problems"}: the planner refuses a run without text
    windows(token_lists, seq_len, eos)   the documents' tokens, each ended by EOS, cut into full windows of seq_len
                                 (the last shorter window kept when it holds at least a quarter of seq_len, and 2 tokens): no
                                 padding wasted, the loss on every token
In the training Python:
    encode_text(texts, tokenizer, seq_len)   input_ids + labels (= input_ids) of every window
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

TEXT_SUFFIXES = (".txt", ".md")
MIN_TAIL = 4                                  # the last window is kept when it is at least seq_len / MIN_TAIL long
MAX_PROBLEMS = 5


def _from_jsonl(path: Path) -> list[str]:
    texts = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("text"), str) and row["text"].strip():
            texts.append(row["text"])
    return texts


def documents(data_dir: Path | str, split: str = "train") -> list[str]:
    folder = Path(data_dir)
    jsonl = folder / f"{split}.jsonl"
    if (folder / "train.jsonl").is_file():
        return _from_jsonl(jsonl) if jsonl.is_file() else []
    files = sorted(path for path in folder.iterdir() if path.suffix.lower() in TEXT_SUFFIXES and path.is_file()) \
        if folder.is_dir() else []
    held = max(1, len(files) // 10) if len(files) >= 2 else 0
    chosen = files[len(files) - held:] if split == "validation" else files[:len(files) - held]
    return [text for text in (path.read_text(encoding="utf-8", errors="replace") for path in chosen) if text.strip()]


def check_data(data_dir: Path | str) -> dict[str, Any]:
    folder, problems = Path(data_dir), []
    train = documents(folder, "train") if folder.is_dir() else []
    if (folder / "train.jsonl").is_file():
        lines = [line for line in (folder / "train.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        for number, line in enumerate(lines, 1):
            try:
                row = json.loads(line)
                ok = isinstance(row, dict) and isinstance(row.get("text"), str) and row["text"].strip()
            except ValueError:
                ok = False
            if not ok and len(problems) < MAX_PROBLEMS:
                problems.append(f"line {number}: no \"text\"")
    if not train:
        problems.append("no text: train.jsonl with {\"text\": ...} lines, or .txt / .md files")
    return {"documents": len(train), "characters": sum(len(text) for text in train), "problems": problems}


def windows(token_lists: list[list[int]], seq_len: int, eos: int | None) -> list[list[int]]:
    stream: list[int] = []
    for tokens in token_lists:
        stream.extend(tokens)
        if eos is not None and (not tokens or tokens[-1] != eos):
            stream.append(eos)
    cut = [stream[start:start + seq_len] for start in range(0, len(stream), seq_len)]
    if cut and len(cut[-1]) < max(2, seq_len // MIN_TAIL):
        cut.pop()                                        # a scrap too short to be worth a step
    return cut


def encode_text(texts: list[str], tokenizer: Any, seq_len: int) -> list[dict]:
    """Every window as a causal-LM example (the Trainer shifts the labels): no padding, no masked token."""
    tokens = [list(tokenizer(text, add_special_tokens=False)["input_ids"]) for text in texts]
    bos = getattr(tokenizer, "bos_token_id", None)
    if bos is not None:
        tokens = [[bos, *row] for row in tokens]
    return [{"input_ids": window, "labels": list(window)}
            for window in windows(tokens, seq_len, getattr(tokenizer, "eos_token_id", None))]


__all__ = ["check_data", "documents", "encode_text", "windows"]
