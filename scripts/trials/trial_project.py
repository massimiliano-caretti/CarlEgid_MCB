"""
Trial PC-7 + PC-8 (scripts/trials/run_all.py): a real project run by several agents, then PC-8 part A's fixed base,
checks, outcome, proofs and perimeter, on the trials' staging engine and scratch git repositories only.

The PC-7 part is the owner's command, through the terminal client exactly as typed:

    carlegid project new "add slugify(text) with a test" --folder <scratch repo> --budget-seconds 900 --run

then the project followed until it ends, and the checks: every task done, each done task with evidence, the apply
asked and refused (nothing written), then accepted on the scratch repository only (`apply --yes`, with --unverified
when its checks did not verify it: said explicitly), where slugify and its test must be present and the repository's
tests must pass. The PC-8 scenarios (trial_project_scenarios.py) run in the order D (no model), the PC-7 part, A with
B inside it, C; each has a slot of working time (SLOTS) within the trial's cap. While the GPU is busy the project is
stopped and resumed after (done tasks never run again); that time is not counted. One facts JSON: every assertion
with pass / fail / not measured, the seconds of each scenario.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402
import trial_project_scenarios as pc8  # noqa: E402

GOAL = "add slugify(text) with a test"
ORDER = ("D", "original", "A", "C")


def checks_of(view: dict) -> dict:
    tasks = view.get("tasks") or []
    done = [task for task in tasks if task.get("status") == "done"]
    return {"tasks": len(tasks), "tasks_done": len(done),
            "with_evidence": sum(1 for task in done if ((task.get("result") or {}).get("evidence"))),
            "patch": (view.get("integration") or {}).get("status"), "status": view.get("status"),
            "patch_checks": ((view.get("integration") or {}).get("checks") or {}).get("state") or "",
            "outcome": pc8.level_of(view)}


def repo_checks(repo: Path) -> dict:
    changed = common.git(repo, "status", "--porcelain").strip().splitlines()
    sources = [p for p in repo.rglob("*.py") if ".git" not in p.parts]
    has = lambda text, test: any(text in p.read_text(encoding="utf-8", errors="replace") for p in sources  # noqa: E731
                                 if p.name.startswith("test_") == test)
    tests = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=str(repo),
                           capture_output=True, text=True, timeout=300)
    return {"files_changed": len(changed), "slugify_defined": has("def slugify", False),
            "slugify_tested": has("slugify", True), "tests_pass": tests.returncode == 0}


def judge_original(facts: pc8.Facts, numbers: dict) -> None:
    facts.check("PC7.tasks_done", numbers["tasks"] and numbers["tasks_done"] == numbers["tasks"],
                f"{numbers['tasks_done']}/{numbers['tasks']} done, project {numbers['status']}")
    facts.check("PC7.evidence", numbers["tasks_done"] and numbers["with_evidence"] == numbers["tasks_done"],
                f"{numbers['with_evidence']} with evidence")
    facts.check("PC7.apply_refused", numbers["apply_refused"], "answered n: nothing written")
    facts.check("PC7.apply_accepted", numbers["apply_accepted"], "apply --yes" + (
        f" --unverified (its checks: {numbers['patch_checks'] or 'none'})" if numbers["applied_unverified"] else ""))
    facts.check("PC7.slugify_and_test", numbers["slugify_defined"] and numbers["slugify_tested"],
                f"defined {numbers['slugify_defined']}, tested {numbers['slugify_tested']}")
    facts.check("PC7.tests_pass", numbers["tests_pass"], "pytest in the scratch repository after the apply")


def original(board: pc8.Board, facts: pc8.Facts, budget_seconds: int) -> dict:
    """The PC-7 part (the owner's command): its numbers, each one also an assertion."""
    repo = common.scratch_repo(board.work / "textkit", common.SLUGIFY_FILES)
    project = board.new("original", GOAL, repo, board.model, None, "--budget-seconds", str(budget_seconds))
    facts.projects["original"] = project[:8]
    view, timed_out = board.follow(project, pc8.SLOTS["original"])
    numbers = {"project": project[:8], "timed_out": timed_out, **checks_of(view)}
    before = common.git(repo, "status", "--porcelain")
    refused = board.cli("apply", project, stdin="n\n")
    numbers["apply_refused"] = refused.returncode != 0 and common.git(repo, "status", "--porcelain") == before
    unverified = () if numbers["patch_checks"] == "verified" else ("--unverified",)
    numbers["apply_accepted"] = board.cli("apply", project, "--yes", *unverified).returncode == 0
    numbers["applied_unverified"] = bool(unverified)
    numbers.update(repo_checks(repo))
    judge_original(facts, numbers)
    return numbers


def summary(facts: pc8.Facts) -> str:
    numbers = facts.numbers()
    text = f"{numbers['held']} of {len(facts.checks)} assertions hold"
    if numbers["failed"]:
        text += "; failed: " + ", ".join(numbers["failed"])
    if numbers["not_measured"]:
        text += "; not measured: " + ", ".join(numbers["not_measured"])
    return text + "; seconds " + ", ".join(f"{name} {seconds:.0f}" for name, seconds in facts.seconds.items())


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0])
    parser.add_argument("--budget-seconds", type=int, default=900, help="the PC-7 part's budget (the owner's 900)")
    parser.add_argument("--only", action="append", choices=ORDER, help="only these parts (repeatable)")
    parser.add_argument("--slot-scale", type=float, default=1.0,
                        help="every part's slot and project budget times this (the runner's 5 hours)")
    args = parser.parse_args(argv)
    if args.slot_scale != 1.0:
        pc8.scale_slots(args.slot_scale)
        args.budget_seconds = min(args.budget_seconds, pc8.SLOTS["original"])
    common.check_engine(args.engine)
    common.finish_on_sigterm()
    from supervise import gpu_busy_reason

    data = common.staging_data_dir()
    board = pc8.Board(args.engine, args.model, args.work, db=data / "chat_history.sqlite3" if data else None,
                      busy=gpu_busy_reason)
    facts, numbers, status = pc8.Facts(), {}, "failed"
    try:
        for name in [part for part in ORDER if not args.only or part in args.only]:
            if name == "original":
                pc8.run_scenario(name, lambda b, f: numbers.update(original(b, f, args.budget_seconds)), board,
                                 facts)
            else:
                pc8.run_scenario(name, pc8.SCENARIOS[name], board, facts)
        status = "passed" if facts.checks and not facts.named(False) else "failed"
    finally:
        common.write_facts(args.facts, status, {**facts.numbers(), "pc7": numbers}, summary(facts))
    print(summary(facts), flush=True)
    print(json.dumps(facts.checks, indent=1), flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
