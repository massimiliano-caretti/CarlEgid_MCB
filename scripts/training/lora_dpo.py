"""
FEAT-9: DPO (Direct Preference Optimization) on the chat-model LoRA path, from pairs of a preferred and a rejected
answer to the same prompt. No TRL: the reference model is the SAME model with its LoRA adapter switched off
(peft's disable_adapter), so no second copy of the weights is loaded (an 8 GB card trains DPO like it trains SFT).

Data (train.jsonl / validation.jsonl, one pair per line), any of:
    {"prompt": "text" | [messages], "chosen": "text" | {"role": "assistant", ...}, "rejected": ...}
    {"messages": [the conversation up to the answer], "chosen": ..., "rejected": ...}

Pure (no torch, the engine reads them):
    pair_of(row)            the pair as (prompt messages, chosen text, rejected text), ValueError naming the problem
    check_data(data_dir)    {"pairs", "problems"}: the planner refuses a DPO run on data that is not pairs
    adjust_plan(plan, beta) the plan of a DPO run: each pair is two sequences, so half the batch and twice the
                            accumulation (the same pairs per step), a learning rate no higher than 5e-5
    dpo_loss_value(...)     the loss of one pair from its four log-probabilities (the reference the torch code meets)
In the training Python (torch):
    encode_pairs(rows, tokenizer, seq_len)   the two sequences of each pair and the masks of their answers
    collate_pairs(batch, pad, torch)         padded tensors
    dpo_loss(model, inputs, beta, torch)     (loss, metrics): sum of the answer tokens' log-probabilities under the
                                             policy and, without gradients and with the adapter off, the reference;
                                             loss = -log sigmoid(beta * ((pc - rc) - (pr - rr)))
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

DEFAULT_BETA = 0.1
MAX_LEARNING_RATE = 5e-5
MAX_PROBLEMS = 5


def _text(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("content")
    if isinstance(value, list) and value and isinstance(value[-1], dict):
        value = value[-1].get("content")
    return value if isinstance(value, str) else ""


def pair_of(row: Any) -> tuple[list[dict], str, str]:
    if not isinstance(row, dict):
        raise ValueError("not a JSON object")
    prompt = row.get("prompt", row.get("messages"))
    if isinstance(prompt, str):
        prompt = [{"role": "user", "content": prompt}]
    if not isinstance(prompt, list) or not prompt or not all(isinstance(m, dict) and isinstance(m.get("content"), str)
                                                             for m in prompt):
        raise ValueError("no prompt (a text or a list of messages)")
    if prompt[-1].get("role") == "assistant":
        raise ValueError("the prompt ends with an answer: the chosen and rejected answers come after it")
    chosen, rejected = _text(row.get("chosen")), _text(row.get("rejected"))
    if not chosen or not rejected:
        raise ValueError("a chosen and a rejected answer are both needed")
    if chosen == rejected:
        raise ValueError("the chosen and the rejected answers are the same")
    return prompt, chosen, rejected


def check_data(data_dir: Path | str) -> dict[str, Any]:
    pairs, problems = 0, []
    path = Path(data_dir) / "train.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {"pairs": 0, "problems": [f"{path.name} cannot be read"]}
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            pair_of(json.loads(line))
            pairs += 1
        except ValueError as exc:                        # json.JSONDecodeError is a ValueError
            if len(problems) < MAX_PROBLEMS:
                problems.append(f"line {number}: {str(exc).splitlines()[0][:120]}")
    if not pairs and not problems:
        problems.append("no pair in train.jsonl")
    return {"pairs": pairs, "problems": problems}


def adjust_plan(plan: dict[str, Any], beta: float = DEFAULT_BETA) -> dict[str, Any]:
    if not 0 < float(beta) <= 1:
        raise ValueError("beta must be above 0 and at most 1")
    adjusted = dict(plan)
    batch = int(plan.get("batch_size") or 1)
    adjusted["objective"], adjusted["dpo_beta"] = "dpo", float(beta)
    adjusted["batch_size"] = max(1, batch // 2)
    adjusted["grad_accum"] = int(plan.get("grad_accum") or 1) * (2 if batch > 1 else 1)
    adjusted["learning_rate"] = min(float(plan.get("learning_rate") or MAX_LEARNING_RATE), MAX_LEARNING_RATE)
    adjusted["packing"] = False                          # two sequences per pair, never packed with others
    adjusted["chunked_loss"] = False
    return adjusted


def dpo_loss_value(policy_chosen: float, policy_rejected: float, reference_chosen: float, reference_rejected: float,
                   beta: float = DEFAULT_BETA) -> float:
    margin = beta * ((policy_chosen - reference_chosen) - (policy_rejected - reference_rejected))
    return math.log1p(math.exp(-margin)) if margin > -30 else -margin       # -log sigmoid(margin), stable


# ----------------------------------------------------------------------------------------- in the training Python

def _answer(prompt: list[dict], answer: str, render: Any, seq_len: int) -> tuple[list[int], list[int]] | None:
    """The ids of prompt + answer and the mask of the answer's tokens, the prompt cut from the left to fit."""
    head = render(prompt, True)
    full = render([*prompt, {"role": "assistant", "content": answer}], False)
    if full[:len(head)] != head or len(full) <= len(head):
        return None                                      # a template that rewrites the prompt: the pair is skipped
    ids, mask = full, [0] * len(head) + [1] * (len(full) - len(head))
    if len(ids) > seq_len:
        cut = len(ids) - seq_len
        if cut >= len(head):
            return None                                  # the answer alone does not fit
        ids, mask = ids[cut:], mask[cut:]
    return ids, mask


def encode_pairs(rows: list[dict], tokenizer: Any, seq_len: int) -> list[dict]:
    def render(messages: list[dict], generation: bool) -> list[int]:
        out = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=generation)
        return list(out["input_ids"] if hasattr(out, "keys") else out)

    items, skipped = [], 0
    for row in rows:
        try:
            prompt, chosen, rejected = pair_of(row)
        except ValueError:
            skipped += 1
            continue
        good, bad = _answer(prompt, chosen, render, seq_len), _answer(prompt, rejected, render, seq_len)
        if good is None or bad is None:
            skipped += 1
            continue
        items.append({"chosen_ids": good[0], "chosen_mask": good[1], "rejected_ids": bad[0], "rejected_mask": bad[1]})
    if skipped:
        print(f"DPO: {skipped} pairs skipped (not a pair, or their answer does not fit {seq_len} tokens)", flush=True)
    return items


def collate_pairs(batch: list[dict], pad: int, torch: Any) -> dict:
    """The chosen sequences then the rejected ones, padded to one width: one forward pass for both."""
    sequences = [item["chosen_ids"] for item in batch] + [item["rejected_ids"] for item in batch]
    masks = [item["chosen_mask"] for item in batch] + [item["rejected_mask"] for item in batch]
    width = max(len(ids) for ids in sequences)
    out = {"input_ids": torch.tensor([ids + [pad] * (width - len(ids)) for ids in sequences]),
           "attention_mask": torch.tensor([[1] * len(ids) + [0] * (width - len(ids)) for ids in sequences]),
           "answer_mask": torch.tensor([mask + [0] * (width - len(mask)) for mask in masks])}
    if "reference" in batch[0]:                               # FEAT-14: the frozen start's, in the same order
        out["reference"] = torch.tensor([item["reference"][0] for item in batch]
                                        + [item["reference"][1] for item in batch])
    return out


def answer_logps(model: Any, inputs: dict, torch: Any) -> Any:
    """Per sequence, the sum of the log-probabilities of its answer tokens."""
    logits = model(input_ids=inputs["input_ids"], attention_mask=inputs["attention_mask"]).logits[:, :-1]
    targets = inputs["input_ids"][:, 1:]
    mask = inputs["answer_mask"][:, 1:].to(logits.dtype)
    picked = torch.gather(logits.float().log_softmax(-1), 2, targets.unsqueeze(-1)).squeeze(-1)
    return (picked * mask).sum(-1)


def dpo_loss(model: Any, inputs: dict, beta: float, torch: Any) -> tuple[Any, dict[str, float]]:
    half = inputs["input_ids"].shape[0] // 2
    policy = answer_logps(model, inputs, torch)
    reference = inputs.get("reference")                       # FEAT-14: computed once before a full fine-tuning
    if reference is None:
        with torch.no_grad(), model.disable_adapter():
            reference = answer_logps(model, inputs, torch)
    chosen = beta * (policy[:half] - reference[:half])
    rejected = beta * (policy[half:] - reference[half:])
    loss = -torch.nn.functional.logsigmoid(chosen - rejected).mean()
    chosen, rejected = chosen.detach(), rejected.detach()
    return loss, {"rewards/chosen": float(chosen.mean()), "rewards/rejected": float(rejected.mean()),
                  "rewards/accuracy": float((chosen > rejected).float().mean()),
                  "rewards/margin": float((chosen - rejected).mean())}


__all__ = ["DEFAULT_BETA", "adjust_plan", "answer_logps", "check_data", "collate_pairs", "dpo_loss", "dpo_loss_value",
           "encode_pairs", "pair_of"]
