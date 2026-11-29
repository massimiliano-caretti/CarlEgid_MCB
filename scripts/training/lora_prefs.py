"""
FEAT-13: two more preference objectives on the LoRA path, beside DPO (lora_dpo.py), without TRL:

  orpo   ORPO (Hong et al., 2024) on the SAME pairs as DPO, no reference model at all (one forward pass, cheaper than
         DPO): loss = NLL of the chosen answer - lambda * log sigmoid(log odds(chosen) - log odds(rejected)), where the
         odds of an answer are p / (1 - p) of its mean token probability p
  kto    KTO (Ethayarajh et al., 2024) on SINGLE answers marked good or bad (a chat's thumbs up / down):
         {"prompt" | "messages", "completion", "label": true | false}; the reference is the model with the adapter
         off (as for DPO); loss = 1 - sigmoid(beta (r - z)) for a good answer, 1 - sigmoid(beta (z - r)) for a bad
         one, r the answer's log-ratio to the reference and z the batch's mean log-ratio (detached, at least 0: the KL
         term the paper estimates)
  simpo  SimPO (Meng et al., 2024) on the SAME pairs as DPO, no reference model (one forward pass, no reference
         log-probabilities: the cheapest preference objective on 8 GB): loss = -log sigmoid(beta (mean log p(chosen)
         - mean log p(rejected)) - gamma), the length-normalised reward with a target margin gamma (the paper's
         beta 2, gamma / beta 0.5)

Pure (the engine and the tests read them): kto_row, check_kto, orpo_value, kto_value, simpo_value. In the training
Python: encode_kto, collate_kto, orpo_loss and simpo_loss (on lora_dpo.collate_pairs batches), kto_loss.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from lora_dpo import _answer, _text

DEFAULT_ORPO_LAMBDA = 0.1
DEFAULT_KTO_BETA = 0.1
DEFAULT_SIMPO_BETA, DEFAULT_SIMPO_GAMMA = 2.0, 1.0
MAX_PROBLEMS = 5


def kto_row(row: Any) -> tuple[list[dict], str, bool]:
    if not isinstance(row, dict):
        raise ValueError("not a JSON object")
    prompt = row.get("prompt", row.get("messages"))
    if isinstance(prompt, str):
        prompt = [{"role": "user", "content": prompt}]
    if not isinstance(prompt, list) or not prompt or prompt[-1].get("role") == "assistant":
        raise ValueError("no prompt before the answer")
    answer = _text(row.get("completion"))
    if not answer:
        raise ValueError("no completion")
    if not isinstance(row.get("label"), bool):
        raise ValueError("label must be true (a good answer) or false (a bad one)")
    return prompt, answer, row["label"]


def check_kto(data_dir: Path | str) -> dict[str, Any]:
    good = bad = 0
    problems: list[str] = []
    try:
        lines = (Path(data_dir) / "train.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return {"good": 0, "bad": 0, "problems": ["train.jsonl cannot be read"]}
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            _, _, label = kto_row(json.loads(line))
            good, bad = good + label, bad + (not label)
        except ValueError as exc:
            if len(problems) < MAX_PROBLEMS:
                problems.append(f"line {number}: {str(exc).splitlines()[0][:120]}")
    if not good or not bad:
        problems.append(f"KTO needs good and bad answers ({good} good, {bad} bad)")
    return {"good": good, "bad": bad, "problems": problems}


def _log_odds(mean_logp: float) -> float:
    return mean_logp - math.log1p(-math.exp(mean_logp))


def orpo_value(chosen_mean_logp: float, rejected_mean_logp: float, chosen_nll: float,
               lam: float = DEFAULT_ORPO_LAMBDA) -> float:
    ratio = _log_odds(chosen_mean_logp) - _log_odds(rejected_mean_logp)
    return chosen_nll + lam * math.log1p(math.exp(-ratio))


def kto_value(log_ratio: float, reference_point: float, good: bool, beta: float = DEFAULT_KTO_BETA) -> float:
    margin = beta * ((log_ratio - reference_point) if good else (reference_point - log_ratio))
    return 1 - 1 / (1 + math.exp(-margin))


def simpo_value(chosen_mean_logp: float, rejected_mean_logp: float, beta: float = DEFAULT_SIMPO_BETA,
                gamma: float = DEFAULT_SIMPO_GAMMA) -> float:
    margin = beta * (chosen_mean_logp - rejected_mean_logp) - gamma
    return math.log1p(math.exp(-margin))


# ----------------------------------------------------------------------------------------- in the training Python

def _answer_stats(model: Any, inputs: dict, torch: Any) -> tuple[Any, Any]:
    """(sum, mean) of the answer tokens' log-probabilities per sequence."""
    logits = model(input_ids=inputs["input_ids"], attention_mask=inputs["attention_mask"]).logits[:, :-1]
    targets = inputs["input_ids"][:, 1:]
    mask = inputs["answer_mask"][:, 1:].float()
    picked = torch.gather(logits.float().log_softmax(-1), 2, targets.unsqueeze(-1)).squeeze(-1)
    total = (picked * mask).sum(-1)
    return total, total / mask.sum(-1).clamp(min=1)


def orpo_loss(model: Any, inputs: dict, lam: float, torch: Any) -> tuple[Any, dict[str, float]]:
    half = inputs["input_ids"].shape[0] // 2
    _, mean = _answer_stats(model, inputs, torch)
    chosen, rejected = mean[:half], mean[half:]
    log_odds = (chosen - rejected) - (torch.log1p(-chosen.exp().clamp(max=1 - 1e-6))
                                      - torch.log1p(-rejected.exp().clamp(max=1 - 1e-6)))
    ratio = torch.nn.functional.logsigmoid(log_odds)
    loss = (-chosen - lam * ratio).mean()
    chosen, log_odds = chosen.detach(), log_odds.detach()
    return loss, {"orpo/nll": float(-chosen.mean()), "orpo/log_odds": float(log_odds.mean()),
                  "rewards/accuracy": float((log_odds > 0).float().mean())}


def simpo_loss(model: Any, inputs: dict, beta: float, gamma: float, torch: Any) -> tuple[Any, dict[str, float]]:
    half = inputs["input_ids"].shape[0] // 2
    _, mean = _answer_stats(model, inputs, torch)
    chosen, rejected = beta * mean[:half], beta * mean[half:]
    loss = -torch.nn.functional.logsigmoid(chosen - rejected - gamma).mean()
    chosen, rejected = chosen.detach(), rejected.detach()
    return loss, {"rewards/chosen": float(chosen.mean()), "rewards/rejected": float(rejected.mean()),
                  "rewards/accuracy": float((chosen > rejected).float().mean()),
                  "rewards/margin": float((chosen - rejected).mean())}


def encode_kto(rows: list[dict], tokenizer: Any, seq_len: int) -> list[dict]:
    def render(messages: list[dict], generation: bool) -> list[int]:
        out = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=generation)
        return list(out["input_ids"] if hasattr(out, "keys") else out)

    items = []
    for row in rows:
        try:
            prompt, answer, good = kto_row(row)
        except ValueError:
            continue
        encoded = _answer(prompt, answer, render, seq_len)
        if encoded is not None:
            items.append({"ids": encoded[0], "mask": encoded[1], "good": good})
    return items


def collate_kto(batch: list[dict], pad: int, torch: Any) -> dict:
    width = max(len(item["ids"]) for item in batch)
    return {"input_ids": torch.tensor([item["ids"] + [pad] * (width - len(item["ids"])) for item in batch]),
            "attention_mask": torch.tensor([[1] * len(item["ids"]) + [0] * (width - len(item["ids"])) for item in batch]),
            "answer_mask": torch.tensor([item["mask"] + [0] * (width - len(item["mask"])) for item in batch]),
            "good": torch.tensor([item["good"] for item in batch]),
            **({"reference": torch.tensor([item["reference"] for item in batch])} if "reference" in batch[0] else {})}


def kto_loss(model: Any, inputs: dict, beta: float, torch: Any) -> tuple[Any, dict[str, float]]:
    policy, _ = _answer_stats(model, inputs, torch)
    reference = inputs.get("reference")                       # FEAT-14: computed once before a full fine-tuning
    if reference is None:
        with torch.no_grad(), model.disable_adapter():
            reference, _ = _answer_stats(model, inputs, torch)
    ratio = policy - reference
    point = ratio.detach().mean().clamp(min=0)
    good = inputs["good"].bool()
    margin = torch.where(good, ratio - point, point - ratio)
    loss = (1 - torch.sigmoid(beta * margin)).mean()
    ratio = ratio.detach()
    return loss, {"kto/reference_point": float(point), "kto/good_ratio": float(ratio[good].mean()) if good.any() else 0.0,
                  "kto/bad_ratio": float(ratio[~good].mean()) if (~good).any() else 0.0}


__all__ = ["check_kto", "collate_kto", "encode_kto", "kto_loss", "kto_row", "kto_value", "orpo_loss", "orpo_value",
           "simpo_loss", "simpo_value"]
