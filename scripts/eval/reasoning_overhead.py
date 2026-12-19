"""
What the reasoning layer adds to a hard turn, offline (RSN-1 measure; RSN-2 with --hints): the recorded hard coding
requests of eval/reasoning/overhead_cases.jsonl go through the real side question (requirements.extract_requirements),
the real Intent Contract (build_contract) and the reasoning layer (reasoning.turn.after_contract), with a RECORDED
fake model: it replays each case's recorded answer (the numbered list, plus the STRUCTURE line when the layer asks
for it) and is timed with the 9B's rates measured on this machine (docs/research/2026-11-30-serving-speed-measured.md:
5.3k prompt tokens read in 3.02 s, 51.7 tokens/s decode through CarlEgid). No model, no GPU.

Per case and arm (off; on): side-question prompt tokens, its answer tokens, the Intent note's tokens, the layer's own
CPU time; the difference is the cost of the layer on a hard turn. A simple turn is not measured here because it
does not change at all: tests/unit/agents/reasoning/test_representation.py proves its prompts byte-identical.

    python scripts/eval/reasoning_overhead.py [--hints] [--json]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CASES = ROOT / "eval" / "reasoning" / "overhead_cases.jsonl"
PREFILL_TOKENS_PER_S = 5300 / 3.02              # 9B, CarlEgid, 5.3k-token prompt read in 3.02 s
DECODE_TOKENS_PER_S = 51.7                      # 9B, CarlEgid, decode after a 5.3k-token prompt
NOTE_BUDGET = 400                               # the Intent note's cap at a 16k context (contract.note_budget)


def load(path: Path = CASES) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def recorded_answer(case: dict, prompt: str) -> str:
    """The recorded fake model: the case's list, plus its STRUCTURE line when the prompt asks for one."""
    answer = case["list"]
    if "STRUCTURE:" in prompt:
        answer += "\nSTRUCTURE: " + json.dumps(case["structure"])
    return answer


async def _arm(case: dict, structure: bool, hints: bool) -> dict:
    from engine.agents.intent import build_contract
    from engine.agents.modes.requirements import extract_requirements
    from engine.agents.reasoning import turn as reasoning_turn
    from engine.llm.context.context_builder import estimate_text_tokens

    seen: dict = {}

    async def ask(prompt: str, max_answer_tokens: int = 0) -> str:
        seen["prompt"], seen["cap"] = prompt, max_answer_tokens
        seen["answer"] = recorded_answer(case, prompt)
        return seen["answer"]

    fields: dict = {}
    started = time.perf_counter()
    requirements = await extract_requirements(case["request"], ask, contract_fields=fields, structure=structure)
    contract = build_contract(case["request"], requirements=requirements, model_fields=fields, coding=True)
    settings = SimpleNamespace(reasoning=SimpleNamespace(problem_structure=structure, method_hints=hints))
    loop = SimpleNamespace(intent=contract, _trace=None, _services=SimpleNamespace(settings=settings))
    exposure = reasoning_turn.after_contract(loop, fields)
    note = contract.note(NOTE_BUDGET)
    cpu_ms = (time.perf_counter() - started) * 1000
    return {"prompt": seen["prompt"], "prompt_tokens": estimate_text_tokens(seen["prompt"]), "cap": seen["cap"],
            "answer_tokens": estimate_text_tokens(seen["answer"]), "note": note,
            "note_tokens": estimate_text_tokens(note), "cpu_ms": cpu_ms,
            "exposure": exposure.to_dict() if exposure is not None else None}


def _best(case: dict, structure: bool, hints: bool, repeats: int = 5) -> dict:
    """The arm's numbers, its CPU time the fastest of a few runs (imports and caches warm)."""
    runs = [asyncio.run(_arm(case, structure, hints)) for _ in range(repeats)]
    return {**runs[-1], "cpu_ms": min(r["cpu_ms"] for r in runs)}


def measure(case: dict, hints: bool = False) -> dict:
    off = _best(case, False, False)
    on = _best(case, True, hints)
    added = {key: on[key] - off[key] for key in ("prompt_tokens", "answer_tokens", "note_tokens")}
    model_s = (added["prompt_tokens"] + added["note_tokens"]) / PREFILL_TOKENS_PER_S + \
        added["answer_tokens"] / DECODE_TOKENS_PER_S
    exposure = on["exposure"] or {}
    return {"id": case["id"], **{f"added_{k}": v for k, v in added.items()}, "added_cap": on["cap"] - off["cap"],
            "added_cpu_ms": round(on["cpu_ms"] - off["cpu_ms"], 3), "added_model_s": round(model_s, 3),
            "structure": exposure.get("structure_status", "absent"), "hint": exposure.get("chosen", ""),
            "refused": sorted(exposure.get("refused", {}))}


def report(rows: list[dict]) -> list[str]:
    lines = ["case              +prompt  +answer  +note  +cap  +model s  +cpu ms  structure  hint / refused"]
    for row in rows:
        lines.append(f"{row['id']:<17} {row['added_prompt_tokens']:>7} {row['added_answer_tokens']:>8} "
                     f"{row['added_note_tokens']:>6} {row['added_cap']:>5} {row['added_model_s']:>9} "
                     f"{row['added_cpu_ms']:>8} {row['structure']:>10}  {row['hint'] or '-'}"
                     + (f" (refused {', '.join(row['refused'])})" if row["refused"] else ""))
    n = len(rows) or 1
    lines.append("mean              " + " ".join(f"{sum(r[k] for r in rows) / n:>{w}.1f}" for k, w in (
        ("added_prompt_tokens", 7), ("added_answer_tokens", 8), ("added_note_tokens", 6), ("added_cap", 5),
        ("added_model_s", 9), ("added_cpu_ms", 8))))
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="the reasoning layer's added tokens and latency on hard turns")
    parser.add_argument("--hints", action="store_true", help="also reasoning.method_hints (RSN-2)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    rows = [measure(case, args.hints) for case in load()]
    print(json.dumps(rows, indent=1) if args.json else "\n".join(report(rows)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
