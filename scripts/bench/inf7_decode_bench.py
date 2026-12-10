"""
INF-7 / INF-8: the owner's GPU measurement of the PyTorch worker's own decode loop (steering.decode_loop) and of the
INT4 GEMV (steering.decode_int4) on Qwen3-1.7B in NF4. Nothing here runs by itself: the owner starts it when the GPU
is free (it also waits, before every arm, until no chat runs on CarlEgid and ComfyUI is idle: the training benches'
rule, scripts/training/lora_backend_bench.py). Nothing is downloaded: the model folder is read with
local_files_only.

    <training python> scripts/bench/inf7_decode_bench.py --model ~/00_MODELLI_LLM/<Qwen3-1.7B HF folder> \
        --out data/bench/inf7_decode.json            (--dry-run: the plan and the duration estimate only)

One process, one NF4 load (bitsandbytes, double quantisation, bf16 compute: the worker's 4-bit load); per round, in
turn, each arm writes 128 greedy tokens for each of 3 chat prompts after one warm-up answer:
  current    steer_core.generate_tokens: transformers' step, what the worker does today
  own        decode_loop: static KV cache, the whole step in one CUDA graph, bitsandbytes' GEMV called directly
  own_int4   the same loop with the decoder linears in INT4 (made from the folder's 16-bit safetensors), Triton GEMV
Then, teacher-forced on the current arm's tokens, each arm's greedy choice at every position is compared with the
current one's and (the 16-bit model loaded last, then freed) with the bf16 model's. The INT4 kernel is also checked
against its PyTorch reference on every projection shape.

Measured per arm: decode tokens/s (the tokens after the first over their time; the median of prompts x rounds), the
first token's time, the peak VRAM PyTorch allocated, the agreements. Verdicts, fixed before any run (the same as
eval/off_status.yaml):
  INF-7 KEEP  when own's decode tokens/s >= 1.5 x current's and own agrees with current on >= 99 % of the positions;
  INF-8 KEEP  when own_int4's tokens/s >= 1.2 x own's, its agreement with bf16 is at most 2 points below the
              current NF4's, and the kernel is within 1 % (relative) of the reference on every shape;
otherwise DROP (an arm that failed: ERROR). The estimate is printed first; the target is 15 minutes for both items.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEFAULT_OUT = ROOT / "data" / "bench" / "inf7_decode.json"
ARMS = ("current", "own", "own_int4")
PROMPTS = (
    "Explain in a short paragraph how a hash map handles collisions.",
    "Write a Python function that returns the n-th Fibonacci number iteratively, with a docstring.",
    "List five practical tips for writing clear commit messages, one line each.")
SPEEDUP_INF7, SPEEDUP_INF8 = 1.5, 1.2
AGREE_INF7, BF16_SLACK, KERNEL_TOLERANCE = 0.99, 0.02, 0.01
# Seconds, for the estimate (RTX 3070 Laptop 8 GB; tokens/s of the study for current, the targets for the others)
LOAD_S = {"nf4": 45, "int4_build": 60, "graphs": 30, "bf16": 45}
RATE = {"current": 55.0, "own": 100.0, "own_int4": 120.0}
PREFILL_S = 0.6
CAP_MIN = 15


def estimate_s(rounds: int, prompts: int, tokens: int) -> int:
    """GPU seconds of the whole run (loads, warm-ups, timed answers, teacher-forced passes), without the waits."""
    answers = sum((prompts * rounds + 1) * (tokens / RATE[arm] + PREFILL_S) for arm in ARMS)
    forced = prompts * sum(tokens / RATE[arm] + PREFILL_S for arm in ("own", "own_int4")) + prompts * 2
    return int(sum(LOAD_S.values()) + answers + forced)


def plan_lines(args) -> list[str]:
    minutes = estimate_s(args.rounds, len(PROMPTS), args.tokens) / 60
    lines = [f"{len(ARMS)} arms x {len(PROMPTS)} prompts x {args.rounds} rounds, {args.tokens} greedy tokens each, "
             f"then the teacher-forced agreements and the bf16 reference: about {minutes:.0f} minutes of GPU plus "
             f"the waits for a free GPU (target <= {CAP_MIN} minutes for INF-7 and INF-8 together)"]
    for index in range(args.rounds):
        lines.append(f"round {index + 1}: " + ", ".join(ARMS))
    lines.append("then: teacher-forced agreement (own, own_int4 vs current; current, own_int4 vs bf16), "
                 "INT4 kernel vs its reference")
    return lines


def agreement(choices: list[int], reference: list[int]) -> float:
    pairs = list(zip(choices, reference))
    return sum(a == b for a, b in pairs) / len(pairs) if pairs else 0.0


def summarise(rows: list[dict]) -> dict:
    """{arm: {median_tok_s, first_token_s, peak_mb, answers}} from the timed rows."""
    found: dict[str, dict] = {}
    for arm in ARMS:
        mine = [row for row in rows if row["arm"] == arm and not row.get("error")]
        rates = [row["tok_s"] for row in mine if row.get("tok_s")]
        found[arm] = {"median_tok_s": round(statistics.median(rates), 2) if rates else None,
                      "first_token_s": round(statistics.median(r["first_s"] for r in mine), 3) if mine else None,
                      "peak_mb": max((row.get("peak_mb", 0) for row in mine), default=0), "answers": len(mine),
                      "errors": [row["error"] for row in rows if row["arm"] == arm and row.get("error")]}
    return found


def verdicts(arms: dict, agree: dict, kernel: dict) -> dict:
    """The fixed rules of the docstring: {"INF-7": KEEP | DROP | ERROR, "INF-8": ...} with the numbers they read."""
    current, own, int4 = (arms.get(arm, {}).get("median_tok_s") for arm in ARMS)
    out: dict = {}
    if not current or not own:
        out["INF-7"] = "ERROR"
    else:
        keep = own >= SPEEDUP_INF7 * current and agree.get("own_vs_current", 0) >= AGREE_INF7
        out["INF-7"] = "KEEP" if keep else "DROP"
    if not own or not int4 or not kernel:
        out["INF-8"] = "ERROR"
    else:
        quality = agree.get("own_int4_vs_bf16", 0) >= agree.get("current_vs_bf16", 1) - BF16_SLACK
        exact = max(kernel.values()) <= KERNEL_TOLERANCE
        out["INF-8"] = "KEEP" if int4 >= SPEEDUP_INF8 * own and quality and exact else "DROP"
    return out


def table(arms: dict, agree: dict, kernel: dict, verdict: dict) -> list[str]:
    lines = ["arm        decode tok/s  first token s  peak MB  answers"]
    for arm in ARMS:
        row = arms.get(arm, {})
        lines.append(f"{arm:<10} {row.get('median_tok_s') or '-':>12}  {row.get('first_token_s') or '-':>13}  "
                     f"{row.get('peak_mb') or '-':>7}  {row.get('answers', 0):>7}")
    lines.append("agreement: " + ", ".join(f"{k} {v:.4f}" for k, v in agree.items()))
    if kernel:
        lines.append(f"INT4 kernel vs reference, worst relative error: {max(kernel.values()):.2e}")
    lines.append("verdicts: " + ", ".join(f"{k} {v}" for k, v in verdict.items()))
    return lines


# --------------------------------------------------------------------------------------------------------------- #
# The GPU part

def load(model: str, bf16: bool = False):                    # pragma: no cover - needs a GPU and a model
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    tokenizer = AutoTokenizer.from_pretrained(model, local_files_only=True)
    kwargs = {} if bf16 else {"quantization_config": BitsAndBytesConfig(
        load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16)}
    built = AutoModelForCausalLM.from_pretrained(model, dtype=torch.bfloat16, device_map={"": "cuda"},
                                                 local_files_only=True, **kwargs)
    return built.eval(), tokenizer


def timed_answer(arm: str, model, runner, ids: list[int], tokens: int) -> dict:   # pragma: no cover - needs a GPU
    import torch
    from engine.llm.activation_steering import decode_loop
    from engine.llm.activation_steering import steer_core as core
    controller = core.ScaleController(0.0, 0.0)
    options = core.SamplingOptions(temperature=0, max_new_tokens=tokens)
    torch.cuda.synchronize()
    torch.cuda.reset_peak_memory_stats()
    stream = core.generate_tokens(model, ids, controller, options) if arm == "current" else \
        decode_loop.generate_tokens(runner, ids, controller, options)
    started = time.perf_counter()
    out, first = [], 0.0
    for token, _, _ in stream:                               # each token is read back: the clock sees the GPU
        out.append(token)
        if len(out) == 1:
            first = time.perf_counter()
    ended = time.perf_counter()
    rate = (len(out) - 1) / (ended - first) if len(out) > 1 and ended > first else 0.0
    return {"arm": arm, "tokens": out, "first_s": round(first - started, 4), "tok_s": round(rate, 2),
            "peak_mb": int(torch.cuda.max_memory_allocated() / 2 ** 20)}


def forced_choices(runner, ids: list[int], forced: list[int]) -> list[int]:   # pragma: no cover - needs a GPU
    import torch
    with torch.inference_mode():
        choices = [int(runner.prefill(ids)[0].argmax())]
        for index, token in enumerate(forced[:-1]):
            choices.append(int(runner.step(token, len(ids) + index)[0].argmax()))
    return choices


def kernel_errors(runner) -> dict:                           # pragma: no cover - needs a GPU
    import torch
    from engine.llm.activation_steering import int4_gemv
    errors = {}
    layer = runner.layers[0]
    for name in ("q", "k", "v", "o", "gate", "up", "down"):
        weight = getattr(getattr(layer, name), "int4", None)
        if weight is None:
            continue
        x = torch.randn((1, 1, weight.k), dtype=torch.bfloat16, device="cuda")
        got, expected = int4_gemv.gemv(x, weight).float(), int4_gemv.reference(x, weight).float()
        errors[f"{weight.n}x{weight.k}"] = float((got - expected).norm() / expected.norm().clamp_min(1e-6))
    return errors


def measure(args) -> int:                                    # pragma: no cover - needs a GPU and a model
    import torch
    sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "training")]
    from lora_backend_bench import slowdown_c, wait_until_free
    from engine.llm.activation_steering import decode_linears, decode_loop
    from engine.llm.activation_steering import steer_core as core
    os.environ["HF_HUB_OFFLINE"] = "1"
    limit_c = slowdown_c()
    if not wait_until_free(limit_c, args.cool_c):
        return 1
    model, tokenizer = load(args.model)
    prompts = [core.render_prompt(tokenizer, [{"role": "user", "content": text}], enable_thinking=False)[0]
               for text in PROMPTS]
    runners: dict = {"current": None}
    for arm, int4 in (("own", False), ("own_int4", True)):
        try:
            source = decode_linears.WeightSource(args.model) if int4 else None
            with torch.inference_mode():
                runners[arm] = decode_loop.DecodeRunner(model, source=source)
        except Exception as exc:                             # noqa: BLE001 - written as the arm's error
            runners[arm] = exc
    rows = []
    for round_index in range(args.rounds):
        for arm in ARMS:
            if not wait_until_free(limit_c, args.cool_c):
                break
            runner = runners[arm]
            if isinstance(runner, Exception):
                rows.append({"arm": arm, "round": round_index, "error": f"{type(runner).__name__}: {runner}"})
                continue
            try:
                timed_answer(arm, model, runner, prompts[0], args.tokens)               # warm-up (and capture)
                for index, ids in enumerate(prompts):
                    row = timed_answer(arm, model, runner, ids, args.tokens)
                    rows.append({**row, "round": round_index, "prompt": index})
                    print(json.dumps({k: v for k, v in rows[-1].items() if k != "tokens"}), flush=True)
            except Exception as exc:                         # noqa: BLE001
                rows.append({"arm": arm, "round": round_index, "error": f"{type(exc).__name__}: {exc}"})
    reference = {row["prompt"]: row["tokens"] for row in rows if row["arm"] == "current" and "tokens" in row}
    agree, choices = {}, {}
    for arm in ("own", "own_int4"):
        if isinstance(runners[arm], decode_loop.DecodeRunner) and reference:
            choices[arm] = {i: forced_choices(runners[arm], prompts[i], reference[i]) for i in reference}
            agree[f"{arm}_vs_current"] = agreement(sum(choices[arm].values(), []), sum(reference.values(), []))
    kernel = kernel_errors(runners["own_int4"]) if isinstance(runners["own_int4"], decode_loop.DecodeRunner) else {}
    used = dict(runners["own_int4"].source.used) if isinstance(runners["own_int4"], decode_loop.DecodeRunner) else {}
    runners.clear()
    del model
    torch.cuda.empty_cache()
    if reference and not args.no_bf16:
        bf16, _ = load(args.model, bf16=True)
        with torch.inference_mode():
            truth = {}
            for i, forced in reference.items():
                ids = torch.tensor([prompts[i] + forced[:-1]], device="cuda")
                truth[i] = bf16(input_ids=ids).logits[0, len(prompts[i]) - 1:].argmax(-1).tolist()
        flat = sum(truth.values(), [])
        agree["current_vs_bf16"] = agreement(sum(reference.values(), []), flat)
        if "own_int4" in choices:
            agree["own_int4_vs_bf16"] = agreement(sum(choices["own_int4"].values(), []), flat)
    arms = summarise(rows)
    verdict = verdicts(arms, agree, kernel)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    setup = {"rounds": args.rounds, "tokens": args.tokens, "prompts": len(PROMPTS), "int4_from": used,
             "gpu": torch.cuda.get_device_name(0), "torch": torch.__version__}
    out.write_text(json.dumps({"model": Path(args.model).name, "setup": setup, "arms": arms, "agreement": agree,
                               "kernel_error": kernel, "verdicts": verdict,
                               "rows": [{k: v for k, v in row.items() if k != "tokens"} for row in rows]},
                              indent=1), encoding="utf-8")
    print("\n".join(table(arms, agree, kernel, verdict)), flush=True)
    return 0 if "ERROR" not in verdict.values() else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", default="", help="the local Qwen3-1.7B Hugging Face folder (never downloaded)")
    parser.add_argument("--tokens", type=int, default=128, help="greedy tokens per answer")
    parser.add_argument("--rounds", type=int, default=2, help="every arm this many times, in turn")
    parser.add_argument("--cool-c", type=int, default=65, help="wait for the GPU this cool before each arm")
    parser.add_argument("--no-bf16", action="store_true", help="skip the bf16 reference (INF-8 then reads ERROR)")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--dry-run", action="store_true", help="print the plan and the estimate, run nothing")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    print("\n".join(plan_lines(args)), flush=True)
    if args.dry_run:
        return 0
    if not args.model or not (Path(args.model).expanduser() / "config.json").is_file():
        print("--model: a local Hugging Face folder with config.json is needed", file=sys.stderr)
        return 2
    args.model = str(Path(args.model).expanduser())
    return measure(args)                                     # pragma: no cover - needs a GPU


if __name__ == "__main__":
    sys.exit(main())
