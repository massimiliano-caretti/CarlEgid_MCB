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

With --items, every item that acts on the turn path is on as well (RSN-2 method, RSN-3 simulation, RSN-4 rule,
RSN-5 backward plan; RSN-10's client is measured by its own test, its server not being part of this machine's
turn): each item's own time (exposure.item_ms), the slot's winner and what it suppressed. The simulation runs the
real helper as a plain process (python -I mathlab_engine.py "simulate"), without the sandbox's own start.

    python scripts/eval/reasoning_overhead.py [--hints] [--items] [--json]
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
    if "RULE:" in prompt and case.get("rule"):
        answer += "\nRULE: " + case["rule"]
    return answer


HELPER = ROOT / "engine" / "sandbox" / "helpers" / "mathlab_engine.py"
ITEMS = ("method_hints", "simulation", "rule_induction", "backward_planning")


async def helper_process(runs: list[dict]) -> list[dict]:
    """The simulation's runs in the real helper, as a plain process (the sandbox's own start not included)."""
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-I", str(HELPER), json.dumps({"operation": "simulate", "args": {"runs": runs}}),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, _err = await process.communicate()
    last = (out.decode().strip().splitlines() or ["- {}"])[-1]             # "CARLEGID_MATHLAB_RESULT {...}"
    answer = json.loads(last.split(" ", 1)[1] if " " in last else "{}")
    if not answer.get("ok"):
        raise RuntimeError(str(answer.get("error") or "the model did not run"))
    return list(answer.get("result") or [])


async def _arm(case: dict, structure: bool, hints: bool, items: bool = False) -> dict:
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
    rule = bool(items and structure and case.get("rule"))
    requirements = await extract_requirements(case["request"], ask, contract_fields=fields, structure=structure,
                                              rule=rule)
    contract = build_contract(case["request"], requirements=requirements, model_fields=fields, coding=True)
    switches = {name: bool(items and structure) for name in ITEMS}
    settings = SimpleNamespace(reasoning=SimpleNamespace(**{**switches, "problem_structure": structure,
                                                            "method_hints": hints or switches["method_hints"]}))
    loop = SimpleNamespace(intent=contract, _trace=None, _services=SimpleNamespace(settings=settings))
    if items:
        from engine.agents.reasoning import simulation
        simulation.sandbox_runner = lambda _loop: helper_process
    exposure = await reasoning_turn.after_contract_async(loop, fields)
    note = contract.note(NOTE_BUDGET)
    cpu_ms = (time.perf_counter() - started) * 1000
    return {"prompt": seen["prompt"], "prompt_tokens": estimate_text_tokens(seen["prompt"]), "cap": seen["cap"],
            "answer_tokens": estimate_text_tokens(seen["answer"]), "note": note,
            "note_tokens": estimate_text_tokens(note), "cpu_ms": cpu_ms,
            "exposure": exposure.to_dict() if exposure is not None else None}


def _best(case: dict, structure: bool, hints: bool, repeats: int = 5, items: bool = False) -> dict:
    """The arm's numbers, its CPU time the fastest of a few runs (imports and caches warm)."""
    runs = [asyncio.run(_arm(case, structure, hints, items)) for _ in range(repeats)]
    best = {**runs[-1], "cpu_ms": min(r["cpu_ms"] for r in runs)}
    if items and best["exposure"]:
        times = [r["exposure"]["item_ms"] for r in runs if r["exposure"]]
        best["exposure"]["item_ms"] = {key: round(sorted(t.get(key, 0.0) for t in times)[len(times) // 2], 3)
                                       for key in times[-1]}
    return best


def measure(case: dict, hints: bool = False, items: bool = False) -> dict:
    off = _best(case, False, False)
    on = _best(case, True, hints, items=items)
    added = {key: on[key] - off[key] for key in ("prompt_tokens", "answer_tokens", "note_tokens")}
    model_s = (added["prompt_tokens"] + added["note_tokens"]) / PREFILL_TOKENS_PER_S + \
        added["answer_tokens"] / DECODE_TOKENS_PER_S
    exposure = on["exposure"] or {}
    return {"id": case["id"], **{f"added_{k}": v for k, v in added.items()}, "added_cap": on["cap"] - off["cap"],
            "added_cpu_ms": round(on["cpu_ms"] - off["cpu_ms"], 3), "added_model_s": round(model_s, 3),
            "structure": exposure.get("structure_status", "absent"), "hint": exposure.get("chosen", ""),
            "refused": sorted(exposure.get("refused", {})), "source": exposure.get("hint_source", ""),
            "item_ms": exposure.get("item_ms", {}), "suppressed": exposure.get("suppressed", {})}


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
    if any(row["item_ms"] for row in rows):
        lines.append("per item (median ms on the turn path), the slot's source, what lost it:")
        lines += [f"  {row['id']:<15} " + ", ".join(f"{k} {v:g}" for k, v in sorted(row["item_ms"].items()))
                  + f"  -> {row['source'] or 'none'}"
                  + (f" (suppressed {', '.join(row['suppressed'])})" if row["suppressed"] else "") for row in rows]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="the reasoning layer's added tokens and latency on hard turns")
    parser.add_argument("--hints", action="store_true", help="also reasoning.method_hints (RSN-2)")
    parser.add_argument("--items", action="store_true", help="also RSN-3, RSN-4 and RSN-5 (each item's own time)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    rows = [measure(case, args.hints, args.items) for case in load()]
    print(json.dumps(rows, indent=1) if args.json else "\n".join(report(rows)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
