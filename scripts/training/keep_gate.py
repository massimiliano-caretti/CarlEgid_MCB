"""
I213 E4 (D117): keep a tuned model only if it is better than its base. Advisory only: the verdict goes to
<run>/keep_gate.json (and lora_report.keep_gate_lines prints it); no model, adapter or file is ever deleted.

Three legs, each compared on the SAME items for the base and the tuned model:

  holdout       the frozen evaluation set (frozen_holdout.py, read only, never trained on): per example the mean
                token loss of the assistant turns under the base (adapter switched off) and the tuned model, one load
                in the training Python (--losses). Noise margin: the paired bootstrap interval of the mean
                difference (tuned - base); better / worse only when the interval excludes 0.
  run_eval      scripts/eval/run_eval.py results on the smoke suites (--raw, the two Ollama models; or two result
                files already written): per case passed or not. Better when the tuned model wins more discordant
                cases at exact McNemar p < ALPHA; worse at p < ALPHA OR when it loses WORSE_CASES more cases than it
                wins (a small suite cannot reach p < ALPHA: a drop is caught sooner than a gain).
  coding_bench  optional (a full suite is a long run): two results.jsonl of scripts/bench/run_coding_bench.py, a
                subset run on both; paired_stats.paired_bootstrap's pass_diff interval (by task, repeats together).

The pre-registered rule (verdict()):
  keep          every REQUIRED leg (holdout, run_eval) measured, no measured leg worse, at least one leg better
  reject        any measured leg worse, or every required leg measured and none better (no gain: nothing to keep)
  not measured  a required leg missing and none worse (no frozen set: it needs >= 20 eligible owner chats) - never
                keep

    ~/miniforge3/envs/chatbot_llm/bin/python scripts/training/keep_gate.py --run data/training/lora/<run> \
        --python ~/miniforge3/bin/python --base-ollama qwen3:1.7b --tuned-ollama <exported model>
"""

from __future__ import annotations

import argparse
import json
import math
import random
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parent / "bench"))
GATE_FILE = "keep_gate.json"
DEFAULT_FROZEN = ROOT / "data" / "training" / "frozen_evaluation"
REQUIRED, OPTIONAL = ("holdout", "run_eval"), ("coding_bench",)
ALPHA = 0.05
WORSE_CASES = 2
CONFIDENCE, SAMPLES, SEED = 0.95, 4000, 0
BETTER, WORSE, SAME, NOT_MEASURED = "better", "worse", "no significant difference", "not measured"


def not_measured(reason: str) -> dict:
    return {"status": NOT_MEASURED, "reason": reason}


# --------------------------------------------------------------------------- #
# The legs (pure)
# --------------------------------------------------------------------------- #

def mean_interval(values: list[float], samples: int = SAMPLES, confidence: float = CONFIDENCE,
                  seed: int = SEED) -> tuple[float, float]:
    """Percentile bootstrap interval of the mean (seeded: the same numbers give the same interval)."""
    from paired_stats import percentile
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(values) for _ in values) / len(values) for _ in range(max(200, samples)))
    alpha = (1 - confidence) / 2
    return percentile(means, alpha), percentile(means, 1 - alpha)


def holdout_leg(losses: dict | None) -> dict:
    """losses: {"base": [{"loss", "tokens"}], "tuned": [...]} of the same frozen examples in the same order."""
    if not losses:
        return not_measured("no frozen evaluation set (it is written once there are >= 20 eligible owner chats: "
                            "export_trajectories.py) or its losses were not computed")
    if losses.get("error"):
        return not_measured(f"the losses could not be computed: {losses['error']}")
    base, tuned = losses.get("base") or [], losses.get("tuned") or []
    if not base or len(base) != len(tuned):
        return not_measured("no frozen example scored on both models")
    differences = [t["loss"] - b["loss"] for b, t in zip(base, tuned)]
    lo, hi = mean_interval(differences)
    status = WORSE if lo > 0 else BETTER if hi < 0 else SAME

    def perplexity(rows: list[dict]) -> float:
        tokens = sum(r["tokens"] for r in rows) or 1
        return round(math.exp(sum(r["loss"] * r["tokens"] for r in rows) / tokens), 4)

    return {"status": status, "examples": len(base), "mean_loss_diff": round(sum(differences) / len(differences), 5),
            "diff_lo": round(lo, 5), "diff_hi": round(hi, 5), "perplexity_base": perplexity(base),
            "perplexity_tuned": perplexity(tuned),
            "reason": f"mean loss tuned - base {sum(differences) / len(differences):+.4f} "
                      f"[{lo:+.4f}, {hi:+.4f}] over {len(base)} frozen examples"}


def _passes(record: dict | None) -> dict[str, bool]:
    return {str(r.get("id")): r.get("status") == "PASSED" or r.get("passed") is True
            for r in (record or {}).get("results") or [] if r.get("id") is not None}


def eval_leg(base: dict | None, tuned: dict | None) -> dict:
    """Two run_eval result records (their "results": one row per case with "id" and "status" / "passed")."""
    from paired_stats import mcnemar_exact
    if not base or not tuned:
        return not_measured("no run_eval results of both models (--eval-base / --eval-tuned or --base-ollama / "
                            "--tuned-ollama)")
    left, right = _passes(base), _passes(tuned)
    cases = sorted(set(left) & set(right))
    if not cases:
        return not_measured("the two run_eval results share no case")
    lost = sum(1 for c in cases if left[c] and not right[c])
    won = sum(1 for c in cases if right[c] and not left[c])
    p = mcnemar_exact(lost, won)
    status = WORSE if (lost > won and (p < ALPHA or lost - won >= WORSE_CASES)) else \
        BETTER if (won > lost and p < ALPHA) else SAME
    return {"status": status, "cases": len(cases), "base_passed": sum(left[c] for c in cases),
            "tuned_passed": sum(right[c] for c in cases), "lost": lost, "won": won, "mcnemar_p": round(p, 4),
            "reason": f"{sum(right[c] for c in cases)}/{len(cases)} cases passed tuned vs "
                      f"{sum(left[c] for c in cases)}/{len(cases)} base ({won} won, {lost} lost, p {p:.3f})"}


def bench_units(rows: list[dict]) -> dict:
    """(task, n-th attempt) -> {"passed", "seconds"} of a run_coding_bench results.jsonl (skipped rows left out)."""
    units, seen = {}, {}
    for row in rows:
        if row.get("skipped") or not row.get("task"):
            continue
        number = seen[row["task"]] = seen.get(row["task"], -1) + 1
        units[(row["task"], number)] = {"passed": bool(row.get("passed")), "seconds": float(row.get("seconds") or 0)}
    return units


def bench_leg(base_rows: list[dict] | None, tuned_rows: list[dict] | None) -> dict:
    if base_rows is None or tuned_rows is None:
        return not_measured("optional: no coding-bench results given (--bench-base / --bench-tuned)")
    from paired_stats import paired_bootstrap, verdict_of
    a, b = bench_units(base_rows), bench_units(tuned_rows)
    stats = paired_bootstrap(a, b, SAMPLES, CONFIDENCE, SEED)
    if not stats.get("units"):
        return not_measured("the two coding-bench results share no task")
    verdict = verdict_of(stats.get("pass_diff_lo"), stats.get("pass_diff_hi"), 0.0)
    status = {"better": BETTER, "worse": WORSE}.get(verdict, SAME)
    return {"status": status, "tasks": stats["tasks"], "units": stats["units"], "pass_diff": stats["pass_diff"],
            "pass_diff_lo": stats.get("pass_diff_lo"), "pass_diff_hi": stats.get("pass_diff_hi"),
            "reason": f"pass rate tuned - base {stats['pass_diff']:+.3f} [{stats.get('pass_diff_lo')}, "
                      f"{stats.get('pass_diff_hi')}] over {stats['tasks']} tasks"}


def verdict(legs: dict[str, dict]) -> dict:
    """The pre-registered rule of the module docstring: keep / reject / not measured, with the reasons."""
    worse = [name for name, leg in legs.items() if leg["status"] == WORSE]
    better = [name for name, leg in legs.items() if leg["status"] == BETTER]
    missing = [name for name in REQUIRED if legs.get(name, {}).get("status", NOT_MEASURED) == NOT_MEASURED]
    reasons = [f"{name}: {leg['status']} ({leg.get('reason', '')})" for name, leg in legs.items()]
    if worse:
        return {"verdict": "reject", "why": f"worse on {', '.join(worse)}", "reasons": reasons}
    if missing:
        return {"verdict": "not measured", "why": f"{', '.join(missing)} not measured: never kept without them",
                "reasons": reasons}
    if not better:
        return {"verdict": "reject", "why": "no leg better: nothing gained by keeping it", "reasons": reasons}
    return {"verdict": "keep", "why": f"better on {', '.join(better)}, worse on none", "reasons": reasons}


def gate(losses: dict | None, eval_base: dict | None, eval_tuned: dict | None, bench_base: list | None = None,
         bench_tuned: list | None = None, facts: dict | None = None) -> dict:
    legs = {"holdout": holdout_leg(losses), "run_eval": eval_leg(eval_base, eval_tuned),
            "coding_bench": bench_leg(bench_base, bench_tuned)}
    return {**verdict(legs), "legs": legs, "advisory": True, "rule": {
        "required": list(REQUIRED), "optional": list(OPTIONAL), "alpha": ALPHA, "worse_cases": WORSE_CASES,
        "confidence": CONFIDENCE}, **(facts or {}), "written": time.time()}


def write_gate(run_dir: Path, result: dict) -> Path:
    path = Path(run_dir) / GATE_FILE
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(result, indent=1), encoding="utf-8")
    temporary.replace(path)
    return path


# --------------------------------------------------------------------------- #
# The measurements (a model, Ollama)
# --------------------------------------------------------------------------- #

def losses_child(base_model: str, adapter: str, holdout: Path, seq: int) -> dict:   # pragma: no cover - a model
    """In the training Python: per frozen example, the mean loss of its assistant tokens, base and tuned."""
    import os
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    from lora_worker import encode
    examples = [json.loads(line) for line in Path(holdout).read_text(encoding="utf-8").splitlines() if line.strip()]
    tokenizer = AutoTokenizer.from_pretrained(base_model, local_files_only=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.bfloat16 if device == "cuda" else torch.float32
    model = AutoModelForCausalLM.from_pretrained(base_model, dtype=dtype, local_files_only=True).to(device)
    model = PeftModel.from_pretrained(model, adapter).eval()
    items = encode(examples, tokenizer, seq)

    def score() -> list[dict]:
        rows = []
        with torch.no_grad():
            for item in items:
                ids = torch.tensor([item["input_ids"]], device=device)
                labels = torch.tensor([item["labels"]], device=device)
                loss = model(input_ids=ids, labels=labels).loss
                rows.append({"loss": float(loss), "tokens": int((labels[:, 1:] != -100).sum())})
        return rows

    tuned = score()
    with model.disable_adapter():
        base = score()
    return {"base": base, "tuned": tuned, "examples": len(items), "device": device}


def compute_losses(python: str, base_model: str, adapter: Path, frozen: Path, seq: int) -> dict | None:   # pragma: no cover
    from frozen_holdout import HOLDOUT, FrozenSet
    if FrozenSet.load(frozen) is None:
        return None
    done = subprocess.run([python, str(Path(__file__).resolve()), "--losses", "--base-model", base_model,
                           "--adapter", str(adapter), "--holdout", str(Path(frozen) / HOLDOUT), "--seq", str(seq)],
                          capture_output=True, text=True, cwd=str(ROOT))
    lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
    if done.returncode != 0 or not lines:
        return {"error": (done.stderr.strip().splitlines() or ["no output"])[-1][:300]}
    return json.loads(lines[-1])


def run_eval(model: str, label: str) -> dict | None:              # pragma: no cover - needs Ollama
    """run_eval.py --raw on the smoke suites; its result record (found by its label)."""
    sys.path.insert(0, str(HERE.parent / "eval"))
    done = subprocess.run([sys.executable, str(HERE.parent / "eval" / "run_eval.py"), "--raw", "--suite", "smoke",
                           "--model", model, "--label", label], cwd=str(ROOT))
    if done.returncode not in (0, 1):
        return None
    from run_eval import find_baseline
    found = find_baseline(label)
    return found[1] if found else None


def _read_json(path: str) -> dict | None:
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else None


def _read_jsonl(path: str) -> list | None:
    if not path:
        return None
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:                 # pragma: no cover - models and Ollama
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--run", help="the run folder (plan.json, adapter/): keep_gate.json is written there")
    parser.add_argument("--frozen", default=str(DEFAULT_FROZEN), help="the frozen evaluation set folder (read only)")
    parser.add_argument("--python", default=sys.executable, help="the training Python (torch, peft) for the losses")
    parser.add_argument("--seq", type=int, default=2048)
    parser.add_argument("--eval-base", default="", help="a run_eval result JSON of the base model")
    parser.add_argument("--eval-tuned", default="", help="a run_eval result JSON of the tuned model")
    parser.add_argument("--base-ollama", default="", help="run run_eval --raw --suite smoke on this Ollama model")
    parser.add_argument("--tuned-ollama", default="", help="... and on this one (the exported tuned model)")
    parser.add_argument("--bench-base", default="", help="optional: run_coding_bench results.jsonl of the base")
    parser.add_argument("--bench-tuned", default="", help="optional: run_coding_bench results.jsonl of the tuned")
    parser.add_argument("--losses", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--base-model", help=argparse.SUPPRESS)
    parser.add_argument("--adapter", help=argparse.SUPPRESS)
    parser.add_argument("--holdout", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.losses:
        print(json.dumps(losses_child(args.base_model, args.adapter, Path(args.holdout), args.seq)), flush=True)
        return 0
    if not args.run:
        parser.error("--run is needed")
    run_dir = Path(args.run).expanduser().resolve()
    job = json.loads((run_dir / "plan.json").read_text(encoding="utf-8")) if (run_dir / "plan.json").is_file() else {}
    adapter = run_dir / "adapter"
    losses = None
    if job.get("base_model") and (adapter / "adapter_config.json").is_file():
        from lora_backend_bench import slowdown_c, wait_until_free
        if not wait_until_free(slowdown_c()):                   # the shared GPU: no chat, ComfyUI idle, not hot
            print("The GPU stayed busy: the frozen-set losses are not measured", file=sys.stderr)
        else:
            losses = compute_losses(args.python, job["base_model"], adapter, Path(args.frozen), args.seq)
    eval_base, eval_tuned = _read_json(args.eval_base), _read_json(args.eval_tuned)
    if args.base_ollama and args.tuned_ollama and not (eval_base and eval_tuned):
        stamp = time.strftime("%Y%m%d%H%M%S")
        eval_base = run_eval(args.base_ollama, f"keep-gate-{stamp}-base")
        eval_tuned = run_eval(args.tuned_ollama, f"keep-gate-{stamp}-tuned")
    result = gate(losses, eval_base, eval_tuned, _read_jsonl(args.bench_base), _read_jsonl(args.bench_tuned),
                  {"run": run_dir.name, "frozen": str(args.frozen), "base_model": job.get("base_model")})
    path = write_gate(run_dir, result)
    from lora_report import keep_gate_lines
    print("\n".join(keep_gate_lines(run_dir)))
    print(f"Written: {path} (advisory: nothing is deleted)")
    return 0


__all__ = ["bench_leg", "bench_units", "eval_leg", "gate", "holdout_leg", "mean_interval", "verdict", "write_gate"]


if __name__ == "__main__":
    sys.exit(main())
