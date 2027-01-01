"""
INF-9: the decode-speed run of steering.nf4_keep_bf16 (eval/off_status.yaml: "the decode-speed run of plain NF4
against vproj_downproj on Qwen3-1.7B shows a slowdown of 10% or less"). Two NF4 loads of the same local folder, one
after the other, through the PyTorch worker's own 4-bit options (engine/llm/activation_steering/nf4_keep.py
bnb_options): plain NF4, then vproj_downproj (every v_proj / down_proj kept in bf16). Each writes 96 greedy tokens for
each of the 3 prompts of inf7_decode_bench.py after one warm-up answer, through the worker's current decode path
(steer_core.generate_tokens). Nothing is downloaded (local_files_only).

    <training python> scripts/bench/nf4_keep_bench.py --model <Qwen3-1.7B folder> --out FILE.json

The verdict, fixed before any run: KEEP when vproj_downproj's median decode tokens/s is at least (1 - MAX_SLOWDOWN)
x plain NF4's and both arms answered every prompt; DROP otherwise; ERROR when an arm failed. The divergence gain
(KLD 0.141 -> 0.079) is the research note's; this run measures only the price in speed and memory.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
ARMS = ("off", "vproj_downproj")
MAX_SLOWDOWN = 0.10
TOKENS = 96


def verdict(arms: dict) -> dict:
    plain, kept = (arms.get(arm) or {} for arm in ARMS)
    if plain.get("error") or kept.get("error") or not plain.get("median_tok_s") or not kept.get("median_tok_s"):
        return {"INF-9": "ERROR", "ratio": None}
    ratio = round(kept["median_tok_s"] / plain["median_tok_s"], 3)
    return {"INF-9": "KEEP" if ratio >= 1 - MAX_SLOWDOWN else "DROP", "ratio": ratio,
            "extra_mb": (kept.get("peak_mb") or 0) - (plain.get("peak_mb") or 0)}


def measure_arm(model_dir: str, mode: str, tokens: int) -> dict:           # pragma: no cover - needs a GPU
    import torch
    from inf7_decode_bench import PROMPTS, timed_answer
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    from engine.llm.activation_steering import nf4_keep

    keep = nf4_keep.keep_plan(nf4_keep.read_config(model_dir), mode)
    options = nf4_keep.bnb_options("4bit", torch.bfloat16, keep)
    tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(
        model_dir, dtype=torch.bfloat16, device_map={"": "cuda"}, local_files_only=True,
        quantization_config=BitsAndBytesConfig(bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                                               **options)).eval()
    rows = []
    for index, prompt in enumerate((PROMPTS[0], *PROMPTS)):            # the first answer is the warm-up
        ids = tokenizer.apply_chat_template([{"role": "user", "content": prompt}], add_generation_prompt=True)
        row = timed_answer("current", model, None, list(ids), tokens)
        if index:
            rows.append(row)
    found = {"mode": keep.mode, "kept_reason": keep.reason, "extra_mb_planned": keep.extra_mb,
             "median_tok_s": statistics.median(row["tok_s"] for row in rows),
             "peak_mb": max(row["peak_mb"] for row in rows)}
    del model
    torch.cuda.empty_cache()
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True, help="the local Qwen3-1.7B Hugging Face folder (never downloaded)")
    parser.add_argument("--tokens", type=int, default=TOKENS)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    arms: dict = {}
    for arm in ARMS:
        try:
            arms[arm] = measure_arm(str(Path(args.model).expanduser()), arm, args.tokens)
        except Exception as exc:                                        # noqa: BLE001 - an arm's failure is recorded
            arms[arm] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    found = {"arms": arms, "verdicts": verdict(arms)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(found, indent=1), encoding="utf-8")
    print(json.dumps(found["verdicts"]))
    return 0 if found["verdicts"]["INF-9"] != "ERROR" else 1


if __name__ == "__main__":
    sys.exit(main())
