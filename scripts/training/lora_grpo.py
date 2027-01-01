"""
FEAT-11: GRPO (Shao et al., 2024, DeepSeekMath) with verifiable rewards, without TRL: for each prompt the model writes
a group of answers, each answer is scored by a check that needs no judge model, and the answers better than their
group's mean are made more likely, the worse ones less likely (the advantage: (reward - group mean) / group std).

Data (train.jsonl, validation.jsonl optional): {"prompt" | "messages", "reward": a check or a list of checks (the
mean of their scores)}. The checks, each a score from 0 to 1:

  {"kind": "json", "required": ["name", ...]}       the answer (or its last ```json block) is a JSON object that has
                                                    these keys
  {"kind": "answer", "expected": "42"}              the final answer (\\boxed{..}, "Answer: ..", else the last line)
                                                    equals it; numbers compared as numbers
  {"kind": "regex", "pattern": "..."}               the pattern is found (Python re, at most 300 characters)
  {"kind": "contains", "all": [...], "none": [...]}  every text of all is in the answer and none of none
  {"kind": "python_tests", "tests": ["assert f(2) == 4", ...]}   the answer's last ```python block (else the whole
                                                    answer) runs, then each test: the share that passes; inside
                                                    bubblewrap without network, a home or a /tmp of the computer,
                                                    with memory, CPU and file-size limits (refused without bwrap)

The objective (one optimizer step per group, so the clipped ratio of PPO is 1 and drops out): the token-level mean of
-(advantage x log p(token)) over every answer token of the batch, plus beta x the KL to the reference (k3 estimator;
the reference is the model with the adapter off; a full fine-tuning has none and trains with beta 0). The validation
loss is 1 - the mean reward of one greedy answer per prompt (lower is better, as for every other objective).

Pure (the engine and the tests read them): task_of, check_data, score, final_answer, code_of, advantages,
adjust_plan, max_new. In the training Python: encode_prompts, collate_prompts, grpo_loss. The answers are written by
transformers' generate (as before), or by a vLLM / llama-server on the adapter of the step (grpo_rollout.py,
mlresearch.training_grpo_rollout, off until its GPU run).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Callable

from engine.core.answer_checks import (KINDS, checked as _check, code_of, final_answer, run_python_tests,  # noqa: F401
                                       sandbox_available, sandbox_command, score, scores)

GENERATIONS = 4                       # answers per prompt (the group)
KL_BETA = 0.04
LEARNING_RATE = 5e-6
MAX_NEW_TOKENS = 512
PROMPTS_PER_STEP = 4
MAX_PROBLEMS = 5


# --------------------------------------------------------------------------- #
# The data
# --------------------------------------------------------------------------- #

def task_of(row: Any) -> tuple[list[dict], list[dict]]:
    """(the prompt's messages, its reward checks); ValueError with the reason."""
    if not isinstance(row, dict):
        raise ValueError("not a JSON object")
    prompt = row.get("prompt", row.get("messages"))
    if isinstance(prompt, str):
        prompt = [{"role": "user", "content": prompt}]
    if not isinstance(prompt, list) or not prompt or not isinstance(prompt[-1], dict) \
            or prompt[-1].get("role") == "assistant":
        raise ValueError("no prompt (a text, or messages ending with the user's)")
    checks = row.get("reward")
    checks = checks if isinstance(checks, list) else [checks]
    if not checks or checks == [None]:
        raise ValueError("no reward check")
    return prompt, [_check(check) for check in checks]


def check_data(data_dir: Path | str) -> dict[str, Any]:
    """The planner's check: {"prompts", "kinds", "problems"} (problems empty = trainable)."""
    path = Path(data_dir) / "train.jsonl"
    report: dict[str, Any] = {"prompts": 0, "kinds": [], "problems": []}
    if not path.is_file():
        report["problems"].append(f"{path} is missing")
        return report
    kinds: set[str] = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            _, checks = task_of(json.loads(line))
        except (ValueError, json.JSONDecodeError) as exc:
            if len(report["problems"]) < MAX_PROBLEMS:
                report["problems"].append(f"line {number}: {exc}")
            continue
        report["prompts"] += 1
        kinds.update(check["kind"] for check in checks)
    report["kinds"] = sorted(kinds)
    if not report["prompts"] and not report["problems"]:
        report["problems"].append("no prompt with a reward check")
    if "python_tests" in kinds and not sandbox_available():
        report["problems"].append("python_tests runs the model's code: it needs bubblewrap (bwrap), not found")
    return report


# --------------------------------------------------------------------------- #
# The rewards
# --------------------------------------------------------------------------- #

def advantages(rewards: list[float], group: int) -> list[float]:
    """(reward - group mean) / (group std + 1e-4); a group whose answers all score the same teaches nothing (0)."""
    out = []
    for start in range(0, len(rewards), group):
        chunk = rewards[start:start + group]
        mean = sum(chunk) / len(chunk)
        std = math.sqrt(sum((value - mean) ** 2 for value in chunk) / max(1, len(chunk) - 1))
        out += [0.0 if std < 1e-9 else (value - mean) / (std + 1e-4) for value in chunk]
    return out


def max_new(plan: dict) -> int:
    """The answer length the plan chose (half the sequence, at most MAX_NEW_TOKENS), also for an older plan.json."""
    return int(plan.get("grpo_max_new") or min(MAX_NEW_TOKENS, max(16, int(plan.get("seq_len") or 1024) // 2)))


def adjust_plan(plan: dict, full: bool = False, rollout: str = "off") -> dict:
    """The planner chose batch x seq_len for one forward pass: GRPO fills it with groups of answers; the answers come
    from `rollout` (grpo_rollout.py: off = transformers, vllm, llama_server; a full fine-tuning keeps off)."""
    from grpo_rollout import plan_choice

    sequences = max(1, int(plan.get("batch_size") or 1))
    prompts = max(1, sequences // GENERATIONS)
    backend, note = plan_choice(rollout, full)
    adjusted = dict(plan)
    adjusted.update(batch_size=prompts, grad_accum=max(1, math.ceil(PROMPTS_PER_STEP / prompts)),
                    learning_rate=LEARNING_RATE, packing=False, chunked_loss=False, grpo_generations=GENERATIONS,
                    grpo_max_new=max_new({"seq_len": plan.get("seq_len")}), grpo_beta=0.0 if full else KL_BETA,
                    grpo_rollout=backend, grpo_rollout_note=note)
    return adjusted


# ----------------------------------------------------------------------------------------- in the training Python

def encode_prompts(rows: list[dict], tokenizer: Any, seq_len: int, max_new: int) -> list[dict]:
    items, skipped = [], 0
    for row in rows:
        try:
            prompt, checks = task_of(row)
        except ValueError:
            skipped += 1
            continue
        out = tokenizer.apply_chat_template(prompt, tokenize=True, add_generation_prompt=True)
        ids = list(out["input_ids"] if hasattr(out, "keys") else out)
        room = max(8, seq_len - max_new)
        items.append({"prompt_ids": ids[-room:], "checks": checks})
    if skipped:
        print(f"GRPO: {skipped} rows skipped (no prompt or no reward check)", flush=True)
    return items


def collate_prompts(batch: list[dict], pad: int, torch: Any) -> dict:
    """Left-padded prompts (generation continues at the right edge) and their checks."""
    width = max(len(item["prompt_ids"]) for item in batch)
    return {"input_ids": torch.tensor([[pad] * (width - len(i["prompt_ids"])) + i["prompt_ids"] for i in batch]),
            "attention_mask": torch.tensor([[0] * (width - len(i["prompt_ids"])) + [1] * len(i["prompt_ids"])
                                            for i in batch]),
            "checks": [item["checks"] for item in batch]}


def _completion_mask(completions: Any, eos: set[int], torch: Any) -> Any:
    """1 up to and including the first end-of-sequence token of each answer."""
    is_end = torch.zeros_like(completions, dtype=torch.bool)
    for token in eos:
        is_end |= completions == token
    after = torch.cumsum(is_end.int(), dim=1) - is_end.int()           # ends before this position
    return (after == 0).int()


def _token_logps(model: Any, ids: Any, mask: Any, start: int, torch: Any) -> Any:
    """Each answer token's log-probability; the positions skip the left padding, as generate() counted them."""
    positions = (mask.long().cumsum(-1) - 1).clamp(min=0)
    logits = model(input_ids=ids, attention_mask=mask, position_ids=positions).logits[:, start - 1:-1]
    return torch.gather(logits.float().log_softmax(-1), 2, ids[:, start:].unsqueeze(-1)).squeeze(-1)


def grpo_loss(model: Any, inputs: dict, tokenizer: Any, plan: dict, torch: Any,
              runner: Callable[[str, list[str]], float] = run_python_tests) -> tuple[Any, dict[str, float]]:
    """The GRPO loss of one batch of prompts (training), or 1 - the mean reward of greedy answers (evaluation)."""
    from grpo_rollout import rollout_of

    training = model.training
    group = int(plan.get("grpo_generations") or GENERATIONS) if training else 1
    beta = float(plan.get("grpo_beta", KL_BETA))
    configured = getattr(getattr(model, "generation_config", None), "eos_token_id", None)
    eos = {tokenizer.eos_token_id, *(configured if isinstance(configured, list) else [configured])} - {None}
    prompt_ids = inputs["input_ids"].repeat_interleave(group, dim=0)
    prompt_mask = inputs["attention_mask"].repeat_interleave(group, dim=0)
    rollout = rollout_of(plan)                       # transformers (off), or a server on this step's adapter
    model.eval()
    with torch.no_grad():
        generated = rollout.generate(model, prompt_ids, prompt_mask, plan, training, tokenizer, eos, torch,
                                     max_new(plan))
    model.train(training)
    start = prompt_ids.shape[1]
    completions = generated[:, start:]
    answer_mask = _completion_mask(completions, eos, torch)
    texts = tokenizer.batch_decode(completions * answer_mask + tokenizer.pad_token_id * (1 - answer_mask),
                                   skip_special_tokens=True)
    checks = [checks for checks in inputs["checks"] for _ in range(group)]
    rewards = scores(checks, texts, runner)
    reward_mean = sum(rewards) / len(rewards)
    lengths = answer_mask.sum(-1).float()
    metrics = {"grpo/reward": reward_mean, "grpo/answer_tokens": float(lengths.mean()), "tokens": int(lengths.sum())}
    if getattr(rollout, "server", False):
        metrics["grpo/server_answers"] = 0.0 if rollout.failed else 1.0
    if not training:
        return torch.tensor(1.0 - reward_mean, device=generated.device), metrics
    advantage = torch.tensor(advantages(rewards, group), device=generated.device, dtype=torch.float32)
    full_mask = torch.cat([prompt_mask, answer_mask], dim=1)
    logps = _token_logps(model, generated, full_mask, start, torch)
    weights = answer_mask.float()
    per_token = -(torch.exp(logps - logps.detach()) * advantage.unsqueeze(1))
    if beta > 0 and hasattr(model, "disable_adapter"):
        with torch.no_grad(), model.disable_adapter():
            reference = _token_logps(model, generated, full_mask, start, torch)
        gap = reference - logps
        kl = torch.exp(gap) - gap - 1
        per_token = per_token + beta * kl
        metrics["grpo/kl"] = float((kl.detach() * weights).sum() / weights.sum().clamp(min=1))
    loss = (per_token * weights).sum() / weights.sum().clamp(min=1)
    flat = sum(1 for index in range(0, len(rewards), group)
               if max(rewards[index:index + group]) == min(rewards[index:index + group]))
    metrics["grpo/flat_groups"] = flat / max(1, len(rewards) // group)
    return loss, metrics


__all__ = ["GENERATIONS", "adjust_plan", "advantages", "check_data", "code_of", "collate_prompts", "encode_prompts",
           "final_answer", "grpo_loss", "max_new", "run_python_tests", "sandbox_command", "score", "scores", "task_of"]
