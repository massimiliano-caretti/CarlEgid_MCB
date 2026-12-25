"""
Stage 1 of coding_engine_ab.py: the same recorded coding steps asked to every arm, and the bar an arm must pass to be
tried on whole tasks.

The steps are real requests of the dev nights (coding_step_traces.py: rebuilt and proved by their hash): a write or an
edit, thinking off, a prompt of `prompt_tokens`, the recorded options. No tool call is run: an edit is applied to the
rebuilt file in memory (coding_step_measure.edit_draw). Every arm gets the same steps in the same order, once per pass;
the arms' order is reversed in the second pass, so heat and load that drift over the stage cost every arm the same.
Each time an arm starts, the first step's prompt is asked for one token: the whole prompt is read, nothing cached (the
"cold" numbers).

Per arm (analyse): medians over the steps of tokens/s written, seconds before the first token and seconds of a step of
STEP_TOKENS tokens; the cold reading speed; the share of answers with a well-formed tool call, and of those that also
apply when they write; the drafts kept; the highest VRAM of the card. A step counts when every pass measured it.
"""

from __future__ import annotations

import asyncio
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import coding_step_measure as measure  # noqa: E402
import coding_step_select as select  # noqa: E402
from coding_step_traces import WRITES, load_turns, project_at  # noqa: E402

STEP_TOKENS = 460                   # the mean answer of the usable recorded steps
CUT = ("length", "cut", "parse_error")
FINAL = ("measured", "failed")      # a resumed run does not ask these again


# --------------------------------------------------------------------------- #
# The steps
# --------------------------------------------------------------------------- #

def eligible(turns: list, model: str, num_ctx: int, rule: dict) -> list:
    """The recorded steps that wrote a file with thinking off, inside the plan's sizes, whose write can be checked."""
    found = []
    for turn in turns:
        for call in turn.calls:
            record = call.record
            if record.get("kind") != "step" or record.get("model") != model or record.get("think") is not False \
                    or call.options.get("num_ctx") != num_ctx or not call.calls \
                    or call.calls[0].get("name") not in WRITES:
                continue
            if rule["prompt_tokens"][0] <= (record.get("prompt_eval_count") or 0) <= rule["prompt_tokens"][1] \
                    and rule["answer_tokens"][0] <= (record.get("eval_count") or 0) <= rule["answer_tokens"][1] \
                    and call.tool_ok()[0] and select.checkable(turn, call):
                found.append(select.Step("E", turn, call))
    return found


def chosen_steps(plan: dict, turns=None) -> tuple[list, list]:
    """(every usable step, the plan's: one per task, the first `count` of a seeded order)."""
    rule = plan["steps"]
    turns = load_turns(rule["sources"]) if turns is None else turns
    found = eligible(turns, plan["frozen"]["model"], plan["frozen"]["num_ctx"], rule)
    return found, select.choose(found, 1, rule["seed"])[:rule["count"]]


def choice_problem(plan: dict, chosen: list) -> str:
    known, now = plan["steps"]["digest"], select.digest(chosen)
    return "" if now == known else (f"the chosen steps are not the plan's (digest {now}, plan {known}): a trace or a "
                                    "rule changed, write a new plan")


def passes(arms: list[str], count: int) -> list[tuple[int, str]]:
    """[(pass, arm)]: the arms in order, then reversed, then in order..."""
    return [(number, arm) for number in range(count) for arm in (arms if number % 2 == 0 else arms[::-1])]


def expected_s(arm, steps: list, count: int) -> float:
    """A guess of the arm's seconds in all passes, nothing cached (the plan's `expected` speeds)."""
    speed, prompts = arm.expected, [step.call.record["prompt_eval_count"] for step in steps]
    wrote = [step.call.record["eval_count"] for step in steps]
    if not prompts:
        return 0.0
    return count * (speed["load_s"] + (prompts[0] + sum(prompts)) / speed["prefill_tps"] + sum(wrote) / speed["decode_tps"])


# --------------------------------------------------------------------------- #
# One answer
# --------------------------------------------------------------------------- #

def well_formed(answer) -> bool:
    """A whole answer with at least one call, every call a known tool with its required arguments."""
    return answer.done not in CUT and bool(answer.calls) and all(
        call["name"] in answer.schemas and all(key in call["arguments"] for key in
                                               answer.schemas[call["name"]].get("required") or [])
        for call in answer.calls)


def drawn(answer, files: dict, task: str) -> dict:
    draw = measure.edit_draw(answer, files, task)
    formed = well_formed(answer)
    writes = draw["kind"] in ("edit", "write")
    return {**draw, "well_formed": formed, "usable": formed and (draw["applied"] or not writes),
            "decode_tps": round(answer.tokens / answer.gen_s, 2) if answer.gen_s > 0 and answer.done not in CUT else None,
            "first_token_s": round(max(0.0, answer.wall_s - answer.gen_s), 2) if answer.done not in CUT else None,
            "prompt_new": answer.prompt_tokens, "drafted": answer.drafted, "accepted": answer.accepted}


# --------------------------------------------------------------------------- #
# The stage
# --------------------------------------------------------------------------- #

class StepStage:
    """Every arm's steps, pass by pass. `rig`: open(arm) -> client, close(), vram_mb(); `lab`: the run's rows, guards
    and time (coding_engine_ab.Lab)."""

    def __init__(self, plan: dict, arms: dict, steps: list, rig, lab):
        self.plan, self.arms, self.steps, self.rig, self.lab = plan, arms, steps, rig, lab

    def done(self, arm: str, number: int, key: str) -> bool:
        return any(row["arm"] == arm and row["pass"] == number and row["id"] == key and row["status"] in FINAL
                   for row in self.lab.rows("steps"))

    async def run(self) -> str:
        """'' = every arm had its passes; else why the stage ended early."""
        for number, name in passes(list(self.arms), self.plan["steps"]["passes"]):
            if all(self.done(name, number, step.id) for step in self.steps):
                continue
            if self.lab.stage_left() <= 0:
                return "stage 1's time limit"
            try:
                await self.arm_pass(self.arms[name], number)
            finally:
                await self.rig.close()
        return "stage 1's time limit" if self.lab.stage_left() <= 0 else ""

    async def arm_pass(self, arm, number: int) -> None:
        rule, base = self.plan["steps"], {"arm": arm.name, "pass": number}
        first = self.steps[0]
        client = None

        async def load(limits):
            nonlocal client
            client = await self.rig.open(arm)
            answer = await measure.ask(client, arm.model, [{"role": "user", "content": "ok"}], [], False,
                                       {**first.call.options, "num_predict": 1}, limits)
            return {"load_s": round(answer.wall_s, 2),
                    **({"status": "failed", "why": "the model did not load in time"} if answer.done == "cut" else {})}

        async def cold(limits):
            answer = await measure.ask(client, arm.model, first.call.messages, first.call.tools, False,
                                       {**first.call.options, "num_predict": 1}, limits)
            return {"prompt_new": answer.prompt_tokens, "prompt_s": round(answer.prompt_s, 2),
                    "vram_mb": self.rig.vram_mb()}

        for key, work, call_s in (("load", load, rule["load_s"]), ("cold", cold, rule["call_s"])):
            row = await self.lab.measure("steps", {**base, "id": key}, work, call_s)
            if row["status"] != "measured":
                self.lab.log(f"{arm.name}: pass {number + 1} not run ({row['status']}: {row.get('why', '')})")
                return
        for step in self.steps:
            if self.done(arm.name, number, step.id):
                continue
            files = project_at(step.turn, step.call.index)

            async def work(limits, step=step, files=files):
                options = {**step.call.options, "num_predict": rule["num_predict"]}
                answer = await measure.ask(client, arm.model, step.call.messages, step.call.tools, False, options, limits)
                return {**drawn(answer, files, step.task), "vram_mb": self.rig.vram_mb()}
            row = await self.lab.measure("steps", {**base, "id": step.id, "task": step.task}, work, rule["call_s"])
            if row["status"] == "out of time":
                return
        await asyncio.sleep(0)


# --------------------------------------------------------------------------- #
# The numbers and the bar
# --------------------------------------------------------------------------- #

def _median(values) -> float | None:
    values = [value for value in values if value is not None]
    return round(statistics.median(values), 2) if values else None


def analyse(plan: dict, rows: list[dict]) -> dict[str, dict]:
    """Per arm its numbers. A failed answer (the server's error) counts as asked and not usable."""
    found, count = {}, plan["steps"]["passes"]
    for arm in plan["engines"]["arms"]:
        mine = [row for row in rows if row["arm"] == arm and row["status"] in FINAL]
        by_step: dict[str, dict[int, dict]] = {}
        for row in mine:
            if row["id"] not in ("load", "cold"):
                by_step.setdefault(row["id"], {})[row["pass"]] = row
        whole = [list(item.values()) for item in by_step.values() if len(item) == count]
        draws = [row for item in whole for row in item]

        def per_step(key, whole=whole):
            means = [[row.get(key) for row in item if row.get(key) is not None] for item in whole]
            return [statistics.mean(item) for item in means if item]
        cold = [row for row in mine if row["id"] == "cold" and row.get("prompt_s")]
        decode, first = _median(per_step("decode_tps")), _median(per_step("first_token_s"))
        drafted = sum(row.get("drafted") or 0 for row in draws)
        found[arm] = {
            "steps": len(whole), "answers": len(draws), "decode_tps": decode, "first_token_s": first,
            "step_s": round(first + STEP_TOKENS / decode, 2) if decode and first is not None else None,
            "cold_prefill_tps": _median([row["prompt_new"] / row["prompt_s"] for row in cold]),
            "cold_prompt_s": _median([row["prompt_s"] for row in cold]),
            "load_s": _median([row.get("load_s") for row in mine if row["id"] == "load"]),
            "well_formed": sum(bool(row.get("well_formed")) for row in draws),
            "usable": sum(bool(row.get("usable")) for row in draws),
            "draft_acceptance": round(sum(row.get("accepted") or 0 for row in draws) / drafted, 3) if drafted else None,
            "vram_mb": max((row["vram_mb"] for row in mine if row.get("vram_mb")), default=None)}
    return found


def bar(plan: dict, numbers: dict[str, dict]) -> dict[str, dict]:
    """{arm: {passes, why}} for every arm that is not the baseline, by the plan's thresholds."""
    limits, base = plan["thresholds"], numbers[plan["baseline"]]
    found = {}
    for name, question in ((arm, key) for key, item in plan["questions"].items() for arm in item["arms"]):
        mine, why = numbers[name], []
        if min(mine["steps"], base["steps"]) < limits["min_steps"]:
            why.append(f"{mine['steps']} steps measured, the baseline {base['steps']} (at least {limits['min_steps']})")
        elif mine["step_s"] is None or base["step_s"] is None:
            why.append("no speed measured")
        else:
            if mine["usable"] < base["usable"] - limits["max_usable_loss"]:
                why.append(f"{mine['usable']} usable answers against {base['usable']}")
            if question == "speed":
                if mine["decode_tps"] < limits["min_decode_ratio"] * base["decode_tps"]:
                    why.append(f"writes {mine['decode_tps'] / base['decode_tps']:.2f} times the baseline's speed")
                if mine["step_s"] >= base["step_s"]:
                    why.append("a step takes no less time")
            elif mine["step_s"] > limits["max_step_s_model"]:
                why.append(f"a step takes {mine['step_s']:.0f} s (at most {limits['max_step_s_model']:g})")
        found[name] = {"passes": not why, "why": "; ".join(why)}
    return found


def winners(plan: dict, numbers: dict[str, dict], passed: dict[str, dict]) -> dict[str, str]:
    """{question: the arm that goes on to whole tasks}: of those that pass, the one with the shortest step; within
    `tie` of it, the earliest in the plan's list (the fewest moving parts)."""
    found = {}
    for question, item in plan["questions"].items():
        arms = [arm for arm in item["arms"] if passed[arm]["passes"]]
        if arms:
            best = min(numbers[arm]["step_s"] for arm in arms)
            found[question] = next(arm for arm in arms if numbers[arm]["step_s"] <= best * (1 + plan["thresholds"]["tie"]))
    return found


def format_numbers(numbers: dict[str, dict], passed: dict[str, dict]) -> str:
    lines = []
    for arm, item in numbers.items():
        verdict = "baseline" if arm not in passed else "PASSES" if passed[arm]["passes"] else f"out: {passed[arm]['why']}"
        lines.append(f"  {arm}: {item['decode_tps']} tokens/s, first token {item['first_token_s']} s, step {item['step_s']} s, "
                     f"cold prompt {item['cold_prefill_tps']} tokens/s, usable {item['usable']}/{item['answers']}, "
                     f"drafts kept {item['draft_acceptance']}, VRAM {item['vram_mb']} MB; {verdict}")
    return "\n".join(lines)


__all__ = ["STEP_TOKENS", "StepStage", "analyse", "bar", "choice_problem", "chosen_steps", "drawn", "eligible",
           "expected_s", "format_numbers", "passes", "well_formed", "winners"]
