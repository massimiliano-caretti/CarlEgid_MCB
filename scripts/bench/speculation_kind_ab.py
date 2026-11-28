"""
The A/B of n-gram speculation per turn kind (TODO_LIST.md INF-6, llamacpp.speculation_per_turn): the same llama-server
build and model with and without prompt-lookup n-grams (--spec-type ngram-mod vs none), on edit, quote and chat
prompts (speculation_kind_prompts.py), so the switch is turned on only if it pays where it is used and costs where
it is not.

    python scripts/bench/speculation_kind_ab.py run --gguf MODEL.gguf --dry-run           # the plan, nothing started
    python scripts/bench/speculation_kind_ab.py run --gguf MODEL.gguf --server-args "-ngl 999 --n-cpu-moe 30"
    python scripts/bench/speculation_kind_ab.py report data/bench/speculation_kind/<stamp>.jsonl

The model: the one CarlEgid serves on llama-server WITH n-grams (an opted-in MoE such as qwen3-coder:30b, its GGUF
under Ollama's blobs), never the 27B with its own MTP draft (the switch leaves a draft alone). --server-args is its
GPU placement, as CarlEgid's last "Starting llama-server" line in data/logs/engine.log shows it.

SCHEDULE: REPETITIONS x 2 arms, the arm order of each repetition drawn from a hash (heat drift falls on both arms);
one block = one server start, a warm-up request (not counted), the nine prompts at temperature 0, the server stopped.
Each request's own llama-server timings are kept: predicted_per_second, draft_n, draft_n_accepted.

GUARDS (the owner's GPU rules): CarlEgid idle (no chat turn, nobody asleep: GET /api/chat-active/all and /sleeping),
no other llama-server running, nothing loaded on Ollama (--unload-ollama unloads it), the CPU below PAUSE_CPU_C and
the GPU below PAUSE_GPU_C (it waits for RESUME_*). A chat that starts stops the server at once and the block runs
again once every chat is idle. A hard cap (default 90 min, at most 2 h) ends the run with the blocks finished so far.

DECISION (eval/off_status.yaml llamacpp.speculation_per_turn): on when the median generation tokens/s of the edit AND
quote prompts with n-grams is >= ADOPT_RATIO x without, and chat with n-grams gains nothing (ratio <= CHAT_MAX_RATIO).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import speculation_kind_prompts as kit  # noqa: E402

PROJECT_DIR = Path(__file__).resolve().parents[2]
OUT_DIR = PROJECT_DIR / "data" / "bench" / "speculation_kind"
REPETITIONS = 3
ARMS = {"none": [], "ngram-mod": ["--spec-type", "ngram-mod"]}
ADOPT_RATIO, CHAT_MAX_RATIO = 1.10, 1.0
CAP_MIN, MAX_CAP_MIN = 90.0, 120.0
# The duration estimate's assumptions (a 30B MoE with experts in RAM on an 8 GB GPU: 14-16 tokens/s measured)
ASSUME_GEN_TPS, ASSUME_PREFILL_TPS, ASSUME_START_S, WARMUP_S = 15.0, 300.0, 45.0, 8.0
ESTIMATE_BAND = 0.4                     # +-40 %: heat, the real answer lengths, the model's own speed


def schedule(repetitions: int = REPETITIONS) -> list[dict]:
    blocks = []
    for repetition in range(1, repetitions + 1):
        arms = list(ARMS)
        if int(hashlib.sha256(f"speculation:{repetition}".encode()).hexdigest(), 16) % 2:
            arms.reverse()
        blocks += [{"repetition": repetition, "arm": arm} for arm in arms]
    return blocks


def block_seconds(prompts: list[kit.Prompt], gen_tps: float = ASSUME_GEN_TPS,
                  prefill_tps: float = ASSUME_PREFILL_TPS, start_s: float = ASSUME_START_S) -> float:
    """One block: the start, the warm-up and every prompt read and answered at the assumed speeds."""
    answers = sum(p.tokens() / prefill_tps + p.max_tokens * kit.FILL[p.kind] / gen_tps for p in prompts)
    return start_s + WARMUP_S + answers


def estimate(repetitions: int, gen_tps: float = ASSUME_GEN_TPS, prefill_tps: float = ASSUME_PREFILL_TPS,
             start_s: float = ASSUME_START_S) -> dict:
    blocks = len(schedule(repetitions))
    one = block_seconds(kit.prompts(), gen_tps, prefill_tps, start_s)
    total = blocks * one
    return {"blocks": blocks, "block_s": round(one), "total_min": round(total / 60, 1),
            "low_min": round(total * (1 - ESTIMATE_BAND) / 60, 1), "high_min": round(total * (1 + ESTIMATE_BAND) / 60, 1),
            "assumed": {"gen_tps": gen_tps, "prefill_tps": prefill_tps, "start_s": start_s}}


def server_command(binary: str, gguf: str, port: int, context: int, placement: list[str], arm: str) -> list[str]:
    """CarlEgid's own defaults (q8_0 KV, flash attention, one slot, its template) + the placement + the arm."""
    return [binary, "-m", gguf, "--host", "127.0.0.1", "--port", str(port), "-c", str(context), "--jinja",
            "--flash-attn", "on", "--cache-type-k", "q8_0", "--cache-type-v", "q8_0", "--parallel", "1",
            "--no-webui", *placement, *ARMS[arm]]


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #

def summarise(rows: list[dict]) -> dict:
    """Per kind and arm: requests, median generation tokens/s, draft acceptance; per kind the n-gram / none ratio."""
    cells: dict[str, dict[str, dict]] = {}
    for kind in kit.KINDS:
        for arm in ARMS:
            mine = [r for r in rows if r.get("kind") == kind and r.get("arm") == arm and r.get("tokens_per_s")]
            drafted = sum(int(r.get("draft_n") or 0) for r in mine)
            accepted = sum(int(r.get("draft_n_accepted") or 0) for r in mine)
            cells.setdefault(kind, {})[arm] = {
                "requests": len(mine),
                "median_tps": round(statistics.median(r["tokens_per_s"] for r in mine), 2) if mine else None,
                "acceptance": round(accepted / drafted, 4) if drafted else None}
    for kind, arms in cells.items():
        base, ngram = arms["none"]["median_tps"], arms["ngram-mod"]["median_tps"]
        arms["ratio"] = round(ngram / base, 3) if base and ngram else None
    return cells


def decision(cells: dict) -> tuple[bool, list[str]]:
    reasons, adopt = [], True
    for kind in (kit.EDIT, kit.QUOTE):
        ratio = cells.get(kind, {}).get("ratio")
        if ratio is None or ratio < ADOPT_RATIO:
            adopt = False
        reasons.append(f"{kind}: n-gram/none {ratio} (needs >= {ADOPT_RATIO})")
    chat = cells.get(kit.CHAT, {}).get("ratio")
    if chat is None or chat > CHAT_MAX_RATIO:
        adopt = False
    reasons.append(f"chat: n-gram/none {chat} (needs <= {CHAT_MAX_RATIO}: n-grams must not pay on free chat)")
    return adopt, reasons


def report(path: Path) -> int:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    cells = summarise(rows)
    print("| kind | arm | requests | median tok/s | acceptance |\n|---|---|---|---|---|")
    for kind, arms in cells.items():
        for arm in ARMS:
            cell = arms[arm]
            print(f"| {kind} | {arm} | {cell['requests']} | {cell['median_tps']} | {cell['acceptance']} |")
    adopt, reasons = decision(cells)
    print("\n" + "\n".join(f"- {line}" for line in reasons))
    print(f"\nDecision: {'switch llamacpp.speculation_per_turn ON' if adopt else 'keep it OFF'}")
    return 0


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #

def parse(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--gguf", required=True, help="the model's GGUF (the one CarlEgid serves with n-grams)")
    run.add_argument("--binary", default="", help="llama-server (default: on the PATH, else the newest under "
                                                   "~/.local/opt/llama.cpp-*)")
    run.add_argument("--server-args", default="-ngl 999", help="the GPU placement, as CarlEgid starts the model")
    run.add_argument("--context", type=int, default=16384)
    run.add_argument("--repetitions", type=int, default=REPETITIONS)
    run.add_argument("--cap-minutes", type=float, default=CAP_MIN)
    run.add_argument("--unload-ollama", action="store_true", help="unload what Ollama holds instead of refusing")
    run.add_argument("--think", action="store_true", help="leave the model's thinking on (default: off)")
    run.add_argument("--assume-gen-tps", type=float, default=ASSUME_GEN_TPS)
    run.add_argument("--assume-prefill-tps", type=float, default=ASSUME_PREFILL_TPS)
    run.add_argument("--assume-start-s", type=float, default=ASSUME_START_S)
    run.add_argument("--dry-run", action="store_true", help="print the plan and the estimate; start nothing")
    rep = sub.add_parser("report")
    rep.add_argument("results", type=Path)
    args = parser.parse_args(argv)
    if args.command == "run" and not 0 < args.cap_minutes <= MAX_CAP_MIN:
        parser.error(f"--cap-minutes must be in (0, {MAX_CAP_MIN:.0f}]")
    return args


def plan_text(args: argparse.Namespace, binary: str) -> str:
    import shlex

    found = estimate(args.repetitions, args.assume_gen_tps, args.assume_prefill_tps, args.assume_start_s)
    lines = [f"Speculation per turn kind A/B: {found['blocks']} blocks ({args.repetitions} repetitions x "
             f"{len(ARMS)} arms), {len(kit.prompts())} prompts each + a warm-up",
             f"Estimated duration: about {found['total_min']} min (between {found['low_min']} and "
             f"{found['high_min']}), {found['block_s']} s a block, assuming {args.assume_gen_tps} tok/s written, "
             f"{args.assume_prefill_tps} tok/s read, {args.assume_start_s} s a start; hard cap {args.cap_minutes:.0f} min"]
    for block in schedule(args.repetitions):
        command = server_command(binary or "llama-server", args.gguf, 0, args.context,
                                 shlex.split(args.server_args), block["arm"])
        lines.append(f"  rep {block['repetition']} {block['arm']:>9}: {shlex.join(command)}")
    for prompt in kit.prompts():
        lines.append(f"  prompt {prompt.kind:>5}/{prompt.name:<9} ~{prompt.tokens()} tokens in, <= {prompt.max_tokens} out")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    if args.command == "report":
        return report(args.results)
    from speculation_kind_live import find_binary, run_live

    binary = args.binary or find_binary()
    print(plan_text(args, binary))
    if args.dry_run:
        print("\nDry run: nothing started.")
        return 0
    if not binary:
        print("refused: no llama-server found (--binary)")
        return 2
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    code = run_live(args, binary, out)
    if out.is_file():
        report(out)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
