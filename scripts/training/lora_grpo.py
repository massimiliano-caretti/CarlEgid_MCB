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
adjust_plan. In the training Python: encode_prompts, collate_prompts, grpo_loss.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

GENERATIONS = 4                       # answers per prompt (the group)
KL_BETA = 0.04
LEARNING_RATE = 5e-6
MAX_NEW_TOKENS = 512
PROMPTS_PER_STEP = 4
KINDS = ("json", "answer", "regex", "contains", "python_tests")
MAX_PATTERN = 300
MAX_TESTS = 50
TEST_TIMEOUT_S = 10
TEST_MEMORY = 1 << 30                 # bytes of address space for the answer's code
MAX_PROBLEMS = 5
_BOXED = re.compile(r"\\boxed\{([^{}]*)\}")
_ANSWER = re.compile(r"(?im)^\s*(?:final\s+)?answer\s*[:=]\s*(.+?)\s*$")
_FENCE = re.compile(r"```([A-Za-z0-9_+-]*)\s*\n(.*?)```", re.S)
_NUMBER = re.compile(r"^[-+]?(?:\d+(?:,\d{3})*|\d*)(?:\.\d+)?(?:[eE][-+]?\d+)?$")
MARK = "__carlegid_grpo__"


# --------------------------------------------------------------------------- #
# The data
# --------------------------------------------------------------------------- #

def _check(spec: Any) -> dict:
    if not isinstance(spec, dict) or spec.get("kind") not in KINDS:
        raise ValueError(f"a reward check needs a kind: {', '.join(KINDS)}")
    kind = spec["kind"]
    if kind == "json" and not isinstance(spec.get("required", []), list):
        raise ValueError("json: required is a list of key names")
    if kind == "answer" and not str(spec.get("expected", "")).strip():
        raise ValueError("answer: expected is missing")
    if kind == "regex":
        pattern = str(spec.get("pattern") or "")
        if not pattern or len(pattern) > MAX_PATTERN:
            raise ValueError(f"regex: a pattern of 1 to {MAX_PATTERN} characters")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"regex: {exc}") from None
    if kind == "contains" and not (spec.get("all") or spec.get("none")):
        raise ValueError("contains: all or none lists the texts")
    if kind == "python_tests":
        tests = spec.get("tests")
        tests = [tests] if isinstance(tests, str) else tests
        if not isinstance(tests, list) or not tests or len(tests) > MAX_TESTS or not all(isinstance(t, str) for t in tests):
            raise ValueError(f"python_tests: tests is 1 to {MAX_TESTS} pieces of Python")
        spec = {**spec, "tests": tests}
    return spec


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


def sandbox_available() -> bool:
    return shutil.which("bwrap") is not None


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

def final_answer(text: str) -> str:
    boxed = _BOXED.findall(text)
    if boxed:
        return boxed[-1].strip()
    stated = _ANSWER.findall(text)
    if stated:
        return stated[-1].strip()
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    return lines[-1] if lines else ""


def _number(text: str) -> float | None:
    cleaned = text.strip().strip("$€%. ").replace(" ", "")
    if not cleaned or not _NUMBER.match(cleaned):
        return None
    try:
        return float(cleaned.replace(",", ""))
    except ValueError:
        return None


def _same_answer(found: str, expected: str) -> bool:
    a, b = _number(found), _number(expected)
    if a is not None and b is not None:
        return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-9)
    normal = lambda text: re.sub(r"\s+", " ", text.strip().strip(".").lower())   # noqa: E731
    return normal(found) == normal(expected)


def code_of(text: str, languages: tuple[str, ...] = ("python", "py", "")) -> str:
    blocks = [body for language, body in _FENCE.findall(text) if language.lower() in languages]
    return blocks[-1] if blocks else text


def _json_score(text: str, required: list) -> float:
    candidate = code_of(text, ("json", "")).strip()
    try:
        value = json.loads(candidate)
    except ValueError:
        return 0.0
    if not isinstance(value, dict):
        return 0.0
    return 1.0 if all(key in value for key in required) else 0.5


HARNESS = '''
import json, resource, sys
for limit, value in ((resource.RLIMIT_AS, {memory}), (resource.RLIMIT_CPU, {cpu}), (resource.RLIMIT_FSIZE, 1 << 24)):
    resource.setrlimit(limit, (value, value))
code, tests = json.loads(sys.stdin.read())
space = {{"__name__": "__main__"}}
passed = 0
try:
    exec(compile(code, "<answer>", "exec"), space)
    for test in tests:
        try:
            exec(compile(test, "<test>", "exec"), space)
            passed += 1
        except BaseException:
            pass
except BaseException:
    pass
print("{mark}" + json.dumps(passed))
'''


def sandbox_command(python: str = "") -> list[str] | None:
    """bubblewrap around the training Python: no network, an empty home and /tmp, the root read-only."""
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        return None
    prefix = os.path.realpath(sys.prefix)
    python = os.path.realpath(python or sys.executable)          # an environment linked from the home is hidden
    return [bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
            "--tmpfs", os.path.realpath(Path.home()), "--ro-bind", prefix, prefix, "--unshare-all",
            "--die-with-parent", "--new-session", "--chdir", "/tmp", "--clearenv", "--setenv", "PATH", "/usr/bin:/bin",
            python, "-I", "-c", HARNESS.format(memory=TEST_MEMORY, cpu=TEST_TIMEOUT_S, mark=MARK)]


def run_python_tests(code: str, tests: list[str], command: list[str] | None = None) -> float:
    """The share of the tests that pass after the answer's code (0 when it cannot run)."""
    command = command if command is not None else sandbox_command()
    if command is None:
        return 0.0
    try:
        done = subprocess.run(command, input=json.dumps([code, tests]), capture_output=True, text=True,
                              timeout=TEST_TIMEOUT_S + 5)
    except (OSError, subprocess.TimeoutExpired):
        return 0.0
    line = next((row for row in reversed(done.stdout.splitlines()) if row.startswith(MARK)), "")
    try:
        return min(1.0, int(line[len(MARK):]) / max(1, len(tests)))
    except ValueError:
        return 0.0


def score(checks: list[dict], text: str, runner: Callable[[str, list[str]], float] = run_python_tests) -> float:
    """The mean of the checks' scores for one answer."""
    total = 0.0
    for check in checks:
        kind = check["kind"]
        if kind == "json":
            total += _json_score(text, list(check.get("required") or []))
        elif kind == "answer":
            total += float(_same_answer(final_answer(text), str(check["expected"])))
        elif kind == "regex":
            total += float(re.search(check["pattern"], text) is not None)
        elif kind == "contains":
            lowered = text.lower()
            ok = all(str(item).lower() in lowered for item in check.get("all") or []) and \
                not any(str(item).lower() in lowered for item in check.get("none") or [])
            total += float(ok)
        else:
            total += runner(code_of(text), list(check["tests"]))
    return total / max(1, len(checks))


def scores(checks: list[list[dict]], texts: list[str], runner: Callable[[str, list[str]], float] = run_python_tests,
           workers: int = 8) -> list[float]:
    """Every answer scored, the code checks side by side (a subprocess each)."""
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return list(pool.map(lambda pair: score(pair[0], pair[1], runner), zip(checks, texts)))


def advantages(rewards: list[float], group: int) -> list[float]:
    """(reward - group mean) / (group std + 1e-4); a group whose answers all score the same teaches nothing (0)."""
    out = []
    for start in range(0, len(rewards), group):
        chunk = rewards[start:start + group]
        mean = sum(chunk) / len(chunk)
        std = math.sqrt(sum((value - mean) ** 2 for value in chunk) / max(1, len(chunk) - 1))
        out += [0.0 if std < 1e-9 else (value - mean) / (std + 1e-4) for value in chunk]
    return out


def adjust_plan(plan: dict, full: bool = False) -> dict:
    """The planner chose batch x seq_len for one forward pass: GRPO fills it with groups of answers."""
    sequences = max(1, int(plan.get("batch_size") or 1))
    prompts = max(1, sequences // GENERATIONS)
    adjusted = dict(plan)
    adjusted.update(batch_size=prompts, grad_accum=max(1, math.ceil(PROMPTS_PER_STEP / prompts)),
                    learning_rate=LEARNING_RATE, packing=False, chunked_loss=False, grpo_generations=GENERATIONS,
                    grpo_max_new=min(MAX_NEW_TOKENS, max(16, int(plan.get("seq_len") or 1024) // 2)),
                    grpo_beta=0.0 if full else KL_BETA)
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
    training = model.training
    group = int(plan.get("grpo_generations") or GENERATIONS) if training else 1
    beta = float(plan.get("grpo_beta", KL_BETA))
    configured = getattr(getattr(model, "generation_config", None), "eos_token_id", None)
    eos = {tokenizer.eos_token_id, *(configured if isinstance(configured, list) else [configured])} - {None}
    prompt_ids = inputs["input_ids"].repeat_interleave(group, dim=0)
    prompt_mask = inputs["attention_mask"].repeat_interleave(group, dim=0)
    model.eval()
    with torch.no_grad():
        sampling = {"do_sample": True, "temperature": 1.0, "top_p": 1.0} if training else {"do_sample": False}
        generated = model.generate(input_ids=prompt_ids, attention_mask=prompt_mask, use_cache=True,
                                   max_new_tokens=int(plan.get("grpo_max_new") or MAX_NEW_TOKENS),
                                   pad_token_id=tokenizer.pad_token_id, **sampling)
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
           "final_answer", "grpo_loss", "run_python_tests", "sandbox_command", "score", "scores", "task_of"]
