"""
A candidate experience becomes active only when it helps on HELD-OUT DEVELOPMENT tasks under the lab's one decision
rule (RSN-9; LAB-2c, engine/agents/lab/decision_rule.py: quality first, then verified solutions per hour).

  validation_cases  the lab's development task cases (eval/lab/task_split.json) minus the cases the candidate was
                    distilled from (held out from it) and minus every unseen or held-out id: never the unseen set,
                    never the regression set
  validate          the same cases and seeds run twice through run_arm, without the candidate (baseline) and with it
                    (the candidate pinned as the one ACTIVE extra entry of the arm's own isolated store), interleaved
                    per seed; LAB-2c decides on the counts (a fixed design: one look, the pre-registered MIN_RUNS)
  promote           allowed -> active; a lower observed pass rate -> retired; anything else (too few runs, quality not
                    yet shown non-inferior, no measurable gain per hour) -> it stays a candidate. The verdict is kept with the
                    entry. The only write is the entry's status: no rule, setting or permission changes

run_arm(cases, entry | None, seed) -> [{"case_id", "passed", "seconds"}] is given by the caller: the live one is
RSN-RUN's (the lab's isolated engine, the GPU: the owner's go); the tests give a fake.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from engine.agents.lab import case_sets
from engine.agents.lab import decision_rule as rule
from engine.agents.reasoning.experience import entry as ex
from engine.agents.reasoning.experience import sources
from engine.core.ids import utc_now_iso

MIN_RUNS = 30                        # per arm, pre-registered: below it LAB-2c answers "samples" and nothing changes
SEEDS = (42, 43, 44)                 # the lab A/B's seeds (task_cases.RUNS = 3)
RETIRING_STEPS = (rule.PASS_RATE,)          # a lower pass rate: quality is never traded
RunArm = Callable[[list[dict], "ex.Experience | None", int], Awaitable[list[dict]]]


def validation_cases(candidate: ex.Experience, cases: list[dict],
                     excluded: frozenset[str] | None = None) -> list[dict]:
    """The development cases the candidate never saw (module docstring)."""
    excluded = sources.excluded_ids() if excluded is None else excluded
    seen = {sources.case_of(key) for key in candidate.sources}
    return [c for c in cases if case_sets.set_of(c) == case_sets.DEVELOPMENT and c.get("id") not in seen
            and c.get("id") not in excluded]


def _counts(outcomes: list[dict]) -> rule.Counts:
    ordered = tuple((bool(o.get("passed")), float(o.get("seconds") or 0)) for o in outcomes)
    return rule.Counts(len(ordered), sum(ok for ok, _ in ordered), sum(s for _, s in ordered), ordered)


async def validate(candidate: ex.Experience, cases: list[dict], run_arm: RunArm, seeds: tuple[int, ...] = SEEDS,
                   excluded: frozenset[str] | None = None, needed: int = MIN_RUNS) -> dict[str, Any]:
    """The paired runs and LAB-2c's verdict on them (module docstring)."""
    held_out = validation_cases(candidate, cases, excluded)
    baseline: list[dict] = []
    with_it: list[dict] = []
    for seed in seeds:                                   # interleaved: a drift of the machine hits both arms alike
        if held_out:
            baseline += await run_arm(held_out, None, seed)
            with_it += await run_arm(held_out, candidate, seed)
    planned = {c["id"] for c in held_out}
    if any(o.get("case_id") not in planned for o in baseline + with_it):
        raise ValueError("an arm ran a case outside the held-out development cases")
    verdict = rule.decide(_counts(with_it), _counts(baseline), needed=needed, evidence=True, sequential=False,
                          evidence_note="")
    return {"rule": rule.RULE, "key": candidate.key, "allowed": verdict.allowed, "step": verdict.step,
            "reason": verdict.reason, "numbers": verdict.numbers, "cases": sorted(planned), "seeds": list(seeds),
            "at": utc_now_iso()}


def decided_status(validation: dict[str, Any]) -> str:
    if validation.get("allowed"):
        return ex.ACTIVE
    return ex.RETIRED if validation.get("step") in RETIRING_STEPS else ex.CANDIDATE


def promote(store: Any, candidate: ex.Experience, validation: dict[str, Any]) -> str:
    """The candidate's new status written with its verdict (the store's set_status is the only write)."""
    if candidate.status != ex.CANDIDATE or validation.get("key") != candidate.key:
        raise ValueError("only a candidate, with its own validation, is promoted")
    status = decided_status(validation)
    store.set_status(candidate.key, status, validation)
    return status
