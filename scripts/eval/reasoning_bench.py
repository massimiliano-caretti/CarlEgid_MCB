"""
The reasoning benchmark (RSN-BENCH, TODO_LIST 1.0b item 14): 200 original problems in eval/reasoning/problems.jsonl,
20 for each of 10 capabilities, each graded by a programmatic checker (scripts/eval/reasoning_checkers.py: no model
judges an answer). The problems are generated here from fixed seeds (reasoning_gen_a.py, reasoning_gen_b.py), so the
file is reproducible and every reference answer is proven by an exact algorithm (reasoning_algos.py).

One whole domain (reasoning_vocab.HELD_OUT_DOMAIN) is held out from method building: its 20 problems are listed in
eval/reasoning/split.json and are the lab's "unseen" set (engine/agents/lab/case_sets.py); the method library
(engine/agents/reasoning/methods/) may never name one of them (tests/tooling/test_reasoning_bench.py fails if it does).

Four arms with equal model, quantisation, runtime, tools, token and time budgets (ARMS, BUDGET):
  A  the model alone        the problem as the only message, run_python as the only tool
  B  CarlEgid today         reasoning.* off
  C  + abstraction/analogy  reasoning.problem_structure on (RSN-1)
  D  + method memory        reasoning.problem_structure and reasoning.method_hints on (RSN-2)
The pairs B-A, C-B and D-C are pre-registered (engine/agents/lab/preregistration.py) and decided by the lab's one rule,
LAB-2c (engine/agents/lab/decision_rule.py), fixed design: quality first, then verified solutions per hour.

    python scripts/eval/reasoning_bench.py --write            regenerate eval/reasoning/ (problems + split)
    python scripts/eval/reasoning_bench.py --check            exit 1 when the committed files are not current
    python scripts/eval/reasoning_bench.py --grade-reference  the reference answers: must be 200/200
    python scripts/eval/reasoning_bench.py --grade-wrong      the deliberately wrong answers: must be 0/200
    python scripts/eval/reasoning_bench.py --dry-run          the arms, their budgets and the pre-registrations
    python scripts/eval/reasoning_bench.py --verdict RUN.jsonl   grade a run's replies and apply LAB-2c

The live run on the GPU is RSN-RUN (part 3): it needs the owner's go and is not started from here.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from random import Random

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT))
import reasoning_gen_a as gen_a  # noqa: E402
import reasoning_gen_b as gen_b  # noqa: E402
from reasoning_checkers import grade, reply_of  # noqa: E402
from reasoning_vocab import DOMAINS, HELD_OUT_DOMAIN, domain_of  # noqa: E402

FOLDER = ROOT / "eval" / "reasoning"
PROBLEMS_FILE = FOLDER / "problems.jsonl"
SPLIT_FILE = FOLDER / "split.json"
BASE_SEED = 20261219
PER_CAPABILITY = 20
# capability -> (id code, generator)
CAPABILITIES = {
    "structural_analogy": ("sa", gen_a.structural_analogy),
    "cross_domain_transfer": ("cd", gen_a.cross_domain_transfer),
    "math_abstraction": ("ma", gen_a.math_abstraction),
    "rule_induction": ("ri", gen_a.rule_induction),
    "causal": ("ca", gen_a.causal),
    "counterfactual": ("cf", gen_b.counterfactual),
    "backward_planning": ("bp", gen_b.backward_planning),
    "algorithm_invention": ("ai", gen_b.algorithm_invention),
    "combined_constraints": ("cc", gen_b.combined_constraints),
    "misleading_analogies": ("ml", gen_b.misleading_analogies),
}
DEVELOPMENT, UNSEEN = "development", "unseen"

# The budget every arm shares (equal by construction: an arm never carries its own)
BUDGET = {
    "model": "the same primary model tag in every arm (chosen at RSN-RUN)",
    "quantisation": "the same quantised file / tag in every arm",
    "runtime": "the same backend, context 16384 tokens, temperature 0, seed 1",
    "tools": ["run_python"],
    "max_output_tokens": 4096,
    "max_total_tokens": 24000,
    "seconds_per_problem": 90,
    "max_steps": 8,
    "effort": "deep (the same hard profile in B, C and D: the reasoning layer acts only on hard turns)",
}
ARMS = {
    "A": {"name": "model alone", "harness": "the problem as the only message, run_python as the only tool",
          "settings": {}},
    "B": {"name": "CarlEgid today", "harness": "an engine chat turn",
          "settings": {"reasoning.problem_structure": False, "reasoning.method_hints": False}},
    "C": {"name": "+ abstraction and analogy", "harness": "an engine chat turn",
          "settings": {"reasoning.problem_structure": True, "reasoning.method_hints": False}},
    "D": {"name": "+ method memory", "harness": "an engine chat turn",
          "settings": {"reasoning.problem_structure": True, "reasoning.method_hints": True}},
}
COMPARISONS = (("B", "A"), ("C", "B"), ("D", "C"))       # (candidate, baseline)
OWNER_TRIAL_HOURS = 5                                    # the owner's rule: all trials together under 5 hours


# --------------------------------------------------------------------------- #
# The problems and the split
# --------------------------------------------------------------------------- #

def generate() -> list[dict]:
    problems = []
    for number, (capability, (code, make)) in enumerate(CAPABILITIES.items()):
        for index in range(PER_CAPABILITY):
            seed = BASE_SEED + number * 1000 + index
            domain = domain_of(index)
            body = make(index, Random(seed), domain)
            problems.append({"id": f"rb-{code}-{index + 1:02d}", "capability": capability, "domain": domain,
                             "set": UNSEEN if domain == HELD_OUT_DOMAIN else DEVELOPMENT, "seed": seed,
                             "prompt": body["prompt"], "check": body["check"], "reference": body["reference"],
                             "wrong": body["wrong"],
                             "source": f"original (generated by scripts/eval/reasoning_bench.py, seed {seed})"})
    return problems


def split_of(problems: list[dict]) -> dict:
    return {"format": 1,
            "rule": (f"every problem of the domain '{HELD_OUT_DOMAIN}' is held out from method building: no method "
                     f"card, example or hint may name or reuse it (tests/tooling/test_reasoning_bench.py); it is "
                     f"the lab's unseen set"),
            "held_out_domain": HELD_OUT_DOMAIN, "domains": list(DOMAINS),
            "held_out": [p["id"] for p in problems if p["set"] == UNSEEN],
            "method_building": [p["id"] for p in problems if p["set"] != UNSEEN]}


def render(problems: list[dict]) -> tuple[str, str]:
    lines = "".join(json.dumps(p, ensure_ascii=False, sort_keys=True) + "\n" for p in problems)
    return lines, json.dumps(split_of(problems), indent=1) + "\n"


def load(path: Path = PROBLEMS_FILE) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_split(path: Path = SPLIT_FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def grade_answers(problems: list[dict], field: str) -> list[str]:
    """The ids whose stored answer (reference or wrong) passes its checker."""
    return [p["id"] for p in problems if grade(p, reply_of(p[field]))]


# --------------------------------------------------------------------------- #
# Arms, budgets, pre-registration and the decision
# --------------------------------------------------------------------------- #

def budget_rows(problems: list[dict]) -> list[dict]:
    """Each arm's caps for the whole set: identical by construction (the dry run says so, a test checks it)."""
    count = len(problems)
    return [{"arm": arm, "name": spec["name"], "settings": spec["settings"], "problems": count,
             "max_output_tokens": count * BUDGET["max_output_tokens"],
             "max_total_tokens": count * BUDGET["max_total_tokens"],
             "max_hours": round(count * BUDGET["seconds_per_problem"] / 3600, 2)} for arm, spec in ARMS.items()]


def preregistrations(problems: list[dict]) -> list[dict]:
    from engine.agents.lab import preregistration

    cases = [{"id": p["id"], "set": p["set"], "prompt": p["prompt"], "check": p["check"]} for p in problems]
    plans = []
    for candidate, baseline in COMPARISONS:
        on, off = ARMS[candidate]["settings"], ARMS[baseline]["settings"]
        switch = ", ".join(sorted(k for k in on if on.get(k) != off.get(k))) if off else "the CarlEgid harness"
        plans.append(preregistration.plan(f"rsn-bench-{candidate}-vs-{baseline}", switch, off, on, cases,
                                          seed=BASE_SEED, live=False, case_kind="reasoning"))
    return plans


def dry_run(problems: list[dict]) -> list[str]:
    rows = budget_rows(problems)
    keys = ("problems", "max_output_tokens", "max_total_tokens", "max_hours")
    if len({tuple(row[k] for k in keys) for row in rows}) != 1:
        raise SystemExit("the arms' budgets differ: refused")
    lines = ["RSN-BENCH dry run (no model is called)",
             f"problems: {len(problems)} ({PER_CAPABILITY} x {len(CAPABILITIES)} capabilities); held out: "
             f"{sum(p['set'] == UNSEEN for p in problems)} ({HELD_OUT_DOMAIN})",
             "shared budget: " + "; ".join(f"{k} {v}" for k, v in BUDGET.items())]
    for row in rows:
        switches = ", ".join(f"{k}={v}" for k, v in row["settings"].items()) or "no CarlEgid prompt, no switch"
        lines.append(f"arm {row['arm']} ({row['name']}): {row['problems']} problems, <= {row['max_output_tokens']} "
                     f"output tokens, <= {row['max_total_tokens']} tokens, <= {row['max_hours']} h; {switches}")
    total = sum(row["max_hours"] for row in rows)
    lines.append(f"all four arms: <= {round(total, 2)} h at the caps; the owner's limit for all trials together is "
                 f"{OWNER_TRIAL_HOURS} h: " + ("within it" if total <= OWNER_TRIAL_HOURS else
                                               "OVER it, RSN-RUN needs the owner's go for a split or a subset"))
    for plan in preregistrations(problems):
        lines.append(f"pre-registered {plan['id']}: switch {plan['switch']}; {len(plan['cases'])} cases; "
                     f"fingerprint {plan['fingerprint'][:16]}")
    lines.append("decision: LAB-2c (engine/agents/lab/decision_rule.py), fixed design (one look), "
                 f"{len(COMPARISONS)} comparisons (Bonferroni)")
    lines.append("exposure: C and D act only on hard turns with the intent side question (coding turn, long or "
                 "structured request): RSN-RUN runs B, C and D with the same hard profile, else C = B by construction")
    return lines


def tally(problems: list[dict], rows: list[dict]) -> tuple[dict, list[str]]:
    """{arm: Counts} from a run's rows ({"arm", "id", "reply", "seconds", "tokens"}), and the reasons it cannot be
    decided (a planned problem missing on an arm, an unknown id, a budget exceeded)."""
    from engine.agents.lab.decision_rule import Counts

    by_id = {p["id"]: p for p in problems}
    problems_seen: list[str] = []
    found: dict[str, dict[str, tuple[bool, float]]] = {arm: {} for arm in ARMS}
    for row in rows:
        arm, case = row.get("arm"), row.get("id")
        if arm not in ARMS or case not in by_id:
            problems_seen.append(f"unknown row {arm}/{case}")
            continue
        seconds = float(row.get("seconds") or 0)
        within = seconds <= BUDGET["seconds_per_problem"] and int(row.get("tokens") or 0) <= BUDGET["max_total_tokens"]
        if not within:
            problems_seen.append(f"{arm}/{case} over the budget")
        found[arm][case] = (within and grade(by_id[case], str(row.get("reply") or "")), seconds)
    counts = {}
    for arm, outcomes in found.items():
        missing = set(by_id) - set(outcomes)
        if missing and outcomes:
            problems_seen.append(f"arm {arm}: {len(missing)} planned problems did not run")
        ordered = tuple(outcomes[i] for i in by_id if i in outcomes)
        counts[arm] = Counts(len(ordered), sum(ok for ok, _s in ordered), sum(s for _ok, s in ordered), ordered)
    return counts, problems_seen


def verdicts(problems: list[dict], rows: list[dict]) -> list[str]:
    from engine.agents.lab import decision_rule

    counts, problems_seen = tally(problems, rows)
    lines = [f"arm {arm}: {c.verified}/{c.turns} verified in {round(c.seconds / 3600, 2)} h" for arm, c in counts.items()]
    lines += [f"inconclusive: {reason}" for reason in problems_seen]
    for candidate, baseline in COMPARISONS:
        cand, base = counts[candidate], counts[baseline]
        if not cand.turns or not base.turns:
            lines.append(f"{candidate} vs {baseline}: not run")
            continue
        verdict = decision_rule.decide(cand, base, needed=len(problems), evidence=not problems_seen,
                                       evidence_note="the paired run is incomplete or over budget",
                                       comparisons=len(COMPARISONS), sequential=False)
        lines.append(f"{candidate} vs {baseline}: {verdict.line()}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true")
    group.add_argument("--check", action="store_true")
    group.add_argument("--grade-reference", action="store_true")
    group.add_argument("--grade-wrong", action="store_true")
    group.add_argument("--dry-run", action="store_true")
    group.add_argument("--verdict", type=Path)
    args = parser.parse_args(argv)
    if args.write or args.check:
        problems_text, split_text = render(generate())
        if args.check:
            current = (PROBLEMS_FILE.read_text(encoding="utf-8") if PROBLEMS_FILE.is_file() else "",
                       SPLIT_FILE.read_text(encoding="utf-8") if SPLIT_FILE.is_file() else "")
            if current != (problems_text, split_text):
                print("eval/reasoning/ is not current: run scripts/eval/reasoning_bench.py --write", file=sys.stderr)
                return 1
            return 0
        FOLDER.mkdir(parents=True, exist_ok=True)
        PROBLEMS_FILE.write_text(problems_text, encoding="utf-8")
        SPLIT_FILE.write_text(split_text, encoding="utf-8")
        print(f"{PROBLEMS_FILE}: {problems_text.count(chr(10))} problems")
        return 0
    problems = load()
    if args.grade_reference or args.grade_wrong:
        field = "reference" if args.grade_reference else "wrong"
        passed = grade_answers(problems, field)
        print(f"{field} answers: {len(passed)}/{len(problems)} pass")
        expected = len(problems) if args.grade_reference else 0
        return 0 if len(passed) == expected else 1
    if args.dry_run:
        print("\n".join(dry_run(problems)))
        return 0
    rows = [json.loads(line) for line in args.verdict.read_text(encoding="utf-8").splitlines() if line.strip()]
    print("\n".join(verdicts(problems, rows)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
